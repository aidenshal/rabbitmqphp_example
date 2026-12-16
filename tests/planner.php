<?php
// Run with php tests/planner.php. No broker, accounts or database required.
declare(strict_types=1);

require_once __DIR__ . '/../planner.php.inc';

function check(bool $condition, string $message): void
{
    if (!$condition) {
        throw new RuntimeException($message);
    }
}

function posting(string $id, string $first, string $status = '', string $week = ''): array
{
    return [
        'job_id' => $id,
        'data' => json_encode([
            'business_title' => 'Network Support',
            'career_level' => 'Entry-Level',
            'agency' => 'City Services'
        ]),
        'collected_at' => '2026-03-08 16:00:00',
        'first_collected_at' => $first,
        'status' => $status,
        'week_start' => $week,
        'updated_at' => $status === '' ? '' : $first
    ];
}

check(WeeklyPlanner::cleanPreferences('Other', '') === null, 'Reject unknown levels');
check(WeeklyPlanner::cleanPreferences('', []) === null, 'Reject non-text keywords');
check(WeeklyPlanner::cleanPreferences('', str_repeat('ë', 120)) !== null, 'Count Unicode characters');
check(WeeklyPlanner::cleanPreferences('', str_repeat('a', 121)) === null, 'Enforce length');
check(WeeklyPlanner::cleanPreferences('', "a\nb") === null, 'Reject control characters');

// This New York week includes the switch to daylight saving time on March 8.
$monday = WeeklyPlanner::monday(new DateTimeImmutable('2026-03-09 03:59:59 UTC'));
check($monday->format('Y-m-d H:i:s P') === '2026-03-02 00:00:00 -05:00', 'Sunday belongs to prior week');
$next = WeeklyPlanner::monday(new DateTimeImmutable('2026-03-09 04:00:00 UTC'));
check($next->format('Y-m-d H:i:s P') === '2026-03-09 00:00:00 -04:00', 'Monday rollover');

$rows = [
    posting('1', '2026-03-02 04:59:59'),
    posting('2', '2026-03-02 05:00:00'),
    posting('3', '2026-03-09 03:59:59'),
    posting('4', '2026-03-09 04:00:00'),
    posting('5', '2026-03-06 12:00:00', 'applied', '2026-03-02'),
    posting('6', '2026-03-07 12:00:00', 'dismissed', '2026-03-02'),
    posting('7', '2026-03-07 12:00:00', 'saved', '2026-03-02'),
    posting('8', '2026-02-27 12:00:00', 'saved', '2026-02-23')
];
$preferences = WeeklyPlanner::cleanPreferences('Entry-Level', 'parks, NETWORK');
$lists = WeeklyPlanner::buildLists($rows, $preferences, $monday);
check(array_column($lists['recommendations'], 'job_id') === ['2', '3'], 'New and untouched IDs only');
check(array_column($lists['plan'], 'job_id') === ['7'], 'This week’s saves');
check(array_column($lists['history'], 'job_id') === ['6', '5', '8'], 'History newest first');
check($lists['jobs'][0]['status'] === '' && $lists['jobs'][4]['status'] === 'applied', 'Browse statuses');
check(WeeklyPlanner::buildLists($rows, $preferences, $next)['plan'] === [], 'Prior saves leave plan');

foreach ([
    ['', '', 0],
    ['', ' , , ', 0],
    ['Student', 'network', 0],
    ['Entry-Level', '', 2],
    ['', 'city services', 2],
    ['', 'missing, support', 2],
    ['', '.*', 0]
] as [$level, $terms, $count]) {
    $prefs = WeeklyPlanner::cleanPreferences($level, $terms);
    $result = WeeklyPlanner::buildLists($rows, $prefs, $monday);
    check(count($result['recommendations']) === $count, "Match level '$level' and terms '$terms'");
}

$many = [];
for ($id = 1; $id <= 51; $id++) {
    $many[] = posting((string) $id, '2026-03-02 05:00:00');
}
$lists = WeeklyPlanner::buildLists($many, $preferences, $monday);
check(count($lists['jobs']) === 50, 'Browse limit remains 50');
check(count($lists['recommendations']) === 51, 'Weekly matches span the full week');

echo "PASS weekly boundaries, keywords, preferences, history and browse limit\n";
