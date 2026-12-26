"""New-profile consequence projection; no rewards, death or progression writes."""
from app.services.combat_v2.raid_profile_contract import RAID_FULL, RaidAdmissionError

def resolve_outcome(*, boss_alive, raiders_alive, timed_out=False, technical_failure=False):
    """raid_outcome_v1: boss defeat has priority over simultaneous elimination."""
    if technical_failure:return None
    if not boss_alive:return "a"
    if timed_out or not raiders_alive:return "b"
    return None

def settlement_projection(initial_state, result, manifest):
    if initial_state.combat_profile != RAID_FULL or manifest.combat_profile != RAID_FULL:
        raise RaidAdmissionError("OUTCOME_PROFILE_MISMATCH", "settlement")
    terminal = [e for e in result.events if e.event_type == "BATTLE_ENDED"]
    if (len(terminal) != 1 or terminal[0].payload.get("winner_team") != result.winner_team
            or terminal[0].payload.get("end_reason") != result.end_reason or manifest.summary.winner_team != result.winner_team
            or result.battle_uuid != initial_state.battle_uuid or manifest.battle_uuid != result.battle_uuid):
        raise RaidAdmissionError("OUTCOME_MISMATCH", "terminal/result/manifest")
    technical = result.end_reason == "technical_failure"
    if technical and (result.winner_team is not None or manifest.summary.status != "cancelled"):
        raise RaidAdmissionError("TECHNICAL_VICTORY_FORBIDDEN", "settlement")
    states={state['combatant_id']:state for state in result.final_combatant_states}
    if set(states)!={p.combatant_id for p in initial_state.participants}:
        raise RaidAdmissionError("OUTCOME_STATE_INCOMPLETE","roster")
    expected=resolve_outcome(boss_alive=any(states[p.combatant_id]['hp']>0 for p in initial_state.participants if p.team_id=='b'),
        raiders_alive=any(states[p.combatant_id]['hp']>0 for p in initial_state.participants if p.team_id=='a'),
        timed_out=result.end_reason=='time_limit',technical_failure=technical)
    if (result.end_reason not in ('technical_failure','time_limit','elimination') or result.winner_team!=expected
            or (not technical and (expected is None or manifest.summary.status!='completed'))):
        raise RaidAdmissionError("OUTCOME_STATE_MISMATCH","final state")
    return dict(battle_uuid=result.battle_uuid, winner_team=result.winner_team,
                raiders_victory=not technical and result.winner_team == "a",
                boss_victory=not technical and result.winner_team == "b",
                combat_valid=not technical, progression_authorized=False)
