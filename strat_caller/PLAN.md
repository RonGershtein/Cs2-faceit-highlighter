# PLAN.md — CS2 Freezetime Strat Caller

תוכנית מימוש לסוכן. לקרוא את `PLAYBOOK.md` לפני שמתחילים — הוא מסביר
למה המערכת בנויה סביב סלוטים ולא שמות. ספריית הסטרטים ב-`playbook.json`.

---

## 0. מה המוצר

בוט דיסקורד שמנהל את ה-freezetime: בכל תחילת ראונד הוא קובע סוג ראונד
(full / force / eco / anti-eco / pistol), בוחר סטרט מה-playbook, משבץ את
מי שנמצא הלילה לתפקידים, ומקריא קריאה של ~6 שניות בערוץ הווייס + מפרסם
טקסט מפורט בערוץ. אחרי המשחק הוא מוריד את הדמו, מצליב מה נקרא מול מה
שקרה, ומעדכן את ה-win rate של כל סטרט.

**מה הוא לא עושה:** אפס קריאות מידראונד. אין לו מידע על האויב ולא יכול
להיות לו. ראו `PLAYBOOK.md` §5.

**מגבלת GSI קריטית:** כששחקן משחק, ה-GSI חושף רק את ה-player המקומי.
`allplayers_*` מאוכלס רק בצפייה/דמו. לכן כסף הצוות **מסומלץ**, לא נקרא.
ראו §4.

---

## 1. סטאק ומבנה

Python 3.11+, להישאר על מה שכבר יש בפרויקט הדמואים.

```
strat-caller/
├── gsi/
│   ├── config_writer.py      # יוצר את gamestate_integration_*.cfg
│   └── listener.py           # FastAPI router, מקבל POST מהמשחק
├── core/
│   ├── economy.py            # סימולציית כלכלה מרצף סקור
│   ├── round_state.py        # state machine, זיהוי freezetime
│   ├── roster.py             # מי משחק — Discord + FACEIT
│   ├── assign.py             # שיבוץ סלוטים (Hungarian)
│   └── selector.py           # Thompson sampling על ה-playbook
├── discord_bot/
│   ├── bot.py                # discord.py client
│   ├── voice.py              # TTS → opus → voice channel
│   └── embeds.py             # הטקסט בערוץ
├── faceit/
│   ├── live.py               # polling למאץ' פעיל
│   └── demos.py              # הורדת דמו אחרי משחק
├── analysis/
│   └── join.py               # צימוד calls ↔ demo rounds
├── db/
│   ├── schema.sql
│   └── seed.py               # טוען playbook.json
├── playbook.json
├── PLAYBOOK.md
└── PLAN.md
```

**החלטה:** להשתמש באותו SQLite ובאותו venv של פרויקט ה-demo viewer.
הפרסר (demoparser2) כבר שם, ואת ה-join אי אפשר לעשות בלעדיו.
אם מפרידים — צריך לשכפל את הפרסר, וזה בזבוז.

---

## 2. סכמת DB

```sql
CREATE TABLE players (
  id INTEGER PRIMARY KEY,
  nick TEXT NOT NULL,
  real_name TEXT,
  discord_id TEXT UNIQUE,
  steam_id64 TEXT UNIQUE,
  faceit_id TEXT UNIQUE,
  preferred_slots TEXT,      -- JSON array, בסדר עדיפות
  avoid_slots TEXT,          -- JSON array
  is_core INTEGER DEFAULT 1, -- 0 = רנדומלי/אורח
  active INTEGER DEFAULT 1
);

CREATE TABLE strats (
  id TEXT PRIMARY KEY,
  map TEXT NOT NULL,
  side TEXT NOT NULL,            -- 'T' | 'CT'
  family TEXT NOT NULL,
  name TEXT NOT NULL,
  round_types TEXT NOT NULL,     -- JSON array
  call TEXT NOT NULL,            -- טקסט ה-TTS, חתוך לתקציב 6 שניות
  call_full TEXT,                -- הנוסח המלא, ל-embed (קיים רק אם call נחתך)
  slots TEXT NOT NULL,           -- JSON
  drop_for_4 TEXT,
  utility TEXT,                  -- JSON array
  trigger TEXT,
  prereq TEXT,
  fake_duration_s INTEGER,
  max_per_half INTEGER,
  inspired_by TEXT,
  enabled INTEGER DEFAULT 1
);

CREATE TABLE strat_stats (
  strat_id TEXT NOT NULL REFERENCES strats(id),
  map TEXT NOT NULL,
  side TEXT NOT NULL,
  round_type TEXT NOT NULL,
  party_size INTEGER NOT NULL,   -- 4 או 5 — סטטיסטיקה נפרדת
  wins INTEGER DEFAULT 0,
  losses INTEGER DEFAULT 0,
  PRIMARY KEY (strat_id, map, side, round_type, party_size)
);

CREATE TABLE calls (
  id INTEGER PRIMARY KEY,
  faceit_match_id TEXT,
  map TEXT NOT NULL,
  round_num INTEGER,
  ct_score INTEGER NOT NULL,
  t_score INTEGER NOT NULL,
  side TEXT NOT NULL,
  round_type TEXT NOT NULL,
  strat_id TEXT REFERENCES strats(id),
  party_size INTEGER,
  assignment TEXT,               -- JSON: slot → player_id
  called_at TEXT NOT NULL,       -- ISO
  outcome TEXT                   -- NULL עד ה-join: 'win' | 'loss'
);

CREATE TABLE matches (
  faceit_match_id TEXT PRIMARY KEY,
  map TEXT,
  started_at TEXT,
  final_score TEXT,
  demo_path TEXT,
  joined INTEGER DEFAULT 0
);
```

`seed.py` טוען `playbook.json` לטבלאות `strats` ו-`strat_stats`
(prior של Beta(1,1) לכל שילוב).

---

## 3. GSI — הקצה החי

**קונפיג.** `config_writer.py` כותב לתיקיית `game/csgo/cfg` קובץ
`gamestate_integration_stratcaller.cfg`:

```
"stratcaller"
{
  "uri"       "http://127.0.0.1:3000/gsi"
  "timeout"   "5.0"
  "buffer"    "0.1"
  "throttle"  "0.5"
  "heartbeat" "30.0"
  "auth" { "token" "<random>" }
  "data"
  {
    "provider"            "1"
    "map"                 "1"
    "round"               "1"
    "player_id"           "1"
    "player_state"        "1"
    "player_weapons"      "1"
    "phase_countdowns"    "1"
  }
}
```

`heartbeat` לא 0. ה-`auth.token` נבדק בכל POST ונזרק אם לא תואם.

**בטיחות.** GSI הוא מכניזם של Valve: קובץ קונפיג, והמשחק שולח את ה-JSON
בעצמו. אין קריאת זיכרון, אין hook, אין injection. עובד מול FACEIT AC.
**לא לבנות overlay בתוך המשחק** — trusted mode חוסם hooks והפלט שלנו
הוא שמע בדיסקורד בלבד.

**Listener.** `POST /gsi`, אימות טוקן, ואז `round_state.ingest(payload)`.
ה-payload מגיע בכל שינוי מצב, לא רק בראונד חדש — ה-state machine מסנן.

**זיהוי freezetime.** מעבר של `round.phase` ל-`"freezetime"`, או
`phase_countdowns.phase == "freezetime"`. חובה דה-באונס: לשמור
`last_fired_round_key = (map.name, map.team_ct.score, map.team_t.score)`
ולא לירות פעמיים על אותו מפתח. ה-GSI שולח כפילויות.

**צד.** `player.team` נותן CT/T של השחקן המקומי. זה הצד שלנו.

**זמן.** ב-freezetime יש בסביבות 15 שניות. התקציב:
בחירה + שיבוץ < 100ms, TTS < 1.5s, דיבור ≤ 6s. לכן **הבחירה היא Python
דטרמיניסטי, בלי LLM בלופ החם.**

---

## 4. כלכלה — סימולציה, לא קריאה

`economy.py` מחזיק מודל של כסף הצוות שלנו ושל האויב, ומתעדכן מרצף
הסקור והתוצאות שה-GSI נותן.

כלל הבסיס:
- **loss bonus** עולה בסולם: הפסד ראשון 1400, ואז 1900, 2400, 2900, 3400.
  רצף ניצחון מאפס את הסולם.
- **ניצחון** בחיסול = 3250 לשחקן. השתלת פצצה שהתפוצצה = 3500.
  פירוק = 3500. +300 בונוס למשתיל ולמפרק.
- **תגמולי הרג** תלויים בנשק ולא נראים לנו עבור השאר. זה מכניס
  אי-דיוק חסום של כמה מאות דולר. מספיק.

מכאן נגזר `round_type`:

```python
def classify(team_money_est, round_num, loss_streak, side):
    if round_num in (1, 13):      return "pistol"
    if enemy_loss_streak >= 1 and enemy_money_est < 2000:
        return "anti_eco"          # הם על אקו — זה עלינו
    if team_money_est < 2000:      return "eco"
    if team_money_est < 4000:      return "force"
    return "full"
```

**שסתום ידני.** פקודת `!eco` / `!force` / `!full` בדיסקורד דורסת את
הסימולציה לראונד אחד. הסימולציה תטעה מדי פעם; זה הפתח.

הבוט לא מחליט קניות אישיות. הוא אומר סוג ראונד לצוות.

---

## 5. רוסטר — מי משחק הלילה

שני מקורות, והראשון חינם כי הבוט ממילא שם.

**א. Discord (ראשי).** חברי ערוץ הווייס = מי משחק. דורש
`voice_states` intent (לא privileged) ומעקב על `on_voice_state_update`.
אם רוצים גם לאשר שהם באמת במשחק — `presences` intent (privileged,
צריך להדליק ב-Developer Portal) נותן activity של "Counter-Strike 2".
מיפוי `discord_id → players.id` מהטבלה.

**ב. FACEIT (אישור).** `faceit/live.py` עושה polling על ה-player ID שלך
ומחזיר את המאץ' הפעיל: `match_id`, מאפ, ורוסטר הצד שלך.
זה גם מספק את מפתח ה-join לשלב 8.

**מיזוג:**
```
roster = discord_voice_members ∩ players(is_core=1)
if faceit_match_active:
    roster = faceit_team_roster     # אמת הקרקע
    guests = roster - players       # הרנדומליים
party_size = len(roster ∩ core)     # 4 או 5
```

הרוסטר **לא קבוע** — זו הנחת היסוד. אין קונפיג עם חמישה שמות.

---

## 6. שיבוץ סלוטים

`assign.py`. הסטרט דורש סלוטים; השחקנים הנוכחיים מציעים העדפות.

```python
def assign(strat, roster, party_size):
    slots = strat.slots
    if party_size == 4:
        slots = drop(slots, strat.drop_for_4)
    cost = [[slot_cost(p, s) for s in slots] for p in roster]
    return hungarian(cost)   # scipy.optimize.linear_sum_assignment
```

`slot_cost`: 0 אם הסלוט ראשון ב-`preferred_slots`, עולה לפי המקום,
קנס גבוה אם הוא ב-`avoid_slots`, וקנס **אינסופי** אם השחקן אורח
(`is_core=0`) והסלוט `critical=True`. זה הכלל שמונע מרנדומלי לקבל entry.

**מדיניות רנדומלי.** שני מצבים ב-`playbook.json` → `random_policies`:
- `absorb` — מריצים בארבעה, הרנדומלי מקבל הוראה אחת בצ'אט (`"go B"`).
- `bait` — התנועה שלו נספרת כפייק, הארבעה הולכים לצד השני.

הבוט מודד `random_followed_call_rate` מהדמואים ועובר בין המצבים בסף.
עד שיש דאטה — `bait` (הנחה שמרנית).

---

## 7. בחירת סטרט

`selector.py`:

1. סינון: `map`, `side`, `round_type`, `enabled`.
2. סינון קשיח: `prereq` (אם דורש mid control ואין לנו דרך לדעת — זה
   תלוי בטריגר, לא בסינון; ראו למטה), `max_per_half` לא חרג,
   לא אותו `strat_id` יותר מ-`max_consecutive_same_strat` פעמים.
3. מכסות: `family_quota_per_half` — לא יותר מ-2 `rush` ו-3 `fake` בחצי.
   זה מה שמונע מהבוט להפוך לצפוי.
4. **Fallback.** אם אחרי הסינון נשארו אפס מועמדים — לרדת בסולם
   `selector.round_type_fallback` (force → eco → full וכו'). זה חייב
   להיות שם: בלעדיו ראונד force על מאפ בלי סטרט force מחזיר רשימה ריקה
   והבוט שותק בלי להסביר למה.
5. **Thompson:** לכל מועמד, דגימה מ-`Beta(wins+1, losses+1)` לפי
   `(strat_id, map, side, round_type, party_size)`. הגבוה זוכה.
   עם `min_rounds_before_trust` רך: מתחת ל-6 ראונדים הפריור שולט ממילא,
   וזה בדיוק הרצוי — חקירה.

**`prereq`.** סטרטים כמו split דורשים שליטה באזור. הבוט לא יודע אם
השגתם אותה. הפתרון: הקריאה **אומרת** את התנאי ("צריך mid קודם"),
והביצוע באחריותכם. אם לא השגתם — זה ייספר כהפסד לסטרט, וה-Thompson
יוריד אותו באותו מאפ מול אותו קהל. זה פיצ'ר, לא באג.

---

## 8. הפלט בדיסקורד

**ווייס (TTS).** `voice.py`. `edge-tts` (מקוון, קולות עבריים טובים) או
`piper` (מקומי, בלי תלות ברשת). להמיר ל-opus ולנגן עם
`discord.FFmpegOpusAudio`. הבוט מצטרף לערוץ ב-`!join` ונשאר.

מגבלת אורך קשה: **6 שניות**. אם `call` ארוך מזה — לחתוך לשורה הראשונה
ולהשאיר את השאר לטקסט. עדיף קריאה חסרה מקריאה שנדרסת בתחילת הראונד.

**טקסט.** embed בערוץ: שם הסטרט, סוג ראונד, והשיבוץ שורה לשחקן
(סלוט + עמדה). זה מה שקוראים על המסך השני.

**פקודות:**
```
!join / !leave        הבוט נכנס/יוצא מהווייס
!eco !force !full     דריסת סוג ראונד לראונד אחד
!again                חוזר על הקריאה האחרונה (טקסט בלבד)
!skip                 פוסל את הסטרט הנוכחי, בוחר אחר
!off / !on            משתיק את הקריאות
!stats <map>          win rate לפי סטרט
```

---

## 9. הלופ שנסגר — אחרי המשחק

`faceit/demos.py` מוריד את הדמו לפי `match_id`.
`analysis/join.py`:

1. פרסור עם demoparser2 → לכל ראונד: מספר, סקור בתחילתו, מנצח,
   מי מת ראשון, זמן ההרג הראשון, שימוש בכלים.
2. **צימוד:** `faceit_match_id` + `round_num`. זה מפתח אמיתי ולכן
   ה-join נקי. (הגיבוי, אם אין match_id: צמד הסקור `(ct, t)` בתחילת
   הראונד — ייחודי בתוך מאפ.)
3. עדכון `calls.outcome`, ואז `strat_stats.wins/losses`.
4. `random_followed_call_rate` — האם האורח הלך לאן שנאמר לו.

**דוח.** כאן, ורק כאן, נכנס LLM: קורא את פלט הפרסר ואת ה-win rates
ומנסח הצעות לעריכת playbook. ההצעות **לא נכתבות אוטומטית** — הן
עולות ב-embed עם כפתורי אשר/דחה. אחרת ה-playbook נסחף.

---

## 10. סדר בנייה

כל שלב עומד בפני עצמו ונבדק לפני הבא.

| # | שלב | בדיקת קבלה |
|---|---|---|
| 1 | סכמת DB + `seed.py` | `SELECT count(*) FROM strats` מחזיר את כל הסטרטים מה-JSON |
| 2 | `config_writer` + `listener` | נכנסים למשחק, ה-freezetime מודפס ללוג פעם אחת לראונד |
| 3 | `economy.py` | מריצים דמו/משחק ומשווים `round_type` שנגזר לכסף האמיתי בסקורבורד |
| 4 | `selector` בלי Thompson (רנדום משוקלל) | מדפיס סטרט לטרמינל בכל ראונד |
| 5 | בוט דיסקורד, טקסט בלבד | embed בערוץ בכל freezetime |
| 6 | `roster.py` — Discord voice | הבוט יודע נכון מי בפנים ומה party_size |
| 7 | `assign.py` | הרנדומלי אף פעם לא מקבל סלוט קריטי |
| 8 | TTS בווייס | הקריאה נשמעת ומסתיימת תוך 6 שניות |
| 9 | `faceit/live.py` | `match_id` נתפס ונכתב ל-`calls` |
| 10 | `join.py` + Thompson | אחרי שני משחקים ה-win rates זזים הגיונית |
| 11 | דוח LLM עם אישור | הצעה אחת עולה ל-embed ואפשר לאשר |

שלבים 1–5 הם ערב אחד. 6–8 ערב שני. 9–11 הם הפרויקט האמיתי.

---

## 11. מלכודות שכבר ידועות

- **כפילויות GSI.** ה-payload נשלח פעמים רבות באותו freezetime.
  בלי דה-באונס על `(map, ct_score, t_score)` הבוט יקריא שלוש פעמים.
- **`allplayers` לא קיים בזמן משחק.** אל תנסו. כסף הצוות מסומלץ.
- **חצי שני.** בראונד 13 הצדדים מתחלפים והכסף מתאפס ל-800.
  ה-state machine צריך לזהות את זה מ-`map.round == 13`, לא מהצד.
- **אוברטיים.** כסף מתחיל מחדש (בדרך כלל 10000 ב-MR3). לטפל או לכבות
  קריאות באוברטיים — מוטב לכבות בגרסה ראשונה.
- **TTS שנדרס.** אם הקריאה נכנסת מאוחר, היא תימשך לתוך הראונד ותפריע.
  לחתוך קשיח ב-6 שניות ולא לנגן אם נשארו פחות מ-7 שניות ל-freezetime.
- **FACEIT polling.** לא לרדת מתחת ל-10 שניות בין בקשות, יש rate limit.
- **אל תבנו overlay.** trusted mode חוסם hooks והפלט הוא שמע.

---

## 12. מה בכוונה לא במימוש

כדי שלא ייבנה בטעות:

- קריאות מידראונד
- כל דבר שקורא מצב משחק מלבד GSI (זיכרון, pixel reading, לוגים של שרת)
- lineups אוטומטיים / עזרה בזריקה
- LLM בלופ החם של ה-freezetime
- overlay בתוך המשחק
