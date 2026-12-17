<?php
declare(strict_types=1);
if (PHP_SAPI !== 'cli') exit(2);

function plannerResponse(string $dir, ?string $nonce): array
{
    require_once $dir.'/rabbitMQLib.inc';
    $client = new rabbitMQClient($dir.'/testRabbitMQ.ini', 'testServer');
    $request = ['type' => 'planner_ready'];
    if ($nonce !== null) $request['serving_nonce'] = $nonce;
    $response = $client->send_request($request, true);
    if (($response['ok'] ?? false) !== true || ($response['planner'] ?? null) !== 1
        || !is_bool($response['populated'] ?? null)) {
        throw new RuntimeException('Invalid planner response.');
    }
    return $response;
}

function checkPlanner(string $dir): bool
{
    return plannerResponse($dir, null)['populated'];
}

function servingProof(array $response, string $nonce, int $now): array
{
    $proof = $response['serving'] ?? null;
    if (($response['ok'] ?? null) !== true || ($response['planner'] ?? null) !== 1
        || !is_bool($response['populated'] ?? null) || !is_array($proof)
        || ($proof['mode'] ?? null) !== 'active'
        || !is_string($proof['nonce'] ?? null) || !hash_equals($nonce, $proof['nonce'])
        || !in_array($proof['writer'] ?? null, [49002, 49003], true)
        || !is_int($proof['epoch'] ?? null) || $proof['epoch'] <= 0
        || !is_int($proof['expires'] ?? null) || $proof['expires'] <= $now) {
        throw new RuntimeException('No current serving proof.');
    }
    // Only the nonsecret role and lifetime reach the local health checker.
    return ['mode' => 'active', 'writer' => $proof['writer'],
            'epoch' => $proof['epoch'], 'expires' => $proof['expires']];
}

function checkServing(string $dir): array
{
    $nonce = bin2hex(random_bytes(32));
    $response = plannerResponse($dir, $nonce);
    return servingProof($response, $nonce, time());
}

if (realpath($_SERVER['SCRIPT_FILENAME'] ?? '') === __FILE__) {
    ini_set('display_errors', '0');
    ini_set('log_errors', '0');
    try {
        $serving = $argc === 3 && $argv[2] === '--serving';
        if ((!$serving && $argc !== 2) || !str_starts_with($argv[1], '/') || !is_dir($argv[1])) exit(2);
        if ($serving) {
            echo json_encode(checkServing($argv[1]), JSON_THROW_ON_ERROR), "\n";
            exit(0);
        }
        $jobs = checkPlanner($argv[1]);
        echo 'PASS planner_ready through the Production queue. Listings present ',
             ($jobs ? 'yes' : 'no'), ".\n";
    } catch (Throwable $error) {
        fwrite(STDERR, "HOLD could not verify the planner through the Production queue.\n");
        exit(1);
    }
}
