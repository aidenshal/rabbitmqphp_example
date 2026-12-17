<?php
declare(strict_types=1);

// Use the real wire format and receiver with synthetic rows and an ephemeral key.
define('AW_SEED_LIBRARY', true);
require __DIR__ . '/../deploy/replica/export.php';
require __DIR__ . '/../deploy/replica/receive.php';
ini_set('display_errors', 'stderr');

function mustReject(string $case, callable $attempt): void
{
    try {
        $attempt();
    } catch (RuntimeException $expected) {
        return;
    }
    throw new LogicException("Accepted invalid fixture: $case");
}

function encodeFixtures(array $tables): string
{
    return encodeSnapshot(static function (string $table, string $order) use ($tables): array {
        if ($order !== KEYS[$table]) {
            throw new LogicException("Different export and comparison order for $table");
        }
        return $tables[$table];
    });
}

$time = '2026-01-01 00:00:00';
$tables = [
    'users' => [['1', 'Zoë', 'demo', 'demo@example.invalid', 'fixture', $time]],
    'sessions' => [['18446744073709551615', '1', 'fake', $time, $time, $time, null]],
    'applyweek_jobs' => [['5', '{"name":"IT/QA"}', $time, $time], ['6', '{}', $time, $time]],
    'applyweek_preferences' => [['1', 'Student', '']],
    'applyweek_actions' => [],
];
$json = encodeFixtures($tables);
$expected = ['version'=>1, 'source'=>'it490server2', 'schema'=>'login', 'tables'=>$tables];
check($json === json_encode($expected, JSON_THROW_ON_ERROR | JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE));

$pair = sodium_crypto_box_keypair();
$public = sodium_crypto_box_publickey($pair);
$packet = sodium_crypto_box_seal($json, $public);
$digest = hash('sha256', $packet);
check(openPackage($packet, $pair, $digest) === $tables);
mustReject('wrong key', fn() => openPackage($packet, sodium_crypto_box_keypair(), $digest));
$packet[0] = $packet[0] ^ "\x01";
mustReject('wrong digest', fn() => openPackage($packet, $pair, $digest));
mustReject('corrupt seal', fn() => openPackage($packet, $pair, hash('sha256', $packet)));

$expected['schema'] = 'applyweek_qa';
$wrong = sodium_crypto_box_seal(json_encode($expected, JSON_THROW_ON_ERROR), $public);
mustReject('wrong schema', fn() => openPackage($wrong, $pair, hash('sha256', $wrong)));
$tables['applyweek_preferences'] = [['1', 'Student']];
mustReject('missing column', fn() => encodeFixtures($tables));
$tables['applyweek_preferences'] = [[1, 'Student', '']];
mustReject('numeric cell', fn() => encodeFixtures($tables));
$tables['applyweek_preferences'] = [['1', 'Student', str_repeat('x', MAX_PAYLOAD)]];
mustReject('oversized export', fn() => encodeFixtures($tables));
echo "PASS synthetic seed encoding, decryption, schema, integrity and size checks\n";
