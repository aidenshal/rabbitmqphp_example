<?php
// Synthetic corner cases for the isolated import test. No application configuration used.
define('AW_SEED_LIBRARY', true);
require __DIR__.'/receive.php';
umask(0077);
$t = '2026-01-01 12:34:56';
$rows = [
    'users'=>[['1', "Test ' student\n雪", 'example', 'example@example.invalid', 'placeholder', $t]],
    'sessions'=>[['9223372036854775808', '1', str_repeat('a', 64), $t, null, $t, null]],
    'applyweek_jobs'=>[['42', '{"title": "Sample"}', $t, null]],
    'applyweek_preferences'=>[['1', '', '']],
    'applyweek_actions'=>[['1', '42', 'saved', '2026-01-01', $t]]
];
$pair = sodium_crypto_box_keypair();
$payload = json_encode(['version'=>1,'source'=>'it490server2','schema'=>'login','tables'=>$rows], JSON_THROW_ON_ERROR);
$packet = sodium_crypto_box_seal($payload, sodium_crypto_box_publickey($pair));
$hash = hash('sha256', $packet);
ensure(openPackage($packet, $pair, $hash) === $rows);
saveNew($argv[1].'/private', $pair);
saveNew($argv[1].'/delivery', $packet);
echo $hash, "\n";
