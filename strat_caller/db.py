"""Strat caller DB: schema, playbook seed, squad seed.

    python -m strat_caller.db            # create data/strat_caller/strats.db, load playbook + squad (+ profile.json)
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

from backend.config import DATA_DIR

HERE = Path(__file__).resolve().parent
OUT_DIR = DATA_DIR / "strat_caller"
DB_PATH = OUT_DIR / "strats.db"
PROFILE_PATH = OUT_DIR / "profile.json"
PLAYBOOK_PATH = HERE / "playbook.json"
SQUAD_PATH = DATA_DIR / "squad.json"
PLAYERS_JSON = DATA_DIR / "players.json"
PARTY_SIZES = (4, 5)


def connect(path: Path | str = DB_PATH) -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript((HERE / "schema.sql").read_text(encoding="utf-8"))
    if "finish" not in {r["name"] for r in conn.execute("PRAGMA table_info(calls)")}:   # a DB from before finishes
        conn.execute("ALTER TABLE calls ADD COLUMN finish TEXT")
    return conn


def _js(v):
    return None if v is None else json.dumps(v, ensure_ascii=False)


def seed_strats(conn: sqlite3.Connection, playbook: dict) -> int:
    """Upsert every strat (keeping a strat's `enabled` flag) and a Beta(1,1) stats row per round type x party size."""
    cols = ["id", "map", "side", "family", "name", "round_types", "call", "call_full", "slots", "guest_slot",
            "utility", "trigger", "prereq", "fake_duration_s", "max_per_half", "decision_tree", "notes", "inspired_by"]
    json_cols = {"round_types", "slots", "utility", "decision_tree"}
    upd = ", ".join(f"{c}=excluded.{c}" for c in cols[1:])
    with conn:
        for s in playbook["strats"]:
            vals = [_js(s.get(c)) if c in json_cols else s.get(c) for c in cols]
            conn.execute(f"INSERT INTO strats ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))}) "
                         f"ON CONFLICT(id) DO UPDATE SET {upd}", vals)
            for rt in s["round_types"]:
                for n in PARTY_SIZES:
                    conn.execute("INSERT OR IGNORE INTO strat_stats (strat_id, map, side, round_type, party_size) "
                                 "VALUES (?, ?, ?, ?, ?)", (s["id"], s["map"], s["side"], rt, n))
    return len(playbook["strats"])


def seed_players(conn: sqlite3.Connection, squad: dict, nicks: dict, profile: dict | None = None) -> int:
    """Squad members from the cs2-watcher app become core players. Slots come from profile.json when there is one;
    discord_id / faceit_id are never touched here (they are filled by hand)."""
    prof = (profile or {}).get("players", {})
    with conn:
        for m in squad.get("members", []):
            sid = str(m["steamid"])
            nick = (nicks.get(sid) or {}).get("name") or m.get("name") or sid
            p = prof.get(sid, {})
            pref, avoid = _js(p.get("preferred_slots", [])), _js(p.get("avoid_slots", []))
            conn.execute(
                "INSERT INTO players (nick, steam_id64, preferred_slots, avoid_slots, is_core) VALUES (?, ?, ?, ?, 1) "
                "ON CONFLICT(steam_id64) DO UPDATE SET nick=excluded.nick, "
                "preferred_slots=CASE WHEN ? THEN excluded.preferred_slots ELSE players.preferred_slots END, "
                "avoid_slots=CASE WHEN ? THEN excluded.avoid_slots ELSE players.avoid_slots END",
                (nick, sid, pref, avoid, bool(p), bool(p)))
    return len(squad.get("members", []))


def _load(path: Path, default=None):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def main(argv: list[str]) -> None:
    conn = connect()
    n = seed_strats(conn, _load(PLAYBOOK_PATH))
    squad = _load(SQUAD_PATH, {})
    if not squad.get("members"):
        print(f"no squad in {SQUAD_PATH}: set it up in the app (Squad montage) first")
    p = seed_players(conn, squad, _load(PLAYERS_JSON, {}), _load(PROFILE_PATH))
    count = conn.execute("SELECT count(*) FROM strats").fetchone()[0]
    print(f"{DB_PATH}: {count} strats (playbook has {n}), {p} squad players"
          + ("" if PROFILE_PATH.exists() else " (no profile.json yet: run python -m strat_caller.profile)"))


if __name__ == "__main__":
    main(sys.argv[1:])
