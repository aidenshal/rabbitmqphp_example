<?php
// Keep the real PHP dispatcher loaded. Run only the planner health request locally.
// The production request queue belongs to the active writer alone.
declare(strict_types=1);
if (PHP_SAPI !== 'cli') exit(2);

function probe(array $settings): void
{
    if (($settings['socket'] ?? '') !== '/run/applyweek-receiver/db.sock'
        || ($settings['database'] ?? '') !== 'login'
        || ($settings['user'] ?? '') !== 'aw_s3_probe'
        || empty($settings['password'])) {
        throw new RuntimeException('Unexpected standby settings');
    }
    $db = mysqli_init();
    $db->options(MYSQLI_OPT_CONNECT_TIMEOUT, 3);
    $db->options(MYSQLI_OPT_READ_TIMEOUT, 4);
    $db->real_connect('localhost', $settings['user'], $settings['password'], 'login', 0, $settings['socket']);
    try {
        $db->begin_transaction(MYSQLI_TRANS_START_READ_ONLY);
        $row = $db->query('SELECT @@server_id, @@skip_networking, @@super_read_only, @@read_only,
            @@log_bin, @@log_replica_updates, DATABASE(), CURRENT_USER()')->fetch_row();
        if ($row !== ['49003', '1', '1', '1', '1', '1', 'login', 'aw_s3_probe@localhost']) {
            throw new RuntimeException('Unexpected database role');
        }
        // Check both account tables without selecting an account or credential.
        $db->query('SELECT id FROM users LIMIT 0');
        $db->query('SELECT id FROM sessions LIMIT 0');
        $reply = dispatchRequest(['type' => 'planner_ready'], new loginDB($db));
        if (($reply['ok'] ?? false) !== true || ($reply['planner'] ?? 0) !== 1
            || ($reply['populated'] ?? false) !== true) {
            throw new RuntimeException('Planner unavailable');
        }
        $db->rollback();
    } finally {
        $db->close();
    }
}

function publishStatus(bool $ok): void
{
    $path = '/run/applyweek-standby-worker/ready.json';
    $json = json_encode(['ok' => $ok, 'time' => time(), 'role' => 'standby', 'consuming' => false,
                         'database_id' => 49003, 'planner_ready' => $ok], JSON_THROW_ON_ERROR);
    if (file_put_contents($path.'.new', $json."\n") === false || !rename($path.'.new', $path)) {
        exit(1);
    }
}

try {
    require_once __DIR__.'/testRabbitMQServer.php';
    mysqli_report(MYSQLI_REPORT_ERROR | MYSQLI_REPORT_STRICT);
    $settings = parse_ini_file(getenv('CREDENTIALS_DIRECTORY').'/read.ini', false, INI_SCANNER_RAW);
    $last = null;
    while (true) {
        try {
            probe($settings);
            $ok = true;
        } catch (Throwable $e) {
            $ok = false;
        }
        publishStatus($ok);
        if ($last !== $ok) {
            echo $ok ? "PASS standby dispatcher and local read-only planner. No queue consumption.\n"
                     : "HOLD standby planner check failed.\n";
            $last = $ok;
        }
        sleep(10);
    }
} catch (Throwable $e) {
    fwrite(STDERR, "HOLD standby configuration unavailable.\n");
    exit(1);
}
