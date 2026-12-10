<?php
declare(strict_types=1);

$botId = getenv('T4PANEL_BOT_ID', true);
$tenantRoot = getenv('T4PANEL_TENANT_ROOT', true) ?: '/t4panel';
$botRoot = getenv('T4PANEL_BOT_ROOT', true);
$runtimeRoot = getenv('T4PANEL_RUNTIME_ROOT', true) ?: '/run/t4panel-runtime';
$runtimeDir = getenv('T4PANEL_RUNTIME_DIR', true);
$lifecycleStateRoot = getenv('T4PANEL_LIFECYCLE_STATE_ROOT', true) ?: '/var/lib/t4panel-lifecycle';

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

$gateStatus = (static function (string $directory, string $bot, string $stateRoot): int {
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
    if (!is_dir($stateRoot) && !is_link($stateRoot)) {
        $statePath = null;
    } else {
        $stateDirectory = @lstat($stateRoot);
        if ($stateDirectory === false || ($stateDirectory['mode'] & 0170000) !== 0040000
            || $stateDirectory['uid'] !== 0 || ($stateDirectory['mode'] & 0022) !== 0
            || realpath($stateRoot) !== $stateRoot) {
            flock($lock, LOCK_UN);
            return 74;
        }
        $statePath = rtrim($stateRoot, '/') . '/' . $bot . '.json';
        foreach (['.migration-intent', '.migration-fence'] as $suffix) {
            if (@lstat(rtrim($stateRoot, '/') . '/' . $bot . $suffix) !== false) {
                flock($lock, LOCK_UN);
                return 75;
            }
        }
    }
    if ($statePath !== null && (file_exists($statePath) || is_link($statePath))) {
        $metadata = @lstat($statePath);
        if ($metadata === false || ($metadata['mode'] & 0170000) !== 0100000
            || $metadata['uid'] !== 0 || $metadata['nlink'] !== 1
            || ($metadata['mode'] & 0022) !== 0 || $metadata['size'] > 4096) {
            flock($lock, LOCK_UN);
            return 74;
        }
        $document = json_decode((string) @file_get_contents($statePath), true);
        if (!is_array($document) || ($document['schema'] ?? null) !== 1
            || ($document['botId'] ?? null) !== $bot
            || !in_array($document['state'] ?? null,
                ['starting', 'running', 'stopping', 'stopped'], true)
            || !is_int($document['updatedAt'] ?? null)) {
            flock($lock, LOCK_UN);
            return 74;
        }
        if ($document['state'] !== 'running') {
            flock($lock, LOCK_UN);
            return 75;
        }
    }
    // Keep the resource alive through the application's shutdown callbacks.
    // PHP releases it during request cleanup after those callbacks finish.
    $GLOBALS['__t4panel_execution_lock'] = $lock;
    return 0;
})($runtimeDir, $botId, $lifecycleStateRoot);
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

// Existing Botsaz packages use these paths for their private files and cron.
// Both paths now refer to this bot's one live t4panel working tree.
define('BOTSAZ_INSTANCE_DIR', $botRoot);
define('BOTSAZ_RELEASE_DIR', $botRoot);
foreach (['BOTSAZ_INSTANCE_DIR', 'BOTSAZ_RELEASE_DIR'] as $legacyPath) {
    $_ENV[$legacyPath] = $botRoot;
    if (function_exists('putenv')) {
        putenv($legacyPath . '=' . $botRoot);
    }
}
unset($legacyPath);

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
