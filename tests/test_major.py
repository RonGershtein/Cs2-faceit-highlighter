"""The Major look: match data, CS2's kill feed, and the overlay's place in the FFmpeg graph."""
import sys

import pytest

from backend import cinematic as c
from backend import major, major_draw


def kill(tick, attacker, victim, **k):
    return {"tick": tick, "attacker": attacker, "attacker_team": "CT", "victim": victim, "victim_team": "T", "assister": "", "weapon": "ak47",
            "headshot": True, "noscope": False, "penetrated": 0, "thrusmoke": False, "attackerblind": False, "attackerinair": False,
            "assistedflash": False, "vpos": [0, 0, 0], **k}


def clip(**k):
    row = [0, 0, 0, 90, 100, 100, True, False, False, 800, "AK-47", 30, ["Flashbang"], "AK-47"]
    return {"v": 1, "start": 6400, "end": 6400 + 20 * 64, "map": "no_such_map", "round": 2, "round_start": 6000, "freeze_end": 6100, "round_end": 9000,
            "focus": "1", "names": {"1": "me", "2": "Вася"}, "sides": {"1": "CT", "2": "T"}, "ours": ["1"], "theirs": ["2"], "score": [1, 0],
            "opponent": "them", "first_tick": 6400, "players": {"1": [row, row], "2": [row, row]}, "kills": [], "damage": [], "smokes": [],
            "fires": [], "plant": None, "faceit": {}, "clans": {"1": "TAG"}, **k}


def test_damage_counts_only_the_health_a_victim_had():
    rounds = [{"start": 100, "teams": {"a": "CT", "m": "CT", "b": "T"}}, {"start": 500, "teams": {"a": "CT", "m": "CT", "b": "T"}}]
    hurt = [(50, "a", "b", 30, 70), (110, "a", "b", 60, 40), (120, "a", "b", 110, 0), (130, "a", "m", 20, 80), (510, "a", "b", 100, 0)]
    assert major.damage_done(hurt, rounds) == [(110, "a", 60), (120, "a", 40), (510, "a", 100)]


def test_faceit_sides_finds_our_roster():
    us, them = {"roster": [{"game_player_id": "1"}]}, {"roster": [{"game_player_id": "9"}]}
    assert major.faceit_sides({"teams": {"faction1": them, "faction2": us}}, {"1"}) == (us, them)


def test_feed_boxes_follow_the_rows_on_screen():
    d = clip(kills=[kill(6400 + 2 * 64, "2", "3"), kill(6400 + 4 * 64, "1", "2")])
    boxes = major.feed_boxes(d, lambda k: 300 if k["attacker"] == "1" else 200)
    at = lambda t: next(((w, h) for a, b, w, h in boxes if a <= t < b), None)  # noqa: E731
    assert at(1) is None and at(3) == (200, 35) and at(6) == (300, 69)
    assert at(9) == (300, 35)       # the watched player's own kill stays longer
    assert at(13) is None


def test_src_time_inverts_out_time():
    segs = [(0.0, 2.0, 1.0), (2.0, 3.0, 0.5), (3.0, 7.0, 4.0)]
    assert [c.src_time(segs, t) for t in (1.0, 3.0, 4.5, 99.0)] == [1.0, 2.5, 5.0, 7.0]


def test_overlay_goes_over_the_finished_picture_and_the_native_feed_is_erased():
    g = c.build_filter([(0.0, 4.0, 1.0), (4.0, 8.0, 2.0)], fps=60, width=1920, height=1080, smooth=False, kills=[], impact=False, look=True,
                       fade=True, has_music=False, game_vol=1.0, music_vol=0.5, texts=[], hud={"idx": 1, "erase": [(1.0, 3.0, 400, 72)]})
    assert "delogo=x=1512:y=73:w=400:h=72:enable='between(t\\,1.000\\,3.000)',setpts" in g
    assert g.count("delogo") == 1                               # only in the part of the clip where the row is
    assert g.index("[1:v]null[hud]") > g.index("setpts")
    assert "[hud]overlay" in g and g.index("[hud]overlay") < g.index("fade=t=out")


def test_look_option():
    assert c.options({})["cine_hud"] == "regular"
    assert c.options({"cine_hud": "major"})["cine_hud"] == "major" and c.options({"cine_hud": "x"})["cine_hud"] == "regular"


def test_overlay_draws_without_a_radar_photo_or_faceit(tmp_path):
    o = major_draw.Overlay(clip(kills=[kill(6420, "", "2", weapon="world"), kill(6430, "1", "2")]), tmp_path)
    assert len(o.frame(1.0)) == 1920 * 1080 * 4
    assert o.erase()


def test_an_error_while_drawing_ends_ffmpeg_and_is_raised(tmp_path):
    ffmpeg = tmp_path / "ffmpeg.py"     # reads its input until it ends, like FFmpeg waiting for the next frame
    ffmpeg.write_text("import sys; sys.stdin.buffer.read()")

    def feed():
        yield b"x"
        raise ValueError("bad frame")
    with pytest.raises(ValueError, match="bad frame"):
        c.run_ffmpeg_with_progress(["env", sys.executable, str(ffmpeg)], 1.0, lambda f: None, feed=feed())
