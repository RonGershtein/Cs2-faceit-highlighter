"""The strat caller: GSI in, a call out in every freezetime (Discord text + voice), stats closed after the match.

    uv run --group bot python -m strat_caller

Settings live in data/strat_caller/secrets.toml (token, FACEIT key, Discord ids, demo folders).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import random
import re
import tomllib
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import discord
from discord import app_commands

from backend import config as app_config
from backend.record import FFMPEG_EXE

from . import economy, gsi, join, selector
from .db import OUT_DIR, PLAYBOOK_PATH, connect, seed_strats
from .faceit import Faceit, find_demo
from .profile import extract_file

SECRETS = OUT_DIR / "secrets.toml"
TTS_DIR = OUT_DIR / "tts"
VOICE = "en-US-AndrewMultilingualNeural"   # picked by ear: the most natural free voice
RATE = "+0%"
FAST_RATE = "+0%"
TTS_TRIES = 5            # only for a call that does not fit MAX_CALL_S at RATE
MAX_CALL_S = 12        # the whole call, slowly: a long call beats a cut one
LEAD_IN_MS = 400         # Discord listeners lose the first few hundred ms after silence: start each call with a gap
LOUDNESS = "volume=6dB,alimiter=limit=0.89:level=false"   # edge-tts is -20 LUFS: +6 dB lands near -15, no clipping
MIN_FREEZE_LEFT_S = 7       # a call that runs into the round hurts more than no call
DEMO_WAIT_S = 2 * 3600
INF_S = float("inf")
MATCH_LEAD_S = 30 * 60      # a FACEIT match starts at most this long before its first live freezetime
MATCH_MAX_S = 4 * 3600      # calls older than this are not part of the match that just ended
CHANNEL_FILE = OUT_DIR / "channel.json"
JSON_COLS = ("round_types", "slots", "utility", "decision_tree")


def load_secrets() -> dict:
    return tomllib.loads(SECRETS.read_text(encoding="utf-8")) if SECRETS.exists() else {}


def load_strats(conn) -> list[dict]:
    out = []
    for r in conn.execute("SELECT * FROM strats"):
        s = dict(r)
        for c in JSON_COLS:
            s[c] = json.loads(s[c]) if s[c] else None
        out.append(s)
    return out


def load_stats(conn, map_name: str, side: str) -> dict:
    return {(r["strat_id"], r["round_type"], r["party_size"]): (r["wins"], r["losses"])
            for r in conn.execute("SELECT * FROM strat_stats WHERE map=? AND side=?", (map_name, side))}


BUY_WORD = {"pistol": "Pistol", "eco": "Eco", "force": "Force buy", "full": "Full buy", "anti_eco": "Anti-eco"}


def embed(strat: dict, rt: str, ft: gsi.Freezetime, note: str = "", why: str = "",
          fin: dict | None = None) -> discord.Embed:
    e = discord.Embed(title=f"{BUY_WORD.get(rt, rt)} · {label(strat, fin)}", description=cap(layout(strat)),
                      color=0xE8A33D if ft.side == "T" else 0x4A90D9)
    if why:
        e.add_field(name="Buy", value=why, inline=False)
    if fin:
        e.add_field(name=f"Then: {fin['name']}", value=fin.get("call_full") or fin["call"], inline=False)
    e.add_field(name="Positions", value="\n".join(f"**{sl['slot']}** · {sl['pos']}" for sl in strat["slots"]), inline=False)
    if strat.get("utility"):
        e.add_field(name="Utility", value=", ".join(strat["utility"]), inline=False)
    if strat.get("prereq"):
        e.add_field(name="Needs", value=strat["prereq"], inline=False)
    e.set_footer(text=f"{ft.map} · round {ft.round_num} · {ft.side} · CT {ft.ct_score} : T {ft.t_score}" + (f" · {note}" if note else ""))
    return e


def mp3_seconds(path: Path) -> float:
    return path.stat().st_size * 8 / 48000          # edge-tts writes 48 kbit/s CBR mono mp3


NUM = ("", "one", "two", "three", "four", "five")
_UTIL = re.compile(r"smoke|molly|flash|behind|last|flank|\bcross\b", re.I)


def area(pos: str) -> str | None:
    """Where a slot stands, as one callout ("long — pressures the corner" -> "long"); None for a utility-only slot."""
    head = re.split(r" —|,| /| \+| \(", pos, maxsplit=1)[0].strip()
    words = [w for w in head.split() if w.lower() not in ("upper", "second", "right")]
    if "flank" in head:
        return "flank"
    if not words or _UTIL.search(head):
        return None
    if words[0] in ("A", "B"):
        return "tunnels" if len(words) > 1 and words[1].lower() == "tunnels" else words[0]
    return {"apartments": "apps"}.get(words[0].lower(), words[0].lower())


def layout(strat: dict) -> str:
    """"two long, one mid, one tunnels": how many go where, no names (the squad plays by spawn). A utility-only slot
    ("flash over", "cross smoke") stands with the slot before it, or after it when it is first, so all five are said."""
    areas = [area(sl["pos"]) for sl in strat["slots"]]
    for i, a in enumerate(areas):
        if a is None:
            areas[i] = next((x for x in areas[i - 1::-1] if x), None) if i else None
    for i, a in enumerate(areas):
        if a is None:
            areas[i] = next((x for x in areas[i + 1:] if x), None)
    count: dict[str, int] = {}
    for a in areas:
        if a:
            count[a] = count.get(a, 0) + 1
    return ", ".join(f"{NUM[n]} {a}" for a, n in count.items())


def cap(text: str) -> str:
    return text[:1].upper() + text[1:]          # str.capitalize would lowercase "A" and "B"


def label(strat: dict, fin: dict | None = None) -> str:
    """Short spoken name: "House T default — the one we always run" -> "Default", "A split, long + cat" -> "A split".
    With a finish: "Default into A split", "Default into fake B, hit A"."""
    name = re.split(r" —|,", strat["name"])[0].strip()
    name = re.sub(r"^House (T |CT )?(default|variant)", lambda m: m.group(2).capitalize(), name)
    return f"{name} into {finish_label(fin)}" if fin else name


def finish_label(fin: dict) -> str:
    """"A split, apps + mid" -> "A split", "B execute after banana" -> "B execute", "Fake B, hit A" -> "fake B, hit A"."""
    name = re.split(r" —", fin["name"])[0].strip()
    if fin["family"] != "fake":
        name = re.split(r",| after | through apps| via ", name)[0].strip()
    return name[:1].lower() + name[1:] if name.startswith("Fake") else name


def spoken(rt: str, strat: dict, fin: dict | None = None) -> str:
    """The buy, the strat, then how many go where: "Force buy. Default. Two long, one mid, one cat, one tunnels"."""
    buy, name = BUY_WORD.get(rt, rt), label(strat, fin)
    head = name if name.split()[0].lower() == buy.split()[0].lower() else f"{buy}. {name}"   # "Pistol B" says the buy
    return ". ".join(x for x in (head, cap(layout(strat))) if x)


THEIR_BUY = {"eco": "an eco", "force": "a force buy", "full": "a full buy"}


def ct_call(rt: str, their: str) -> str:
    """CT plays its default every round, so the call is the money: "Full buy. They're probably on an eco"."""
    if rt == "pistol":
        return "Pistol round."
    ours = BUY_WORD["full"] if rt == "anti_eco" else BUY_WORD.get(rt, rt)
    return f"{ours}. They're probably on {THEIR_BUY[their]}."


CT_CALLS = sorted({ct_call(rt, th) for rt in ("pistol", "eco", "force", "full", "anti_eco") for th in THEIR_BUY})


def spoken_variants(strat: dict, strats: list[dict] = (), playbook: dict | None = None) -> list[str]:
    """Every text a strat can be spoken with (a full-buy strat also serves anti-eco rounds, a house default its finishes)."""
    rts = set(strat["round_types"]) | ({"anti_eco"} if "full" in strat["round_types"] else set())
    out = [spoken(rt, strat) for rt in sorted(rts)]
    if playbook and playbook.get("house_defaults", {}).get(f"{strat['map']}_{strat['side']}") == strat["id"]:
        out += [spoken(rt, strat, f) for rt in sorted(rts & {"full", "force"}) for f in strats
                if f["map"] == strat["map"] and f["side"] == strat["side"] and f.get("enabled", 1)
                and f["family"] in selector.FINISH_FAMILIES and "full" in f["round_types"]]
    return out


async def tts_file(text: str, budget: float = MAX_CALL_S) -> Path:
    """Cached mp3 of the call, trimmed to whole sentences that fit MAX_CALL_S (the embed keeps the full text).
    The first freezetime of a strat pays ~1 s; warm_tts pays it at startup instead."""
    import edge_tts

    TTS_DIR.mkdir(parents=True, exist_ok=True)
    final = TTS_DIR / f"{hashlib.sha1(f'{VOICE}{RATE}{budget}{text}'.encode()).hexdigest()[:16]}.mp3"
    if final.exists():
        return final
    # too long: "jungle, two palace" (one is implied), then a little faster, and only then cut whole sentences
    short = re.sub(r"(^|, |\. )[Oo]ne ", r"\1", text)
    sents = [x.strip() for x in short.replace("\n", " ").split(". ") if x.strip()]
    tries = [(text, RATE), (short, RATE), (short, FAST_RATE)] + [(". ".join(sents[:n]), RATE) for n in range(len(sents) - 1, 0, -1)]
    tmp = final.with_suffix(f".{uuid.uuid4().hex[:8]}.part")   # warm-up and a live call may race on one text
    for t, rate in dict.fromkeys(tries):
        for attempt in range(TTS_TRIES):             # the service drops about a third of requests ("No audio received")
            try:
                await edge_tts.Communicate(t, VOICE, rate=rate).save(str(tmp))
                break
            except edge_tts.exceptions.NoAudioReceived:
                if attempt == TTS_TRIES - 1:
                    tmp.unlink(missing_ok=True)
                    raise
                await asyncio.sleep(attempt + 1)
        if mp3_seconds(tmp) <= budget:
            break
    tmp.replace(final)                               # a first sentence over budget is cut by ffmpeg -t
    return final


class Caller(discord.Client):
    def __init__(self, secrets: dict):
        intents = discord.Intents.default()
        intents.members = True
        intents.voice_states = True
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)
        self.secrets = secrets
        self.conn = connect()
        self.playbook = json.loads(PLAYBOOK_PATH.read_text(encoding="utf-8"))
        seed_strats(self.conn, self.playbook)          # playbook.json edits take effect on the next start
        self.strats = load_strats(self.conn)
        self.players = [dict(r) for r in self.conn.execute("SELECT * FROM players WHERE active=1")]
        for p in self.players:
            p["preferred_slots"] = json.loads(p["preferred_slots"] or "[]")
            p["avoid_slots"] = json.loads(p["avoid_slots"] or "[]")
        self.channel: discord.abc.Messageable | None = None
        self.muted = False
        self.override: str | None = None
        self.history: list[dict] = []          # this half's calls
        self.half_key: tuple | None = None
        self.last: dict | None = None          # last call: ft, strat, rt, assignment, message
        self.gsi_seen = False
        self.last_ft: gsi.Freezetime | None = None
        self.last_embed: discord.Embed | None = None
        self.skipped: set[str] = set()         # strats /skip threw out this round
        self.bought: dict[int, str] = {}       # this half's rounds where /eco /force /full said what we really bought
        self.round: dict | None = None         # this freezetime: ft, deadline, note, their buy (for a re-call)
        self.rng = random.Random()
        self._commands()

    # ---------- roster ----------
    def core_in(self, ch) -> list[dict]:
        by_discord = {p["discord_id"]: p for p in self.players if p.get("discord_id") and p["is_core"]}
        return [by_discord[str(m.id)] for m in ch.members if str(m.id) in by_discord]

    def squad_channel(self):
        """The voice channel with the most core players (the bot's own channel on a tie), or None if nobody is in voice."""
        mine = [vc.channel for vc in self.voice_clients]
        chans = mine + [c for g in self.guilds for c in g.voice_channels if c not in mine]
        best = max(chans, key=lambda c: len(self.core_in(c)), default=None)   # max keeps the first on a tie
        return best if best is not None and self.core_in(best) else None

    def roster(self) -> list[dict]:
        """Core players in the squad's voice channel, wherever the bot is."""
        ch = self.squad_channel()
        return self.core_in(ch)[:5] if ch else []

    # ---------- the hot path ----------
    async def on_freezetime(self, ft: gsi.Freezetime) -> None:
        half = (ft.map, ft.side, ft.round_num <= economy.HALF)
        if half != self.half_key:
            self.half_key, self.history, self.bought = half, [], {}
        self.skipped = set()
        self.last_ft = ft
        if not self.gsi_seen and self.channel:
            self.gsi_seen = True
            await self.channel.send(f"CS2 connected: {ft.map}, {ft.side}")
        if self.muted or ft.round_num > 2 * economy.HALF:
            return                                  # overtime money resets differently: off in v1
        enemy = "CT" if ft.side == "T" else "T"
        ours = economy.simulate(ft.round_wins, ft.side, ft.round_num, ft.planted, self.bought)
        first = 1 if ft.round_num <= economy.HALF else economy.HALF + 1
        blind = any(str(r) not in ft.round_wins for r in range(first, ft.round_num))   # joined mid-half
        if ft.my_money is not None:     # GSI shows only my wallet: I am one of five, the other four are estimated
            ours = float(ft.my_money) if blind else (ft.my_money + 4 * ours) / 5
        theirs = economy.simulate(ft.round_wins, enemy, ft.round_num, ft.planted)
        lost_with_plant = ft.side == "T" and (ft.round_num - 1) in ft.planted \
            and not economy.won_last(ft.round_wins, ft.side, ft.round_num)
        rt, why = economy.advise(ft.side, ft.round_num, ours, ft.loss_streak.get(ft.side, 0), theirs,
                                 economy.won_last(ft.round_wins, enemy, ft.round_num), ft.ct_score, ft.t_score,
                                 lost_with_plant, economy.won_last(ft.round_wins, ft.side, ft.round_num))
        if ft.side == "T" and rt in ("eco", "force"):
            why += ". Plant even if you lose: the plant money buys you a full buy next round"
        note = f"est ${int(ours)} vs ${int(theirs)}" + (f" (me ${ft.my_money})" if ft.my_money is not None else "")
        if self.override:
            rt, why, self.override = self.override, "manual", None
            self.bought[ft.round_num] = rt
        their = economy.expect(theirs, economy.won_last(ft.round_wins, enemy, ft.round_num), ft.round_num,
                               ft.t_score if ft.side == "CT" else ft.ct_score,
                               ft.ct_score if ft.side == "CT" else ft.t_score)
        self.round = {"ft": ft, "deadline": self.deadline(ft), "note": note, "their": their}
        if ft.side == "CT":
            await self.call_ct(ft, rt, their, note, why)
            return
        await self.call(ft, rt, note, why)

    def freezetime_left(self) -> float:
        if not self.round or self.round["deadline"] is None:
            return 0.0
        return self.round["deadline"] - asyncio.get_running_loop().time()

    async def recall(self, rt: str) -> None:
        """/eco /force /full during freezetime: replace this round's call, out loud, and remember what we bought."""
        r = self.round
        ft = r["ft"]
        self.bought[ft.round_num] = rt
        if ft.side == "CT":
            await self.call_ct(ft, rt, r["their"], r["note"], "manual")
            return
        if self.last and self.last["ft"] is ft:
            self.history.pop()
        await self.call(ft, rt, r["note"], "manual", replace=True)

    async def call_ct(self, ft: gsi.Freezetime, rt: str, their: str, note: str, why: str) -> None:
        text = ct_call(rt, their)
        self.last = None                            # /skip has no strat to replace on CT
        asyncio.create_task(self.speak(text, self.ft_deadline(ft)))
        e = discord.Embed(title=text, color=0x4A90D9)
        if why and rt != "pistol":
            e.add_field(name="Buy", value=why, inline=False)
        e.set_footer(text=f"{ft.map} · round {ft.round_num} · CT · CT {ft.ct_score} : T {ft.t_score} · {note}")
        self.last_embed = e
        if self.channel:
            await self.channel.send(embed=e)

    async def call(self, ft: gsi.Freezetime, rt: str, note: str, why: str = "", exclude: frozenset = frozenset(),
                   speak: bool = True, replace: bool = False) -> None:
        players = self.roster()
        party = len(players) or 5            # nobody in voice: assume the full five
        ctx = {"map": ft.map, "side": ft.side, "round_type": rt, "party_size": party}
        last = self.conn.execute("SELECT strat_id, finish FROM calls WHERE map=? AND side=? ORDER BY id DESC LIMIT ?",
                                 (ft.map, ft.side, self.playbook["selector"].get("recent_calls", 20))).fetchall()
        strat, used_rt = selector.select(self.strats, load_stats(self.conn, ft.map, ft.side), ctx, self.history,
                                         self.playbook, self.rng, exclude, [r["strat_id"] for r in last])
        if strat is None:                     # a map without strats still gets the buy
            if speak:
                asyncio.create_task(self.speak(BUY_WORD.get(rt, rt), self.ft_deadline(ft)))
            if self.channel:
                await self.channel.send(f"**{BUY_WORD.get(rt, rt)}** · {why}\nNo strat for {ft.map} {ft.side}")
            return
        fin = selector.finish(strat, self.strats, used_rt, self.playbook, self.rng, [r["finish"] for r in last])
        assignment = (selector.assign(strat, players, self.playbook["slots"]) if players
                      else [(sl, None) for sl in strat["slots"]])   # nobody in voice: show the slots unassigned
        self.history.append({"strat_id": strat["id"], "family": strat["family"]})
        with self.conn:
            cur = self.conn.execute(
                "INSERT INTO calls (map, round_num, ct_score, t_score, side, round_type, strat_id, finish, party_size, "
                "assignment, called_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (ft.map, ft.round_num, ft.ct_score, ft.t_score, ft.side, used_rt, strat["id"], fin and fin["id"], party,
                 json.dumps({s["slot"] + ":" + s["pos"]: (p or {}).get("id") for s, p in assignment}),
                 datetime.now(timezone.utc).isoformat()))
        if replace and self.last and self.last["ft"] is ft:   # /skip and /eco replace this round's call
            self.conn.execute("DELETE FROM calls WHERE id=?", (self.last["call_id"],))
        self.last = {"ft": ft, "strat": strat, "rt": rt, "assignment": assignment, "call_id": cur.lastrowid,
                     "note": note, "why": why, "fin": fin}
        if speak:   # the buy word first ("Eco"), then the strat: the buy is decided before anyone moves
            asyncio.create_task(self.speak(spoken(rt, strat, fin), self.ft_deadline(ft)))   # the money's buy, even on a fallback strat
        self.last_embed = embed(strat, rt, ft, note, why, fin)
        if self.channel:
            await self.channel.send(embed=self.last_embed)

    def ft_deadline(self, ft: gsi.Freezetime) -> float | None:
        """A re-call keeps the deadline of the payload that started the round, not now + its countdown."""
        return self.round["deadline"] if self.round and self.round["ft"] is ft else self.deadline(ft)

    @staticmethod
    def deadline(ft: gsi.Freezetime) -> float | None:
        """Loop time when this freezetime ends, taken when the payload arrived."""
        return None if ft.ends_in is None else asyncio.get_running_loop().time() + ft.ends_in

    async def speak(self, text: str, deadline: float | None) -> None:
        vc = next(iter(self.voice_clients), None)
        left = lambda: INF_S if deadline is None else deadline - asyncio.get_running_loop().time()  # noqa: E731
        if vc is None or left() < MIN_FREEZE_LEFT_S:
            return
        try:
            path = await tts_file(text)
        except Exception as e:  # noqa: BLE001 - the text call already went out
            print(f"no voice for this call ({e})")
            return
        if left() < mp3_seconds(path):       # synthesis ate the freezetime: a call into the round hurts more
            return
        squad = self.squad_channel()
        if squad is not None and squad != vc.channel and not self.core_in(vc.channel):
            await vc.move_to(squad)          # dragged or reconnected into a channel without the squad: go back to them
        if vc.is_playing():
            vc.stop()
        exe = str(FFMPEG_EXE) if FFMPEG_EXE.exists() else "ffmpeg"
        st = vc._connection          # one line per call, so a silent voice can be diagnosed from bot.log
        print(f"voice: playing {mp3_seconds(path):.1f}s {text!r} in {vc.channel} ({len(vc.channel.members)} in channel) "
              f"dave v{st.dave_protocol_version} encrypt={st.can_encrypt} opus={discord.opus.is_loaded()}")
        t0 = time.monotonic()
        vc.play(discord.FFmpegPCMAudio(str(path), executable=exe, options=f"-af adelay={LEAD_IN_MS}:all=1,{LOUDNESS} -t {MAX_CALL_S + LEAD_IN_MS / 1000}"),
                after=lambda e: print(f"voice: sent {time.monotonic() - t0:.1f}s" + (f", failed ({e!r})" if e else "")))

    # ---------- after the match ----------
    async def on_gameover(self, end: tuple) -> None:
        self.half_key = None
        since = datetime.fromtimestamp(datetime.now(timezone.utc).timestamp() - MATCH_MAX_S, timezone.utc).isoformat()
        first = self.conn.execute("SELECT min(called_at) FROM calls WHERE map=? AND faceit_match_id IS NULL "
                                  "AND called_at >= ?", (end[0], since)).fetchone()[0]
        if first and self.secrets.get("faceit_api_key"):     # from the DB, so a restart mid-match loses nothing
            asyncio.create_task(self.close_match(end[0], datetime.fromisoformat(first).timestamp()))

    async def close_match(self, map_name: str, first_call: float) -> None:
        fc = Faceit(self.secrets["faceit_api_key"])
        me = self.me_player()
        if not me or not me.get("faceit_id"):
            return
        m = None
        for _ in range(30):                       # FACEIT lists the match a little after it ends
            got = await asyncio.to_thread(fc.latest_match, me["faceit_id"])
            if got and got["map"] == map_name and (got["started_at"] or 0) >= first_call - MATCH_LEAD_S:
                m = got
                break
            await asyncio.sleep(60)
        if not m:
            if self.channel:
                await self.channel.send(f"Could not find the FACEIT match on {map_name}; calls were not paired")
            return
        since = datetime.fromtimestamp(m["started_at"] or first_call, timezone.utc).isoformat()
        with self.conn:
            self.conn.execute("UPDATE calls SET faceit_match_id=? WHERE map=? AND faceit_match_id IS NULL "
                              "AND called_at >= ?", (m["match_id"], map_name, since))
        demo, waited = None, 0
        while demo is None and waited < DEMO_WAIT_S:
            demo = find_demo(m["match_id"], self.demo_folders())
            if demo is None:
                await asyncio.sleep(60)
                waited += 60
        if self.channel is None:
            return
        if demo is None:
            await self.channel.send(f"No demo for {m['match_id']} yet. Save it in Downloads, then /join_demo")
            return
        await self.report(m["match_id"], demo)

    def demo_folders(self) -> list[Path]:
        """secrets.toml demo_folders, then the app's watch folder (where FACEIT downloads land)."""
        watch = app_config.load().get("watch_folder")
        return [Path(f) for f in self.secrets.get("demo_folders", [])] + ([Path(watch)] if watch else [])

    def me_player(self) -> dict | None:
        sid = self.last_ft.steamid if self.last_ft else None
        return next((p for p in self.players if p["steam_id64"] == sid), None)

    async def report(self, match_id: str, demo: Path) -> None:
        squad = {p["steam_id64"] for p in self.players if p["is_core"]}
        parsed = await asyncio.to_thread(extract_file, demo, squad)      # parse off the loop, write on it
        n = join.join_parsed(self.conn, match_id, demo, parsed)
        self.strats = load_strats(self.conn)
        rows = self.conn.execute("SELECT s.name, c.outcome FROM calls c JOIN strats s ON s.id=c.strat_id "
                                 "WHERE c.faceit_match_id=? ORDER BY c.round_num", (match_id,)).fetchall()
        wins = sum(r["outcome"] == "win" for r in rows)
        await self.channel.send(f"Match {match_id}: {n} calls paired with the demo, {wins}/{len(rows)} rounds won.")
        for s in join.suggestions(self.conn):
            await self.channel.send(s["text"], view=Suggestion(self, s["strat_id"]))

    # ---------- discord ----------
    async def setup_hook(self) -> None:
        token = gsi.write_cfg(Path(self.secrets["cs2_cfg_dir"])) if self.secrets.get("cs2_cfg_dir") else None
        if token is None and gsi.DEFAULT_CS2_CFG.is_dir():
            token = gsi.write_cfg(gsi.DEFAULT_CS2_CFG)
        if token is None:
            print("CS2 cfg folder not found: set cs2_cfg_dir in secrets.toml")
            token = "unset"
        import uvicorn
        from fastapi import FastAPI

        app = FastAPI()
        app.include_router(gsi.router(token, self.on_freezetime, self.on_gameover))
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=gsi.PORT, log_level="warning"))
        asyncio.create_task(server.serve())
        asyncio.create_task(self.warm_tts())

    async def warm_tts(self) -> None:
        texts = [t for s in self.strats if s["side"] == "T" for t in spoken_variants(s, self.strats, self.playbook)] + CT_CALLS   # cached on disk
        gate, failed = asyncio.Semaphore(4), []               # 4 at a time: one by one took an hour with the retries

        async def one(text: str) -> None:
            async with gate:
                try:
                    await tts_file(text)
                except Exception as e:  # noqa: BLE001 - a dropped clip is made again live
                    failed.append(e)

        await asyncio.gather(*(one(t) for t in texts))
        print(f"voice ready: {len(texts) - len(failed)}/{len(texts)} calls"
              + (f" ({failed[-1]}; the rest are made live)" if failed else ""))

    def remember(self, ch, voice=None) -> None:
        self.channel = ch
        CHANNEL_FILE.write_text(json.dumps({"channel_id": ch.id, "voice_id": voice and voice.id}), encoding="utf-8")

    async def on_ready(self) -> None:
        if self.channel is None and CHANNEL_FILE.exists():     # last /join's channels, so a restart needs no /join
            saved = json.loads(CHANNEL_FILE.read_text(encoding="utf-8"))
            self.channel = self.get_channel(saved["channel_id"])
            voice = saved.get("voice_id") and self.get_channel(saved["voice_id"])
            if voice and not self.voice_clients:
                await voice.connect()
        for g in self.guilds:
            self.tree.copy_global_to(guild=g)
            await self.tree.sync(guild=g)
        print(f"strat caller online as {self.user} in {len(self.guilds)} server(s); GSI on 127.0.0.1:{gsi.PORT}")

    async def on_guild_join(self, g: discord.Guild) -> None:
        self.tree.copy_global_to(guild=g)
        await self.tree.sync(guild=g)

    def _commands(self) -> None:
        t = self.tree

        @t.command(description="Join your voice channel and post calls here")
        async def join(i: discord.Interaction):
            ch = getattr(i.user, "voice", None) and i.user.voice.channel
            self.remember(i.channel, ch)
            if ch is None:
                await i.response.send_message("Join a voice channel first", ephemeral=True)
                return
            if i.guild.voice_client:
                await i.guild.voice_client.move_to(ch)
            else:
                await ch.connect()
            await i.response.send_message(f"In {ch.name}. Calls go to this channel.")

        @t.command(description="Leave the voice channel")
        async def leave(i: discord.Interaction):
            if i.guild.voice_client:
                await i.guild.voice_client.disconnect()
            if self.channel:
                self.remember(self.channel)          # no voice to rejoin after a restart
            await i.response.send_message("Left")

        def override(rt: str):
            async def cb(i: discord.Interaction):
                if self.freezetime_left() > 1:
                    await i.response.send_message(f"This round: {BUY_WORD[rt]}")
                    await self.recall(rt)
                    return
                self.override = rt
                await i.response.send_message(f"Next round: {BUY_WORD[rt]}")
            t.command(name=rt, description=f"We buy {BUY_WORD[rt]}: this round in freezetime, else the next")(cb)

        for rt in ("eco", "force", "full"):
            override(rt)

        @t.command(description="Repeat the last call (text)")
        async def again(i: discord.Interaction):
            if not self.last_embed:
                await i.response.send_message("No call yet", ephemeral=True)
                return
            await i.response.send_message(embed=self.last_embed)

        @t.command(description="Drop this strat and pick another")
        async def skip(i: discord.Interaction):
            if not self.last:
                await i.response.send_message("Nothing to skip (on CT there is no strat)", ephemeral=True)
                return
            await i.response.send_message("Picking another")
            L = self.last
            self.history.pop()
            self.skipped.add(L["strat"]["id"])
            await self.call(L["ft"], L["rt"], L["note"], L["why"], exclude=frozenset(self.skipped), speak=False,
                            replace=True)

        @t.command(description="Mute the calls")
        async def off(i: discord.Interaction):
            self.muted = True
            await i.response.send_message("Muted")

        @t.command(description="Unmute the calls")
        async def on(i: discord.Interaction):
            self.muted = False
            self.remember(i.channel)
            await i.response.send_message("Back on")

        @t.command(description="Win rate per strat")
        @app_commands.describe(map_name="de_dust2, de_inferno, ...")
        async def stats(i: discord.Interaction, map_name: str):
            rows = [r for r in join.strat_table(self.conn, map_name) if r["w"] + r["l"]][:15]
            text = "\n".join(f"{r['side']} {r['name']}: {r['w']}/{r['w'] + r['l']}" for r in rows) or "No data yet"
            await i.response.send_message(f"**{map_name}**\n{text}")

        @t.command(description="Pair a match's demo with its calls by hand")
        async def join_demo(i: discord.Interaction, match_id: str):
            demo = find_demo(match_id, self.demo_folders())
            if demo is None:
                await i.response.send_message("Demo not found in the demo folders", ephemeral=True)
                return
            self.channel = self.channel or i.channel
            await i.response.send_message(f"Pairing {demo.name}")
            await self.report(match_id, demo)


class Suggestion(discord.ui.View):
    def __init__(self, bot: Caller, strat_id: str):
        super().__init__(timeout=None)
        self.bot, self.strat_id = bot, strat_id

    @discord.ui.button(label="Turn off", style=discord.ButtonStyle.danger)
    async def approve(self, i: discord.Interaction, _):
        with self.bot.conn:
            self.bot.conn.execute("UPDATE strats SET enabled=0 WHERE id=?", (self.strat_id,))
        self.bot.strats = load_strats(self.bot.conn)
        await i.response.edit_message(content=f"{i.message.content}\n✔ turned off", view=None)

    @discord.ui.button(label="Keep", style=discord.ButtonStyle.secondary)
    async def reject(self, i: discord.Interaction, _):
        await i.response.edit_message(content=f"{i.message.content}\n✖ kept", view=None)


def main() -> None:
    secrets = load_secrets()
    if not secrets.get("discord_bot_token"):
        raise SystemExit(f"no discord_bot_token in {SECRETS}")
    Caller(secrets).run(secrets["discord_bot_token"])
