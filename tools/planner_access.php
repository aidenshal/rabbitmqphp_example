<?php
// Read-only preflight by default. --print-grants only writes SQL to stdout.
// Run on Server 2 under the backend service account. Never commit the output.
if (PHP_SAPI !== 'cli') {
    exit(2);
}
$targets = [
    'dev' => ['applyweek_dev', 'applyweek-dev-backend'],
    'qa' => ['applyweek_qa', 'applyweek-qa-backend'],
    'prod' => ['login', 'git/applyweek-integration']
];
$target = $argv[1] ?? '';
$mode = $argv[2] ?? '';
if (!isset($targets[$target]) || !in_array($mode, ['', '--print-grants'], true) || $argc > 3) {
    fwrite(STDERR, "Usage: php tools/planner_access.php dev|qa|prod [--print-grants]\n");
    exit(2);
}

[$schema, $folder] = $targets[$target];
try {
    mysqli_report(MYSQLI_REPORT_ERROR | MYSQLI_REPORT_STRICT);
    $file = getenv('HOME') . '/' . $folder . '/config/private/database.ini';
    $config = @parse_ini_file($file, false, INI_SCANNER_RAW);
    if (($config['database'] ?? null) !== $schema) {
        throw new RuntimeException('Wrong schema');
    }
    $db = new mysqli('127.0.0.1', $config['user'], $config['password'], $schema);
    $account = $db->query('SELECT CURRENT_USER()')->fetch_row()[0];
    if (!preg_match('/\A([a-zA-Z0-9_-]+)@(localhost|127\.0\.0\.1)\z/', $account, $m)
        || $m[1] === 'root' || $m[1] !== $config['user']) {
        throw new RuntimeException('Review account');
    }
    $required = [
        'applyweek_preferences' => ['select', 'insert', 'update'],
        'applyweek_actions' => ['select', 'insert', 'update', 'delete']
    ];
    $ready = true;
    foreach ($required as $table => $rights) {
        if ($mode === '--print-grants') {
            printf("GRANT %s ON `%s`.`%s` TO '%s'@'%s';\n",
                strtoupper(implode(', ', $rights)), $schema, $table, $m[1], $m[2]);
            continue;
        }
        $result = $db->query("SELECT privileges FROM information_schema.columns
            WHERE table_schema=DATABASE() AND table_name='$table'");
        $ok = $result->num_rows > 0;
        foreach ($result as $row) {
            $have = explode(',', strtolower($row['PRIVILEGES'] ?? $row['privileges']));
            if (array_diff($rights, $have)) {
                $ok = false;
            }
        }
        printf("%s %s %s\n", $target, $table, $ok ? 'ready' : 'check migration and privileges');
        $ready = $ready && $ok;
    }
    exit($ready ? 0 : 1);
} catch (Throwable $error) {
    fwrite(STDERR, "Unable to verify the local application account and schema. Check backend settings.\n");
    exit(1);
}
