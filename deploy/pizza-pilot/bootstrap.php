<?php
// t4panel pilot bootstrap. Tenant identity comes from the FPM pool
// environment, never from an HTTP parameter.
$instance = getenv('BOTSAZ_INSTANCE_DIR', true);
$tenantRoot = getenv('BOTSAZ_TENANT_ROOT', true) ?: '/var/lib/botsaz-zone/tenants';
if (!is_string($instance) || strpos($instance, rtrim($tenantRoot, '/') . '/') !== 0 || !is_dir($instance)) {
    http_response_code(404);
    exit;
}
define('BOTSAZ_INSTANCE_DIR', $instance);
$release = getenv('BOTSAZ_RELEASE_DIR', true) ?: '/var/lib/botsaz-zone/releases/current';

// Every PHP request holds a shared execution lock. Lifecycle drain takes the
// exclusive side only after the draining marker prevents new work from
// entering, so running webhook, web and cron requests finish naturally.
$botsazDrainMarker = $instance . '/.botsaz-draining';
if (is_file($botsazDrainMarker)) {
    http_response_code(503);
    if (PHP_SAPI !== 'cli') header('Retry-After: 3');
    exit;
}
$GLOBALS['BOTSAZ_EXECUTION_LOCK'] = fopen($instance . '/.botsaz-execution.lock', 'c');
if (!$GLOBALS['BOTSAZ_EXECUTION_LOCK'] || !flock($GLOBALS['BOTSAZ_EXECUTION_LOCK'], LOCK_SH)) {
    http_response_code(503);
    exit;
}
// Close the race where draining begins between the first marker check and
// acquiring the shared lock.
if (is_file($botsazDrainMarker)) {
    flock($GLOBALS['BOTSAZ_EXECUTION_LOCK'], LOCK_UN);
    http_response_code(503);
    if (PHP_SAPI !== 'cli') header('Retry-After: 3');
    exit;
}

$script = $_SERVER['SCRIPT_FILENAME'] ?? '';
$scriptDir = basename(dirname($script));
$workingSubdir = in_array($scriptDir, ['cronbot', 'cron', 'payment'], true) ? '/' . $scriptDir : '';
$workingDir = $instance . $workingSubdir;
if ($workingSubdir !== '' && !is_dir($workingDir)) @mkdir($workingDir, 0750, true);
if (is_dir($workingDir)) chdir($workingDir);
set_include_path($instance . PATH_SEPARATOR . $release);
ini_set('session.save_path', $instance . '/tmp');
ini_set('session.use_strict_mode', '1');
ini_set('session.cookie_secure', '1');
ini_set('session.cookie_httponly', '1');
ini_set('session.cookie_samesite', 'Lax');
ini_set('upload_tmp_dir', $instance . '/tmp');
ini_set('error_log', $instance . '/error_log');
if (isset($_SERVER['BOTSAZ_REQUEST_ID'])) require '/opt/botsaz-zone/runtime/php/request-telemetry.php';
