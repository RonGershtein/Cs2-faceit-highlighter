-- Strat caller DB (PLAN.md §2). A separate file from data/app.db: the app already has a per-demo `players` table.
CREATE TABLE IF NOT EXISTS players (
  id INTEGER PRIMARY KEY,
  nick TEXT NOT NULL,
  real_name TEXT,
  discord_id TEXT UNIQUE,
  steam_id64 TEXT UNIQUE,
  faceit_id TEXT UNIQUE,
  preferred_slots TEXT,      -- JSON array, best first
  avoid_slots TEXT,          -- JSON array
  is_core INTEGER DEFAULT 1, -- 0 = random/guest
  active INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS strats (
  id TEXT PRIMARY KEY,
  map TEXT NOT NULL,
  side TEXT NOT NULL,            -- 'T' | 'CT'
  family TEXT NOT NULL,
  name TEXT NOT NULL,
  round_types TEXT NOT NULL,     -- JSON array
  call TEXT NOT NULL,            -- TTS text, fits the 6 s budget
  call_full TEXT,                -- full text for the embed
  slots TEXT NOT NULL,           -- JSON
  guest_slot TEXT,               -- least critical slot: the random gets it, or it drops at 4
  utility TEXT,                  -- JSON array
  trigger TEXT,
  prereq TEXT,
  fake_duration_s INTEGER,
  max_per_half INTEGER,
  decision_tree TEXT,            -- JSON
  notes TEXT,
  inspired_by TEXT,
  enabled INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS strat_stats (
  strat_id TEXT NOT NULL REFERENCES strats(id),
  map TEXT NOT NULL,
  side TEXT NOT NULL,
  round_type TEXT NOT NULL,
  party_size INTEGER NOT NULL,   -- 4 or 5, kept apart
  wins INTEGER DEFAULT 0,
  losses INTEGER DEFAULT 0,
  PRIMARY KEY (strat_id, map, side, round_type, party_size)
);

CREATE TABLE IF NOT EXISTS calls (
  id INTEGER PRIMARY KEY,
  faceit_match_id TEXT,
  map TEXT NOT NULL,
  round_num INTEGER,
  ct_score INTEGER NOT NULL,
  t_score INTEGER NOT NULL,
  side TEXT NOT NULL,
  round_type TEXT NOT NULL,
  strat_id TEXT REFERENCES strats(id),
  finish TEXT,                   -- the hit a house default ends in ("Default into A split"), NULL otherwise
  party_size INTEGER,
  assignment TEXT,               -- JSON: slot -> player_id
  called_at TEXT NOT NULL,       -- ISO
  outcome TEXT                   -- NULL until the join: 'win' | 'loss'
);

CREATE TABLE IF NOT EXISTS matches (
  faceit_match_id TEXT PRIMARY KEY,
  map TEXT,
  started_at TEXT,
  final_score TEXT,
  demo_path TEXT,
  joined INTEGER DEFAULT 0
);
