"""Energy guards on their own, with no Home Assistant."""

import logging
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.delta_m_series.const import RESTART_CONFIRM_READS
from custom_components.delta_m_series.guards import LifetimeGuard, TodayGuard

NOON = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)


def at(hours: float) -> datetime:
    return NOON + timedelta(hours=hours)


def accepted(watts: int, value: int) -> LifetimeGuard:
    guard = LifetimeGuard(watts)
    assert guard.check(value, NOON) == value
    return guard


def warnings_of(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]


@pytest.mark.parametrize(
    ("hours", "reading", "returned"),
    [
        (1, 6100, 6100),
        (1, 6101, 1000),
        (0, 1100, 1100),
        (0, 1101, 1000),
        (12, 61100, 61100),
        (12, 61101, 1000),
        (-1, 1100, 1100),
        (-1, 1101, 1000),
        (1, 1000, 1000),
        (1, 999, 1000),
        (1, 0, 1000),
        (1, None, 1000),
    ],
)
def test_lifetime_range_edges(hours: float, reading: int | None, returned: int) -> None:
    """A reading one watt-hour past either end, or a backward clock, must not move the counter wrongly."""
    assert accepted(4000, 1000).check(reading, at(hours)) == returned


def test_lifetime_bound_follows_the_rated_power() -> None:
    """The M8 produces twice what the M4 does, so a bound sized for the M4 would reject real production."""
    guard = accepted(8000, 1000)
    assert guard.check(11101, at(1)) == 1000
    assert guard.check(11100, at(1)) == 11100


def test_rejection_does_not_move_the_accepted_time() -> None:
    """If a rejection restarted the clock, a real step could never become reachable."""
    guard = accepted(4000, 1000)
    assert guard.check(9000, at(1)) == 1000
    assert guard.check(9000, at(2)) == 9000


def test_first_reading_after_a_restart_has_a_wide_limit() -> None:
    """Energy made while HA was down must show, and a wild first reading must not."""
    guard = LifetimeGuard(4000)
    guard.seed(1000)
    assert guard.check(999, NOON) == 1000
    assert guard.check(2881001, NOON) == 1000
    assert guard.check(2881000, NOON) == 2881000
    assert guard.check(2881101, NOON) == 2881000
    assert guard.check(2881100, NOON) == 2881100
    guard = LifetimeGuard(8000)
    guard.seed(1000)
    assert guard.check(5761001, NOON) == 1000
    assert guard.check(5761000, NOON) == 5761000


def test_restart_limit_ignores_time() -> None:
    """Repeated restarts must not hold back real energy, and a rejected first reading must not become the floor."""
    guard = LifetimeGuard(4000)
    guard.seed(1000)
    assert guard.check(2881001, NOON) == 1000
    assert guard.check(2881001, at(48)) == 1000
    assert guard.check(2000, at(48)) == 2000


def test_restart_over_the_limit_recovers_once_readings_agree(caplog: pytest.LogCaptureFixture) -> None:
    """After a very long outage the counter must catch up instead of staying frozen."""
    guard = LifetimeGuard(4000)
    guard.seed(1000)
    for n in range(RESTART_CONFIRM_READS - 1):
        assert guard.check(5000000 + n, at(n / 120)) == 1000
    assert guard.check(None, at(0.1)) == 1000
    assert guard.check(5000100, at(0.1)) == 5000100
    assert len(warnings_of(caplog)) == 2
    assert "Accepting lifetime energy reading 5000100" in warnings_of(caplog)[1]
    assert guard.check(9000000, at(0.1)) == 5000100


def test_restart_recovers_at_the_night_poll_rate() -> None:
    """Readings half an hour apart rise far more than 100 Wh and must still count as agreeing."""
    guard = LifetimeGuard(4000)
    guard.seed(1000)
    results = [guard.check(5000000 + 2000 * n, at(n / 2)) for n in range(RESTART_CONFIRM_READS)]
    assert results == [1000] * (RESTART_CONFIRM_READS - 1) + [5000000 + 2000 * (RESTART_CONFIRM_READS - 1)]


def test_readings_at_the_rise_limit_still_agree() -> None:
    """A reading exactly 100 Wh above the last is still possible, so it must count towards the confirmation."""
    guard = LifetimeGuard(4000)
    guard.seed(1000)
    results = [guard.check(5000000 + 100 * n, NOON) for n in range(RESTART_CONFIRM_READS)]
    assert results == [1000] * (RESTART_CONFIRM_READS - 1) + [5000000 + 100 * (RESTART_CONFIRM_READS - 1)]


def test_stuck_reading_is_not_believed_until_it_moves() -> None:
    """A wrong value repeated by the inverter would otherwise freeze the counter above every real reading."""
    guard = LifetimeGuard(4000)
    guard.seed(1000)
    for n in range(RESTART_CONFIRM_READS * 3):
        assert guard.check(5000000, at(n / 120)) == 1000
    assert guard.check(5000001, at(1)) == 5000001


def test_confirmation_ends_with_the_first_accepted_reading() -> None:
    """Once a reading is accepted the time since it sets the limit, so repeats must not get around it."""
    guard = accepted(4000, 1000)
    for n in range(RESTART_CONFIRM_READS * 2):
        assert guard.check(9000000 + n, NOON) == 1000


@pytest.mark.parametrize("odd", [0, 999, 4000000, 9000000])
def test_restart_confirmation_starts_over_when_readings_disagree(odd: int) -> None:
    """Scattered bad readings must never add up to a confirmation, and a reading below the stored one never shows."""
    guard = LifetimeGuard(4000)
    guard.seed(1000)
    rising = [5000000 + n for n in range(RESTART_CONFIRM_READS - 1)]
    for reading in [*rising, odd, *rising]:
        assert guard.check(reading, NOON) == 1000


def test_readings_below_the_stored_value_are_never_confirmed() -> None:
    """Home Assistant would count a drop as a meter reset."""
    guard = LifetimeGuard(4000)
    guard.seed(1000)
    for n in range(RESTART_CONFIRM_READS * 2):
        assert guard.check(900 + n, NOON) == 1000


def test_new_entry_takes_any_positive_first_reading() -> None:
    """With nothing stored there is nothing to compare with, but Home Assistant would still count a 0 as a reset."""
    guard = LifetimeGuard(4000)
    assert guard.check(0, NOON) is None
    assert guard.check(26299280, NOON) == 26299280
    assert LifetimeGuard(4000).check(1, NOON) == 1


def test_rejection_logs_once_per_episode(caplog: pytest.LogCaptureFixture) -> None:
    """A stuck bad reading must not fill the log every poll."""
    guard = accepted(4000, 1000)
    for _ in range(3):
        guard.check(9000, NOON)
    assert len(warnings_of(caplog)) == 1
    assert "9000" in warnings_of(caplog)[0]
    assert guard.check(1050, NOON) == 1050
    guard.check(9000, NOON)
    assert len(warnings_of(caplog)) == 2


def test_today_drop_needs_a_second_reading(caplog: pytest.LogCaptureFixture) -> None:
    """A single low reading must never show, while the midnight reset must follow one poll late."""
    caplog.set_level(logging.INFO)
    guard = TodayGuard()
    readings = [None, 50, 40, 50, 40, None, 30, 0, 0, 5]
    assert [guard.check(reading) for reading in readings] == [None, 50, 50, 50, 50, 50, 30, 30, 0, 5]
    assert len([r for r in caplog.records if r.levelno == logging.INFO]) == 3


def test_today_drop_after_a_repeated_reading_is_held() -> None:
    """An unchanged reading must not count as the first sight of a drop."""
    guard = TodayGuard()
    assert [guard.check(reading) for reading in [50, 50, 40, 50]] == [50, 50, 50, 50]


def test_today_seed_starts_the_guard() -> None:
    """After a restart the stored value is the one a drop is measured against."""
    guard = TodayGuard()
    guard.seed(1299)
    assert guard.check(5) == 1299
    assert guard.check(5) == 5
