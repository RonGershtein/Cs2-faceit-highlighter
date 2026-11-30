# HANDOFF — מה עושים כשעוברים למחשב

הקשר: `PLAN.md` הוא תוכנית המימוש המלאה. `PLAYBOOK.md` הוא המחקר והמערכת.
`playbook.json` הוא 117 הסטרטים. המסמך הזה הוא רק סדר העבודה לסשן על המחשב.

---

## לפני שמתחילים — מה שצריך להיות מוכן

| # | מה | למה |
|---|---|---|
| 1 | נתיב לתיקיית הדמואים של FACEIT | ה-profiler רץ עליה |
| 2 | `demoparser2` מותקן ב-venv של פרויקט הדמואים | אין לו תחליף, ואין רשת בסשן הזה |
| 3 | נתיב ל-`game/csgo/cfg` של CS2 | לשם נכתב קובץ ה-GSI |
| 4 | Discord application + bot token | Developer Portal, אפליקציה חדשה |
| 5 | FACEIT API key | developers.faceit.com, חינם |
| 6 | הכינויים: nick, discord_id, steam_id | טבלת `players` |

על 4: צריך להדליק `Server Members Intent`, ואם רוצים לדעת מי *באמת* במשחק
ולא רק בווייס — גם `Presence Intent`. שניהם privileged, מדליקים בפורטל.

---

## שלב 0 — פרופיל מהדמואים (לפני כל קוד אחר)

זה השלב הראשון כי הוא משנה את כל השאר. נכתוב `analysis/profile.py`
שרץ על **כל** הארכיון ומוציא JSON קטן.

מה הוא מחלץ, לכל שחקן ליבה:
- התפקיד שהוא משחק בפועל: אחוז שהוא ראשון למות (entry), אחוז שהוא
  סוחר (trade), כמה כלים הוא זורק לראונד (util), כמה הוא מגיע
  לסיטואציות אחד על אחד מאוחר (lurk), דקירות AWP
- מאפ וצד שבהם הוא טוב
- → מכאן מתמלא `preferred_slots` ו-`avoid_slots` **אוטומטית**,
  בלי לנחש

מה הוא מחלץ על הקבוצה:
- לאיזה סייט אתם פותחים, לפי מאפ וצד
- באיזה שנייה בראונד מגיעה ההרוגה הראשונה — זה מודד אם אתם
  בכלל משחקים דיפולט או מאלתרים
- אחוז ניצחון לפי סוג ראונד — בסיס ל-priors של `strat_stats`

**זה גם מודד את הבעיה שתיארת.** אם אין דיפולט ב-T, זה ייראה בדאטה
כפיזור רחב של זמן ההרוגה הראשונה ושל נקודת הפתיחה. אחרי חודש עם
הבוט אותו מדד צריך להתכנס. זו מטריקת ההצלחה האמיתית של הפרויקט,
לא win rate.

הפלט: `profile.json`, קילובייטים. אותו קובץ גם הופך ל-backfill
של ה-priors ב-`strat_stats`.

---

## שלב 1 — שלד

1. `db/schema.sql` + `db/seed.py` → טוען `playbook.json`
2. `seed_players.py` → קורא את `profile.json` ואת הכינויים, ממלא `players`
3. בדיקה: `SELECT count(*) FROM strats` = 117

---

## שלב 2 — GSI חי

1. `gsi/config_writer.py` כותב את ה-cfg (הנוסח ב-`PLAN.md` §3)
2. `gsi/listener.py` — FastAPI router על `/gsi`, אימות טוקן
3. דה-באונס על `(map, ct_score, t_score)` — **זה לא אופציונלי**,
   ה-GSI שולח כפילויות
4. בדיקה: נכנסים ל-deathmatch או למשחק מול בוטים, וה-freezetime
   מודפס פעם אחת לראונד

---

## שלב 3 — כלכלה ובחירה

1. `core/economy.py` — סולם loss bonus, תגמולי ניצחון (`PLAN.md` §4)
2. `core/selector.py` — סינון, מכסות, `house_default_floor`,
   `round_type_fallback`, ואז Thompson
3. בדיקה: מריצים על משחק אמיתי ומשווים את `round_type` שנגזר
   לכסף האמיתי בסקורבורד

---

## שלב 4 — דיסקורד

1. `discord_bot/bot.py` — חיבור, `on_voice_state_update`
2. `core/roster.py` — חברי ווייס ∩ `players(is_core=1)`
3. `core/assign.py` — Hungarian, עם קנס אינסופי לאורח על סלוט קריטי
4. `discord_bot/embeds.py` — הטקסט בערוץ
5. בדיקה: הרנדומלי אף פעם לא מקבל `entry` או `util`

---

## שלב 5 — קול

1. `discord_bot/voice.py` — `edge-tts` או `piper`, המרה ל-opus
2. חיתוך קשיח: אם נשארו פחות מ-7 שניות ל-freezetime — **לא מנגנים**.
   קריאה שנמשכת לתוך הראונד מזיקה יותר ממה שהיא עוזרת
3. בדיקה: הקריאה נשמעת ונגמרת תוך 6 שניות

---

## שלב 6 — FACEIT והלופ

1. `faceit/live.py` — polling, לא מתחת ל-10 שניות
2. `faceit/demos.py` — הורדה לפי `match_id`
3. `analysis/join.py` — צימוד על `match_id` + `round_num`
4. עדכון `strat_stats`
5. בדיקה: אחרי שני משחקים ה-win rates זזים הגיונית

---

## שלב 7 — הדוח

`analysis/report.py`. **זה המקום היחיד שבו LLM נכנס.** קורא את פלט
הפרסר ומנסח הצעות לעריכת playbook, שעולות ב-embed עם אשר/דחה.
הצעה לא נכתבת אוטומטית, אחרת ה-playbook נסחף.

---

## מה לא בונים

- קריאות מידראונד
- overlay בתוך המשחק (trusted mode חוסם hooks)
- כל קריאת מצב שאינה GSI
- LLM בלופ החם של ה-freezetime

---

## מה עוד חסר בתוכן, לא בקוד

1. **CT ביתי ל-Inferno, Nuke, Anubis.** ב-`playbook.json` יש
   `house_defaults_proposed` — פלייסהולדרים שלי. צריך את שלכם,
   כמו שנתת את ה-3-long של דאסט.
2. **הכינויים.** `preferred_slots` יתמלא מהדמואים, אבל השמות
   וה-discord_id צריכים לבוא ממך.
3. **ה-decision tree ב-0:40.** בכל דיפולט ביתי יש שלושה ענפים.
   אחרי חודש כדאי לבדוק בדמואים איזה ענף נבחר בפועל ואיזה מנצח —
   ואז לחתוך את החלש.
