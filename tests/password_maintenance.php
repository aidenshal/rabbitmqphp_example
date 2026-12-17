<?php
// Synthetic accounts only. No live credentials, TCP connections or config files.
define('APPLYWEEK_MAINTENANCE_LIBRARY', true);
require __DIR__ . '/../tools/password_maintenance.php';

function checkTest(bool $ok): void
{
    if (!$ok) {
        throw new RuntimeException('Password maintenance check failed.');
    }
}

function mustReject(callable $operation): void
{
    try {
        $operation();
    } catch (InvalidArgumentException|RuntimeException $error) {
        return;
    }
    throw new RuntimeException('An unsafe operation was accepted.');
}

function readUsers(PDO $db): array
{
    return $db->query('SELECT id,password FROM users ORDER BY id')->fetchAll(PDO::FETCH_KEY_PAIR);
}

function liveSessions(PDO $db): array
{
    return array_map('intval', $db->query('SELECT user_id FROM sessions WHERE revoked_at IS NULL
        ORDER BY user_id')->fetchAll(PDO::FETCH_COLUMN));
}

function labDatabase(array $args): PDO
{
    if (!$args) {
        $db = new PDO('sqlite::memory:');
        $db->exec('CREATE TABLE users (id INTEGER PRIMARY KEY, screenname TEXT, password TEXT)');
        $db->exec('CREATE TABLE sessions (user_id INTEGER, revoked_at TEXT)');
        return $db;
    }
    $socket = $args[0];
    checkTest(count($args) === 1 && posix_geteuid() !== 0
        && preg_match('#\A/tmp/aw-restore-[a-z0-9_]+/test\.sock\z#', $socket)
        && filetype($socket) === 'socket');
    $db = new PDO('mysql:unix_socket=' . $socket . ';charset=utf8mb4', 'root', '',
        [PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION, PDO::ATTR_EMULATE_PREPARES => false]);
    $info = $db->query('SELECT @@datadir,@@skip_networking,@@socket')->fetch(PDO::FETCH_NUM);
    checkTest($info[0] === dirname($socket) . '/data/' && (int) $info[1] === 1 && $info[2] === $socket);
    $db->exec('CREATE DATABASE password_lab');
    $db->exec('USE password_lab');
    $db->exec(file_get_contents(__DIR__ . '/../sql/000_accounts.sql'));
    return $db;
}

function testChanges(PDO $db): void
{
    mustReject(fn() => maintenanceSocket('prod', false));
    mustReject(fn() => maintenanceSocket('other', true));
    checkTest(maintenanceSocket('prod', true) === '/run/applyweek-hsb/mysql.sock');
    foreach (['dev', 'qa'] as $target) {
        checkTest(maintenanceSocket($target, true) === '/run/mysqld/mysqld.sock');
    }
    foreach (['prod --apply', 'prod lock 5 0 1', 'qa recover 0', 'dev lock 5 2',
        'prod lock-protected 6 2 2 --apply', 'prod lock 5 2 1 --wrong', 'other lock 5 2 1'] as $bad) {
        mustReject(fn() => maintenanceRequest(explode(' ', $bad)));
    }
    mustReject(fn() => recoveredPassword('short', 'other'));
    mustReject(fn() => recoveredPassword('tiny', 'tiny'));
    mustReject(fn() => recoveredPassword(str_repeat('a', 73), str_repeat('a', 73)));
    $bcrypt = password_hash('demo-only', PASSWORD_BCRYPT, ['cost' => 4]);
    foreach (['2a', '2b', '2x'] as $prefix) {
        $alternate = substr_replace($bcrypt, $prefix, 1, 2);
        checkTest(!eligiblePassword(passwordCategory($alternate)));
        checkTest(protectedSyntax($alternate) === 'bcrypt_variant');
    }
    checkTest(passwordCategory(null) === 'missing');
    checkTest(passwordCategory(str_repeat('f', 40)) === 'hex_40');
    checkTest(!eligiblePassword(passwordCategory('$6$synthetic')));
    $initial = [1 => $bcrypt, 2 => 'synthetic', 3 => str_repeat('c', 64), 4 => '',
        5 => str_repeat('b', 13), 6 => LOCKED_PASSWORD_PREFIX . $bcrypt];
    $mysql = $db->getAttribute(PDO::ATTR_DRIVER_NAME) === 'mysql';
    if ($mysql) {
        $insert = $db->prepare('INSERT INTO users (id,screenname,password,name,email) VALUES (?,?,?,?,?)');
        $session = $db->prepare('INSERT INTO sessions (user_id,token_hash,expires_at)
            VALUES (?, ?, "2037-01-01 00:00:00")');
    } else {
        $insert = $db->prepare('INSERT INTO users (id,screenname,password) VALUES (?,?,?)');
        $session = $db->prepare('INSERT INTO sessions (user_id) VALUES (?)');
    }
    foreach ($initial as $id => $stored) {
        $fields = [$id, 'fixture' . $id, $stored];
        $insert->execute($mysql ? [...$fields, 'Lab', "test$id@example.invalid"] : $fields);
        $session->execute($mysql ? [$id, hash('sha256', (string) $id)] : [$id]);
    }
    $run = fn(string $args, array $owner = []) =>
        maintainPasswords($db, maintenanceRequest(explode(' ', $args)), $owner);
    $before = $run('dev');
    checkTest($before['recognized'] === 1 && $before['eligible'] === 3
        && $before['protected_crypt'] === 1 && $before['locked'] === 1);
    foreach ($before as $count) {
        checkTest(is_int($count));
    }
    checkTest($run('dev lock 6 3 1')['would_change'] === 3);
    checkTest($run('dev lock-protected 6 3 1')['would_change'] === 1);
    foreach (['dev lock 6 2 1', 'dev lock 7 3 1', 'dev lock 6 3 0', 'dev lock-protected 6 2 1'] as $bad) {
        mustReject(fn() => $run($bad . ' --apply'));
    }
    // Fail on the last selected account after two password and session changes.
    $db->exec($mysql
        ? "CREATE TRIGGER fail_test BEFORE UPDATE ON users FOR EACH ROW BEGIN
           IF OLD.id=4 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='forced failure'; END IF; END"
        : "CREATE TRIGGER fail_test BEFORE UPDATE ON users WHEN OLD.id=4
           BEGIN SELECT RAISE(ABORT, 'forced failure'); END");
    mustReject(fn() => $run('dev lock 6 3 1 --apply'));
    checkTest(readUsers($db) === $initial && liveSessions($db) === [1, 2, 3, 4, 5, 6]);
    $db->exec('DROP TRIGGER fail_test');
    $result = $run('dev lock 6 3 1 --apply');
    checkTest($result['changed'] === 3 && $result['sessions_revoked'] === 3);
    $locked = readUsers($db);
    checkTest($locked[1] === $bcrypt && $locked[5] === $initial[5] && $locked[6] === $initial[6]);
    checkTest(count(array_unique($locked)) === 6 && liveSessions($db) === [1, 5, 6]);
    foreach ([2, 3, 4] as $id) {
        checkTest(passwordCategory($locked[$id]) === 'locked' && !password_verify('demo-only', $locked[$id]));
    }
    mustReject(fn() => $run('dev lock 6 3 1 --apply'));
    $result = $run('dev lock-protected 6 0 1 --apply');
    checkTest($result['changed'] === 1 && $result['locked'] === 5 && liveSessions($db) === [1, 6]);
    $new = recoveredPassword('synthetic-recovery', 'synthetic-recovery');
    $owner = ['id' => '2', 'name' => 'fixture2', 'new_hash' => $new];
    mustReject(fn() => $run('dev recover 6 --apply', ['id' => '1', 'name' => 'fixture1'] + $owner));
    mustReject(fn() => $run('dev recover 6 --apply', ['name' => 'other'] + $owner));
    checkTest($run('dev recover 6', $owner)['would_change'] === 1);
    $session->execute($mysql ? [2, hash('sha256', 'second')] : [2]);
    $result = $run('dev recover 6 --apply', $owner);
    $after = readUsers($db);
    checkTest($result['recognized'] === 2 && $result['sessions_revoked'] === 1
        && password_verify('synthetic-recovery', $after[2]) && $after[1] === $bcrypt
        && liveSessions($db) === [1, 6]);
    mustReject(fn() => $run('dev recover 6 --apply', $owner));
    echo "PASS aggregate audit, protected formats, dry runs, count guards, rollback, revocation and recovery\n";
}

testChanges(labDatabase(array_slice($argv, 1)));
