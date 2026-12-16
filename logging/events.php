<?php
// Never include SQL, request bodies, session tokens or exception messages.
function applyweekEvent(string $event, string $file): void
{
    try {
        $config = @parse_ini_file($file, true);
        $mq = $config['testServer'] ?? [];
        $names = ['applyweek_dev' => 'dev', 'applyweek_qa' => 'qa', 'testhost' => 'prod'];
        $environment = $names[$mq['VHOST'] ?? ''] ?? null;
        if (!$environment || !preg_match('/^[a-z_]{3,60}$/D', $event)) {
            error_log('ApplyWeek event missing a valid destination.');
            return;
        }

        $record = json_encode([
            'event_id' => bin2hex(random_bytes(16)),
            'environment' => $environment,
            'event' => $event,
            'source_host' => gethostname(),
            'timestamp' => gmdate('c')
        ], JSON_THROW_ON_ERROR);
        // Local journal evidence remains even when the broker is unavailable.
        error_log($record);

        $connection = new AMQPConnection([
            'host' => $mq['BROKER_HOST'], 'port' => (int) $mq['BROKER_PORT'],
            'vhost' => $mq['VHOST'], 'login' => $mq['USER'], 'password' => $mq['PASSWORD'],
            'connect_timeout' => 2, 'read_timeout' => 2, 'write_timeout' => 2
        ]);
        $connection->connect();
        try {
            $exchange = new AMQPExchange(new AMQPChannel($connection));
            $exchange->setName('');
            $exchange->publish($record, 'applyweek.errors', AMQP_NOPARAM, ['delivery_mode' => 2]);
        } finally {
            $connection->disconnect();
        }
    } catch (Throwable $error) {
        // Telemetry must never change the result of a signup or an import.
        error_log('ApplyWeek event forwarding failed.');
    }
}
