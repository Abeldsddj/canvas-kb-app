-- 001-003 already enforce Canvas IDs, origin and assignment state.
ALTER TABLE assignments ADD COLUMN description TEXT NOT NULL DEFAULT '';
ALTER TABLE assignments ADD COLUMN rubric TEXT NOT NULL DEFAULT '[]';
ALTER TABLE assignments ADD COLUMN submission_types TEXT NOT NULL DEFAULT '[]';
ALTER TABLE assignments ADD COLUMN allowed_extensions TEXT NOT NULL DEFAULT '[]';
ALTER TABLE assignments ADD COLUMN omit_from_final_grade INTEGER NOT NULL DEFAULT 0;
ALTER TABLE assignments ADD COLUMN missing INTEGER NOT NULL DEFAULT 0;
ALTER TABLE assignments ADD COLUMN group_name TEXT NOT NULL DEFAULT '';
ALTER TABLE assignments ADD COLUMN group_weight REAL;

-- SQLite can't extend a CHECK in place. Keep source IDs, job refs and snapshots.
CREATE TABLE sources_new (
  id INTEGER PRIMARY KEY, course_id INTEGER REFERENCES courses(id),
  kind TEXT NOT NULL CHECK (kind IN ('slide','transcript','task')),
  origin TEXT NOT NULL CHECK (origin IN ('canvas','echo','upload')), external_id TEXT NOT NULL,
  title TEXT NOT NULL, path TEXT NOT NULL, sha256 TEXT NOT NULL, bytes INTEGER NOT NULL,
  remote_updated_at TEXT, recorded_on TEXT, duration_s INTEGER, week INTEGER, week_hint INTEGER,
  assigned_by TEXT NOT NULL DEFAULT 'rule' CHECK (assigned_by IN ('rule','user')),
  text_status TEXT NOT NULL DEFAULT 'pending'
    CHECK (text_status IN ('pending','ok','partial','no_text','unsupported','error')),
  page_count INTEGER, empty_pages TEXT NOT NULL DEFAULT '[]',
  missing INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
  excluded INTEGER NOT NULL DEFAULT 0, placements TEXT NOT NULL DEFAULT '[]',
  UNIQUE (origin, external_id));
INSERT INTO sources_new (
  id, course_id, kind, origin, external_id, title, path, sha256, bytes, remote_updated_at,
  recorded_on, duration_s, week, week_hint, assigned_by, text_status, page_count, empty_pages,
  missing, created_at)
SELECT id, course_id, kind, origin, external_id, title, path, sha256, bytes, remote_updated_at,
  recorded_on, duration_s, week, week_hint, assigned_by, text_status, page_count, empty_pages,
  missing, created_at
FROM sources;
DROP TABLE sources;
ALTER TABLE sources_new RENAME TO sources;
CREATE INDEX sources_by_week ON sources(course_id, week, kind);

CREATE TABLE study_docs_new (
  id INTEGER PRIMARY KEY, course_id INTEGER NOT NULL REFERENCES courses(id), week INTEGER,
  kind TEXT NOT NULL CHECK (kind IN ('preview', 'review', 'lecture', 'guide')),
  mode TEXT NOT NULL CHECK (mode IN ('api','web')),
  status TEXT NOT NULL CHECK (status IN ('queued','running','awaiting_paste','ready','failed')),
  sources TEXT NOT NULL, prompt_version TEXT NOT NULL, model TEXT,
  raw_markdown TEXT, warnings TEXT NOT NULL DEFAULT '[]',
  docx_path TEXT, docx_sha256 TEXT, error_code TEXT, created_at TEXT NOT NULL, finished_at TEXT,
  audited_markdown TEXT,
  assignment_id INTEGER REFERENCES assignments(id) ON DELETE CASCADE,
  CHECK ((kind='guide' AND assignment_id IS NOT NULL AND week IS NULL)
      OR (kind<>'guide' AND assignment_id IS NULL AND week IS NOT NULL)));
INSERT INTO study_docs_new (
  id, course_id, week, kind, mode, status, sources, prompt_version, model, raw_markdown,
  warnings, docx_path, docx_sha256, error_code, created_at, finished_at, audited_markdown)
SELECT id, course_id, week, kind, mode, status, sources, prompt_version, model, raw_markdown,
  warnings, docx_path, docx_sha256, error_code, created_at, finished_at, audited_markdown
FROM study_docs;
DROP TABLE study_docs;
ALTER TABLE study_docs_new RENAME TO study_docs;

CREATE TABLE assignment_sources (
  assignment_id INTEGER NOT NULL REFERENCES assignments(id) ON DELETE CASCADE,
  source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
  -- A user unlink must survive the next automatic sync.
  linked INTEGER NOT NULL DEFAULT 1 CHECK (linked IN (0,1)),
  assigned_by TEXT NOT NULL DEFAULT 'rule' CHECK (assigned_by IN ('rule','user')),
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (assignment_id, source_id));
CREATE INDEX links_by_source ON assignment_sources(source_id);
CREATE INDEX guides_by_assignment ON study_docs(assignment_id) WHERE assignment_id IS NOT NULL;
