<?php

function publishProdRegistrationDuplicate(): void
{
    try {
        $config = parse_ini_file(__DIR__ . '/testRabbitMQ.ini', true, INI_SCANNER_RAW);
        $mq = $config['testServer'] ?? [];

        if (($mq['VHOST'] ?? '') !== 'testhost' ||
            ($mq['USER'] ?? '') !== 'test') {
            throw new RuntimeException('Unexpected Production configuration');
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
                'environment' => 'prod',
                'source_host' => gethostname(),
                'timestamp'   => gmdate('c'),
            ], JSON_THROW_ON_ERROR), 'applyweek.errors');
        } finally {
            $connection->disconnect();
        }
    } catch (Throwable $error) {
        error_log(sprintf(
   	    'Production could not publish registration_duplicate [%s]: %s',
    	    get_class($error),
    	    $error->getMessage()
	));
    }
}
