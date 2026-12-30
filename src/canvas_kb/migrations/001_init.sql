CREATE TABLE courses (
  id INTEGER PRIMARY KEY, canvas_id INTEGER UNIQUE,   -- canvas_id NULL = 无 Token 时手工建的课
  code TEXT NOT NULL, name TEXT NOT NULL,
  folder TEXT NOT NULL UNIQUE,                        -- 创建后不随课程改名
  time_zone TEXT,                                     -- 学校时区，用于显示 DDL
  echo_dirs TEXT NOT NULL DEFAULT '[]',               -- 已认领的 Echo 目录名
  active INTEGER NOT NULL DEFAULT 1, last_synced_at TEXT);
CREATE TABLE sources (                                -- 课件与字幕共用
  id INTEGER PRIMARY KEY, course_id INTEGER REFERENCES courses(id),  -- NULL = 待认领
  kind TEXT NOT NULL CHECK (kind IN ('slide','transcript')),
  origin TEXT NOT NULL CHECK (origin IN ('canvas','echo','upload')),
  external_id TEXT NOT NULL,                          -- Canvas file id / Echo 相对路径 / 上传 UUID
  title TEXT NOT NULL, path TEXT NOT NULL, sha256 TEXT NOT NULL, bytes INTEGER NOT NULL,
  remote_updated_at TEXT, recorded_on TEXT, duration_s INTEGER,      -- 后两项仅字幕
  week INTEGER, week_hint INTEGER,                    -- NULL = 未归类；hint 是 Echo 的 Wxx
  assigned_by TEXT NOT NULL DEFAULT 'rule' CHECK (assigned_by IN ('rule','user')),
  text_status TEXT NOT NULL DEFAULT 'pending'
    CHECK (text_status IN ('pending','ok','partial','no_text','unsupported','error')),
  page_count INTEGER, empty_pages TEXT NOT NULL DEFAULT '[]',
  missing INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
  UNIQUE (origin, external_id));
CREATE INDEX sources_by_week ON sources(course_id, week, kind);
CREATE TABLE study_docs (                             -- 每次生成一行，最新 ready 行为当前版本
  id INTEGER PRIMARY KEY, course_id INTEGER NOT NULL REFERENCES courses(id), week INTEGER NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('preview','review')),
  mode TEXT NOT NULL CHECK (mode IN ('api','web')),
  status TEXT NOT NULL CHECK (status IN ('queued','running','awaiting_paste','ready','failed')),
  sources TEXT NOT NULL,                              -- [{id,label:"S1",sha256}] 来源快照
  prompt_version TEXT NOT NULL, model TEXT,
  raw_markdown TEXT, warnings TEXT NOT NULL DEFAULT '[]',
  docx_path TEXT, docx_sha256 TEXT, error_code TEXT, created_at TEXT NOT NULL, finished_at TEXT);
CREATE TABLE assignments (
  id INTEGER PRIMARY KEY, course_id INTEGER NOT NULL REFERENCES courses(id), canvas_id INTEGER NOT NULL,
  title TEXT NOT NULL, due_at TEXT, points REAL, html_url TEXT NOT NULL,
  submission_state TEXT NOT NULL,                     -- Canvas 事实
  done_override INTEGER,                              -- NULL 跟随 Canvas，1/0 为学生手动
  UNIQUE (course_id, canvas_id));
CREATE TABLE jobs (
  id INTEGER PRIMARY KEY, kind TEXT NOT NULL CHECK (kind IN ('sync','generate')),
  ref_id INTEGER,                                     -- generate 指向 study_docs.id
  status TEXT NOT NULL CHECK (status IN ('queued','running','succeeded','failed','cancelled')),
  stage TEXT, done INTEGER, total INTEGER, result TEXT, error_code TEXT, error_message TEXT,
  created_at TEXT NOT NULL, finished_at TEXT);
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
