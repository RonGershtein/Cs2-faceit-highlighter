"""Strat choice (filters, quotas, fallback ladder, house-default floor, Thompson) and slot assignment. PLAN.md §6-7.

Pure functions over plain dicts so the freezetime hot path stays well under 100 ms and is testable without a DB.
"""
from __future__ import annotations

import random
from itertools import permutations

INF = 10 ** 6
VARIED = ("full", "force", "anti_eco")     # an eco or pistol strat may repeat: the money decides, not the variety


def select(strats: list[dict], stats: dict, ctx: dict, history: list[dict], playbook: dict,
           rng: random.Random | None = None, exclude: set[str] = frozenset(),
           recent: list[str] = ()) -> tuple[dict | None, str]:
    """(strat, round_type actually used). `history` is this half's calls, oldest first: [{"strat_id", "family"}].
    `recent` is the strat ids of the last calls on this map+side across matches: each one makes a strat less likely.
    `stats[(strat_id, round_type, party_size)] = (wins, losses)` for this map+side. None when the map has nothing."""
    rng = rng or random.Random()
    cfg = playbook["selector"]
    used = [h["strat_id"] for h in history]
    fams = [h["family"] for h in history]
    k = cfg.get("max_consecutive_same_strat", 2)
    quota = cfg.get("family_quota_per_half", {})
    for rt in cfg["round_type_fallback"].get(ctx["round_type"], [ctx["round_type"]]):
        cands = [s for s in strats
                 if s["map"] == ctx["map"] and s["side"] == ctx["side"] and rt in s["round_types"]
                 and s.get("enabled", 1) and s["id"] not in exclude
                 and used.count(s["id"]) < (s.get("max_per_half") or INF)
                 and not (rt in VARIED and len(used) >= k and all(u == s["id"] for u in used[-k:]))
                 and fams.count(s["family"]) < quota.get(s["family"], INF)]
        if cands:
            break
    else:
        return None, ctx["round_type"]

    def wl(s):                                   # pooled over party sizes: too few rounds to split them
        got = [v for (sid, r, _), v in stats.items() if sid == s["id"] and r == rt]
        return sum(w for w, _ in got), sum(l for _, l in got)

    floor = cfg.get("house_default_floor", {})
    hd = playbook.get("house_defaults", {}).get(f"{ctx['map']}_{ctx['side']}")
    home = next((s for s in cands if s["id"] == hd), None)
    if home and rt in ("full", "force") and sum(wl(home)) < floor.get("until_rounds", 0) \
            and rng.random() < floor.get("min_share", 0):
        return home, rt
    a, b = cfg.get("prior", {}).get("alpha", 1), cfg.get("prior", {}).get("beta", 1)
    if cfg.get("max_alternatives"):              # a few strats get enough rounds to learn; untried ones rank 0.5
        alts = [s for s in cands if s is not home]
        rng.shuffle(alts)                        # untried strats all tie at 0.5: without this the playbook order won
        alts.sort(key=lambda s: -(wl(s)[0] + a) / (sum(wl(s)) + a + b))
        cands = ([home] if home else []) + alts[:cfg["max_alternatives"]]
    fade = cfg.get("recent_fade", 1)
    return max(cands, key=lambda s: rng.betavariate(wl(s)[0] + a, wl(s)[1] + b) * fade ** list(recent).count(s["id"])), rt


FINISH_FAMILIES = ("split", "execute", "fake")


def finish(strat: dict, strats: list[dict], rt: str, playbook: dict, rng: random.Random,
           recent: list[str] = ()) -> dict | None:
    """The house default on a full or force buy ends in a hit: "Default into A split". The finish is a split, execute
    or fake of the same map+side, the least used of `recent` (finish ids of the last calls) first."""
    if rt not in ("full", "force") or playbook.get("house_defaults", {}).get(f"{strat['map']}_{strat['side']}") != strat["id"]:
        return None
    cands = [s for s in strats if s["map"] == strat["map"] and s["side"] == strat["side"] and s.get("enabled", 1)
             and s["family"] in FINISH_FAMILIES and "full" in s["round_types"]]
    if not cands:
        return None
    rng.shuffle(cands)
    return min(cands, key=lambda s: list(recent).count(s["id"]))


def slot_cost(player: dict, slot: str) -> int:
    if slot in (player.get("avoid_slots") or []):
        return 20
    pref = player.get("preferred_slots") or []
    return pref.index(slot) if slot in pref else 4


def assign(strat: dict, players: list[dict], slot_defs: dict) -> list[tuple[dict, dict | None]]:
    """Best slot for each core player present (randoms are never assigned: the 'bait' policy, PLAYBOOK.md §1).
    With fewer players than slots the strat's guest_slot drops first, then any non-critical slot.
    Returns [(slot entry, player or None)] in the strat's slot order."""
    slots = list(strat["slots"])
    guest = strat.get("guest_slot")
    while len(slots) > len(players):
        drop = next((i for i, s in enumerate(slots) if s["slot"] == guest), None)
        if drop is None:
            drop = next((i for i, s in enumerate(slots) if not slot_defs.get(s["slot"], {}).get("critical")), -1)
        slots.pop(drop)
    best, best_cost = None, INF * 10
    # shortcut: brute force over at most 5! = 120 orders; fine for a 5-player party, swap for Hungarian if it grows
    for order in permutations(range(len(players)), len(slots)):
        cost = sum(slot_cost(players[p], slots[i]["slot"]) for i, p in enumerate(order))
        if cost < best_cost:
            best, best_cost = order, cost
    by_slot = {i: players[p] for i, p in enumerate(best or ())}
    return [(s, by_slot.get(i)) for i, s in enumerate(slots)]
