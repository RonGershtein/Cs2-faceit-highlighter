"""The "Major" look of montages: what a tournament broadcast shows, read from the demo of the match.

match_data() returns everything the overlay (major_draw.py) needs for one clip: positions, health, money, weapons,
kills, damage and the bomb, from the demo itself, and the other team's name and picture and our last results from
FACEIT. It is saved next to the clip (<clip>.hud.json.gz), so the clip keeps its Major look after the demo is gone."""
from __future__ import annotations

import bisect
import gzip
import json
import math
import re
import threading
import tomllib
import traceback
import urllib.request
from pathlib import Path

from . import db, ingest, parser
from .config import DATA_DIR, PARSED_DIR, load as load_config

VERSION = 1
STEP = 4                      # ticks between two samples of the players
PRE_TICKS = 2 * 64            # CS2 runs this long before a clip starts: deaths in it are still in the kill feed
TICK_FIELDS = ["inventory", "active_weapon_ammo", "active_weapon_name", "health", "balance",
               "armor_value", "has_helmet", "has_defuser", "X", "Y", "Z", "yaw"]
CLAN = "CCSPlayerController.m_szClan"
GRENADES = ("Flashbang", "Smoke Grenade", "High Explosive Grenade", "Molotov", "Incendiary Grenade", "Decoy Grenade")
PISTOLS = ("USP-S", "Glock-18", "P2000", "Desert Eagle", "Tec-9", "P250", "Five-SeveN", "Dual Berettas", "CZ75-Auto",
           "R8 Revolver")
FACEIT_API = "https://open.faceit.com/data/v4"
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock(demo_id: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(demo_id, threading.Lock())


def _videos_dir(demo_id: str) -> Path:
    return DATA_DIR / "videos" / demo_id


def _index(demo_id: str) -> dict:
    try:
        return json.loads((_videos_dir(demo_id) / "videos.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def data_path(demo_id: str, video: dict) -> Path:
    return _videos_dir(demo_id) / (Path(str(video["file"])).stem + ".hud.json.gz")


def _read(path: Path, video: dict) -> dict | None:
    """The saved data of a clip, unless it belongs to an older recording with the same name."""
    try:
        d = json.loads(gzip.decompress(path.read_bytes()))
    except (OSError, ValueError, EOFError):
        return None
    return d if d.get("v") == VERSION and d.get("start") == int(video["start_tick"]) else None


def match_data(demo_id: str, video: dict) -> dict | None:
    """The overlay data of a recorded clip, read from its demo the first time. None when the demo is gone."""
    path = data_path(demo_id, video)
    with _lock(demo_id):     # several plays of a match render at once: its demo is read once, for all its clips
        d = _read(path, video)
        if d is None:
            try:
                extract(demo_id, [video] + [v for v in _index(demo_id).get("videos", []) if v.get("file") != video.get("file")])
            except Exception:  # noqa: BLE001 - an unreadable demo: the clip keeps the regular look, the montage goes on
                traceback.print_exc()
            d = _read(path, video)
        if d is not None:
            d["faceit"] = faceit_info(demo_id, d)
    return d


# ---- the demo ------------------------------------------------------------------------------------------------

def _file_name(demo_id: str) -> str:
    return str((_index(demo_id).get("match") or {}).get("filename") or (db.get_demo(demo_id) or {}).get("filename") or "")


def _find_demo(demo_id: str) -> Path | None:
    """The match's demo: the app's copy, else the downloaded file in the watch folder (the match was deleted)."""
    src = ingest.stored_demo_path(demo_id)
    if src:
        return src
    name = Path(_file_name(demo_id)).name
    for folder in (load_config().get("watch_folder"), DATA_DIR / "strat_caller" / "demos"):
        if name and folder and (Path(folder) / name).is_file() and name.endswith((".dem", ".dem.zst")):
            return Path(folder) / name
    return None


def extract(demo_id: str, videos: list[dict]) -> int:
    """Save the overlay data of the clips that do not have it yet; how many were made (0 without the demo)."""
    todo = [v for v in videos if v.get("start_tick") is not None and v.get("end_tick") and _read(data_path(demo_id, v), v) is None]
    src = _find_demo(demo_id) if todo else None
    if src is None:
        return 0
    tmp = None
    dem = src
    if src.suffix != ".dem":
        tmp = dem = DATA_DIR / "cache" / f"hud_{demo_id}.dem"
        tmp.parent.mkdir(parents=True, exist_ok=True)
        if src.suffix == ".zst":
            ingest.decompress_zst(src, tmp)
        else:
            ingest.ensure_dem(demo_id, tmp)
    try:
        try:
            meta, events = (json.loads((PARSED_DIR / demo_id / f).read_text(encoding="utf-8")) for f in ("meta.json", "events.json"))
        except (OSError, ValueError):
            p = parser.parse_demo(str(dem), step=16)
            meta, events = p["meta"], p["events"]
        d = parser.DemoParser(str(dem))
        hurt = damage_done([(int(r["tick"]), parser._sid(r.get("attacker_steamid")), parser._sid(r.get("user_steamid")),
                             int(r["dmg_health"]), int(r["health"])) for r in d.parse_event("player_hurt").to_dict("records")],
                           meta["rounds"])
        clans = {str(r["steamid"]): r[CLAN] for r in d.parse_ticks([CLAN], ticks=[int(todo[0]["start_tick"])]).to_dict("records")
                 if isinstance(r[CLAN], str) and r[CLAN]}
        wanted = {v["file"]: list(range(int(v["start_tick"]) - STEP, int(v["end_tick"]) + 2 * STEP, STEP)) for v in todo}
        df = d.parse_ticks(TICK_FIELDS, ticks=sorted({t for ts in wanted.values() for t in ts}))
        at = {(int(r["tick"]), str(r["steamid"])): r for r in df.to_dict("records")}
        for v in todo:
            out = {**clip_data(v, meta, events, hurt, at, wanted[v["file"]], _squad_ids()), "clans": clans}
            data_path(demo_id, v).write_bytes(gzip.compress(json.dumps(out, separators=(",", ":")).encode("utf-8")))
        return len(todo)
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)


def _squad_ids() -> set[str]:
    from . import record
    return {m["steamid"] for m in record.load_squad() if m.get("steamid")}


def damage_done(hurt: list[tuple], rounds: list[dict]) -> list[tuple[int, str, int]]:
    """[(tick, attacker, health really taken)] from player_hurt events (tick, attacker, victim, damage, health left):
    a hit only counts what the victim still had, and never a team mate's. Pure function; unit-tested."""
    starts = [r["start"] for r in rounds]
    out, left, cur = [], {}, 0
    for tick, a, v, dmg, health in sorted(hurt, key=lambda h: h[0]):
        n = bisect.bisect(starts, tick)
        if n == 0:
            continue
        if n != cur:
            left, cur = {}, n
        real = min(dmg, left.get(v, 100) - health)
        left[v] = health
        teams = rounds[n - 1].get("teams") or {}
        if a and a != v and teams.get(a) != teams.get(v) and real > 0:
            out.append((tick, a, real))
    return out


def _num(v, default: float = 0.0) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return default if math.isnan(f) else f


def _sample(r: dict | None) -> list | None:
    """One player at one tick: [x, y, z, yaw, health, armour, helmet, defuser, bomb, money, weapon in hand, ammo,
    grenades, the gun shown in his box]."""
    if r is None:
        return None
    inv = r.get("inventory")
    inv = [str(i) for i in inv] if inv is not None and not isinstance(inv, float) else []
    held = r.get("active_weapon_name")
    held = held if isinstance(held, str) else ""
    guns = [i for i in inv if i not in GRENADES and i != "C4 Explosive" and "nife" not in i and i not in ("Bayonet", "Karambit", "Shadow Daggers")]
    main = [i for i in guns if i not in PISTOLS and i != "Zeus x27"] or [i for i in guns if i in PISTOLS] or [""]
    return [round(_num(r["X"]), 1), round(_num(r["Y"]), 1), round(_num(r["Z"]), 1), round(_num(r["yaw"]), 1), int(_num(r["health"])),
            int(_num(r["armor_value"])), bool(_num(r["has_helmet"])), bool(_num(r["has_defuser"])), "C4 Explosive" in inv,
            int(_num(r["balance"])), held, int(_num(r["active_weapon_ammo"])),
            [i for i in inv if i in GRENADES][:4], held if held in guns else main[0]]


def clip_data(video: dict, meta: dict, events: dict, damage: list[tuple], at: dict, ticks: list[int], squad: set[str]) -> dict:
    """Everything the overlay shows during one clip."""
    start, end = int(video["start_tick"]), int(video["end_tick"])
    rnd = next((r for r in meta["rounds"] if r["num"] == video.get("round")), None) or \
        next((r for r in reversed(meta["rounds"]) if r["start"] <= start), meta["rounds"][0])
    sides = rnd["teams"]
    focus = str(video.get("player_steamid") or ((video.get("ctx") or {}).get("highlight") or {}).get("player") or "")
    order = [p["steamid"] for p in meta["players"] if p["steamid"] in sides]
    counts = {s: sum(1 for p in order if p in squad and sides[p] == s) for s in ("CT", "T")}
    our_side = max(counts, key=counts.get) if counts["CT"] != counts["T"] else sides.get(focus, "CT")
    ours, theirs = [p for p in order if sides[p] == our_side][:5], [p for p in order if sides[p] != our_side][:5]
    ref = next(iter(ours), None)
    before = [r for r in meta["rounds"] if r["num"] < rnd["num"]]
    won = sum(1 for r in before if r["teams"].get(ref) == r["winner"])
    both = {p["steamid"]: p["name"] for p in meta["players"]}
    clan = next((p.get("clan") for p in meta["players"] if p["steamid"] in theirs and p.get("clan")), "") or both.get(next(iter(theirs), ""), "")
    plant = next((b for b in events["bomb"] if b["type"] == "planted" and rnd["start"] <= b["tick"] <= rnd["official_end"]), None)
    players, last = {}, {}
    for p in ours + theirs:
        rows = []
        for t in ticks:
            s = _sample(at.get((t, p))) or last.get(p) or [0, 0, 0, 0, 0, 0, False, False, False, 0, "", 0, 0, [], ""]
            last[p] = s
            rows.append(s)
        players[p] = rows
    return {"v": VERSION, "start": start, "end": end, "map": meta["map"], "round": rnd["num"], "round_start": rnd["start"],
            "freeze_end": rnd["freeze_end"], "round_end": rnd["end"], "focus": focus, "names": {p: both[p] for p in ours + theirs},
            "sides": {p: sides[p] for p in ours + theirs}, "ours": ours, "theirs": theirs, "score": [won, len(before) - won],
            "opponent": re.sub(r"^team_", "", clan), "first_tick": ticks[0], "players": players,
            "kills": [{k: x.get(k) for k in ("tick", "attacker", "victim", "assister", "attacker_team", "victim_team", "weapon", "headshot",
                                             "penetrated", "noscope", "thrusmoke", "attackerblind", "attackerinair", "assistedflash", "vpos")}
                      for x in events["kills"] if x["tick"] <= end],
            "damage": [x for x in damage if x[0] <= end],
            "smokes": [x for x in events["smokes"] if x["end"] >= start and x["start"] <= end],
            "fires": [x for x in events["fires"] if x["end"] >= start and x["start"] <= end],
            "plant": {"tick": plant["tick"], "pos": plant["pos"]} if plant else None}


# ---- FACEIT --------------------------------------------------------------------------------------------------

def faceit_info(demo_id: str, d: dict) -> dict:
    """{"name", "avatar" (file name), "last": [{"map", "ours", "theirs"}]} of the match from FACEIT, kept in
    data/videos/<demo>/faceit.json; {} without a key, without a match id in the demo's name, or offline."""
    cache = _videos_dir(demo_id) / "faceit.json"
    try:
        return json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    m = re.search(r"1-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", _file_name(demo_id))
    try:
        key = tomllib.loads((DATA_DIR / "strat_caller" / "secrets.toml").read_text(encoding="utf-8")).get("faceit_api_key")
    except (OSError, ValueError):
        key = None
    if not m or not key:
        return {}

    def get(path: str) -> dict:
        req = urllib.request.Request(FACEIT_API + path, headers={"Authorization": f"Bearer {key}", "User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.load(r)
    try:
        match = get(f"/matches/{m.group(0)}")
        us, them = faceit_sides(match, set(d["ours"]))
        out = {"name": re.sub(r"^team_", "", them.get("name") or ""), "avatar": None, "last": []}
        me = next((p["player_id"] for p in us.get("roster", []) if p.get("game_player_id") in d["ours"]), None)
        if me and match.get("started_at"):
            begin = int(match["started_at"])     # FACEIT rounds "to" to whole days: later matches come along
            items = get(f"/players/{me}/history?game=cs2&limit=20&to={begin}").get("items") or []
            items = sorted((i for i in items if int(i.get("finished_at") or 0) and int(i["finished_at"]) <= begin), key=lambda i: i["finished_at"])
            for it in items[-2:]:
                old = get(f"/matches/{it['match_id']}")
                factions, score = old.get("teams") or {}, (old.get("results") or {}).get("score") or {}
                mine = next((f for f, t in factions.items() if any(p.get("player_id") == me for p in t.get("roster", []))), None)
                pick = ((old.get("voting") or {}).get("map") or {}).get("pick") or [""]
                if mine and len(score) == 2:
                    out["last"].append({"map": pick[0], "ours": score[mine], "theirs": next(v for f, v in score.items() if f != mine)})
        if str(them.get("avatar") or "").startswith("https://"):
            with urllib.request.urlopen(urllib.request.Request(them["avatar"], headers={"User-Agent": "Mozilla/5.0"}), timeout=15) as r:
                (cache.parent / "opponent.img").write_bytes(r.read(8 * 1024 * 1024))
            out["avatar"] = "opponent.img"
        cache.write_text(json.dumps(out), encoding="utf-8")
        return out
    except Exception as e:  # noqa: BLE001 - offline, a deleted match, an API change: the demo's own names are used
        print(f"[major] no FACEIT details for {demo_id}: {e}")
        return {}


def faceit_sides(match: dict, ours: set[str]) -> tuple[dict, dict]:
    """(our faction, the other one) of a FACEIT match, by the Steam IDs in the rosters. Pure function; unit-tested."""
    teams = list((match.get("teams") or {}).values())
    teams.sort(key=lambda t: -sum(1 for p in t.get("roster", []) if p.get("game_player_id") in ours))
    return teams[0], teams[1]


# ---- CS2's own kill feed ---------------------------------------------------------------------------------------

FEED_LIFE, FEED_LIFE_OWN = 5.0, 7.5        # seconds a kill stays in CS2's feed (the watched player's own: half longer)
FEED_FADE = 1.2       # then it fades and the rows below slide up (all measured on recordings)
FEED_TOP, FEED_ROW, FEED_RIGHT = 73, 34, 1912   # on a 1920x1080 recording


def feed_rows(d: dict, tick: float, fade: float = 0.0) -> list[dict]:
    """The kills in the feed at a tick, oldest first."""
    own = lambda k: d["focus"] in (k["attacker"], k["assister"])  # noqa: E731
    return [k for k in d["kills"] if max(d["round_start"], d["start"] - PRE_TICKS) <= k["tick"] <= tick
            and (tick - k["tick"]) / 64 <= (FEED_LIFE_OWN if own(k) else FEED_LIFE) + fade]


def feed_boxes(d: dict, width_of) -> list[tuple[float, float, int, int]]:
    """Where CS2 drew its kill feed on the recording: [(from, to (seconds), width, height)] of the top right corner, so
    the clip's own feed can be painted over. width_of(kill): pixels of its row. Pure function; unit-tested."""
    marks = {0.0, (d["end"] - d["start"]) / 64}
    for k in feed_rows(d, d["end"], fade=1e9):
        t = (k["tick"] - d["start"]) / 64
        life = FEED_LIFE_OWN if d["focus"] in (k["attacker"], k["assister"]) else FEED_LIFE
        marks |= {max(0.0, t - 0.05), t + life + FEED_FADE}
    out = []
    ms = sorted(m for m in marks if m <= (d["end"] - d["start"]) / 64)
    for a, b in zip(ms, ms[1:]):
        rows = feed_rows(d, d["start"] + (a + 0.06) * 64, FEED_FADE)
        if rows and b - a > 1e-3:     # one box: the rows are 3 pixels apart, too close to fill each from its own edges
            out.append((round(a, 3), round(b, 3), max(width_of(k) for k in rows), len(rows) * FEED_ROW + 1))
    return out
