-- Preserve the original IDs used by jobs.ref_id and frozen web bundles.
CREATE TABLE study_docs_new (
  id INTEGER PRIMARY KEY, course_id INTEGER NOT NULL REFERENCES courses(id), week INTEGER NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('preview', 'review', 'lecture')),
  mode TEXT NOT NULL CHECK (mode IN ('api','web')),
  status TEXT NOT NULL CHECK (status IN ('queued','running','awaiting_paste','ready','failed')),
  sources TEXT NOT NULL,
  prompt_version TEXT NOT NULL, model TEXT,
  raw_markdown TEXT, warnings TEXT NOT NULL DEFAULT '[]',
  docx_path TEXT, docx_sha256 TEXT, error_code TEXT, created_at TEXT NOT NULL, finished_at TEXT,
  audited_markdown TEXT);

INSERT INTO study_docs_new (
  id, course_id, week, kind, mode, status, sources, prompt_version, model, raw_markdown,
  warnings, docx_path, docx_sha256, error_code, created_at, finished_at, audited_markdown
)
SELECT
  id, course_id, week, kind, mode, status, sources, prompt_version, model, raw_markdown,
  warnings, docx_path, docx_sha256, error_code, created_at, finished_at, audited_markdown
FROM study_docs;

DROP TABLE study_docs;
ALTER TABLE study_docs_new RENAME TO study_docs;
