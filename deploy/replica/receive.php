<?php
declare(strict_types=1);
// The private key and delivery file live only in a temporary, private RAM directory.
ini_set('display_errors', '0');
ini_set('log_errors', '0');
if (PHP_SAPI !== 'cli') exit(2);

const MAX_BYTES = 16777216 + SODIUM_CRYPTO_BOX_SEALBYTES;
const KEYS = ['users'=>'id', 'sessions'=>'id', 'applyweek_jobs'=>'job_id',
              'applyweek_preferences'=>'user_id', 'applyweek_actions'=>'user_id,job_id'];
const WIDTH = ['users'=>6, 'sessions'=>7, 'applyweek_jobs'=>4, 'applyweek_preferences'=>3,
               'applyweek_actions'=>5];

function ensure(bool $ok): void {
    if (!$ok) throw new RuntimeException();
}

function saveNew(string $file, string $bytes): void {
    $out = fopen($file, 'xb');
    ensure($out !== false && fwrite($out, $bytes) === strlen($bytes) && fclose($out));
}

function openPackage(string $packet, string $pair, string $expected): array {
    ensure(strlen($packet) <= MAX_BYTES && hash_equals($expected, hash('sha256', $packet)));
    $plain = sodium_crypto_box_seal_open($packet, $pair);
    ensure($plain !== false);
    $data = json_decode($plain, true, 12, JSON_THROW_ON_ERROR);
    sodium_memzero($plain);
    ensure($data['version'] === 1 && $data['schema'] === 'login' && $data['source'] === 'it490server2');
    ensure(array_keys($data['tables']) === array_keys(KEYS));
    foreach ($data['tables'] as $name=>$rows) {
        ensure(array_is_list($rows));
        foreach ($rows as $row) {
            ensure(array_is_list($row) && count($row) === WIDTH[$name]);
            foreach ($row as $value) ensure(is_string($value) || $value === null);
        }
    }
    return $data['tables'];
}

// Connect only to this new socket. Never place data, SQL, or passwords in process arguments.
function sql(string $query): string {
    $dir = getcwd();
    $cmd = [getenv('MYSQL_CLIENT'), '--defaults-file='.$dir.'/admin.cnf',
            '--protocol=socket', '--socket='.$dir.'/db.sock', '--batch', '--raw',
            '--skip-column-names', '--default-character-set=utf8mb4', '--binary-mode'];
    $process = proc_open($cmd, [['pipe','r'], ['pipe','w'], ['file','/dev/null','a']], $pipes);
    ensure(is_resource($process));
    $input = "SET time_zone='+00:00'; SET sql_mode='STRICT_ALL_TABLES,NO_AUTO_VALUE_ON_ZERO';\n".$query."\n";
    $complete = fwrite($pipes[0], $input) === strlen($input);
    fclose($pipes[0]);
    $result = stream_get_contents($pipes[1]);
    fclose($pipes[1]);
    ensure(proc_close($process) === 0 && $complete && is_string($result));
    return $result;
}

// Only the five fixed table names and our checked-in schema can supply SQL syntax.
function valueSQL(?string $field): string {
    return $field === null ? 'NULL' : "CONVERT(UNHEX('".bin2hex($field)."') USING utf8mb4)";
}

function importOnce(array $tables): void {
    ensure(sql("SELECT @@server_id,@@skip_networking;") === "49003\t1\n");
    ensure(sql("SHOW DATABASES LIKE 'login';") === '');
    $schema = file_get_contents(__DIR__.'/schema.sql');
    ensure(is_string($schema) && substr_count($schema, 'CREATE TABLE') === 5);
    sql("CREATE DATABASE login CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci; USE login;\n".$schema);
    $batch = "USE login; START TRANSACTION;\n";
    foreach ($tables as $name=>$rows) {
        foreach ($rows as $row) {
            $batch .= "INSERT INTO `$name` VALUES (".implode(',', array_map('valueSQL',$row)).");\n";
        }
    }
    sql($batch."COMMIT; SET GLOBAL super_read_only=ON;");
}

function compareRows(array $tables): void {
    ensure(sql("SELECT @@server_id,@@skip_networking,@@read_only,@@super_read_only;") === "49003\t1\t1\t1\n");
    ensure(sql("SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='login';") === "5\n");
    foreach (KEYS as $name=>$order) {
        $fields = explode("\n", rtrim(sql("SELECT COLUMN_NAME FROM information_schema.columns
            WHERE table_schema='login' AND table_name='$name' ORDER BY ORDINAL_POSITION;"), "\n"));
        ensure(count($fields) === WIDTH[$name]);
        $select = [];
        foreach ($fields as $field) {
            ensure(preg_match('/^[a-z_]+$/D', $field) === 1);
            $select[] = "IFNULL(HEX(CAST(`$field` AS BINARY)), '-')"; // Distinguish NULL from empty text.
        }
        $actual = sql("SELECT ".implode(',',$select)." FROM login.`$name` ORDER BY $order;");
        $expected = '';
        foreach ($tables[$name] as $row) {
            $encoded = array_map(fn($x)=>$x === null ? '-' : strtoupper(bin2hex($x)), $row);
            $expected .= implode("\t", $encoded)."\n";
        }
        ensure(hash_equals($expected, $actual));
        echo 'PASS ', $name, ' ', count($tables[$name]), " rows, every field matched\n";
    }
}

if (defined('AW_SEED_LIBRARY')) return;
umask(0077);
$step = 'recipient checks';
try {
    ensure(gethostname() === 'it490server3');
    $work = $argv[2] ?? '';
    ensure(preg_match('~^/dev/shm/aw-seed-[a-zA-Z0-9]{10}$~D', $work) === 1);
    ensure(realpath($work) === $work && (fileperms($work) & 0777) === 0700 && fileowner($work) === posix_geteuid());
    if ($argv[1] === 'key') {
        $pair = sodium_crypto_box_keypair();
        saveNew($work.'/private', $pair);
        echo bin2hex(sodium_crypto_box_publickey($pair)), "\n";
    } elseif ($argv[1] === 'receive') {
        $packet = stream_get_contents(STDIN, MAX_BYTES + 1);
        ensure(is_string($packet) && strlen($packet) > 48 && strlen($packet) <= MAX_BYTES);
        saveNew($work.'/delivery', $packet);
        echo hash('sha256',$packet), "\n";
    } else {
        ensure($argv[1] === 'load' && is_file('admin.cnf'));
        $step = 'checking sealed delivery';
        $tables = openPackage(file_get_contents($work.'/delivery'), file_get_contents($work.'/private'), $argv[3]);
        $step = 'loading the private instance';
        importOnce($tables);
        $step = 'comparing all five tables';
        compareRows($tables);
        echo "PASS Server 3 private MySQL snapshot is read-only. Continuous replication is off.\n";
    }
} catch (Throwable $e) {
    fwrite(STDERR, "STOP during $step. No record contents displayed.\n");
    exit(1);
}
