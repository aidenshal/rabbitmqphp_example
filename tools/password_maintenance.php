<?php
// Separate, local maintenance operation. Never included by the site or installer.
if (PHP_SAPI !== 'cli') {
    exit(2);
}
define('APPLYWEEK_AUDIT_LIBRARY', true);
require_once __DIR__ . '/password_audit.php';

function maintenanceRequest(array $args): array
{
    $targets = ['dev' => 'applyweek_dev', 'qa' => 'applyweek_qa', 'prod' => 'login'];
    $target = $args[0] ?? '';
    $mode = $args[1] ?? 'audit';
    $apply = end($args) === '--apply';
    if ($apply) {
        array_pop($args);
    }
    if (!isset($targets[$target])) {
        throw new InvalidArgumentException();
    }
    $schema = $targets[$target];
    // Reject unknown options, negative counts and attempts to apply an audit.
    $fields = ['audit' => 1, 'lock' => 5, 'lock-protected' => 5, 'recover' => 3];
    if (($fields[$mode] ?? 0) !== count($args) || ($mode === 'audit' && $apply)) {
        throw new InvalidArgumentException();
    }
    foreach (array_slice($args, 2) as $number) {
        if (!preg_match('/\A(?:0|[1-9][0-9]{0,8})\z/', $number)) {
            throw new InvalidArgumentException();
        }
    }
    $total = (int) ($args[2] ?? 0);
    $eligible = (int) ($args[3] ?? 0);
    $protected = (int) ($args[4] ?? 0);
    if (($mode !== 'audit' && $total === 0) || $eligible + $protected > $total
        || ($mode === 'lock' && $eligible === 0)
        || ($mode === 'lock-protected' && $protected !== 1)) {
        throw new InvalidArgumentException();
    }
    return compact('schema', 'target', 'mode', 'total', 'eligible', 'protected', 'apply');
}

function hiddenInput(string $prompt): string
{
    // Reject pipelines and require an interactive terminal for private input.
    // The child restores the previous settings before returning a private pipe.
    if (!stream_isatty(STDIN) || !stream_isatty(STDERR)) {
        throw new RuntimeException();
    }
    $read = <<<'BASH'
set -eu
[[ -t 0 ]] || exit 1
saved=$(stty -g)
trap 'stty "$saved"' EXIT
trap 'exit 1' HUP INT TERM
stty -echo
printf '%s ' "$1" >&2
IFS= read -r value
printf "%s" "$value"
BASH;
    $command = ['/bin/bash', '--noprofile', '--norc', '-c', $read, 'read-private', $prompt];
    $process = proc_open($command,
        [STDIN, ['pipe', 'w'], STDERR], $pipes, '/', ['PATH' => '/usr/bin:/bin']);
    if (!is_resource($process)) {
        throw new RuntimeException();
    }
    $value = stream_get_contents($pipes[1]);
    fclose($pipes[1]);
    fwrite(STDERR, PHP_EOL);
    if (proc_close($process) !== 0 || $value === false || $value === '') {
        throw new RuntimeException();
    }
    return $value;
}

function recoveredPassword(string $first, string $repeat): string
{
    if (!hash_equals($first, $repeat) || strlen($first) > 72
        || str_contains($first, "\0") || !preg_match('/\A.{5,}\z/us', $first)) {
        throw new RuntimeException();
    }
    return password_hash($first, PASSWORD_DEFAULT);
}

// Production maintenance must never update the retained pre-migration copy.
// The unprivileged password_audit.php still supports the read-only preflight.
function maintenanceSocket(string $target, bool $dedicated): string
{
    if ($target === 'dev' || $target === 'qa') {
        return '/run/mysqld/mysqld.sock';
    }
    if ($target !== 'prod' || !$dedicated) {
        throw new RuntimeException();
    }
    return '/run/applyweek-hsb/mysql.sock';
}

function maintenanceDatabase(array $request): PDO
{
    $marker = '/var/lib/applyweek-primary-ready';
    $socket = maintenanceSocket($request['target'], is_file($marker) && !is_link($marker)
        && fileowner($marker) === 0 && (fileperms($marker) & 0022) === 0);
    $secret = '';
    if ($request['target'] === 'prod') {
        $client = '/etc/applyweek-hsb/client.cnf';
        if (!is_file($client) || is_link($client) || fileowner($client) !== 0
            || (fileperms($client) & 0077) !== 0) {
            throw new RuntimeException();
        }
        $secret = parse_ini_file($client, true, INI_SCANNER_RAW)['client']['password'] ?? '';
        if (!is_string($secret) || $secret === '') {
            throw new RuntimeException();
        }
    }
    $db = new PDO('mysql:unix_socket=' . $socket . ';dbname=' . $request['schema'] . ';charset=utf8mb4',
        'root', $secret, [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION, PDO::ATTR_EMULATE_PREPARES => false]);
    $server = $db->query('SELECT @@server_id, DATABASE()')->fetch(PDO::FETCH_NUM);
    if ((int) $server[0] !== ($request['target'] === 'prod' ? 49002 : 1)
        || $server[1] !== $request['schema']) {
        throw new RuntimeException();
    }
    return $db;
}

function maintenancePlan(array $rows, array $request, array $owner): array
{
    $counts = passwordCounts($rows);
    $mode = $request['mode'];
    if ($counts['total'] !== $request['total'] || $mode === 'audit') {
        throw new RuntimeException();
    }
    if ($mode !== 'recover' && ($counts['eligible'] !== $request['eligible']
        || $counts['protected_crypt'] !== $request['protected'])) {
        throw new RuntimeException();
    }
    $selected = [];
    foreach ($rows as $row) {
        $type = passwordCategory($row['password']);
        if ($mode === 'recover') {
            $match = (string) $row['id'] === ($owner['id'] ?? '')
                && hash_equals($row['screenname'], $owner['name'] ?? '')
                && (eligiblePassword($type) || $type === 'locked');
        } elseif ($mode === 'lock-protected') {
            // Separate authorization for one ambiguous credential. Never bulk lock these.
            $match = $type === 'protected_crypt';
        } else {
            $match = $mode === 'lock' && eligiblePassword($type);
        }
        if ($match) {
            $selected[] = (int) $row['id'];
        }
    }
    $expected = $mode === 'lock' ? $request['eligible'] : 1;
    if ($expected < 1 || count($selected) !== $expected) {
        throw new RuntimeException();
    }
    return $selected;
}

function maintainPasswords(PDO $db, array $request, array $owner = []): array
{
    $apply = $request['apply'];
    $mode = $request['mode'];
    $mysql = $db->getAttribute(PDO::ATTR_DRIVER_NAME) === 'mysql';
    $select = 'SELECT id, screenname, password FROM users ORDER BY id';
    if ($mysql && $apply) {
        $db->exec('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ');
        $select .= ' FOR UPDATE';
    } elseif ($mysql) {
        $db->exec('SET TRANSACTION READ ONLY');
    }
    $db->beginTransaction();
    try {
        $rows = $db->query($select)->fetchAll(PDO::FETCH_ASSOC);
        $counts = passwordCounts($rows);
        if (!$apply) {
            $db->rollBack();
            if ($mode !== 'audit') {
                $counts['would_change'] = count(maintenancePlan($rows, $request, $owner));
            }
            return $counts;
        }
        $selected = maintenancePlan($rows, $request, $owner);
        $original = array_column($rows, 'password', 'id');
        $update = $db->prepare('UPDATE users SET password=? WHERE id=?');
        $revoke = $db->prepare('UPDATE sessions SET revoked_at=CURRENT_TIMESTAMP
            WHERE user_id=? AND revoked_at IS NULL');
        $remaining = $db->prepare('SELECT COUNT(*) FROM sessions WHERE user_id=? AND revoked_at IS NULL');
        $revoked = 0;
        foreach ($selected as $id) {
            if ($mode !== 'recover') {
                // Destroy the random secret. The marker also blocks password_verify.
                $new = LOCKED_PASSWORD_PREFIX . password_hash(bin2hex(random_bytes(32)), PASSWORD_DEFAULT);
            } else {
                $new = $owner['new_hash'] ?? '';
                if (passwordCategory($new) !== 'recognized') {
                    throw new RuntimeException();
                }
            }
            $update->execute([$new, $id]);
            if ($update->rowCount() !== 1) {
                throw new RuntimeException();
            }
            $original[$id] = $new;
            $revoke->execute([$id]);
            $revoked += $revoke->rowCount();
            $remaining->execute([$id]);
            if ((int) $remaining->fetchColumn() !== 0) {
                throw new RuntimeException();
            }
        }
        // Verify every stored value before commit, including untouched accounts.
        $after = $db->query($select)->fetchAll(PDO::FETCH_ASSOC);
        if (array_column($after, 'password', 'id') !== $original) {
            throw new RuntimeException();
        }
        $counts = passwordCounts($after);
        $counts['changed'] = count($selected);
        $counts['sessions_revoked'] = $revoked;
        $db->commit();
        return $counts;
    } catch (Throwable $error) {
        if ($db->inTransaction()) {
            $db->rollBack();
        }
        throw $error;
    }
}

if (defined('APPLYWEEK_MAINTENANCE_LIBRARY')) {
    return;
}
ini_set('display_errors', '0');
ini_set('log_errors', '0');
try {
    $request = maintenanceRequest(array_slice($argv, 1));
    $mode = $request['mode'];
    // Use the local DBA socket only. Refuse a standby or a nontransactional table.
    if (gethostname() !== 'it490server2' || posix_geteuid() !== 0) {
        throw new RuntimeException();
    }
    $db = maintenanceDatabase($request);
    $db->exec('SET lock_wait_timeout=8, innodb_lock_wait_timeout=8');
    $ready = $db->query("SELECT COUNT(*) FROM information_schema.tables
        WHERE table_schema=DATABASE() AND table_name IN ('users','sessions')
        AND engine='InnoDB' AND @@read_only=0 AND @@super_read_only=0")->fetchColumn();
    if ((int) $ready !== 2) {
        throw new RuntimeException();
    }
    $owner = [];
    if ($mode === 'recover') {
        $owner['id'] = hiddenInput('Verified account number');
        $owner['name'] = hiddenInput('Verified username');
    }
    if ($request['apply']) {
        $expected = $mode === 'lock' ? $request['eligible'] : 1;
        $prompt = ['lock' => 'LOCK', 'lock-protected' => 'LOCK PROTECTED', 'recover' => 'OWNER VERIFIED'];
        $phrase = $prompt[$mode] . " $argv[1] $expected";
        if (!hash_equals($phrase, hiddenInput("Type $phrase to confirm this authorized action"))) {
            throw new RuntimeException();
        }
        if ($mode === 'recover') {
            $owner['new_hash'] = recoveredPassword(hiddenInput('New password'), hiddenInput('Repeat password'));
        }
    }
    echo json_encode(maintainPasswords($db, $request, $owner),
        JSON_THROW_ON_ERROR), PHP_EOL;
} catch (InvalidArgumentException $error) {
    fwrite(STDERR, "Usage: php tools/password_maintenance.php dev|qa|prod [(lock|lock-protected) TOTAL ELIGIBLE PROTECTED | recover TOTAL] [--apply]\n");
    exit(2);
} catch (Throwable $error) {
    fwrite(STDERR, "Stopped. Check local access, counts, eligibility and confirmation. Rerun the read-only audit.\n");
    exit(1);
}
