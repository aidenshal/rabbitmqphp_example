-- Run after users, sessions and 001_applyweek_jobs.sql, before starting the new worker.
-- On a repeat run, keep the original first collection date for every posting.
SET @applyweek_migration = IF(
    EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = DATABASE() AND table_name = 'applyweek_jobs'
          AND column_name = 'first_collected_at'
    ),
    'SELECT 1',
    'ALTER TABLE applyweek_jobs ADD COLUMN first_collected_at DATETIME NULL'
);
PREPARE add_first_collection FROM @applyweek_migration;
EXECUTE add_first_collection;
DEALLOCATE PREPARE add_first_collection;

-- Legacy rows retained only their most recent collection date.
UPDATE applyweek_jobs SET first_collected_at = collected_at WHERE first_collected_at IS NULL;

CREATE TABLE IF NOT EXISTS applyweek_preferences (
    user_id INT UNSIGNED NOT NULL PRIMARY KEY,
    career_level ENUM('', 'Student', 'Entry-Level') NOT NULL DEFAULT '',
    keywords VARCHAR(120) NOT NULL DEFAULT '',
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- One current decision per student and NYC job ID, independent of weekly imports.
CREATE TABLE IF NOT EXISTS applyweek_actions (
    user_id INT UNSIGNED NOT NULL,
    job_id VARCHAR(32) NOT NULL,
    status ENUM('saved', 'applied', 'dismissed') NOT NULL,
    week_start DATE NOT NULL,
    updated_at DATETIME NOT NULL,
    PRIMARY KEY (user_id, job_id),
    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY (job_id) REFERENCES applyweek_jobs(job_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
