CREATE TABLE IF NOT EXISTS course_rollup_weeks (
    course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
    week INTEGER NOT NULL,
    topic_title TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN ('ready', 'incomplete')),
    body_markdown TEXT NOT NULL DEFAULT '',
    source_fingerprint TEXT NOT NULL DEFAULT '',
    source_names_json TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (course_id, week)
);

CREATE TABLE IF NOT EXISTS course_rollups (
    course_id INTEGER PRIMARY KEY REFERENCES courses(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'idle' CHECK (status IN ('idle', 'generating', 'ready', 'failed')),
    covered_weeks_json TEXT NOT NULL DEFAULT '[]',
    cross_week_markdown TEXT NOT NULL DEFAULT '',
    full_markdown TEXT NOT NULL DEFAULT '',
    docx_path TEXT,
    docx_sha256 TEXT,
    warnings_json TEXT NOT NULL DEFAULT '[]',
    error_message TEXT,
    updated_at TEXT NOT NULL
);
