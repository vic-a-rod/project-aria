from datetime import UTC, date, datetime, timedelta
from math import prod

import pytest

from app.domain.priority import (
    PriorityInput,
    PriorityWeights,
    ResponsibilityKind,
    calculate_priority,
    calculate_responsibility_priority,
)


def test_completed_task_has_zero_priority() -> None:
    result = calculate_priority(
        importance=5,
        due_date=date(2026, 11, 9),
        estimated_minutes=30,
        is_completed=True,
        today=date(2026, 11, 9),
    )
    assert result.score == 0
    assert result.reasons == ["Task is complete."]


def test_overdue_important_task_ranks_above_distant_task() -> None:
    today = date(2026, 11, 9)
    overdue = calculate_priority(
        importance=5,
        due_date=today - timedelta(days=1),
        estimated_minutes=60,
        is_completed=False,
        today=today,
    )
    distant = calculate_priority(
        importance=3,
        due_date=today + timedelta(days=60),
        estimated_minutes=60,
        is_completed=False,
        today=today,
    )
    assert overdue.score > distant.score
    assert any("Overdue" in reason for reason in overdue.reasons)


@pytest.mark.parametrize(
    ("importance", "label", "factor"),
    [
        (1, "Optional", 1),
        (2, "Suggested", 1.3),
        (3, "Needed", 1.6),
        (4, "Required", 2),
        (5, "Highest", 2.5),
    ],
)
def test_task_explains_three_factors_and_undated_work_has_no_pressure(
    importance: int, label: str, factor: float
) -> None:
    result = calculate_priority(
        importance=importance,
        due_date=None,
        estimated_minutes=300,
        is_completed=False,
        today=date(2026, 11, 9),
    )
    assert result.score == round(100 * factor / 28.125, 1)
    assert result.reason_codes == ["importance", "deadline", "estimated_time"]
    assert [item.points for item in result.components] == [None, None, None]
    assert [item.multiplier for item in result.components] == [factor, 1, 1]
    assert result.reasons[0] == f"Importance: {label} (×{factor:g})."
    assert result.reasons[1] == "Deadline: No finish-by date (×1)."
    assert result.reasons[2] == "Estimated time: 5 hours estimated with no deadline (×1)."


def test_deadline_pressure_increases_each_day_from_distant_to_overdue() -> None:
    today = date(2026, 11, 9)
    results = [
        calculate_priority(
            importance=3,
            due_date=today + timedelta(days=days),
            estimated_minutes=60,
            is_completed=False,
            today=today,
        )
        for days in (60, 30, 29, 15, 14, 7, 2, 1, 0, -1)
    ]

    deadlines = [result.components[1].multiplier for result in results]
    assert all(earlier < later for earlier, later in zip(deadlines, deadlines[1:]))
    assert deadlines[-2:] == [4, 4.5]
    for result in results:
        product = prod(component.multiplier for component in result.components)
        assert result.score == round(100 * product / 28.125, 1)


def test_optional_task_due_today_can_outrank_a_distant_highest_task() -> None:
    today = date(2026, 11, 9)
    urgent, distant = [
        calculate_priority(
            importance=importance,
            due_date=today + timedelta(days=days),
            estimated_minutes=60,
            is_completed=False,
            today=today,
        )
        for importance, days in ((1, 0), (5, 30))
    ]

    assert urgent.components[0].multiplier < distant.components[0].multiplier
    assert urgent.components[1].multiplier > distant.components[1].multiplier
    assert urgent.score > distant.score


def test_estimated_time_adds_more_pressure_for_longer_work_and_closer_deadlines() -> None:
    today = date(2026, 11, 9)
    cases = [(300, 2), (60, 2), (300, 20), (300, 2)]
    long_soon, short_soon, long_later, repeated = [
        calculate_priority(
            importance=4,
            due_date=today + timedelta(days=days),
            estimated_minutes=minutes,
            is_completed=False,
            today=today,
        )
        for minutes, days in cases
    ]

    assert long_soon == repeated
    assert long_soon.score > short_soon.score
    assert long_soon.components[2].multiplier > short_soon.components[2].multiplier > 1
    assert long_soon.components[2].multiplier > long_later.components[2].multiplier > 1
    assert "5 hours to schedule across 3 days" in long_soon.reasons[2]


def test_task_score_is_bounded_without_a_fourth_factor() -> None:
    today = date(2026, 11, 9)
    result = calculate_priority(
        importance=5,
        due_date=today - timedelta(days=1),
        estimated_minutes=1440,
        is_completed=False,
        today=today,
        weights=PriorityWeights(task_overdue=6, task_effort_max=4),
    )

    assert result.score == 100
    assert result.reason_codes == ["importance", "deadline", "estimated_time"]
    assert prod(item.multiplier for item in result.components) > 28.125


def test_all_responsibility_kinds_use_the_same_explainable_engine() -> None:
    now = datetime(2026, 11, 9, 17, 0, tzinfo=UTC)
    inputs = [
        PriorityInput(ResponsibilityKind.TASK, 3, now + timedelta(days=2), 30),
        PriorityInput(
            ResponsibilityKind.EVENT,
            3,
            now + timedelta(days=2),
            60,
            is_fixed=True,
        ),
        PriorityInput(ResponsibilityKind.DEADLINE, 5, now + timedelta(days=2), 0),
        PriorityInput(
            ResponsibilityKind.APPLICATION,
            4,
            now + timedelta(days=2),
            0,
            application_status="interviewing",
        ),
        PriorityInput(ResponsibilityKind.FOLLOW_UP, 4, now + timedelta(days=2), 15),
    ]

    results = [calculate_responsibility_priority(item, now=now) for item in inputs]

    assert all(
        result.score == pytest.approx(sum(item.points for item in result.components))
        for result in results[1:]
    )
    assert results[0].components[0].multiplier == 1.6
    assert "fixed_commitment" in results[1].reason_codes
    assert "application_interviewing" in results[3].reason_codes
    assert "quick_win" in results[4].reason_codes


def test_weights_are_configurable_and_score_cap_is_reconciled() -> None:
    now = datetime(2026, 11, 9, 17, 0, tzinfo=UTC)
    result = calculate_responsibility_priority(
        PriorityInput(
            ResponsibilityKind.APPLICATION,
            5,
            now - timedelta(days=2),
            15,
            is_fixed=True,
            application_status="offer",
        ),
        now=now,
        weights=PriorityWeights(importance_per_level=12, overdue=50),
    )

    assert result.score == 100
    assert result.reason_codes[-1] == "score_cap"
    assert result.score == sum(component.points for component in result.components)


def test_priority_requires_explicit_aware_time() -> None:
    responsibility = PriorityInput(
        ResponsibilityKind.EVENT,
        3,
        datetime(2026, 11, 10, 17, 0, tzinfo=UTC),
        60,
    )

    with pytest.raises(ValueError, match="now must be timezone-aware"):
        calculate_responsibility_priority(
            responsibility,
            now=datetime(2026, 11, 9, 17, 0),
        )

