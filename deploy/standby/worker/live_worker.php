<?php
declare(strict_types=1);

// Installed next to the existing backend. Nothing runs when tests include this file.
if (PHP_SAPI !== 'cli') exit(2);

final class LiveWorker
{
    private const HOSTS = ['100.86.240.7', '100.95.194.75', '100.86.153.21'];
    private const SOCKETS = [
        '/run/applyweek-hsb/mysql.sock' => 49002,
        '/run/applyweek-receiver/db.sock' => 49003
    ];
    private const USERS = [49002 => 'aw_prod_app', 49003 => 'aw_s3_app'];
    private const CALLS = [
        'aw_web' => ['login', 'register', 'logout', 'validate_session', 'get_jobs',
                     'save_preferences', 'set_job_status', 'planner_ready'],
        'aw_collector' => ['import_jobs', 'planner_ready']
    ];

    private static function requireTrue(bool $condition): void
    {
        if (!$condition) throw new RuntimeException('Production worker check failed.');
    }

    // An active process can follow renewals of its own term, never a new election.
    public static function validatePermit(array $permit, int $writer, ?int $epoch, int $now): int
    {
        self::requireTrue(in_array($writer, [49002, 49003], true)
            && ($permit['writer'] ?? null) === $writer
            && is_int($permit['expires'] ?? null) && $permit['expires'] > $now
            && is_int($permit['epoch'] ?? null) && $permit['epoch'] > 0
            && ($epoch === null || $epoch === $permit['epoch']));
        return $permit['epoch'];
    }

    private static function permit(int $writer, ?int $epoch): array
    {
        $path = '/run/applyweek-ha/permit.json';
        clearstatcache(true, $path);
        self::requireTrue(!is_link($path) && is_file($path));
        $file = fopen($path, 'rb');
        try {
            $info = fstat($file);
            self::requireTrue($info['uid'] === 0 && ($info['mode'] & 0177777) === 0100644
                              && $info['size'] > 0 && $info['size'] <= 1024);
            $permit = json_decode(stream_get_contents($file, 1025), true, 4, JSON_THROW_ON_ERROR);
            self::validatePermit($permit, $writer, $epoch, time());
            return $permit;
        } finally {
            fclose($file);
        }
    }

    public static function decode(AMQPEnvelope $message, string $pair, int $now): array
    {
        // Broker validates user_id against the authenticated connection.
        $user = $message->getUserId();
        $id = $message->getCorrelationId();
        $queue = $message->getReplyTo();
        self::requireTrue(!$message->isRedelivery()
            && ($message->getHeaders()['x-delivery-count'] ?? 0) === 0
            && isset(self::CALLS[$user])
            && $message->getExchangeName() === 'applyweek.topic'
            && $message->getRoutingKey() === 'jobs'
            && is_string($id) && preg_match('/\A[0-9a-f]{32}\z/', $id)
            && $message->getMessageId() === $id
            && is_string($queue) && preg_match('/\Aamq\.gen-[a-zA-Z0-9_-]{1,200}\z/', $queue));
        $body = $message->getBody();
        self::requireTrue(strlen($body) <= 8 * 1024 * 1024);
        $envelope = json_decode($body, true, 4, JSON_THROW_ON_ERROR);
        self::requireTrue(($envelope['v'] ?? null) === 1 && is_string($envelope['sealed'] ?? null));
        $sealed = base64_decode($envelope['sealed'], true);
        self::requireTrue($sealed !== false);
        $plain = sodium_crypto_box_seal_open($sealed, $pair);
        self::requireTrue($plain !== false);
        $call = json_decode($plain, true, 64, JSON_THROW_ON_ERROR);
        self::requireTrue(($call['id'] ?? null) === $id && ($call['reply_to'] ?? null) === $queue
            && is_int($call['issued'] ?? null) && $call['issued'] >= $now - 15
            && $call['issued'] <= $now + 5
            && is_string($call['reply_key'] ?? null)
            && preg_match('/\A[0-9a-f]{64}\z/', $call['reply_key'])
            && is_array($call['request'] ?? null)
            && in_array($call['request']['type'] ?? null, self::CALLS[$user], true));
        if (array_key_exists('serving_nonce', $call['request'])) {
            self::requireTrue($user === 'aw_web' && $call['request']['type'] === 'planner_ready'
                && is_string($call['request']['serving_nonce'])
                && preg_match('/\A[0-9a-f]{64}\z/', $call['request']['serving_nonce']));
        }
        // Reject invalid/low-order public keys before touching the database.
        sodium_crypto_box_seal('', hex2bin($call['reply_key']));
        return $call;
    }

    private static function reply(AMQPConnection $connection, array $call, array $response): void
    {
        self::requireTrue(is_bool($response['ok'] ?? null));
        $json = json_encode(['id' => $call['id'], 'response' => $response], JSON_THROW_ON_ERROR);
        $sealed = sodium_crypto_box_seal($json, hex2bin($call['reply_key']));
        $body = json_encode(['v' => 1, 'sealed' => base64_encode($sealed)],
                            JSON_THROW_ON_ERROR | JSON_UNESCAPED_SLASHES);

        // One reply per channel. A mandatory return can be followed by a positive
        // publisher confirm, so a returned message always counts as a failure.
        $channel = new AMQPChannel($connection);
        $channel->confirmSelect();
        $confirmed = $returned = false;
        $channel->setConfirmCallback(
            static function () use (&$confirmed): bool { $confirmed = true; return false; },
            static function (): bool { return false; }
        );
        $channel->setReturnCallback(
            static function () use (&$returned): bool { $returned = true; return true; }
        );
        $exchange = new AMQPExchange($channel);
        $exchange->setName('');
        $exchange->publish($body, $call['reply_to'], AMQP_MANDATORY, [
            'user_id' => 'aw_worker', 'content_type' => 'application/json',
            'correlation_id' => $call['id'], 'message_id' => $call['id'], 'expiration' => '15000'
        ]);
        $channel->waitForConfirm(3.0);
        self::requireTrue($confirmed && !$returned);
    }

    public static function handle(AMQPConnection $connection, AMQPQueue $queue,
                                  AMQPEnvelope $message, string $pair,
                                  bool $observe, callable $dispatch): void
    {
        $tag = $message->getDeliveryTag();
        try {
            $call = self::decode($message, $pair, time());
        } catch (Throwable $error) {
            $queue->reject($tag, AMQP_NOPARAM);
            error_log('ApplyWeek rejected an invalid, expired or redelivered request.');
            return;
        }

        try {
            $request = $call['request'];
            $response = $observe && ($request['type'] !== 'planner_ready'
                                     || array_key_exists('serving_nonce', $request))
                ? ['ok' => false, 'error' => 'observe_only']
                : $dispatch($request);
            self::reply($connection, $call, $response);
        } catch (Throwable $error) {
            // A commit could already have happened. Do not requeue or retry it.
            // A connection loss here will lead to a redelivery rejected by decode().
            $queue->reject($tag, AMQP_NOPARAM);
            throw new RuntimeException('Unknown dispatch or reply outcome.');
        }
        $queue->ack($tag);
    }

    private static function connect(array $settings): AMQPConnection
    {
        foreach (self::HOSTS as $host) {
            try {
                $connection = new AMQPConnection([
                    'host' => $host, 'port' => 5678, 'vhost' => 'applyweek_live',
                    'login' => $settings['user'], 'password' => $settings['password'],
                    'connect_timeout' => 2, 'read_timeout' => 10,
                    'write_timeout' => 3, 'heartbeat' => 10
                ]);
                $connection->connect();
                return $connection;
            } catch (Throwable $error) {
                unset($connection);
            }
        }
        throw new RuntimeException('Production broker unavailable.');
    }

    public static function database(array $settings, int $writer, ?int $epoch, array $request): array
    {
        $ready = ($request['type'] ?? null) === 'planner_ready';
        $serving = array_key_exists('serving_nonce', $request);
        self::requireTrue((self::SOCKETS[$settings['socket']] ?? null) === $writer
            && ($settings['user'] ?? null) === self::USERS[$writer]
            && ($epoch !== null || ($ready && !$serving && $writer === 49002))
            && (!$serving || $ready));
        $db = mysqli_init();
        $db->options(MYSQLI_OPT_CONNECT_TIMEOUT, 3);
        $db->options(MYSQLI_OPT_READ_TIMEOUT, 8);
        $db->real_connect('localhost', $settings['user'], $settings['password'],
                          'login', 0, $settings['socket']);
        try {
            if ($ready) $db->begin_transaction(MYSQLI_TRANS_START_READ_ONLY);
            $actual = $db->query('SELECT @@server_id, @@read_only, @@super_read_only,
                                  @@log_bin, DATABASE(), CURRENT_USER()')->fetch_row();
            self::requireTrue($actual === [(string) $writer, '0', '0', '1', 'login',
                                          $settings['user'].'@localhost']);
            $app = new loginDB($db);
            // Even get_jobs updates a session. Check every active request.
            if ($epoch !== null) self::permit($writer, $epoch);
            $response = dispatchRequest($request, $app);
            if ($ready) $db->rollback();
            if ($serving) {
                // A permit can expire during the query. Recheck the same writer
                // and term before returning this private one-use challenge.
                self::requireTrue($epoch !== null && ($response['ok'] ?? null) === true
                                  && ($response['planner'] ?? null) === 1);
                $grant = self::permit($writer, $epoch);
                $response['serving'] = ['mode' => 'active', 'nonce' => $request['serving_nonce'],
                    'writer' => $writer, 'epoch' => $epoch, 'expires' => $grant['expires']];
            }
            return $response;
        } finally {
            $db->close();
        }
    }

    public static function run(bool $observe): void
    {
        $dir = getenv('CREDENTIALS_DIRECTORY');
        self::requireTrue(is_string($dir) && str_starts_with($dir, '/') && is_dir($dir));
        $settings = json_decode(file_get_contents($dir.'/worker.json'), true, 4, JSON_THROW_ON_ERROR);
        $database = parse_ini_file($dir.'/database.ini', false, INI_SCANNER_RAW);
        self::requireTrue(($settings['user'] ?? '') === 'aw_worker'
            && is_string($settings['password'] ?? null) && $settings['password'] !== ''
            && is_string($settings['worker_key'] ?? null)
            && preg_match('/\A[0-9a-f]{128}\z/', $settings['worker_key'])
            && !empty($database['user']) && !empty($database['password'])
            && ($database['database'] ?? null) === 'login' && isset(self::SOCKETS[$database['socket'] ?? '']));
        $pair = hex2bin($settings['worker_key']);
        self::requireTrue(hash_equals(sodium_crypto_box_publickey($pair),
            sodium_crypto_box_publickey_from_secretkey(sodium_crypto_box_secretkey($pair))));
        $writer = self::SOCKETS[$database['socket']];
        $epoch = $observe ? null : self::permit($writer, null)['epoch'];
        $dispatch = static fn(array $request): array => self::database($database, $writer, $epoch, $request);
        $ready = $dispatch(['type' => 'planner_ready']);
        self::requireTrue(($ready['ok'] ?? null) === true && ($ready['planner'] ?? null) === 1);

        $connection = self::connect($settings);
        $queue = new AMQPQueue(new AMQPChannel($connection));
        $queue->setName('applyweek.requests');
        echo $observe ? "PASS observe-only worker ready. Only planner_ready can reach MySQL.\n"
                      : "PASS active worker checked its database and writer permit.\n";
        while (true) {
            // Poll with manual acknowledgements so an expired owner stops fetching.
            if (!$observe) self::permit($writer, $epoch);
            $message = $queue->get(AMQP_NOPARAM);
            if ($message === null || $message === false) {
                usleep(250000);
                continue;
            }
            self::handle($connection, $queue, $message, $pair, $observe, $dispatch);
        }
    }
}

if (realpath($_SERVER['SCRIPT_FILENAME'] ?? '') === __FILE__) {
    if ($argc !== 2 || !in_array($argv[1], ['--observe', '--active'], true)) {
        fwrite(STDERR, "Choose --observe or --active explicitly.\n");
        exit(2);
    }
    ini_set('display_errors', '0');
    ini_set('log_errors', '0');
    try {
        // Its CLI listener is guarded by SCRIPT_FILENAME. Use only its dispatcher.
        require_once __DIR__.'/testRabbitMQServer.php';
        mysqli_report(MYSQLI_REPORT_ERROR | MYSQLI_REPORT_STRICT);
        LiveWorker::run($argv[1] === '--observe');
    } catch (Throwable $error) {
        fwrite(STDERR, "HOLD Production worker stopped. Check role, database, broker and reply path.\n");
        exit(1);
    }
}
