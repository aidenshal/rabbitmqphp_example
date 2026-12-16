<?php
header('Cache-Control: no-store, private');

// Check the cookie format here. The backend checks the actual session.
$token = $_COOKIE['IT490_SESSION'] ?? '';

if (!is_string($token)
    || !preg_match('/\A[a-f0-9]{64}\z/', $token)) {
    header('Location: login.php');
    exit;
}

$jobs = [];
$username = '';
$errorMessage = '';

try {
    $root = dirname(__DIR__);
    chdir($root);

    require_once $root . '/path.inc';
    require_once $root . '/get_host_info.inc';
    require_once $root . '/rabbitMQLib.inc';

    $client = new rabbitMQClient(
        $root . '/testRabbitMQ.ini',
        'testServer'
    );

    // Ask the backend for its most recently collected jobs through RabbitMQ.
    $response = $client->send_request([
        'type' => 'get_jobs',
        'token' => $token
    ]);

    if (is_array($response)
        && ($response['error'] ?? '') === 'unauthorized') {
        header('Location: login.php');
        exit;
    }

    if (!is_array($response)
        || ($response['ok'] ?? false) !== true
        || !is_array($response['jobs'] ?? null)
        || !is_string($response['username'] ?? null)) {
        throw new RuntimeException('Invalid jobs response.');
    }

    foreach ($response['jobs'] as $job) {
        if (!is_array($job)) {
            throw new RuntimeException('Invalid job listing.');
        }
    }

    $jobs = $response['jobs'];
    $username = $response['username'];

} catch (Throwable $error) {
    error_log('ApplyWeek jobs page: ' . $error->getMessage());

    http_response_code(503);
    $errorMessage = 'Jobs are temporarily unavailable. Please try again later.';
}

function escapeHtml($value)
{
    return htmlspecialchars(
        (string) $value,
        ENT_QUOTES | ENT_SUBSTITUTE,
        'UTF-8'
    );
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

// Use only the agencies and career levels present in this batch of jobs.
function filterOptions($jobs, $field)
{
    $options = [];
    foreach ($jobs as $job) {
        $value = trim((string) ($job[$field] ?? ''));
        if ($value !== '') {
            $options[] = $value;
        }
    }

    natcasesort($options);
    return array_unique($options);
}

$logoutCheck = hash_hmac('sha256', 'logout', $token);
?>
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Browse Jobs | ApplyWeek</title>
    <link rel="stylesheet" href="assets/style.css">
    <style>
        /* The shared stylesheet supplies the colors, logo layout and buttons. */
        h1, h2, h3, p { margin: 0; }
        h1, h2, h3 { line-height: 1.2; letter-spacing: -0.025em; }
        h2 { font-size: 23px; }
        h3 { font-size: 19px; }
        p { color: var(--soft); }
        :focus-visible {
            outline: 3px solid #3489c8;
            outline-offset: 3px;
        }

        /* Signed-in navigation */
        nav, nav a { height: 100%; }
        nav a, .logout, .location, .pay {
            display: inline-flex;
            align-items: center;
            gap: 8px;
        }
        nav a[aria-current] { box-shadow: inset 0 -3px var(--mint); }
        header form { margin-left: auto; }
        .logout {
            padding: 10px 14px;
            border: 1px solid #66847d;
            border-radius: 10px;
            color: white;
            background: transparent;
            font: inherit;
            font-size: 15px;
            cursor: pointer;
        }
        .logout:hover { background: #244b44; }

        /* The skyline stays on the right and fades into the welcome banner. */
        .welcome {
            position: relative;
            background: linear-gradient(110deg, #e1f5ed, #ccebdd);
        }
        .welcome::before {
            content: "";
            position: absolute;
            inset: 0 0 0 auto;
            width: min(52%, 680px);
            background: url("assets/skyline.svg") no-repeat left bottom / 108% auto;
            mask-image: linear-gradient(to right, transparent, black 24%);
            pointer-events: none;
        }
        .greeting { width: 52%; padding: 38px 0 44px; }
        .location {
            color: var(--deep);
            font-size: 12px;
            font-weight: 700;
            letter-spacing: 0.14em;
            text-transform: uppercase;
        }
        h1 {
            font-size: clamp(32px, 3.6vw, 48px);
            margin: 8px 0 10px;
            overflow-wrap: anywhere;
        }
        /* Search controls and listing cards */
        .board { margin-block: 28px 48px; }
        .card {
            background: var(--card);
            border: 1px solid var(--line);
            border-radius: 16px;
            box-shadow: 0 2px 5px #102f2d08;
            overflow-wrap: anywhere;
            padding: 22px;
        }
        .filters {
            display: grid;
            grid-template-columns: 2fr 1.25fr 1fr auto;
            gap: 12px;
            padding: 16px;
            margin-bottom: 28px;
        }
        .filters label { min-width: 0; position: relative; }
        .filters svg {
            position: absolute;
            left: 14px;
            top: 13px;
            color: var(--soft);
            pointer-events: none;
        }
        input[type="search"], select {
            font: inherit;
            min-width: 0;
            color: var(--ink);
            background: white;
            padding-inline: 12px;
            width: 100%;
            height: 46px;
            border: 1px solid #b9ccc5;
            border-radius: 10px;
        }
        input[type="search"] { padding-left: 42px; }
        button { font: inherit; }
        .filters .primary { padding-block: 9px; }
        .results-bar {
            display: flex;
            align-items: center;
            flex-wrap: wrap;
            justify-content: space-between;
            gap: 8px;
            margin-bottom: 16px;
        }
        .reset {
            padding: 4px 0;
            border: none;
            background: transparent;
            cursor: pointer;
        }
        .board a, .reset, summary { color: var(--green); font-weight: 600; }
        .reset:hover, summary:hover { text-decoration: underline; }
        .listings {
            display: grid;
            grid-template-columns: repeat(2, minmax(0, 1fr));
            align-items: start;
            gap: 18px;
        }
        .job-heading {
            display: flex;
            align-items: flex-start;
            gap: 14px;
        }
        .job-heading svg {
            flex: none;
            padding: 10px;
            border-radius: 12px;
            color: var(--deep);
            background: #e4f6ec;
        }
        .job-heading p { margin-top: 4px; font-size: 15px; }
        .facts {
            display: flex;
            align-items: center;
            flex-wrap: wrap;
            gap: 10px 18px;
            margin-block: 18px;
        }
        .pay { font-size: 15px; font-weight: 500; }
        .pay svg { flex: none; color: var(--green); }
        .level {
            font-size: 14px;
            font-weight: 600;
            background: #e4f6ec;
            color: var(--deep);
            padding: 4px 10px;
            border-radius: 7px;
        }
        details { padding-top: 14px; border-top: 1px solid var(--line); font-size: 15px; }
        summary { cursor: pointer; width: fit-content; }
        details p { margin-top: 8px; }
        .message { text-align: center; padding: 46px 20px; }
        .message p { margin: 8px auto 18px; max-width: 440px; }
        .message svg { color: var(--green); margin-bottom: 12px; }
        .account { text-align: center; margin-top: 24px; font-size: 14px; overflow-wrap: anywhere; }
        [hidden] { display: none; }

        /* Keep the search fields usable on tablets and phones. */
        @media (max-width: 950px) {
            .filters { grid-template-columns: repeat(2, minmax(0, 1fr)); }
            .listings { grid-template-columns: 1fr; }
        }
        @media (max-width: 720px) {
            .header-inner { flex-wrap: wrap; height: auto; padding-top: 12px; }
            .brand { font-size: 21px; gap: 6px; }
            nav { order: 1; width: 100%; height: 52px; margin-left: 0; gap: 26px; }
            .greeting { width: 100%; padding: 28px 0 0; }
            .welcome { padding-bottom: 30%; }
            .welcome::before { width: 100%; background-size: 100% auto; mask-image: none; }
            .board { margin-block: 20px 36px; }
            .card { padding: 18px; }
            .message { padding-block: 36px; }
            h2 { font-size: 20px; }
        }
        @media (max-width: 560px) {
            .filters { grid-template-columns: 1fr; gap: 10px; padding: 12px; margin-bottom: 20px; }
            .job-heading svg { width: 38px; height: 38px; padding: 7px; }
            .job-heading { gap: 10px; }
        }
    </style>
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
                <a href="dashboard.php">Dashboard</a>
                <a href="jobs.php" aria-current="page">Browse jobs</a>
            </nav>

            <?php if ($errorMessage === ''): ?>
                <form action="logout.php" method="POST">
                    <input type="hidden" name="csrf" value="<?= escapeHtml($logoutCheck) ?>">
                    <button class="logout" type="submit">
                        <svg width="18" height="18" viewBox="0 0 24 24" fill="none"
                             stroke="currentColor" stroke-width="2" aria-hidden="true">
                            <path d="M10 3H4v18h6 M9 12h12 M16 7l5 5-5 5"/>
                        </svg>
                        Log out
                    </button>
                </form>
            <?php endif; ?>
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
                    <h1>Find your next job</h1>
                    <p>Browse up to 50 recent listings from NYC agencies.</p>
                </div>
            </div>
        </div>

        <div class="wrap board">
            <?php if ($errorMessage !== ''): ?>
                <div class="card message" role="alert">
                    <h2>We couldn’t load the listings</h2>
                    <p><?= escapeHtml($errorMessage) ?></p>
                    <a href="jobs.php">Try again</a>
                </div>

            <?php elseif ($jobs === []): ?>
                <div class="card message">
                    <svg width="48" height="48" viewBox="0 0 48 48" aria-hidden="true"
                         fill="none" stroke="currentColor" stroke-width="2.5">
                        <rect x="4" y="13" width="40" height="29" rx="6" fill="#e4f6ec"/>
                        <path d="M16 13V9a3 3 0 0 1 3-3h10a3 3 0 0 1 3 3v4M4 23q20 9 40 0M24 24v7"/>
                    </svg>
                    <h2>No listings yet</h2>
                    <p>City jobs will appear here once they’ve been collected.</p>
                    <a href="dashboard.php">Back to dashboard</a>
                </div>

            <?php else: ?>
                <!-- The job cards and their details work even without JavaScript. -->
                <form id="filters" class="card filters" role="search" hidden>
                    <label>
                        <svg width="20" height="20" viewBox="0 0 24 24" fill="none"
                             stroke="currentColor" stroke-width="2" aria-hidden="true">
                            <circle cx="10" cy="10" r="7"/>
                            <path d="m15 15 6 6"/>
                        </svg>
                        <input id="keyword" type="search" aria-label="Job title, agency or job ID"
                               placeholder="Job title, agency or ID">
                    </label>

                    <select id="agency" aria-label="Agency">
                        <option value="">All agencies</option>
                        <?php foreach (filterOptions($jobs, 'agency') as $agency): ?>
                            <option value="<?= escapeHtml($agency) ?>"><?= escapeHtml($agency) ?></option>
                        <?php endforeach; ?>
                    </select>

                    <select id="level" aria-label="Career level">
                        <option value="">All career levels</option>
                        <?php foreach (filterOptions($jobs, 'career_level') as $level): ?>
                            <option value="<?= escapeHtml($level) ?>"><?= escapeHtml($level) ?></option>
                        <?php endforeach; ?>
                    </select>
                    <button type="submit" class="primary">Search jobs</button>
                </form>

                <div class="results-bar">
                    <h2 id="count" aria-live="polite">
                        <?= count($jobs) ?> recent <?= count($jobs) === 1 ? 'job' : 'jobs' ?>
                    </h2>
                    <button type="button" class="reset" id="clear" hidden>Clear filters</button>
                </div>

                <div id="no-matches" class="card message" hidden>
                    <h3>No matching jobs</h3>
                    <p>Try another keyword or clear the filters to see all recent jobs.</p>
                </div>

                <div class="listings">
                    <?php foreach ($jobs as $job): ?>
                        <article class="card job">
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
                            </details>
                        </article>
                    <?php endforeach; ?>
                </div>

                <script>
                    // Search the cards PHP already built, without another RabbitMQ request.
                    const filters = document.getElementById('filters');
                    const keyword = document.getElementById('keyword');
                    const agency = document.getElementById('agency');
                    const level = document.getElementById('level');
                    const clear = document.getElementById('clear');
                    const cards = document.querySelectorAll('.job');

                    function filterJobs() {
                        const term = keyword.value.trim().toLowerCase();
                        let visible = 0;

                        for (const card of cards) {
                            const title = card.querySelector('h3').textContent;
                            const employer = card.querySelector('.agency').textContent.trim();
                            const career = card.querySelector('.level').textContent.trim();
                            const id = card.querySelector('.job-id').textContent;
                            const text = (title + ' ' + employer + ' ' + id).toLowerCase();

                            const matches = text.includes(term)
                                && (!agency.value || agency.value === employer)
                                && (!level.value || level.value === career);

                            card.hidden = !matches;
                            if (matches) visible++;
                        }

                        const filtered = Boolean(term || agency.value || level.value);
                        const total = cards.length + (cards.length === 1 ? ' recent job' : ' recent jobs');
                        document.getElementById('count').textContent = filtered ? visible + ' of ' + total : total;
                        document.getElementById('no-matches').hidden = visible !== 0;
                        clear.hidden = !filtered;
                    }

                    filters.addEventListener('submit', function (event) {
                        event.preventDefault();
                        filterJobs();
                    });

                    clear.addEventListener('click', function () {
                        filters.reset();
                        filterJobs();
                        keyword.focus();
                    });

                    filters.hidden = false;
                    filterJobs();
                </script>
            <?php endif; ?>

            <?php if ($errorMessage === ''): ?>
                <p class="account">Signed in as <?= escapeHtml($username) ?></p>
            <?php endif; ?>
        </div>
    </main>
</body>
</html>
