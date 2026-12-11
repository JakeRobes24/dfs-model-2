"""Owner-only post-slate review of saved contest versions."""
import os
from datetime import datetime
from io import StringIO

import pandas as pd
import streamlit as st

from history_intake import MAX_PACKET, list_slate_packets, load_slate_packet, make_submission, submit_reviewed_slate
from history_intake_ui import _intake_token
from history_panel import owner_can_view_history, render_history_panel
from market_evidence import review_player_props, summarize_player_props
from nba_ownership import OWNERSHIP_FIELDS, compare_ownership
from nba_projection_review import compare_adjustment_methods, compare_frozen_projections, grade_fallback_projections
from nba_player_decision_audit import audit_player_decisions, summarize_player_decisions, summarize_error_attribution
from slate_import import game_code, matchup_key
from slate_replay_capture import build_replay_rows
from slate_research import ET
from slate_results import SOURCE_ERRORS, collect_final_boxes, compare_results, lineup_review


@st.cache_data(ttl=300, max_entries=12, show_spinner=False)
def public_final_boxes(day, matchups):
    return collect_final_boxes(day, matchups)


def recorded_scores(history, slate):
    if history is None or history.empty:
        return {}
    rows = history.loc[history.slate_date.eq(slate.isoformat()), ['fanduel_id', 'actual_fd_points']]
    scores = rows.dropna().drop_duplicates()
    return scores.loc[~scores.fanduel_id.duplicated(keep=False)].set_index('fanduel_id').actual_fd_points


def new_actuals(results, history, slate):
    """Preserve any prior result, including incomplete rows and disagreements."""
    recorded = history.loc[history.slate_date.eq(slate.isoformat()) &
                           history[['actual_minutes', 'actual_fd_points']].notna().any(axis=1), 'fanduel_id']
    verified = results.outcome.isin(['Played', 'Did not play']) & results.nba_source.ne('')
    fresh = results.loc[verified & ~results.fanduel_id.isin(recorded),
                        ['fanduel_id', 'nba_actual_minutes', 'nba_fd_points', 'nba_source', 'outcome']].copy()
    dnp = fresh.outcome.eq('Did not play')
    fresh.loc[dnp, ['nba_actual_minutes', 'nba_fd_points']] = 0
    fresh['actuals_source'] = 'NBA box-score calculation: ' + fresh.nba_source
    fresh.loc[dnp, 'actuals_source'] = 'NBA confirmed did not play: ' + fresh.loc[dnp, 'nba_source']
    fresh = fresh.rename(columns={'nba_actual_minutes': 'actual_minutes', 'nba_fd_points': 'actual_fd_points'})
    return fresh[['fanduel_id', 'actual_minutes', 'actual_fd_points', 'actuals_source']]


def render_actuals_save(results, history, slate, pool, lineups, token):
    if not token or history is None or history.empty:
        return
    fresh = new_actuals(results, history, slate)
    if fresh.empty:
        return
    st.caption(f'{len(fresh)} newly verified NBA results can be added to private history. Existing results are preserved.')
    if st.button('Save reviewed NBA results and start backup', type='primary'):
        try:
            path, raw = make_submission(pool, slate, actuals=fresh.to_csv(index=False),
                                        lineups=lineups.to_csv(index=False) if lineups is not None else None)
            commit = submit_reviewed_slate(token, path, raw)
        except (ValueError, OSError) as error:
            st.error(str(error))
        else:
            st.success(f'Submitted for backup ({commit}).' if commit else 'These exact results were already submitted.')


def render_post_slate():
    st.header('Review a completed slate')
    history = render_history_panel()
    owner = os.environ.get('DFS_HISTORY_OWNER_EMAIL', '').strip()
    token = (os.environ.get('DFS_HISTORY_SNAPSHOT_TOKEN') or os.environ.get('DFS_HISTORY_INTAKE_TOKEN', '')).strip()
    if not owner or not token or not owner_can_view_history(owner, st.user):
        st.info('Sign in with the authorized account to review saved slates.')
        return

    with st.expander('Multi-slate experimental projection evaluation'):
        st.caption('Compare fixed shadow policies over up to five earlier saved dates. Dates through the declaration date of each policy are exploratory (November 24 for earlier policies, November 25 for paired independent production rates). No scoring changes are made.')
        if st.button('Evaluate earlier verified slates', key='shadow_multislate_review'):
            from nba_archive_training import load_prior_replays
            from nba_shadow_multislate import compare_across_slates
            try:
                with st.spinner('Checking prior frozen pools and final NBA results…'):
                    earlier, coverage = load_prior_replays(history, datetime.now(ET).date(), token, limit=5)
                st.dataframe(coverage, hide_index=True)
                details, aggregate = compare_across_slates(earlier)
                if aggregate.empty:
                    st.info('No verified earlier replay available.')
                else:
                    st.dataframe(aggregate.round(2), hide_index=True)
                    st.caption('Each policy has its own paired sample. Both player-weighted and equal-date improvements are reported; neither automatically approves a scoring change.')
                    st.dataframe(details.round(2), hide_index=True)
                    st.download_button('Download multi-slate policy evaluation', aggregate.to_csv(index=False),
                                       'shadow_multislate_summary.csv', mime='text/csv')
                    from nba_window_shadow import compare_frozen_history_windows, FROZEN_FIELDS
                    cohort_reports=[]
                    for day, packet in earlier.groupby('slate_date', sort=True):
                        if set(FROZEN_FIELDS)<=set(packet):
                            cohort=compare_frozen_history_windows(packet,by_projected_minutes=True)
                            if 'Eligible pre-tip players' in cohort:
                                cohort_reports.append(cohort.assign(Date=day))
                    if cohort_reports:
                        by_minutes=pd.concat(cohort_reports,ignore_index=True)
                        st.caption('Historical-window challengers by projected minutes. Frozen support counts all eligible players with verified recorded forecasts; paired error counts only verified played outcomes. Missing support is not zero production.')
                        st.dataframe(by_minutes.round(3),hide_index=True)
                        st.download_button('Download workload cohort evaluation',by_minutes.to_csv(index=False),
                                           'shadow_workload_cohorts.csv',mime='text/csv')

            except SOURCE_ERRORS:
                st.warning('Multi-slate evidence could not be verified. No policy was changed.')

    with st.expander('Multi-slate candidate selection evaluation'):
        st.caption('Compare fixed four-entry selection policies from eight legal candidates, plus a separate expanded-core experiment on up to eight earlier dates. Training uses at most five strictly earlier available dates. Bounded solves may skip dates; every skip is shown.')
        if st.button('Evaluate tournament candidate policies', key='portfolio_walkforward'):
            from nba_archive_training import load_prior_replays
            from nba_portfolio_walkforward import walk_forward_portfolios
            try:
                with st.spinner('Checking saved captures and evaluating chronological candidate policies…'):
                    earlier, archive_coverage, captures = load_prior_replays(
                        history, datetime.now(ET).date(), token, limit=8, include_captures=True)
                    detail, aggregate, evaluation_coverage = walk_forward_portfolios(captures, earlier)
                st.dataframe(archive_coverage, hide_index=True)
                if not evaluation_coverage.empty:
                    st.dataframe(evaluation_coverage, hide_index=True)
                if aggregate.empty:
                    st.info('No completed paired portfolio evaluations.')
                else:
                    st.caption('Differences are experimental selection minus projection in actual FanDuel points; dates receive equal weight. Dependence stress uses assumed, not calibrated, correlations and a fixed two-point mean projection guardrail. Expanded cores are compared with the original candidate set on identical union simulation draws; incomplete expansion does not invalidate the original comparison. These are not contest ranks, profits or evidence of a validated edge.')
                    st.dataframe(aggregate.round(2), hide_index=True)
                    st.dataframe(detail.round(2), hide_index=True)
                    st.download_button('Download tournament policy evaluation', detail.to_csv(index=False),
                                       'portfolio_walkforward.csv', mime='text/csv')
            except SOURCE_ERRORS:
                st.warning('The historical tournament evaluation could not be verified.')

    available = {}
    if history is not None and not history.empty:
        rows = history[['slate_date', 'fanduel_id']].drop_duplicates()
        for day, group in rows.groupby('slate_date'):
            prefixes = group.fanduel_id.astype(str).str.extract(r'^([0-9]{1,12})-\d+$', expand=False)
            available[day] = sorted(prefixes.dropna().unique())
    today = datetime.now(ET).date()
    days = sorted((day for day, contests in available.items() if contests and day <= today.isoformat()), reverse=True)
    choice = st.selectbox('Saved slate date (ET)', ['Choose a date', *days, 'Other date'])
    if choice == 'Choose a date':
        return
    if choice == 'Other date':
        slate = st.date_input('Slate date (ET)', today, max_value=today, key='results_date')
    else:
        slate = datetime.fromisoformat(choice).date()
    contests = available.get(slate.isoformat(), [])
    contest = st.selectbox('FanDuel contest', contests + ['Other contest'], key=f'results_contest_{slate}')
    if contest == 'Other contest':
        contest = st.text_input('FanDuel contest ID', max_chars=12).strip()
        if not contest:
            return

    try:
        commit, folder, versions = list_slate_packets(token, slate, contest)
        if not versions:
            st.info('This contest has no full saved pool in the archive. Save the reviewed pool under Build a slate first.')
            return
        version = versions[0]
        if len(versions) > 1:
            version = st.selectbox('Saved version', versions, index=None,
                                   format_func=lambda value: value[:12], key=f'results_version_{slate}_{contest}')
            st.caption('Choose the version that contains the reviewed projections and lineups you want to compare.')
            if version is None:
                return
        pool, lineups = load_slate_packet(token, commit, folder, version)
    except SOURCE_ERRORS:
        st.warning('The saved slate could not be loaded or verified.')
        return

    games = tuple(sorted({matchup_key(game_code(value)) for value in pool.game} - {''}))
    try:
        with st.spinner('Checking final NBA box scores…'):
            boxes = public_final_boxes(slate, games)
            results, finals = compare_results(pool, slate, boxes, recorded_scores(history, slate))
    except SOURCE_ERRORS:
        st.warning('NBA final results are temporarily unavailable. Try this slate again shortly.')
        return

    st.caption(f'Contest {contest} · {len(finals)}/{len(games)} final box scores · saved version {version[:12]}')
    played = results.outcome.eq('Played')
    dnp = results.outcome.eq('Did not play')
    missing = len(results) - int(played.sum()) - int(dnp.sum())
    st.write(f'**{int(played.sum())} played · {int(dnp.sum())} did not play · {missing} unresolved**')
    disagreements = results.actual_comparison.eq('Differs')
    if disagreements.any():
        st.warning(f'{int(disagreements.sum())} NBA-calculated results differ from recorded results. Both values are preserved.')
    st.caption('NBA box-score points use FanDuel scoring weights. Recorded contest scores are shown separately when available.')
    render_actuals_save(results, history, slate, pool, lineups, _intake_token())
    with st.expander('Grade original shared simulation outcomes'):
        st.caption('Use the exact earlier checkpoint, not a newly generated simulation. The selected archived pool must contain identical reviewed projections. Only complete played rosters enter conditional range and pair accuracy.')
        checkpoint = st.file_uploader('Original NBA simulation checkpoint ZIP',type=['zip'],
                                      key=f'grade_simulation_{slate}_{contest}_{version[:12]}')
        if checkpoint is not None:
            try:
                import json
                from slate_execution import unpack
                from nba_saved_simulation_grade import grade_saved_simulation
                evidence=grade_saved_simulation(unpack(checkpoint.getvalue()),pool,results,
                                                slate=slate,contest=contest)
                payload=json.dumps(evidence,allow_nan=False,sort_keys=True,indent=2)
            except (ValueError,TypeError,KeyError,AttributeError,OSError) as exc:
                st.warning(f'Original simulation review unavailable: {exc}')
            else:
                st.write(evidence['summary'])
                st.dataframe(pd.DataFrame(evidence['lineups']),hide_index=True)
                if evidence['pairs']:
                    st.dataframe(pd.DataFrame(evidence['pairs']),hide_index=True)
                st.caption(evidence['warning'])
                st.download_button('Download original simulation grade',payload,
                                   f'{slate}-{contest}-simulation-grade.json',mime='application/json')
    summary = lineup_review(lineups, results)
    if not summary.empty:
        st.subheader('Saved lineups')
        st.caption('Paired errors use the same lineup players and both forecasts. A reviewed lineup using fallback points '
                   'can be graded separately when all results are available. A confirmed did-not-play result contributes zero.')
        st.dataframe(summary.round(2), hide_index=True)
    if lineups is not None and not lineups.empty and set(finals) == set(games):
        with st.expander('Historical contest-field comparison'):
            st.caption('Optional reviewed entry sample from one contest. Use anonymous entry IDs, field_id, source, slot and fanduel_id. Include both UTIL rows. This compares only supplied entries and cannot authenticate the sample or infer official ranks or prizes.')
            field_file = st.file_uploader('Historical contest entries CSV', type='csv',
                                          key=f'field_entries_{slate}_{contest}_{version[:12]}')
            if field_file is not None:
                try:
                    from nba_historical_field import review_supplied_field
                    if field_file.size > MAX_PACKET:
                        raise ValueError('Use a field sample smaller than 8 MiB.')
                    field = pd.read_csv(StringIO(field_file.getvalue().decode('utf-8-sig')), dtype=str)
                    field_summary, field_exposure = review_supplied_field(pool, lineups, field, results)
                    st.dataframe(field_summary.round(2), hide_index=True)
                    st.caption('Repeated player sets with distinct entry IDs are counted separately. Ownership below applies only to the supplied entries.')
                    st.download_button('Download sample field ownership', field_exposure.to_csv(index=False),
                                       f'{slate}_{contest}_sample_field_ownership.csv', mime='text/csv')
                except (ValueError, TypeError, KeyError, pd.errors.ParserError) as exc:
                    st.warning(f'Field comparison unavailable: {exc}')
    flags = results.loc[~(played | dnp) | disagreements]
    if not flags.empty:
        st.subheader('Results to review')
        st.dataframe(flags, hide_index=True)
    missing_daily = ~results.daily_baseline_usable.astype('string').str.casefold().eq('true').fillna(False) if (
        'daily_baseline_usable' in results) else results.projected_fd_points.isna()
    gaps = results.loc[played & missing_daily].sort_values('nba_fd_points', ascending=False)
    with st.expander(f'Played without a usable DAILY projection · {len(gaps)}'):
        fields = ('fanduel_name', 'team', 'nba_actual_minutes', 'nba_fd_points', 'nba_source',
                  'fallback_fd_points', 'fallback_method', 'fallback_reason')
        st.dataframe(gaps[[field for field in fields if field in gaps]], hide_index=True)
    with st.expander(f'Full audit · {len(results)} players'):
        st.dataframe(results, hide_index=True)
    st.download_button('Download post-slate audit', results.to_csv(index=False),
                       f'{slate}_{contest}_post_slate_audit.csv', mime='text/csv')

    with st.expander('Value, workload and actual entry diagnostics'):
        st.caption('Read-only review of the selected saved pre-tip pool and official final boxes. '
                   'Conflicting or unresolved outcomes are excluded. No live scoring changes.')
        diag_key = f'{slate}_{contest}_{version[:12]}'
        compatible = st.checkbox('Confirm the saved points and minutes use compatible conditional-on-playing bases',
                                 value=False, key=f'workload_basis_{diag_key}',
                                 help='Leave unchecked unless the saved projection bases are known to agree.')
        entry_file = st.file_uploader('Actual final entries CSV (optional)', type='csv',
                                      key=f'actual_entry_diagnostics_{diag_key}')
        attested = False
        if entry_file is not None:
            from hashlib import sha256
            entry_digest = sha256(entry_file.getvalue()).hexdigest()
            st.caption('Use entry_id, group (model/personal/leader), source, slot and fanduel_id. '
                       'Supply actual final receipts only, never generated candidates.')
            attested = st.checkbox('I confirm these are actual final entries from the stated sources',
                                   value=False, key=f'actual_entry_attest_{diag_key}_{entry_digest}')
        if st.checkbox('Show value and workload evidence', value=False, key=f'run_diagnostics_{diag_key}'):
            try:
                import json
                from nba_projection_review import grade_archive_diagnostics
                entries = None
                if entry_file is not None:
                    if not attested:
                        raise ValueError('Confirm actual final entry provenance or remove the upload.')
                    if entry_file.size > MAX_PACKET:
                        raise ValueError('Use an entry CSV smaller than 8 MiB.')
                    entries = pd.read_csv(StringIO(entry_file.getvalue().decode('utf-8-sig')), dtype=str)
                report = grade_archive_diagnostics(pool, results, slate, contest,
                                                   compatible_workload=compatible, submitted_entries=entries)
                report['archive_scope'].update(history_commit=commit, saved_version=version)
                payload = json.dumps(report, allow_nan=False, sort_keys=True, indent=2)
                value_rows = []
                value = report['nba_value_diagnostics']
                for scope in ('all_played', 'eligible_played'):
                    for band, summary in (value[scope] or {}).items():
                        for method, data in summary['forecasts'].items():
                            value_rows.append({'Scope': scope, 'Salary band': band, 'Forecast': method,
                                'Paired players': summary['outcomes']['n'], 'Value MAE': data['value_mae'],
                                '6x rank AUC': data['auc6'], '8x rank AUC': data['auc8'],
                                'Top slice players': summary['top_n'],
                                'Top slice actual value': data['top_slice']['mean_value'],
                                'Top slice 8x hits': data['top_slice']['hit8_n']})
                st.dataframe(pd.DataFrame(value_rows).round(3), hide_index=True)
                st.caption('Observed-player ranking and salary thresholds are descriptive, not calibrated ceiling odds.')
                if 'workload_diagnostics' in report:
                    w = report['workload_diagnostics']
                    rows = []
                    for label, group in [('All played', w['all_played']), *w['by_adjustment'].items()]:
                        rows.append({'Scope': label, 'Paired players': group['n'],
                                     'DAILY minutes MAE': (group['minutes_mae'] or {}).get('daily_minutes'),
                                     'Reviewed minutes MAE': (group['minutes_mae'] or {}).get('reviewed_minutes'),
                                     'Changed rates': group['rate_changed_n'],
                                     'Minutes FD MAE contribution': (group['mae_reduction'] or {}).get('minutes'),
                                     'Rate FD MAE contribution': (group['mae_reduction'] or {}).get('rate')})
                    st.dataframe(pd.DataFrame(rows).round(3), hide_index=True)
                    st.caption(f"{len(w['excluded'])} played outcomes lack compatible or verified workload inputs.")
                if 'nba_entry_diagnostics' in report:
                    for group, summary in report['nba_entry_diagnostics']['groups'].items():
                        st.caption(f"{group}: {summary['complete_actual_entries_n']}/{summary['entries_n']} complete "
                                   f"entries; {summary['unique_players']} distinct players.")
                        st.dataframe(pd.DataFrame([{k: v for k, v in entry.items()
                                                   if k not in {'salary_bands', 'core', 'noncore'}}
                                                  for entry in summary['entries']]), hide_index=True)
                        contributions = summary['salary_contributions']
                        st.caption(f"Salary contributions: {contributions['complete_entries_n']} entries "
                                   "with complete results and salaries.")
                        st.dataframe(pd.DataFrame([
                            {'Salary band': band, **values}
                            for band, values in contributions['bands'].items()]).round(3), hide_index=True)
                        if summary['core_noncore_residuals'] is not None:
                            st.caption('Shared-core versus other-player forecast errors, using identical complete entries.')
                            st.dataframe(pd.DataFrame([
                                {'Forecast': forecast, **values}
                                for forecast, values in summary['core_noncore_residuals'].items()
                            ]).round(3), hide_index=True)
                    gap = report['nba_entry_diagnostics']['leader_minus_model_salary_gap']
                    if gap is not None:
                        st.caption(f"Observed leader minus model scoring gap: {gap['actual_gap']:.2f} FD points. "
                                   f"Complete entries: {gap['leader_complete_entries_n']} leader, "
                                   f"{gap['model_complete_entries_n']} model.")
                        st.dataframe(pd.DataFrame([
                            {'Salary band': band, 'Leader minus model FD': value}
                            for band, value in gap['band_gaps'].items()]).round(3), hide_index=True)
                        st.caption(gap['warning'])
                st.caption(report['archive_scope']['warning'])
                st.caption('Full report retains exclusion IDs, coverage, provenance and exact row-level diagnostics.')
                st.download_button('Download value and workload diagnostic report', payload,
                                   f'{diag_key}_post_slate_diagnostics.json', mime='application/json',
                                   key=f'download_diagnostics_{diag_key}')
            except (ValueError, TypeError, KeyError, AttributeError, OSError, pd.errors.ParserError) as exc:
                st.warning(f'Diagnostics unavailable: {exc}')

    with st.expander('Pre-lock replay data'):
        try:
            replay = build_replay_rows(pool, results, slate)
        except ValueError as exc:
            st.info(str(exc))
        else:
            resolved = replay.verified_outcome.ne('needs_review')
            st.caption(f'{int(resolved.sum())}/{len(replay)} verified outcomes. The export keeps the full archived player pool.')
            st.caption('Both models use the same eligible players with verified outcomes. Confirmed DNPs score zero for points. Minutes use players who played.')
            if len(finals) != len(games):
                st.info('Some games are pending. These errors cover currently verified results.')
            errors = compare_frozen_projections(replay)
            st.dataframe(errors.round(2), hide_index=True)
            try:
                fallback_grade = grade_fallback_projections(replay)
            except ValueError as exc:
                st.warning(str(exc))
            else:
                if not fallback_grade.empty:
                    st.caption('Missing-DAILY fallback accuracy on verified played outcomes. Confirmed DNPs and unresolved outcomes are counted separately.')
                    st.dataframe(fallback_grade.round(2), hide_index=True)
                    st.download_button('Download fallback forecast accuracy', fallback_grade.to_csv(index=False),
                                       f'{slate}_{contest}_{version[:12]}_fallback_accuracy.csv', mime='text/csv')
            from nba_shadow_research import compare_shadow_forecasts
            if len(finals) == len(games):
                from nba_confirmed_role_shadow import compare_frozen_role_shadow
                role_review = compare_frozen_role_shadow(replay)
                if not role_review.empty:
                    st.caption('Confirmed role experiment. Each comparison uses the same verified players who changed roles.')
                    st.dataframe(role_review.round(2), hide_index=True)
                shadow = compare_shadow_forecasts(replay)
                if not shadow.empty:
                    st.caption('Exploratory fixed policies, compared on identical supported played-player rows. No scoring weights are changed. Coverage differs between policies; single-slate results do not validate a policy.')
                    st.dataframe(shadow.round(2), hide_index=True)
                    st.download_button('Download experimental research comparison', shadow.to_csv(index=False),
                                       f'{slate}_{contest}_{version[:12]}_shadow_research.csv', mime='text/csv')
                else:
                    st.caption('This capture predates the frozen research features; experimental comparisons are unavailable.')
            if len(finals) == len(games):
                st.caption('Experimental equal-entry comparison: generate eight legal projection-ranked candidates from the saved pool, then select four by projected mean or simulated P90. Training uses earlier verified frozen results only; current actuals are used only for scoring.')
                if st.button('Compare candidate selection policies', key=f'candidate_experiment_{slate}_{contest}_{version[:12]}'):
                    from nba_archive_training import load_prior_replays
                    from nba_candidate_experiment import build_experiment, score_experiment
                    try:
                        with st.spinner('Checking earlier training and rebuilding frozen candidates…'):
                            training, coverage = load_prior_replays(history, slate, token, limit=5)
                            st.dataframe(coverage, hide_index=True)
                            if training.empty:
                                raise ValueError('No earlier verified frozen training captures.')
                            candidates, ranges, selections, count = build_experiment(pool, training, slate)
                            policy_report, actual_totals = score_experiment(pool, candidates, selections, results, slate)
                        st.caption(f'{count} earlier played training rows. No changes to live optimizer rankings; this is a fixed historical candidate-ranking experiment, not a contest win-rate estimate.')
                        st.dataframe(policy_report.round(2), hide_index=True)
                        st.dataframe(ranges.merge(actual_totals, on='lineup', validate='one_to_one').round(2), hide_index=True)
                        st.download_button('Download candidate policy comparison', policy_report.to_csv(index=False),
                                           f'{slate}_{contest}_candidate_policy_comparison.csv', mime='text/csv')
                    except (ValueError, TypeError, KeyError, OSError) as exc:
                        st.info(f'Candidate policy comparison unavailable: {exc}')
            if len(finals) == len(games):
                from nba_combined_scoring_shadow import FIELDS, compare_combined_shadow, compare_frozen_paired_rate
                if set(FIELDS) <= set(pool):
                    combined = compare_combined_shadow(pool, replay)
                    if not combined.empty:
                        st.caption('Experimental 60/40 total-score blend after corroborated minutes. Compared on the same verified played players; no live scoring changes.')
                        st.dataframe(combined.round(2), hide_index=True)
                paired_rate = compare_frozen_paired_rate(replay)
                st.caption('Experimental paired independent production rate: requires two fresh same-provider points/minutes pairs after reviewed team confirmations. Reviewed minutes are applied once; no live score changes.')
                st.dataframe(paired_rate.round(2), hide_index=True)
            decisions = audit_player_decisions(replay)
            decision_summary = summarize_player_decisions(decisions)
            st.caption('Player-by-player projection changes, error improvements and regressions. '
                       'Unresolved outcomes are not scored; confirmed DNPs contribute zero points.')
            st.dataframe(decision_summary.round(2), hide_index=True)
            attribution = summarize_error_attribution(decisions)
            if attribution['Paired players'].gt(0).any():
                st.caption('Minutes versus production-rate error on identical verified played rows. Signed components sum to actual minus forecast; absolute component means need not sum to MAE. Retrospective diagnostics only.')
                st.dataframe(attribution.round(2), hide_index=True)
            with st.expander(f'Player decision audit · {len(decisions)} eligible players'):
                st.dataframe(decisions.round(2), hide_index=True)
            st.download_button('Download player decision audit', decisions.to_csv(index=False),
                               f'{slate}_{contest}_{version[:12]}_player_decisions.csv', mime='text/csv')
            methods = compare_adjustment_methods(replay)
            if not methods.empty:
                st.caption('Error by recorded method among changed projections.')
                st.dataframe(methods.round(2), hide_index=True)
            props = review_player_props(replay, results)
            if not props.empty:
                st.caption('Player props are scored as sportsbook thresholds against official stats. Pushes are excluded '
                           'from probability error. Several books may quote the same player.')
                prop_summary = summarize_player_props(props)
                if not prop_summary.empty:
                    st.caption('The paired comparison counts each player once per stat and uses the median threshold across books.')
                    st.dataframe(prop_summary.round(2), hide_index=True)
                st.download_button('Download player prop review', props.to_csv(index=False),
                                   f'{slate}_{contest}_{version[:12]}_player_props.csv', mime='text/csv')
            st.download_button('Download frozen replay data', replay.to_csv(index=False),
                               f'{slate}_{contest}_{version[:12]}_frozen_replay.csv', mime='text/csv')

            if set(OWNERSHIP_FIELDS) <= set(replay):
                st.caption('Compare the slate-level forecast with reviewed ownership from one specific contest field.')
                st.caption('CSV columns are fanduel_id, field_id, actual_ownership_pct, and source.')
                ownership = st.file_uploader('Reviewed contest ownership CSV (optional)', type='csv',
                                             key=f'ownership_{slate}_{contest}_{version[:12]}')
                if ownership is not None:
                    try:
                        if ownership.size > MAX_PACKET:
                            raise ValueError('Use an ownership file smaller than 8 MiB.')
                        actual = pd.read_csv(StringIO(ownership.getvalue().decode('utf-8-sig')), dtype=str)
                        comparison = compare_ownership(replay, actual)
                        from nba_ownership import review_ownership_ceiling
                        calibrated, calibration = review_ownership_ceiling(replay, actual)
                    except (ValueError, pd.errors.ParserError) as exc:
                        st.warning(str(exc))
                    else:
                        if comparison.empty:
                            st.info('No archived projections matched the supplied ownership rows.')
                        else:
                            mae = comparison.error_pp.abs().mean()
                            st.caption(f'{len(comparison)}/{len(actual)} supplied players matched · {mae:.1f} percentage points mean absolute error.')
                            st.dataframe(comparison, hide_index=True)
                            st.download_button('Download ownership comparison', comparison.to_csv(index=False),
                                               f'{slate}_{contest}_{version[:12]}_ownership.csv', mime='text/csv')
                            if not calibration.empty:
                                st.caption('Fresh pre-tip ownership bands and matched provider P85 calibration. Descriptive only; missing ceilings excluded.')
                                st.dataframe(calibration.round(3),hide_index=True)
                                st.download_button('Download ownership and ceiling calibration',calibrated.to_csv(index=False),
                                    f'{slate}_{contest}_{version[:12]}_ownership_ceiling.csv',mime='text/csv')
