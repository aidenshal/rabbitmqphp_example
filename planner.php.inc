<?php

declare(strict_types=1);

// The worker supplies a user ID from a validated session for every operation.
final class WeeklyPlanner
{
    public function __construct(private mysqli $db, private int $userId)
    {
    }

    public static function monday(DateTimeImmutable $now): DateTimeImmutable
    {
        return $now->setTimezone(new DateTimeZone('America/New_York'))
            ->modify('monday this week')
            ->setTime(0, 0);
    }

    public static function cleanPreferences($level, $keywords): ?array
    {
        if (!in_array($level, ['', 'Student', 'Entry-Level'], true)
            || !is_string($keywords)
            || !preg_match('/\A[^\x00-\x1f\x7f]{0,120}\z/u', $keywords)) {
            return null;
        }

        return [
            'career_level' => $level,
            'keywords' => trim($keywords, ' ,')
        ];
    }

    public function savePreferences($level, $keywords): array
    {
        $preferences = self::cleanPreferences($level, $keywords);
        if ($preferences === null) {
            return ['ok' => false, 'error' => 'invalid_request'];
        }

        $keywords = $preferences['keywords'];
        $stmt = $this->db->prepare(
            'INSERT INTO applyweek_preferences (user_id, career_level, keywords)
             VALUES (?, ?, ?)
             ON DUPLICATE KEY UPDATE career_level = ?, keywords = ?'
        );
        $stmt->bind_param('issss', $this->userId, $level, $keywords, $level, $keywords);
        $stmt->execute();

        return ['ok' => true];
    }

    public function setJobStatus($jobId, $status): array
    {
        if ((!is_string($jobId) && !is_int($jobId))
            || !preg_match('/\A[0-9]{1,32}\z/', (string) $jobId)
            || !in_array($status, ['saved', 'applied', 'dismissed', 'clear'], true)) {
            return ['ok' => false, 'error' => 'invalid_request'];
        }

        $jobId = (string) $jobId;
        $stmt = $this->db->prepare('SELECT 1 FROM applyweek_jobs WHERE job_id = ?');
        $stmt->bind_param('s', $jobId);
        $stmt->execute();
        if (!$stmt->get_result()->fetch_row()) {
            return ['ok' => false, 'error' => 'job_not_found'];
        }

        if ($status === 'clear') {
            $stmt = $this->db->prepare(
                'DELETE FROM applyweek_actions WHERE user_id = ? AND job_id = ?'
            );
            $stmt->bind_param('is', $this->userId, $jobId);
        } else {
            $week = self::monday(new DateTimeImmutable())->format('Y-m-d');
            $stmt = $this->db->prepare(
                'INSERT INTO applyweek_actions (user_id, job_id, status, week_start, updated_at)
                 VALUES (?, ?, ?, ?, UTC_TIMESTAMP())
                 ON DUPLICATE KEY UPDATE status = ?, week_start = ?, updated_at = UTC_TIMESTAMP()'
            );
            $stmt->bind_param('isssss', $this->userId, $jobId, $status, $week, $status, $week);
        }
        $stmt->execute();

        return ['ok' => true];
    }

    public function getJobs(): array
    {
        $stmt = $this->db->prepare(
            'SELECT career_level, keywords FROM applyweek_preferences WHERE user_id = ?'
        );
        $stmt->bind_param('i', $this->userId);
        $stmt->execute();
        $preferences = $stmt->get_result()->fetch_assoc()
            ?? ['career_level' => '', 'keywords' => ''];

        $monday = self::monday(new DateTimeImmutable());
        $start = $monday->setTimezone(new DateTimeZone('UTC'))->format('Y-m-d H:i:s');

        // Browse shows 50 jobs. Keep older saves, history and all new arrivals
        // available to the planner, even when they fall outside that window.
        $stmt = $this->db->prepare(
            'SELECT j.job_id, j.data, j.collected_at, j.first_collected_at,
                    a.status, a.week_start, a.updated_at
             FROM applyweek_jobs AS j
             LEFT JOIN applyweek_actions AS a ON a.job_id = j.job_id AND a.user_id = ?
             LEFT JOIN (
                 SELECT job_id FROM applyweek_jobs
                 ORDER BY collected_at DESC, job_id DESC LIMIT 50
             ) AS recent ON recent.job_id = j.job_id
             WHERE recent.job_id IS NOT NULL OR a.job_id IS NOT NULL
                OR j.first_collected_at >= ?
             ORDER BY j.collected_at DESC, j.job_id DESC'
        );
        $stmt->bind_param('is', $this->userId, $start);
        $stmt->execute();

        return self::buildLists($stmt->get_result(), $preferences, $monday);
    }

    private static function matches(array $job, array $preferences): bool
    {
        $level = $preferences['career_level'];
        if ($level !== '' && $level !== $job['career_level']) {
            return false;
        }

        // Two blank fields turn off suggestions. A level alone is enough.
        if ($preferences['keywords'] === '') {
            return $level !== '';
        }

        foreach (explode(',', $preferences['keywords']) as $term) {
            $term = trim($term);
            if ($term === '') {
                continue;
            }
            $pattern = '/' . preg_quote($term, '/') . '/iu';
            if (preg_match($pattern, $job['title']) || preg_match($pattern, $job['agency'])) {
                return true;
            }
        }
        return false;
    }

    // Accept an iterable so the same logic can run on MySQL rows or test data.
    public static function buildLists(
        iterable $rows,
        array $preferences,
        DateTimeImmutable $monday
    ): array {
        $week = $monday->format('Y-m-d');
        $utc = new DateTimeZone('UTC');
        $start = $monday->setTimezone($utc)->format('Y-m-d H:i:s');
        // Advance a calendar week in New York before converting to UTC for DST.
        $end = $monday->modify('+1 week')->setTimezone($utc)->format('Y-m-d H:i:s');

        $jobs = [];
        $recommendations = [];
        $plan = [];
        $history = [];
        foreach ($rows as $row) {
            $data = json_decode($row['data'], true, 512, JSON_THROW_ON_ERROR);
            if (!is_array($data)) {
                throw new RuntimeException('Invalid stored job data.');
            }

            $job = [
                'job_id' => $row['job_id'],
                'title' => $data['business_title'] ?? 'Untitled',
                'agency' => $data['agency'] ?? 'Not listed',
                'career_level' => $data['career_level'] ?? 'Not listed',
                'salary_from' => $data['salary_range_from'] ?? null,
                'salary_to' => $data['salary_range_to'] ?? null,
                'salary_frequency' => $data['salary_frequency'] ?? '',
                'collected_at' => $row['collected_at'],
                'status' => $row['status'] ?? '',
                'week_start' => $row['week_start'] ?? '',
                'updated_at' => $row['updated_at'] ?? ''
            ];

            if (count($jobs) < 50) {
                $jobs[] = $job;
            }

            if ($job['status'] === 'saved' && $job['week_start'] === $week) {
                $plan[] = $job;
            } elseif ($job['status'] !== '') {
                $history[] = $job;
            } elseif ($row['first_collected_at'] >= $start
                && $row['first_collected_at'] < $end
                && self::matches($job, $preferences)) {
                $recommendations[] = $job;
            }
        }

        $latestFirst = static fn($a, $b) => $b['updated_at'] <=> $a['updated_at'];
        usort($plan, $latestFirst);
        usort($history, $latestFirst);

        return [
            'jobs' => $jobs,
            'week_start' => $week,
            'preferences' => $preferences,
            'recommendations' => $recommendations,
            'plan' => $plan,
            'history' => $history
        ];
    }
}
