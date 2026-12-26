from tests.test_hazard_oscillation_prevented import (
    test_hazard_position_loop_sets_forced_reengage_after_retreat_exit as _hazard_loop_forces_reengage,
    test_normal_engage_attack_behavior_remains_valid as _normal_engage_attack_valid,
)


def test_hazard_position_loop_sets_forced_reengage_after_retreat_exit() -> None:
    _hazard_loop_forces_reengage()


def test_normal_engage_attack_behavior_remains_valid() -> None:
    _normal_engage_attack_valid()
