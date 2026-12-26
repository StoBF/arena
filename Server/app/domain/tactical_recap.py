"""
Tactical battle recap / history MVP — derived from deterministic ``BattleSimulator`` log.

Produces compact JSON for storage on ``BattleResult.tactical_recap`` and GET ``/battle/room/{id}/result``.
Not a frame replay; explanation + phase grouping + tagged timeline.

When ``tactical_markers`` from the simulator are present, recap prefers stable ``category`` values
over substring heuristics on ``battle_log`` notes.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Set

from app.domain.tactical_marker_categories import (
    BROKEN_WILL,
    DIRECTIVE_FOCUS,
    FATIGUE,
    INTERCEPT,
    PANIC,
    PLAN_BREAK,
    PLAN_FOLLOW,
    PROTECT,
    REACTION_TRIGGER,
    SUPPORT_HEAL,
    TARGET_SHIFT,
    TRUST_ASSIST,
    category_to_recap_bucket,
)

# Latest recap when simulator supplies ``tactical_markers`` (structured_events + recap_source).
RECAP_SCHEMA_VERSION = 2
# Stored legacy rows / heuristic-only builds (log substring tagging).
RECAP_SCHEMA_VERSION_HEURISTIC_ONLY = 1

_PHASE_ORDER = ("Engagement", "Mid-fight", "Fatigue")


def _phase_name(round_num: int) -> str:
    if round_num <= 4:
        return "Engagement"
    if round_num <= 8:
        return "Mid-fight"
    return "Fatigue"


def _bm_int(bm: Dict[str, Any], key: str) -> int:
    if not bm or key not in bm:
        return -1
    v = bm[key]
    if isinstance(v, int):
        return v if v > 0 else -1
    s = str(v).strip()
    return int(s) if s.isdigit() else -1


def directive_brief_for_recap(team_dir: Dict[str, Any], hero_names: Dict[int, str]) -> str:
    """One-line team plan for recap (both teams' plans are stored; client picks viewer context)."""
    if not team_dir:
        return "No team plan recorded."
    bm = team_dir.get("board_markers") if isinstance(team_dir.get("board_markers"), dict) else {}
    bm = dict(bm) if isinstance(bm, dict) else {}
    p1 = _bm_int(bm, "primary_target_hero_id")
    p2 = _bm_int(bm, "protect_hero_id")
    p3 = _bm_int(bm, "control_target_hero_id")
    phase = str(team_dir.get("phase_trigger", "") or "").strip() or "—"
    parts: List[str] = []
    parts.append("Focus %s" % (hero_names.get(p1, "—") if p1 > 0 else "—"))
    parts.append("Protect %s" % (hero_names.get(p2, "—") if p2 > 0 else "—"))
    parts.append("Control %s" % (hero_names.get(p3, "—") if p3 > 0 else "—"))
    parts.append("Phase rule: %s" % phase)
    return " · ".join(parts)


def _classify_tags(note: str, action: str) -> List[str]:
    n = (note or "").lower()
    a = (action or "").lower()
    tags: Set[str] = set()
    if "trust" in n or "bond" in n:
        tags.add("trust")
    if "reactive" in n or "rx1" in n or "legacy hp" in n:
        tags.add("reaction")
    if "directive" in n or "team focus" in n or "order lock" in n:
        tags.add("directive")
    if "broke plan" in n or "fallback" in n:
        tags.add("plan_break")
    if "broken will" in n or "will broken" in n or "morale" in n:
        tags.add("broken_will")
    if "fatigue" in n or "stamina gate" in n or "exhausted" in n or "shaky damage" in n:
        tags.add("fatigue")
    if "panic" in n:
        tags.add("panic")
    if "intercept" in n:
        tags.add("intercept")
    if "protect_ally" in n or "protect directive" in n or ("reactive" in n and "protect" in n):
        tags.add("protect")
    if "discipline" in n and "followed plan" in n:
        tags.add("discipline")
    if a == "heal" or "heal" in n:
        tags.add("support")
    if a == "rest" or "rest" in n or "conserve" in n:
        tags.add("rest")
    return sorted(tags)


def _event_category(action: str, tags: List[str]) -> str:
    a = (action or "").lower()
    if a == "heal":
        return "heal"
    if a == "rest":
        return "rest"
    if "reaction" in tags or "protect" in tags or "intercept" in tags:
        return "reaction"
    if "attack" in a or a == "basic_attack" or (action and action not in ("rest", "heal")):
        return "strike"
    return "other"


def _compact_timeline_text(entry: Dict[str, Any]) -> str:
    actor = str(entry.get("actor_name") or "?")
    act = str(entry.get("action") or "")
    tgt = str(entry.get("target_name") or "")
    r = int(entry.get("round") or 0)
    note = str(entry.get("note") or "")
    base = "R%d %s — %s" % (r, actor, act)
    if tgt and tgt != "None":
        base += " → %s" % tgt
    if note:
        snip = note if len(note) <= 140 else note[:137] + "…"
        base += " · %s" % snip
    return base


def _marker_display_category(marker: Dict[str, Any]) -> str:
    """Timeline ``category`` for debrief UI (coarse: strike / heal / rest / reaction / other)."""
    cat = str(marker.get("category") or "")
    meta = marker.get("meta") if isinstance(marker.get("meta"), dict) else {}
    if cat in (SUPPORT_HEAL, PROTECT):
        return "heal"
    if cat == REACTION_TRIGGER:
        if meta.get("rest_source"):
            return "rest"
        return "reaction"
    if cat == FATIGUE:
        return "rest"
    if cat in (DIRECTIVE_FOCUS, TARGET_SHIFT, INTERCEPT):
        return "strike"
    if cat in (TRUST_ASSIST,):
        return "reaction"
    if cat in (PLAN_FOLLOW, PLAN_BREAK, BROKEN_WILL, PANIC):
        return "other"
    return "other"


def _marker_timeline_text(marker: Dict[str, Any], hero_names: Dict[int, str]) -> str:
    r = int(marker.get("round") or 0)
    aid = int(marker.get("actor_id") or 0)
    actor = hero_names.get(aid, "#%d" % aid)
    cat = str(marker.get("category") or "")
    tid = marker.get("target_id")
    base = "R%d %s — %s" % (r, actor, cat)
    if tid is not None and str(tid).strip().lstrip("-").isdigit():
        tgn = hero_names.get(int(tid), "#%s" % tid)
        base += " → %s" % tgn
    tx = str(marker.get("text") or "").strip()
    if tx:
        snip = tx if len(tx) <= 140 else tx[:137] + "…"
        base += " · %s" % snip
    return base


def _tags_from_marker(marker: Dict[str, Any]) -> List[str]:
    bucket = category_to_recap_bucket(str(marker.get("category") or ""))
    extra = marker.get("tags") if isinstance(marker.get("tags"), list) else []
    out: Set[str] = {bucket}
    for x in extra:
        if isinstance(x, str) and x.strip():
            out.add(x.strip())
    return sorted(out)


def _phase_bullets_legacy(st: Dict[str, int]) -> List[str]:
    bullets: List[str] = []
    if st.get("directive", 0):
        bullets.append("Directive / order-lock beats: %d" % st["directive"])
    if st.get("trust", 0):
        bullets.append("Trust- or bond-tagged moments: %d" % st["trust"])
    if st.get("reaction", 0) or st.get("protect", 0) or st.get("intercept", 0):
        rx = st.get("reaction", 0) + st.get("protect", 0) + st.get("intercept", 0)
        bullets.append("Reactive / protect / intercept events: ~%d" % rx)
    if st.get("plan_break", 0):
        bullets.append("Plan breaks recorded: %d" % st["plan_break"])
    if st.get("broken_will", 0):
        bullets.append("Broken-will pressure: %d" % st["broken_will"])
    if st.get("fatigue", 0) or st.get("panic", 0):
        bullets.append(
            "Fatigue / stamina gates / panic: %d"
            % (st.get("fatigue", 0) + st.get("panic", 0))
        )
    if not bullets:
        bullets.append("No standout tagged beats in this phase (mostly routine exchanges).")
    return bullets[:6]


def _phase_bullets_markers(st: Dict[str, int]) -> List[str]:
    """Phase bullets when stats come from structured markers (superset of legacy lines)."""
    bullets: List[str] = []
    if st.get("directive", 0):
        bullets.append("Directive / order-lock beats: %d" % st["directive"])
    if st.get("trust", 0):
        bullets.append("Trust- or bond-tagged moments: %d" % st["trust"])
    if st.get("reaction", 0) or st.get("protect", 0) or st.get("intercept", 0):
        rx = st.get("reaction", 0) + st.get("protect", 0) + st.get("intercept", 0)
        bullets.append("Reactive / protect / intercept events: ~%d" % rx)
    if st.get("discipline", 0):
        bullets.append("Plan discipline (followed orders): %d" % st["discipline"])
    if st.get("plan_break", 0):
        bullets.append("Plan breaks recorded: %d" % st["plan_break"])
    if st.get("broken_will", 0):
        bullets.append("Broken-will pressure: %d" % st["broken_will"])
    if st.get("fatigue", 0) or st.get("panic", 0):
        bullets.append(
            "Fatigue / stamina gates / panic: %d"
            % (st.get("fatigue", 0) + st.get("panic", 0))
        )
    if st.get("support", 0):
        bullets.append("Support / sustain: %d" % st["support"])
    if st.get("target_shift", 0):
        bullets.append("Target / focus shifts: %d" % st["target_shift"])
    if st.get("emotion", 0):
        bullets.append("Temperament / emotional beats: %d" % st["emotion"])
    if not bullets:
        bullets.append("No standout tagged beats in this phase (mostly routine exchanges).")
    return bullets[:6]


def _build_recap_from_markers(
    *,
    tactical_markers: List[Dict[str, Any]],
    winner_team: str,
    rounds_played: int,
    team_directive_a: Dict[str, Any],
    team_directive_b: Dict[str, Any],
    hero_names: Dict[int, str],
    hero_team: Dict[int, str],
) -> Dict[str, Any]:
    followed: Dict[int, int] = {}
    broke: Dict[int, int] = {}
    for m in tactical_markers:
        aid = int(m.get("actor_id") or 0)
        if aid <= 0:
            continue
        cat = str(m.get("category") or "")
        if cat == PLAN_FOLLOW:
            followed[aid] = followed.get(aid, 0) + 1
        elif cat == PLAN_BREAK:
            broke[aid] = broke.get(aid, 0) + 1

    def adherence_for_team(team: str) -> Dict[str, Any]:
        ids = [hid for hid, t in hero_team.items() if t == team]
        f = sum(followed.get(h, 0) for h in ids)
        b = sum(broke.get(h, 0) for h in ids)
        total = f + b
        ratio = (f / total) if total > 0 else None
        strong: List[str] = []
        weak: List[str] = []
        for hid in ids:
            ff = followed.get(hid, 0)
            bb = broke.get(hid, 0)
            tt = ff + bb
            nm = hero_names.get(hid, "#%d" % hid)
            if tt == 0:
                continue
            if bb == 0 and ff > 0:
                strong.append(nm)
            elif bb > ff:
                weak.append(nm)
        return {
            "followed_events": f,
            "broke_plan_events": b,
            "follow_ratio": round(ratio, 3) if ratio is not None else None,
            "heroes_strong_adherence": strong[:6],
            "heroes_weak_adherence": weak[:6],
        }

    all_rows: List[Dict[str, Any]] = []
    for m in tactical_markers:
        r = int(m.get("round") or 0)
        ph = str(m.get("phase") or "").strip() or _phase_name(r)
        aid = int(m.get("actor_id") or 0)
        tid: Optional[int] = None
        tv = m.get("target_id")
        if tv is not None and str(tv).strip().lstrip("-").isdigit():
            tid = int(tv)
        tags = _tags_from_marker(m)
        row = {
            "round": r,
            "phase": ph,
            "actor_id": aid,
            "target_id": tid,
            "category": _marker_display_category(m),
            "tactic_category": str(m.get("category") or ""),
            "text": _marker_timeline_text(m, hero_names),
            "tags": tags,
        }
        all_rows.append(row)

    max_tl = 50
    if len(all_rows) <= max_tl:
        timeline = all_rows
    else:
        priority_idx: List[int] = []
        normal_idx: List[int] = []
        for i, row in enumerate(all_rows):
            if row["tags"] or row["category"] != "strike":
                priority_idx.append(i)
            else:
                normal_idx.append(i)
        keep: Set[int] = set()
        for i in priority_idx[:max_tl]:
            keep.add(i)
        need = max_tl - len(keep)
        for j in normal_idx:
            if need <= 0:
                break
            keep.add(j)
            need -= 1
        timeline = [all_rows[i] for i in sorted(keep)]

    phase_stats: Dict[str, Dict[str, int]] = {p: {} for p in _PHASE_ORDER}
    for m in tactical_markers:
        r = int(m.get("round") or 0)
        ph = str(m.get("phase") or "").strip() or _phase_name(r)
        if ph not in phase_stats:
            continue
        bucket = category_to_recap_bucket(str(m.get("category") or ""))
        phase_stats[ph][bucket] = phase_stats[ph].get(bucket, 0) + 1

    phase_recaps = []
    ranges = {"Engagement": (1, 4), "Mid-fight": (5, 8), "Fatigue": (9, 99)}
    for ph in _PHASE_ORDER:
        lo, hi = ranges[ph]
        phase_recaps.append(
            {
                "phase": ph,
                "round_from": lo,
                "round_to": hi,
                "bullets": _phase_bullets_markers(phase_stats.get(ph, {})),
            }
        )

    trust_hits = sum(1 for m in tactical_markers if str(m.get("category") or "") == TRUST_ASSIST)
    fatigue_hits = sum(1 for m in tactical_markers if str(m.get("category") or "") == FATIGUE)
    will_hits = sum(1 for m in tactical_markers if str(m.get("category") or "") == BROKEN_WILL)
    panic_hits = sum(1 for m in tactical_markers if str(m.get("category") or "") == PANIC)
    fatigue_hits += panic_hits

    narrative: List[str] = []
    narrative.append(
        "Battle ended round %d — winner: team %s."
        % (rounds_played, winner_team)
    )
    ra = adherence_for_team("a").get("follow_ratio")
    rb = adherence_for_team("b").get("follow_ratio")
    if ra is not None and rb is not None:
        narrative.append(
            "Plan adherence (from tactical markers): team A ~%.0f%% / team B ~%.0f%% of discipline checks logged as followed."
            % (ra * 100, rb * 100)
        )
    if trust_hits:
        narrative.append(
            "Trust-assisted coordination appeared in %d marker(s) (heals, focus, intercept timing, etc.)."
            % trust_hits
        )
    if fatigue_hits:
        narrative.append(
            "Fatigue or panic pressure showed up in %d marker(s) — late-phase output may have wobbled."
            % fatigue_hits
        )
    if will_hits:
        narrative.append(
            "Broken-will pressure was recorded %d time(s) — morale mattered."
            % will_hits
        )
    emotion_hits = sum(
        1
        for m in tactical_markers
        if category_to_recap_bucket(str(m.get("category") or "")) == "emotion"
    )
    if emotion_hits:
        narrative.append(
            "Temperament and loyalty shaped %d notable emotional beat(s) in the fight."
            % emotion_hits
        )

    dir_a = directive_brief_for_recap(team_directive_a, hero_names)
    dir_b = directive_brief_for_recap(team_directive_b, hero_names)

    summary = {
        "rounds_played": rounds_played,
        "winner_team": winner_team,
        "directives": {"team_a": dir_a, "team_b": dir_b},
        "adherence_team_a": adherence_for_team("a"),
        "adherence_team_b": adherence_for_team("b"),
        "counts": {
            "trust_tagged_events": trust_hits,
            "fatigue_tagged_events": fatigue_hits,
            "broken_will_tagged_events": will_hits,
        },
    }

    trust_highlights: List[str] = []
    for m in tactical_markers:
        if str(m.get("category") or "") != TRUST_ASSIST:
            continue
        trust_highlights.append(_marker_timeline_text(m, hero_names))
        if len(trust_highlights) >= 5:
            break

    emotional_highlights: List[str] = []
    for m in tactical_markers:
        if category_to_recap_bucket(str(m.get("category") or "")) != "emotion":
            continue
        emotional_highlights.append(_marker_timeline_text(m, hero_names))
        if len(emotional_highlights) >= 6:
            break

    return {
        "schema_version": RECAP_SCHEMA_VERSION,
        "recap_source": "markers",
        "structured_events": list(tactical_markers),
        "summary": summary,
        "phase_recaps": phase_recaps,
        "timeline": timeline,
        "narrative": narrative[:8],
        "trust_highlights": trust_highlights,
        "emotional_highlights": emotional_highlights,
    }


def _build_recap_heuristic(
    *,
    battle_log: List[Dict[str, Any]],
    winner_team: str,
    rounds_played: int,
    team_directive_a: Dict[str, Any],
    team_directive_b: Dict[str, Any],
    hero_names: Dict[int, str],
    hero_team: Dict[int, str],
) -> Dict[str, Any]:
    followed: Dict[int, int] = {}
    broke: Dict[int, int] = {}
    for e in battle_log:
        aid = int(e.get("actor_id") or 0)
        if aid <= 0:
            continue
        note = str(e.get("note") or "").lower()
        if "followed plan" in note:
            followed[aid] = followed.get(aid, 0) + 1
        if "broke plan" in note:
            broke[aid] = broke.get(aid, 0) + 1

    def adherence_for_team(team: str) -> Dict[str, Any]:
        ids = [hid for hid, t in hero_team.items() if t == team]
        f = sum(followed.get(h, 0) for h in ids)
        b = sum(broke.get(h, 0) for h in ids)
        total = f + b
        ratio = (f / total) if total > 0 else None
        strong: List[str] = []
        weak: List[str] = []
        for hid in ids:
            ff = followed.get(hid, 0)
            bb = broke.get(hid, 0)
            tt = ff + bb
            nm = hero_names.get(hid, "#%d" % hid)
            if tt == 0:
                continue
            if bb == 0 and ff > 0:
                strong.append(nm)
            elif bb > ff:
                weak.append(nm)
        return {
            "followed_events": f,
            "broke_plan_events": b,
            "follow_ratio": round(ratio, 3) if ratio is not None else None,
            "heroes_strong_adherence": strong[:6],
            "heroes_weak_adherence": weak[:6],
        }

    all_rows: List[Dict[str, Any]] = []
    for e in battle_log:
        tags = _classify_tags(str(e.get("note", "")), str(e.get("action", "")))
        action = str(e.get("action", ""))
        cat = _event_category(action, tags)
        r = int(e.get("round") or 0)
        tid: Optional[int] = None
        tv = e.get("target_id")
        if tv is not None and str(tv).strip().lstrip("-").isdigit():
            tid = int(tv)
        row = {
            "round": r,
            "phase": _phase_name(r),
            "actor_id": int(e.get("actor_id") or 0),
            "target_id": tid,
            "category": cat,
            "text": _compact_timeline_text(e),
            "tags": tags,
        }
        all_rows.append(row)

    max_tl = 50
    if len(all_rows) <= max_tl:
        timeline = all_rows
    else:
        priority_idx: List[int] = []
        normal_idx: List[int] = []
        for i, row in enumerate(all_rows):
            if row["tags"] or row["category"] != "strike":
                priority_idx.append(i)
            else:
                normal_idx.append(i)
        keep: Set[int] = set()
        for i in priority_idx[:max_tl]:
            keep.add(i)
        need = max_tl - len(keep)
        for j in normal_idx:
            if need <= 0:
                break
            keep.add(j)
            need -= 1
        timeline = [all_rows[i] for i in sorted(keep)]

    phase_stats: Dict[str, Dict[str, int]] = {p: {} for p in _PHASE_ORDER}
    for row in all_rows:
        ph = row["phase"]
        if ph not in phase_stats:
            continue
        for t in row["tags"]:
            phase_stats[ph][t] = phase_stats[ph].get(t, 0) + 1

    phase_recaps = []
    ranges = {"Engagement": (1, 4), "Mid-fight": (5, 8), "Fatigue": (9, 99)}
    for ph in _PHASE_ORDER:
        lo, hi = ranges[ph]
        phase_recaps.append(
            {
                "phase": ph,
                "round_from": lo,
                "round_to": hi,
                "bullets": _phase_bullets_legacy(phase_stats.get(ph, {})),
            }
        )

    trust_hits = sum(1 for e in battle_log if "trust" in str(e.get("note", "")).lower())
    fatigue_hits = sum(
        1
        for e in battle_log
        if any(
            x in str(e.get("note", "")).lower()
            for x in ("fatigue phase", "stamina gate", "exhausted", "shaky damage", "panic")
        )
    )
    will_hits = sum(
        1
        for e in battle_log
        if "broken will" in str(e.get("note", "")).lower()
        or "will broken" in str(e.get("note", "")).lower()
    )

    narrative: List[str] = []
    narrative.append(
        "Battle ended round %d — winner: team %s."
        % (rounds_played, winner_team)
    )
    ra = adherence_for_team("a").get("follow_ratio")
    rb = adherence_for_team("b").get("follow_ratio")
    if ra is not None and rb is not None:
        narrative.append(
            "Plan adherence (from event notes): team A ~%.0f%% / team B ~%.0f%% of discipline checks logged as “followed”."
            % (ra * 100, rb * 100)
        )
    if trust_hits:
        narrative.append(
            "Trust or bond influenced roughly %d logged beats (heals, focus, intercept timing, panic dampening, etc.)."
            % trust_hits
        )
    if fatigue_hits:
        narrative.append(
            "Fatigue or stamina pressure showed up in %d events — late-phase damage and discipline may have wobbled."
            % fatigue_hits
        )
    if will_hits:
        narrative.append(
            "Broken-will or chaos targeting appeared %d times — morale pressure mattered."
            % will_hits
        )

    dir_a = directive_brief_for_recap(team_directive_a, hero_names)
    dir_b = directive_brief_for_recap(team_directive_b, hero_names)

    summary = {
        "rounds_played": rounds_played,
        "winner_team": winner_team,
        "directives": {"team_a": dir_a, "team_b": dir_b},
        "adherence_team_a": adherence_for_team("a"),
        "adherence_team_b": adherence_for_team("b"),
        "counts": {
            "trust_tagged_events": trust_hits,
            "fatigue_tagged_events": fatigue_hits,
            "broken_will_tagged_events": will_hits,
        },
    }

    trust_highlights: List[str] = []
    for e in battle_log:
        note = str(e.get("note", ""))
        if "trust" in note.lower() or "bond" in note.lower():
            trust_highlights.append(_compact_timeline_text(e))
            if len(trust_highlights) >= 5:
                break

    return {
        "schema_version": RECAP_SCHEMA_VERSION_HEURISTIC_ONLY,
        "recap_source": "heuristic",
        "summary": summary,
        "phase_recaps": phase_recaps,
        "timeline": timeline,
        "narrative": narrative[:8],
        "trust_highlights": trust_highlights,
    }


def build_tactical_recap(
    *,
    battle_log: List[Dict[str, Any]],
    winner_team: str,
    rounds_played: int,
    team_directive_a: Dict[str, Any],
    team_directive_b: Dict[str, Any],
    hero_names: Dict[int, str],
    hero_team: Dict[int, str],
    tactical_markers: Optional[List[Dict[str, Any]]] = None,
    planning_governance: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Build structured recap. ``hero_team`` maps hero_id -> 'a' | 'b'.

    If ``tactical_markers`` is non-empty, recap uses stable simulator categories and stores
    a copy in ``structured_events``. Otherwise falls back to log substring heuristics (legacy rows
    and tests without markers).

    Optional ``planning_governance`` (captain ids + plan versions) is attached to the recap when provided.
    """
    markers = tactical_markers if tactical_markers else []
    if markers:
        out = _build_recap_from_markers(
            tactical_markers=markers,
            winner_team=winner_team,
            rounds_played=rounds_played,
            team_directive_a=team_directive_a,
            team_directive_b=team_directive_b,
            hero_names=hero_names,
            hero_team=hero_team,
        )
    else:
        out = _build_recap_heuristic(
            battle_log=battle_log,
            winner_team=winner_team,
            rounds_played=rounds_played,
            team_directive_a=team_directive_a,
            team_directive_b=team_directive_b,
            hero_names=hero_names,
            hero_team=hero_team,
        )
    if planning_governance:
        out["planning_governance"] = planning_governance
    return out
