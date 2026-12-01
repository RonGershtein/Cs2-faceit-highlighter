"""CS2 Game State Integration: the cfg that makes the game POST its state, and the freezetime detector.

GSI is Valve's own mechanism (a cfg file; the game sends JSON). No memory reads, no hooks, fine with FACEIT AC.
While playing, it only shows the local player, so team money is estimated (economy.py), not read.
"""
from __future__ import annotations

import secrets
from dataclasses import dataclass, field, replace
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request

from .economy import HALF

CFG_NAME = "gamestate_integration_stratcaller.cfg"
DEFAULT_CS2_CFG = Path("C:/Program Files (x86)/Steam/steamapps/common/Counter-Strike Global Offensive/game/csgo/cfg")
PORT = 3000

CFG_TEMPLATE = """"stratcaller"
{{
  "uri"       "http://127.0.0.1:{port}/gsi"
  "timeout"   "5.0"
  "buffer"    "0.1"
  "throttle"  "0.5"
  "heartbeat" "30.0"
  "auth" {{ "token" "{token}" }}
  "data"
  {{
    "provider"            "1"
    "map"                 "1"
    "map_round_wins"      "1"
    "round"               "1"
    "player_id"           "1"
    "player_state"        "1"
    "player_weapons"      "1"
    "phase_countdowns"    "1"
  }}
}}
"""


def write_cfg(cfg_dir: Path, token: str | None = None, port: int = PORT) -> str:
    """Write (or rewrite) the cfg; keeps the existing token so a running game keeps authenticating."""
    path = cfg_dir / CFG_NAME
    if token is None and path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if '"token"' in line:
                token = line.split('"token"')[1].split('"')[1]
    token = token or secrets.token_hex(16)
    path.write_text(CFG_TEMPLATE.format(port=port, token=token), encoding="utf-8")
    return token


@dataclass(frozen=True)
class Freezetime:
    """One freezetime, seen from the local player's team."""
    map: str
    round_num: int            # 1-based: the round about to be played
    side: str                 # 'T' | 'CT'
    ct_score: int
    t_score: int
    round_wins: dict          # {"1": "ct_win_elimination", ...} rounds already played
    loss_streak: dict         # {"CT": n, "T": n} consecutive_round_losses as the game counts them
    my_money: int | None      # the local player's money at the start of the buy
    ends_in: float | None     # seconds left of freezetime when this payload was sent
    steamid: str
    planted: frozenset = field(default=frozenset())   # rounds of this map where the bomb went down

    @property
    def key(self) -> tuple:
        return (self.map, self.ct_score, self.t_score)


def parse(payload: dict) -> Freezetime | None:
    """A Freezetime if this payload is a freezetime of a live competitive map with us playing, else None."""
    m, rnd, pl = payload.get("map") or {}, payload.get("round") or {}, payload.get("player") or {}
    pc = payload.get("phase_countdowns") or {}
    if rnd.get("phase") != "freezetime" and pc.get("phase") != "freezetime":
        return None
    me = (payload.get("provider") or {}).get("steamid")
    if not m.get("name") or m.get("phase") != "live":
        return None
    if pl.get("steamid") != me or pl.get("team") not in ("T", "CT"):
        return None                           # spectating someone else: no reliable side
    kinds = {w.get("type") for w in (pl.get("weapons") or {}).values()}
    if kinds and kinds <= {"Knife", "C4"}:
        return None                           # FACEIT's knife round: every real round starts with a pistol
    ct, t = m.get("team_ct") or {}, m.get("team_t") or {}
    try:
        ends = float(pc["phase_ends_in"]) if pc.get("phase") == "freezetime" else None
    except (KeyError, TypeError, ValueError):
        ends = None
    money = (pl.get("state") or {}).get("money")
    return Freezetime(
        map=m["name"], round_num=int(m.get("round", 0)) + 1, side=pl["team"],
        ct_score=int(ct.get("score", 0)), t_score=int(t.get("score", 0)),
        round_wins=dict(m.get("round_wins") or {}),
        loss_streak={"CT": int(ct.get("consecutive_round_losses", 0)), "T": int(t.get("consecutive_round_losses", 0))},
        my_money=int(money) if money is not None else None, ends_in=ends, steamid=str(me))


class Debounce:
    """GSI sends the same freezetime many times; fire once per (map, ct_score, t_score)."""

    def __init__(self) -> None:
        self.last: tuple | None = None

    def __call__(self, ft: Freezetime | None) -> Freezetime | None:
        if ft is None or ft.key == self.last:
            return None
        self.last = ft.key
        return ft


def gameover(payload: dict) -> tuple | None:
    """(map, ct_score, t_score) when the map just ended."""
    m = payload.get("map") or {}
    if m.get("phase") != "gameover" or not m.get("name"):
        return None
    return (m["name"], int((m.get("team_ct") or {}).get("score", 0)), int((m.get("team_t") or {}).get("score", 0)))


def infer_wins(wins: dict, prev: tuple | None, ft: Freezetime) -> dict:
    """Add the last round's winner to `wins` from the score change since the previous freezetime (how it ended is
    unknown: elimination). At the half the teams swap, so the old T score is now team_ct's."""
    if prev and prev[0] == ft.round_num - 1:
        n, ct, t = prev
        swapped = ft.round_num == HALF + 1
        if ft.ct_score > (t if swapped else ct):
            wins[str(n)] = ("t" if swapped else "ct") + "_win_elimination"
        elif ft.t_score > (ct if swapped else t):
            wins[str(n)] = ("ct" if swapped else "t") + "_win_elimination"
    return dict(wins)


def router(token: str, on_freezetime, on_gameover):
    """FastAPI router for POST /gsi. Each handler is awaited once per new freezetime / map end."""
    r = APIRouter()
    once = Debounce()
    last_end: list = [None]
    planted: dict[str, set[int]] = {}             # map -> rounds with a plant, seen live (GSI shows round.bomb)
    inferred: dict[str, dict] = {}                # map -> round_wins rebuilt from score changes
    prev: dict[str, tuple] = {}                   # map -> (round_num, ct_score, t_score) of the last freezetime

    @r.post("/gsi")
    async def gsi(request: Request):
        payload = await request.json()
        if ((payload.get("auth") or {}).get("token")) != token:
            raise HTTPException(status_code=401)
        m, rnd = payload.get("map") or {}, payload.get("round") or {}
        if rnd.get("bomb") == "planted" and m.get("name") and m.get("phase") == "live":
            planted.setdefault(m["name"], set()).add(int(m.get("round", 0)) + 1)
        if rnd.get("phase") == "over":
            once.last = None                      # a restart (after the knife round) replays 0:0, call it again
        ft = once(parse(payload))
        if ft:
            if ft.round_num == 1:
                planted[ft.map], inferred[ft.map] = set(), {}   # a new match on this map
            if not ft.round_wins:                 # cfg written before map_round_wins, CS2 not restarted since
                ft = replace(ft, round_wins=infer_wins(inferred.setdefault(ft.map, {}), prev.get(ft.map), ft))
            prev[ft.map] = (ft.round_num, ft.ct_score, ft.t_score)
            await on_freezetime(replace(ft, planted=frozenset(planted.get(ft.map, ()))))
        end = gameover(payload)
        if end and end != last_end[0]:
            last_end[0] = end
            await on_gameover(end)
        return {"ok": True}

    return r
