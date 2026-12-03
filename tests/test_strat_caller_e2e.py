"""End to end: a T half of Dust2 as CS2 would POST it to /gsi -> the bot's calls in Discord and the DB -> the match
ends -> FACEIT match found -> demo joined -> strat stats. Discord, FACEIT and the demo parser are faked; the rest
(router, debounce, plant tracking, economy, selector, embed, DB, join) is the real code."""
import asyncio

import discord
import httpx
from fastapi import FastAPI

from strat_caller import bot, db, economy, gsi

ME = "76561198000000001"
# The real half from match 8e4b189e (the squad on T), with a plant added to the lost round 3.
RESULTS = "LLLWWLWWLWWL"
PLANTED = {3, 4, 5, 10, 11}


class Channel:
    def __init__(self):
        self.sent = []

    async def send(self, content=None, embed=None, view=None):
        self.sent.append(embed or content)


def body(n, t, ct, wins, phase="freezetime", map_phase="live", bomb=None):
    losses = 0
    for r in range(n - 1, 0, -1):                 # the game's own counter: consecutive T losses
        if wins.get(str(r), "").startswith("ct"):
            losses += 1
        else:
            break
    return {"auth": {"token": "tok"}, "provider": {"steamid": ME},
            "map": {"name": "de_dust2", "phase": map_phase, "round": n - 1,
                    "team_ct": {"score": ct, "consecutive_round_losses": 0},
                    "team_t": {"score": t, "consecutive_round_losses": losses}, "round_wins": dict(wins)},
            "round": {"phase": phase, **({"bomb": bomb} if bomb else {})},
            "phase_countdowns": {"phase": phase, "phase_ends_in": "15.0"},
            "player": {"steamid": ME, "team": "T", "state": {}}}      # no wallet: the estimate alone is checked


def test_half_called_then_joined(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "strats.db")
    monkeypatch.setattr(bot, "connect", lambda: conn)
    monkeypatch.setattr(bot, "CHANNEL_FILE", tmp_path / "channel.json")
    with conn:
        conn.execute("INSERT INTO players (nick, steam_id64, faceit_id) VALUES ('Zorro', ?, 'f-me')", (ME,))
    caller = bot.Caller({"faceit_api_key": "k"})
    caller.channel = Channel()

    async def run():
        app = FastAPI()
        app.include_router(gsi.router("tok", caller.on_freezetime, caller.on_gameover))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            wins, t, ct, start = {}, 0, 0, None
            for n, res in enumerate(RESULTS, 1):
                for _ in range(3):                    # CS2 posts many times per freezetime: one call only
                    assert (await c.post("/gsi", json=body(n, t, ct, wins))).status_code == 200
                if start is None:
                    start = caller.conn.execute("SELECT called_at FROM calls").fetchone()[0]
                if n in PLANTED:
                    await c.post("/gsi", json=body(n, t, ct, wins, phase="live", bomb="planted"))
                won = res == "W"
                wins[str(n)] = ("t_win_bomb" if n in PLANTED else "t_win_elimination") if won else "ct_win_elimination"
                t, ct = t + won, ct + (not won)
            from datetime import datetime
            started = datetime.fromisoformat(start).timestamp() - 60

            class FakeFaceit:
                def __init__(self, key):
                    pass

                def latest_match(self, fid):
                    return {"match_id": "1-abc", "map": "de_dust2", "started_at": started}

            monkeypatch.setattr(bot, "Faceit", FakeFaceit)
            monkeypatch.setattr(bot, "find_demo", lambda mid, folders: tmp_path / f"{mid}.dem")
            monkeypatch.setattr(bot, "extract_file", lambda demo, squad: {
                "map": "de_dust2", "rounds": [{"num": n, "won": r == "W"} for n, r in enumerate(RESULTS, 1)]})
            monkeypatch.setattr(caller, "demo_folders", lambda: [tmp_path])
            before = set(asyncio.all_tasks())
            await c.post("/gsi", json=body(13, t, ct, wins, phase="over", map_phase="gameover"))
            await asyncio.gather(*(set(asyncio.all_tasks()) - before - {asyncio.current_task()}))

    asyncio.run(run())

    calls = conn.execute("SELECT round_num, round_type, faceit_match_id, outcome FROM calls ORDER BY round_num").fetchall()
    assert [r["round_num"] for r in calls] == list(range(1, 13))                  # one call per round
    assert all(r["faceit_match_id"] == "1-abc" for r in calls)                     # tagged from the DB, not memory
    assert [r["outcome"] for r in calls] == ["win" if x == "W" else "loss" for x in RESULTS]
    types = {r["round_num"]: r["round_type"] for r in calls}
    assert types[1] == "pistol" and types[2] == "eco"                              # eco after the pistol loss
    stats = conn.execute("SELECT sum(wins), sum(losses) FROM strat_stats").fetchone()
    assert tuple(stats) == (RESULTS.count("W"), RESULTS.count("L"))

    sent = caller.channel.sent
    assert sent[0] == "CS2 connected: de_dust2, T"
    embeds = [m for m in sent if isinstance(m, discord.Embed)]
    assert len(embeds) == 12
    assert "Zorro" not in str([f.value for e in embeds for f in e.fields])            # positions only, no names
    wins3 = {str(n): "t_win_elimination" if r == "W" else "ct_win_elimination" for n, r in enumerate(RESULTS[:3], 1)}
    with_plant = economy.simulate(wins3, "T", 4, frozenset({3}))                    # round 3 lost with the bomb down
    assert with_plant - economy.simulate(wins3, "T", 4) == economy.PLANT_ON_LOSS
    assert f"est ${int(with_plant)} " in embeds[3].footer.text
    titles = [e.title.split(" · ")[0] for e in embeds]
    assert titles[5] == "Full buy"                                                  # round 6, after a won round 5
    assert titles[4] == "Anti-eco"                                                 # won round 4, they are broke
    assert any("Match 1-abc" in str(m) for m in sent)


def test_ct_half_calls_money_not_strats(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "strats.db")
    monkeypatch.setattr(bot, "connect", lambda: conn)
    caller = bot.Caller({})
    caller.channel = Channel()

    def ft(n, wins, ct, t):
        return gsi.parse({**body(n, t, ct, wins), "player": {"steamid": ME, "team": "CT", "state": {}}})

    async def run():
        wins = {str(r): ("t_win_elimination" if r % 2 else "ct_win_elimination") for r in range(1, 13)}   # 6-6
        await caller.on_freezetime(ft(13, wins, 6, 6))                     # CT pistol (team_ct is us now)
        wins["13"] = "ct_win_elimination"
        await caller.on_freezetime(ft(14, wins, 7, 6))                     # we won the pistol: they are broke
        wins["14"] = "t_win_bomb"
        await caller.on_freezetime(ft(15, wins, 7, 7))

    asyncio.run(run())
    titles = [m.title for m in caller.channel.sent if isinstance(m, discord.Embed)]
    assert titles[0] == "Pistol round."
    assert titles[1] == "Full buy. They're probably on an eco."
    assert titles[2].endswith("They're probably on a full buy.")       # they won round 14: they rebuy
    assert conn.execute("SELECT count(*) FROM calls").fetchone()[0] == 0  # no strat calls on CT


def test_ct_call_words():
    assert bot.ct_call("anti_eco", "eco") == "Full buy. They're probably on an eco."
    assert bot.ct_call("eco", "full") == "Eco. They're probably on a full buy."
    assert economy.expect(900, False, 12, 4, 7) == "force"            # last round of the half: nobody saves
    assert economy.expect(900, False, 8, 4, 7) == "eco"


def test_join_remembers_the_channel(tmp_path, monkeypatch):
    monkeypatch.setattr(bot, "connect", lambda: db.connect(tmp_path / "strats.db"))
    monkeypatch.setattr(bot, "CHANNEL_FILE", tmp_path / "channel.json")
    caller = bot.Caller({})
    ch = Channel()
    ch.id = 42
    caller.remember(ch)                       # what /join and /on call
    assert caller.channel is ch and '"channel_id": 42' in (tmp_path / "channel.json").read_text()
    for cmd in caller.tree.get_commands():    # every command's body only calls methods the bot has
        for name in cmd.callback.__code__.co_names:
            if name.startswith(("remember", "call", "speak", "report", "demo_folders")):
                assert hasattr(caller, name), (cmd.name, name)


def test_eco_in_freezetime_replaces_this_rounds_call(tmp_path, monkeypatch):
    """The squad ecoed when the bot said force (their match point); /eco mid-freezetime must change this round's call
    at once, keep one DB row, and the next round's money must know we saved."""
    conn = db.connect(tmp_path / "strats.db")
    monkeypatch.setattr(bot, "connect", lambda: conn)
    caller = bot.Caller({})
    caller.channel = Channel()
    spoken = []

    async def fake_speak(text, deadline):
        spoken.append(text)
    monkeypatch.setattr(caller, "speak", fake_speak)
    wins = {str(r): ("t_win_elimination" if r in (1, 2, 3, 4, 5, 6, 7) else "ct_win_elimination")
            for r in range(1, 13)}                                       # 7-5 at the half, we are T after
    for r in range(13, 21):
        wins[str(r)] = "ct_win_elimination" if r in (13, 14, 15, 16, 17, 19, 20) else "t_win_elimination"

    async def run():
        await caller.on_freezetime(gsi.parse(body(21, 8, 12, wins)))     # the bot calls a buy
        await asyncio.sleep(0)
        cmd = caller.tree.get_command("eco")

        class Resp:
            async def send_message(self, text, **kw):
                caller.channel.sent.append(text)

        class I:
            response = Resp()
        await cmd.callback(I())
        await asyncio.sleep(0)

    asyncio.run(run())
    rows = conn.execute("SELECT round_num, round_type FROM calls").fetchall()
    assert [tuple(r) for r in rows] == [(21, "eco")]
    assert "This round: Eco" in caller.channel.sent
    assert len(spoken) == 2 and not spoken[0].startswith("Eco") and spoken[1].startswith("Eco")
    assert caller.bought == {21: "eco"}
    saved = economy.simulate({**wins, "21": "ct_win_elimination"}, "T", 22, bought={21: "eco"})
    assert saved > economy.simulate({**wins, "21": "ct_win_elimination"}, "T", 22)


def test_slash_after_freezetime_is_next_round(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "strats.db")
    monkeypatch.setattr(bot, "connect", lambda: conn)
    caller = bot.Caller({})

    class Resp:
        sent = []

        async def send_message(self, text, **kw):
            self.sent.append(text)

    class I:
        response = Resp()
    asyncio.run(caller.tree.get_command("force").callback(I()))
    assert caller.override == "force" and I.response.sent == ["Next round: Force buy"]
