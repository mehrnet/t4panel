<?php
declare(strict_types=1);
$db = new mysqli('localhost', 'recovery', 'fixture', 'source_db', 0, '/run/mysqld/mysqld.sock');
$cron = PHP_SAPI === 'cli';
$id = $cron ? (int) $db->query("SELECT COALESCE(MAX(id), 98) + 1 FROM items WHERE label='scheduled'")->fetch_row()[0] : json_decode(file_get_contents('php://input'), true, flags: JSON_THROW_ON_ERROR)['update_id'];
if ($id === 0) {
    echo 'ready';
    return;
}
$stmt = $db->prepare('INSERT INTO items (id, label) VALUES (?, ?)');
$label = $cron ? 'scheduled' : 'webhook';
$stmt->bind_param('is', $id, $label);
$stmt->execute();
file_put_contents(__DIR__ . '/effects.log', "$id $label\n", FILE_APPEND | LOCK_EX);
echo 'restored runtime ok';
