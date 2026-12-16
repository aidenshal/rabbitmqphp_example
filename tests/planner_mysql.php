<?php
// Run only against a disposable local MySQL instance, never an application database.
// php tests/planner_mysql.php /absolute/path/to/scratch.sock
declare(strict_types=1);

require_once __DIR__ . '/../login.php.inc';

function check(bool $condition, string $message): void
{
    if (!$condition) {
        throw new RuntimeException($message);
    }
}

function runMigration(mysqli $connection, string $filename): void
{
    $connection->multi_query(file_get_contents(__DIR__ . '/../sql/' . $filename));
    do {
        $result = $connection->store_result();
        if ($result) {
            $result->free();
        }
    } while ($connection->more_results() && $connection->next_result());
}

function ids(array $response, string $list): array
{
    $ids = array_column($response[$list], 'job_id');
    sort($ids);
    return $ids;
}

function account(loginDB $db, string $username): string
{
    $password = bin2hex(random_bytes(12));
    $created = $db->registerUser($username, $username, $username . '@example.invalid', $password);
    check($created['ok'], 'Create isolated student');
    $login = $db->validateLogin($username, $password);
    check($login['ok'], 'Validate student login');
    return $login['token'];
}

function decision(loginDB $db, string $token, string $id, string $status): array
{
    return $db->updatePlanner([
        'type' => 'set_job_status', 'token' => $token, 'job_id' => $id,
        'status' => $status, 'user_id' => 2 // Must never override the session.
    ]);
}

$socket = $argv[1] ?? '';
check(str_starts_with($socket, '/') && @filetype($socket) === 'socket',
    'Pass the absolute path to your scratch MySQL socket');
mysqli_report(MYSQLI_REPORT_ERROR | MYSQLI_REPORT_STRICT);
$conn = new mysqli('localhost', 'root', '', '', 0, $socket);
// Refuse to reuse an existing database. Cleanup only runs if creation succeeded.
$conn->query('CREATE DATABASE applyweek_planner_test CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci');
try {
    $conn->select_db('applyweek_planner_test');
    $conn->query('CREATE TABLE users (
        id INT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
        name VARCHAR(100), screenname VARCHAR(32) UNIQUE, email VARCHAR(254) UNIQUE,
        password VARCHAR(255)
    )');
    $conn->query('CREATE TABLE sessions (
        user_id INT UNSIGNED, token_hash CHAR(64) PRIMARY KEY, last_used_at DATETIME,
        expires_at DATETIME, revoked_at DATETIME NULL
    )');
    runMigration($conn, '001_applyweek_jobs.sql');
    $conn->query("INSERT INTO applyweek_jobs VALUES ('1', JSON_OBJECT(), '2000-01-01 00:00:00')");
    runMigration($conn, '002_planner.sql');
    runMigration($conn, '002_planner.sql');

    $db = new loginDB($conn);
    $a = account($db, 'planner_a');
    $b = account($db, 'planner_b');
    $created = $db->registerUser('Student', 'planner_c', 'c@example.invalid',
        'sample-only', 'Student', 'network');
    check($created['ok'], 'Save preferences during registration');
    $c = $db->validateLogin('planner_c', 'sample-only')['token'];
    check(!$db->registerUser('Bad', 'planner_d', 'd@example.invalid',
        'sample-only', 'Unexpected', '')['ok'], 'Reject bad preferences');
    $sample = [
        'posting_type' => 'External', 'career_level' => 'Entry-Level',
        'business_title' => 'Network technician', 'agency' => 'City IT'
    ];
    $jobs = [
        ['job_id' => '1'] + $sample,
        ['job_id' => '11'] + $sample,
        ['job_id' => '12', 'business_title' => 'Clerk', 'agency' => 'Network Services'] + $sample,
        ['job_id' => '13', 'career_level' => 'Student'] + $sample
    ];
    check(($db->importJobs($jobs)['processed'] ?? 0) === 4, 'Import sample jobs');
    check(ids($db->getJobs($c), 'recommendations') === ['13'], 'Student receives a different plan');
    check($db->getJobs($a)['recommendations'] === [], 'Defaults yield no suggestions');
    foreach ([$a, $b] as $token) {
        $saved = $db->updatePlanner([
            'type' => 'save_preferences', 'token' => $token,
            'career_level' => 'Entry-Level', 'keywords' => 'network'
        ]);
        check($saved['ok'], 'Save preferences');
        check(ids($db->getJobs($token), 'recommendations') === ['11', '12'], 'Exclude reimports');
    }

    check(decision($db, $a, '99', 'saved')['error'] === 'job_not_found', 'Reject unknown ID');
    check(decision($db, $a, '11', 'unknown')['error'] === 'invalid_request', 'Reject unknown state');
    check(decision($db, $a, '11', 'saved')['ok'], 'Save job');
    check(ids($db->getJobs($a), 'plan') === ['11'], 'Add to current week');
    check(decision($db, $a, '11', 'applied')['ok'], 'Mark applied');
    check(decision($db, $a, '12', 'dismissed')['ok'], 'Dismiss job');
    $jobs[1]['business_title'] = 'Network technician II';
    check($db->importJobs($jobs)['ok'], 'Refresh the same IDs');
    $result = $db->getJobs($a);
    check($result['plan'] === [] && $result['recommendations'] === [], 'Exclude handled jobs');
    check(ids($result, 'history') === ['11', '12'], 'Retain history across imports');
    check(in_array('Network technician II', array_column($result['history'], 'title'), true),
        'Refresh listing details');
    $other = $db->getJobs($b);
    check($other['history'] === [] && ids($other, 'recommendations') === ['11', '12'],
        'Students have separate plans');
    check(decision($db, $a, '12', 'clear')['ok'], 'Clear a decision');
    check(ids($db->getJobs($a), 'recommendations') === ['12'], 'Restore one suggestion');
    check($db->logoutSession($a)['ok'], 'Revoke session');
    check($db->getJobs($a)['error'] === 'unauthorized', 'Reject signed-out reads');
    check(decision($db, $a, '11', 'clear')['error'] === 'unauthorized', 'Reject signed-out writes');
    echo "PASS migrations, authentication, preferences, two-student isolation, imports and actions\n";
} finally {
    $conn->query('DROP DATABASE applyweek_planner_test');
}
