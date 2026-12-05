<?php
// Route missing PHP application URLs to the project's front controller.
$root = realpath(getenv('MAZAGI_SITE_ROOT') ?: getcwd());
if ($root === false) {
    http_response_code(500);
    exit('Site root is unavailable');
}
$uriPath = parse_url($_SERVER['REQUEST_URI'] ?? '/', PHP_URL_PATH) ?: '/';
$decodedPath = rawurldecode($uriPath);
$segments = array_filter(explode('/', str_replace('\\', '/', $decodedPath)), 'strlen');
$blockedNames = ['.env', '.git', '.venv', 'venv', 'node_modules', '__pycache__', '.mazagi-home', '.mazagi-tmp', '.mazagi-build', '.mazagi-publish', 'out.log', 'errors.log', 'database.sql', 'db.json'];
foreach ($segments as $segment) {
    $lower = strtolower($segment);
    if (in_array($lower, $blockedNames, true) ||
        (str_starts_with($segment, '.') && $lower !== '.well-known') ||
        preg_match('/\.(?:env|sql|sqlite3?|db|log|zip|bak)$/i', $segment)) {
        http_response_code(404);
        exit('Not Found');
    }
}
$candidate = realpath($root . DIRECTORY_SEPARATOR . ltrim($decodedPath, '/'));
if ($candidate !== false && strpos($candidate, $root . DIRECTORY_SEPARATOR) === 0 && is_file($candidate)) {
    return false;
}
$front = $root . DIRECTORY_SEPARATOR . 'index.php';
if (is_file($front)) {
    chdir($root);
    require $front;
    exit;
}
http_response_code(404);
echo 'Not Found';
