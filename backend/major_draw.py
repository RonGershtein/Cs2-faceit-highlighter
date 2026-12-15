"""Draws the "Major" look (major.py has its data): scoreboard, radar, player boxes, the featured player's photo and a
kill feed, as 1920x1080 RGBA frames that FFmpeg lays over the finished picture (cinematic.make_cinematic)."""
from __future__ import annotations

import functools
import hashlib
import io
import math
import threading
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageStat

from . import major
from .config import DATA_DIR, RADARS_DIR, ROOT, load as load_config
from .maps import MAP_DATA

ASSETS = ROOT / "assets" / "major"
WIDTH, HEIGHT, FPS = 1920, 1080, 30
CT, T = (45, 156, 232), (236, 98, 38)
SIDE = {"CT": CT, "T": T}
RED, GREY, LIGHT, WHITE = (214, 32, 44), (150, 155, 165), (200, 203, 210), (245, 246, 248)
WINE = (115, 13, 23)
BOX_W, BOX_H = 188, 92
RADAR_W, RADAR_H = 350, 356
ROUND_SECONDS, BOMB_SECONDS = 115, 40
RGBA = tuple[int, int, int, int]

# the demo's weapon names (inventories use the long ones, kills the short ones) -> icon file
ICONS = {"AK-47": "ak47", "AUG": "aug", "AWP": "awp", "PP-Bizon": "bizon", "C4 Explosive": "bomb", "CZ75-Auto": "cz75a", "Desert Eagle": "deagle",
         "Decoy Grenade": "decoy", "Dual Berettas": "dual-elite", "FAMAS": "famas", "Five-SeveN": "five-seven", "Flashbang": "flashbang",
         "Galil AR": "galilar", "Glock-18": "glock", "High Explosive Grenade": "he-grenade", "Incendiary Grenade": "incendiary-grenade",
         "M249": "m249", "M4A1-S": "m4a1", "M4A4": "m4a4", "MAC-10": "mac10", "MAG-7": "mag7", "Molotov": "molotov", "MP5-SD": "mp5sd",
         "MP7": "mp7", "MP9": "mp9", "Negev": "negev", "Nova": "nova", "P2000": "p2000", "P250": "p250", "P90": "p90", "R8 Revolver": "revolver",
         "Sawed-Off": "sawed-off", "SCAR-20": "scar20", "SG 553": "sg553", "Smoke Grenade": "smoke-grenade", "SSG 08": "ssg08",
         "Tec-9": "tec9", "UMP-45": "ump45", "USP-S": "usps", "XM1014": "xm1014", "Zeus x27": "zeus", "G3SG1": "g3sg1",
         "m4a1": "m4a4", "m4a1_silencer": "m4a1", "m4a1_silencer_off": "m4a1", "usp_silencer": "usps", "usp_silencer_off": "usps",
         "hkp2000": "p2000", "fiveseven": "five-seven", "elite": "dual-elite", "sawedoff": "sawed-off", "sg556": "sg553", "taser": "zeus",
         "hegrenade": "he-grenade", "inferno": "molotov", "incgrenade": "incendiary-grenade", "smokegrenade": "smoke-grenade",
         "planted_c4": "bomb", "c4": "bomb"}


def weapon_icon(name: str) -> str:
    f = ICONS.get(name, name)
    return f if (ASSETS / "icons" / f"{f}.png").is_file() else "knife"


# ---- small pieces, drawn once ---------------------------------------------------------------------------------

@functools.lru_cache(None)
def font(size: int, weight: str = "Bold") -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(ASSETS / f"Blinker-{weight}.ttf"), size)


@functools.lru_cache(None)
def _fallback(size: int) -> ImageFont.FreeTypeFont | None:
    """The system font, for names Blinker cannot write (Cyrillic, Hebrew, ...)."""
    from .cinematic import find_font
    f = find_font()
    return ImageFont.truetype(str(f), round(size * 0.85)) if f else None


@functools.lru_cache(None)
def _has_glyph(ch: str) -> bool:
    return ch.isspace() or bytes(font(32).getmask(ch)) != bytes(font(32).getmask("￿"))


def font_for(s: str, size: int, weight: str = "Bold") -> ImageFont.FreeTypeFont:
    return font(size, weight) if all(_has_glyph(c) for c in s) else _fallback(size) or font(size, weight)


def text(im: Image.Image, xy: tuple[float, float], s: str, size: int, col=WHITE, weight: str = "Bold", anchor: str = "la") -> None:
    ImageDraw.Draw(im).text(xy, s, font=font_for(s, size, weight), fill=(*col, 255), anchor=anchor)


def text_w(s: str, size: int, weight: str = "Bold") -> float:
    return font_for(s, size, weight).getlength(s)


def fit(s: str, size: int, width: float, weight: str = "Bold", least: int = 13) -> tuple[str, int]:
    """(text, size) that fits in width: smaller letters first, then a shortened text."""
    while size > least and text_w(s, size, weight) > width:
        size -= 1
    if text_w(s, size, weight) > width:
        while s and text_w(s + "…", size, weight) > width:
            s = s[:-1]
        s += "…"
    return s, size


def put(im: Image.Image, ic: Image.Image, x: float, y: float, ax: float = 0.0, ay: float = 0.5) -> None:
    im.alpha_composite(ic, (max(0, round(x - ic.width * ax)), max(0, round(y - ic.height * ay))))


@functools.lru_cache(None)
def icon(name: str, w: int, h: int, col=WHITE) -> Image.Image:
    im = Image.open(ASSETS / "icons" / f"{name}.png").convert("RGBA")
    k = min(w / im.width, h / im.height)
    a = im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.LANCZOS).getchannel("A")
    out = Image.new("RGBA", a.size, (*col, 0))
    out.putalpha(a)
    return out


@functools.lru_cache(None)
def skull(h: int, col=WHITE) -> Image.Image:
    im = Image.new("RGBA", (h * 4, h * 4))
    q, u = ImageDraw.Draw(im), h / 4
    q.ellipse([1.5 * u, .5 * u, 14.5 * u, 11.5 * u], fill=(*col, 255))
    q.rounded_rectangle([4.2 * u, 9 * u, 11.8 * u, 15.2 * u], u, fill=(*col, 255))
    for x in (5.2, 10.8):
        q.ellipse([(x - 1.9) * u, 5 * u, (x + 1.9) * u, 8.8 * u], fill=(0, 0, 0, 0))
    q.polygon([(8 * u, 8.8 * u), (7 * u, 10.8 * u), (9 * u, 10.8 * u)], fill=(0, 0, 0, 0))
    return im.resize((h, h), Image.LANCZOS)


@functools.lru_cache(None)
def crosshair(h: int, col=WHITE) -> Image.Image:
    n = h * 4
    im = Image.new("RGBA", (n, n))
    q = ImageDraw.Draw(im)
    q.ellipse([n * .14, n * .14, n * .86, n * .86], outline=(*col, 255), width=max(3, n // 11))
    for a, b, c, e in ((.5, 0, .5, .34), (.5, .66, .5, 1), (0, .5, .34, .5), (.66, .5, 1, .5)):
        q.line([a * n, b * n, c * n, e * n], fill=(*col, 255), width=max(3, n // 11))
    return im.resize((h, h), Image.LANCZOS)


@functools.lru_cache(None)
def shield(h: int, helmet: bool) -> Image.Image:
    n = h * 4
    im = Image.new("RGBA", (n, n))
    q = ImageDraw.Draw(im)
    q.polygon([(n * .1, n * .1), (n * .5, 0), (n * .9, n * .1), (n * .88, n * .6), (n * .5, n), (n * .12, n * .6)], outline=(*WHITE, 255), width=n // 9)
    if helmet:
        q.pieslice([n * .27, n * .24, n * .73, n * .8], 180, 360, fill=(*WHITE, 255))
        q.rectangle([n * .27, n * .5, n * .52, n * .64], fill=(*WHITE, 255))
    return im.resize((h, h), Image.LANCZOS)


def _rounded(w: int, h: int, r: int, fill: int = 255) -> Image.Image:
    m = Image.new("L", (w * 4, h * 4))
    ImageDraw.Draw(m).rounded_rectangle([0, 0, w * 4 - 1, h * 4 - 1], r * 4, fill=fill)
    return m.resize((w, h), Image.LANCZOS)


@functools.lru_cache(512)
def panel(w: int, h: int, r: int = 7, alpha: int = 236, left=None, right=None, top=(27, 28, 33), bottom=(7, 7, 9), border=(52, 54, 60)) -> Image.Image:
    """Dark glass: a vertical gradient, the teams' colours glowing in from the sides, a thin border."""
    grad = Image.new("RGBA", (1, h))
    for y in range(h):
        k = y / max(1, h - 1)
        grad.putpixel((0, y), (*(round(a + (b - a) * k) for a, b in zip(top, bottom)), 255))
    im = grad.resize((w, h))
    for col, flip in ((left, False), (right, True)):
        if col:
            glow, n = Image.new("L", (w, 1)), max(1, int(w * .2))
            for x in range(n):
                glow.putpixel((w - 1 - x if flip else x, 0), round(150 * (1 - x / n) ** 1.6))
            im.paste(Image.new("RGBA", (w, h), (*col, 255)), (0, 0), glow.resize((w, h)))
    im.putalpha(_rounded(w, h, r, alpha))
    line = Image.new("RGBA", (w * 4, h * 4))
    ImageDraw.Draw(line).rounded_rectangle([2, 2, w * 4 - 3, h * 4 - 3], r * 4, outline=(*border, 255), width=5)
    im.alpha_composite(line.resize((w, h), Image.LANCZOS))
    return im


@functools.lru_cache(None)
def dot(num: int, col, big: bool, yaw: int) -> Image.Image:
    """A player on the radar: his number, pointing where he looks."""
    n = 34 if big else 28
    im = Image.new("RGBA", (n * 8, n * 8))
    q, c, a = ImageDraw.Draw(im), n * 4, math.radians(-yaw)
    r = c * .68
    q.polygon([(c + math.cos(a + k) * (c if k == 0 else r), c + math.sin(a + k) * (c if k == 0 else r)) for k in (0, .75, -.75)], fill=(255, 255, 255, 255))
    q.ellipse([c - r, c - r, c + r, c + r], fill=(*col, 255), outline=(255, 255, 255, 255), width=16 if big else 7)
    im = im.resize((n, n), Image.LANCZOS)
    text(im, (n / 2, n / 2), str(num), 17 if big else 15, anchor="mm")
    return im


def _badge(im: Image.Image, cx: float, cy: float, bomb: bool, size: int, ring) -> None:
    q = Image.new("RGBA", (size * 4, size * 4))
    ImageDraw.Draw(q).ellipse([2, 2, size * 4 - 3, size * 4 - 3], fill=(18, 19, 23, 255), outline=(*ring, 255), width=5)
    put(im, q.resize((size, size), Image.LANCZOS), cx, cy, .5)
    put(im, icon("bomb" if bomb else "defuser", size - 12, size - 11, (255, 205, 60) if bomb else (120, 200, 255)), cx, cy, .5)


def _health_bar(w: int, h: int, hp: int, col, flip: bool) -> Image.Image:
    bar, fill = Image.new("RGBA", (w, h), (16, 17, 20, 255)), max(1, round(w * hp / 100))
    g = Image.new("RGBA", (fill, h))
    q = ImageDraw.Draw(g)
    for y in range(h):
        q.line([0, y, fill, y], fill=(*(min(255, round(v * (1.06 - .38 * y / h))) for v in (col if hp > 20 else RED)), 255))
    bar.paste(g, (w - fill if flip else 0, 0))
    return bar


@functools.lru_cache(2048)
def player_box(name: str, side: str, flip: bool, focus: bool, hp: int, armor: bool, helmet: bool, money: int, nades: tuple, gun: str,
               kills: int, deaths: int, round_kills: int, adr: int, kit: bool, bomb: bool) -> Image.Image:
    """One player's box; flip mirrors it for the right side of the screen. Grey with his ADR once he is dead."""
    col = SIDE[side]
    im = Image.new("RGBA", (BOX_W + 70, BOX_H + 14))
    ox, oy = (40 if flip else 30), 10

    def at(x: float, w: float = 0) -> float:
        return ox + (BOX_W - x - w if flip else x)
    near, far = ("r", "l") if flip else ("l", "r")
    if hp <= 0:
        im.alpha_composite(panel(BOX_W, BOX_H, 5, 165, top=(46, 47, 52), bottom=(22, 22, 25), border=(60, 60, 66)), (ox, oy))
        s, size = fit(name, 19, 104)
        text(im, (at(11), oy + 20), s, size, GREY, anchor=near + "m")
        text(im, (at(BOX_W - 10), oy + 20), f"{kills} / {deaths}", 16, GREY, anchor=far + "m")
        text(im, (at(11), oy + 45), f"${money}", 14, GREY, "SemiBold", near + "m")
        text(im, (at(11), oy + 75), f"ADR {adr}", 18, (205, 208, 214), anchor=near + "m")
        if round_kills:
            put(im, crosshair(15, col), at(BOX_W - 32 - (0 if not flip else 0), 15), oy + 75)
            text(im, (at(BOX_W - 10), oy + 75), str(round_kills), 19, anchor=far + "m")
        return im
    im.alpha_composite(panel(BOX_W, BOX_H, 5, 240, left=col if focus and not flip else None, right=col if focus and flip else None,
                             top=tuple(round(v * .62) for v in col) if focus else (27, 28, 33), bottom=(12, 12, 15),
                             border=col if focus else (44, 46, 52)), (ox, oy))
    s, size = fit(name, 22, 86)
    text(im, (at(11), oy + 19), s, size, anchor=near + "m")
    x0 = ox + 10 if flip else ox + BOX_W - 84
    put(im, crosshair(13), x0, oy + 19)
    text(im, (x0 + 16, oy + 19), str(kills), 18, anchor="lm")
    put(im, skull(14), x0 + 39, oy + 19)
    text(im, (x0 + 56, oy + 19), str(deaths), 18, anchor="lm")
    text(im, (at(11), oy + 45), f"${money}", 15, (190, 226, 170), "SemiBold", near + "m")
    for i in range(4):
        x = at(BOX_W - 16 - i * 17)
        if i < len(nades):
            put(im, icon(weapon_icon(nades[i]), 15, 18), x, oy + 45, .5)
        else:
            ImageDraw.Draw(im).ellipse([x - 1.5, oy + 43, x + 1.5, oy + 46], fill=(*GREY, 160))
    bar = _health_bar(BOX_W - 4, BOX_H - 60, hp, col, flip)
    im.paste(bar, (ox + 2, oy + 58))
    mid = oy + 58 + bar.height / 2
    text(im, (at(11), mid), str(hp), 25, anchor=near + "m")
    if armor:
        put(im, shield(19, helmet), at(52, 19), mid)
    put(im, icon(weapon_icon(gun), 72, 22), ox + 12 if flip else ox + BOX_W - 12, mid, 0 if flip else 1)
    if round_kills:
        x = ox - 29 if flip else ox + BOX_W
        im.alpha_composite(panel(29, 50, 4, 240, top=(16, 16, 19)), (x, oy + BOX_H - 52))
        put(im, crosshair(15, col), x + 14.5, oy + BOX_H - 38, .5)
        text(im, (x + 14.5, oy + BOX_H - 16), str(round_kills), 21, anchor="mm")
    if kit or bomb:
        _badge(im, ox - 8 if flip else ox + BOX_W + 8, oy + 8, bomb, 26, col)
    return im


@functools.lru_cache(1024)
def focus_box(name: str, side: str, hp: int, armor: bool, helmet: bool, ammo: int | None, nades: tuple, round_kills: int,
              kit: bool, bomb: bool) -> Image.Image:
    """The featured player's ammo, grenades and health, next to his photo."""
    col = SIDE[side]
    im = Image.new("RGBA", (140, 190))
    if round_kills:
        im.alpha_composite(panel(52, 34, 16, 238), (4, 0))
        put(im, crosshair(17, col), 14, 17)
        text(im, (44, 17), str(round_kills), 22, anchor="mm")
    if kit or bomb:
        _badge(im, 80, 17, bomb, 34, (52, 54, 60))
    im.alpha_composite(panel(130, 140, 6, 244, right=col), (2, 40))
    s, size = fit(name, 26, 112, "ExtraBold")
    text(im, (12, 63), s, size, weight="ExtraBold", anchor="lm")
    q = ImageDraw.Draw(im)
    if ammo is not None:
        for i in range(3):
            q.rounded_rectangle([13 + i * 7, 84, 16 + i * 7, 101], 1, fill=(*WHITE, 255))
        text(im, (38, 92), str(ammo), 26, anchor="lm")
    for i in range(4):
        x = 22 + i * 29
        if i < len(nades):
            put(im, icon(weapon_icon(nades[i]), 18, 22), x, 126, .5)
        else:
            q.ellipse([x - 2, 124, x + 2, 128], fill=(*GREY, 180))
    im.paste(_health_bar(126, 32, hp, col, False), (4, 146))
    if armor:
        put(im, shield(20, helmet), 14, 162)
    text(im, (42, 162), str(hp), 26, anchor="lm")
    return im


FEED_SIZE = 20


@functools.lru_cache(512)
def feed_row(killer: str, killer_side: str, helper: str, helper_side: str, flashed: bool, victim: str, victim_side: str, gun: str, marks: tuple) -> Image.Image:
    """One kill: attacker (+ assister), weapon, how, victim. A death without a killer has no attacker."""
    tint = {"CT": (84, 190, 255), "T": (246, 176, 60), "": LIGHT}
    parts: list[tuple[str, object]] = []
    if killer:
        parts.append(("text", (killer, tint[killer_side])))
        if helper:
            parts += [("text", ("+", LIGHT)), *([("icon", icon("flashbang", 18, 20))] if flashed else []), ("text", (helper, tint[helper_side]))]
    parts.append(("icon", icon(weapon_icon(gun), 74, 22)))
    parts += [("icon", icon(m, 26, 22)) for m in marks]
    parts.append(("text", (victim, tint[victim_side])))
    widths = [text_w(p[1][0], FEED_SIZE) if p[0] == "text" else p[1].width for p in parts]
    im = panel(round(sum(widths) + 8 * (len(parts) - 1) + 26), 34, 4, 232, top=(20, 21, 25), bottom=(9, 9, 11)).copy()
    x = 13.0
    for (kind, what), w in zip(parts, widths):
        if kind == "text":
            text(im, (x, 17), what[0], FEED_SIZE, what[1], anchor="lm")
        else:
            put(im, what, x, 17)
        x += w + 8
    return im


def _cover(path: Path | None) -> Image.Image | None:
    """A picture cut to a square around its middle."""
    if not path or not path.is_file():
        return None
    try:
        im = Image.open(io.BytesIO(path.read_bytes())).convert("RGBA")
    except OSError:
        return None
    n = min(im.size)
    x, y = (im.width - n) // 2, (im.height - n) // 2
    return im.crop((x, y, x + n, y + n))


def _slate(im: Image.Image) -> Image.Image:
    """The radar in the broadcast's blue-grey, every map about equally bright (Inferno's picture is much darker than Nuke's)."""
    g, a = im.convert("L"), im.getchannel("A")
    k = max(.7, min(2.4, 105 / max(1.0, ImageStat.Stat(g, a.point(lambda v: 255 * (v > 128))).mean[0])))
    g = g.point(lambda v: min(255, int(v * k + 12)))
    out = Image.merge("RGB", [g.point(lambda v, k=k: int(v * k)) for k in (.52, .68, .80)]).convert("RGBA")
    out.putalpha(a)
    return out


_edge_fade: Image.Image | None = None


def _radar_mask() -> Image.Image:
    global _edge_fade
    if _edge_fade is None:
        m = Image.new("L", (RADAR_W, RADAR_H), 255)
        for i in range(14):
            ImageDraw.Draw(m).rectangle([i, i, RADAR_W - 1 - i, RADAR_H - 1 - i], outline=round(255 * i / 14))
        _edge_fade = m
    return _edge_fade


# ---- the overlay of one clip ----------------------------------------------------------------------------------

class Overlay:
    """The overlay of one recorded clip. frame(seconds) must be asked in time order (the radar follows the player)."""

    def __init__(self, data: dict, videos_dir: Path):
        from . import cinematic as cine
        from . import record
        cfg = load_config()
        self.d = d = data
        self.team = str(cfg.get("major_team") or "").strip() or record.load_team()["team"] or "Squad"
        self.sponsor, self.event = str(cfg.get("major_sponsor") or ""), str(cfg.get("major_event") or "")
        f = d.get("faceit") or {}
        self.opponent = f.get("name") or d["opponent"] or "Opponents"
        self.last = f.get("last") or []
        self.avatar = videos_dir / f["avatar"] if f.get("avatar") else None
        tp = record.team_photo()
        self.team_photo = cine.PLAYERS_DIR / tp if tp else None
        cards = {p: cine.player_card({"player": p, "player_name": n}) for p, n in d["names"].items()}
        self.names = {p: c["name"] for p, c in cards.items()}
        self.photo = (cards.get(d["focus"]) or {}).get("photo")
        self.left_side, self.right_side = (d["sides"].get(next(iter(d[k]), ""), s) for k, s in (("ours", "CT"), ("theirs", "T")))
        self.first, self.n = d["first_tick"], len(next(iter(d["players"].values()), []))
        self._lock = threading.Lock()
        self._base: Image.Image | None = None
        self._cam: tuple[float, float] | None = None
        self._radar: dict | None = None

    def signature(self) -> str:
        """Changes when anything the overlay shows does (the cache key of a montage piece)."""
        pics = [(str(p), p.stat().st_mtime_ns) for p in (self.photo, self.team_photo, self.avatar) if p and p.is_file()]
        code = [Path(m).read_bytes() for m in (__file__, major.__file__)]
        blob = repr((pics, self.team, self.sponsor, self.event, self.opponent, self.last, sorted(self.names.items()), self.d["start"], self.d["v"]))
        return hashlib.sha1(b"".join(code) + blob.encode("utf-8")).hexdigest()[:20]

    # -- what is true at a tick --
    def _at(self, p: str, tick: float) -> list:
        return self.d["players"][p][max(0, min(self.n - 1, round((tick - self.first) / major.STEP)))]

    def _moving(self, p: str, tick: float) -> tuple[float, float, float, float]:
        """x, y, z and yaw between two samples, so the radar's dots glide."""
        f = max(0.0, min(self.n - 1.0, (tick - self.first) / major.STEP))
        i = min(self.n - 2, int(f)) if self.n > 1 else 0
        a, b, k = self.d["players"][p][i], self.d["players"][p][min(self.n - 1, i + 1)], f - i
        turn = (b[3] - a[3] + 180) % 360 - 180
        return a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k, a[2], a[3] + turn * k

    def _tally(self, p: str, tick: float) -> tuple[int, int, int]:
        """(kills, deaths, kills this round) so far."""
        ks = [k for k in self.d["kills"] if k["tick"] <= tick]
        mine = [k for k in ks if k["attacker"] == p and k["attacker_team"] != k["victim_team"]]
        return len(mine), sum(1 for k in ks if k["victim"] == p), sum(1 for k in mine if k["tick"] >= self.d["round_start"])

    def _adr(self, p: str, tick: float) -> int:
        return round(sum(n for t, a, n in self.d["damage"] if a == p and t <= tick) / max(1, self.d["round"]))

    # -- the parts --
    def _static(self) -> Image.Image:
        """Everything that does not move during the clip."""
        d, im = self.d, Image.new("RGBA", (WIDTH, HEIGHT))
        q = ImageDraw.Draw(im)
        from .cinematic import pretty_map
        im.alpha_composite(panel(362, 488, 8, 238, top=(20, 21, 25), bottom=(10, 10, 13)), (28, 22))
        maps = [*[(pretty_map(m["map"]), f"{m['ours']}-{m['theirs']}", m["ours"] > m["theirs"]) for m in self.last[-2:]], (pretty_map(d["map"]), "LIVE", None)]
        w = 362 / len(maps)
        for i, (name, score, won) in enumerate(maps):
            x = 28 + w * (i + .5)
            s, size = fit(name, 22, w - 14)
            text(im, (x, 42), s, size, anchor="mm")
            text(im, (x, 64), score, 18 if won is not None else 16, (255, 70, 70) if won is None else (110, 225, 120) if won else (225, 95, 90), anchor="mm")
            if i:
                q.line([28 + w * i, 34, 28 + w * i, 72], fill=(70, 72, 80, 255))
        q.line([30, 80, 388, 80], fill=(48, 50, 56, 255))
        first = self.event.split(" ")[0]
        s, size = fit(first, 46, 330, "Black")
        text(im, (209, 478), s, size, weight="Black", anchor="mm")
        # scoreboard: we are always on the left, in the colour of the side we play
        im.alpha_composite(panel(630, 108, 7, 242, left=SIDE[self.left_side], right=SIDE[self.right_side]), (645, 20))
        for pic, x, name in ((self.team_photo, 658, self.team), (self.avatar, 1206, self.opponent)):
            logo = _cover(pic)
            if logo:
                logo = logo.resize((56, 56), Image.LANCZOS)
                logo.putalpha(ImageChops.multiply(logo.getchannel("A"), _rounded(56, 56, 7)))
                im.alpha_composite(logo, (x, 46))
            else:
                text(im, (x + 28, 74), (name[:2] or "?").upper(), 36, weight="Black", anchor="mm")
        for name, x, anchor in ((self.team, 726, "lm"), (self.opponent, 1194, "rm")):
            s, size = fit(name, 30, 106, "ExtraBold", 17)
            text(im, (x, 66), s, size, weight="ExtraBold", anchor=anchor)
        for x in (734, 1186):
            q.ellipse([x - 6, 93, x + 6, 105], outline=(*WHITE, 255), width=2)
        for n, x, side in ((d["score"][0], 860, self.left_side), (d["score"][1], 1060, self.right_side)):
            text(im, (x, 74), str(n), 74 if n < 10 else 62, SIDE[side], "ExtraBold", "mm")
        if self.sponsor:
            im.alpha_composite(panel(242, 108, 7, 244, left=WINE, right=WINE), (1643, 20))
            s, size = fit(self.sponsor, 46, 214)
            text(im, (1764, 74), s, size, anchor="mm")
        # the player cam: his photo, its own blurred copy filling the wide frame
        x, y, w, h = 715, 846, 326, 190
        im.alpha_composite(panel(w, h + 40, 6, 248, left=WINE, right=WINE), (x, y))
        fw, fh, sz = w - 6, h - 4, 216
        photo = _cover(self.photo)
        if photo:
            flat = Image.new("RGBA", photo.size, (24, 25, 30, 255))
            flat.alpha_composite(photo)
            photo = flat.convert("RGB")
            bg = photo.resize((fw, fw), Image.LANCZOS).crop((0, 60, fw, 60 + fh)).filter(ImageFilter.GaussianBlur(16))
            bg = ImageEnhance.Brightness(bg).enhance(.62)
            mask = Image.new("L", (sz, 1), 255)
            for i in range(34):
                mask.putpixel((i, 0), i * 255 // 34)
                mask.putpixel((sz - 1 - i, 0), i * 255 // 34)
            bg.paste(photo.resize((sz, sz), Image.LANCZOS).crop((0, 4, sz, 4 + fh)), ((fw - sz) // 2, 0), mask.resize((sz, fh)))
            im.paste(bg, (x + 3, y + 3))
        else:
            name = self.names.get(d["focus"], "?")
            text(im, (x + w / 2, y + h / 2), name[:1].upper(), 120, SIDE[d["sides"].get(d["focus"], "CT")], "Black", "mm")
        words = self.event.split(" ")
        top, sub = " ".join(words[:2]), " ".join(words[2:])
        text(im, (x + w / 2, y + h + (12 if sub else 18)), top.upper(), 24, weight="Black", anchor="mm")
        text(im, (x + w / 2, y + h + 29), sub.upper(), 13, LIGHT, anchor="mm")
        for i in range(5):
            text(im, (14, 596 + i * 103), str(i + 1), 17, anchor="mm")
            text(im, (1906, 596 + i * 103), str((i + 6) % 10), 17, anchor="mm")
        return im

    def _radar_setup(self) -> dict:
        info, name = MAP_DATA.get(self.d["map"]), self.d["map"]
        files = {lvl: RADARS_DIR / f"{name}{'_lower' if lvl else ''}.png" for lvl in (0, 1)}
        if not info or not files[0].is_file():
            return {}
        pics = {lvl: Image.open(f).convert("RGBA") for lvl, f in files.items() if f.is_file()}
        box = pics[0].getchannel("A").getbbox() or (0, 0, 1024, 1024)
        zoom = max(.55, min(.85, 410 / max(1, min(box[2] - box[0], box[3] - box[1]))))
        n = round(pics[0].width * zoom)
        return {"zoom": zoom, "box": [v * zoom for v in box], "info": info, "pics": {lvl: _slate(p).resize((n, n), Image.LANCZOS) for lvl, p in pics.items()}}

    def _draw_radar(self, tick: float) -> Image.Image | None:
        if self._radar is None:
            self._radar = self._radar_setup()
        r, d = self._radar, self.d
        if not r:
            return None
        m, zoom, box = r["info"], r["zoom"], r["box"]

        def px(x: float, y: float) -> tuple[float, float]:
            return (x - m["pos_x"]) / m["scale"] * zoom, (m["pos_y"] - y) / m["scale"] * zoom
        follow = d["focus"] if d["focus"] in d["players"] else next(iter(d["players"]))
        fx, fy, fz, _ = self._moving(follow, tick)
        tx, ty = px(fx, fy)
        self._cam = (tx, ty) if self._cam is None else (self._cam[0] + (tx - self._cam[0]) * .05, self._cam[1] + (ty - self._cam[1]) * .05)
        ox, oy = (round(min(max(c - size / 2, lo - pad), max(lo - pad, hi + pad - size))) if hi - lo + 2 * pad > size else round((lo + hi - size) / 2)
                  for c, size, lo, hi, pad in ((self._cam[0], RADAR_W, box[0], box[2], 14), (self._cam[1], RADAR_H, box[1], box[3], 30)))
        pic = r["pics"][1 if 1 in r["pics"] and fz < m["threshold_z"] else 0]
        im = Image.new("RGBA", (RADAR_W, RADAR_H))
        im.alpha_composite(pic.crop((ox, oy, ox + RADAR_W, oy + RADAR_H)))
        over = Image.new("RGBA", im.size)
        q = ImageDraw.Draw(over)
        for kind, radius, col in (("smokes", 144, (205, 210, 216, 170)), ("fires", 120, (255, 110, 20, 150))):
            for s in d[kind]:
                if s["start"] <= tick <= s["end"]:
                    x, y = px(s["x"], s["y"])
                    k = radius / m["scale"] * zoom
                    q.ellipse([x - ox - k, y - oy - k, x - ox + k, y - oy + k], fill=col)
        for k in d["kills"]:
            if d["round_start"] <= k["tick"] <= tick and k["vpos"]:
                x, y = px(*k["vpos"][:2])
                for e in (1, -1):
                    q.line([x - ox - 5, y - oy - 5 * e, x - ox + 5, y - oy + 5 * e], fill=(*SIDE.get(k["victim_team"], GREY), 255), width=3)
        im.alpha_composite(over)
        if d["plant"] and d["plant"]["pos"] and d["plant"]["tick"] <= tick:
            x, y = px(*d["plant"]["pos"][:2])
            x, y = x - ox, y - oy
            if 14 < x < RADAR_W - 14 and 14 < y < RADAR_H - 14:
                if int((tick - d["plant"]["tick"]) / 32) % 2 == 0:
                    ImageDraw.Draw(im).ellipse([x - 13, y - 13, x + 13, y + 13], outline=(255, 60, 60, 255), width=3)
                put(im, icon("bomb", 16, 18, (255, 90, 80)), x, y, .5)
        for p in sorted(d["players"], key=lambda p: p == d["focus"]):
            if self._at(p, tick)[4] <= 0:
                continue
            wx, wy, _, yaw = self._moving(p, tick)
            num = d["ours"].index(p) + 1 if p in d["ours"] else (d["theirs"].index(p) + 6) % 10
            b = dot(num, SIDE[d["sides"][p]], p == d["focus"], round(yaw / 6) * 6 % 360)
            x, y = px(wx, wy)
            x, y = round(x - ox - b.width / 2), round(y - oy - b.height / 2)
            if 0 <= x < RADAR_W - b.width and 0 <= y < RADAR_H - b.height:
                im.alpha_composite(b, (x, y))
        im.putalpha(ImageChops.multiply(im.getchannel("A"), _radar_mask()))
        return im

    def _draw_clock(self, im: Image.Image, tick: float) -> None:
        d = self.d
        planted = bool(d["plant"]) and d["plant"]["tick"] <= tick
        tick = min(tick, d["round_end"])
        left = (d["plant"]["tick"] + BOMB_SECONDS * 64 if planted else d["freeze_end"] + ROUND_SECONDS * 64) - tick
        s = max(0, math.ceil(left / 64))
        if planted:
            put(im, icon("bomb", 24, 28, (255, 80, 70)), 904, 58, .5)
        text(im, (974 if planted else 960, 58), f"{s // 60:02d}:{s % 60:02d}", 36, (255, 96, 86) if planted else WHITE, anchor="mm")
        text(im, (960, 92), f"Round {d['round']}", 20, LIGHT, "SemiBold", "mm")

    def _row(self, k: dict) -> Image.Image:
        marks = tuple(m for m, on in (("blind", k["attackerblind"]), ("airborne-kill", k["attackerinair"]), ("noscope", k["noscope"]),
                                      ("through-smoke-kill", k["thrusmoke"]), ("penetrate", k["penetrated"]), ("headshot", k["headshot"])) if on)
        name = lambda p: fit(self.names.get(p, ""), FEED_SIZE, 170, least=FEED_SIZE)[0] if p else ""  # noqa: E731
        alone = not k["attacker"] or k["attacker"] == k["victim"]
        return feed_row("" if alone else name(k["attacker"]), k["attacker_team"] or "", "" if alone else name(k["assister"]),
                        self.d["sides"].get(k["assister"], ""), bool(k["assistedflash"]), name(k["victim"]), k["victim_team"] or "", k["weapon"] or "", marks)

    def erase(self) -> list[tuple[float, float, int, int]]:
        """The corner boxes of the recording that hold CS2's own kill feed (major.feed_boxes). CS2 writes the in-game names
        with their clan tags, at about our size."""
        tags = self.d.get("clans") or {}
        wide = lambda p: text_w((f"[{tags[p]}] " if tags.get(p) else "") + self.d["names"].get(p, ""), FEED_SIZE) if p else 0.0  # noqa: E731
        return major.feed_boxes(self.d, lambda k: round(wide(k["attacker"]) + wide(k["assister"]) + wide(k["victim"])
                                                       + 85 + 34 * sum(bool(k[m]) for m in ("headshot", "thrusmoke", "penetrated", "noscope", "attackerblind",
                                                                                           "attackerinair", "assistedflash"))))

    def frame(self, seconds: float) -> bytes:
        """The overlay at a moment of the recording, as raw RGBA."""
        d = self.d
        tick = d["start"] + seconds * 64
        if self._base is None:
            self._base = self._static()
        im = self._base.copy()
        radar = self._draw_radar(tick)
        if radar:
            im.alpha_composite(radar, (34, 84))
        self._draw_clock(im, tick)
        for group, flip in ((d["ours"], False), (d["theirs"], True)):
            for i, p in enumerate(group):
                s, (k, dead, rk) = self._at(p, tick), self._tally(p, tick)
                box = player_box(self.names[p], d["sides"][p], flip, p == d["focus"], s[4], s[5] > 0, s[6], s[9], tuple(s[12]), s[13], k, dead, rk,
                                 self._adr(p, tick) if s[4] <= 0 else 0, s[7], s[8])
                im.alpha_composite(box, (WIDTH - box.width if flip else 0, 540 + i * 103))
        if d["focus"] in d["players"]:
            p = d["focus"]
            s = self._at(p, tick)
            gun = s[10] == s[13] and bool(s[10])
            im.alpha_composite(focus_box(self.names[p], d["sides"][p], s[4], s[5] > 0, s[6], s[11] if gun else None, tuple(s[12]),
                                         self._tally(p, tick)[2], s[7], s[8]), (1043, 852))
        y = 140 if self.sponsor else 22
        for k in major.feed_rows(d, tick)[-7:]:
            row = self._row(k)
            im.alpha_composite(row, (1885 - row.width, y))
            y += 39
        return im.tobytes()
