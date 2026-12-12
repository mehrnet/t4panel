<?php
declare(strict_types=1);

$root = getenv('T4PANEL_BOT_ROOT');
$user = 't4b' . getenv('T4PANEL_BOT_ID');
if (!mkdir("$root/.capacity-active")) {
    file_put_contents("$root/overlap", "overlap\n", FILE_APPEND);
    exit(1);
}
try {
    if (@mkdir('/tmp/t4capacity-first')) {
        preg_match('/^usage_usec (\d+)$/m', file_get_contents('/sys/fs/cgroup/cpu.stat'), $cpu);
        file_put_contents('/tmp/t4capacity-first/cpu', $cpu[1]);
    }
    function timestamp(): string {
        return sprintf("%.0f\n", microtime(true) * 1_000_000_000);
    }
    file_put_contents("$root/starts", timestamp(), FILE_APPEND);
    $db = new PDO("mysql:unix_socket=/run/mysqld/mysqld.sock;dbname=$user", $user, '',
        [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION]);
    $db->beginTransaction();
    $ids = $db->query('SELECT id FROM subscriptions WHERE due=0 ORDER BY id LIMIT 32 FOR UPDATE')
        ->fetchAll(PDO::FETCH_COLUMN);
    $update = $db->prepare('UPDATE subscriptions SET due=1 WHERE id=?');
    $insert = $db->prepare('INSERT INTO processed VALUES (?)');
    foreach ($ids as $id) {
        $update->execute([$id]);
        $insert->execute([$id]);
    }
    if (count($ids) !== 32) {
        throw new RuntimeException('unexpected subscription batch size');
    }
    $db->commit();
    file_put_contents("$root/ends", timestamp(), FILE_APPEND);
} finally {
    rmdir("$root/.capacity-active");
}
