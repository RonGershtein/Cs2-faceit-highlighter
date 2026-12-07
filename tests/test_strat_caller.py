import json
from pathlib import Path

from strat_caller import db, profile
from strat_caller.profile import TICKRATE, aggregate, round_record, round_type

US = {"a", "b", "c", "d", "e"}
THEM = {"x", "y", "z", "v", "w"}
RND = {"num": 5, "freeze_end": 1000, "end": 9000, "winner": "T"}


def death(tick, att, vic, weapon="ak47", place="LongDoors"):
    return {"tick": tick, "attacker_steamid": att, "user_steamid": vic, "weapon": weapon, "user_last_place_name": place}


def test_round_type():
    assert round_type(1, 800, 800) == "pistol"
    assert round_type(13, 5000, 5000) == "pistol"
    assert round_type(25, 5000, 5000) == "overtime"
    assert round_type(4, 900, 5000) == "eco"
    assert round_type(4, 2500, 5000) == "force"
    assert round_type(4, 5000, 4000) == "full"
    assert round_type(4, 5000, 900) == "anti_eco"


def test_round_record_opening_trade_clutch():
    deaths = [
        death(1000 + 10 * TICKRATE, "x", "a"),           # opening: a dies first
        death(1000 + 12 * TICKRATE, "b", "x"),           # b trades a inside 5 s
        death(1000 + 30 * TICKRATE, "y", "b"),
        death(1000 + 31 * TICKRATE, "y", "c"),
        death(1000 + 40 * TICKRATE, "z", "d"),           # e is now last alive vs y, z, v, w
        death(1000 + 50 * TICKRATE, "e", "y", "awp"),
    ]
    fires = [{"user_steamid": "a", "weapon": "weapon_flashbang"}, {"user_steamid": "a", "weapon": "weapon_ak47"}]
    plants = [{"user_steamid": "e", "user_last_place_name": "BombsiteB"}]
    rec = round_record(RND, "T", US, THEM, deaths, [], fires, plants)
    p = rec["players"]
    assert p["a"]["opening"] and p["a"]["first_death"] and p["a"]["util"] == 1
    assert p["b"]["trades"] == 1 and not p["c"]["first_death"]
    assert p["e"]["clutch"] and p["e"]["awp_kills"] == 1 and not p["d"]["clutch"]
    assert p["a"]["contact_s"] == 10.0
    assert rec["won"] and rec["first_kill_s"] == 10.0 and not rec["first_kill_ours"]
    assert rec["plant_site"] == "B" and rec["first_kill_place"] == "LongDoors"


def test_late_kill_is_not_a_trade():
    deaths = [death(1000, "x", "a"), death(1000 + 6 * TICKRATE, "b", "x")]
    assert round_record(RND, "T", US, THEM, deaths, [], [], [])["players"]["b"]["trades"] == 0


def test_aggregate_slots_follow_the_numbers():
    rounds = []
    for i in range(40):
        deaths = [death(1000 + 5 * TICKRATE, "x", "a"), death(1000 + 6 * TICKRATE, "b", "x")]
        fires = [{"user_steamid": "c", "weapon": "weapon_smokegrenade"}] * 3
        rec = round_record({**RND, "num": i + 2}, "T", US, THEM, deaths, [], fires, [])
        rec.update(round_type="full", squad=sorted(US))
        rounds.append(rec)
    prof = aggregate([{"match_id": "1-x", "file": "f", "map": "de_dust2", "rounds": rounds}], {})
    pl = prof["players"]
    assert pl["a"]["preferred_slots"][0] == "entry"
    assert pl["b"]["preferred_slots"][0] == "trade"
    assert pl["c"]["preferred_slots"][0] == "util"
    assert "awp" in pl["a"]["avoid_slots"]
    m = prof["maps"]["de_dust2_T"]
    assert m["rounds"] == 40 and m["first_kill_s"]["iqr"] == 0 and m["plant_sites"] == {"none": 40}


def test_seed_counts_and_keeps_manual_fields(tmp_path):
    conn = db.connect(tmp_path / "s.db")
    playbook = json.loads(db.PLAYBOOK_PATH.read_text(encoding="utf-8"))
    db.seed_strats(conn, playbook)
    db.seed_strats(conn, playbook)                       # idempotent
    assert conn.execute("SELECT count(*) FROM strats").fetchone()[0] == len(playbook["strats"])
    squad = {"members": [{"name": "Ldr", "steamid": "765"}]}
    db.seed_players(conn, squad, {}, {"players": {"765": {"preferred_slots": ["entry"], "avoid_slots": []}}})
    conn.execute("UPDATE players SET discord_id='d1'")
    db.seed_players(conn, squad, {"765": {"name": "Ldr2"}}, None)   # no profile: slots stay
    row = conn.execute("SELECT nick, discord_id, preferred_slots FROM players").fetchone()
    assert tuple(row) == ("Ldr2", "d1", '["entry"]')


def test_a_matches_tab_demo_reaches_the_bot_once(tmp_path, monkeypatch):
    from strat_caller import web
    monkeypatch.setattr(web, "DEMOS", tmp_path / "bot")
    runs = []
    monkeypatch.setattr(web, "learn", lambda: runs.append(1))
    stored = tmp_path / "204fd75d8a0c4bf9.dem.zst"                  # the app keeps it under a hash name
    stored.write_bytes(b"demo")
    name = "1-80870f95-d803-4e58-a0c2-3aff9532ee6f-1-1.dem.zst"
    assert web.add_demo(stored, name)
    assert (tmp_path / "bot" / name).read_bytes() == b"demo" and runs == [1]
    assert not web.add_demo(stored, name)                              # already there: no second learn
    assert not web.add_demo(stored, "notes.txt") and runs == [1]


def test_learn_during_a_run_runs_again(monkeypatch):
    from strat_caller import web
    calls = []

    def fake_learn():
        calls.append(1)
        if len(calls) == 1:
            assert web.learn() == {"state": "running"}               # a demo dropped mid-run
        web._job["state"] = "done"
    monkeypatch.setattr(web, "_learn", fake_learn)
    monkeypatch.setitem(web._job, "state", "running")
    web._learn_until_idle()
    assert len(calls) == 2 and "again" not in web._job


def test_full_buys_vary_and_the_house_default_ends_in_a_hit():
    import random
    from collections import Counter
    from strat_caller import bot, selector
    pb = json.loads((Path(__file__).parent.parent / "strat_caller" / "playbook.json").read_text(encoding="utf-8"))
    strats, rng, recent, fins, called = pb["strats"], random.Random(7), [], [], Counter()
    for i in range(30):
        s, rt = selector.select(strats, {}, {"map": "de_inferno", "side": "T", "round_type": "full", "party_size": 5},
                                [], pb, rng, recent=recent[-20:])
        f = selector.finish(s, strats, rt, pb, rng, fins[-20:])
        recent.append(s["id"]), fins.append(f and f["id"]), called.update([bot.label(s, f)])
        assert (f is not None) == (s["id"] == pb["house_defaults"]["de_inferno_T"])
    assert len(called) >= 8 and max(called.values()) <= 8, called    # was: house default most rounds + the same 3
    assert sum(k.startswith("Default into") for k in called) >= 3
    assert bot.label(next(s for s in strats if s["id"] == "inferno_t_house_default"),
                     next(s for s in strats if s["id"] == "inferno_t_split_a")) == "Default into A split"
