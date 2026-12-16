<?php
require_once __DIR__ . '/planner.php';
$data = loadPlanner('dashboard');
$prefs = $data['preferences'];
$matching = $prefs['career_level'] !== '' || $prefs['keywords'] !== '';
$jobs = $matching ? $data['recommendations'] : array_slice($data['jobs'], 0, 3);

plannerHeader(
    $data,
    'Welcome back, ' . $data['username'],
    $matching
        ? 'Find new matches for the week of ' . $data['weekLabel'] . '.'
        : 'Choose a career level or keywords to get weekly job matches.'
);
?>

<div class="dashboard <?= $matching ? '' : 'first-visit' ?>">
    <section class="shortlist">
        <div class="results-bar">
            <h2><?= $matching ? 'This week’s matches' : 'Recent city jobs' ?></h2>
            <a href="jobs.php">Browse jobs <span aria-hidden="true">→</span></a>
        </div>
        <?php if ($matching): ?>
            <p class="edit-preferences"><a href="#preferences">Edit job preferences</a></p>
        <?php endif; ?>
        <?php if ($jobs): ?>
            <div class="stack">
                <?php foreach ($jobs as $job): ?>
                    <?php jobCard($job, $data); ?>
                <?php endforeach; ?>
            </div>
        <?php elseif (!$data['jobs']): ?>
            <?php emptyJobs('No listings yet', 'City jobs will appear here once they’ve been collected.'); ?>
        <?php else: ?>
            <?php emptyJobs('No new matches this week', 'Try a broader keyword or browse recent city jobs. Your saved jobs are still in My plan.'); ?>
        <?php endif; ?>
    </section>

    <aside class="stack">
        <section class="card" id="preferences">
            <h2>Job preferences</h2>
            <p>See matching jobs first collected since Monday. We skip jobs you save, mark applied or dismiss.</p>
            <form action="dashboard.php" method="POST">
                <input type="hidden" name="action" value="save_preferences">
                <input type="hidden" name="csrf" value="<?= escapeHtml($data['csrf']) ?>">

                <label for="career-level">Career level</label>
                <select name="career_level" id="career-level">
                    <option value="">All career levels</option>
                    <?php foreach (['Student', 'Entry-Level'] as $level): ?>
                        <option value="<?= $level ?>"<?= $level === $prefs['career_level'] ? ' selected' : '' ?>>
                            <?= $level ?>
                        </option>
                    <?php endforeach; ?>
                </select>

                <label for="keywords">Keywords</label>
                <input id="keywords" name="keywords" type="text" maxlength="120" placeholder="network, help desk"
                       value="<?= escapeHtml($prefs['keywords']) ?>" aria-describedby="keyword-help">
                <p id="keyword-help">Separate words or phrases with commas. Any one can match a job title or agency.</p>
                <button type="submit" class="primary">Save preferences</button>
                <?php if ($matching): ?>
                    <p class="hint">To pause matches, select all career levels and clear your keywords, then save.</p>
                <?php endif; ?>
            </form>
        </section>

        <section class="card guide">
            <h2>Reading a job listing</h2>
            <details>
                <summary>Career level</summary>
                <p>Look for student roles if you’re in school or entry-level roles if you’re starting your career.</p>
            </details>
            <details>
                <summary>Salary range</summary>
                <p>Check whether the pay is hourly or annual before comparing two offers.</p>
            </details>
            <details>
                <summary>Job ID</summary>
                <p>The city gives each posting an ID. We use it to remember your decision even when the city updates the listing.</p>
            </details>
        </section>
    </aside>
</div>

<?php plannerFooter($data);
