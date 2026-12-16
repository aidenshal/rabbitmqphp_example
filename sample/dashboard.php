<?php
header('Cache-Control: no-store, private');

// Reject a missing or badly formatted cookie before contacting the backend.
$token = $_COOKIE['IT490_SESSION'] ?? '';

if (!is_string($token)
    || !preg_match('/\A[a-f0-9]{64}\z/', $token)) {
    header('Location: login.php');
    exit;
}

$root = dirname(__DIR__);
chdir($root);

require_once $root . '/path.inc';
require_once $root . '/get_host_info.inc';
require_once $root . '/rabbitMQLib.inc';

$client = new rabbitMQClient(
    $root . '/testRabbitMQ.ini',
    'testServer'
);

// The backend's getJobs() checks the session before it reads any listings.
$response = $client->send_request([
    'type' => 'get_jobs',
    'token' => $token
]);

if (is_array($response) && ($response['error'] ?? '') === 'unauthorized') {
    header('Location: login.php');
    exit;
}

// A failed request is different from a valid account with zero jobs.
if (!is_array($response)
    || ($response['ok'] ?? false) !== true
    || !is_string($response['username'] ?? null)
    || !is_array($response['jobs'] ?? null)) {
    http_response_code(503);
    exit('Dashboard temporarily unavailable. Please try again later.');
}

$username = $response['username'];
$recentJobs = array_slice($response['jobs'], 0, 3);
$logoutCheck = hash_hmac('sha256', 'logout', $token);

// Show text from the database without treating it as HTML.
function escapeHtml($value)
{
    return htmlspecialchars((string) $value, ENT_QUOTES | ENT_SUBSTITUTE, 'UTF-8');
}
?>
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Dashboard | ApplyWeek</title>
    <link rel="stylesheet" href="assets/style.css">
    <style>
        /* The shared stylesheet supplies the colors, logo layout and buttons. */
        h1, h2, h3, p { margin: 0; }
        h1, h2, h3 { line-height: 1.2; letter-spacing: -0.025em; }
        h2 { font-size: 23px; }
        h3 { font-size: 19px; }
        p { color: var(--soft); }
        a:focus-visible, button:focus-visible, summary:focus-visible {
            outline: 3px solid #3489c8;
            outline-offset: 3px;
        }

        /* Signed-in navigation */
        nav, nav a { height: 100%; }
        nav a, .logout, .location, .all-jobs {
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
        .greeting { width: 52%; padding: 42px 0 48px; }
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

        /* Recent listings and the guide to the fields. */
        .dashboard {
            display: grid;
            grid-template-columns: minmax(0, 2fr) minmax(260px, 1fr);
            gap: 32px;
            margin-block: 36px;
        }
        .section-title {
            display: flex;
            flex-wrap: wrap;
            align-items: center;
            justify-content: space-between;
            gap: 12px;
            margin-bottom: 18px;
        }
        .all-jobs {
            color: var(--green);
            font-size: 15px;
            font-weight: 600;
            text-decoration: none;
        }
        .all-jobs:hover { text-decoration: underline; }
        .card {
            background: var(--card);
            border: 1px solid var(--line);
            border-radius: 16px;
            padding: 22px;
            box-shadow: 0 2px 5px #102f2d08;
            overflow-wrap: anywhere;
        }
        .card + .card { margin-top: 14px; }
        .card p { margin-top: 6px; }
        .level {
            display: inline-block;
            background: #e4f6ec;
            color: var(--deep);
            font-size: 14px;
            font-weight: 600;
            padding: 4px 10px;
            border-radius: 7px;
            margin-top: 14px;
        }
        .empty { text-align: center; padding: 42px 20px; }
        .empty svg { color: var(--green); margin-bottom: 12px; }
        .empty p { max-width: 350px; margin-inline: auto; }
        aside { align-self: start; }
        aside h2 { font-size: 20px; margin-bottom: 10px; }
        details { padding-block: 13px; }
        details + details { border-top: 1px solid var(--line); }
        summary { font-weight: 600; cursor: pointer; }
        summary::marker { color: var(--green); }
        details p { font-size: 15px; }

        /* Stack the panels and give navigation its own row on small screens. */
        @media (max-width: 800px) {
            .dashboard { grid-template-columns: 1fr; gap: 22px; margin-block: 24px; }
        }
        @media (max-width: 720px) {
            .header-inner { flex-wrap: wrap; height: auto; padding-top: 12px; }
            .brand { font-size: 21px; gap: 6px; }
            nav { order: 1; width: 100%; height: 52px; margin-left: 0; gap: 26px; }
            .greeting { width: 100%; padding: 28px 0 0; }
            .welcome { padding-bottom: 30%; }
            .welcome::before { width: 100%; background-size: 100% auto; mask-image: none; }
            .section-title h2 { font-size: 20px; }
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
                <a href="dashboard.php" aria-current="page">Dashboard</a>
                <a href="jobs.php">Browse jobs</a>
            </nav>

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
                    <h1>Welcome back, <?= escapeHtml($username) ?></h1>
                    <p>Explore student and entry-level jobs with city agencies.</p>
                </div>
            </div>
        </div>

        <div class="wrap dashboard">
            <section>
                <div class="section-title">
                    <h2>Recent city jobs</h2>
                    <a class="all-jobs" href="jobs.php">Browse jobs <span aria-hidden="true">→</span></a>
                </div>

                <?php if ($recentJobs === []): ?>
                    <div class="card empty">
                        <svg width="48" height="48" viewBox="0 0 48 48" aria-hidden="true"
                             fill="none" stroke="currentColor" stroke-width="2.5">
                            <rect x="4" y="13" width="40" height="29" rx="6" fill="#e4f6ec"/>
                            <path d="M16 13V9a3 3 0 0 1 3-3h10a3 3 0 0 1 3 3v4M4 23q20 9 40 0M24 24v7"/>
                        </svg>
                        <h3>No listings yet</h3>
                        <p>Once jobs are collected, you’ll see the three most recent listings here.</p>
                    </div>
                <?php else: ?>
                    <?php foreach ($recentJobs as $job): ?>
                        <article class="card">
                            <h3><?= escapeHtml($job['title'] ?? 'Untitled') ?></h3>
                            <p><?= escapeHtml($job['agency'] ?? 'Agency not listed') ?></p>
                            <span class="level"><?= escapeHtml($job['career_level'] ?? 'Level not listed') ?></span>
                        </article>
                    <?php endforeach; ?>
                <?php endif; ?>
            </section>

            <aside class="card">
                <h2>Reading a job listing</h2>
                <details open>
                    <summary>Career level</summary>
                    <p>Look for student roles if you're enrolled in school or entry-level roles if you're starting your career.</p>
                </details>
                <details>
                    <summary>Salary range</summary>
                    <p>Check whether the pay is hourly or annual before comparing two offers.</p>
                </details>
                <details>
                    <summary>Job ID</summary>
                    <p>Keep the job ID from the jobs page. It identifies the exact posting even when several roles have the same title.</p>
                </details>
            </aside>
        </div>
    </main>
</body>
</html>
