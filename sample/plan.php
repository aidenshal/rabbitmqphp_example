<?php
require_once __DIR__ . '/planner.php';
$data = loadPlanner('plan');
$history = ($_GET['view'] ?? '') === 'history';
$jobs = $history ? $data['history'] : $data['plan'];
plannerHeader(
    $data,
    'My plan',
    'Week of ' . $data['weekLabel'] . ' · New York time'
);
?>

<div class="tabs">
    <a href="plan.php"<?= !$history ? ' aria-current="page"' : '' ?>>
        Saved this week <span class="count"><?= count($data['plan']) ?></span>
    </a>
    <a href="plan.php?view=history"<?= $history ? ' aria-current="page"' : '' ?>>
        History <span class="count"><?= count($data['history']) ?></span>
    </a>
</div>

<section>
    <div class="results-bar">
        <h2><?= $history ? 'Job history' : 'Saved jobs' ?></h2>
        <a href="jobs.php">Browse jobs <span aria-hidden="true">→</span></a>
    </div>
    <?php if ($history): ?>
        <p class="intro">Your latest decision for each job stays here, including jobs saved in past weeks. Save a job again to move it into this week’s plan.</p>
    <?php else: ?>
        <p class="intro">Apply through NYC Jobs, then mark the job applied here. Applied and dismissed jobs move to History.</p>
    <?php endif; ?>

    <?php if ($jobs): ?>
        <div class="listings">
            <?php foreach ($jobs as $job): ?>
                <?php jobCard($job, $data); ?>
            <?php endforeach; ?>
        </div>
    <?php elseif ($history): ?>
        <?php emptyJobs('No history yet', 'Past saves, applications and dismissed jobs will appear here.'); ?>
    <?php else: ?>
        <?php emptyJobs('No saved jobs this week', 'Choose “Save for this week” on any job to add it to your plan.'); ?>
    <?php endif; ?>
</section>

<?php plannerFooter($data);
