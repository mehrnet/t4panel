#!/usr/bin/env python3
"""Run synthetic shared-FPM OPcache checks; never read live bot files."""
import json
import os
from pathlib import Path
import pwd
import signal
import statistics
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(1, '/usr/local/libexec/t4panel')
from t4panel_fastcgi import request


def write(path, content, *, uid=None, gid=None, mode=0o644):
    temporary = path.with_name('.' + path.name + '.new')
    descriptor = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, mode)
    try:
        if uid is not None:
            os.fchown(descriptor, uid, gid)
        os.fchmod(descriptor, mode)
        with os.fdopen(descriptor, 'w', closefd=False) as target:
            target.write(content)
            target.flush()
            os.fsync(descriptor)
        os.replace(temporary, path)
    finally:
        os.close(descriptor)
        temporary.unlink(missing_ok=True)


def php(socket, script):
    raw = request(socket, '/' + script.name, str(script), timeout=5)
    head, sep, body = raw.partition(b'\r\n\r\n')
    if not sep or b'Status: 5' in head:
        raise RuntimeError('synthetic FastCGI request failed')
    return json.loads(body)


def fixture(root):
    a, b = pwd.getpwnam('nobody'), pwd.getpwnam('www-data')
    for label, account in (('a', a), ('b', b)):
        directory = root / label
        directory.mkdir(mode=0o700)
        os.chown(directory, account.pw_uid, account.pw_gid)
    trusted = root / 'trusted'
    trusted.mkdir(mode=0o755)
    secret = root / 'a/private.php'
    write(secret, '<?php return "synthetic-private";\n', uid=a.pw_uid, gid=a.pw_gid, mode=0o600)
    for index in range(24):
        text = '<?php\n' + ''.join('function fixture_%s_%s($x){ return ($x+%s)*2; }\n' %
                                   (index, n, n) for n in range(16))
        write(root / 'a' / ('module%d.php' % index), text, uid=a.pw_uid, gid=a.pw_gid)
    write(root / 'a/value.php', '<?php return "initial";\n', uid=a.pw_uid, gid=a.pw_gid)
    main = ('<?php for($i=0;$i<24;$i++){require __DIR__."/module".$i.".php";} '
            '$v=require __DIR__."/value.php"; $p=require __DIR__."/private.php"; '
            'echo json_encode(["value"=>$v,"private"=>$p==="synthetic-private",'
            '"cache"=>ini_get("opcache.enable")==="1"]);\n')
    write(root / 'a/main.php', main, uid=a.pw_uid, gid=a.pw_gid)
    attack = ('<?php $s=@opcache_get_status(true); $leak=false; '
              'if(is_array($s)){foreach(array_keys($s["scripts"]??[]) as $p){'
              '$leak=$leak || strpos($p,"/a/")!==false;}} '
              '$v=@include ' + repr(str(secret)) + '; $reset=@opcache_reset(); '
              'echo json_encode(["peerExecuted"=>$v==="synthetic-private",'
              '"peerPathsVisible"=>$leak,"resetAccepted"=>$reset===true]);\n')
    write(root / 'b/check.php', attack, uid=b.pw_uid, gid=b.pw_gid)
    probe = ('<?php $s=@opcache_get_status(true); $v=false; '
             'if(is_array($s)){foreach(array_keys($s["scripts"]??[]) as $p){'
             '$v=$v || str_ends_with($p,"/a/value.php");}} '
             'echo json_encode(["statusAvailable"=>is_array($s),"valueCached"=>$v]);\n')
    write(trusted / 'status.php', probe)
    return a, b


def fpm_config(root, cached):
    cache = 'on' if cached else 'off'
    return f'''[global]
daemonize = no
pid = {root}/fpm.pid
error_log = {root}/fpm.log
[a]
user = nobody
group = nogroup
listen = {root}/a.sock
listen.mode = 0600
pm = static
pm.max_children = 1
clear_env = yes
php_admin_flag[opcache.enable] = {cache}
[b]
user = www-data
group = www-data
listen = {root}/b.sock
listen.mode = 0600
pm = static
pm.max_children = 1
clear_env = yes
php_admin_flag[opcache.enable] = {cache}
'''


def start(root, version, cached, restricted):
    binary = ('/usr/sbin/php-fpm8.2' if version == '8.2' else
              '/opt/t4panel/php/8.5/usr/sbin/php-fpm8.5')
    config = root / 'fpm.conf'
    config.write_text(fpm_config(root, cached))
    env = {'PATH': '/usr/sbin:/usr/bin:/sbin:/bin'}
    if version == '8.5':
        env.update(PHPRC='/opt/t4panel/php/8.5/config/php.ini',
                   PHP_INI_SCAN_DIR='/opt/t4panel/php/8.5/config/conf.d')
    options = ['-d', 'opcache.validate_permission=1', '-d', 'opcache.validate_timestamps=1',
               '-d', 'opcache.revalidate_freq=0', '-d', 'opcache.file_update_protection=0',
               '-d', 'opcache.revalidate_path=1', '-d', 'opcache.validate_root=1']
    if restricted:
        options += ['-d', 'opcache.restrict_api=' + str(root / 'trusted')]
    process = subprocess.Popen([binary, '-F', '-y', str(config), *options], env=env,
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, start_new_session=True)
    for _ in range(150):
        if process.poll() is not None:
            raise RuntimeError('synthetic PHP-FPM exited during startup')
        if (root / 'a.sock').exists() and (root / 'b.sock').exists():
            return process
        time.sleep(.1)
    process.terminate()
    process.wait(timeout=10)
    raise RuntimeError('synthetic PHP-FPM did not start')


def stop(process):
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=10)


def measure(root, cached):
    socket, script = root / 'a.sock', root / 'a/main.php'
    for _ in range(5):
        result = php(socket, script)
        if result['cache'] is not cached or not result['private']:
            raise RuntimeError('unexpected synthetic PHP pool configuration')
    samples = []
    for _ in range(150):
        started = time.monotonic_ns()
        result = php(socket, script)
        samples.append((time.monotonic_ns() - started) / 1_000_000)
    return {'medianMs': round(statistics.median(samples), 3), 'p95Ms': round(sorted(samples)[142], 3)}


def revalidation(root, account):
    socket, script, value = root / 'a.sock', root / 'a/main.php', root / 'a/value.php'
    base = (time.time_ns() // 1_000_000_000 - 20) * 1_000_000_000
    write(value, '<?php return "baseline";\n', uid=account.pw_uid, gid=account.pw_gid)
    os.utime(value, ns=(base, base + 100_000_000))
    if php(socket, script)['value'] != 'baseline':
        raise RuntimeError('baseline PHP file update was not observed')
    stale = 0
    for index in range(8):
        marker = 'changed' + str(index)
        write(value, '<?php return "' + marker + '";\n', uid=account.pw_uid, gid=account.pw_gid)
        os.utime(value, ns=(base, base + (index + 2) * 100_000_000))
        stale += php(socket, script)['value'] != marker
    os.utime(value, ns=(base, base + 2_000_000_000))
    refreshed = php(socket, script)['value'] == 'changed7'
    return {'sameSecondStale': stale, 'sameSecondEdits': 8, 'laterTimestampObserved': refreshed}


def exercise(version):
    with tempfile.TemporaryDirectory(prefix='t4panel-opcache-', dir='/var/tmp') as name:
        root = Path(name)
        root.chmod(0o711)
        account, _peer = fixture(root)
        results = {}
        for cached, restricted in ((False, False), (True, False), (True, True)):
            process = start(root, version, cached, restricted)
            try:
                label = 'off' if not cached else 'restricted' if restricted else 'on'
                results[label] = measure(root, cached)
                if cached:
                    trusted = php(root / 'a.sock', root / 'trusted/status.php')
                    if not trusted['statusAvailable'] or not trusted['valueCached']:
                        raise RuntimeError('OPcache did not cache the synthetic value script')
                    results[label].update(revalidation(root, account))
                    results[label]['peer'] = php(root / 'b.sock', root / 'b/check.php')
            finally:
                stop(process)
                for name in ('a.sock', 'b.sock', 'fpm.pid'):
                    (root / name).unlink(missing_ok=True)
        print('PHP', version, json.dumps(results, sort_keys=True), flush=True)


if __name__ == '__main__':
    if os.geteuid() != 0 or os.getenv('T4PANEL_SYNTHETIC_BENCH') != '1':
        raise SystemExit('root and T4PANEL_SYNTHETIC_BENCH=1 are required in a disposable sandbox')
    for version in ('8.2', '8.5'):
        exercise(version)
