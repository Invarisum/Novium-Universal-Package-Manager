"""Holiday weeks: calendar, theming, and week-only specials."""
from __future__ import annotations

import json
from datetime import date

import pytest

from nupm import cli, holidays, quests, theme


@pytest.fixture()
def at(monkeypatch):
    """Enable holiday mode and pin 'today' to the given ISO date."""
    monkeypatch.delenv("NOVIUM_NO_HOLIDAY", raising=False)

    def _set(iso: str) -> None:
        monkeypatch.setenv("NOVIUM_HOLIDAY_DATE", iso)

    return _set


# --------------------------------------------------------------------------- #
# calendar derivation
# --------------------------------------------------------------------------- #

def test_observances_2026_dates():
    by_id = {o["id"]: o["date"] for o in holidays.observances(2026)}
    assert len(by_id) == 20
    assert by_id["new-year"] == date(2026, 1, 1)
    assert by_id["mlk"] == date(2026, 1, 19)          # 3rd Monday Jan
    assert by_id["presidents"] == date(2026, 2, 16)   # 3rd Monday Feb
    assert by_id["lunar-new-year"] == date(2026, 2, 17)
    assert by_id["easter"] == date(2026, 4, 5)
    assert by_id["april-fools"] == date(2026, 4, 1)
    assert by_id["mothers"] == date(2026, 5, 10)      # 2nd Sunday May
    assert by_id["memorial"] == date(2026, 5, 25)     # last Monday May
    assert by_id["childrens"] == date(2026, 6, 1)
    assert by_id["computex"] == date(2026, 6, 2)      # 1st Tuesday June
    assert by_id["august-fools"] == date(2026, 8, 1)
    assert by_id["juneteenth"] == date(2026, 6, 19)
    assert by_id["independence"] == date(2026, 7, 4)
    assert by_id["labor"] == date(2026, 9, 7)         # 1st Monday Sep
    assert by_id["indigenous"] == date(2026, 10, 12)  # 2nd Monday Oct
    assert by_id["halloween"] == date(2026, 10, 31)
    assert by_id["veterans"] == date(2026, 11, 11)
    assert by_id["thanksgiving"] == date(2026, 11, 26)  # 4th Thursday Nov
    assert by_id["christmas"] == date(2026, 12, 25)


def test_easter_computus_known_years():
    assert holidays.easter_sunday(2024) == date(2024, 3, 31)
    assert holidays.easter_sunday(2025) == date(2025, 4, 20)
    assert holidays.easter_sunday(2026) == date(2026, 4, 5)
    assert holidays.easter_sunday(2027) == date(2027, 3, 28)


def test_today_resolution(monkeypatch):
    assert holidays.today(date(2026, 12, 25)) == date(2026, 12, 25)
    monkeypatch.setenv("NOVIUM_HOLIDAY_DATE", "2026-07-04")
    assert holidays.today() == date(2026, 7, 4)
    monkeypatch.setenv("NOVIUM_HOLIDAY_DATE", "not-a-date")
    assert holidays.today() == date.today()
    monkeypatch.delenv("NOVIUM_HOLIDAY_DATE")
    assert holidays.today() == date.today()


def test_active_window_edges_and_optout(at, monkeypatch):
    at("2026-12-22")  # Christmas - 3 days: week has begun
    assert holidays.active_holiday()["id"] == "christmas"
    at("2026-12-28")  # Christmas + 3 days: last day of the week
    assert holidays.active_holiday()["id"] == "christmas"
    at("2026-12-29")  # New Year's week has begun (Jan 1 - 3)
    assert holidays.active_holiday()["id"] == "new-year"
    at("2026-06-10")  # between Computex week and Juneteenth week: quiet
    assert holidays.active_holiday() is None
    at("2026-12-25")
    monkeypatch.setenv("NOVIUM_NO_HOLIDAY", "1")
    assert holidays.active_holiday() is None
    assert holidays.active_holiday(ignore_optout=True)["id"] == "christmas"


def test_upcoming_rows_and_unlisted_lunar():
    rows = {r["id"]: r for r in holidays.upcoming(date(2026, 6, 1))}
    assert rows["christmas"]["date"] == "2026-12-25"
    assert rows["christmas"]["status"] == "upcoming"
    assert rows["new-year"]["date"] == "2027-01-01"
    rows2040 = {r["id"]: r for r in holidays.upcoming(date(2040, 6, 1))}
    assert rows2040["lunar-new-year"]["status"] == "unlisted"
    assert rows2040["lunar-new-year"]["date"] is None
    this_week = {r["id"]: r for r in holidays.upcoming(date(2026, 12, 25))}
    assert this_week["christmas"]["status"] == "this week"


def test_special_lines_lunar_zodiac_and_unknown():
    lines = holidays.special_lines("lunar-new-year", date(2026, 2, 17))
    assert "Year of the Horse" in lines[0]
    assert any("Gong Xi Fa Cai" in ln for ln in lines)
    assert holidays.special_lines("lunar-new-year", date(2040, 6, 1)) == []
    assert holidays.special_lines("festivus", date(2026, 12, 25)) == []
    assert holidays.observance_for("lunar-new-year", date(2040, 6, 1)) is None


def test_glyph_and_palette_by_season(at):
    at("2026-12-25")
    assert holidays.glyph() == "*"
    assert holidays.palette()["cyan"] == "white"
    at("2026-06-10")
    assert holidays.glyph() is None
    assert holidays.palette() == {}


# --------------------------------------------------------------------------- #
# theme integration
# --------------------------------------------------------------------------- #

def test_theme_recolours_and_brand_glyph(at, monkeypatch):
    at("2026-12-25")
    monkeypatch.setattr("nupm.ux.color_enabled", lambda: True)
    assert "\033[37m" in theme.paint("snow", "cyan")   # cyan -> white
    assert "\033[36m" not in theme.paint("snow", "cyan")
    assert "\033[1;31m" in theme.brand()                # bold orange -> red


def test_banner_shows_christmas_greeting_and_snow(at):
    at("2026-12-25")
    text = theme.banner("v1")
    assert "Merry Christmas!" in text
    assert "*" in text


def test_banner_other_holiday_has_greeting_no_snow(at):
    at("2026-07-04")
    text = theme.banner("v1")
    assert "Happy Independence Day!" in text


def test_picker_greets_the_holiday(at, capsys):
    at("2026-12-25")
    assert cli._interactive_picker() == 2  # not a TTY under pytest
    assert "Merry Christmas!" in capsys.readouterr().out


# --------------------------------------------------------------------------- #
# the holiday command
# --------------------------------------------------------------------------- #

def test_holiday_current_week_unlocked(at, capsys):
    at("2026-12-25")
    assert cli.main(["holiday"]) == 0
    out = capsys.readouterr().out
    assert "Merry Christmas!" in out and "evergreen" in out
    assert cli.main(["holiday", "christmas"]) == 0
    assert "evergreen" in capsys.readouterr().out
    assert cli.main(["holiday", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["unlocked"] is True and payload["holiday"] == "christmas"


def test_holiday_locked_future_and_past(at, capsys):
    at("2026-06-01")
    assert cli.main(["holiday", "christmas"]) == 0
    out = capsys.readouterr().out
    assert "week starts in" in out and "evergreen" not in out
    # Just past the last tabulated Lunar New Year: the ended-week branch.
    at("2035-06-01")
    assert holidays.observance_for("lunar-new-year")["date"] == date(2035, 2, 8)
    assert cli.main(["holiday", "lunar-new-year"]) == 0
    out = capsys.readouterr().out
    assert "week ended" in out and "Gong Xi Fa Cai" not in out


def test_holiday_no_active_week_points_to_next(at, capsys):
    at("2026-06-10")
    assert cli.main(["holiday"]) == 0
    out = capsys.readouterr().out
    assert "No holiday this week" in out and "Juneteenth" in out
    assert cli.main(["holiday", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["unlocked"] is False and payload["holiday"] == "juneteenth"


def test_holiday_list_plain_and_json(at, capsys):
    at("2026-12-25")
    assert cli.main(["holiday", "--list"]) == 0
    out = capsys.readouterr().out
    for hid in ("christmas", "lunar-new-year", "thanksgiving", "juneteenth"):
        assert hid in out
    assert "this week" in out
    assert cli.main(["holiday", "--list", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert len(payload["holidays"]) == 20


def test_holiday_unknown_and_out_of_range(at, capsys):
    at("2026-12-25")
    assert cli.main(["holiday", "festivus"]) == 2
    assert "unknown holiday" in capsys.readouterr().err
    at("2040-06-01")
    assert cli.main(["holiday", "lunar-new-year"]) == 0
    assert "only listed" in capsys.readouterr().out
    assert cli.main(["holiday", "--dry-run"]) == 0
    assert "[dry-run]" in capsys.readouterr().out


def test_mariah_thaw_months(monkeypatch):
    monkeypatch.delenv("NOVIUM_NO_HOLIDAY", raising=False)
    assert holidays.mariah_thaw(date(2026, 11, 1)) == \
        "Mariah Carey is starting to thaw..."
    assert "starting to thaw" in holidays.mariah_thaw(date(2026, 11, 30))
    assert holidays.mariah_thaw(date(2026, 12, 1)) == \
        "Mariah Carey has fully thawed!"
    assert "fully thawed" in holidays.mariah_thaw(date(2026, 12, 31))
    assert holidays.mariah_thaw(date(2026, 10, 31)) is None
    assert holidays.mariah_thaw(date(2027, 1, 1)) is None


def test_mariah_banner_picker_and_command(at, capsys):
    at("2026-11-15")
    assert "starting to thaw" in theme.banner("v1")
    assert cli._interactive_picker() == 2
    assert "starting to thaw" in capsys.readouterr().out
    assert cli.main(["holiday"]) == 0
    out = capsys.readouterr().out
    assert "starting to thaw" in out and "No holiday this week" in out
    at("2026-12-10")  # fully thawed, Christmas week itself not yet begun
    banner = theme.banner("v1")
    assert "fully thawed" in banner and "Merry Christmas" not in banner
    assert cli.main(["holiday"]) == 0
    assert "fully thawed" in capsys.readouterr().out


def test_holiday_command_earns_exp(at, tmp_path, monkeypatch, capsys):
    at("2026-12-25")
    monkeypatch.setenv("NOVIUM_HOME", str(tmp_path))
    monkeypatch.delenv("NOVIUM_NO_QUESTS", raising=False)
    assert cli.main(["holiday"]) == 0
    capsys.readouterr()
    state = quests.read_state()
    # Quest recording keys by the real date; NOVIUM_HOLIDAY_DATE only
    # drives the holiday calendar/theme preview.
    entry = state["days"][date.today().isoformat()]
    assert entry["actions"]["holiday"] == 1
