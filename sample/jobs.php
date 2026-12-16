<?php
require_once __DIR__ . '/planner.php';
$data = loadPlanner('jobs');
$jobs = $data['jobs'];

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

plannerHeader($data, 'Find your next job', 'Browse up to 50 recent listings from NYC agencies.');
?>

<?php if (!$jobs): ?>
    <?php emptyJobs('No listings yet', 'City jobs will appear here once they’ve been collected.'); ?>
    <p class="account"><a href="dashboard.php">Back to dashboard</a></p>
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
            <?php jobCard($job, $data); ?>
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

        // Keep filters for one redirect after a job action, in this tab only.
        try {
            const key = 'applyweek.jobFilters';
            const saved = sessionStorage.getItem(key);
            sessionStorage.removeItem(key);
            if (saved && new URLSearchParams(location.search).has('notice')) {
                [keyword.value, agency.value, level.value] = JSON.parse(saved);
            }
            for (const form of document.querySelectorAll('.actions')) {
                form.addEventListener('submit', function () {
                    sessionStorage.setItem(key, JSON.stringify([keyword.value, agency.value, level.value]));
                });
            }
        } catch {
            // Private browsing may disable storage. Search still works.
        }

        filters.hidden = false;
        filterJobs();
    </script>
<?php endif; ?>

<?php plannerFooter($data); ?>
