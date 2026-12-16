<?php
// Ask through the configured vhost. Never print credentials or job records.
if (PHP_SAPI !== 'cli') {
    exit(2);
}
$env = $argv[1] ?? '';
if (!in_array($env, ['dev', 'qa'], true)) {
    exit(2);
}
$root = dirname(__DIR__);
// The client library includes get_host_info.inc relative to the current directory.
chdir($root);
$file = getenv('HOME')."/applyweek-$env-frontend/testRabbitMQ.ini";
try {
    $settings = parse_ini_file($file, true)['testServer'];
    if ($settings['VHOST'] !== 'applyweek_'.$env || $settings['QUEUE'] !== 'testQueue') {
        throw new RuntimeException();
    }
    require_once $root.'/path.inc';
    require_once $root.'/get_host_info.inc';
    require_once $root.'/rabbitMQLib.inc';
    $client = new rabbitMQClient($file, 'testServer');
    $reply = $client->send_request(['type'=>'planner_ready'], throwOnError: true);
    if (($reply['ok'] ?? false) !== true || ($reply['planner'] ?? null) !== 1) {
        throw new RuntimeException();
    }
    if (($reply['populated'] ?? false) !== true) {
        fwrite(STDERR, "Planner ready, but $env needs its first job import.\n");
        exit(3);
    }
    echo "PASS $env planner worker, schema and job import\n";
} catch (Throwable $e) {
    fwrite(STDERR, "Check the $env worker, migration and broker before changing the website.\n");
    exit(1);
}
