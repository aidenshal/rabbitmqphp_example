<?php

declare(strict_types=1);

require_once __DIR__ . '/planner.php.inc';
require_once __DIR__ . '/logging/events.php';

class loginDB
{
    private mysqli $logindb;

    public function __construct(?mysqli $connection = null)
    {
        mysqli_report(MYSQLI_REPORT_ERROR | MYSQLI_REPORT_STRICT);

        if ($connection !== null) {
            $this->logindb = $connection;
            $this->logindb->set_charset('utf8mb4');
            return;
        }

        $configPath = __DIR__ . '/config/private/database.ini';
        $config = @parse_ini_file(
            $configPath,
            false,
            INI_SCANNER_RAW
        );

        if (!is_array($config)) {
            throw new RuntimeException(
                'The private database configuration could not be loaded.'
            );
        }

        foreach (['user', 'password', 'database'] as $key) {
            if (!is_string($config[$key] ?? null)
                || $config[$key] === '') {
                throw new RuntimeException(
                    'The private database configuration is incomplete.'
                );
            }
        }

        // A local Unix socket also lets the isolated test run without a TCP database port.
        $socket = $config['socket'] ?? null;
        $this->logindb = new mysqli(
            $socket ? 'localhost' : '127.0.0.1',
            $config['user'],
            $config['password'],
            $config['database'],
            0,
            $socket
        );

        $this->logindb->set_charset('utf8mb4');
    }

    public function validateLogin($username, $password): array
    {
        if (!is_string($username)
            || !is_string($password)
            || trim($username) === ''
            || $password === '') {
            return [
                'ok' => false,
                'message' => 'Invalid username or password.'
            ];
        }

        $username = trim($username);

        try {
            $stmt = $this->logindb->prepare(
                'SELECT id, password
                 FROM users
                 WHERE screenname = ?
                 LIMIT 1'
            );

            $stmt->bind_param('s', $username);
            $stmt->execute();

            $user = $stmt->get_result()->fetch_assoc();
            $stmt->close();

            if (!$user
                || !password_verify($password, $user['password'])) {
                return [
                    'ok' => false,
                    'message' => 'Invalid username or password.'
                ];
            }

            $token = bin2hex(random_bytes(32));
            $tokenHash = hash('sha256', $token);
            $userId = (int) $user['id'];

            $stmt = $this->logindb->prepare(
                'INSERT INTO sessions
                    (user_id, token_hash, last_used_at, expires_at)
                 VALUES (
                    ?,
                    ?,
                    NOW(),
                    DATE_ADD(NOW(), INTERVAL 30 MINUTE)
                 )'
            );

            $stmt->bind_param('is', $userId, $tokenHash);
            $stmt->execute();
            $stmt->close();

            return [
                'ok' => true,
                'token' => $token
            ];
        } catch (Throwable $error) {
            return $this->serverError('login', $error);
        }
    }

    public function registerUser(
        $name,
        $username,
        $email,
        $password,
        $careerLevel = '',
        $keywords = ''
    ): array {
        $preferences = WeeklyPlanner::cleanPreferences($careerLevel, $keywords);
        if ($preferences === null) {
            return ['ok' => false, 'message' => 'Check your career level and keywords.'];
        }
        if (!is_string($name)
            || !is_string($username)
            || !is_string($email)
            || !is_string($password)) {
            return [
                'ok' => false,
                'message' => 'Invalid registration details.'
            ];
        }

        $name = trim($name);
        $username = strtolower(trim($username));
        $email = strtolower(trim($email));

        // No username character pattern or minimum length.
        if ($username === '' || strlen($username) > 32) {
            return [
                'ok' => false,
                'message' => 'Enter a username up to 32 bytes.'
            ];
        }

        // Basic email check: something before and after @.
        if (strlen($email) > 254
            || !preg_match('/^.+@.+$/', $email)) {
            return [
                'ok' => false,
                'message' => 'Enter an email like name@something.'
            ];
        }

        // Five-character minimum; retain the hashing limits.
        if (!preg_match('/\A.{5,}\z/us', $password)
            || strlen($password) > 72
            || str_contains($password, "\0")) {
            return [
                'ok' => false,
                'message' => 'Use at least 5 characters, up to 72 bytes.'
            ];
        }

        if (strlen($name) > 100) {
            return [
                'ok' => false,
                'message' => 'The supplied name is too long.'
            ];
        }

        $started = false;
        try {
            $passwordHash = password_hash(
                $password,
                PASSWORD_DEFAULT
            );

            // Save both records together so a failed preference insert never leaves half a signup.
            $this->logindb->begin_transaction();
            $started = true;
            $stmt = $this->logindb->prepare(
                'INSERT INTO users (name, screenname, email, password)
                 VALUES (?, ?, ?, ?)'
            );

            $stmt->bind_param(
                'ssss',
                $name,
                $username,
                $email,
                $passwordHash
            );

            $stmt->execute();
            $userId = (int) $stmt->insert_id;
            $stmt->close();

            if ($careerLevel !== '' || $preferences['keywords'] !== '') {
                $planner = new WeeklyPlanner($this->logindb, $userId);
                $planner->savePreferences($careerLevel, $preferences['keywords']);
            }
            $this->logindb->commit();

            return [
                'ok' => true,
                'message' => 'Account created. You can now log in.'
            ];
        } catch (Throwable $error) {
            if ($started) {
                try {
                    $this->logindb->rollback();
                } catch (Throwable $rollbackError) {
                    return $this->serverError('register', $rollbackError);
                }
            }
            if ($error instanceof mysqli_sql_exception
                && (int) $error->getCode() === 1062) {
                applyweekEvent('registration_duplicate', __DIR__ . '/testRabbitMQ.ini');
                return [
                    'ok' => false,
                    'message' => 'That username or email is already in use.'
                ];
            }

            return $this->serverError('register', $error);
        }
    }

    public function validateSession($token): array
    {
        if (!is_string($token)
            || !preg_match('/\A[a-f0-9]{64}\z/', $token)) {
            return [
                'ok' => false,
                'error' => 'unauthorized'
            ];
        }

        try {
            $tokenHash = hash('sha256', $token);

            $stmt = $this->logindb->prepare(
                'SELECT s.user_id, u.screenname
                 FROM sessions AS s
                 JOIN users AS u ON u.id = s.user_id
                 WHERE s.token_hash = ?
                   AND s.revoked_at IS NULL
                   AND s.expires_at > NOW()
                 LIMIT 1'
            );

            $stmt->bind_param('s', $tokenHash);
            $stmt->execute();

            $session = $stmt->get_result()->fetch_assoc();
            $stmt->close();

            if (!$session) {
                return [
                    'ok' => false,
                    'error' => 'unauthorized'
                ];
            }

            $stmt = $this->logindb->prepare(
                'UPDATE sessions
                 SET last_used_at = NOW()
                 WHERE token_hash = ?
                   AND revoked_at IS NULL
                   AND expires_at > NOW()'
            );

            $stmt->bind_param('s', $tokenHash);
            $stmt->execute();
            $stmt->close();

            return [
                'ok' => true,
                'user_id' => (int) $session['user_id'],
                'username' => $session['screenname']
            ];
        } catch (Throwable $error) {
            return $this->serverError('validate_session', $error);
        }
    }

    public function logoutSession($token): array
    {
        if (!is_string($token)
            || !preg_match('/\A[a-f0-9]{64}\z/', $token)) {
            return ['ok' => true];
        }

        try {
            $tokenHash = hash('sha256', $token);

            $stmt = $this->logindb->prepare(
                'UPDATE sessions
                 SET revoked_at = NOW()
                 WHERE token_hash = ?
                   AND revoked_at IS NULL'
            );

            $stmt->bind_param('s', $tokenHash);
            $stmt->execute();
            $stmt->close();

            return ['ok' => true];
        } catch (Throwable $error) {
            return $this->serverError('logout', $error);
        }
    }

    // Release checks need only the schema version and whether a job exists.
    public function plannerReady(): array
    {
        $this->logindb->query('SELECT career_level, keywords FROM applyweek_preferences LIMIT 0');
        $this->logindb->query('SELECT week_start, status FROM applyweek_actions LIMIT 0');
        $jobs = $this->logindb->query(
            'SELECT 1 FROM applyweek_jobs WHERE first_collected_at IS NOT NULL LIMIT 1'
        );
        return ['ok' => true, 'planner' => 1, 'populated' => $jobs->num_rows === 1];
    }

    public function getJobs($token): array
    {
        try {
            $session = $this->validateSession($token);

            if (($session['ok'] ?? false) !== true) {
                return $session;
            }

            $planner = new WeeklyPlanner($this->logindb, $session['user_id']);
            return [
                'ok' => true,
                'username' => $session['username']
            ] + $planner->getJobs();
        } catch (Throwable $error) {
            return $this->serverError('get_jobs', $error);
        }
    }

    public function updatePlanner(array $request): array
    {
        $session = $this->validateSession($request['token'] ?? '');
        if (!$session['ok']) {
            return $session;
        }

        try {
            // Never use a user ID or username supplied by the browser.
            $planner = new WeeklyPlanner($this->logindb, $session['user_id']);
            switch ($request['type'] ?? '') {
                case 'save_preferences':
                    return $planner->savePreferences(
                        $request['career_level'] ?? null,
                        $request['keywords'] ?? null
                    );
                case 'set_job_status':
                    return $planner->setJobStatus(
                        $request['job_id'] ?? null,
                        $request['status'] ?? null
                    );
                default:
                    return ['ok' => false, 'error' => 'invalid_request'];
            }
        } catch (Throwable $error) {
            return $this->serverError('update_planner', $error);
        }
    }

    public function importJobs($jobs): array
    {
        if (!is_array($jobs)
            || !array_is_list($jobs)
            || count($jobs) < 1
            || count($jobs) > 100) {
            return [
                'ok' => false,
                'error' => 'invalid_request',
                'message' => 'Invalid import batch.'
            ];
        }

        $inTransaction = false;

        try {
            $records = [];

            foreach ($jobs as $job) {
                if (!is_array($job)) {
                    return [
                        'ok' => false,
                        'error' => 'invalid_request',
                        'message' => 'Invalid job in import batch.'
                    ];
                }

                $jobId = $job['job_id'] ?? null;

                if ((!is_string($jobId) && !is_int($jobId))
                    || !preg_match(
                        '/\A[0-9]{1,32}\z/',
                        (string) $jobId
                    )
                    || ($job['posting_type'] ?? '') !== 'External'
                    || !in_array(
                        $job['career_level'] ?? '',
                        ['Student', 'Entry-Level'],
                        true
                    )
                    || !is_string($job['business_title'] ?? null)) {
                    return [
                        'ok' => false,
                        'error' => 'invalid_request',
                        'message' => 'Invalid job in import batch.'
                    ];
                }

                $records[(string) $jobId] = json_encode(
                    $job,
                    JSON_THROW_ON_ERROR
                );
            }

            // Refresh the details on repeat imports, keeping the original arrival date.
            $stmt = $this->logindb->prepare(
                'INSERT INTO applyweek_jobs (job_id, data, collected_at, first_collected_at)
                 VALUES (?, ?, UTC_TIMESTAMP(), UTC_TIMESTAMP())
                 ON DUPLICATE KEY UPDATE
                     data = ?,
                     first_collected_at = COALESCE(first_collected_at, collected_at),
                     collected_at = UTC_TIMESTAMP()'
            );

            $this->logindb->begin_transaction();
            $inTransaction = true;

            foreach ($records as $jobId => $json) {
                $id = (string) $jobId;

                $stmt->bind_param('sss', $id, $json, $json);
                $stmt->execute();
            }

            $this->logindb->commit();
            $inTransaction = false;
            $stmt->close();

            return [
                'ok' => true,
                'processed' => count($records)
            ];
        } catch (Throwable $error) {
            if ($inTransaction) {
                try {
                    $this->logindb->rollback();
                } catch (Throwable $rollbackError) {
                    error_log(
                        'ApplyWeek job import rollback failed.'
                    );
                }
            }

            return $this->serverError('import_jobs', $error);
        }
    }

    private function serverError(
        string $operation,
        Throwable $error
    ): array {
        applyweekEvent($operation . '_failed', __DIR__ . '/testRabbitMQ.ini');
        error_log(
            'ApplyWeek ' . $operation . ' failed: '
            . get_class($error)
            . ' code '
            . $error->getCode()
        );

        return [
            'ok' => false,
            'error' => 'server_error',
            'message' => 'The service is temporarily unavailable.'
        ];
    }
}
