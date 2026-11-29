#!/bin/sh
# Check effective PHP settings over FastCGI in a disposable Linux guest.
set -eu
if [ "$#" -ne 2 ] || [ "$(id -u)" -ne 0 ]; then
    echo "Usage as root in a disposable guest: $0 PHP_FPM CGI_FCGI" >&2
    exit 2
fi
fpm=$1
client=$2
work=$(mktemp -d /tmp/t4panel-fpm.XXXXXX)
pid=
cleanup() {
    if [ -n "$pid" ]; then
        kill -TERM "$pid" 2>/dev/null || :
        wait "$pid" 2>/dev/null || :
    fi
    if [ -f "$work/probe.php" ]; then unlink "$work/probe.php"; fi
    if [ -f "$work/fpm.conf" ]; then unlink "$work/fpm.conf"; fi
    if [ -f "$work/fpm.log" ]; then unlink "$work/fpm.log"; fi
    rmdir "$work"
}
trap cleanup EXIT
chmod 0711 "$work"
write_config() {
    cat >"$work/fpm.conf" <<CONF
[global]
daemonize = no
error_log = $work/fpm.log
[profiled]
user = nobody
listen = $work/profiled.sock
pm = static
pm.max_children = 1
env[T4PANEL_FIXTURE_REVISION] = $1
php_admin_flag[opcache.enable] = off
[legacy]
user = nobody
listen = $work/legacy.sock
pm = static
pm.max_children = 1
env[T4PANEL_FIXTURE_REVISION] = $1
CONF
}
write_config baseline
cat >"$work/probe.php" <<'PHP'
<?php echo (ini_get('opcache.enable') ? 'cache-on' : 'cache-off') . ':' . getenv('T4PANEL_FIXTURE_REVISION');
PHP
chmod 0644 "$work/probe.php"
"$fpm" -v
"$fpm" -d opcache.enable=1 -d opcache.validate_timestamps=0 -d opcache.validate_permission=1 -y "$work/fpm.conf" &
pid=$!
check_pool() {
    socket=$work/$1.sock
    for _ in $(seq 1 50); do
        if [ -S "$socket" ]; then break; fi
        kill -0 "$pid"
        sleep .1
    done
    response=$(SCRIPT_FILENAME="$work/probe.php" REQUEST_METHOD=GET "$client" -bind -connect "$socket")
    actual=$(printf '%s' "$response" | tail -n 1)
    printf '%s: %s\n' "$1" "$actual"
    test "$actual" = "$2:$3"
}
check_revision() {
    check_pool profiled cache-off "$1"
    check_pool legacy cache-on "$1"
}

ready_count() {
    grep -c 'ready to handle connections' "$work/fpm.log" || :
}
reload_revision() {
    write_config "$1"
    before=$(ready_count)
    kill -USR2 "$pid"
    for _ in $(seq 1 50); do
        if [ "$(ready_count)" -gt "$before" ]; then
            check_revision "$1"
            return
        fi
        kill -0 "$pid"
        sleep .1
    done
    cat "$work/fpm.log" >&2
    return 1
}
check_revision baseline
reload_revision candidate
reload_revision baseline
