<?php
if (realpath($_SERVER['SCRIPT_FILENAME'] ?? '') === __FILE__) {
    http_response_code(404);
    exit;
}

// Dashboard, Browse jobs and My plan use the same session and job data.
function escapeHtml($text): string
{
    return htmlspecialchars((string) $text, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
}

function plannerError($page, $code, $message): void
{
    http_response_code($code);
    ?>
    <!doctype html>
    <html lang="en">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title>Try again | ApplyWeek</title>
        <link rel="stylesheet" href="assets/style.css">
        <link rel="stylesheet" href="assets/planner.css">
    </head>
    <body>
        <main class="wrap board">
            <div class="card message" role="alert">
                <h1>We couldn’t finish that request</h1>
                <p><?= escapeHtml($message) ?></p>
                <a href="<?= escapeHtml($page) ?>.php">Reload the page</a>
            </div>
        </main>
    </body>
    </html>
    <?php
    exit;
}

// Build requests from allowed form fields. The backend identifies the account
// using the session cookie, so a form never chooses a username or user ID.
function plannerChange($page, $csrf): array
{
    if (!is_string($_POST['csrf'] ?? null) || !hash_equals($csrf, $_POST['csrf'])) {
        plannerError($page, 403, 'The form has expired. Reload the page and try again.');
    }

    $action = $_POST['action'] ?? '';
    if ($action === 'save_preferences' && $page === 'dashboard') {
        $level = $_POST['career_level'] ?? null;
        $keywords = $_POST['keywords'] ?? null;
        if (!in_array($level, ['', 'Student', 'Entry-Level'], true)
            || !is_string($keywords) || !preg_match('/\A[^\x00-\x1f\x7f]{0,120}\z/u', $keywords)) {
            plannerError($page, 400, 'Check the career level and enter up to 120 characters of keywords.');
        }
        return ['type' => $action, 'career_level' => $level, 'keywords' => trim($keywords, ' ,')];
    }

    $id = $_POST['job_id'] ?? null;
    $status = $_POST['status'] ?? null;
    if ($action !== 'set_job_status' || !is_string($id) || !preg_match('/\A[0-9]{1,32}\z/', $id)
        || !in_array($status, ['saved', 'applied', 'dismissed', 'clear'], true)) {
        plannerError($page, 400, 'Choose a job and a valid action.');
    }
    return ['type' => $action, 'job_id' => $id, 'status' => $status];
}

function loadPlanner($page): array
{
    header('Cache-Control: no-store, private');
    $token = $_COOKIE['IT490_SESSION'] ?? '';
    if (!is_string($token) || !preg_match('/\A[a-f0-9]{64}\z/', $token)) {
        header('Location: login.php');
        exit;
    }

    $csrf = hash_hmac('sha256', 'planner-' . $page, $token);
    $isPost = $_SERVER['REQUEST_METHOD'] === 'POST';
    $request = $isPost ? plannerChange($page, $csrf) : ['type' => 'get_jobs'];
    $request['token'] = $token;

    try {
        $root = dirname(__DIR__);
        chdir($root);
        require_once $root . '/path.inc';
        require_once $root . '/get_host_info.inc';
        require_once $root . '/rabbitMQLib.inc';

        $client = new rabbitMQClient($root . '/testRabbitMQ.ini', 'testServer');
        $response = $client->send_request($request, throwOnError: true);
        if (!is_array($response)) {
            throw new RuntimeException('Missing response.');
        }
        if (($response['ok'] ?? false) !== true) {
            switch ($response['error'] ?? '') {
                case 'unauthorized':
                    header('Location: login.php', true, 303);
                    exit;
                case 'job_not_found':
                    plannerError($page, 404, 'That listing is no longer available.');
                case 'invalid_request':
                    plannerError($page, 400, 'Check your input and try again.');
                default:
                    throw new RuntimeException('Backend request failed.');
            }
        }

        // Redirect after a change so refreshing never repeats the submission.
        if ($isPost) {
            $notice = $request['status'] ?? 'preferences';
            $url = $page . '.php?notice=' . $notice;
            if ($page === 'plan' && ($_GET['view'] ?? '') === 'history') {
                $url .= '&view=history';
            }
            header('Location: ' . $url . '#results', true, 303);
            exit;
        }

        // A broken response should never look like an empty plan.
        if (!is_string($response['username'] ?? null)
            || !is_string($response['week_start'] ?? null)
            || !preg_match('/\A\d{4}-\d{2}-\d{2}\z/', $response['week_start'])
            || !is_string($response['preferences']['keywords'] ?? null)
            || !is_string($response['preferences']['career_level'] ?? null)) {
            throw new RuntimeException('Missing account details.');
        }
        foreach (['jobs', 'recommendations', 'plan', 'history'] as $list) {
            if (!is_array($response[$list] ?? null) || !array_is_list($response[$list])) {
                throw new RuntimeException('Missing job list.');
            }
            foreach ($response[$list] as $job) {
                if (!is_array($job)
                    || !is_scalar($job['job_id'] ?? null)
                    || !preg_match('/\A[0-9]{1,32}\z/', (string) $job['job_id'])
                    || !is_string($job['title'] ?? null)
                    || !is_string($job['agency'] ?? null)
                    || !is_string($job['career_level'] ?? null)
                    || !is_string($job['collected_at'] ?? null)
                    || !is_string($job['salary_frequency'] ?? '')
                    || !is_string($job['updated_at'] ?? '')
                    || !in_array($job['status'] ?? null, ['', 'saved', 'applied', 'dismissed'], true)) {
                    throw new RuntimeException('Invalid job.');
                }
            }
        }

        $response['weekLabel'] = (new DateTimeImmutable($response['week_start']))->format('F j, Y');
        $response['csrf'] = $csrf;
        $response['logout'] = hash_hmac('sha256', 'logout', $token);
        $response['page'] = $page;
        return $response;
    } catch (Throwable $error) {
        error_log('ApplyWeek ' . $page . ' request failed (' . get_class($error) . ').');
        plannerError($page, 503, 'ApplyWeek is temporarily unavailable. Check your plan before retrying any changes.');
    }
}

function plannerHeader($data, $heading, $subtitle): void
{
    $pages = ['dashboard' => 'Dashboard', 'jobs' => 'Browse jobs', 'plan' => 'My plan'];
    $page = $data['page'];
    $notices = [
        'preferences' => 'Preferences saved.',
        'saved' => 'Job saved to this week’s plan.',
        'applied' => 'Marked as applied. You can review this job in your history.',
        'dismissed' => 'Job dismissed. You can restore it from your history.',
        'clear' => 'Status cleared. You can see this job in your matches again if it qualifies.'
    ];
    $notice = $_GET['notice'] ?? '';
    ?>
    <!DOCTYPE html>
    <html lang="en">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <title><?= $pages[$page] ?> | ApplyWeek</title>
        <link rel="stylesheet" href="assets/style.css">
        <link rel="stylesheet" href="assets/planner.css">
    </head>
    <body>
        <header>
            <div class="wrap header-inner">
                <a class="brand" href="dashboard.php">
                    <svg width="37" height="37" viewBox="0 0 40 40" aria-hidden="true">
                        <rect x="2" y="6" width="36" height="32" rx="9" fill="#80e3b9"/>
                        <path d="M12 3v7 M28 3v7" stroke="#80e3b9" stroke-width="4" stroke-linecap="round"/>
                        <path d="M11 23l6 6 12-13" stroke="#102f2d" stroke-width="4"
                              stroke-linecap="round" stroke-linejoin="round" fill="none"/>
                    </svg>
                    ApplyWeek
                </a>
                <nav aria-label="Main">
                    <?php foreach ($pages as $key => $label): ?>
                        <a href="<?= $key ?>.php"<?= $page === $key ? ' aria-current="page"' : '' ?>>
                            <?= $label ?>
                            <?php if ($key === 'plan' && $data['plan']): ?>
                                <span class="count"><?= count($data['plan']) ?></span>
                            <?php endif; ?>
                        </a>
                    <?php endforeach; ?>
                </nav>
                <form action="logout.php" method="POST">
                    <input type="hidden" name="csrf" value="<?= escapeHtml($data['logout']) ?>">
                    <button class="logout" type="submit">
                        <svg width="18" height="18" viewBox="0 0 24 24" fill="none"
                             stroke="currentColor" stroke-width="2" aria-hidden="true">
                            <path d="M10 3H4v18h6 M9 12h12 M16 7l5 5-5 5"/>
                        </svg>
                        Log out
                    </button>
                </form>
            </div>
        </header>
        <main>
            <div class="welcome">
                <div class="wrap">
                    <div class="greeting">
                        <span class="location">
                            <svg width="16" height="16" viewBox="0 0 24 24" fill="none"
                                 stroke="currentColor" stroke-width="2" aria-hidden="true">
                                <path d="M20 10c0 6-8 12-8 12S4 16 4 10a8 8 0 1 1 16 0Z"/>
                                <circle cx="12" cy="10" r="3"/>
                            </svg>
                            New York City
                        </span>
                        <h1><?= escapeHtml($heading) ?></h1>
                        <p><?= escapeHtml($subtitle) ?></p>
                    </div>
                </div>
            </div>
            <div class="wrap board" id="results">
                <?php if (is_string($notice) && isset($notices[$notice])): ?>
                    <p class="notice" role="status">
                        <?= $notices[$notice] ?>
                        <?php if ($page !== 'plan' && $notice === 'saved'): ?>
                            <a href="plan.php">View plan</a>
                        <?php elseif ($notice === 'dismissed' || $notice === 'applied'): ?>
                            <a href="plan.php?view=history">View history</a>
                        <?php endif; ?>
                    </p>
                <?php endif; ?>
    <?php
}

function plannerFooter($data): void
{
    ?>
                <p class="account">Signed in as <?= escapeHtml($data['username']) ?></p>
            </div>
        </main>
    </body>
    </html>
    <?php
}

function emptyJobs($heading, $description): void
{
    ?>
    <div class="card message">
        <svg width="48" height="48" viewBox="0 0 48 48" aria-hidden="true"
             fill="none" stroke="currentColor" stroke-width="2.5">
            <rect x="4" y="13" width="40" height="29" rx="6" fill="#e4f6ec"/>
            <path d="M16 13V9a3 3 0 0 1 3-3h10a3 3 0 0 1 3 3v4M4 23q20 9 40 0M24 24v7"/>
        </svg>
        <h2><?= escapeHtml($heading) ?></h2>
        <p><?= escapeHtml($description) ?></p>
    </div>
    <?php
}

function salaryText($job)
{
    if (!is_numeric($job['salary_from'] ?? null)
        || !is_numeric($job['salary_to'] ?? null)) {
        return 'Salary not listed';
    }

    $frequency = ($job['salary_frequency'] ?? '') ?: 'frequency not listed';

    return '$' . number_format((float) $job['salary_from'], 2)
        . ' – $' . number_format((float) $job['salary_to'], 2)
        . ' (' . $frequency . ')';
}

function jobCard($job, $data): void
{
    $status = $job['status'];
    $thisWeek = ($job['week_start'] ?? '') === $data['week_start'];
    $saved = $status === 'saved' && $thisWeek;
    $action = $data['page'] . '.php';
    if ($data['page'] === 'plan' && ($_GET['view'] ?? '') === 'history') {
        $action .= '?view=history';
    }
    $date = DateTimeImmutable::createFromFormat(
        'Y-m-d H:i:s', $job['updated_at'] ?? '', new DateTimeZone('UTC')
    );
    ?>
    <article class="card job" id="job-<?= escapeHtml($job['job_id']) ?>">
        <div class="job-heading">
            <svg width="46" height="46" viewBox="0 0 24 24" fill="none"
                 stroke="currentColor" stroke-width="1.7" aria-hidden="true">
                <path d="M2 21h20M4 21V3h11v18M15 8h5v13M7 7h2m2 0h1M7 11h2m2 0h1M8 21v-6h3v6"/>
            </svg>
            <div>
                <h3><?= escapeHtml($job['title'] ?? 'Untitled position') ?></h3>
                <p class="agency"><?= escapeHtml($job['agency'] ?? 'Agency not listed') ?></p>
            </div>
        </div>

        <div class="facts">
            <span class="pay">
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none"
                     stroke="currentColor" stroke-width="1.8" aria-hidden="true">
                    <rect x="2" y="5" width="20" height="14" rx="3"/>
                    <circle cx="12" cy="12" r="3"/>
                    <path d="M5 12h1m12 0h1"/>
                </svg>
                <?= escapeHtml(salaryText($job)) ?>
            </span>
            <span class="level"><?= escapeHtml($job['career_level'] ?? 'Level not listed') ?></span>
        </div>

        <details>
            <summary>Job details</summary>
            <p>Job ID <strong class="job-id"><?= escapeHtml($job['job_id'] ?? 'Unavailable') ?></strong></p>
            <p>Collected (UTC) <?= escapeHtml($job['collected_at'] ?? 'Unavailable') ?></p>
            <p>Use the ID to find this opening on NYC Jobs. Mark it applied after you submit your application there.</p>
        </details>

        <?php if ($status !== ''): ?>
            <p class="decision <?= escapeHtml($status) ?>">
                <?= $saved ? 'Saved for this week' : ucfirst($status) ?>
                <?php if ($date): ?>
                    · <?= $date->setTimezone(new DateTimeZone('America/New_York'))->format('M j, Y') ?>
                <?php endif; ?>
            </p>
        <?php endif; ?>

        <form class="actions" method="POST" action="<?= escapeHtml($action) ?>"
              aria-label="Update <?= escapeHtml($job['title'] ?? 'job') ?>">
            <input type="hidden" name="action" value="set_job_status">
            <input type="hidden" name="csrf" value="<?= escapeHtml($data['csrf']) ?>">
            <input type="hidden" name="job_id" value="<?= escapeHtml($job['job_id']) ?>">
            <?php if (!$saved): ?>
                <button class="primary" name="status" value="saved">
                    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden="true"
                         stroke="currentColor" stroke-width="2" stroke-linejoin="round">
                        <path d="M6 3h12v18l-6-4-6 4Z"/>
                    </svg>
                    Save for this week
                </button>
            <?php endif; ?>
            <?php if ($status !== 'applied'): ?>
                <button class="<?= $saved ? 'primary' : 'outline' ?>" name="status" value="applied">
                    Mark applied
                </button>
            <?php endif; ?>
            <?php if ($status === ''): ?>
                <button class="quiet" name="status" value="dismissed">Dismiss</button>
            <?php else: ?>
                <?php if ($saved): ?>
                    <button class="outline" name="status" value="dismissed">Dismiss</button>
                <?php endif; ?>
                <button class="quiet" name="status" value="clear">
                    <?= $status === 'dismissed' ? 'Undo dismissal' : 'Clear status' ?>
                </button>
            <?php endif; ?>
        </form>
    </article>
    <?php
}
