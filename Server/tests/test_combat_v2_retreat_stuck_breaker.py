from tests.test_retreat_stuck_breaker import (
    test_retreat_exits_when_distance_does_not_increase as _retreat_exits_on_no_distance_gain,
    test_retreat_exits_when_position_loop_is_detected as _retreat_exits_on_position_loop,
)


def test_retreat_exits_when_distance_does_not_increase() -> None:
    _retreat_exits_on_no_distance_gain()


def test_retreat_exits_when_position_loop_is_detected() -> None:
    _retreat_exits_on_position_loop()
