"""Isolated Streamlit NFL import preview, not the production entry point."""
from hashlib import sha256
from datetime import date, datetime
import json
import re
from zoneinfo import ZoneInfo
import pandas as pd
import streamlit as st
from nfl_daily_audit import audit_nfl_daily
from nfl_reviewed_candidates import compare_reviewed_nfl
from nfl_weather_ui import render_nfl_weather
from nfl_context_ui import render_nfl_context
from nfl_projection_review import review_nfl_projections
from nfl_reference_coverage import coverage_checkpoint, coverage_checkpoint_bytes
from public_player_news_ui import news_artifact, render_public_player_news, supplemental_news_artifact
from research_source_registry import predictive_coverage, research_checklist
from slate_execution_ui import render_operator_entry_status, restore_controls, save_stage, show_checkpoint, start
from slate_upload_session import SlateUpload, select_upload_pair

st.set_page_config(page_title="DFS Model 2.0 NFL staging",layout="centered")
st.title("DFS Model 2.0 — NFL import staging")
st.warning("Read-only coverage audit. No certified lineup, live status check, or scoring promotion.")
with st.expander("Complete NFL research checklist"):
    st.dataframe(research_checklist("NFL"),hide_index=True)
def _restore_visible_nfl_controls():
    """Apply the verified checkpoint to widgets before Streamlit renders them."""
    saved = st.session_state.get('nfl_resume')
    if saved is None or saved[0].get('sport') != 'NFL':
        return
    manifest, files = saved
    st.session_state['nfl_contest_id_input'] = manifest['contest_id']
    if 'nfl_reconciliation.json' in files:
        single_game = json.loads(files['nfl_reconciliation.json']).get('single_game')
        if type(single_game) is bool:
            st.session_state['nfl_contest_format'] = "Single game" if single_game else "Classic"


mode=st.radio("Contest format",("Classic","Single game"),key='nfl_contest_format')
contest_id=st.text_input("Exact FanDuel contest ID",key='nfl_contest_id_input')
contest=st.file_uploader("Original FanDuel contest CSV",type=["csv"])
daily=st.file_uploader("Original DAILY projection CSV",type=["csv"])
restored = restore_controls('NFL', on_continue=_restore_visible_nfl_controls)
incoming = tuple(SlateUpload(item.name,item.getvalue()) if item is not None else None
                 for item in (contest,daily))
retained = st.session_state.get('nfl_recovered_inputs')
if restored:
    pair, recovered_pair = restored, True
else:
    pair, recovered_pair = select_upload_pair(*incoming, retained)
    if pair is None and any(item is not None for item in incoming):
        st.session_state.pop('nfl_recovered_inputs',None)
        st.info('Complete the new upload pair before continuing. Old and new files are not combined.')
    elif pair is not None and not recovered_pair and retained is not None and pair != retained:
        st.session_state.pop('nfl_recovered_inputs',None)
contest, daily = pair if pair is not None else (None,None)
if recovered_pair:
    saved = st.session_state.get('nfl_execution')
    if (saved and 'nfl_reconciliation.json' in saved[1]
            and (saved[1]['contest.csv'],saved[1]['daily.csv']) == (contest.data,daily.data)):
        saved_mode = "Single game" if json.loads(saved[1]['nfl_reconciliation.json'])['single_game'] else "Classic"
        if mode != saved_mode or contest_id != saved[0]['contest_id']:
            st.warning('Contest format or ID does not match the recovered files. Restore the saved values or upload a complete new pair.')
            st.stop()
        st.caption('Using the verified retained contest and DAILY pair.')
if contest and daily and not contest_id:
    state = st.session_state.get('nfl_execution')
    if state and (state[1]['contest.csv'],state[1]['daily.csv']) == (contest.data,daily.data):
        contest_id = state[0]['contest_id']
if contest and daily and contest_id:
    try:
        report=audit_nfl_daily(contest.getvalue(),daily.getvalue(),contest_id=contest_id,
                              single_game=mode=="Single game")
    except (ValueError, UnicodeError) as exc:
        st.error(str(exc))
    else:
        match = re.search(r'\d{4}-\d{2}-\d{2}', contest.name)
        recovered = st.session_state.get('nfl_execution')
        same_inputs = (recovered and recovered[0]['contest_id']==str(contest_id)
                       and (recovered[1]['contest.csv'], recovered[1]['daily.csv'])
                       == (contest.getvalue(), daily.getvalue()))
        day = date.fromisoformat(recovered[0]['slate_date']) if same_inputs else None
        filename_day = None
        if match:
            try:
                filename_day = date.fromisoformat(match[0])
            except ValueError:
                st.warning('The upload filename does not contain a valid slate date.')
        if filename_day is not None:
            day = filename_day
        else:
            day = st.date_input('Slate date (ET)', day or datetime.now(ZoneInfo('America/New_York')).date(),
                                key=f"nfl_slate_date_{report['contest_sha256']}")
        st.caption(f"Contest {contest_id} · {day:%b %d, %Y} ET")
        pair = tuple(SlateUpload(item.name,item.getvalue()) for item in (contest,daily))
        start('NFL', day, contest_id, pair)
        render_operator_entry_status('NFL', 'nfl_operator_entry_status.json')
        st.session_state['nfl_recovered_inputs'] = pair
        save_stage('NFL','reconciliation','passed',
                   {'nfl_reconciliation.json':json.dumps(report,allow_nan=False).encode()},
                   f"All {report['contest_players']} original contest rows accounted for.")
        render_public_player_news('NFL', day, datetime.now(ZoneInfo('America/New_York')),
                                  report['contest_sha256'],
                                  (dict(row, contest_id=row['player_id']) for row in report['players']))
        if 'nfl_reviewed_roster.json' not in st.session_state['nfl_execution'][1]:
            save_stage('NFL','eligibility','partial',
                       {'nfl_contest_eligibility.json':pd.DataFrame(report['players']).to_json(orient='records').encode()},
                       'Contest eligibility and issues saved. Independent official status is verified during roster review.')
        st.metric("Contest players",report["contest_players"])
        st.metric("Matched identities",report["matched"])
        st.metric("Eligible header-labeled scores",report["eligible_header_scores"])
        st.metric("Eligible unlabeled score candidates",report["eligible_unlabeled_candidates"])
        st.warning(report["warning"])
        st.dataframe(pd.DataFrame(report["players"]),hide_index=True)
        st.download_button("Download coverage audit",json.dumps(report,indent=2),
                           file_name="nfl_coverage_audit.json",mime="application/json")

        weather = render_nfl_weather(report)
        context_evidence = render_nfl_context(report, expected_date=day)
        if weather and weather.get('slate_date') == day.isoformat() and weather.get('contest_sha256') == report['contest_sha256']:
            context_evidence['nfl_weather.json'] = json.dumps(weather,sort_keys=True,allow_nan=False).encode()
        if context_evidence:
            saved_context = st.session_state['nfl_execution'][0]['stages'].get('game_environment',{}).get('evidence',{})
            save_stage('NFL','game_environment','partial',context_evidence,
                       'Dated market, venue and weather evidence saved for advisory review; freshness must be rechecked before lock.',
                       retain=tuple(saved_context))

        captured_reports = {}
        with st.expander("Public NFL FanDuel references"):
            st.caption("Checks public weekly projections against exact contest identities. These values are advisory.")
            season = st.number_input("NFL season", min_value=2000, max_value=2100, value=None)
            week = st.number_input("Regular-season week", min_value=1, max_value=18, value=None)
            reference_cutoff = st.text_input("Reference cutoff (ISO 8601 with timezone)")
            if st.button("Check public projections") and season and week and reference_cutoff:
                from nfl_public_projection_reference import collect_4for4_reference
                st.session_state.pop("nfl_4for4_reference", None)
                try:
                    reference = collect_4for4_reference(report, season=season, week=week,
                                                        cutoff_utc=reference_cutoff)
                except ValueError as exc:
                    st.error(str(exc))
                else:
                    st.session_state["nfl_4for4_reference"] = reference
            reference = st.session_state.get("nfl_4for4_reference", {})
            if (reference.get("contest_sha256") == report["contest_sha256"]
                    and reference.get("daily_sha256") == report["daily_sha256"]
                    and reference.get("season") == season and reference.get("week") == week
                    and reference.get("cutoff_utc") == reference_cutoff):
                st.dataframe(pd.DataFrame(reference["coverage"]), hide_index=True)
                st.dataframe(pd.DataFrame(reference["rows"]), hide_index=True)
                st.download_button("Download 4for4 comparison", json.dumps(reference, indent=2),
                                   file_name="nfl_4for4_public_reference.json", mime="application/json")
                captured = {'4for4': len(reference['rows'])}
                captured_reports['4for4'] = reference
            else:
                captured = {}
            if mode == "Classic":
                st.caption("PropSims covers Sunday afternoon games and reports a median and 85th percentile.")
                slate = st.date_input("PropSims Sunday slate date (ET)", value=None)
                scope = (report["contest_sha256"], report["daily_sha256"], season, week, slate, reference_cutoff)
                if st.button("Check PropSims", disabled=not (season and week and slate and reference_cutoff)):
                    from nfl_public_projection_reference import collect_propsims_reference
                    st.session_state.pop("nfl_propsims_reference", None)
                    try:
                        propsims = collect_propsims_reference(report, season=season, week=week,
                                                             slate=slate, cutoff_utc=reference_cutoff)
                    except ValueError as exc:
                        st.error(str(exc))
                    else:
                        st.session_state["nfl_propsims_reference"] = scope, propsims
                saved = st.session_state.get("nfl_propsims_reference")
                if saved is not None and saved[0] == scope:
                    reference = saved[1]
                    coverage = reference["coverage"]
                    st.caption(f"Observed {reference['observed_at']}. Refresh near lock for the latest estimates.")
                    st.write(f"{coverage['contest_matched_rows']} contest players matched from "
                             f"{coverage['fresh_rows']} rows published within 24 hours of observation.")
                    if reference["rows"]:
                        columns = {"player": "Player", "game": "Game", "daily_fd": "DAILY FD",
                                   "median_fd": "Median FD", "p85_fd": "85th percentile FD"}
                        st.dataframe(pd.DataFrame(reference["rows"])[list(columns)].rename(columns=columns),
                                     hide_index=True)
                    else:
                        st.info("No fresh PropSims rows matched this contest.")
                    st.download_button("Download PropSims comparison", json.dumps(reference, indent=2),
                                       file_name=f"{report['contest_id']}-propsims.json", mime="application/json")
                    captured["PropSims"] = len(reference["rows"])
                    captured_reports["PropSims"] = reference
                st.caption("DailyFantasy.tips compares exact FanDuel player IDs. Publication timezone and upstream sources are unverified.")
                tips_scope = (report["contest_sha256"], report["daily_sha256"])
                if st.button("Check DailyFantasy.tips", key="nfl_daily_tips"):
                    from nfl_public_projection_reference import collect_daily_tips
                    st.session_state.pop("nfl_daily_tips_reference", None)
                    try:
                        tips = collect_daily_tips(report)
                    except ValueError as exc:
                        st.error(str(exc))
                    else:
                        st.session_state["nfl_daily_tips_reference"] = tips_scope, tips
                saved_tips = st.session_state.get("nfl_daily_tips_reference")
                if saved_tips is not None and saved_tips[0] == tips_scope:
                    tips = saved_tips[1]
                    st.caption(f"Observed {tips['observed_at']}. {len(tips['rows'])} eligible matches.")
                    if tips["rows"]:
                        columns = {"player": "Player", "game": "Game", "daily_fd": "DAILY FD",
                                   "reference_fd": "Reference FD"}
                        st.dataframe(pd.DataFrame(tips["rows"])[list(columns)].rename(columns=columns),
                                     hide_index=True)
                    st.download_button("Download DailyFantasy.tips comparison", json.dumps(tips, indent=2),
                                       file_name=f"{report['contest_id']}-daily-tips.json", mime="application/json")
                    captured["DailyFantasy.tips"] = len(tips["rows"])
                    captured_reports["DailyFantasy.tips"] = tips
        with st.expander('Predictive evidence across saved NFL sources'):
            st.caption('Forecasts are counted here after exact contest matching. Accuracy requires final results for those same players.')
            st.dataframe(predictive_coverage('NFL', captured=captured), hide_index=True)

        coverage_packet = None
        with st.expander("Full-pool projection coverage and research priorities"):
            st.caption("Identify missing DAILY scores and reference gaps across positions and salary bands. No automatic scoring.")
            try:
                saved_files = st.session_state['nfl_execution'][1]
                previous = {'audit': json.loads(saved_files.get('nfl_player_coverage.json', b'{}')),
                            'references': json.loads(saved_files.get('nfl_source_attempts.json', b'{}'))}
                coverage_packet = coverage_checkpoint(report, captured_reports, cutoff_utc=reference_cutoff or None,
                                                      previous=previous)
                gaps = coverage_packet['audit']
            except (ValueError, TypeError, KeyError) as exc:
                st.error(str(exc))
            else:
                st.write(gaps["summary"])
                st.dataframe(pd.DataFrame(gaps["groups"]["position"]), hide_index=True)
                st.dataframe(pd.DataFrame(gaps["groups"]["salary_band"]), hide_index=True)
                st.dataframe(pd.DataFrame(gaps["source_status"]).T, hide_index=False)
                columns = ["player", "team", "game", "position", "salary", "status",
                           "daily_fd", "unlabeled_fd_candidate", "timed_reference_count", "priority"]
                pending = [r for r in gaps["players"] if r["eligible"] and
                           (not r["has_daily"] or r["timed_reference_count"] == 0)]
                if pending:
                    st.caption(f"{len(pending)} eligible players need further projection or timed reference research.")
                    st.dataframe(pd.DataFrame(pending)[columns], hide_index=True)
                st.download_button("Download NFL research gap audit", json.dumps(gaps, indent=2),
                                   file_name=f"{report['contest_id']}-research-gaps.json", mime="application/json")
        with st.expander("Independent projection review (advisory)"):
            st.caption("Upload reviewer-verified source records in JSON. No score will be automatically replaced.")
            slate_date=st.date_input("Slate date",value=None)
            cutoff=st.text_input("Decision cutoff (ISO 8601 with timezone)")
            sources=st.file_uploader("Independent projection evidence JSON",type=["json"])
            if sources and slate_date and cutoff:
                try:
                    review=review_nfl_projections(report,json.loads(sources.getvalue()),
                                                  slate_date=slate_date.isoformat(),cutoff_utc=cutoff)
                except (ValueError,TypeError,UnicodeError) as exc:
                    st.error(str(exc))
                else:
                    st.warning(review["warning"])
                    st.dataframe(pd.DataFrame(review["rows"]),hide_index=True)
                    if review["rejected_evidence"]:
                        st.dataframe(pd.DataFrame(review["rejected_evidence"]),hide_index=True)
                    st.download_button("Download independent review",json.dumps(review,indent=2),
                                       file_name="nfl_projection_review.json",mime="application/json")

        with st.expander("Expected-opportunity history challenger (research only)"):
            from datetime import timezone
            from nfl_expected_opportunity_shadow import (freeze_expected_opportunity,
                expected_bundle_bytes, recover_expected_bundle)
            st.caption("Optional reviewer-verified prior four-game history packet. Fixed receiving/rushing component forecasts, not full FanDuel scores. Missing or untimed history remains unsupported.")
            history_packet=st.file_uploader("Expected-opportunity history JSON",type=["json"],key="nfl_expected_history")
            evidence_name='nfl_expected_opportunity_frozen.json'
            # Preservation belongs to the original imports, not to the current
            # eligibility decision. Later injury/solver changes cannot erase a
            # prospective observation. Keep it separate from live scoring.
            frozen_raw=st.session_state['nfl_execution'][1].get(evidence_name)
            if history_packet and st.button("Freeze expected-opportunity reference",key="nfl_expected_freeze"):
                try:
                    packet=json.loads(history_packet.getvalue())
                    if packet.get('slate_date') != day.isoformat():
                        raise ValueError('History packet must match active slate date')
                    if frozen_raw is not None:
                        raise ValueError('An original frozen receipt already exists for these exact inputs. Retain it for grading.')
                    result=freeze_expected_opportunity(report,packet,frozen_at=datetime.now(timezone.utc).isoformat())
                    proposed=expected_bundle_bytes(report,packet,result,slate_date=day.isoformat())
                    save_stage('NFL','preservation','partial',{evidence_name:proposed},
                               'Original frozen historical component forecast saved. No scoring substitution.',
                               retain=('nfl_expected_opportunity_grade.json', supplemental_news_artifact('NFL')))
                    frozen_raw=proposed
                except (ValueError,TypeError,KeyError,AttributeError,UnicodeError) as exc:
                    st.error(str(exc))
            if frozen_raw is not None:
                try:
                    saved= recover_expected_bundle(report,frozen_raw,slate_date=day.isoformat())
                except (ValueError,TypeError,KeyError,AttributeError,UnicodeError) as exc:
                    st.error(f'Frozen receipt verification failed: {exc}')
                else:
                    result=saved['forecast']
                    st.warning(result["warning"])
                    st.caption(f"Original freeze at {result['frozen_at']}. Saved with the active checkpoint.")
                    st.dataframe(pd.DataFrame(result["rows"]),hide_index=True)
                    st.download_button("Download frozen expected-opportunity reference",
                        frozen_raw,file_name=f"{report['contest_id']}-expected-opportunity-shadow.json",
                        mime="application/json")

        with st.expander("Grade a frozen expected-opportunity reference"):
            from nfl_expected_opportunity_outcomes import outcome_bundle,recover_outcome_bundle
            st.caption("Use the exact previously saved pregame receipt and independently reconciled final outcomes. This grades scoring channels only.")
            prior=st.file_uploader("Frozen expected-opportunity reference JSON",type=["json"],key="nfl_expected_prior")
            actuals=st.file_uploader("Verified final outcomes JSON",type=["json"],key="nfl_expected_actuals")
            grade_name='nfl_expected_opportunity_grade.json'
            grade_raw=st.session_state['nfl_execution'][1].get(grade_name)
            if actuals and (prior or frozen_raw is not None) and st.button(
                    "Save matched channel accuracy review",key='nfl_expected_grade'):
                try:
                    bundle=recover_expected_bundle(report,prior.getvalue() if prior else frozen_raw,
                                                   slate_date=day.isoformat())
                    if frozen_raw is not None and bundle != recover_expected_bundle(
                            report,frozen_raw,slate_date=day.isoformat()):
                        raise ValueError('Uploaded forecast differs from the preserved original freeze')
                    graded=outcome_bundle(report,bundle,json.loads(actuals.getvalue()),slate_date=day.isoformat())
                    proposed=json.dumps(graded,sort_keys=True,allow_nan=False).encode()
                    if grade_raw is not None and proposed!=grade_raw:
                        raise ValueError('An earlier grade is preserved. Download it before any separate correction study.')
                    save_stage('NFL','preservation','partial',{grade_name:proposed},
                               'Historical forecast and matched final-channel accuracy retained; no live scoring substitution.',
                               retain=('nfl_expected_opportunity_frozen.json', supplemental_news_artifact('NFL')))
                    grade_raw=proposed
                except (ValueError,TypeError,KeyError,AttributeError,UnicodeError) as exc:
                    st.error(str(exc))
            if grade_raw is not None:
                try:
                    graded=recover_outcome_bundle(report,grade_raw,slate_date=day.isoformat())
                except (ValueError,TypeError,KeyError,AttributeError,UnicodeError) as exc:
                    st.error(f'Saved grade verification failed: {exc}')
                else:
                    result=graded['grade']
                    st.warning(result["warning"])
                    st.write(result["coverage"])
                    st.dataframe(pd.DataFrame(result["summary"]),hide_index=True)
                    st.download_button("Download channel accuracy review",grade_raw,
                                       file_name=f"{report['contest_id']}-expected-opportunity-outcomes.json",
                                       mime="application/json")

        with st.expander("Recovered NFL alternative search"):
            saved_files=st.session_state['nfl_execution'][1]
            if 'nfl_alternatives.json' in saved_files:
                st.caption('Earlier saved alternative search for the original inputs. Research only; recheck all current news, cutoff, and availability before any lineup decision.')
                saved_result=json.loads(saved_files['nfl_alternatives.json'])
                st.dataframe(pd.DataFrame([{k:r.get(k) for k in ('candidate_id','salary','projected_fd','status')}
                                           for r in saved_result['candidates']]),hide_index=True)
                st.download_button('Download saved NFL alternative search',saved_files['nfl_alternatives.json'],
                                   file_name=f"{report['contest_id']}-saved-alternatives.json",mime='application/json')
                if 'nfl_review_bundle.json' in saved_files:
                    st.download_button('Download original NFL review bundle',saved_files['nfl_review_bundle.json'],
                                       file_name=f"{report['contest_id']}-review-bundle.json",mime='application/json')
            else:
                st.caption('No current saved alternative search for this exact input pair and model.')
        with st.expander("Fixed-candidate research comparison"):
            st.caption("Requires the exact DAILY capture receipt, source evidence and timestamped candidate records. No official availability certification or optimization.")
            bundle=st.file_uploader("Reviewed candidate bundle JSON",type=["json"])
            if bundle:
                try:
                    args=json.loads(bundle.getvalue())
                    result=compare_reviewed_nfl(contest.getvalue(),daily.getvalue(),
                        contest_id=contest_id,single_game=mode=="Single game",
                        **{k:args[k] for k in ("slate_date","cutoff_utc","daily_capture","evidence","candidates","salary_cap")})
                except (ValueError,TypeError,KeyError,UnicodeError) as exc:
                    st.error(str(exc))
                else:
                    st.warning(result["warning"])
                    if result["ready"]:
                        st.dataframe(pd.DataFrame(result["rankings"]),hide_index=True)
                    else:
                        st.info("Comparison blocked until every eligible player has a reviewed score.")
                        st.dataframe(pd.DataFrame(result["unresolved"]),hide_index=True)
                    st.download_button("Download fixed-candidate review",json.dumps(result,indent=2),
                                       file_name="nfl_candidate_review.json",mime="application/json")

        with st.expander("Full-pool lineup alternatives"):
            st.caption("Research comparison by mean FanDuel points. Supply dated game-day roster evidence for this contest to review active-player coverage before solving.")
            bundle = st.file_uploader("Full-pool review bundle JSON", type=["json"])
            if bundle:
                from nfl_full_pool_challenger import optimize_reviewed_nfl

                bundle_bytes = bundle.getvalue()
                focus_ids = []
                if mode == "Single game":
                    labels = {row['player_id']:f"{row['player']} · {row['team']} · ${row['salary']:,}"
                              for row in report['players'] if row['status'] != 'out'}
                    focus_ids = st.multiselect('Optional FLEX players to challenge', options=list(labels),
                                               format_func=labels.__getitem__, max_selections=8,
                                               key=f"nfl_flex_focus_{report['contest_sha256']}")
                scope = (report["contest_id"], report["contest_sha256"], report["daily_sha256"],
                         mode, day.isoformat(), sha256(bundle_bytes).hexdigest(), tuple(focus_ids))
                if st.button("Find legal full-pool alternatives"):
                    st.session_state.pop("nfl_full_pool_review", None)
                    try:
                        args = json.loads(bundle_bytes)
                        if args['slate_date'] != day.isoformat():
                            raise ValueError('Review bundle slate date must match the active contest date.')
                        if focus_ids:
                            args['focus_flex_ids'] = focus_ids
                        result = optimize_reviewed_nfl(
                            contest.getvalue(), daily.getvalue(), contest_id=contest_id,
                            single_game=mode=="Single game",
                            **{k:args[k] for k in ("slate_date", "cutoff_utc", "daily_capture",
                                                   "evidence", "salary_cap")},
                            **{k:args[k] for k in ("number", "max_overlap", "game_day_roster_evidence", "focus_flex_ids",
                                                 "reviewed_projection_evidence", "scoped_missing_score_ids", "confirmed_active_scope",
                                                 "verified_snapshot_aliases", "pre_report_provisional")
                               if k in args})
                    except (ValueError, TypeError, KeyError, UnicodeError) as exc:
                        st.error(str(exc))
                    else:
                        st.session_state["nfl_full_pool_review"] = scope, result

                saved = st.session_state.get("nfl_full_pool_review")
                if saved and saved[0] == scope:
                    result = saved[1]
                    reviewed = result['review']
                    strict = reviewed['roster_review'] is not None
                    roster_ready = strict and not any(
                        row['decision'] not in {'confirmed_active','confirmed_inactive','contest_out_unverified'}
                        for row in reviewed['roster_review']['rows'])
                    save_stage('NFL','eligibility','passed' if roster_ready else 'partial',
                               {'nfl_reviewed_roster.json':json.dumps(reviewed['roster_review']).encode()},
                               f"{len(reviewed['excluded_out_ids'])} excluded. Official game-day roster coverage {'recorded' if roster_ready else 'incomplete'}.",
                               retain=('nfl_contest_eligibility.json',))
                    save_stage('NFL','projection_review','passed' if reviewed['ready'] and roster_ready else 'partial',
                               {'nfl_reviewed_scores.json':json.dumps(reviewed,allow_nan=False).encode(),
                                'nfl_review_bundle.json':bundle_bytes},
                               f"{len(reviewed['accepted_players'])}/{reviewed['eligible_players']} reviewed scores accepted.")
                    verified = bool(result['status']=='complete' and all(
                        r['status']=='optimal' for r in result['candidates']))
                    save_stage('NFL','optimization','passed' if verified and reviewed['ready'] and roster_ready else 'partial',
                               {'nfl_alternatives.json':json.dumps(result,allow_nan=False).encode()},
                               'Mean-point alternative search recorded, with incomplete coverage or proof visible.')
                    save_stage('NFL','challengers','passed' if verified and roster_ready and result['exclusion_challenges']
                               and all(row.get('cost_proven') is True or row['status']=='infeasible'
                                       for row in result['exclusion_challenges']) else 'partial',
                               {'nfl_exclusion_challenges.json':json.dumps(result['exclusion_challenges']).encode()},
                               'Full-roster and leading-player exclusion solves recorded.')
                    save_stage('NFL','final_availability','partial',
                               {'nfl_roster_review_requirement.json':json.dumps(dict(strict=strict, coverage=roster_ready)).encode()},
                               'Availability scope recorded. Final operator cutoff and entry confirmation are pending.',
                               retain=(news_artifact('NFL'),))
                    st.caption(result["warning"])
                    if result["status"] == "blocked_by_incomplete_review":
                        st.info("Resolve the listed availability, identity or projection gaps to compare the complete pool.")
                        st.dataframe(pd.DataFrame(result["review"]["unresolved"]), hide_index=True)
                    else:
                        if result.get('scoped_fallback'):
                            st.info("Scoped mean-point alternatives. Confirm the held players before comparing this pool.")
                            st.dataframe(pd.DataFrame(reviewed["unresolved"]), hide_index=True)
                        elif result["status"] != "complete":
                            st.info(f"Alternative search ended early ({result.get('stopped_reason', result['status'])}).")
                        players = {p['player_id']: p for p in reviewed['accepted_players']}
                        for candidate in result["candidates"]:
                            st.write(f"{candidate['candidate_id']} · ${candidate['salary']:,} · "
                                     f"{candidate['projected_fd']:.2f} mean FD · {candidate['status'].replace('_', ' ')}")
                            st.dataframe(pd.DataFrame([
                                {'Slot': entry['slot'], 'Player': players[entry['id']]['player'],
                                 'Team': players[entry['id']]['team'], 'Base salary': players[entry['id']]['salary'],
                                 'FanDuel ID': entry['id']}
                                for entry in candidate["entries"]]), hide_index=True)
                    if result['flex_inclusions']:
                        with st.expander('Required FLEX player comparisons'):
                            st.caption('Mean points needed for the best legal forced-FLEX roster to tie the baseline. Blank costs have no solver proof.')
                            names = {row['player_id']:row['player'] for row in report['players']}
                            st.dataframe(pd.DataFrame([
                                {'Player':names.get(row['required_flex_id'],row['required_flex_id']),
                                 'Solver':row['status'], 'Mean cost':row.get('mean_point_cost'),
                                 'Salary':row.get('salary'),
                                 'Added':', '.join(names[pid] for pid in row.get('added_ids', [])),
                                 'Removed':', '.join(names[pid] for pid in row.get('removed_ids', []))}
                                for row in result['flex_inclusions']]), hide_index=True)
                    st.download_button("Download full-pool review and exclusions", json.dumps(result, indent=2),
                                       file_name=f"{report['contest_id']}-full-pool-challenge.json",
                                       mime="application/json")
        if coverage_packet is not None:
            saved_summary = coverage_packet['audit']['summary']
            save_stage('NFL','independent_research','partial',
                       coverage_checkpoint_bytes(coverage_packet),
                       f"{saved_summary['missing_daily']} eligible players lack labeled DAILY; "
                       f"{saved_summary['players'] - saved_summary['timed_reference']} lack timed reference evidence. "
                       "Reference coverage is advisory, not scoring consensus.")
        show_checkpoint('NFL')
