<?php
// Run from the command line on the backend. Output is counts only.
if (PHP_SAPI !== 'cli' || $argc !== 2) {
    exit(2);
}
try {
    $config = @parse_ini_file($argv[1], false, INI_SCANNER_RAW);
    if (!is_array($config) || !isset($config['user'], $config['password'], $config['database'])) {
        throw new RuntimeException('Missing settings');
    }
    mysqli_report(MYSQLI_REPORT_STRICT | MYSQLI_REPORT_ERROR);
    $db = new mysqli('127.0.0.1', $config['user'], $config['password'], $config['database']);
    $counts = ['recognized' => 0, 'review' => 0, 'missing' => 0, 'rehash_on_login' => 0];
    foreach ($db->query('SELECT password FROM users', MYSQLI_USE_RESULT) as $row) {
        $hash = $row['password'] ?? '';
        if ($hash === '') {
            $counts['missing']++;
        } elseif (password_get_info($hash)['algoName'] === 'unknown') {
            $counts['review']++;
        } else {
            $counts['recognized']++;
            if (password_needs_rehash($hash, PASSWORD_DEFAULT)) {
                $counts['rehash_on_login']++;
            }
        }
    }
    echo json_encode($counts), PHP_EOL;
} catch (Throwable $error) {
    fwrite(STDERR, "Could not complete the password format count. Check backend settings.\n");
    exit(1);
}
