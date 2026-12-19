"""Holiday weeks: seasonal terminal themes and week-only specials.

Every US federal holiday (computed by its calendar rule), Lunar New Year
(tabulated 2024-2035), Easter (Gregorian computus), Valentine's Day and
Halloween has a *holiday week*: the seven days centred on the observance
(``WINDOW_DAYS`` either side). During that week the terminal wears the
holiday's palette and greeting, and ``nupm holiday <id>`` unlocks that
holiday's special — outside the week it politely stays locked.

``NOVIUM_HOLIDAY_DATE=YYYY-MM-DD`` overrides "today" (preview/demo/tests);
``NOVIUM_NO_HOLIDAY=1`` disables the automatic theming entirely.
"""
from __future__ import annotations

import os
from datetime import date, timedelta
from typing import Any

#: An observance is "in its week" this many days either side of the date.
WINDOW_DAYS = 3

#: Lunar New Year dates (first day of the lunar year), 2024-2035.
LUNAR_NEW_YEAR: dict[int, date] = {
    2024: date(2024, 2, 10), 2025: date(2025, 1, 29), 2026: date(2026, 2, 17),
    2027: date(2027, 2, 6), 2028: date(2028, 1, 26), 2029: date(2029, 2, 13),
    2030: date(2030, 2, 3), 2031: date(2031, 1, 23), 2032: date(2032, 2, 11),
    2033: date(2033, 1, 31), 2034: date(2034, 2, 19), 2035: date(2035, 2, 8),
}

_ZODIAC = ("Rat", "Ox", "Tiger", "Rabbit", "Dragon", "Snake",
           "Horse", "Goat", "Monkey", "Rooster", "Dog", "Pig")

#: id -> (display name, greeting, brand glyph, palette overrides)
META: dict[str, tuple[str, str, str, dict[str, str]]] = {
    "new-year": ("New Year's Day", "Happy New Year!", "*",
                 {"cyan": "yellow", "orange": "magenta", "blue": "cyan"}),
    "mlk": ("Martin Luther King Jr. Day", "Happy MLK Day!", "*",
            {"cyan": "blue", "orange": "cyan"}),
    "valentines": ("Valentine's Day", "Happy Valentine's Day!", "<3",
                   {"cyan": "magenta", "orange": "red", "blue": "magenta"}),
    "presidents": ("Presidents' Day", "Happy Presidents' Day!", "*",
                   {"cyan": "blue", "orange": "red"}),
    "lunar-new-year": ("Lunar New Year", "Happy Lunar New Year!", "*",
                       {"cyan": "yellow", "orange": "red",
                        "magenta": "red", "blue": "yellow"}),
    "easter": ("Easter", "Happy Easter!", "o",
               {"cyan": "magenta", "orange": "yellow", "blue": "cyan"}),
    "april-fools": ("April Fools' Day", "Happy April Fools' Day!", "*",
                    {"cyan": "yellow", "orange": "cyan",
                     "magenta": "orange", "green": "magenta"}),
    "mothers": ("Mother's Day", "Happy Mother's Day!", "<3",
                {"cyan": "magenta", "orange": "red", "blue": "magenta"}),
    "memorial": ("Memorial Day", "In remembrance", "*",
                 {"cyan": "blue", "orange": "gray", "magenta": "blue"}),
    "childrens": ("Children's Day", "Happy Children's Day!", "*",
                  {"cyan": "yellow", "orange": "cyan", "magenta": "magenta"}),
    "computex": ("Computex", "Happy Computex!", "*",
                 {"cyan": "cyan", "orange": "blue",
                  "magenta": "cyan", "blue": "magenta"}),
    "august-fools": ("August Fools' Day", "Happy August Fools' Day!", "*",
                     {"cyan": "cyan", "orange": "yellow", "blue": "yellow"}),
    "juneteenth": ("Juneteenth", "Happy Juneteenth!", "*",
                   {"cyan": "red", "orange": "yellow", "blue": "green"}),
    "independence": ("Independence Day", "Happy Independence Day!", "*",
                     {"cyan": "red", "orange": "blue", "yellow": "white"}),
    "labor": ("Labor Day", "Happy Labor Day!", "*",
              {"cyan": "orange", "orange": "yellow"}),
    "indigenous": ("Indigenous Peoples' Day", "Happy Indigenous Peoples' Day!", "*",
                   {"cyan": "orange", "orange": "yellow", "magenta": "orange"}),
    "halloween": ("Halloween", "Happy Halloween!", "o",
                  {"cyan": "orange", "orange": "magenta",
                   "blue": "magenta", "green": "orange"}),
    "veterans": ("Veterans Day", "Thank you, veterans", "*",
                 {"cyan": "blue", "orange": "gray"}),
    "thanksgiving": ("Thanksgiving", "Happy Thanksgiving!", "*",
                     {"cyan": "orange", "orange": "yellow",
                      "magenta": "orange", "blue": "orange"}),
    "christmas": ("Christmas", "Merry Christmas!", "*",
                  {"cyan": "white", "orange": "red", "magenta": "green",
                   "blue": "white"}),
}

_FIREWORKS = (
    "   *     .  *   ",
    "  \\ | /    \\ | /  ",
    " --- * ---  * --- ",
    "  / | \\    / | \\  ",
    "   *     '  *   ' ",
)

SNOW_ART = (
    "  *      *       *    *   ",
    "    *   *     *        *  ",
    " *       *  *     *  *    ",
    "     *       *         *  ",
)

#: id -> special lines shown by `nupm holiday <id>` inside its week.
SPECIALS: dict[str, tuple[str, ...]] = {
    "new-year": (*_FIREWORKS, "Happy New Year! Fresh cache, fresh goals.",
                 "Micro-quest: nupm quests - start a streak today."),
    "mlk": ("\"Everybody can be great, because anybody can serve.\"",
            "Today: do one small useful thing for someone else, then nupm doctor."),
    "valentines": ("Roses are cached, violets are too.",
                   "Micro-quest: nupm joke - dedicate one to your favourite package."),
    "presidents": ("Trivia: George Washington refused a third term - term limits "
                   "before they were cool.",
                   "Micro-quest: nupm code 0-01"),
    "easter": ("Egg hunt: hide 5 eggs in your notes, then nupm fun ascii cat.",
               "Spring has sprung; so has your cache. nupm status"),
    "april-fools": ("Prank responsibly: this terminal is legally a clown car "
                    "for today only.",
                    "Micro-quest: nupm joke 3 - no repeats, we promise."),
    "mothers": ("Happy Mother's Day! Call yours, then come back and run "
                "nupm joke.",
                "Micro-quest: nupm fun quote"),
    "childrens": ("Play break: let a coinflip choose your next quest - "
                  "nupm fun coinflip.",
                  "Micro-quest: nupm bored"),
    "computex": ("Computex season: the future is being demoed in Taipei "
                 "right now.",
                 "Micro-quest: nupm status - read the future (your machine)."),
    "august-fools": ("April Fools called: it wants its sequel reviewed.",
                     "Summer prank mode: nupm fun dadjoke"),
    "memorial": ("We remember those who served and did not come home.",
                 "A quiet minute, then back to building. nupm status"),
    "juneteenth": ("Juneteenth: freedom arrived, and we celebrate it arriving "
                   "for everyone.",
                   "Micro-quest: learn something new - nupm code 1-04"),
    "independence": (*_FIREWORKS, "Liberty, shipped weekly since 1776.",
                     "Trivia: the Declaration was adopted on July 4, 1776."),
    "labor": ("Rest is productive. Stretch break, then one tiny quest:",
              "nupm bored"),
    "indigenous": ("Honoring the first peoples of this land, and their "
                   "millennia of stewardship.",
                   "Micro-quest: nupm fun fact"),
    "halloween": ("Spooky season: the scariest bug is the one with no ticket.",
                  "Micro-quest: nupm fun roast \"the haunted build\""),
    "veterans": ("Thank you to all who served.",
                 "Micro-quest: nupm doctor - loud and proud."),
    "thanksgiving": ("Gratitude.exe finished without errors.",
                     "Name one thing you are thankful for, then: nupm joke"),
    "christmas": (*SNOW_ART, "Merry Christmas! May your builds be calm and "
                  "your cache evergreen.", "Micro-quest: nupm bored"),
    "lunar-new-year": ("Gong Xi Fa Cai! Wishing you prosperity and zero conflicts.",
                       "Red packets out, lockfile clean."),
}


def today(day: date | None = None) -> date:
    """Resolve "today": explicit arg, then $NOVIUM_HOLIDAY_DATE, then real."""
    if day is not None:
        return day
    raw = os.environ.get("NOVIUM_HOLIDAY_DATE", "").strip()
    if raw:
        try:
            return date.fromisoformat(raw)
        except ValueError:
            pass
    return date.today()


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + (n - 1) * 7)


def _last_weekday(year: int, month: int, weekday: int) -> date:
    nxt = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    last = nxt - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


def easter_sunday(year: int) -> date:
    """Gregorian computus (Anonymous algorithm)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    w = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * w) // 451
    month, day0 = divmod(h + w - 7 * m + 114, 31)
    return date(year, month, day0 + 1)


def observances(year: int) -> list[dict[str, Any]]:
    """Every observance date in ``year`` (Lunar New Year only if tabulated)."""
    out: list[dict[str, Any]] = []

    def add(hid: str, when: date) -> None:
        out.append({"id": hid, "name": META[hid][0], "date": when})

    add("new-year", date(year, 1, 1))
    add("mlk", _nth_weekday(year, 1, 0, 3))
    add("valentines", date(year, 2, 14))
    add("presidents", _nth_weekday(year, 2, 0, 3))
    if year in LUNAR_NEW_YEAR:
        add("lunar-new-year", LUNAR_NEW_YEAR[year])
    add("easter", easter_sunday(year))
    add("april-fools", date(year, 4, 1))
    add("mothers", _nth_weekday(year, 5, 6, 2))
    add("memorial", _last_weekday(year, 5, 0))
    add("childrens", date(year, 6, 1))
    # Computex week opens the first Tuesday of June (approx. announced dates).
    add("computex", _nth_weekday(year, 6, 1, 1))
    add("juneteenth", date(year, 6, 19))
    add("independence", date(year, 7, 4))
    add("august-fools", date(year, 8, 1))
    add("labor", _nth_weekday(year, 9, 0, 1))
    add("indigenous", _nth_weekday(year, 10, 0, 2))
    add("halloween", date(year, 10, 31))
    add("veterans", date(year, 11, 11))
    add("thanksgiving", _nth_weekday(year, 11, 3, 4))
    add("christmas", date(year, 12, 25))
    return out


def _candidates(day: date) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for year in (day.year - 1, day.year, day.year + 1):
        out.extend(observances(year))
    return out


def _in_window(obs: date, day: date) -> bool:
    return abs((day - obs).days) <= WINDOW_DAYS


def active_holiday(day: date | None = None, *,
                   ignore_optout: bool = False) -> dict[str, Any] | None:
    """The observance whose holiday week contains today, if any."""
    if not ignore_optout and os.environ.get("NOVIUM_NO_HOLIDAY"):
        return None
    today_d = today(day)
    in_week = [o for o in _candidates(today_d) if _in_window(o["date"], today_d)]
    if not in_week:
        return None
    return min(in_week,
               key=lambda o: (abs((today_d - o["date"]).days), o["date"], o["id"]))


def observance_for(hid: str, day: date | None = None) -> dict[str, Any] | None:
    """The next observance of ``hid`` (or the most recent past one), or None.

    "Next" includes an observance still inside its week (date up to
    ``WINDOW_DAYS`` in the past), so in-week lookups find the current one.
    """
    today_d = today(day)
    mine = sorted((o for o in _candidates(today_d) if o["id"] == hid),
                  key=lambda o: o["date"])
    if not mine:
        return None
    for obs in mine:
        if obs["date"] >= today_d - timedelta(days=WINDOW_DAYS):
            return obs
    return mine[-1]


def upcoming(day: date | None = None) -> list[dict[str, Any]]:
    """One row per holiday: its current/next observance and week status."""
    today_d = today(day)
    rows = []
    for hid, (name, _greet, _glyph, _pal) in META.items():
        nxt = None
        for year in (today_d.year - 1, today_d.year, today_d.year + 1):
            for obs in observances(year):
                if obs["id"] == hid and obs["date"] >= today_d - timedelta(days=WINDOW_DAYS) \
                        and (nxt is None or obs["date"] < nxt):
                    nxt = obs["date"]
        if nxt is None:
            rows.append({"id": hid, "name": name, "date": None,
                         "status": "unlisted"})
        elif _in_window(nxt, today_d):
            rows.append({"id": hid, "name": name, "date": nxt.isoformat(),
                         "status": "this week"})
        else:
            rows.append({"id": hid, "name": name, "date": nxt.isoformat(),
                         "status": "upcoming"})
    return rows


def greeting_for(obs: dict[str, Any]) -> str:
    return META[obs["id"]][1]


def glyph(day: date | None = None) -> str | None:
    active = active_holiday(day)
    return META[active["id"]][2] if active else None


def palette(day: date | None = None) -> dict[str, str]:
    active = active_holiday(day)
    return dict(META[active["id"]][3]) if active else {}


def special_lines(hid: str, day: date | None = None) -> list[str]:
    """The holiday-week special text for ``hid`` (empty for unknown ids)."""
    if hid == "lunar-new-year":
        obs = observance_for(hid, day)
        if obs is None:
            return []
        animal = _ZODIAC[(obs["date"].year - 2020) % 12]  # 2024 -> Dragon
        return [f"Year of the {animal} begins {obs['date'].isoformat()}.",
                *SPECIALS[hid]]
    return list(SPECIALS.get(hid, ()))


def mariah_thaw(day: date | None = None) -> str | None:
    """The Mariah Carey thaw meme line for the season, if any.

    November: she is *starting to thaw*. December: fully thawed, and
    therefore legally Christmas season. All other months: mercifully quiet.
    Respects the NOVIUM_NO_HOLIDAY opt-out like the rest of the theming.
    """
    if os.environ.get("NOVIUM_NO_HOLIDAY"):
        return None
    month = today(day).month
    if month == 11:
        return "Mariah Carey is starting to thaw..."
    if month == 12:
        return "Mariah Carey has fully thawed!"
    return None


def week_bounds(obs_date: date) -> tuple[date, date]:
    return (obs_date - timedelta(days=WINDOW_DAYS),
            obs_date + timedelta(days=WINDOW_DAYS))


__all__ = ["META", "SPECIALS", "WINDOW_DAYS", "active_holiday",
           "easter_sunday", "glyph", "greeting_for", "mariah_thaw",
           "observance_for", "observances", "palette", "special_lines",
           "today", "upcoming", "week_bounds"]
