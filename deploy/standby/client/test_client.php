<?php
declare(strict_types=1);

// Run php -n test_client.php. All AMQP objects below are in-memory doubles.
if (PHP_SAPI !== 'cli' || extension_loaded('amqp') || !extension_loaded('sodium')) {
    fwrite(STDERR, "Requires PHP CLI with sodium and without AMQP. Try php -n.\n");
    exit(2);
}
const AMQP_EXCLUSIVE = 4, AMQP_AUTODELETE = 8, AMQP_MANDATORY = 1, AMQP_NOPARAM = 0;

function check($ok, string $why): void {
    if (!$ok) throw new RuntimeException($why);
}

class AMQPConnection {
    public static array $hosts = [];
    public static int $closed = 0;
    public static string $user;
    public function __construct(array $options) {
        self::$hosts[] = $options['host'];
        self::$user = $options['login'];
        check($options['vhost'] === 'applyweek_live' && $options['port'] === 5678, 'endpoint');
    }
    public function connect(): void {}
    public function disconnect(): void { ++self::$closed; }
}
class AMQPChannel { public function __construct(AMQPConnection $connection) {} }
class AMQPExchange {
    public static string $pair, $sealed, $mode = 'good';
    public static array $input, $attributes;
    public static int $published = 0;
    public function __construct(AMQPChannel $channel) {}
    public function setName(string $name): void { check($name === 'applyweek.topic', 'exchange'); }
    public function publish($body, $key, $flags, $attributes): void {
        ++self::$published;
        self::$sealed = $body;
        if (self::$mode === 'ambiguous') throw new RuntimeException('private error');
        check($key === 'jobs' && $flags === AMQP_MANDATORY && $attributes['delivery_mode'] === 2, 'route');
        check($attributes['user_id'] === AMQPConnection::$user && $attributes['expiration'] === '15000', 'headers');
        self::$attributes = $attributes;
        $wire = json_decode($body, true, 4, JSON_THROW_ON_ERROR);
        check($wire['v'] === 1, 'envelope version');
        $raw = sodium_crypto_box_seal_open(base64_decode($wire['sealed'], true), self::$pair);
        self::$input = json_decode($raw, true, 32, JSON_THROW_ON_ERROR);
        check(preg_match('/^[a-f0-9]{32}$/D', self::$input['id'])
              && self::$input['id'] === $attributes['correlation_id']
              && self::$input['id'] === $attributes['message_id'], 'ID');
        check(self::$input['reply_to'] === $attributes['reply_to']
              && self::$input['reply_to'] === 'amq.gen-fixture', 'reply destination');
        check(is_int(self::$input['issued']) && abs(time()-self::$input['issued']) < 5, 'timestamp');
    }
}
class AMQPQueue {
    public static int $acks = 0;
    public function __construct(AMQPChannel $channel) {}
    public function setFlags(int $flags): void { check($flags === 12, 'ephemeral callback'); }
    public function declareQueue(): void {}
    public function getName(): string { return 'amq.gen-fixture'; }
    public function getDeliveryTag(): int { return 1; }
    public function getCorrelationId(): string {
        return AMQPExchange::$mode === 'outer' ? 'wrong' : AMQPExchange::$attributes['correlation_id'];
    }
    public function getBody(): string {
        $in = AMQPExchange::$input;
        $id = AMQPExchange::$mode === 'inner' ? 'wrong' : $in['id'];
        $value = ['id'=>$id, 'response'=>['ok'=>true, 'token'=>'fake-session']];
        $key = hex2bin($in['reply_key']);
        $sealed = sodium_crypto_box_seal(json_encode($value, JSON_THROW_ON_ERROR), $key);
        if (AMQPExchange::$mode === 'tamper') $sealed[50] = $sealed[50] ^ "\x01";
        return json_encode(['v'=>1, 'sealed'=>base64_encode($sealed)], JSON_THROW_ON_ERROR);
    }
    public function consume(callable $callback, int $flags): void {
        if (AMQPExchange::$mode === 'timeout') throw new RuntimeException('private timeout');
        check($callback($this, $this) === false, 'finish');
    }
    public function ack(int $id): void { check($id === 1, 'ack id'); ++self::$acks; }
}

$dir = sys_get_temp_dir().'/aw-client-'.bin2hex(random_bytes(12));
umask(0077);
mkdir($dir);
try {
    copy(__DIR__.'/rabbitMQLib.inc', $dir.'/lib.inc');
    symlink($dir.'/lib.inc', $dir.'/client.inc');
    require $dir.'/client.inc';
    AMQPExchange::$pair = sodium_crypto_box_keypair();
    $settings = ['user'=>'aw_web', 'password'=>'fixture',
                 'worker_public'=>bin2hex(sodium_crypto_box_publickey(AMQPExchange::$pair))];
    $config = $dir.'/client.json';
    file_put_contents($config, json_encode($settings));
    $ini = __DIR__.'/testRabbitMQ.ini.example';
    $client = new rabbitMQClient($ini, 'testServer');
    $request = ['type'=>'login', 'password'=>'DO-NOT-FORWARD-PLAINTEXT'];
    $response = $client->send_request($request, throwOnError: true);
    check($response === ['ok'=>true,'token'=>'fake-session'] && AMQPExchange::$input['request'] === $request, 'reply');
    check(!str_contains(AMQPExchange::$sealed, $request['password']), 'plaintext');
    $first = AMQPExchange::$input;
    $client->send_request(['type'=>'planner_ready'], true);
    check(AMQPExchange::$input['reply_key'] !== $first['reply_key'] &&
          AMQPExchange::$input['id'] !== $first['id'], 'fresh keys');
    check(AMQPQueue::$acks === 2, 'confirmed reply');
    foreach (['outer','inner','tamper','ambiguous','timeout'] as $mode) {
        AMQPExchange::$mode = $mode;
        $count = AMQPExchange::$published;
        $stopped = false;
        try {
            $client->send_request($request, true);
        } catch (RuntimeException $failure) {
            $stopped = str_contains($failure->getMessage(), 'outcome unknown')
                       && $failure->getPrevious() === null;
        }
        check($stopped && AMQPExchange::$published === $count+1 && AMQPQueue::$acks === 2, $mode);
    }
    check(count(AMQPConnection::$hosts) === AMQPConnection::$closed, 'connection cleanup');
    AMQPExchange::$mode = 'good';
    $count = AMQPExchange::$published;
    check(!$client->send_request(['type'=>'import_jobs'])['ok'] && AMQPExchange::$published === $count, 'web role');
    $settings['user'] = 'aw_collector';
    file_put_contents($config, json_encode($settings));
    $collector = new rabbitMQClient($ini, 'testServer');
    check($collector->send_request(['type'=>'import_jobs', 'jobs'=>[]], true)['ok'], 'collector');
    check(!$collector->send_request($request)['ok'], 'collector role');
    file_put_contents($dir.'/dev.ini', "[testServer]\nVHOST=applyweek_dev\nQUEUE=testQueue\n");
    $rejected = false;
    try { new rabbitMQClient($dir.'/dev.ini', 'testServer'); }
    catch (RuntimeException $expected) { $rejected = true; }
    check($rejected, 'reject Dev');
    echo "PASS sealed web and collector requests, private replies, role checks, correlation and no write replay.\n";
} finally {
    foreach (glob($dir.'/*') as $path) unlink($path);
    rmdir($dir);
}
