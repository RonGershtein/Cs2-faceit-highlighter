# CS2 FACEIT Highlighter

Created by **[Ron Gershtein](https://github.com/RonGershtein)**.

Drop a FACEIT (or Valve MM) CS2 demo into a local web app and get:

- a **2D top-down replay** in the browser (players, view cones, HP, smokes, molotovs, grenades, bomb, kill lines)
- **automatic highlights**: multi-kills, aces, clutches, ninja defuses, knife kills, with a "mine" filter
- per-match **stats** (K/D/A, ADR, HS%, KAST, rating) and a library of all your matches
- **Open in CS2** at any highlight, or watch the whole demo in the game
- **MP4 recording** of selected highlights (CS2 + HLAE + FFmpeg, first-person, with game audio), a **long video** from any clips you pick,
  and a **cinematic** version: slow motion on the kills, dead time fast-forwarded (long waits warped through and cut), your own music
  started at its drop, zoom punch and flash on kills, title card ("TRIPLE KILL", "ACE", "1v3 CLUTCH"), kill counter, caster voice lines
  and a **player card** with your friend's photo
- **Squad montages**: pick any matches and get your squad's 3K+ plays in one cinematic video with one song, recorded in a single CS2
  session; and a **monthly / yearly recap** of everything you recorded
- a **strat caller**: a Discord bot that learns how your squad plays from your demos, then calls the buy and a strat
  by voice in every freezetime ("Force buy. Default. Two long, one mid, one cat, one tunnels")

Everything runs on your PC. Nothing is uploaded anywhere.

![library: your latest montage, stats and matches](docs/library.png)
![squad montage of several matches](docs/squad-montage.png)
![a cinematic clip with the player card](docs/cinematic-frame.png)
![viewer](docs/viewer.png)
![cinematic options](docs/cinematic-options.png)

## Requirements

| | |
|---|---|
| OS | Windows 10/11 for the full feature set (CS2 launching and recording). The replay viewer and highlights also work on Linux/macOS. |
| Python | nothing to install: the app downloads [uv](https://docs.astral.sh/uv/), which brings its own Python 3.12 into the app folder (`tools\python`) |
| CS2 | installed through Steam (only needed for "Open in CS2" and recording) |
| Disk | ~250 MB per demo kept by the app, plus ~35 MB per recorded 20 s clip |

HLAE and FFmpeg are downloaded by the app itself when you first click **Install HLAE + FFmpeg** (about 100 MB).

## Install and run (Windows)

1. Download this repository: **Code → Download ZIP** and unzip it, or `git clone https://github.com/RonGershtein/Cs2-faceit-highlighter`.
   Put it in a folder **without spaces** in the path, for example `C:\cs2-highlighter`.
   It must be a normal Windows folder, not a network or WSL path (`\\wsl.localhost\...`).
2. Double-click **`CS2 Highlighter.exe`**.
   - If Steam or CS2 is missing, a window says so with a download button. Install it and click **Check again**.
     CS2 is only needed for recording, so you can also continue without it.
   - The first run then sets everything up (under a minute, one time only): it downloads uv, which installs Python 3.12 and the
     exact package versions in `uv.lock` into the app folder. Nothing is installed system-wide; deleting the folder removes it all.
     It also puts a **CS2 Highlighter** icon on your Desktop.
   - If you downloaded the ZIP, Windows may say "Windows protected your PC" because the exe is not signed:
     click **More info → Run anyway**. Its source is `launcher/Launcher.cs`.
3. Your browser opens at **http://localhost:8000**. The app keeps running as an icon in the tray (bottom right, next to the clock):
   double-click it to open the page again, right-click → **Quit CS2 Highlighter** to stop it.
   From now on just double-click the Desktop icon.

**If the exe does not start** (an antivirus blocks it, or it closes right away): open the `scripts` folder and double-click
**`start.bat`**. It does the same in a console window, where you can also see what went wrong.

### Commands

Everything can also be done from a terminal. `make` on Linux/macOS/WSL, `scripts\cs2w.bat` on Windows (same commands):

| command | what it does |
|---|---|
| `make install` / `scripts\cs2w install` | install Python + the locked dependencies with uv, download radars |
| `make run` / `scripts\cs2w run` | start the app |
| `make doctor` / `scripts\cs2w doctor` | check Python, dependencies, config, CS2 path, HLAE/FFmpeg, disk |
| `make tools` / `scripts\cs2w tools` | download HLAE + FFmpeg for recording (same as the button in the app) |
| `make test` / `scripts\cs2w test` | run the unit tests |
| `make parse DEMO=x.dem.zst` / `scripts\cs2w parse x.dem.zst` | parse one demo from the CLI |
| `make shortcut` / `scripts\cs2w shortcut` | (re)create the Desktop icon |
| `make update` / `scripts\cs2w update` | `git pull` + reinstall dependencies |
| `make clean` / `scripts\cs2w clean` | remove the Python env (keeps your data) |

### First-time setup (2 minutes)

1. Click **⚙ Settings** (top right).
2. **Demo download folder**: click **Browse…** and pick the folder your browser saves FACEIT demos to (usually `Downloads`).
   Every new demo that lands there is parsed automatically.
3. **Save clips to**: where recorded videos are copied. Leave empty for `Downloads\cs2-watcher`.
4. Save. Drop your first demo on the big drop area (or just download one from FACEIT).
5. Open the match. The app asks **"Who are you in this match?"** — click your name. From then on, "Mine" filters show your highlights and the library shows your stats.

## Using it

### Library
Match cards show the score from your side, win/loss, your K/D/A, ADR, HS% and rating, and the top highlight. Click a card to open the viewer. Hover a card and click ✕ to remove a match from the app (your original download is kept, and its recorded clips stay in the Highlights tab).

### Squad montage
"👥 Squad montage" on a match collects every play of 3+ kills (3K, 4K, ace, a clutch with 3+ kills) by you and your
friends, records the ones that are not recorded yet (CS2 opens and closes by itself), makes them cinematic (or keeps
them as recorded, your choice) and joins them in match order. A cinematic squad montage has one song over the whole
video instead of a new song per play: each play is rendered without music, then the song (the chosen track or a random
one) is laid over everything, its drop on the first slow-motion kill, dipping under caster lines. "⚙ Cinematic
settings" opens the usual Cinematic dialog for this montage. Caster lines are only used when ticked for that run: the
tick is never remembered, so anything made without opening the settings has no casters. The squad
list (nickname + optional Steam64 ID; without an ID the in-game name is matched) is saved in `data/squad.json`.
The result is a long video of that match: it appears in the Highlights tab, where several squad montages can be joined.

All kills of a player in one round count as one play (two kills, then two more half a minute later, is a 4K); the
cinematic pace fast-forwards the quiet part in between. A cinematic job keeps running when you open another match,
and jobs started meanwhile wait in a queue.

**Several matches at once:** in the library, **Select matches**, click the matches (or **Select all**), then
**Squad montage** → **Create squad montage** (or **New squad montage** at the top). The squad's
plays of all of them become one video with the intro card (team name, dates, stats) and one soundtrack (the next
songs crossfade in when the video is longer; every song plays only its loud parts: the quiet intro, the outro and
any quiet stretch of 8 s or more inside it are cut, crossfading). Plays that are not recorded yet are recorded first in one CS2 session that loads demo after demo. While CS2
records, the plays already recorded are rendered in the background at low priority, so when the game closes most of
the montage is done. Rendered plays are kept (see `render_cache_gb`), so a second montage or a recap with the same
plays only joins them.

**Third-person swoops:** every play is recorded with a short camera move (HLAE's `mirv_campath`) that starts
behind and above the player and swoops down into his eyes, landing on his exact view 2 s before his first kill. A
montage shows it on about one play in four, never two close together; on the others the play starts after it.
`record_swoop` turns it off; `record_swoop_spec` is the spectator mode used during the move.

**Order: best fit to the song** (the default; `montage_order` in `config.toml`): the plays are not joined in match
order but in the order that puts the most slow-motion kills exactly on the drops of the soundtrack, the biggest plays
(aces, 4Ks, clutches) on the biggest drops and a big play last. The app measures every drop of every song that will
play, tries the strongest plays as the opener and searches the orders of the rest (each play can also start a little
earlier or later). On a 20-play montage that is 18 kills on a drop instead of 5 in match order. Pick **match order** in
the dialog for a chronological video. A montage you put together by hand in the Highlights tab keeps your order.

**Edited to the music:** the app finds the beat of every song (tempo and beat times) and ends each play exactly on a
beat (its tail after the last kill is cut by up to 0.6 s), so every cut between plays lands on the music. Each cut
is a **transition** (whip blur, zoom punch or white flash in turn; `montage_transition`) that meets on the beat, and
the montage opens and closes with **animated title cards**: the frame punches in and melts into a dark backdrop, an
orange bar sweeps in, the title rises in a heavy display face (your team name at the start, **GG** at the end) with
the plays' stats, and a light sweep crosses the screen. The end card also lines up the squad: everyone who appears
in the montage pops in one by one, round avatar, nickname and kills, most kills first (`montage_lineup`).

**Recap:** the **Recap** button makes one video of every recorded squad play in a month, a year or any date range.

**Squad tab:** the friends whose plays count, their Steam64 IDs and their photos for the player card. Upload a photo
there; it is cropped to a round avatar in the videos.

If the app is closed (or loses track of the game) while CS2 is still recording, nothing is lost: the next time it
starts, or opens that match, it turns what CS2 recorded into clips by itself.

### Highlights tab
Every video you made, from every match: original clips, cinematic versions, long videos and montages, newest first.
They stay here after you delete the match (the map, date and score are saved with the clips). Filter by kind or map,
hover a clip for a muted preview, click to watch, ⬇ to download, ✕ to delete (deleting an original also deletes its
cinematic version; deleting only the cinematic version keeps the original).

**Select / montage:** click "☑ Select" (or just drag a clip onto the page bottom), pick clips from any matches; the tray
at the bottom lists them in play order (drag the rows or use ↑↓). "🗑 Delete" removes all selected videos at once;
"🎬 Create montage" joins them, with an optional name. Clips of the same kind are joined
instantly; a mix of original and cinematic clips is re-encoded to one size and frame rate. Montages are kept in
`data/videos/montages/` and copied to `<save clips folder>/montages/`.

### Viewer
- **Play / pause**: `space`. `←` `→` seek 5 s, `,` `.` one frame, `[` `]` previous/next kill, `PgUp` `PgDn` previous/next round, `L` toggles the lower level on Nuke/Vertigo/Train.
- Click the timeline to jump. Rounds are colored by the winning side; marks are kills, bars are highlights.
- **Highlights** tab: click **▶ Play** to watch the moment in 2D. **Open in CS2** starts the game with the demo; when it has loaded, open the console (`` ` ``) and type `exec hl` to jump to the highlight spectating the player.
- **Watch in CS2** (top bar) opens the whole demo from round one.
- The handle between the map and the panel can be dragged to resize the panel.

### Recording highlights to MP4
1. Click **Install HLAE + FFmpeg** once (in the Highlights panel). HLAE is the tool every CS movie maker uses; it is only used for demo playback.
2. Tick the highlights you want (or **Select all**) and click **Record N selected**.
3. Read the checklist: **close CS2 and the FACEIT client** first. Click **Start recording**.
4. CS2 opens in a window and records the clips one by one in your first-person view, then closes itself.
   Budget about a minute per highlight. Don't touch the game meanwhile.
5. Each card gets a **▶ Video** button. Clips are in the app and copied to your clips folder.
6. **Long video from your picks:** tick two or more highlights that already have a clip and press **🎬 Long video**. Their clips are
   joined in match order into one MP4 (optionally using the cinematic versions), listed under the toolbar with ▶ / ⬇ / ✕, and copied to your clips folder.
7. **Delete clips:** tick recorded highlights and press **🗑 Delete clips**. The clip (and its cinematic version) is removed from the app;
   a checkbox also removes the copies in your clips folder. The highlight can be recorded again afterwards.

CS2 runs with `-insecure` while recording, which only disables VAC for that session. When you want to play, start CS2 normally from Steam as usual.

### Cinematic clips
Click **✨ Cinematic**. The dialog has every option, remembers them, and processes either all clips without a cinematic version or the
highlights you ticked (those are remade). Takes ~10-20 s per clip
(much longer with "smooth frames").

- **Pace:** dead time between kills (walking, waiting) is fast-forwarded at 6x by default, or cut out, with normal speed from
  2 s before each kill. Nothing is re-recorded; the clip's kill ticks from the demo decide where the action is.
- **Skip long waits** (on by default): a wait that would still drag on fast-forwarded (a 100 s rotation is 17 s at 6x)
  keeps only a warp into it and out of it, speeding up to 16x, with a quick white flash where the middle is cut. A 113 s
  clutch becomes a 16 s clip instead of 30 s.
- **Slow motion** on the final kill or every kill, with a speed ramp in and out.
- **Effects:** zoom punch and flash on each kill, vignette, fade in/out, and a **colour grade**: *teal & orange*
  (film contrast, warm highlights, teal shadows), *dark cinematic* (crushed blacks, less colour, cool) or *classic*.
  The grades are 3D LUTs the app makes itself (`data/luts/`).
- **Look: regular or Major.** *Major* turns a clip into a tournament broadcast with the match's real data: scoreboard
  with your team against the FACEIT opponent, live map, every player's health, money, weapon and grenades, the
  player's photo where the player cam would be, a kill feed in the same style and the sponsor's box. Every other option (music, slow
  motion, grade...) stays the same; the title, kill counter, player card and clutch odds make room for it. Needs the demo
  once (what it shows is saved beside the clip); a clip without it keeps the regular look. Names in `config.toml`:
  `major_team`, `major_sponsor`, `major_event`. Not on 9:16 reels or "as recorded" montages.
- **Clutch odds:** the moment the clutch starts (the last teammate down), a huge **1v3** slams into the middle of the
  screen over a dimmed picture, holds with the round and the score from your side, then shrinks and flies to the top
  left, where it counts down with each kill. The title names the play by its kills
  (TRIPLE KILL, QUAD KILL, ACE).
- **Text:** a title card for the first seconds (TRIPLE KILL / ACE / 1v3 CLUTCH, then "3K · map · round") and a kill counter.
  Uses Bahnschrift or Arial from Windows; drop any `.ttf` into `assets/fonts/` to use that instead.
- **Player card:** a round avatar with the player's nickname at the bottom left, like a pro-match lower third. It stays on screen for the whole clip. Photos go in
  `data/players/<steam64>.png` (or .jpg); without one a blank circle with the initial is shown. Optional `data/players.json`
  (`{"<steam64>": {"name": "nickname", "photo": "file.png"}}`) overrides the in-game name.
- **Music:** drop MP3/M4A/WAV files on **Settings → Music** (royalty-free if you plan to publish). The app analyses each song once:
  its beats (to the hit of the drum), the first beat of every bar, its drops (where the loudness and the bass come in hard), the
  parts worth playing and how loud it is (every song is brought to the same level). With "start the track at its drop" the drop
  lands exactly on the slow-motion kill. Click a song in Settings to see its waveform with beats and drops; drag, add or remove
  drops and they are used from then on. When no song is chosen, a montage opens with one that hits hard (the bars next to each
  song); a song can be left out of random picks in its editor.
- **On the music:** every kill lands on a beat (the game between two kills runs up to 25 % faster or slower; a kill that cannot
  reach a beat goes on the half beat), and before a drop a kill lands on, the music goes muffled with a riser under it, cuts out for
  half a beat, and the drop hits with the kill. The music dips a little under the gunshots.
- **Sound effects:** a deep hit and an echo on slow-motion kills, a riser into the drop; built in (made by the app), or drop your
  own file on a slot in **Settings → Sound effects**. A light flash on the bars and a shake on the last kill go with them.
- **Caster voice lines:** short sound bites in `data/voice/start`, `data/voice/kill` and `data/voice/final` play at the clip start, on
  every kill but the last, and right after the final kill. They are picked by what happened: a sub-folder named after the highlight type
  (`ace`, `clutch`, `multikill`, `knife`, `ninja_defuse`) or, for the kill slot, the kill number (`2`, `3`, `4`, `5`) wins when it has
  files, otherwise a general line from the slot plays. Click a line in the dialog to pin it: a slot with pinned lines only uses those.
  The lines are real caster recordings: upload your own clips, and the "new lines are for" selector puts them in the right
  folder. Untick "play caster voice lines" for a clean clip. The clip runs on until the last
  line has finished.

### Sharing a video
Every video player has a **Share** button:
1. **Open YouTube upload** and **Show the file** (Explorer opens with the video selected): drag it onto the page and
   choose **Unlisted**, so only people with the link can watch. A title and a description (the list of plays) are
   ready to copy.
2. Paste the link YouTube gives you; the app keeps it with the video.
3. **Email it to me** sends the link to your Gmail, **Send on WhatsApp** opens WhatsApp with the message ready, or
   **Copy link**.

The upload is the one manual step on purpose: YouTube keeps videos uploaded by personal apps through its API private
until Google audits the app, so "anyone with the link" only works when you upload yourself. For the email, put your
Gmail address and a Gmail [app password](https://myaccount.google.com/apppasswords) (needs 2-step verification) in
Settings; both stay in `config.toml` on your PC.

### Storage
**Settings → Storage** lists every place the app keeps files and how big it is. **Clear** empties the ones that lose
nothing for good: the copies in your clips folder (only files the app named, in the folders it made), the cache of
rendered montage plays, the demo copies in the CS2 folder and leftover raw recordings. It waits while CS2 is open or
something is recording or rendering. Clips and montages are deleted in the Highlights tab, matches with their ✕.

### Config file
`config.toml` is created next to `CS2 Highlighter.exe` on first run. Most of it is editable from Settings; the rest:

| key | default | meaning |
|---|---|---|
| `tick_step` | 4 | keep every N-th tick for the 2D replay (4 = 16 fps) |
| `record_width` / `record_height` / `record_fps` | 1920 / 1080 / 60 | recording resolution and frame rate |
| `record_crf` | 20 | x264 quality, lower = better and bigger |
| `record_close_game` | true | quit CS2 after the last clip |
| `record_hud` | killfeed | `killfeed`: a clean picture with the kill feed only; `health_ammo`: CS2's HUD with health and ammo |
| `record_encoder` | auto | `auto`: the graphics card's encoder (NVIDIA NVENC, AMD AMF, Intel Quick Sync) when a test encode with it works on this PC, else the CPU; or `x264`, `nvenc`, `amf`, `qsv`. Also in Settings |
| `record_fast_preroll` | false | play the unrecorded 2 s before each highlight at 4x |
| `montage_transition` | mixed | between montage plays: `mixed` (whip, zoom, flash in turn), `whip`, `zoom`, `flash` or `none` |
| `montage_beat_cuts` | true | end every montage play on a beat of the song |
| `montage_outro` | true | the GG end card |
| `montage_order` | song | `song`: squad montages and recaps put the plays in the order that fits the song's drops; `date`: match order |
| `render_parallel` | 3 | montage plays rendered at the same time |
| `render_while_recording` | true | render the plays already recorded while CS2 records the rest |
| `render_cache_gb` | 20 | rendered montage plays kept for the next montage or recap (oldest go first) |
| `major_team`, `major_sponsor`, `major_event` | TX5.GAY, Revolut, PGL Major Singapore 26 | the texts of the Major look |
| `cine_*` | | every option of the Cinematic dialog (slow motion, pace, effects, text, music, voice); the dialog writes them |

Restart the app after editing the file by hand.

### Strat caller (Discord bot)
A bot in your Discord voice channel. In every freezetime of your FACEIT match it says the buy and a strat, and posts
the details in a text channel:

> **Full buy. A split. Three cat, two long.**

It names places, not players, so whoever spawns closest takes the spot. All five players are always placed.

**What it decides**
- **The buy**, the way pros do: full buy when the team can afford it, anti-eco when the enemy is broke, a force right
  after a lost pistol round (in the squad's demos 4/11 forces won round 2 against 2/35 ecos), on the last round of a
  half and on the enemy's match point, otherwise an eco or a double eco. A team that won the last round rebuys full
  on little money, because it keeps its rifles. A lost T round with the bomb planted pays more, and the bot counts it.
- **On CT, the money only.** You play your default every round, so the call is your buy and what the T side will
  probably buy: "Full buy. They're probably on an eco."
- **The T strat**, from `strat_caller/playbook.json`: the house default most of the time (70% until it has 30 rounds of
  results), plus the 3 alternatives with the best record so far.

**Setup (once)**
1. Create a bot at [discord.com/developers](https://discord.com/developers/applications) and put its token, your
   FACEIT API key and your demo folders in `data/strat_caller/secrets.toml` (this file never leaves your PC).
2. Invite the bot to your server with the invite link from the developer portal (scopes `bot` and
   `applications.commands`).
3. Open the **Strat caller** tab and drop your FACEIT demos there. Keep the FACEIT file names: the match id in them
   pairs each call with its round. The Squad tab must list your teammates.

**Every match**
1. **Start bot** in the Strat caller tab. The first start writes a game-state file into CS2's `cfg` folder; restart
   CS2 once after that.
2. In Discord, join a voice channel and type `/join` in a text channel.
3. Play. The bot posts "CS2 connected" in the first round, then calls every freezetime.
4. After the match, save the demo in your Downloads folder. The bot finds it, pairs every call with the round result
   and posts how many rounds its calls won.

Commands: `/eco` `/force` `/full` (override the next buy), `/skip` (another strat), `/again`, `/off` `/on`,
`/stats de_dust2`, `/join_demo <match id>`.

**How it gets better with more demos**
- **Your roles and spots.** Each time you drop demos, the bot re-reads all of them. It learns who opens rounds, who
  trades, who throws utility and who holds the AWP, where each player stands 20 seconds into the round, and how each
  map usually goes. The tab shows what it learned.
- **Which strats win for you.** Every call is saved. When the match demo arrives, each call gets its round's result,
  and the strat's win/loss record on that map, side and buy type is updated. The strat choice draws from those
  records (Thompson sampling), so strats that win for you get called more, and an untried strat still gets its
  turn. A strat that keeps losing (under 30% after 15 rounds of one buy type) is offered for removal with a button;
  nothing is removed on its own.
- The money rules were measured once on the squad's demos and don't change by themselves.

**Limits**
- In a live match CS2 only shows your own money, so the bot estimates the other four from the round results.
- Overtime is not called.
- FACEIT's API cannot download demos, so you save the demo yourself after the match.

The voice is Microsoft's free online voice (via `edge-tts`); calls are prepared when the bot starts and kept in
`data/strat_caller/tts/`.

## Troubleshooting

- **The page says "API.… is not a function" or looks broken after an update**: hard refresh with `Ctrl+F5`.
- **"Open in CS2" opens the game at round one**: that is expected, type `exec hl` in the console to jump.
- **Recording: CS2 opens and sits in the menu / nothing recorded**: close the FACEIT client, make sure CS2 was fully closed before starting, then try again. If the demo plays but nothing happens, open the console and type `exec cs2watcher_rec`.
- **Recording: no audio in the clip**: update to the latest version of this repo (fixed) and re-record.
- **Recording is slow**: every match folder in `data/videos/` gets a `record_timing.json` with how fast each clip recorded
  (`speed` 1.4 = 1.4 s of game per second). If your CPU is maxed out while recording and you have an AMD card, try
  `record_encoder = "amf"`.
- **CS2 kept recording after the app said it was done**: restart the app; it makes clips of whatever CS2 recorded meanwhile.
- **A demo stays at "parsing"**: look at the log for the error (tray icon → **Show log**, or `data\server.log`); remove the match and drop it again.
- **Setup failed**: the launcher offers to open `data\setup.log`; usually it is the internet connection. Run the exe again to retry.
- **"This folder is on a network path"**: the repo lives in WSL or on a share. Clone or copy it to a Windows folder such as `C:\cs2-highlighter` and start it from there.
- **The exe does nothing or is blocked**: run `scripts\start.bat` instead; its console window shows the error.
- **Strat caller: `/join` shows nothing**: the bot is not running. Press **Start bot** in the Strat caller tab, then
  refresh Discord (`Ctrl+R`).
- **Strat caller: no "CS2 connected" message**: CS2 was open before the bot's first start. Restart CS2.
- **Strat caller: a demo I dropped is not learned**: it was dropped in the Matches tab. Drop it in the Strat caller tab.
- **Something else is off**: run `scripts\cs2w doctor` (or `make doctor`); it lists what is missing and how to fix it.

## Safety

HLAE and `-insecure` are the standard, long-established way of recording CS demos (CS Demo Manager works the same way). They are never used on live servers and the game refuses VAC-secured servers while in that mode. Keep the FACEIT client closed while recording.

## Development

```
uv sync                             # Python 3.12 + locked dependencies (incl. pytest) into .venv
uv run scripts/fetch_radars.py
uv run run.py                       # http://localhost:8000
uv run pytest tests/test_highlights.py tests/test_record.py
uv add <package>                    # new dependency: updates pyproject.toml + uv.lock (commit both)
CS2_SAMPLE_DEMO=path/to/match.dem.zst pytest tests/test_parse.py
python -m backend.ingest path/to/match.dem.zst   # parse one demo from the CLI
```

```
CS2 Highlighter.exe      Windows launcher: missing-downloads popup, first-run setup, starts run.py hidden, tray icon
launcher/Launcher.cs     its source; rebuild with scripts\build_launcher.bat (uses the C# compiler built into Windows)
pyproject.toml / uv.lock dependencies and their exact tested versions; .python-version pins 3.12
scripts/ensure_uv.bat    downloads uv into tools\uv for scripts\start.bat / scripts\cs2w.bat (launcher does the same itself)
run.py                   starts the server (+ browser); scripts\start.bat is the exe's fallback in a console window,
                         scripts\cs2w.bat and the Makefile wrap the common commands
scripts/doctor.py        environment check; scripts/fetch_tools.py downloads HLAE + FFmpeg; scripts/make_shortcut.ps1 Desktop icon
backend/app.py           FastAPI routes, static frontend
backend/ingest.py        decompress → parse → artifacts → highlights → sqlite; watch folder
backend/parser.py        demoparser2: rounds, sampled frames, kills, grenades, stats
backend/highlights.py    highlight rules (unit tested)
backend/maps.py          radar calibration (from CS Demo Manager) and world→radar transform
backend/launch.py        open CS2 at a tick
backend/record.py        HLAE + FFmpeg recording pipeline
backend/cinematic.py     slow-motion + music post-processing
backend/major.py         the Major look's data: the match around a clip, its FACEIT opponent, CS2's own kill feed
backend/major_draw.py    draws the Major overlay (Pillow), frame by frame
backend/songs.py         song analysis: beats, bars, drops, loudness, punch (cached in data/cache/songs)
backend/sfx.py           sound effects: built-in hit / riser, or the user's own
frontend/                index.html (library), match.html (viewer), js/replay.js (canvas renderer)
data/                    demos, parsed matches, videos, music, app.db   (not in git)
tools/                   HLAE and FFmpeg                                (downloaded, not in git)
```

Parsing happens on your PC, so hosting this on a serverless platform is not an option; a VPS or a static viewer fed with the parsed JSON would be.

## Credits

- [demoparser2](https://github.com/LaihoE/demoparser) for parsing
- [HLAE](https://github.com/advancedfx/advancedfx) and [FFmpeg](https://ffmpeg.org) ([BtbN builds](https://github.com/BtbN/FFmpeg-Builds)) for recording
- radar images and calibration from [CS Demo Manager](https://github.com/akiver/cs-demo-manager), whose recording approach this project follows

## License

MIT
