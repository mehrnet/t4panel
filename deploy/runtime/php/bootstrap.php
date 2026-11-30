<?php
declare(strict_types=1);

$botId = getenv('T4PANEL_BOT_ID', true);
$tenantRoot = getenv('T4PANEL_TENANT_ROOT', true) ?: '/t4panel';
$botRoot = getenv('T4PANEL_BOT_ROOT', true);
$runtimeRoot = getenv('T4PANEL_RUNTIME_ROOT', true) ?: '/run/t4panel-runtime';
$runtimeDir = getenv('T4PANEL_RUNTIME_DIR', true);

$validBot = is_string($botId) && preg_match('/^[1-9][0-9]{0,19}$/D', $botId) === 1;
$expectedRoot = rtrim($tenantRoot, '/') . '/' . $botId;
$expectedRuntime = rtrim($runtimeRoot, '/') . '/' . $botId;
if (!$validBot || $botRoot !== $expectedRoot || $runtimeDir !== $expectedRuntime
    || realpath($tenantRoot) !== $tenantRoot || realpath($botRoot) !== $botRoot
    || realpath($runtimeRoot) !== $runtimeRoot || realpath($runtimeDir) !== $runtimeDir) {
    if (PHP_SAPI === 'cli') {
        exit(78);
    }
    http_response_code(404);
    exit;
}

$gateStatus = (static function (string $directory): int {
    $lockPath = $directory . '/execution.lock';
    if (is_link($lockPath) || !is_file($lockPath)) {
        return 74;
    }
    $lock = fopen($lockPath, 'r');
    if ($lock === false || !flock($lock, LOCK_SH)) {
        return 74;
    }
    if (is_file($directory . '/draining')) {
        flock($lock, LOCK_UN);
        return 75;
    }
    register_shutdown_function(static function () use ($lock): void {
        if (is_resource($lock)) {
            flock($lock, LOCK_UN);
            fclose($lock);
        }
    });
    return 0;
})($runtimeDir);
if ($gateStatus !== 0) {
    if (PHP_SAPI === 'cli') {
        exit($gateStatus);
    }
    http_response_code(503);
    if ($gateStatus === 75) {
        header('Retry-After: 3');
    }
    exit;
}
define('T4PANEL_BOT_ID', $botId);
define('T4PANEL_BOT_ROOT', $botRoot);

$script = $_SERVER['SCRIPT_FILENAME'] ?? '';
$scriptDirectory = basename(dirname($script));
$workingDirectory = in_array($scriptDirectory, ['cronbot', 'cron', 'payment'], true)
    ? $botRoot . '/' . $scriptDirectory : $botRoot;
if (is_dir($workingDirectory)) {
    chdir($workingDirectory);
}
set_include_path($botRoot . PATH_SEPARATOR . get_include_path());
ini_set('session.save_path', $botRoot . '/tmp');
ini_set('session.use_strict_mode', '1');
ini_set('session.cookie_secure', '1');
ini_set('session.cookie_httponly', '1');
ini_set('session.cookie_samesite', 'Lax');
ini_set('upload_tmp_dir', $botRoot . '/tmp');
ini_set('error_log', $botRoot . '/error_log');
