<?php
// Each vhost has a fanout exchange and one single-snapshot queue per destination.
if (PHP_SAPI !== 'cli') {
    exit(1);
}
try {
    $hosts = ['dev' => 'applyweek_dev', 'qa' => 'applyweek_qa', 'prod' => 'testhost'];
    $env = $argv[1] ?? '';
    $role = ['it490server' => 'web', 'it490server2' => 'worker',
             'it490server3' => 'source', 'it490server4' => 'collector'][explode('.', gethostname())[0]] ?? '';
    if (!isset($hosts[$env]) || !$role) {
        throw new RuntimeException();
    }
    $source = $role === 'source';
    $file = $source ? getenv('HOME').'/.config/applyweek/snapshot.password'
                    : '/etc/applyweek/snapshot.password';
    $conn = new AMQPConnection([
        'host' => $source ? '127.0.0.1' : '100.95.194.75', 'port' => 5672,
        'login' => 'aw_copy_'.$role, 'password' => trim(file_get_contents($file)),
        'vhost' => $hosts[$env], 'connect_timeout' => 4, 'read_timeout' => 8, 'write_timeout' => 5
    ]);
    $conn->connect();
    $channel = new AMQPChannel($conn);
    if ($source) {
        $data = file_get_contents("/var/log/applyweek/$env/events.jsonl");
        if ($data === false || strlen($data) > 2000000 || ($data !== '' && !str_ends_with($data, "\n"))) {
            throw new RuntimeException();
        }
        foreach (explode("\n", rtrim($data, "\n")) as $line) {
            if ($line === '') continue;
            $record = json_decode($line, true, 32, JSON_THROW_ON_ERROR);
            $allowed = ['event_id', 'environment', 'received_at', 'event', 'source_host', 'timestamp'];
            if (($record['environment'] ?? '') !== $env || array_diff(array_keys($record), $allowed)) {
                throw new RuntimeException();
            }
        }
        $exchange = new AMQPExchange($channel);
        $exchange->setName('applyweek.snapshots');
        $exchange->publish($data, '', AMQP_NOPARAM, ['delivery_mode' => 2]);
        echo "Published $env log snapshot, ".strlen($data)." bytes\n";
    } else {
        $queue = new AMQPQueue($channel);
        $queue->setName('applyweek.copy.'.$role);
        // Each minute brings a complete copy. A failed write recovers on the next tick.
        $delivery = $queue->get(AMQP_AUTOACK);
        if (!$delivery) {
            $conn->disconnect();
            exit(3);
        }
        echo $delivery->getBody();
    }
    $conn->disconnect();
} catch (Throwable $error) {
    fwrite(STDERR, "Snapshot failed for ".($env ?? 'unknown').". Check the broker, log format and access.\n");
    exit(1);
}
