import json
import random

from fastapi import FastAPI
from fastapi.testclient import TestClient

from strat_caller import db, economy, gsi, join, selector

ME = "765"


def payload(phase="freezetime", ct=3, t=2, team="T", money=4200, token="tok", map_phase="live", me=ME):
    return {"auth": {"token": token}, "provider": {"steamid": ME},
            "map": {"name": "de_dust2", "phase": map_phase, "round": ct + t,
                    "team_ct": {"score": ct, "consecutive_round_losses": 0},
                    "team_t": {"score": t, "consecutive_round_losses": 2},
                    "round_wins": {"1": "ct_win_elimination", "2": "t_win_bomb"}},
            "round": {"phase": phase}, "phase_countdowns": {"phase": phase, "phase_ends_in": "14.5"},
            "player": {"steamid": me, "team": team, "state": {"money": money}}}


def test_parse_and_debounce():
    ft = gsi.parse(payload())
    assert (ft.map, ft.round_num, ft.side, ft.my_money, ft.ends_in) == ("de_dust2", 6, "T", 4200, 14.5)
    assert gsi.parse(payload(phase="live")) is None
    assert gsi.parse(payload(map_phase="warmup")) is None
    assert gsi.parse(payload(me="999")) is None          # spectating a teammate
    once = gsi.Debounce()
    assert once(gsi.parse(payload())) and once(gsi.parse(payload())) is None
    assert once(gsi.parse(payload(ct=4)))


def test_router_fires_once_and_checks_token():
    seen, ends = [], []

    async def on_ft(ft):
        seen.append(ft.key)

    async def on_end(e):
        ends.append(e)

    app = FastAPI()
    app.include_router(gsi.router("tok", on_ft, on_end))
    c = TestClient(app)
    assert c.post("/gsi", json=payload(token="bad")).status_code == 401
    for _ in range(3):
        assert c.post("/gsi", json=payload()).status_code == 200
    c.post("/gsi", json=payload(phase="over", map_phase="gameover", ct=13, t=9))
    c.post("/gsi", json=payload(phase="over", map_phase="gameover", ct=13, t=9))
    assert seen == [("de_dust2", 3, 2)] and ends == [("de_dust2", 13, 9)]


def test_write_cfg_keeps_token(tmp_path):
    tok = gsi.write_cfg(tmp_path)
    assert gsi.write_cfg(tmp_path) == tok
    assert f'"token" "{tok}"' in (tmp_path / gsi.CFG_NAME).read_text()


def test_economy():
    assert economy.classify(800, 800, 1) == "pistol"
    assert economy.classify(4500, 1200, 5) == "anti_eco"
    assert economy.classify(1500, 4000, 5) == "eco"
    assert economy.classify(4500, 1200, 5, enemy_won=True) == "full"     # they won: they still have rifles
    assert economy.simulate({}, "T", 1) == 800
    lost_pistol = economy.simulate({"1": "ct_win_elimination"}, "T", 2)
    won_pistol = economy.simulate({"1": "ct_win_elimination"}, "CT", 2)
    assert lost_pistol < won_pistol
    # second half starts from 800 again whatever happened before
    first_half = {str(r): "ct_win_elimination" for r in range(1, 13)}
    assert economy.simulate(first_half, "CT", 13) == 800
    rt, ours, _ = economy.round_type(first_half, "T", 14, my_money=2200)
    assert ours == 2200 and rt == "force"
    # a team that just won keeps its guns: $1500 is still a full buy, while after a loss it is an eco
    assert economy.buy(1500, won_last=True) == "full" and economy.buy(1500, won_last=False) == "eco"
    assert economy.round_type({"1": "t_win_elimination"}, "T", 2, my_money=4000)[0] == "anti_eco"  # they lost the pistol


def strat(id_, family="default", rts=("full",), **kw):
    return {"id": id_, "map": "de_dust2", "side": "T", "family": family, "round_types": list(rts), "enabled": 1,
            "slots": [{"slot": s, "pos": s} for s in ("entry", "trade", "util", "lurk", "awp")],
            "guest_slot": "lurk", **kw}


PB = {"selector": {"prior": {"alpha": 1, "beta": 1}, "max_consecutive_same_strat": 2,
                   "family_quota_per_half": {"rush": 1},
                   "round_type_fallback": {"force": ["force", "eco", "full"], "full": ["full", "force"]},
                   "house_default_floor": {"min_share": 1.0, "until_rounds": 10}},
      "house_defaults": {"de_dust2_T": "home"}}
CTX = {"map": "de_dust2", "side": "T", "round_type": "full", "party_size": 5}


def test_select_floor_quota_fallback():
    strats = [strat("home"), strat("rush1", "rush"), strat("other")]
    s, rt = selector.select(strats, {}, CTX, [], PB, random.Random(1))
    assert s["id"] == "home" and rt == "full"                  # floor with min_share 1.0
    hist = [{"strat_id": "home", "family": "default"}] * 2
    picks = {selector.select(strats, {}, CTX, [{"strat_id": "rush1", "family": "rush"}] + hist, PB,
                             random.Random(i))[0]["id"] for i in range(30)}
    assert picks == {"other"}                                  # home twice in a row, rush quota spent
    s, rt = selector.select(strats, {}, {**CTX, "round_type": "force"}, [], PB, random.Random(1))
    assert rt == "full"                                        # no force strat: fell back
    assert selector.select([], {}, CTX, [], PB)[0] is None


def test_thompson_prefers_winner():
    strats = [strat("a"), strat("b")]
    pb = {**PB, "house_defaults": {}}
    stats = {("a", "full", 5): (20, 2), ("b", "full", 5): (2, 20)}
    wins = sum(selector.select(strats, stats, CTX, [], pb, random.Random(i))[0]["id"] == "a" for i in range(50))
    assert wins >= 48


def test_assign_prefers_slots_and_drops_guest_slot():
    defs = {"entry": {"critical": True}, "trade": {"critical": True}, "util": {"critical": True},
            "lurk": {"critical": False}, "awp": {"critical": False}}
    ps = [{"nick": "e", "preferred_slots": ["entry"]}, {"nick": "t", "preferred_slots": ["trade"]},
          {"nick": "u", "preferred_slots": ["util"]}, {"nick": "a", "preferred_slots": ["awp"]}]
    got = {s["slot"]: p["nick"] for s, p in selector.assign(strat("x"), ps, defs)}
    assert got == {"entry": "e", "trade": "t", "util": "u", "awp": "a"}        # 4 players: lurk dropped


def test_join_updates_stats_once(tmp_path):
    conn = db.connect(tmp_path / "s.db")
    db.seed_strats(conn, json.loads(db.PLAYBOOK_PATH.read_text(encoding="utf-8")))
    sid = conn.execute("SELECT id FROM strats WHERE map='de_dust2' AND side='T'").fetchone()[0]
    for rnd in (2, 3):
        conn.execute("INSERT INTO calls (faceit_match_id, map, round_num, ct_score, t_score, side, round_type, "
                     "strat_id, party_size, called_at) VALUES ('m1','de_dust2',?,0,0,'T','full',?,5,'x')", (rnd, sid))
    rounds = [{"num": 2, "won": True}, {"num": 3, "won": False}]
    assert join.apply_outcomes(conn, "m1", rounds) == 2
    assert join.apply_outcomes(conn, "m1", rounds) == 0
    w, l = conn.execute("SELECT wins, losses FROM strat_stats WHERE strat_id=? AND round_type='full' "
                        "AND party_size=5", (sid,)).fetchone()
    assert (w, l) == (1, 1)


def test_join_parsed_without_squad_pairs_nothing(tmp_path):
    conn = db.connect(tmp_path / "s.db")
    assert join.join_parsed(conn, "m2", tmp_path / "d.dem", None) == 0
    assert conn.execute("SELECT joined FROM matches WHERE faceit_match_id='m2'").fetchone()[0] == 0


def test_bot_tab_upload_keeps_name_and_blocks_paths(tmp_path, monkeypatch):
    from strat_caller import web
    monkeypatch.setattr(web, "DEMOS", tmp_path)
    app = FastAPI()
    app.include_router(web.router)
    c = TestClient(app)
    assert c.post("/api/bot/demos", files={"file": ("notes.txt", b"x")}).status_code == 400
    r = c.post("/api/bot/demos", files={"file": ("../../evil/1-abc-1-1.dem.zst", b"demo")})
    assert r.json() == {"saved": "1-abc-1-1.dem.zst"}
    assert [p.name for p in tmp_path.iterdir()] == ["1-abc-1-1.dem.zst"]


def test_advise_like_a_pro():
    adv = lambda money, **kw: economy.advise(**{"side": "T", "round_num": 6, "money": money, "losses": 1,
                                               "enemy_money": 5000, "enemy_won_last": True,
                                               "ct_score": 3, "t_score": 2, **kw})[0]
    assert adv(800, round_num=1) == "pistol"
    assert adv(4500) == "full"
    assert adv(4500, enemy_money=900, enemy_won_last=False) == "anti_eco"
    assert adv(2200, round_num=2) == "eco"                      # after a pistol loss the squad saves
    assert adv(2000, round_num=12) == "force"                   # last round of the half: money resets anyway
    assert adv(2000, ct_score=12) == "force"                    # their match point
    assert adv(2000, losses=4) == "eco"                         # saving + the 3400 loss bonus = full buy next round
    assert adv(2500, losses=1) == "eco"                         # 2300 + 2050 + 120 = full buy next round
    assert adv(500, losses=0) == "eco"
    rt, why = economy.advise("T", 6, 4000, 1, 5000, True, 3, 2, lost_last_with_plant=True)
    assert rt == "full" and "plant" in why


def test_plant_counts_for_a_lost_t_round():
    wins = {"1": "t_win_elimination", "2": "ct_win_elimination"}
    assert economy.simulate(wins, "T", 3, planted=frozenset({2})) - economy.simulate(wins, "T", 3) == economy.PLANT_ON_LOSS


def test_router_tracks_plants():
    seen = []

    async def on_ft(ft):
        seen.append(ft.planted)

    async def on_end(e):
        pass

    app = FastAPI()
    app.include_router(gsi.router("tok", on_ft, on_end))
    c = TestClient(app)
    live = payload(phase="live", ct=1, t=1)                     # round 3 being played (map.round = 2)
    live["round"]["bomb"] = "planted"
    c.post("/gsi", json=live)
    c.post("/gsi", json=payload(ct=2, t=1))                     # next freezetime
    assert seen == [frozenset({3})]


def test_eco_strat_may_repeat_but_full_rotates():
    pb = json.loads(db.PLAYBOOK_PATH.read_text(encoding="utf-8"))
    strats = [dict(s, enabled=1) for s in pb["strats"]]
    ctx = {"map": "de_dust2", "side": "T", "party_size": 5}
    eco = [{"strat_id": "d2_t_eco_b", "family": "eco_stack"}] * 2
    s, rt = selector.select(strats, {}, dict(ctx, round_type="eco"), eco, pb, random.Random(1))
    assert (s["id"], rt) == ("d2_t_eco_b", "eco")
    home = [{"strat_id": "d2_t_house_default", "family": "default"}] * 2
    s, _ = selector.select(strats, {}, dict(ctx, round_type="full"), home, pb, random.Random(1))
    assert s["id"] != "d2_t_house_default"


def test_winners_rebuy_on_little_money():
    assert economy.advise("T", 6, 1500, 0, 5000, True, 3, 2, won_last=True)[0] == "full"
    assert economy.advise("T", 6, 1500, 1, 5000, True, 3, 2)[0] == "eco"


def test_spoken_is_counts_without_names():
    from strat_caller import bot
    pb = json.loads(db.PLAYBOOK_PATH.read_text(encoding="utf-8"))
    by = {s["id"]: s for s in pb["strats"]}
    assert bot.spoken("force", by["d2_t_house_default"]) == "Force buy. Default. Two long, one mid, one cat, one tunnels"
    assert bot.spoken("eco", by["d2_t_eco_b"]) == "Eco five B. Five tunnels"
    assert bot.spoken("pistol", by["d2_t_pistol_b"]) == "Pistol B. Four tunnels, one long"
    assert bot.area("flash over") is None and bot.area("upper tunnels") == "tunnels"


def test_every_call_counts_every_slot():
    from strat_caller import bot
    pb = json.loads(db.PLAYBOOK_PATH.read_text(encoding="utf-8"))
    words = {w: i for i, w in enumerate(bot.NUM) if w}
    for s in pb["strats"]:
        said = sum(words[part.split()[0]] for part in bot.layout(s).split(", "))
        assert said == len(s["slots"]), (s["id"], bot.layout(s))
    by = {s["id"]: s for s in pb["strats"]}
    assert bot.layout(by["d2_t_split_a"]) == "three cat, two long"
    assert bot.layout(by["d2_t_rush_b"]) == "four tunnels, one long"


def test_knife_round_is_skipped_and_the_restart_is_called():
    seen = []

    async def on_ft(ft):
        seen.append(ft.round_num)

    async def on_end(e):
        pass

    def knife(p, kinds):
        p["player"]["weapons"] = {f"weapon_{i}": {"type": k} for i, k in enumerate(kinds)}
        return p

    app = FastAPI()
    app.include_router(gsi.router("tok", on_ft, on_end))
    c = TestClient(app)
    first = lambda kinds, **kw: knife(payload(ct=0, t=0, **kw), kinds)   # noqa: E731
    c.post("/gsi", json=first(["Knife"]))                                 # knife round freezetime: no call
    c.post("/gsi", json=first(["Knife"], phase="over"))                  # knife round over, FACEIT restarts at 0:0
    c.post("/gsi", json=first(["Knife", "Pistol"]))                       # the real pistol round
    c.post("/gsi", json=first(["Knife", "Pistol"]))                       # same freezetime again: once
    assert seen == [1]


def test_round_wins_inferred_from_scores_when_cs2_sends_none():
    seen = []

    async def on_ft(ft):
        seen.append(ft.round_wins)

    async def on_end(e):
        pass

    app = FastAPI()
    app.include_router(gsi.router("tok", on_ft, on_end))
    c = TestClient(app)

    def bare(ct, t):
        p = payload(ct=ct, t=t, team="CT")
        del p["map"]["round_wins"]
        return p

    for ct, t in ((0, 0), (1, 0), (2, 0), (2, 1)):
        c.post("/gsi", json=bare(ct, t))
    assert seen[-1] == {"1": "ct_win_elimination", "2": "ct_win_elimination", "3": "t_win_elimination"}
    assert "map_round_wins" in gsi.CFG_TEMPLATE
    wins = gsi.infer_wins({}, (12, 5, 6), gsi.parse(payload(ct=7, t=5)))   # half swap: old T (6) won round 12
    assert wins == {"12": "t_win_elimination"}
