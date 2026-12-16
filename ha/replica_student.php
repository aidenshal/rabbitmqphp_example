<?php
// Invoked only from a private node directory created by replica_lab.py.
declare(strict_types=1);

if (PHP_SAPI !== 'cli' || !preg_match('~^/tmp/aw-repl-[a-z0-9_]+$~D', __DIR__)
    || dirname(getcwd()) !== __DIR__ || !in_array(basename(getcwd()), ['A', 'B'], true)
    || @filetype('db.sock') !== 'socket') {
    exit(2);
}
require_once __DIR__ . '/login.php.inc';

function expect(bool $ok): void
{
    if (!$ok) {
        throw new RuntimeException('Unexpected student record');
    }
}

function decide(loginDB $db, string $token, string $job, string $status): void
{
    $reply = $db->updatePlanner(['type' => 'set_job_status', 'token' => $token,
                               'job_id' => $job, 'status' => $status]);
    expect($reply['ok'] === true);
}

$step = $argv[1] ?? '';
$connection = new mysqli('localhost', 'lab_worker', stream_get_contents(STDIN), 'login',
                         0, getcwd() . '/db.sock');
$db = new loginDB($connection);
// Like browser cookies, the two synthetic tokens travel with the student between writers.
$tokens = __DIR__ . '/sessions.json';
if ($step === 'signup-and-save') {
    $jobs = [];
    foreach (['101', '102'] as $id) {
        $jobs[] = ['job_id' => $id, 'business_title' => "Network intern $id",
                   'career_level' => 'Student', 'posting_type' => 'External'];
    }
    expect(($db->importJobs($jobs)['processed'] ?? 0) === 2);
    $sessions = [];
    foreach (['alex', 'sam'] as $name) {
        $password = bin2hex(random_bytes(20));
        expect($db->registerUser($name, $name, "$name@example.invalid", $password,
                                 'Student', 'network')['ok'] === true);
        $login = $db->validateLogin($name, $password);
        expect($login['ok'] === true);
        $sessions[$name] = $login['token'];
    }
    file_put_contents($tokens, json_encode($sessions, JSON_THROW_ON_ERROR));
    decide($db, $sessions['alex'], '101', 'saved');
}
$sessions = json_decode(file_get_contents($tokens), true, 4, JSON_THROW_ON_ERROR);
$alex = $db->getJobs($sessions['alex']);
$sam = $db->getJobs($sessions['sam']);
expect($alex['username'] === 'alex' && $sam['username'] === 'sam');
expect($alex['preferences'] === ['career_level' => 'Student', 'keywords' => 'network']);
expect(count($alex['jobs']) === 2 && $sam['plan'] === [] && $sam['history'] === []);
expect(count($sam['recommendations']) === 2);
if ($step === 'signup-and-save' || $step === 'resume-and-apply') {
    expect(array_column($alex['plan'], 'job_id') === ['101'] && $alex['history'] === []);
    if ($step === 'resume-and-apply') {
        decide($db, $sessions['alex'], '101', 'applied');
    }
} elseif ($step === 'check-history-and-logout') {
    expect($alex['plan'] === [] && array_column($alex['history'], 'job_id') === ['101']);
    expect($alex['history'][0]['status'] === 'applied');
    decide($db, $sessions['alex'], '102', 'dismissed');
    foreach ($sessions as $token) {
        expect($db->logoutSession($token)['ok'] === true);
        expect(($db->getJobs($token)['error'] ?? '') === 'unauthorized');
    }
} else {
    exit(2);
}
