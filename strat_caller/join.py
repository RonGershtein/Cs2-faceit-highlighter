"""After the match: pair each call with the demo round it was made for, update strat_stats, and suggest playbook
edits (PLAN.md §9). Suggestions are never applied on their own; the bot posts them with approve / reject buttons.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

MIN_ROUNDS_TO_JUDGE = 15
DISABLE_BELOW = 0.30


def apply_outcomes(conn: sqlite3.Connection, match_id: str, rounds: list[dict]) -> int:
    """Pure DB step: rounds = [{"num", "won"}] from the demo. Only calls without an outcome are touched, so a second
    run of the same match changes nothing."""
    won = {r["num"]: r["won"] for r in rounds}
    n = 0
    with conn:
        calls = conn.execute("SELECT id, round_num, strat_id, map, side, round_type, party_size FROM calls "
                             "WHERE faceit_match_id=? AND outcome IS NULL AND strat_id IS NOT NULL",
                             (match_id,)).fetchall()
        for c in calls:
            if c["round_num"] not in won:
                continue
            res = "win" if won[c["round_num"]] else "loss"
            conn.execute("UPDATE calls SET outcome=? WHERE id=?", (res, c["id"]))
            key = (c["strat_id"], c["map"], c["side"], c["round_type"], c["party_size"])
            conn.execute("INSERT OR IGNORE INTO strat_stats (strat_id, map, side, round_type, party_size) "
                         "VALUES (?, ?, ?, ?, ?)", key)
            col = "wins" if res == "win" else "losses"
            conn.execute(f"UPDATE strat_stats SET {col}={col}+1 WHERE strat_id=? AND map=? AND side=? "
                         "AND round_type=? AND party_size=?", key)
            n += 1
        conn.execute("UPDATE matches SET joined=1 WHERE faceit_match_id=?", (match_id,))
    return n


def join_parsed(conn: sqlite3.Connection, match_id: str, demo: Path, parsed: dict | None) -> int:
    """Store the match and pair its calls. parsed = profile.extract_file(demo); a demo without the squad pairs 0."""
    rounds = (parsed or {}).get("rounds", [])
    with conn:
        conn.execute("INSERT INTO matches (faceit_match_id, map, demo_path) VALUES (?, ?, ?) "
                     "ON CONFLICT(faceit_match_id) DO UPDATE SET demo_path=excluded.demo_path",
                     (match_id, (parsed or {}).get("map"), str(demo)))
    return apply_outcomes(conn, match_id, rounds) if rounds else 0


def strat_table(conn: sqlite3.Connection, map_name: str | None = None) -> list[dict]:
    """Win rate per strat over every round type and party size, most played first."""
    q = ("SELECT s.id, s.name, s.map, s.side, s.enabled, coalesce(sum(t.wins),0) w, coalesce(sum(t.losses),0) l "
         "FROM strats s LEFT JOIN strat_stats t ON t.strat_id=s.id "
         + ("WHERE s.map=? " if map_name else "") + "GROUP BY s.id ORDER BY (w+l) DESC, s.id")
    return [dict(r) for r in conn.execute(q, (map_name,) if map_name else ())]


def suggestions(conn: sqlite3.Connection) -> list[dict]:
    """Enabled strats that lose often enough to be cut, judged within one round type: a CT setup also played on
    ecos must not be cut for its eco losses. [{"strat_id", "text"}]"""
    out = []
    rows = conn.execute("SELECT s.id, s.name, s.map, s.side, t.round_type, sum(t.wins) w, sum(t.losses) l "
                        "FROM strats s JOIN strat_stats t ON t.strat_id=s.id WHERE s.enabled=1 "
                        "GROUP BY s.id, t.round_type ORDER BY s.id")
    for r in rows:
        n = r["w"] + r["l"]
        if n >= MIN_ROUNDS_TO_JUDGE and r["w"] / n < DISABLE_BELOW and r["id"] not in {o["strat_id"] for o in out}:
            out.append({"strat_id": r["id"], "text": f"Turn off {r['name']} ({r['map']} {r['side']})? "
                                                     f"{r['w']}/{n} won on {r['round_type']}"})
    return out
