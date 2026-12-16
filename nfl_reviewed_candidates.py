"""Isolated full-pool NFL fixed-candidate review, not a lineup optimizer."""
from datetime import date
import math
from nfl_daily_audit import audit_nfl_daily, team, game
from nfl_projection_review import stamp, nonempty, review_nfl_projections
from nfl_reviewed_evidence import review_nfl_mean_gaps
from nfl_pool_adapter import build_nfl_snapshot
from nfl_prelock_challenger import compare_prelock_candidates
from nfl_roster_evidence import ROSTER_SELECTABLE, provisional_player, reconcile_roster
from nfl_workload_scenarios import compare_mvp_assignments

def compare_reviewed_nfl(contest_raw,daily_raw,*,contest_id,single_game,slate_date,
                         cutoff_utc,daily_capture,evidence,candidates,salary_cap,review_only=False,
                         game_day_roster_evidence=None, reviewed_projection_evidence=None,
                         verified_snapshot_aliases=False, pre_report_provisional=False):
    """Rank fixed rosters only after every eligible player has a reviewed score.

    Capture provenance is caller-attested, not authenticated by this tool.
    Strict DAILY is preserved. Exact, explicit baseline reviews and missing
    scores both require two independent compatible source families.
    This is a research-only comparison, not an official availability check,
    contest-rule certification, optimizer or live release. Supplied game-day
    evidence enables strict roster review before any ranking.
    """
    date.fromisoformat(slate_date)
    cutoff=stamp(cutoff_utc)
    if type(pre_report_provisional) is not bool or (pre_report_provisional and (
            not review_only or game_day_roster_evidence is None)):
        raise ValueError('Provisional review requires an explicit, possibly incomplete official roster.')
    if type(salary_cap) is not int or salary_cap<=0:
        raise ValueError("Explicit positive contest salary cap required")
    audit=audit_nfl_daily(contest_raw,daily_raw,contest_id=contest_id,single_game=single_game,
                          verified_snapshot_aliases=verified_snapshot_aliases)
    if not isinstance(daily_capture,dict) or daily_capture.get("daily_sha256")!=audit["daily_sha256"]:
        raise ValueError("DAILY capture must reference exact uploaded bytes")
    if daily_capture.get("slate_date")!=slate_date or daily_capture.get("contest_id")!=str(contest_id):
        raise ValueError("DAILY capture identity mismatch")
    if not nonempty(daily_capture.get("source_record_id")) or daily_capture.get("reviewed") is not True:
        raise ValueError("Explicit reviewed capture provenance required")
    observed=stamp(daily_capture.get("observed_at"))
    if not 0<=(cutoff-observed).total_seconds()<=24*3600:
        raise ValueError("DAILY capture stale or post-cutoff")
    review=review_nfl_projections(audit,evidence,cutoff_utc=cutoff_utc,slate_date=slate_date)
    by_id={r["player_id"]:r for r in review["rows"]}
    roster_review = None
    roster_decisions = {}
    if game_day_roster_evidence is not None:
        if (not isinstance(game_day_roster_evidence, list)
                or any(not isinstance(row, dict) for row in game_day_roster_evidence)):
            raise ValueError("Game-day roster evidence must be a list of records")
        roster_review = reconcile_roster([
            dict(player_id=p["player_id"], team=p["team"], game=p["game"], contest_status=p["status"],
                 positions=p["positions"])
            for p in audit["players"]
        ], game_day_roster_evidence, cutoff_utc=cutoff_utc)
        roster_decisions = {r["player_id"]:r["decision"] for r in roster_review["rows"]}
    reviewed_gaps = None
    if reviewed_projection_evidence is not None:
        reviewed_gaps = review_nfl_mean_gaps(
            audit, reviewed_projection_evidence, cutoff_utc=cutoff_utc, slate_date=slate_date,
            roster_evidence=game_day_roster_evidence, roster=roster_review,
            pre_report_provisional=pre_report_provisional)
    accepted=[]
    unresolved=[]
    excluded=[]
    for p in audit["players"]:
        pid=p["player_id"]
        decision = roster_decisions.get(pid)
        if decision == "confirmed_inactive" or (p["status"] == "out"
                and decision in (None, "contest_out_unverified")):
            excluded.append(pid)
            continue
        provisional = pre_report_provisional and provisional_player(p, decision)
        if decision is not None and decision not in ROSTER_SELECTABLE and not provisional:
            reason = ('contest_injury_flag_requires_review' if pre_report_provisional and p['injury_flag']
                      and decision == 'unresolved_requires_game_day_evidence' else decision)
            unresolved.append({"player_id": pid, "player": p["player"], "reason": reason})
            continue
        r=by_id[pid]
        # A numeric score does not resolve conflicting contest/export identity
        # or price evidence. Keep the contest price authoritative, but require
        # explicit reconciliation before using the potentially mismatched export.
        hard_issues=sorted(set(p["issues"]) & {"ambiguous_identity","position_layout_mismatch","daily_salary_mismatch",
                                             "invalid_daily_special_layout","invalid_daily_special_salary",
                                             "daily_special_value_mismatch"})
        if hard_issues:
            unresolved.append({"player_id":pid,"player":p["player"],"reason":"contest_daily_conflict","issues":hard_issues})
            continue
        score=p["projection_fd"]
        origin="DAILY"
        score_observed_at=daily_capture["observed_at"]
        score_records=[daily_capture["source_record_id"]]
        new_review = reviewed_gaps['rows'].get(pid) if reviewed_gaps else None
        if new_review is not None and (new_review['decision'] == 'candidate_disputed_workload_hold' or
                new_review.get('baseline_review', {}).get('decision') == 'use_gap_role_review' and
                new_review['decision'] != 'candidate_role_supported_gap'):
            unresolved.append({'player_id':pid,'player':p['player'],'reason':new_review['decision']})
            continue
        if score is not None and new_review is not None and new_review.get('reviewed_baseline_fd') is not None:
            score = new_review['reviewed_baseline_fd']
            origin = ('reviewed_published_projection_baseline'
                      if new_review['decision'] in {'strong_published_projection_consensus',
                                                    'reviewed_moderate_published_projection',
                                                    'reviewed_deep_published_projection'}
                      else 'candidate_role_supported_projection_baseline'
                      if new_review['decision'] in {'candidate_role_supported_gap', 'candidate_bounded_role_review'}
                      else 'reviewed_independent_mean_baseline')
            records = new_review['source_records']
            score_observed_at = max((record['observed_at'] for record in records), key=stamp)
            score_records = [record['source_record_id'] for record in records]
        elif score is None and new_review is not None:
            score = new_review['reviewed_gap_fd']
            if score is None:
                unresolved.append({"player_id": pid, "player": p["player"], "reason": new_review['decision']})
                continue
            origin = ('reviewed_published_projection_gap'
                      if new_review['decision'] == 'reviewed_published_projection_gap'
                      else 'candidate_role_supported_projection_gap'
                      if new_review['decision'] == 'candidate_role_supported_gap'
                      else 'reviewed_independent_mean_gap')
            records = new_review['source_records']
            score_observed_at = max((record['observed_at'] for record in records), key=stamp)
            score_records = [record['source_record_id'] for record in records]
        elif r["decision"] in {"source_disagreement","baseline_disagreement"}:
            unresolved.append({"player_id":pid,"player":p["player"],"reason":r["decision"]})
            continue
        elif (not provisional and decision != "verified_team_unit" and score is None
              and r["decision"]=="corroborated_gap_review"):
            score=r["review_consensus_fd"]
            origin="experimental_independent_consensus"
            records=r["accepted_source_records"]
            score_observed_at=max((record["observed_at"] for record in records),key=stamp)
            score_records=[record["source_record_id"] for record in records]
        if (reviewed_projection_evidence and reviewed_projection_evidence.get('admission_policy') is not None
                and score == 0 and origin == 'DAILY'):
            unresolved.append({'player_id':pid, 'player':p['player'], 'reason':'zero_daily_requires_gap_role_review'})
            continue
        if type(score) not in (int,float) or not math.isfinite(score):
            unresolved.append({"player_id":pid,"player":p["player"],"reason":"missing_reviewed_score"})
            continue
        if not -30<=score<=150:
            unresolved.append({"player_id":pid,"player":p["player"],"reason":"score_outside_review_bounds"})
            continue
        accepted.append({**p,"projection_fd":score,"score_origin":origin,
                         "slate_date":slate_date,"asof_utc":score_observed_at,
                         "score_source_record_ids":score_records})
        if pre_report_provisional:
            accepted[-1]['availability_phase'] = 'provisional_pending' if provisional else decision
    report={"contest_id":str(contest_id),"slate_date":slate_date,"cutoff_utc":cutoff_utc,
            "contest_sha256":audit["contest_sha256"],"daily_sha256":audit["daily_sha256"],
            "daily_capture":daily_capture,"source_review":review,"salary_cap":salary_cap,
            "eligible_players":len(audit["players"])-len(excluded),
            "contest_export_eligible_players":audit["eligible_players"],"roster_review":roster_review,
            "accepted_players":accepted,
            "excluded_out_ids":excluded,"unresolved":unresolved,"rankings":[],
            "ready":False,"certified":False,
            "warning":"Experimental fixed-roster comparison only. No official status certification, full contest-rule certification or live recommendation."}
    if reviewed_gaps is not None:
        report['reviewed_gap_evidence'] = reviewed_gaps
    for alias_key in ('verified_snapshot_aliases', 'verified_identity_aliases'):
        if alias_key in audit:
            report[alias_key] = audit[alias_key]
    if pre_report_provisional or unresolved or not accepted or len(accepted)!=report["eligible_players"]:
        return report
    if review_only:
        if candidates:
            raise ValueError("Review-only mode cannot rank fixed candidates")
        report["ready"]=True
        return report
    if not isinstance(candidates,list) or not candidates or any(not isinstance(c,dict) for c in candidates):
        raise ValueError("Supply at least one fixed candidate")
    ids=[c.get("candidate_id") for c in candidates]
    if any(not nonempty(i) for i in ids) or len(set(ids))!=len(ids):
        raise ValueError("Unique nonempty candidate IDs required")
    for c in candidates:
        if c.get("contest_id")!=str(contest_id) or c.get("slate_date")!=slate_date:
            raise ValueError("Candidate contest/date mismatch")
        if stamp(c.get("created_utc"))>cutoff:
            raise ValueError("Post-cutoff candidate")
    if single_game:
        points={p["player_id"]:p["projection_fd"] for p in accepted}
        for c in candidates:
            roster=c.get("roster_ids")
            if not isinstance(roster,list) or c.get("mvp") not in roster:
                raise ValueError("Fixed six-player roster and MVP required")
            options=compare_mvp_assignments(accepted,roster,points,salary_cap=salary_cap)
            selected=next((o for o in options if o["mvp"]==c["mvp"]),None)
            if selected is None:
                raise ValueError("Fixed MVP assignment invalid or over cap")
            report["rankings"].append({"candidate_id":c["candidate_id"],**selected})
        report["rankings"].sort(key=lambda r:(-r["projected_fd"],r["candidate_id"]))
    else:
        snapshot=build_nfl_snapshot(accepted,contest_id=str(contest_id),slate_date=slate_date,
                                    source_version="experimental-reviewed",cutoff_utc=cutoff_utc,
                                    salary_cap=salary_cap,
                                    expected_player_ids=[p["player_id"] for p in accepted])
        report["rankings"]=compare_prelock_candidates(snapshot,candidates)
    report["ready"]=True
    return report
