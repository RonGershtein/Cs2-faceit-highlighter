"""Damage and ADR count the health a player really lost, not the raw damage of the hit."""
import pandas as pd

from backend.parser import _compute_stats

TEAMS = {"1": "CT", "2": "CT", "3": "T"}
PLAYERS = [{"steamid": s, "name": s, "team_start": t} for s, t in TEAMS.items()]


def _damage(*hits):
    """hits: (round, attacker, victim, dmg_health, health left). Returns {steamid: stats}."""
    rounds = [{"num": n, "start": n * 1000, "official_end": n * 1000 + 900, "teams": TEAMS} for n in (1, 2)]
    hurt = pd.DataFrame([{"tick": n * 1000 + i, "attacker_steamid": a, "user_steamid": v, "dmg_health": d, "health": h}
                         for i, (n, a, v, d, h) in enumerate(hits)])
    return {s["steamid"]: s for s in _compute_stats(PLAYERS, rounds, [], hurt, None)}


def test_overkill_counts_only_the_health_left():
    st = _damage((1, "1", "3", 55, 45), (1, "2", "3", 127, 0))
    assert (st["1"]["damage"], st["2"]["damage"]) == (55, 45)
    assert st["2"]["adr"] == 22.5   # two rounds


def test_second_hit_on_a_damaged_player_and_reset_next_round():
    st = _damage((1, "1", "3", 30, 70), (1, "1", "3", 20, 50), (2, "1", "3", 127, 0))
    assert st["1"]["damage"] == 30 + 20 + 100


def test_team_self_and_world_damage_lower_health_but_are_not_credited():
    st = _damage((1, "1", "2", 30, 70), (1, None, "2", 10, 60), (1, "2", "2", 20, 40), (1, "3", "2", 100, 0))
    assert (st["1"]["damage"], st["2"]["damage"], st["3"]["damage"]) == (0, 0, 40)
