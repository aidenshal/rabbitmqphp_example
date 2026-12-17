<?php
declare(strict_types=1);

// One-time Production seed. Only the sealed bytes may go to the SSH pipe.
ini_set('display_errors', '0');
ini_set('log_errors', '0');
if (PHP_SAPI !== 'cli') {
    http_response_code(403);
    exit(2);
}

const MAX_PAYLOAD = 16 * 1024 * 1024;
const ENCODING = JSON_THROW_ON_ERROR | JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES;
const COLUMNS = [
    'users' => ['id', 'name', 'screenname', 'email', 'password', 'created_at'],
    'sessions' => ['id', 'user_id', 'token_hash', 'created_at', 'last_used_at', 'expires_at', 'revoked_at'],
    'applyweek_jobs' => ['job_id', 'data', 'collected_at', 'first_collected_at'],
    'applyweek_preferences' => ['user_id', 'career_level', 'keywords'],
    'applyweek_actions' => ['user_id', 'job_id', 'status', 'week_start', 'updated_at'],
];
const PRIMARY_KEYS = [
    'users' => 'id',
    'sessions' => 'id',
    'applyweek_jobs' => 'job_id',
    'applyweek_preferences' => 'user_id',
    'applyweek_actions' => 'user_id,job_id',
];

function check(bool $ok): void
{
    if (!$ok) {
        throw new RuntimeException();
    }
}

function openProduction(): mysqli
{
    check(gethostname() === 'it490server2');
    $file = getenv('HOME') . '/git/applyweek-integration/config/private/database.ini';
    $config = parse_ini_file($file, false, INI_SCANNER_RAW);
    check(($config['database'] ?? null) === 'login');
    foreach (['user', 'password'] as $key) {
        check(is_string($config[$key] ?? null) && $config[$key] !== '');
    }
    check($config['user'] !== 'root');
    mysqli_report(MYSQLI_REPORT_ERROR | MYSQLI_REPORT_STRICT);
    $socket = $config['socket'] ?? null;
    if ($socket === null) {
        check(!file_exists('/var/lib/applyweek-primary-ready'));
        $db = new mysqli('127.0.0.1', $config['user'], $config['password'], 'login', 3306);
    } else {
        check($socket === '/run/applyweek-hsb/mysql.sock');
        $db = new mysqli('localhost', $config['user'], $config['password'], 'login', 0, $socket);
    }
    $info = $db->query('SELECT DATABASE(), @@server_id, @@read_only, @@super_read_only')->fetch_row();
    check($info[0] === 'login' && (int) $info[1] === ($socket === null ? 1 : 49002));
    check(!$info[2] && !$info[3]);
    $db->set_charset('utf8mb4');
    $db->query("SET SESSION time_zone = '+00:00'");
    $db->query('SET SESSION TRANSACTION ISOLATION LEVEL REPEATABLE READ');
    return $db;
}

function snapshot(mysqli $db): string
{
    $db->begin_transaction(MYSQLI_TRANS_START_WITH_CONSISTENT_SNAPSHOT | MYSQLI_TRANS_START_READ_ONLY);
    // Pin the table definitions for the transaction, then check the exact schema.
    foreach (COLUMNS as $table => $columns) {
        $fields = $db->query("SELECT * FROM `$table` LIMIT 0")->fetch_fields();
        check(array_column($fields, 'name') === $columns);
    }
    $tables = $db->query("SELECT t.TABLE_NAME, t.ENGINE,
            GROUP_CONCAT(k.COLUMN_NAME ORDER BY k.ORDINAL_POSITION)
        FROM information_schema.TABLES t
        LEFT JOIN information_schema.KEY_COLUMN_USAGE k
          ON t.TABLE_SCHEMA=k.TABLE_SCHEMA AND t.TABLE_NAME=k.TABLE_NAME
          AND k.CONSTRAINT_NAME='PRIMARY'
        WHERE t.TABLE_SCHEMA='login'
        GROUP BY t.TABLE_NAME, t.ENGINE");
    check($tables->num_rows === count(COLUMNS));
    while ($entry = $tables->fetch_row()) {
        [$table, $engine, $primary] = $entry;
        check($engine === 'InnoDB' && isset(PRIMARY_KEYS[$table]) && PRIMARY_KEYS[$table] === $primary);
    }

    $json = encodeSnapshot(static function (string $table, string $order) use ($db): Generator {
        // The text protocol keeps IDs as strings, including unsigned BIGINT values.
        $rows = $db->query("SELECT * FROM `$table` ORDER BY $order", MYSQLI_USE_RESULT);
        try {
            while (($row = $rows->fetch_row()) !== null) {
                yield $row;
            }
        } finally {
            $rows->free();
        }
    });
    $db->commit();
    return $json;
}

function encodeSnapshot(callable $readRows): string
{
    $json = '{"version":1,"source":"it490server2","schema":"login","tables":{';
    $separator = '';
    foreach (PRIMARY_KEYS as $table => $order) {
        $json .= $separator . json_encode($table, ENCODING) . ':[';
        $separator = ',';
        $comma = '';
        foreach ($readRows($table, $order) as $row) {
            check(is_array($row) && array_is_list($row) && count($row) === count(COLUMNS[$table]));
            foreach ($row as $value) {
                check($value === null || is_string($value));
            }
            $encoded = json_encode($row, ENCODING);
            check(strlen($json) + strlen($comma) + strlen($encoded) <= MAX_PAYLOAD);
            $json .= $comma . $encoded;
            $comma = ',';
        }
        $json .= ']';
    }
    $json .= '}}';
    check(strlen($json) <= MAX_PAYLOAD);
    return $json;
}

if (defined('AW_SEED_LIBRARY')) return;
try {
    check(!stream_isatty(STDOUT) && $argc === 2 && preg_match('/\A[0-9a-fA-F]{64}\z/', $argv[1]) === 1);
    $recipient = sodium_hex2bin($argv[1]);
    $db = openProduction();
    try {
        $payload = snapshot($db);
    } finally {
        // Closing the connection also rolls back a failed read before any output.
        $db->close();
    }
    try {
        $sealed = sodium_crypto_box_seal($payload, $recipient);
    } finally {
        sodium_memzero($payload);
    }
    for ($offset = 0; $offset < strlen($sealed); $offset += $written) {
        $written = fwrite(STDOUT, substr($sealed, $offset, 65536));
        check($written !== false && $written > 0);
    }
    check(fflush(STDOUT));
} catch (Throwable $failure) {
    fwrite(STDERR, "Production seed export failed. Check local prerequisites privately.\n");
    exit(1);
}
