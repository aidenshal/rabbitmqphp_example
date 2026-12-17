<?php
declare(strict_types=1);

// Opt-in client for Production only. Use the site/collector's original request API.
final class rabbitMQClient
{
    private const HOSTS = ['100.86.240.7', '100.95.194.75', '100.86.153.21'];
    private string $user;
    private string $password;
    private string $recipient;

    public function __construct($machine, $server = 'rabbitMQ')
    {
        // Retain the existing INI as an environment check. Never take new routes from it.
        $ini = @parse_ini_file($machine, true, INI_SCANNER_RAW)['testServer'] ?? [];
        $target = [$ini['VHOST'] ?? '', $ini['QUEUE'] ?? ''];
        if ($server !== 'testServer' || !in_array($target, [
            ['testhost', 'testQueue'], ['applyweek_live', 'applyweek.requests']
        ], true)) {
            throw new RuntimeException('Expected Production messaging settings.');
        }

        // PHP resolves a library symlink before assigning __DIR__.
        $path = __DIR__.'/client.json';
        $mode = @fileperms($path);
        if ($mode === false || ($mode & 0027) !== 0 || !is_file($path) || is_link($path)) {
            throw new RuntimeException('Check private Production client permissions.');
        }
        $settings = json_decode((string) @file_get_contents($path), true, 4);
        if (!in_array($settings['user'] ?? '', ['aw_web', 'aw_collector'], true)
            || !is_string($settings['password'] ?? null) || $settings['password'] === ''
            || !is_string($settings['worker_public'] ?? null)
            || !preg_match('/\A[0-9a-f]{64}\z/', $settings['worker_public'])) {
            throw new RuntimeException('Invalid Production client settings.');
        }
        $this->user = $settings['user'];
        $this->password = $settings['password'];
        $this->recipient = hex2bin($settings['worker_public']);
    }

    private static function close(?AMQPConnection $connection): void
    {
        try {
            $connection?->disconnect();
        } catch (Throwable $ignored) {
            // Keep the original result even if closing the connection fails.
        }
    }

    private function open(): array
    {
        // Only connection and private reply queue setup are safe to retry here.
        foreach (self::HOSTS as $host) {
            $connection = null;
            try {
                $connection = new AMQPConnection([
                    'host' => $host, 'port' => 5678, 'vhost' => 'applyweek_live',
                    'login' => $this->user, 'password' => $this->password,
                    'connect_timeout' => 2, 'read_timeout' => 20, 'write_timeout' => 3
                ]);
                $connection->connect();
                $channel = new AMQPChannel($connection);
                $exchange = new AMQPExchange($channel);
                $exchange->setName('applyweek.topic');
                $queue = new AMQPQueue($channel);
                $queue->setFlags(AMQP_EXCLUSIVE | AMQP_AUTODELETE);
                $queue->declareQueue();
                if (!preg_match('/\Aamq\.gen-[a-zA-Z0-9_-]{1,200}\z/', (string) $queue->getName())) {
                    throw new RuntimeException('Invalid reply queue.');
                }
                return [$connection, $exchange, $queue];
            } catch (Throwable $unavailable) {
                self::close($connection);
            }
        }
        throw new RuntimeException('Could not prepare a Production request.');
    }

    private function seal(array $message, string $id, string $queue, string $pair): string
    {
        $input = json_encode([
            'id' => $id, 'issued' => time(), 'reply_to' => $queue,
            'reply_key' => bin2hex(sodium_crypto_box_publickey($pair)),
            'request' => $message
        ], JSON_THROW_ON_ERROR);
        $sealed = sodium_crypto_box_seal($input, $this->recipient);
        return json_encode(['v' => 1, 'sealed' => base64_encode($sealed)],
                           JSON_THROW_ON_ERROR | JSON_UNESCAPED_SLASHES);
    }

    private static function unseal(string $body, string $id, string $pair): array
    {
        $wrapper = json_decode($body, true, 4, JSON_THROW_ON_ERROR);
        if (($wrapper['v'] ?? null) !== 1 || !is_string($wrapper['sealed'] ?? null)) {
            throw new RuntimeException('Malformed Production envelope.');
        }
        $sealed = base64_decode($wrapper['sealed'], true);
        $plain = $sealed === false ? false : sodium_crypto_box_seal_open($sealed, $pair);
        if ($plain === false) {
            throw new RuntimeException('Invalid encrypted reply.');
        }
        $result = json_decode($plain, true, 64, JSON_THROW_ON_ERROR);
        if (($result['id'] ?? null) !== $id || !is_bool($result['response']['ok'] ?? null)) {
            throw new RuntimeException('Unexpected Production response.');
        }
        return $result['response'];
    }

    public function send_request($message, $throwOnError = false)
    {
        $connection = $pair = $response = null;
        $published = false;
        try {
            $type = $message['type'] ?? null;
            if (!is_string($type) || ($type !== 'planner_ready' &&
                ($this->user === 'aw_collector') !== ($type === 'import_jobs'))) {
                throw new RuntimeException('Wrong client role.');
            }
            $pair = sodium_crypto_box_keypair();
            $id = bin2hex(random_bytes(16));
            [$connection, $exchange, $queue] = $this->open();
            $name = $queue->getName();
            $body = $this->seal($message, $id, $name, $pair);
            // A dropped connection during publish leaves the outcome unknown.
            // Do not resubmit a registration, job action or import on another node.
            $published = true;
            $exchange->publish($body, 'jobs', AMQP_MANDATORY, [
                'content_type' => 'application/json', 'delivery_mode' => 2, 'expiration' => '15000',
                'user_id' => $this->user, 'message_id' => $id,
                'correlation_id' => $id, 'reply_to' => $name
            ]);
            $queue->consume(static function ($delivery, $replyQueue) use ($id, $pair, &$response) {
                if ($delivery->getCorrelationId() !== $id) {
                    throw new RuntimeException('Unexpected reply identifier.');
                }
                $response = self::unseal($delivery->getBody(), $id, $pair);
                $replyQueue->ack($delivery->getDeliveryTag());
                return false;
            }, AMQP_NOPARAM);
        } catch (Throwable $ignored) {
            // Logs and public pages never receive broker errors, credentials or messages.
        } finally {
            self::close($connection);
            if ($pair !== null) {
                sodium_memzero($pair);
            }
        }
        if ($response !== null) {
            return $response;
        }
        if ($throwOnError) {
            throw new RuntimeException($published ? 'Production request outcome unknown. Check before retrying.'
                                                   : 'Production request unavailable.');
        }
        return ['ok' => false, 'error' => 'server_error'];
    }
}
