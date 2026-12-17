<?php
declare(strict_types=1);
if (PHP_SAPI !== 'cli') exit(2);

function checkPlanner(string $dir): bool
{
    require_once $dir.'/rabbitMQLib.inc';
    $client = new rabbitMQClient($dir.'/testRabbitMQ.ini', 'testServer');
    $response = $client->send_request(['type' => 'planner_ready'], true);
    if (($response['ok'] ?? false) !== true || ($response['planner'] ?? null) !== 1
        || !is_bool($response['populated'] ?? null)) {
        throw new RuntimeException('Invalid planner response.');
    }
    return $response['populated'];
}

if (realpath($_SERVER['SCRIPT_FILENAME'] ?? '') === __FILE__) {
    ini_set('display_errors', '0');
    ini_set('log_errors', '0');
    try {
        if ($argc !== 2 || !str_starts_with($argv[1], '/') || !is_dir($argv[1])) exit(2);
        $jobs = checkPlanner($argv[1]);
        echo 'PASS planner_ready through the Production queue. Listings present ',
             ($jobs ? 'yes' : 'no'), ".\n";
    } catch (Throwable $error) {
        fwrite(STDERR, "HOLD could not verify the planner through the Production queue.\n");
        exit(1);
    }
}
