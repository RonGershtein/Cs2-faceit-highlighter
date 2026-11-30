"""FACEIT Data API: the match a player just played, and where its demo landed.

The API's demo links need the separate Downloads API, which this key does not have, so the demo is picked up from
the folders where demos are saved anyway (the app's watch folder) by its match id in the file name.
"""
from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path

API = "https://open.faceit.com/data/v4"
MIN_POLL_S = 10          # FACEIT rate limit: never poll faster


class Faceit:
    def __init__(self, key: str):
        self.key = key
        self._last = 0.0

    def _get(self, path: str) -> dict:
        wait = MIN_POLL_S - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()
        req = urllib.request.Request(API + path, headers={"Authorization": f"Bearer {self.key}"})
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.load(r)

    def latest_match(self, faceit_id: str) -> dict | None:
        """{"match_id", "map", "status", "started_at", "rosters": {faction: [steam64, ...]}} of the newest match."""
        items = self._get(f"/players/{faceit_id}/history?game=cs2&limit=1").get("items") or []
        if not items:
            return None
        m = self._get(f"/matches/{items[0]['match_id']}")
        pick = ((m.get("voting") or {}).get("map") or {}).get("pick") or [""]
        return {"match_id": m["match_id"], "map": pick[0], "status": m.get("status"),
                "started_at": m.get("started_at"),
                "rosters": {f: [p.get("game_player_id") for p in t.get("roster", [])]
                            for f, t in (m.get("teams") or {}).items()}}


def find_demo(match_id: str, folders: list[Path]) -> Path | None:
    for d in folders:
        if d and d.is_dir():
            hits = sorted(d.glob(f"{match_id}*.dem*"))
            if hits:
                return hits[0]
    return None
