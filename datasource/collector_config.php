<?php

// The existing production timer runs with no arguments.
function collectorOptions(array $args, string $root, string $home): array
{
    if ($args === ['--preview']) {
        return ['preview', null];
    }
    $targets = [
        '--dev' => ['dev', 'applyweek_dev', "$home/.config/applyweek/collector-dev.ini"],
        '--qa' => ['qa', 'applyweek_qa', "$home/.config/applyweek/collector-qa.ini"],
        '--prod' => ['prod', 'testhost', "$root/testRabbitMQ.ini"]
    ];
    $flag = $args[0] ?? '--prod';
    if (count($args) > 1 || !isset($targets[$flag])) {
        throw new InvalidArgumentException('Usage: collect_jobs.php [--preview|--dev|--qa|--prod]');
    }

    [$environment, $expected, $file] = $targets[$flag];
    $config = @parse_ini_file($file, true);
    $server = $config['testServer'] ?? [];
    if (($server['VHOST'] ?? '') !== $expected || ($server['QUEUE'] ?? '') !== 'testQueue') {
        throw new RuntimeException("Missing or mismatched $environment RabbitMQ settings.");
    }
    foreach (['BROKER_HOST', 'BROKER_PORT', 'USER', 'PASSWORD', 'EXCHANGE'] as $key) {
        if (!is_string($server[$key] ?? null) || $server[$key] === '') {
            throw new RuntimeException("Incomplete $environment RabbitMQ settings.");
        }
    }
    return [$environment, $file];
}
