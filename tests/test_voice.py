from pathlib import Path

import pytest

from backend import cinematic as c
from backend import voice


@pytest.fixture
def vdir(tmp_path, monkeypatch):
    monkeypatch.setattr(voice, "VOICE_DIR", tmp_path)
    return tmp_path


def put(vdir, slot, sub, name):
    d = vdir / slot / sub if sub else vdir / slot
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_bytes(b"x")


def test_pick_prefers_matching_subfolder_then_generic(vdir):
    put(vdir, "final", "", "generic.mp3")
    put(vdir, "final", "clutch", "clutch.mp3")
    assert voice.pick("final", ["ace", "clutch"]).name == "clutch.mp3"   # ace folder empty -> clutch
    assert voice.pick("final", ["ace"]).name == "generic.mp3"
    assert voice.pick("final").name == "generic.mp3"
    assert voice.pick("start") is None


def test_listing_names_are_slot_relative(vdir):
    put(vdir, "kill", "", "a.mp3")
    put(vdir, "kill", "3", "b.wav")
    put(vdir, "kill", "", "notes.txt")
    assert voice.listing()["slots"]["kill"] == ["a.mp3", "3/b.wav"]


def test_split_name_and_subfolder_validation():
    assert voice.split_name("ace/x.mp3") == ("ace", "x.mp3")
    assert voice.split_name("x.mp3") == ("", "x.mp3")
    for bad in ("../x.mp3", "a/b/c.mp3", "", "ace/../x.mp3"):
        with pytest.raises(ValueError):
            voice.split_name(bad)
    with pytest.raises(ValueError):
        voice.slot_dir("final", "Bad Name")


def test_voice_prefs_follow_the_highlight():
    assert c.voice_prefs({"type": "clutch", "n": 3}) == ["clutch"]
    assert c.voice_prefs({"type": "multikill", "n": 5}) == ["ace", "multikill"]
    assert c.voice_prefs({"type": "multikill", "n": 3}) == ["multikill"]
    assert c.voice_prefs({"type": "kill"}) == []
    assert c.voice_prefs(None) == []


def test_plan_voices_uses_type_and_kill_number(vdir):
    put(vdir, "start", "ace", "s.mp3")
    put(vdir, "kill", "", "k.mp3")
    put(vdir, "kill", "2", "k2.mp3")
    put(vdir, "final", "ace", "f.mp3")
    segs = [(0.0, 20.0, 1.0)]
    out = c.plan_voices(segs, [2.0, 5.0, 9.0, 14.0], 20.0, {"type": "ace", "n": 5})
    names = [p.name for p, _ in out]
    assert names == ["s.mp3", "k.mp3", "k2.mp3", "k.mp3", "f.mp3"]   # 1st kill generic, 2nd kill its folder, 3rd generic
    assert [round(t, 2) for _, t in out] == [0.3, 2.15, 5.15, 9.15, 14.4]


def test_pick_respects_pins(vdir):
    put(vdir, "final", "", "a.mp3")
    put(vdir, "final", "", "b.mp3")
    put(vdir, "final", "clutch", "c.mp3")
    assert voice.pick("final", ["clutch"], pinned=["a.mp3"]).name == "a.mp3"          # pinned beats the type folder
    assert voice.pick("final", ["clutch"], pinned=["a.mp3", "clutch/c.mp3"]).name == "c.mp3"
    assert voice.pick("final", [], pinned=["missing.mp3"]) is None
    assert voice.parse_pins('{"final": ["a.mp3"], "bogus": 1}') == {"start": [], "kill": [], "final": ["a.mp3"]}
    assert voice.parse_pins("not json") == {"start": [], "kill": [], "final": []}
    assert voice.parse_pins({"kill": ["2/x.mp3", 5]}) == {"start": [], "kill": ["2/x.mp3"], "final": []}


def test_fit_moment_lands_the_scream_on_the_final_kill():
    m = {"path": "m.mp3", "dur": 12.0, "peak": 8.0, "starts": [0.0, 3.0, 6.5], "ends": [2.8, 6.3, 10.0, 12.0]}
    f = voice.fit_moment(m, 0.0, 14.0, kill=10.0)          # room for all of it
    assert (f["at"], f["off"], f["len"]) == (2.0, 0.0, 12.0)
    f = voice.fit_moment(m, 0.0, 14.0, kill=6.0)           # would start before the play: front trimmed at a sentence
    assert f["off"] == 3.0 and f["at"] == 1.0 and f["at"] + m["peak"] - f["off"] == 6.0
    f = voice.fit_moment(m, 0.0, 7.0, kill=6.0)            # tail runs past the play (+1.5 s slack): cut at a sentence end
    assert f["off"] + f["len"] == 10.0
    assert voice.fit_moment(m, 0.0, 14.0, kill=0.5) is None   # the scream's sentence itself would be cut


def test_pick_moment_prefers_the_least_trimmed_and_unused(vdir):
    a = {"path": "a", "dur": 6.0, "peak": 4.0, "starts": [0.0], "ends": [6.0]}
    b = {"path": "b", "dur": 20.0, "peak": 4.0, "starts": [0.0], "ends": [6.0, 20.0]}
    assert voice.pick_moment([a, b], 0.0, 8.0, kill=5.0)["path"] == "a"
    assert voice.pick_moment([a, b], 0.0, 8.0, kill=5.0, used={"a"})["path"] == "b"
    (vdir / "broadcast").mkdir()
    (vdir / "broadcast" / "x.mp3").write_bytes(b"x")
    (vdir / "broadcast" / "x.json").write_text('{"dur": 10, "peak": 7, "starts": [0], "ends": [10]}')
    (vdir / "broadcast" / "y.json").write_text('{"dur": 10, "peak": 7}')     # no audio: skipped
    assert [m["path"].name for m in voice.broadcast_moments()] == ["x.mp3"]
