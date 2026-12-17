CREATE TABLE IF NOT EXISTS students (
  id TEXT PRIMARY KEY,
  email TEXT NOT NULL UNIQUE,
  pass_hash TEXT NOT NULL,
  created_at TEXT NOT NULL,
  last_login_at TEXT,
  status TEXT NOT NULL DEFAULT 'active',
  daily_cap INTEGER
);
CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY,
  student_id TEXT NOT NULL,
  token_hash TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  user_agent TEXT
);
CREATE TABLE IF NOT EXISTS projects (
  id TEXT PRIMARY KEY,
  student_id TEXT NOT NULL,
  name TEXT NOT NULL DEFAULT '',
  subject TEXT NOT NULL DEFAULT '',
  topic TEXT NOT NULL DEFAULT '',
  state TEXT NOT NULL DEFAULT '{}',
  version INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  deleted INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS projects_student ON projects(student_id, deleted);
CREATE TABLE IF NOT EXISTS project_assets (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  mime TEXT NOT NULL,
  bytes BLOB,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS assets_project ON project_assets(project_id);
CREATE TABLE IF NOT EXISTS project_events (
  id TEXT PRIMARY KEY,
  project_id TEXT,
  student_id TEXT,
  kind TEXT NOT NULL,
  section TEXT,
  provider TEXT,
  ms INTEGER,
  ok INTEGER,
  detail TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS events_project ON project_events(project_id, created_at);
CREATE TABLE IF NOT EXISTS exports (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  student_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS usage (
  id TEXT PRIMARY KEY,
  student_id TEXT NOT NULL,
  day TEXT NOT NULL,
  provider TEXT NOT NULL,
  calls INTEGER NOT NULL DEFAULT 0,
  tokens INTEGER NOT NULL DEFAULT 0,
  UNIQUE (student_id, day, provider)
);
CREATE TABLE IF NOT EXISTS key_state (
  provider TEXT NOT NULL,
  key_label TEXT NOT NULL,
  next_at REAL NOT NULL DEFAULT 0,
  fails INTEGER NOT NULL DEFAULT 0,
  day TEXT,
  day_calls INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (provider, key_label)
);

CREATE TABLE IF NOT EXISTS errors (
  id TEXT PRIMARY KEY,
  ts TEXT NOT NULL,
  request_id TEXT NOT NULL,
  route TEXT NOT NULL,
  method TEXT NOT NULL,
  status INTEGER NOT NULL,
  message TEXT NOT NULL,
  detail TEXT,
  student_id TEXT,
  source TEXT NOT NULL DEFAULT 'server'
);
CREATE INDEX IF NOT EXISTS errors_ts ON errors(ts);
CREATE INDEX IF NOT EXISTS errors_route ON errors(route, message);

ALTER TABLE errors ADD COLUMN IF NOT EXISTS source TEXT NOT NULL DEFAULT 'server';

CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT,
  updated_at TEXT,
  updated_by TEXT
);
CREATE TABLE IF NOT EXISTS admin_actions (
  id TEXT PRIMARY KEY,
  actor TEXT NOT NULL,
  action TEXT NOT NULL,
  target TEXT,
  before_value TEXT,
  after_value TEXT,
  ip TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS admin_actions_ts ON admin_actions(created_at);

ALTER TABLE students ADD COLUMN IF NOT EXISTS daily_cap INTEGER;

CREATE TABLE IF NOT EXISTS invite_codes (
  code TEXT PRIMARY KEY,
  created_at TEXT NOT NULL,
  created_by TEXT,
  max_uses INTEGER,
  uses INTEGER NOT NULL DEFAULT 0,
  expires_at TEXT,
  revoked INTEGER NOT NULL DEFAULT 0,
  note TEXT
);
CREATE INDEX IF NOT EXISTS invite_codes_created ON invite_codes(created_at);

CREATE TABLE IF NOT EXISTS password_resets (
  id TEXT PRIMARY KEY,
  email TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  created_at TEXT NOT NULL,
  code_hash TEXT,
  code_at TEXT,
  used_at TEXT,
  ip TEXT
);
CREATE INDEX IF NOT EXISTS password_resets_email ON password_resets(email, status);
