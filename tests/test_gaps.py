"""Which outages count as gaps, and for how long they can be filled."""

from datetime import UTC, datetime, timedelta

from custom_components.delta_m_series.gaps import Gap, GapTracker

NOON = datetime(2026, 12, 11, 20, tzinfo=UTC)


def minutes(count: float) -> datetime:
    return NOON + timedelta(minutes=count)


def test_a_rise_after_a_long_silence_is_a_gap_once_settled() -> None:
    """Home Assistant writes its own rows shortly after the hour, so the fill waits."""
    tracker = GapTracker()
    tracker.note(1000, NOON)
    tracker.note(1500, minutes(30))
    assert tracker.settled(minutes(31)) == []
    assert tracker.settled(minutes(32)) == [Gap(NOON, minutes(30), 1000, 1500)]


def test_short_silences_and_quiet_nights_are_not_gaps() -> None:
    tracker = GapTracker()
    tracker.note(1000, NOON)
    tracker.note(1100, minutes(10))
    tracker.note(1100, minutes(40))  # asleep: nothing was produced
    assert tracker.settled(minutes(60)) == []


def test_a_gap_the_curve_no_longer_covers_is_dropped() -> None:
    """The window is 193 samples of 5 minutes; a partly covered outage would put its energy in the wrong hours."""
    tracker = GapTracker()
    tracker.note(1000, NOON)
    tracker.note(1500, minutes(30))
    assert len(tracker.settled(minutes(965))) == 1
    assert tracker.expired(minutes(965)) == []
    assert tracker.expired(minutes(966)) == [Gap(NOON, minutes(30), 1000, 1500)]
    assert tracker.expired(minutes(966)) == []
    assert tracker.settled(minutes(40)) == []


def test_only_the_filled_gaps_are_forgotten() -> None:
    tracker = GapTracker()
    for value, at in ((1000, 0), (1500, 30), (1900, 60)):
        tracker.note(value, minutes(at))
    first, second = tracker.settled(minutes(70))
    tracker.filled([first], [])
    assert tracker.settled(minutes(70)) == [second]


def test_first_light_and_rejected_readings_are_not_gaps() -> None:
    """In both cases the inverter did answer in between."""
    tracker = GapTracker()
    tracker.note(1000, NOON)
    tracker.note(1049, minutes(30))
    tracker.doubt()
    tracker.note(9000, minutes(60))
    assert tracker.settled(minutes(90)) == []
