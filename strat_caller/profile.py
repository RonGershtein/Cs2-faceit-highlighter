"""Stage 0 (HANDOFF.md): profile the squad from a folder of FACEIT demos.

    python -m strat_caller.profile <demo folder> [-o data/strat_caller/profile.json]

Per player: the role they actually play (entry / trade / util / lurk / awp) -> preferred_slots / avoid_slots.
Per map+side: where the team opens, how spread the first-kill time is (no default = wide spread), win rate per
round type. Events plus one tick snapshot per round only, so a demo takes seconds, not the full replay parse.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from demoparser2 import DemoParser

from backend.ingest import decompress_zst
from backend.parser import TICKRATE, _detect_rounds, _events_dict, _sid

from .db import PROFILE_PATH, SQUAD_PATH, _load

UTIL = {"weapon_smokegrenade", "weapon_flashbang", "weapon_hegrenade", "weapon_molotov", "weapon_incgrenade"}
TRADE_WINDOW = 5 * TICKRATE
BUY_SETTLE = 3 * TICKRATE          # equipment is read 3 s after freeze end, once the buys are in
SETUP_AT = 20 * TICKRATE           # where everyone stands 20 s in: the default the team actually plays
MIN_ROUNDS_FOR_SLOTS = 30          # fewer rounds than this and the role numbers are noise
T_SLOTS = ("entry", "trade", "util", "lurk", "awp")
DEMO_EXT = (".dem", ".dem.zst")


def round_type(num: int, our_equip: float, enemy_equip: float) -> str:
    """Average equipment value per player after the buy. MR12: rounds 1 and 13 are pistols, 25+ is overtime."""
    if num > 24:
        return "overtime"
    if num in (1, 13):
        return "pistol"
    mine = "eco" if our_equip < 1500 else "force" if our_equip < 3500 else "full"
    if mine == "full" and enemy_equip < 1500:
        return "anti_eco"
    return mine


def match_id(path: Path) -> str | None:
    m = re.match(r"(1-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", path.name)
    return m.group(1) if m else None


# ---------- one demo -> round records ----------

def extract(dem: Path, squad: set[str]) -> dict | None:
    """Round records of one demo, seen from the squad's side. None when no squad member played."""
    parser = DemoParser(str(dem))
    header = parser.parse_header()
    ev = _events_dict(parser, ["round_start", "round_end", "round_freeze_end", "round_officially_ended",
                               "begin_new_match"])
    rounds = _detect_rounds(ev)
    if not rounds:
        return None
    pev = dict(parser.parse_events(["player_death", "player_hurt", "weapon_fire", "bomb_planted"],
                                   player=["last_place_name", "team_num"]))
    snap = parser.parse_ticks(["team_num", "current_equip_value", "is_alive"],
                              ticks=[r["freeze_end"] + BUY_SETTLE for r in rounds])
    setup = parser.parse_ticks(["last_place_name", "is_alive"], ticks=[r["freeze_end"] + SETUP_AT for r in rounds])
    places: dict[int, dict[str, str]] = defaultdict(dict)    # freeze_end -> sid -> place 20 s in
    for row in setup.itertuples(index=False):
        sid = _sid(row.steamid)
        if sid and row.is_alive and isinstance(row.last_place_name, str) and row.last_place_name:
            places[int(row.tick) - SETUP_AT][sid] = row.last_place_name

    teams: dict[int, dict[str, str]] = defaultdict(dict)     # tick -> sid -> 'T'|'CT'
    equip: dict[int, dict[str, float]] = defaultdict(dict)
    for row in snap.itertuples(index=False):
        sid = _sid(row.steamid)
        tn, eq = row.team_num, row.current_equip_value
        side = {2: "T", 3: "CT"}.get(int(tn)) if tn == tn and tn is not None else None   # NaN for disconnected slots
        if sid and side:
            teams[int(row.tick)][sid] = side
            equip[int(row.tick)][sid] = float(eq) if eq == eq and eq is not None else 0.0

    def by_round(name: str) -> dict[int, list[dict]]:
        out: dict[int, list[dict]] = defaultdict(list)
        df = pev.get(name)
        if df is None or not len(df):
            return out
        for e in df.sort_values("tick").to_dict("records"):
            for r in rounds:
                if r["freeze_end"] <= e["tick"] <= r["end"]:
                    out[r["num"]].append(e)
                    break
        return out

    deaths, hurts, fires, plants = (by_round(n) for n in ("player_death", "player_hurt", "weapon_fire", "bomb_planted"))
    recs = []
    for r in rounds:
        tick = r["freeze_end"] + BUY_SETTLE
        side_of = teams.get(tick, {})
        ours = [s for s in squad if s in side_of]
        if not ours:
            continue
        us = Counter(side_of[s] for s in ours).most_common(1)[0][0]
        mates = {s for s, t in side_of.items() if t == us}
        foes = {s for s, t in side_of.items() if t != us}
        avg = lambda ids: sum(equip[tick].get(s, 0) for s in ids) / max(1, len(ids))  # noqa: E731
        rec = round_record(r, us, mates, foes, deaths[r["num"]], hurts[r["num"]], fires[r["num"]], plants[r["num"]])
        rec["round_type"] = round_type(r["num"], avg(mates), avg(foes))
        rec["squad"] = sorted(ours)
        rec["places"] = {s: pl for s, pl in places.get(r["freeze_end"], {}).items() if s in mates}
        recs.append(rec)
    return {"match_id": match_id(dem), "file": dem.name, "map": header.get("map_name", ""), "rounds": recs}


def round_record(r: dict, us: str, mates: set[str], foes: set[str], deaths: list[dict], hurts: list[dict],
                 fires: list[dict], plants: list[dict]) -> dict:
    """Pure: one round's events -> what each of our players did. Times are seconds after freeze end."""
    fe = r["freeze_end"]
    sec = lambda t: round((t - fe) / TICKRATE, 1)  # noqa: E731
    per = {s: {"opening": False, "first_death": False, "kills": 0, "deaths": 0, "trades": 0, "util": 0,
               "awp_kills": 0, "clutch": False, "contact_s": None} for s in mates}
    for e in hurts + deaths:
        for k in ("attacker_steamid", "user_steamid"):
            s = _sid(e.get(k))
            if s in per and per[s]["contact_s"] is None:
                per[s]["contact_s"] = sec(e["tick"])
    for e in fires:
        s = _sid(e.get("user_steamid"))
        if s in per and e.get("weapon") in UTIL:
            per[s]["util"] += 1

    alive_us, alive_them = set(mates), set(foes)
    killed_mate_at: dict[str, int] = {}        # enemy sid -> tick he last killed one of ours
    first = deaths[0] if deaths else None
    our_first_death_seen = False
    for e in deaths:
        att, vic = _sid(e.get("attacker_steamid")), _sid(e.get("user_steamid"))
        if vic in per:
            per[vic]["deaths"] += 1
            if not our_first_death_seen:
                per[vic]["first_death"] = True
                our_first_death_seen = True
            if att in foes:
                killed_mate_at[att] = e["tick"]
        if att in per and vic in foes:
            per[att]["kills"] += 1
            if "awp" in str(e.get("weapon", "")):
                per[att]["awp_kills"] += 1
            if vic in killed_mate_at and e["tick"] - killed_mate_at[vic] <= TRADE_WINDOW:
                per[att]["trades"] += 1
        alive_us.discard(vic)
        alive_them.discard(vic)
        if len(alive_us) == 1 and alive_them:
            per[next(iter(alive_us))]["clutch"] = True
    if first:
        for k in ("attacker_steamid", "user_steamid"):
            s = _sid(first.get(k))
            if s in per:
                per[s]["opening"] = True

    plant = next((p for p in plants if _sid(p.get("user_steamid")) in mates), None)
    return {
        "num": r["num"], "side": us, "won": r["winner"] == us,
        "first_kill_s": sec(first["tick"]) if first else None,
        "first_kill_place": (first.get("user_last_place_name") or None) if first else None,
        "first_kill_ours": bool(first) and _sid(first.get("attacker_steamid")) in mates,
        "plant_site": site(plant.get("user_last_place_name")) if plant else None,
        "players": per,
    }


def site(place) -> str:
    p = str(place or "")
    return "A" if "BombsiteA" in p else "B" if "BombsiteB" in p else (p or "?")


# ---------- all demos -> profile ----------

def _q(xs: list[float]) -> dict:
    if not xs:
        return {"n": 0}
    xs = sorted(xs)
    q = statistics.quantiles(xs, n=4) if len(xs) > 1 else [xs[0]] * 3
    return {"n": len(xs), "median": round(q[1], 1), "p25": round(q[0], 1), "p75": round(q[2], 1),
            "iqr": round(q[2] - q[0], 1)}


def _rate(a: int, b: int) -> float | None:
    return round(a / b, 3) if b else None


def aggregate(matches: list[dict], names: dict[str, str]) -> dict:
    pl: dict[str, Counter] = defaultdict(Counter)
    contact: dict[str, list[float]] = defaultdict(list)
    mapside_pl: dict[str, dict[str, Counter]] = defaultdict(lambda: defaultdict(Counter))
    team: dict[str, dict] = defaultdict(lambda: {"rounds": 0, "wins": 0, "fk": [], "places": Counter(),
                                                 "plants": Counter(), "types": defaultdict(Counter),
                                                 "opening_won": 0, "setup": Counter(), "bought": 0})
    pos: dict[str, dict[str, Counter]] = defaultdict(lambda: defaultdict(Counter))
    for m in matches:
        for rec in m["rounds"]:
            key = f"{m['map']}_{rec['side']}"
            t = team[key]
            t["rounds"] += 1
            t["wins"] += rec["won"]
            t["types"][rec["round_type"]]["win" if rec["won"] else "loss"] += 1
            if rec["first_kill_s"] is not None and rec["round_type"] in ("full", "force"):
                t["fk"].append(rec["first_kill_s"])
                t["places"][rec["first_kill_place"] or "?"] += 1
                t["opening_won"] += rec["first_kill_ours"]
            if rec["side"] == "T":
                t["plants"][rec["plant_site"] or "none"] += 1
            if rec["round_type"] in ("full", "force"):
                t["bought"] += 1
                t["setup"].update(rec.get("places", {}).values())
                for sid, place in rec.get("places", {}).items():
                    pos[sid][key][place] += 1
            for sid in rec["squad"]:
                p = rec["players"][sid]
                c = pl[sid]
                c["rounds"] += 1
                c[f"rounds_{rec['side']}"] += 1
                for k in ("kills", "deaths", "trades", "util", "awp_kills"):
                    c[k] += p[k]
                c["clutch"] += p["clutch"]
                if rec["side"] == "T":
                    c["opening_T"] += p["opening"]
                    c["first_death_T"] += p["first_death"]
                if p["contact_s"] is not None:
                    contact[sid].append(p["contact_s"])
                ms = mapside_pl[sid][key]
                ms["rounds"] += 1
                ms["kills"] += p["kills"]
                ms["deaths"] += p["deaths"]
                ms["wins"] += rec["won"]

    players = {}
    for sid, c in pl.items():
        players[sid] = {
            "nick": names.get(sid, sid), "rounds": c["rounds"],
            "entry_rate": _rate(c["opening_T"], c["rounds_T"]),           # in the round's first duel, T side
            "first_death_rate_T": _rate(c["first_death_T"], c["rounds_T"]),
            "trade_per_round": _rate(c["trades"], c["rounds"]),
            "util_per_round": _rate(c["util"], c["rounds"]),
            "clutch_rate": _rate(c["clutch"], c["rounds"]),              # last of ours alive: lurk tell
            "contact_median_s": _q(contact[sid]).get("median"),
            "awp_kill_share": _rate(c["awp_kills"], c["kills"]),
            "kpr": _rate(c["kills"], c["rounds"]), "dpr": _rate(c["deaths"], c["rounds"]),
            "by_map_side": {k: {"rounds": v["rounds"], "kpr": _rate(v["kills"], v["rounds"]),
                                "dpr": _rate(v["deaths"], v["rounds"]), "win_rate": _rate(v["wins"], v["rounds"])}
                            for k, v in sorted(mapside_pl[sid].items())},
            "usual_spots": {k: [p for p, _ in v.most_common(3)] for k, v in sorted(pos[sid].items())},  # 20 s in
        }
    assign_slots(players)

    maps = {k: {"rounds": t["rounds"], "win_rate": _rate(t["wins"], t["rounds"]),
                "first_kill_s": _q(t["fk"]),                               # wide iqr = no default
                "opening_won_rate": _rate(t["opening_won"], len(t["fk"])),
                "first_kill_places": dict(t["places"].most_common(6)),
                # players per spot 20 s into a bought round: the setup you really play
                "setup_20s": {p: round(n / max(1, t["bought"]), 2) for p, n in t["setup"].most_common(8)},
                **({"plant_sites": dict(t["plants"].most_common())} if k.endswith("_T") else {}),
                "round_types": {rt: {"rounds": v["win"] + v["loss"], "win_rate": _rate(v["win"], v["win"] + v["loss"])}
                                for rt, v in sorted(t["types"].items())}}
            for k, t in sorted(team.items())}
    return {"demos": len(matches), "rounds": sum(len(m["rounds"]) for m in matches),
            "matches": [{"match_id": m["match_id"], "file": m["file"], "map": m["map"], "rounds": len(m["rounds"])}
                        for m in matches],
            "players": players, "maps": maps}


def assign_slots(players: dict) -> None:
    """Rank the squad against itself per slot: the top two slots are preferred, a slot where the player is last
    (with 3+ ranked players) is avoided. Players with too few rounds get no slots: the bot treats them as neutral."""
    metric = {
        "entry": lambda p: p["entry_rate"],
        "trade": lambda p: p["trade_per_round"],
        "util": lambda p: p["util_per_round"],
        "lurk": lambda p: (p["clutch_rate"] or 0) + (p["contact_median_s"] or 0) / 100,  # late contact breaks ties
        "awp": lambda p: p["awp_kill_share"],
    }
    ranked = {sid: p for sid, p in players.items() if p["rounds"] >= MIN_ROUNDS_FOR_SLOTS}
    pct: dict[str, dict[str, float]] = defaultdict(dict)
    for slot, f in metric.items():
        order = sorted(ranked, key=lambda s: f(ranked[s]) or 0)
        for i, sid in enumerate(order):
            pct[sid][slot] = i / (len(order) - 1) if len(order) > 1 else 0.5
    for sid, p in players.items():
        if sid not in ranked:
            p["preferred_slots"], p["avoid_slots"] = [], []
            continue
        by = sorted(T_SLOTS, key=lambda s: -pct[sid][s])
        p["slot_percentile"] = {s: round(pct[sid][s], 2) for s in T_SLOTS}
        p["preferred_slots"] = by[:2]
        p["avoid_slots"] = [s for s in T_SLOTS if pct[sid][s] == 0 and len(ranked) >= 3 and s not in by[:2]]
        if (p["awp_kill_share"] or 0) < 0.05 and "awp" not in p["avoid_slots"] + p["preferred_slots"]:
            p["avoid_slots"].append("awp")


def extract_file(path: Path, squad: set[str]) -> dict | None:
    """extract() for a .dem or .dem.zst."""
    if not path.name.endswith(".zst"):
        return extract(path, squad)
    with tempfile.TemporaryDirectory() as tmp:
        dem = Path(tmp) / "demo.dem"
        decompress_zst(path, dem)
        m = extract(dem, squad)
    if m:
        m["file"], m["match_id"] = path.name, match_id(path)
    return m


# ---------- CLI ----------

def demo_files(*folders: Path) -> list[Path]:
    files = sorted(p for d in folders if d and d.is_dir() for p in d.glob("*")
                   if p.is_file() and p.name.endswith(DEMO_EXT))
    seen, out = set(), []
    for p in files:                       # the same match downloaded twice ("... (1).dem.zst"), or in two folders
        key = match_id(p) or p.name
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def build(files: list[Path], squad: list[dict], progress=print) -> dict:
    """Profile of every demo in `files` for the squad members [{"steamid", "name"}]. progress(line) per demo."""
    sids = {str(m["steamid"]) for m in squad}
    names = {str(m["steamid"]): m.get("name") or "" for m in squad}
    matches = []
    for i, f in enumerate(files, 1):
        try:
            m = extract_file(f, sids)
        except Exception as e:  # noqa: BLE001 - one broken demo must not stop the archive
            progress(f"[{i}/{len(files)}] {f.name}: skipped ({e})")
            continue
        if m is None or not m["rounds"]:
            progress(f"[{i}/{len(files)}] {f.name}: no squad player, skipped")
            continue
        matches.append(m)
        progress(f"[{i}/{len(files)}] {f.name}: {m['map']}, {len(m['rounds'])} rounds")
    return aggregate(matches, names)


def save(prof: dict, out: Path = PROFILE_PATH) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(prof, ensure_ascii=False, indent=1), encoding="utf-8")


def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(prog="python -m strat_caller.profile")
    ap.add_argument("folders", type=Path, nargs="+")
    ap.add_argument("-o", "--out", type=Path, default=PROFILE_PATH)
    a = ap.parse_args(argv)
    squad = _load(SQUAD_PATH, {}).get("members", [])
    if not squad:
        sys.exit(f"no squad in {SQUAD_PATH}")
    files = demo_files(*a.folders)
    if not files:
        sys.exit(f"no .dem / .dem.zst files under {', '.join(map(str, a.folders))}")
    prof = build(files, squad)
    save(prof, a.out)
    print(f"{a.out}: {prof['demos']} demos, {prof['rounds']} rounds")


if __name__ == "__main__":
    main(sys.argv[1:])
