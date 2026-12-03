"""Team money, estimated from the round history GSI gives (map.round_wins). PLAN.md §4.

Our side uses the local player's real money when GSI has it; the enemy is simulated from round 1 (or 13) of the
half. Every number here was measured on the squad's 23 FACEIT demos (team average per player):
income from start(r+1) - end(r), kill money from end(r) - after-buy(r), spend from start(r) - after-buy(r), and the
round-type cutoffs from what teams with that money actually bought.
"""
from __future__ import annotations

START = 800
MAX = 16000
HALF = 12
LOSS_LADDER = (1550, 2050, 2500, 2950, 3400)            # CS2 1400..3400 plus the bits after round end
PLANT_ON_LOSS = 450                                       # T team, bomb planted, round lost (per-player average)
WIN = {"elimination": 3375, "time": 3450, "bomb": 3500, "defuse": 3800}
KILLS = {True: 200, False: 120}                           # kill rewards during the round, won / lost
SPEND = ((2000, 600), (3000, 700), (3500, 2900), (MAX + 1, 3500))   # (start money below, spent)
# (eco below, force below) by last round's result; a winning team keeps its guns, so it rebuys full on little money.
# Cross-validated on the demos (fit on half, scored on the other half): 81-82% of buy types, vs 71% for one cutoff.
CUTOFFS = {False: (2000, 2500), True: (500, 1000)}


def buy(money: float, won_last: bool) -> str:
    eco, force = CUTOFFS[won_last]
    return "eco" if money < eco else "force" if money < force else "full"


def won_last(round_wins: dict, side: str, round_num: int) -> bool:
    if round_num in (1, HALF + 1):
        return False
    return str(round_wins.get(str(round_num - 1), "")).partition("_win_")[0].upper() == side


def classify(money: float, enemy_money: float, round_num: int, won: bool = False, enemy_won: bool = False) -> str:
    """Round type from money at the start of the buy and who won the last round."""
    if round_num > 2 * HALF:
        return "overtime"
    if round_num in (1, HALF + 1):
        return "pistol"
    mine = buy(money, won)
    if mine == "full" and buy(enemy_money, enemy_won) == "eco":
        return "anti_eco"
    return mine


def spend(money: float, first_of_half: bool, bought: str | None = None) -> float:
    if bought == "eco":
        return min(money, SAVE_SPEND)
    if bought == "force":
        return money                                          # a force spends everything
    if first_of_half:
        return min(money, 700)                                # pistol round: armor or a better pistol
    return min(money, next(s for below, s in SPEND if money < below))


def simulate(round_wins: dict, side: str, round_num: int, planted: frozenset = frozenset(),
             bought: dict | None = None) -> float:
    """Money per player for `side` at the start of round `round_num`, from the results so far in this half.
    `planted`: rounds where GSI saw the bomb down (a T loss after a plant pays extra, not only on a defuse).
    `bought`: rounds where the team said what it really bought (/eco /force /full), instead of the measured spend."""
    if round_num > 2 * HALF:
        return float(MAX)
    start = 1 if round_num <= HALF else HALF + 1
    money, losses = float(START), 0
    for r in range(start, round_num):                          # `side` is constant within a half
        code = round_wins.get(str(r))
        if code is None:
            continue
        winner, _, how = str(code).partition("_win_")
        won = winner.upper() == side
        money -= spend(money, r == start, (bought or {}).get(r))
        money += KILLS[won]
        if won:
            money += WIN.get(how, WIN["elimination"])
            losses = max(0, losses - 1)
        else:
            money += LOSS_LADDER[min(losses, len(LOSS_LADDER) - 1)]
            if side == "T" and (how == "defuse" or r in planted):
                money += PLANT_ON_LOSS
            losses += 1
        money = min(money, MAX)
    return money


def round_type(round_wins: dict, side: str, round_num: int, my_money: int | None = None) -> tuple[str, float, float]:
    """(round_type, our money estimate, enemy money estimate)."""
    enemy = "CT" if side == "T" else "T"
    ours = float(my_money) if my_money is not None else simulate(round_wins, side, round_num)
    theirs = simulate(round_wins, enemy, round_num)
    rt = classify(ours, theirs, round_num, won_last(round_wins, side, round_num), won_last(round_wins, enemy, round_num))
    return rt, ours, theirs


def expect(money: float, won_last: bool, round_num: int, their_score: int, our_score: int) -> str:
    """What the other team will probably buy: eco / force / full. Nobody saves on the last round of a half or when
    the round can end the match."""
    rt = buy(money, won_last)
    if rt == "eco" and (round_num in (HALF, 2 * HALF) or HALF in (their_score, our_score)):
        return "force"
    return rt


# ---------- the buy call (what pros decide in freezetime) ----------
# Money a player needs for a real full buy: rifle + kevlar/helmet + util (+ kit on CT). On the demos the median
# full-buy loadout was worth $4766 on T and $5290 on CT (carried guns included), so these are the floors.
FULL_BUY = {"T": 3700, "CT": 4100}
SAVE_SPEND = 200


def next_round_money(money: float, losses: int, spent: float) -> float:
    """Money next round if this round is lost: what is left plus the loss bonus the game will pay."""
    return max(0.0, money - spent) + LOSS_LADDER[min(losses, len(LOSS_LADDER) - 1)] + KILLS[False]


def advise(side: str, round_num: int, money: float, losses: int, enemy_money: float, enemy_won_last: bool,
           ct_score: int, t_score: int, lost_last_with_plant: bool = False, won_last: bool = False) -> tuple[str, str]:
    """(round type to play, the reason for the Discord message). `losses`: our consecutive_round_losses from GSI.
    Pro logic: buy when you can; otherwise only force when the
    round can't be saved for (last of the half, their match point). After a lost pistol the squad saves (35 of 46
    round-2s in the demos), so the bot calls the eco too, at the squad's request (2026-12-03)."""
    full = FULL_BUY[side]
    them = t_score if side == "CT" else ct_score
    if round_num > 2 * HALF:
        return "overtime", ""
    if round_num in (1, HALF + 1):
        return "pistol", "Pistol round"
    if money >= full or (won_last and money >= CUTOFFS[True][1]):    # winners keep their rifles
        if buy(enemy_money, enemy_won_last) == "eco":
            return "anti_eco", "They are on an eco: full buy, don't give them your guns"
        return "full", "The plant paid off: full buy" if lost_last_with_plant else "Full buy"
    if round_num in (HALF, 2 * HALF):
        return "force", "Last round of the half: money resets, spend it all"
    if them == HALF:
        return "force", "Their match point: everything in"
    nxt = next_round_money(money, losses, SAVE_SPEND)
    if nxt >= full:
        return "eco", f"Eco: full buy next round (${int(nxt)})"
    return "eco", "Double eco: save next round too"
