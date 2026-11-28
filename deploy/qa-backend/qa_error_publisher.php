<?php

function publishQaRegistrationDuplicate(): void
{
    try {
        $config = parse_ini_file(__DIR__ . '/testRabbitMQ.ini', true, INI_SCANNER_RAW);
        $mq = $config['testServer'] ?? [];

        if (($mq['VHOST'] ?? '') !== 'applyweek_qa' ||
            ($mq['USER'] ?? '') !== 'applyweek_qa_app') {
            throw new RuntimeException('Unexpected QA configuration');
        }

        $connection = new AMQPConnection([
            'host'            => $mq['BROKER_HOST'],
            'port'            => (int) $mq['BROKER_PORT'],
            'login'           => $mq['USER'],
            'password'        => $mq['PASSWORD'],
            'vhost'           => $mq['VHOST'],
            'connect_timeout' => 2,
            'read_timeout'    => 2,
            'write_timeout'   => 2,
        ]);
        $connection->connect();

        try {
            $channel = new AMQPChannel($connection);
            $exchange = new AMQPExchange($channel);
            $exchange->setName('');
            $exchange->publish(json_encode([
                'event'       => 'registration_duplicate',
                'environment' => 'qa',
                'source_host' => gethostname(),
                'timestamp'   => gmdate('c'),
            ], JSON_THROW_ON_ERROR), 'applyweek.errors');
        } finally {
            $connection->disconnect();
        }
    } catch (Throwable $error) {
        error_log('QA could not publish registration_duplicate');
    }
}
