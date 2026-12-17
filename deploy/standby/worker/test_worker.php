<?php
declare(strict_types=1);

// Real sealed client, worker and probe. Only the transport and app are in-memory.
if (PHP_SAPI !== 'cli' || extension_loaded('amqp') || !extension_loaded('sodium')) {
    fwrite(STDERR, "Use PHP CLI with sodium and without AMQP. Try php -n.\n");
    exit(2);
}
require_once __DIR__.'/live_worker.php';
require_once __DIR__.'/probe.php';

const AMQP_EXCLUSIVE = 4, AMQP_AUTODELETE = 8, AMQP_MANDATORY = 1, AMQP_NOPARAM = 0;
function check(bool $test, string $reason): void {
    if (!$test) throw new LogicException($reason);
}
function blocked(callable $run): void {
    try { $run(); } catch (RuntimeException $expected) { return; }
    throw new LogicException('Expected rejection');
}

class AMQPConnection {
    public function __construct(public array $config = []) {}
    public function connect(): void {}
    public function disconnect(): void {}
}
class AMQPChannel {
    public $ack, $nack, $returned;
    public bool $selected = false;
    public function __construct(public AMQPConnection $connection) {}
    public function confirmSelect(): void { $this->selected = true; }
    public function setConfirmCallback($yes, $no): void { $this->ack = $yes; $this->nack = $no; }
    public function setReturnCallback($fn): void { $this->returned = $fn; }
    public function waitForConfirm(float $timeout): void {
        check($timeout > 0 && $this->selected, 'bounded publisher confirms');
        if (AMQPExchange::$mode === 'timeout') throw new RuntimeException('timeout');
        if (AMQPExchange::$mode === 'return') ($this->returned)();
        $callback = AMQPExchange::$mode === 'nack' ? $this->nack : $this->ack;
        check($callback(1, false, false) === false, 'end wait loop');
        AMQPExchange::$events[] = 'confirm';
    }
}
class AMQPEnvelope {
    public bool $again = false;
    public array $headers = [];
    public function __construct(public string $body, public array $attributes) {}
    public function getBody(): string { return $this->body; }
    public function getUserId(): string { return $this->attributes['user_id']; }
    public function getReplyTo(): string { return $this->attributes['reply_to']; }
    public function getMessageId(): string { return $this->attributes['message_id']; }
    public function getCorrelationId(): string { return $this->attributes['correlation_id']; }
    public function getDeliveryTag(): int { return 11; }
    public function getRoutingKey(): string { return 'jobs'; }
    public function getExchangeName(): string { return 'applyweek.topic'; }
    public function getHeaders(): array { return $this->headers; }
    public function isRedelivery(): bool { return $this->again; }
}
class AMQPQueue {
    public function __construct(public AMQPChannel $channel) {}
    public function declareQueue(): void {}
    public function setFlags($flags): void {}
    public function getName(): string { return 'amq.gen-ONLYtest'; }
    public function consume(callable $fn, int $flags): void {
        check($fn(AMQPExchange::$reply, $this) === false, 'reply accepted');
    }
    public function ack(int $tag): void { AMQPExchange::$events[] = 'ack'; }
    public function reject(int $tag, int $flags): void {
        check($flags === AMQP_NOPARAM, 'no replay');
        AMQPExchange::$events[] = 'reject';
    }
}
class AMQPExchange {
    public static string $pair, $mode = 'success';
    public static array $events = [];
    public static AMQPEnvelope $request, $reply;
    public string $exchange;
    public function __construct(public AMQPChannel $channel) {}
    public function setName(string $exchange): void { $this->exchange = $exchange; }
    public function publish(string $body, string $route, int $flags, array $attributes): void {
        check($flags === AMQP_MANDATORY, 'mandatory');
        if ($this->exchange === 'applyweek.topic') {
            check($route === 'jobs' && !str_contains($body, 'planner_ready'), 'encrypted call');
            self::$request = new AMQPEnvelope($body, $attributes);
            deliver(self::$request);
        } else {
            check($this->exchange === '' && $route === 'amq.gen-ONLYtest', 'private reply route');
            check($attributes['user_id'] === 'aw_worker' && !str_contains($body, 'populated'),
                  'encrypted response');
            self::$events[] = 'reply';
            self::$reply = new AMQPEnvelope($body, $attributes);
        }
    }
}
function deliver(AMQPEnvelope $delivery): void {
    $connection = new AMQPConnection();
    $queue = new AMQPQueue(new AMQPChannel($connection));
    LiveWorker::handle($connection, $queue, $delivery, AMQPExchange::$pair, true,
        static function (array $request): array {
            AMQPExchange::$events[] = 'dispatch';
            check($request === ['type' => 'planner_ready'], 'Only planner_ready allowed');
            return ['ok' => true, 'planner' => 1, 'populated' => true];
        });
}

$permit = ['writer' => 49002, 'expires' => 501, 'epoch' => 9];
check(LiveWorker::validatePermit($permit, 49002, null, 500) === 9, 'initial permit');
check(LiveWorker::validatePermit($permit, 49002, 9, 500) === 9, 'matching permit');
blocked(fn() => LiveWorker::validatePermit($permit, 49003, 9, 500));
blocked(fn() => LiveWorker::validatePermit($permit, 49002, 9, 501));
blocked(fn() => LiveWorker::validatePermit($permit, 49002, 8, 500));
blocked(fn() => LiveWorker::validatePermit([], 49002, 9, 500));
$nonce = bin2hex(random_bytes(32));
$proof = ['mode' => 'active', 'nonce' => $nonce] + $permit;
$plain = ['ok' => true, 'planner' => 1, 'populated' => true];
check(servingProof($plain + ['serving' => $proof], $nonce, 500) ===
      ['mode' => 'active', 'writer' => 49002, 'epoch' => 9, 'expires' => 501],
      'proof accepted without disclosing the challenge');
blocked(fn() => servingProof($plain, $nonce, 500));
blocked(fn() => servingProof($plain + ['serving' => $proof], $nonce, 501));
foreach (['mode' => 'observe', 'nonce' => bin2hex(random_bytes(32)), 'writer' => 1,
          'epoch' => 0, 'expires' => '600'] as $field => $bad) {
    blocked(fn() => servingProof($plain + ['serving' => [$field => $bad] + $proof], $nonce, 500));
}
// These reject before constructing any database object.
blocked(fn() => LiveWorker::database(['socket' => '/run/applyweek-hsb/mysql.sock', 'user' => 'aw_prod_app'],
                                    49002, null, ['type' => 'planner_ready', 'serving_nonce' => $nonce]));
blocked(fn() => LiveWorker::database(['socket' => '/run/applyweek-hsb/mysql.sock', 'user' => 'aw_prod_app'],
                                    49002, null, ['type' => 'login']));
blocked(fn() => LiveWorker::database(['socket' => '/run/applyweek-receiver/db.sock', 'user' => 'aw_s3_app'],
                                    49003, null, ['type' => 'planner_ready']));

$dir = sys_get_temp_dir().'/aw-mock-'.bin2hex(random_bytes(10));
umask(0077);
check(mkdir($dir), 'test directory');
try {
    foreach (['rabbitMQLib.inc','testRabbitMQ.ini'] as $file) {
        $src = $file === 'testRabbitMQ.ini' ? $file.'.example' : $file;
        check(copy(__DIR__.'/../client/'.$src, $dir.'/'.$file), 'test client file');
    }
    AMQPExchange::$pair = sodium_crypto_box_keypair();
    file_put_contents($dir.'/client.json', json_encode([
        'user' => 'aw_web', 'password' => 'isolated-fixture',
        'worker_public' => bin2hex(sodium_crypto_box_publickey(AMQPExchange::$pair))
    ], JSON_THROW_ON_ERROR));
    check(checkPlanner($dir), 'end to end readiness');
    check(AMQPExchange::$events === ['dispatch','reply','confirm','ack','ack'], 'confirm before ack');
    $original = AMQPExchange::$request;
    AMQPExchange::$events = [];
    blocked(fn() => checkServing($dir));
    check(AMQPExchange::$events === ['reply','confirm','ack','ack'], 'observer refused the serving challenge');
    $first = LiveWorker::decode(AMQPExchange::$request, AMQPExchange::$pair, time());
    blocked(fn() => checkServing($dir));
    $second = LiveWorker::decode(AMQPExchange::$request, AMQPExchange::$pair, time());
    check($first['request']['serving_nonce'] !== $second['request']['serving_nonce'], 'fresh challenge');
    $wrongRole = clone AMQPExchange::$request;
    $wrongRole->attributes['user_id'] = 'aw_collector';
    blocked(fn() => LiveWorker::decode($wrongRole, AMQPExchange::$pair, time()));

    foreach (['user_id' => 'aw_logs', 'correlation_id' => str_repeat('a',32),
              'reply_to' => 'amq.gen-changed', 'message_id' => 'incorrect'] as $field => $bad) {
        $copy = clone $original;
        $copy->attributes[$field] = $bad;
        AMQPExchange::$events = [];
        deliver($copy);
        check(AMQPExchange::$events === ['reject'], 'rejected '.$field);
    }
    blocked(fn() => LiveWorker::decode($original, AMQPExchange::$pair, time()+30));
    foreach (['redelivered','count','corrupt'] as $kind) {
        $copy = clone $original;
        if ($kind === 'redelivered') $copy->again = true;
        if ($kind === 'count') $copy->headers['x-delivery-count'] = 1;
        if ($kind === 'corrupt') $copy->body = '{"v":1,"sealed":"ZGVtbw=="}';
        AMQPExchange::$events = [];
        deliver($copy);
        check(AMQPExchange::$events === ['reject'], $kind);
    }

    $client = new rabbitMQClient($dir.'/testRabbitMQ.ini', 'testServer');
    AMQPExchange::$events = [];
    check($client->send_request(['type' => 'register'], true) ===
          ['ok' => false, 'error' => 'observe_only'], 'refuse writes');
    check(AMQPExchange::$events === ['reply','confirm','ack','ack'], 'no write dispatch');
    $copy = clone AMQPExchange::$request;
    $copy->attributes['user_id'] = 'aw_collector';
    AMQPExchange::$events = [];
    deliver($copy);
    check(AMQPExchange::$events === ['reject'], 'wrong role');
    foreach (['nack','return','timeout'] as $mode) {
        AMQPExchange::$mode = $mode;
        AMQPExchange::$events = [];
        blocked(fn() => deliver($original));
        check(!in_array('ack', AMQPExchange::$events, true)
              && end(AMQPExchange::$events) === 'reject', 'unconfirmed reply '.$mode);
    }
} finally {
    foreach (['rabbitMQLib.inc','testRabbitMQ.ini','client.json'] as $file) {
        if (file_exists($dir.'/'.$file)) unlink($dir.'/'.$file);
    }
    rmdir($dir);
}
echo "PASS sealed RPC, planner probe, observer refusal, active proof, permit checks and manual acknowledgements.\n";
