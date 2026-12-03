"""The app's "Strat caller" tab: drop demos to (re)learn the squad, see what the bot knows, start and stop it."""
from __future__ import annotations

import atexit
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import tomllib
import uuid
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile

from backend.config import ROOT

from . import db, join, profile
from .db import OUT_DIR, PLAYBOOK_PATH, PLAYERS_JSON, PROFILE_PATH, SQUAD_PATH, _load
from .faceit import find_demo
from .gsi import PORT

router = APIRouter(prefix="/api/bot")
DEMOS = OUT_DIR / "demos"          # demos dropped in the tab, kept under their FACEIT names (the match id)
SECRETS = OUT_DIR / "secrets.toml"
LOG = OUT_DIR / "bot.log"
_job = {"state": "idle", "log": []}
_job_lock = threading.Lock()
_bot: dict = {"proc": None}


def _secrets() -> dict:
    try:
        return tomllib.loads(SECRETS.read_text(encoding="utf-8")) if SECRETS.exists() else {}
    except tomllib.TOMLDecodeError:
        return {}


def _folders() -> list[Path]:
    return [DEMOS] + [Path(f) for f in _secrets().get("demo_folders", [])]


def _running() -> bool:
    p = _bot["proc"]
    return p is not None and p.poll() is None


def _port_busy() -> bool:
    """Something already listens on the GSI port: a bot started from strat_caller.bat, or left over from a crash."""
    with socket.socket() as s:
        try:
            s.bind(("127.0.0.1", PORT))
            return False
        except OSError:
            return True


@router.get("")
def status():
    prof = _load(PROFILE_PATH, {}) or {}
    sec = _secrets()
    conn = db.connect()
    try:
        strats = [r for r in join.strat_table(conn) if r["w"] + r["l"]][:15]
        calls = conn.execute("SELECT count(*) FROM calls").fetchone()[0]
    finally:
        conn.close()
    log = LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-20:] if LOG.exists() else []
    return {
        "running": _running(),
        "elsewhere": not _running() and _port_busy(),
        "ready": {"token": bool(sec.get("discord_bot_token")), "faceit": bool(sec.get("faceit_api_key")),
                  "discord_ids": sum(bool(v) for v in (sec.get("discord_ids") or {}).values())},
        "job": dict(_job, log=_job["log"][-8:]),
        "demos": len(profile.demo_files(*_folders())),
        "profile": {"demos": prof.get("demos", 0), "rounds": prof.get("rounds", 0),
                    "players": prof.get("players", {}), "maps": prof.get("maps", {})},
        "strats": strats, "calls": calls, "log": log,
    }


@router.post("/demos")
async def upload(file: UploadFile = File(...)):
    name = Path(file.filename or "").name
    if not name.endswith(profile.DEMO_EXT):
        raise HTTPException(400, f"{name or 'file'}: not a .dem / .dem.zst file")
    DEMOS.mkdir(parents=True, exist_ok=True)
    tmp = DEMOS / f".upload_{uuid.uuid4().hex}"
    with open(tmp, "wb") as out:
        while chunk := await file.read(1 << 20):
            out.write(chunk)
    tmp.replace(DEMOS / name)
    return {"saved": name}


def add_demo(src: Path, name: str) -> bool:
    """A demo dropped in the Matches tab: the bot learns from it too, so nobody drops it twice. It is hard-linked
    under its FACEIT name (the match id pairs it with the bot's calls), copied when the disk can't link."""
    name = Path(name).name
    if not name.endswith(profile.DEMO_EXT) or not src.is_file() or (DEMOS / name).exists():
        return False
    DEMOS.mkdir(parents=True, exist_ok=True)
    tmp = DEMOS / f".link_{uuid.uuid4().hex}"
    try:
        os.link(src, tmp)
    except OSError:
        shutil.copyfile(src, tmp)
    tmp.replace(DEMOS / name)
    learn()
    return True


def _learn_until_idle() -> None:
    """Learn; a demo that arrived meanwhile (learn() while running) gets one more run."""
    while True:
        _learn()
        with _job_lock:
            if not _job.pop("again", False):
                return
            _job.update(state="running", log=[])


def _learn() -> None:
    def say(line: str) -> None:
        _job["log"].append(line)

    try:
        squad = _load(SQUAD_PATH, {}).get("members", [])
        if not squad:
            raise RuntimeError("no squad yet: add your teammates in the Squad tab first")
        files = profile.demo_files(*_folders())
        if not files:
            raise RuntimeError("no demos yet: drop some here")
        prof = profile.build(files, squad, say)
        profile.save(prof)
        conn = db.connect()
        try:
            db.seed_strats(conn, json.loads(PLAYBOOK_PATH.read_text(encoding="utf-8")))
            db.seed_players(conn, _load(SQUAD_PATH, {}), _load(PLAYERS_JSON, {}), prof)
            pending = [r[0] for r in conn.execute(
                "SELECT DISTINCT faceit_match_id FROM calls WHERE outcome IS NULL AND faceit_match_id IS NOT NULL")]
            sids = {str(m["steamid"]) for m in squad}
            for mid in pending:                          # demos of matches the bot called but had not joined yet
                demo = find_demo(mid, _folders())
                if demo:
                    n = join.join_parsed(conn, mid, demo, profile.extract_file(demo, sids))
                    say(f"{mid}: {n} calls paired with the demo")
        finally:
            conn.close()
        say(f"learned from {prof['demos']} demos, {prof['rounds']} rounds")
        _job["state"] = "done"
    except Exception as e:  # noqa: BLE001 - shown in the tab
        say(f"failed: {e}")
        _job["state"] = "error"


@router.post("/learn")
def learn():
    with _job_lock:
        if _job["state"] == "running":
            _job["again"] = True
            return {"state": "running"}
        _job.update(state="running", log=[])
    threading.Thread(target=_learn_until_idle, daemon=True).start()
    return {"state": "running"}


@router.post("/start")
def start():
    if _running():
        return {"running": True}
    if _port_busy():
        raise HTTPException(409, f"port {PORT} is taken: the bot already runs from strat_caller.bat, or another program uses it")
    if not _secrets().get("discord_bot_token"):
        raise HTTPException(400, f"no discord_bot_token in {SECRETS}")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    log = open(LOG, "w", encoding="utf-8")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    _bot["proc"] = subprocess.Popen([sys.executable, "-u", "-m", "strat_caller"], cwd=str(ROOT), stdout=log,
                                    stderr=subprocess.STDOUT, creationflags=flags,
                                    env={**os.environ, "PYTHONUTF8": "1"})   # Hebrew in logs, not the ANSI code page
    log.close()                                        # the child keeps its own handle
    return {"running": True}


@router.post("/stop")
def stop():
    p = _bot["proc"]
    if p is not None and p.poll() is None:
        p.terminate()
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            p.kill()
    return {"running": False}


atexit.register(stop)                                  # the bot never outlives the app
