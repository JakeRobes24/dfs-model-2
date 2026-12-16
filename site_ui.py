"""Shared Streamlit entry point for production and development preview."""
from datetime import date, datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from io import BytesIO
from time import monotonic
from hashlib import sha256
import json
import re
from collections import Counter

import pandas as pd
import streamlit as st

from advanced_ui import render_advanced
from evidence import publication_times, validate_sources
from history_intake_ui import render_slate_archive, render_archive_receipt_check
from history_panel import render_history_panel
from slate_results_ui import render_post_slate
from market_evidence import game_market_evidence, player_market_evidence
from model import (allowed_slots, is_single_game, optimize, optimize_late_swap, optimizer_pool_report,
                   point_multiplier, roster_overlap_cap, roster_slots, slot_labels, slot_salary,
                   validate_roster_teams)
from nba_entry_delivery import ENTRY_STATUS_ARTIFACT, fanduel_upload_csv, ordered_candidates
from nba_ownership import archive_ownership
from opportunity_evidence import opportunity_evidence
from prelock import REQUIRED
from public_player_news_ui import news_artifact, render_public_player_news, supplemental_news_artifact
from nba_prelock_availability_receipt import STARTER_ARCHIVE, audit_starters, preserve_pretip_starters
from nba_distribution_review import timestamp as aware_timestamp
from slate_import import matchup_key, reconcile_exports, team_code
from slate_execution import POLICY, deadlines, entry_blockers
from slate_execution_ui import render_operator_entry_status, restore_controls, save_stage, show_checkpoint, start
from slate_research import (
    ET, FTA_NBA_BOARD, LINEUPEXPERTS_TODAY, compare_reference, fantasysportsedge_reference, games_for_date,
    fta_nba_reference, get_public_research, historical_context, lineupexperts_reference,
    match_public, recent_boxscores, score_slate,
)
from slate_tools_ui import render_challenger


@st.fragment
def render_candidate_range_download(receipt, slate):
    st.download_button('Download candidate ranges and roster snapshot', receipt,
                       file_name=f'{slate}-candidate-range-receipt.json',
                       mime='application/json')


@st.cache_data(ttl=60, max_entries=8, show_spinner=False)
def public_slate_schedule(slate):
    try:
        return games_for_date(slate)
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        return []


def started_contest_games(schedule, games, now):
    """Match exact contest games and detect reported starts or elapsed tip times."""
    remaining = {matchup_key(game) for game in games}
    started = set()
    matched = Counter()
    for entry in schedule:
        away, home = (team_code((entry.get(side) or {}).get('teamTricode', ''))
                      for side in ('awayTeam', 'homeTeam'))
        key = matchup_key(f'{away}@{home}')
        tip = aware_timestamp(entry.get('gameTimeUtc'))
        if key not in remaining or tip is None or tip.tz_convert(ET).date() != now.astimezone(ET).date():
            continue
        matched[key] += 1
        actual = aware_timestamp(entry.get('actualStartTimeUTC'))
        if tip <= now or entry.get('gameStatus') in (2, 3) or (actual is not None and actual <= now):
            started.add(key)
    return started, all(matched[key] == 1 for key in remaining)


@st.cache_data(ttl=300, max_entries=16, show_spinner=False)
def public_research(slate, checked_at):
    # Only public data is cached across sessions. Private history is owner-gated separately.
    requested_at = datetime.now(ET)
    return get_public_research(slate, requested_at if requested_at.date() == slate else checked_at)


@st.cache_data(ttl=60, max_entries=8, show_spinner=False)
def public_injury_watch(slate, minute, _checked_at):
    from slate_research import league_injuries, public_source_failure

    # Use the actual request cutoff for report eligibility, with one shared
    # public request per minute. The minute key never rounds down publication.
    try:
        rows, status = league_injuries(slate, _checked_at)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
        rows, status = [], public_source_failure(exc)
    received = datetime.now(ET).isoformat()
    return [dict(row, retrieved_at=row.get('retrieved_at') or received) for row in rows], status, _checked_at.isoformat(), received


@st.fragment(run_every=60)
def render_injury_watch(slate, scope, pool, notes, games, recovered_reports):
    from nba_injury_watch import changed_statuses, merge_reports, report_window, review_watched_starters, supplement_reports
    from nba_live_starters import starter_window

    checked = datetime.now(ET)
    if checked.date() != slate:
        return
    stopped_key = 'nba_injury_watch_finished_scope'
    if st.session_state.get(stopped_key) == scope:
        st.caption('Official injury watch ended when the last contest game started.')
        return
    schedule = public_slate_schedule(slate)
    started, complete = started_contest_games(schedule, games, checked)
    if complete and len(started) == len({matchup_key(game) for game in games}):
        st.session_state[stopped_key] = scope
        st.caption('Official injury watch ended when the last contest game started.')
        return
    open_games = report_window(schedule, games, started, complete, checked, slate)
    if not open_games:
        st.caption('Official injury watch waits for verified open games within the review window.')
        return
    watched = st.session_state.get('nba_injury_watch_state')
    if watched is None or watched['scope'] != scope:
        watched = {'scope': scope, 'records': recovered_reports, 'latest_change': None}
    minute = checked.replace(second=0, microsecond=0)
    starter_games = starter_window(schedule, games, checked, slate)
    if starter_games:
        scoped = tuple(game for game in games if matchup_key(game) in starter_games)
        with ThreadPoolExecutor(max_workers=1) as workers:
            starter_load = workers.submit(public_starter_watch, slate, minute, scoped, checked, schedule)
            raw, status, requested, received = public_injury_watch(slate, minute, checked)
            starter_rows, starter_status = starter_load.result()
    else:
        raw, status, requested, received = public_injury_watch(slate, minute, checked)
        starter_rows, starter_status = [], None
    # A cached return can contain a report retrieved after this poll began.
    current = datetime.now(ET)
    started, complete = started_contest_games(schedule, games, current)
    open_games = report_window(schedule, games, started, complete, current, slate)
    if not open_games:
        return
    records = merge_reports(watched['records'], raw, current)
    prior_notes = supplement_reports(notes, watched['records'])
    changes = changed_statuses(pool, prior_notes, supplement_reports(notes, records), open_games, current)
    starters = review_watched_starters(pool, notes, starter_rows, watched.get('starters'), schedule,
                                      starter_games & open_games, slate, current,
                                      POLICY['NBA']['starter_capture_max_age_minutes'])
    receipt = dict(requested_at=requested, retrieved_at=received, status=status,
                   latest_change=watched['latest_change'])
    if changes:
        receipt['latest_change'] = dict(detected_at=current.isoformat(), changes=changes)
    st.session_state['nba_injury_watch_state'] = dict(scope=scope, records=records, starters=starters, **receipt)
    st.caption(f'Official injury watch checked {received}. {status}')
    if receipt['latest_change']:
        labels = ', '.join(f"{row['player']} ({row['status']})" for row in receipt['latest_change']['changes'])
        st.warning(f'Official availability changed · {labels}. Review affected entries and teammates.')
    if starter_status:
        st.caption(starter_status)
    if starters['disputes']:
        st.warning('Confirmed starter reports disagree for ' + ', '.join(starters['disputes']) + '. Review the original sources.')
    before = watched.get('starters') or {}
    if (changes or starters['marks'] != before.get('marks', {})
            or starters['disputes'] != before.get('disputes', [])):
        st.rerun()


@st.cache_data(ttl=60, max_entries=12, show_spinner=False)
def public_starter_watch(slate, minute, games, _checked_at, _schedule):
    from nba_live_starters import official_starter_research
    from slate_research import public_source_failure, rotowire_starter_research

    scoped = {matchup_key(game) for game in games}
    with ThreadPoolExecutor(max_workers=1) as workers:
        league_load = workers.submit(official_starter_research, slate, _schedule, games, _checked_at)
        try:
            wire, _ = rotowire_starter_research(slate, _checked_at)
            wire = [row for row in wire if matchup_key(row['game']) in scoped]
            wire_status = f'RotoWire reported {len(wire) // 5} complete fives'
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            wire, wire_status = [], 'RotoWire ' + public_source_failure(exc)
        league, league_status = league_load.result()
    return league + wire, f'{league_status} · {wire_status}'


@st.cache_data(ttl=1800, max_entries=16, show_spinner=False)
def public_rotations(slate, games):
    from nba_final_box_cache import FINAL_BOX_CACHE
    return recent_boxscores(slate, set(games), box_cache=FINAL_BOX_CACHE)


@st.cache_data(ttl=1800, max_entries=8, show_spinner=False)
def extended_rotations(slate, games):
    from nba_final_box_cache import FINAL_BOX_CACHE
    return recent_boxscores(slate, set(games), game_limit=10, days_back=24, box_cache=FINAL_BOX_CACHE,
                            include_schedule_ranks=True)


@st.cache_data(ttl=1800, max_entries=12, show_spinner=False)
def public_historical_roles(rows, slate, longer):
    # Public final-box role research only. Never feed recovered roles back into
    # the existing live score calculation or eligibility decision.
    from nba_historical_roles import recover_espn_roles
    from slate_research import fetch
    return recover_espn_roles(rows, cutoff_day=slate,
                              load_json=lambda url: json.loads(fetch(url)),
                              max_games=120 if longer else 48)


@st.cache_data(ttl=300, max_entries=4, show_spinner=False)
def public_lineupexperts_reference(slate, today):
    return lineupexperts_reference(slate, today)


@st.cache_data(ttl=300, max_entries=8, show_spinner=False)
def public_fta_reference(slate, as_of, games):
    return fta_nba_reference(slate, as_of, games)


def render_reference_board(scored, rows, stamp, source, context, *, key_prefix=''):
    comparison = compare_reference(scored, rows)
    if comparison.empty:
        st.info(f'{source} has no eligible exact matches within the contest.')
        return comparison
    publication = publication_times(pd.Series([stamp])).iloc[0]
    if pd.notna(publication):
        publication = publication.tz_convert(ET)
        display_time = publication.strftime('%b %d, %I:%M %p ET')
        published_at = publication.isoformat()
    else:
        display_time = 'publication unverified'
        published_at = None
    st.caption(f'{source} · {display_time} · {len(comparison)} matched. {context}')
    labels = {'fanduel_name': 'Player', 'projected_fd_points': 'DAILY FD',
              'adjusted_fd_points': 'Model FD', 'reference_points': 'Source FD',
              'points_gap': 'Points gap', 'adjusted_minutes': 'Model minutes',
              'reference_minutes': 'Source minutes', 'minutes_gap': 'Minutes gap',
              'reference_ownership': 'Projected ownership %', 'reference_ceiling': 'Simulated 85th percentile',
              'research_check': 'Research check'}
    columns = [key for key in labels if key in comparison]
    flagged = comparison.research_check.str.contains('Missing|Review')
    display = pd.concat([comparison.loc[flagged], comparison.loc[~flagged]])
    st.dataframe(display[columns].rename(columns=labels), hide_index=True)
    st.download_button(f'Download {source} comparison',
                       display.assign(reference_provider=source, source_updated_at=published_at)
                       [['fanduel_id', *columns, 'reference_provider', 'source_updated_at']].to_csv(index=False),
                       f"{source.lower().replace(' ', '_')}_comparison.csv", mime='text/csv',
                       key=f'{key_prefix}reference_download_{source}')
    return comparison


def read_optional(upload, required, *, id_column=None):
    if upload is None:
        return None
    raw = upload.getvalue()
    if len(raw) > 8 * 1024 * 1024:
        raise ValueError('Each slate CSV must be smaller than 8 MiB.')
    frame = pd.read_csv(BytesIO(raw), dtype={id_column: str} if id_column else None)
    missing = set(required) - set(frame)
    if missing:
        raise ValueError(f'{upload.name} is missing: {", ".join(sorted(missing))}.')
    return frame


def manual_inputs(as_of, *, suffix='', saved_uploads=None, pool=None):
    from nba_scoring_inputs import CEILING_UPLOAD, HISTORY_UPLOAD, MINUTES_UPLOAD, POINTS_UPLOAD, PRELOCK_UPLOAD
    from slate_upload_session import SlateUpload

    with st.expander('Optional research uploads and optimizer settings'):
        minutes_file = st.file_uploader('Independent minutes CSV', type='csv', key='slate_manual_minutes' + suffix)
        history = st.file_uploader('Historical minutes CSV', type='csv', key='slate_manual_history' + suffix)
        prelock = st.file_uploader('Reviewed pre-lock CSV', type='csv', key='slate_manual_prelock' + suffix)
        points_file = st.file_uploader('Verified LineupExperts points and optional paired minutes CSV', type='csv',
                                        key='slate_reviewed_points' + suffix)
        ceiling = st.file_uploader('Researched GPP ceilings CSV', type='csv', key='slate_manual_ceiling' + suffix)
        if saved_uploads and st.checkbox('Use saved numerical uploads for empty slots', value=True,
                                         key='slate_saved_numerical' + suffix):
            def saved_or_new(upload, name):
                return SlateUpload(name, saved_uploads[name]) if upload is None and name in saved_uploads else upload

            minutes_file = saved_or_new(minutes_file, MINUTES_UPLOAD)
            points_file = saved_or_new(points_file, POINTS_UPLOAD)
            history = saved_or_new(history, HISTORY_UPLOAD)
            prelock = saved_or_new(prelock, PRELOCK_UPLOAD)
            ceiling = saved_or_new(ceiling, CEILING_UPLOAD)
            st.caption('Saved estimates are reviewed at the current cutoff. Upload a replacement or uncheck to start without them.')
        st.caption('Optional LineupExperts data requires fanduel_id, points, and observed_at with a timezone. Use a verified source update time. For missing-DAILY fallback, also supply the original retrieved_at and an explicit unconditional projection_basis. Paired minutes must come from the same published projection.')
        st.caption('For GPP upside, supply fanduel_id and ceiling_fd_points for each optimizable player.')
        st.caption('Minutes: player, source, minutes, observed_at, independent_group (optional). Fallback minutes also require published_at, retrieved_at and unconditional projection_basis. History: player, season_mpg, last5_mpg, last10_mpg.')
        st.caption('Reviewed pre-lock: fanduel_id, source, independent_group, observed_at, official, status, starter, role, minutes.')
        exclude = st.checkbox('Exclude low-confidence players', value=POLICY['NBA']['exclude_low_confidence'],
                              key='slate_exclude')
        if pool is not None and is_single_game(pool):
            maximum_overlap = len(roster_slots(pool)) - 1
            overlap = st.slider('Maximum shared players between lineups', 4, maximum_overlap,
                                roster_overlap_cap(pool, POLICY['NBA']['max_overlap']),
                                key='slate_single_game_overlap')
        else:
            overlap = st.slider('Maximum shared players between lineups', 4, 8, POLICY['NBA']['max_overlap'],
                                key='slate_overlap')
        uploads = {name: upload.getvalue() for name, upload in (
            (MINUTES_UPLOAD, minutes_file), (POINTS_UPLOAD, points_file), (HISTORY_UPLOAD, history),
            (PRELOCK_UPLOAD, prelock), (CEILING_UPLOAD, ceiling),
        ) if upload is not None}
        try:
            minutes = read_optional(minutes_file, {'player', 'source', 'minutes', 'observed_at'})
            history = read_optional(history, {'player', 'season_mpg', 'last5_mpg', 'last10_mpg'})
            prelock = read_optional(prelock, REQUIRED, id_column='fanduel_id')
            reviewed_points = read_optional(points_file, {'fanduel_id', 'points', 'observed_at'}, id_column='fanduel_id')
            if reviewed_points is not None:
                if reviewed_points.fanduel_id.duplicated().any() or not reviewed_points.observed_at.astype(str).str.contains(
                    r'(?:Z|[+-][0-9]{2}:[0-9]{2})$', regex=True
                ).all():
                    raise ValueError('Verified LineupExperts rows need unique IDs and an update time with a timezone.')
            ceiling = read_optional(ceiling, {'fanduel_id', 'ceiling_fd_points'}, id_column='fanduel_id')
        except (ValueError, OSError) as exc:
            st.error(str(exc))
            return None
        if minutes is not None:
            # The shared validator checks explicit publication time, basis and provider family.
            audited = validate_sources(minutes.copy())
            published = pd.to_datetime(audited.observed_at, utc=True, errors='coerce')
            good = (audited.valid_minutes & published.between(as_of - timedelta(hours=6), as_of)
                    & audited.source.fillna('').astype(str).str.strip().ne(''))
            if not good.all():
                st.warning(f'{int((~good).sum())} minutes estimates were stale, undated, missing a timezone, conditional or invalid.')
            minutes = audited.loc[good].assign(observed_at=published[good])
        return minutes, history, prelock, ceiling, exclude, overlap, reviewed_points, uploads


def generate_and_challenge(pool, overlap, exclude, objective='adjusted_fd_points', *,
                           time_budget_seconds=None, number=None):
    deadline = None if time_budget_seconds is None else monotonic() + time_budget_seconds
    solve = partial(optimize, pool, exclude_uncertain=exclude, objective_column=objective)
    number = POLICY['NBA']['lineup_count'] if number is None else number
    if deadline is None:
        lineups = solve(number=number, max_overlap=overlap)
    else:
        remaining = deadline - monotonic()
        # Reserve up to one solver interval for the leading roster's distinct
        # alternative; unused portfolio time remains available to that solve.
        reserve = min(35.0, max(0.0, remaining) * .20)
        portfolio_budget = remaining - reserve
        lineups = solve(number=number, max_overlap=overlap, time_budget_seconds=portfolio_budget) if portfolio_budget > 0 else pd.DataFrame()
    if lineups.empty:
        return lineups, pd.DataFrame(), pd.DataFrame()
    # Lineup 1 has the best unconstrained objective. A single extra solve finds
    # its best distinct rival. Lineup 1 is itself a distinct rival to every other lineup.
    first = lineups[lineups.lineup.eq(1)]
    if deadline is None:
        alternative = solve(number=1, exclude_rosters=(first.fanduel_id,))
    else:
        remaining = deadline - monotonic()
        alternative = solve(number=1, exclude_rosters=(first.fanduel_id,), time_budget_seconds=remaining) if remaining > 0 else pd.DataFrame()
    scores = pool.set_index('fanduel_id')[objective]
    def objective_total(roster):
        values = scores.loc[roster.fanduel_id]
        return (values * roster.set_index('fanduel_id').score_multiplier).sum() if is_single_game(pool) else values.sum()
    comparisons = []
    for number, roster in lineups.groupby('lineup'):
        rival = alternative if number == 1 else first
        if rival.empty:
            continue
        comparisons.append({
            'Lineup': number, 'Projected FD': round(roster.adjusted_fd_points.sum(), 2),
            'Best distinct alternative FD': round(rival.adjusted_fd_points.sum(), 2),
            'Alternative minus lineup': round(rival.adjusted_fd_points.sum() - roster.adjusted_fd_points.sum(), 2),
            'Alternative salary': rival.salary.sum(), 'Alternative proven optimal': bool(rival.solver_optimal.all()),
            'Objective edge of alternative': round(objective_total(rival) - objective_total(roster), 2),
        })
    return lineups, pd.DataFrame(comparisons), alternative


def show_results(pool, lineups, comparison, alternative, *, blockers=(), entry_open=False, number=4):
    total = 0 if lineups.empty else lineups.lineup.nunique()
    if total < number:
        st.warning(f'{total} legal lineups found with the current overlap setting and usable projections.')
    if not total:
        return
    for candidate in (lineups, alternative):
        if not candidate.empty:
            for _, roster in candidate.groupby('lineup'):
                validate_roster_teams(pool, roster.fanduel_id, require_teams=True)
    status = pool.set_index('fanduel_id')
    if not lineups.solver_optimal.all():
        st.warning('The optimizer reached its time limit for at least one candidate.')
    for number, roster in lineups.groupby('lineup'):
        with st.expander(f'Lineup {number} · {roster.adjusted_fd_points.sum():.1f} FD · ${roster.salary.sum():,}',
                         expanded=number == 1):
            players = []
            for row in roster.itertuples():
                name = re.sub(r'([\\`*_{}\[\]<>()#|])', r'\\\1', row.player)
                players.append(rf'- **{row.entry_slot}** · {name} · {row.team} · {row.game} · '
                               rf'\${row.salary:,} · {row.fanduel_id} · {row.adjusted_fd_points:.1f} FD')
            st.markdown('\n'.join(players))
            counts = status.loc[roster.fanduel_id, 'team'].value_counts()
            st.caption('Team composition: ' + ' · '.join(f'{team} {count}' for team,count in counts.items()))
            uncertain = status.loc[roster.fanduel_id]
            review = uncertain[(uncertain.confidence.isin(['low', 'missing']))
                               | uncertain.prelock_status.eq('probable')
                               | uncertain.research_attention.str.contains('Availability|disagreement|Role')]
            if len(review):
                st.caption('Review before entry: ' + ', '.join(review.fanduel_name))
    if total and alternative.empty:
        st.warning('The distinct alternative to the leading lineup was not produced; full alternative comparison is incomplete.')
    if not comparison.empty:
        with st.expander('Compare against the full pool'):
            st.caption('Each comparison uses a different legal roster from players with usable projections. Reusing the strongest rival across lineups measures the cost of portfolio overlap.')
            st.dataframe(comparison, hide_index=True)
            if not alternative.empty:
                st.download_button('Download strongest alternative to lineup 1', alternative.to_csv(index=False),
                                   'strongest_alternative.csv')
    from nba_checkpoint_changes import can_reuse_candidates
    verified = can_reuse_candidates((lineups, comparison, alternative), pool, number=number)
    if not verified:
        st.warning('Provisional candidates: full portfolio or proven-optimal alternative comparison incomplete. Reassess before entry.')
    elif blockers:
        st.warning('Provisional candidates: required execution evidence is incomplete. Open the checkpoint review.')
    ready = verified and not blockers and entry_open
    if entry_open:
        st.caption('Check available spots and each player’s lock in FanDuel before submitting. Save your entry confirmation in FanDuel.')
        st.download_button('Download FanDuel CSV' if ready else 'Download provisional FanDuel CSV',
                           fanduel_upload_csv(lineups, pool), 'fanduel_lineups.csv', mime='text/csv', on_click='ignore')
    st.download_button('Download lineups' if ready else 'Download provisional candidates',
                       lineups.to_csv(index=False),
                       ('four_lineups.csv' if number == 4 else 'two_lineups.csv') if ready else 'provisional_candidates.csv',
                       mime='text/csv', on_click='ignore')


def _recovered_portfolio_for_refresh(execution, slate, contest_id, contest_bytes, daily_bytes, pool=None, *,
                                     number=4, expected_settings=None):
    if execution is None:
        return False
    manifest, files = execution
    from slate_execution import CONFIG_BYTES
    from slate_execution_ui import _model_revision
    revision = _model_revision()
    if not revision or manifest.get('model_version') != revision or files.get('execution_policy.json') != CONFIG_BYTES:
        return False
    if ((manifest['sport'], manifest['slate_date'], manifest['contest_id'])
            != ('NBA', slate.isoformat(), str(contest_id))
            or (files.get('contest.csv'), files.get('daily.csv'))!=(contest_bytes,daily_bytes)):
        return False
    try:
        from nba_checkpoint_changes import can_reuse_candidates
        if expected_settings is not None:
            settings = json.loads(files['nba_solver_settings.json'])
            if any(settings.get(key, 'strict' if key == 'numerical_policy' else None) != value
                   for key, value in expected_settings.items()):
                return False
        result = [pd.read_csv(BytesIO(files[name])) for name in
                  ('nba_candidates.csv','nba_challenger_comparison.csv','nba_alternative.csv')]
        return can_reuse_candidates(result, pool, number=number)
    except (ValueError, TypeError, KeyError, AttributeError):
        return False


def _archived_candidates(execution):
    if execution is None:
        return None
    manifest, files = execution
    raw = files.get('nba_candidates.csv')
    if not raw:
        return None
    scope = (manifest['contest_id'], manifest['slate_date'],
             sha256(files['contest.csv']).hexdigest(), sha256(files['daily.csv']).hexdigest())
    saved_at = manifest['stages'].get('optimization', {}).get('observed_at')
    return scope, raw, saved_at


def _saved_swap_peers(execution, archive_names, as_of):
    manifest, files = execution
    entries = []
    for name in archive_names:
        if name not in files:
            continue
        try:
            record = json.loads(files[name])
            stamp = pd.Timestamp(record['reviewed_at'])
            payload = record['files']
            if (record['status'] == 'reviewed_alternative' and record['contest_id'] == manifest['contest_id']
                    and record['slate_date'] == manifest['slate_date'] and stamp.tzinfo is not None
                    and stamp <= as_of and record['input_sha256'] == manifest['stages']['import']['evidence']):
                raw = payload.get('nba_swap_peer_entries_upload.csv')
                entries.append((stamp, raw.encode() if isinstance(raw, str) else None))
        except (TypeError, ValueError, KeyError, AttributeError):
            continue
    if not entries:
        return None
    return max(reversed(entries), key=lambda item: item[0])[1]


def _show_archived_candidates(pool, raw, saved_at, *, expanded):
    fields = {'lineup': 'Lineup', 'entry_slot': 'Slot', 'player': 'Player', 'team': 'Team',
              'game': 'Game', 'salary': 'Salary', 'fanduel_id': 'FanDuel ID',
              'adjusted_fd_points': 'Saved FD points'}
    with st.expander('Recovered candidates · read-only', expanded=expanded):
        st.caption('Saved projections from the recovered checkpoint. Review current availability, projections and locks before entry.')
        if saved_at:
            st.caption(f'Candidate checkpoint recorded {saved_at}.')
        try:
            rows = ordered_candidates(pool, pd.read_csv(BytesIO(raw), dtype={'fanduel_id': str}))
            if rows.empty:
                raise ValueError('The saved candidate CSV contains no rows.')
        except (ValueError, TypeError) as exc:
            st.warning(f'Saved candidate preview unavailable. {exc}')
        else:
            st.dataframe(rows[list(fields)].rename(columns=fields), hide_index=True)
        st.download_button('Download recovered candidate CSV', raw, 'recovered_candidates.csv',
                           mime='text/csv', key='nba_archived_candidate_download', on_click='ignore')


def render_slate(history_slot):
    st.header('1. Upload your slate')
    st.caption('FanDuel NBA · classic and single-game contests · $60,000 cap')
    from slate_upload_session import NO_DAILY, SlateUpload, select_upload_pair
    # Widget metadata can outlive its uploaded bytes on a rerun. Keep the exact
    # reconciled pair in this user's session, never in a shared Streamlit cache.
    clear_uploads = st.button('Clear slate files and results', key='slate_clear_uploads')
    if clear_uploads:
        for key in ('slate_retained_uploads','slate_results',
                    'last_complete_portfolio','late_swap_result','nba_direct_swap_result','nba_execution','nba_resume',
                    'nba_resume_record','nba_revision','nba_save_receipt',
                    'nba_recovered_candidate_execution','nba_archived_candidate_reference','nba_original_checkpoint',
                    'nba_fallback','nba_saved_research','nba_recovered_numerical_uploads',
                    'nba_single_game_lineup_count','nba_classic_lineup_count','last_complete_portfolio_settings'):
            st.session_state.pop(key, None)
    uploads = st.container()
    restored = restore_controls('NBA')
    if restored:
        # A saved result remains readable across model revisions. The existing
        # late-refresh safeguard keeps its own stricter compatibility check.
        st.session_state['nba_archived_candidate_reference'] = _archived_candidates(
            st.session_state.get('nba_recovered_candidate_execution'))
    generation = st.session_state.get('nba_upload_generation', 0)
    if clear_uploads or restored:
        # Remount the browser uploaders so stale file chips cannot survive recovery or clear.
        generation += 1
        st.session_state['nba_upload_generation'] = generation
    suffix = f'_{generation}' if generation else ''
    with uploads:
        contest = st.file_uploader('FanDuel contest CSV', type='csv', key='slate_contest' + suffix)
        daily = st.file_uploader('DAILY projection CSV', type='csv', key='slate_daily' + suffix)
        no_daily_key = 'slate_without_daily' + suffix
        if restored and restored[1] == NO_DAILY:
            st.session_state[no_daily_key] = True
        without_daily = daily is None and st.checkbox('Use independent research without a DAILY export', key=no_daily_key)
    now = datetime.now(ET)
    def snapshot(upload):
        if upload is None:
            return None
        data = upload.getvalue()
        if len(data) > 8 * 1024 * 1024:
            raise ValueError('Each slate CSV must be smaller than 8 MiB.')
        return SlateUpload(upload.name, data)
    try:
        incoming = restored or (snapshot(contest), snapshot(daily))
        retained = st.session_state.get('slate_retained_uploads')
        pair, recovered = select_upload_pair(*incoming, retained, without_daily=without_daily)
        if pair is None:
            # A changed or invalid partial upload invalidates the old pair;
            # subsequent widget loss must not resurrect the previous slate.
            if retained is not None:
                st.session_state.pop('slate_retained_uploads', None)
            if any(item is not None for item in incoming):
                st.info('Upload the matching contest and DAILY files, or explicitly continue without DAILY. A changed upload cannot be mixed with earlier inputs.')
            elif retained is None:
                st.caption('Upload the contest CSV and matching DAILY export, or explicitly continue without DAILY.')
            with history_slot:
                render_history_panel()
            return
        if not recovered and pair != retained:
            st.session_state.pop('slate_retained_uploads', None)
        contest_copy, daily_copy = pair
        contest_bytes, daily_bytes = contest_copy.data, daily_copy.data
        pool, contest_id, extra = reconcile_exports(contest_bytes, daily_bytes)
        st.session_state['slate_retained_uploads'] = pair
        if recovered:
            st.warning('Recovered the last reconciled CSV pair from this session. Check the filenames and contest below; use Clear slate files and results to replace them.')
        if restored or recovered:
            st.caption(f'{contest_copy.name} · {daily_copy.name}')
        if daily_copy == NO_DAILY:
            st.info('DAILY export omitted. Players need supported independent evidence before they can enter the optimizer.')
    except (ValueError, OSError, KeyError) as exc:
        st.error(str(exc))
        return
    filename_date = re.search(r'(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)', contest_copy.name)
    suggested_date = now.date()
    if filename_date:
        try:
            suggested_date = date.fromisoformat(filename_date[0])
        except ValueError:
            pass
    latest = now.date() + timedelta(days=1)
    date_key = f'slate_date_{contest_id}'
    if restored:
        manifest = st.session_state['nba_execution'][0]
        saved_date = date.fromisoformat(manifest['slate_date'])
        if manifest['contest_id'] != contest_id or saved_date > latest:
            st.error('Saved slate ID or date does not match the supported original contest.')
            return
        st.session_state[date_key] = saved_date
    slate = st.date_input('Slate date (ET)', min(suggested_date, latest), max_value=latest, key=date_key)
    single_game = is_single_game(pool)
    slots = roster_slots(pool)
    labels = slot_labels(pool)
    if single_game:
        st.caption('Single game · one MVP and five UTIL · MVP earns 1.5× points at the listed MVP salary.')
    else:
        st.caption('Classic · nine unique players.')
    delivery_count = st.selectbox('Candidates to generate', (POLICY['NBA']['lineup_count'], 2),
                                  key='nba_single_game_lineup_count' if single_game else 'nba_classic_lineup_count')
    st.write(f'**FanDuel contest {contest_id}** · {slate:%b %d} · {pool.game.nunique()} games · {len(pool)} players')
    research_scope = (str(contest_id), str(slate), sha256(contest_bytes).hexdigest())
    checkpoint_key = (*research_scope, sha256(daily_bytes).hexdigest())
    numerical_state_key = 'nba_recovered_numerical_uploads'
    if restored:
        from nba_scoring_inputs import NUMERICAL_UPLOADS

        saved = st.session_state['nba_execution'][1]
        saved_numerical = {name: saved[name] for name in NUMERICAL_UPLOADS if name in saved}
        st.session_state[numerical_state_key] = (checkpoint_key, saved_numerical)
    recovered_numerical = st.session_state.get(numerical_state_key)
    saved_uploads = None
    if recovered_numerical and recovered_numerical[0] == checkpoint_key:
        saved_uploads = recovered_numerical[1]
    start('NBA', slate, contest_id, pair)
    capacity = render_operator_entry_status('NBA', ENTRY_STATUS_ARTIFACT, max_entries=POLICY['NBA']['lineup_count'],
                                            clock=lambda: datetime.now(ET).isoformat())
    save_stage('NBA', 'reconciliation', 'passed', {'nba_reconciliation.csv':pool.to_csv(index=False).encode()},
               f'All {len(pool)} FanDuel records accounted for, with import issues retained.')
    with history_slot:
        history = render_history_panel()
    history = history if history is not None else pd.DataFrame()

    st.header('2. Review the player pool')
    refresh = st.button('Refresh all research', key='slate_refresh')
    news_players = pool[['fanduel_id', 'fanduel_name', 'team', 'game']].rename(
        columns={'fanduel_id': 'contest_id', 'fanduel_name': 'player'}).to_dict('records')
    news_refresh = render_public_player_news('NBA', slate, now, sha256(contest_bytes).hexdigest(), news_players)
    refresh = refresh or news_refresh
    # Reuse the same freshness window on reruns. A manual refresh is scoped to this session.
    window = now.replace(second=0, microsecond=0, minute=(now.minute // 5) * 5)
    refresh_key = 'slate_refreshed_at'
    saved_refresh = st.session_state.get(refresh_key)
    if refresh:
        saved_refresh = (research_scope, datetime.now(ET))
        st.session_state[refresh_key] = saved_refresh
    checked_at = max(window, saved_refresh[1]) if isinstance(saved_refresh, tuple) and saved_refresh[0] == research_scope else window
    from nba_research_acquisition import acquire_research
    from slate_research import get_reference_research
    games = tuple(sorted(set(pool.game)))
    reference_key = ('slate_reference_boards', *research_scope, checked_at.isoformat(), games)
    saved_reference = st.session_state.get('slate_reference_snapshot')
    reference_retry = False
    if slate == now.date():
        reference_retry = st.button('Recheck reference boards only', key='slate_all_references')
    need_reference = (slate == now.date() and
                      (refresh or reference_retry or saved_reference is None or saved_reference[0] != reference_key))
    reference_loader = (lambda: get_reference_research(slate, datetime.now(ET), games)) if need_reference else None
    with st.spinner('Checking official reports, rotations, independent projections and reference boards…'):
        live, recent, refs, timing = acquire_research(
            lambda: public_research(slate, checked_at),
            lambda: public_rotations(slate, games), reference_loader)
    notes, projections, source_status = live
    rotations, rotation_status = recent
    watch_scope = (*research_scope, generation)
    injury_artifact = 'nba_injury_watch_receipt.json'
    from nba_injury_watch import restore_watch_records, supplement_reports

    recovered_reports = restore_watch_records(st.session_state['nba_execution'][1].get(injury_artifact), pool, slate, now)
    if slate == now.date():
        watch = st.checkbox('Watch official injury changes', key=f'nba_watch_injuries_{contest_id}_{slate}',
                            help='Checks roughly once a minute while this page is open, from 30 minutes before the first tip until the last game starts.')
        if watch:
            render_injury_watch(slate, watch_scope, pool, notes, games, recovered_reports)
    injury_watch = st.session_state.get('nba_injury_watch_state')
    injury_watch_receipt = None
    starter_notes = notes
    if injury_watch is not None and injury_watch['scope'] == watch_scope:
        notes = supplement_reports(notes, injury_watch['records'])
        from nba_injury_watch import watched_starter_notes

        notes, starter_notes = watched_starter_notes(notes, injury_watch.get('starters'))
        injury_watch_receipt = {key: injury_watch[key] for key in
                                ('requested_at', 'retrieved_at', 'status', 'latest_change', 'records')}
        source_status = [*source_status, ('NBA official injury watch', injury_watch['status'])]
    elif recovered_reports:
        notes = supplement_reports(notes, recovered_reports)
        source_status = [*source_status, ('NBA official injury watch', 'Timely saved records recovered')]
    if need_reference:
        st.session_state['slate_reference_snapshot'] = (reference_key, refs, datetime.now(ET))
    with st.expander('Research retrieval timing'):
        st.caption(f'Acquisition wall time: {timing["elapsed_seconds"]:.2f}s. Task times overlap and include cache access; not publication times.')
        st.dataframe(pd.DataFrame([{'Research batch': name, 'Seconds': round(seconds, 3)}
                                  for name, seconds in timing['tasks'].items()]), hide_index=True)
    source_status = [*source_status, ('NBA recent box scores', rotation_status)]
    manual_suffix = '_' + sha256('|'.join((*checkpoint_key, str(generation))).encode()).hexdigest()
    manual = manual_inputs(now, suffix=manual_suffix, saved_uploads=saved_uploads, pool=pool)
    if manual is None:
        return
    minutes, minutes_history, prelock, ceiling, exclude, overlap, reviewed_points, numerical_uploads = manual
    # The live boards may provide useful reference numbers without publishing
    # whether they include availability. Keep those rows out of scoring.
    from nba_observed_freshness import ARTIFACT as OBSERVED_FRESHNESS, observed_freshness, scoring_observations
    matched_notes = match_public(pool, scoring_observations(notes), slate=slate)
    if prelock is not None:
        matched_notes += prelock.to_dict('records')
    historical = historical_context(pool, history, rotations, slate, current_role_only=True)
    matched_points = match_public(pool, scoring_observations(projections, slate=slate, as_of=now), slate=slate)
    reference_only = sum(row.get('fallback_basis_attested') is False for row in projections)
    if reference_only:
        st.caption(f'{reference_only} returned point estimates have an unverified forecast basis and are held for reference.')
    if reviewed_points is not None:
        if not reviewed_points.fanduel_id.isin(pool.fanduel_id).all():
            st.error('LineupExperts points must use player IDs from the loaded contest.')
            return
        reviewed_points = reviewed_points.copy()
        reviewed_points['fallback_basis_attested'] = 'projection_basis' in reviewed_points
        if 'published_at' not in reviewed_points:
            reviewed_points['published_at'] = reviewed_points.observed_at
        if 'projection_basis' not in reviewed_points:
            reviewed_points['projection_basis'] = 'unconditional'
        matched_points += reviewed_points.assign(source=LINEUPEXPERTS_TODAY).to_dict('records')
    # Re-run freshness and identity checks on every restored research file.
    from nba_frozen_research import restore_research, combine_history, mark_conditional_pool
    execution_files = st.session_state['nba_execution'][1]
    with st.expander('Use a saved full-pool research file'):
        frozen_upload = st.file_uploader('Contest-bound NBA research JSON', type='json',
                                         key='slate_frozen_' + sha256(contest_bytes + daily_bytes).hexdigest())
    frozen_bytes = frozen_upload.getvalue() if frozen_upload is not None else execution_files.get('nba_frozen_research.json')
    remembered = st.session_state.get('nba_saved_research')
    binding = (sha256(contest_bytes).hexdigest(), sha256(daily_bytes).hexdigest())
    if frozen_bytes is None and remembered and remembered[0] == binding:
        frozen_bytes = remembered[1]
    frozen_review = None
    saved_points, saved_notes = [], []
    if frozen_bytes is not None:
        try:
            saved_history, saved_notes, saved_points, frozen_review = restore_research(
                frozen_bytes, pool, contest_bytes, daily_bytes, slate, datetime.now(ET))
            st.session_state['nba_saved_research'] = (binding, frozen_bytes)
            historical = combine_history(historical, saved_history)
            matched_notes.extend(saved_notes)
            matched_points.extend(saved_points)
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            st.error(f'Saved research could not be applied: {exc}')
            return
    now = datetime.now(ET)
    scoring_as_of = now
    from nba_scoring_inputs import (AGREEMENT_REVIEW_UPLOAD, ARTIFACT as SCORING_INPUTS, MAX_BYTES,
                                    agreement_options, agreement_review_widget_key, agreement_widget_key,
                                    capture_scoring_inputs)
    from nba_reviewed_agreement import validate_review_scope

    experiment = st.checkbox('Use experimental numerical agreement', value=False,
                             key=agreement_widget_key(slate, contest_bytes, daily_bytes),
                             help='Test bounded independent point or minutes agreement with a positive DAILY baseline.')
    review_bytes, review_packet, review_schedule = None, None, None
    if experiment:
        reviewed_upload = st.file_uploader('Optional verified numerical research review', type='json',
                                          key=agreement_review_widget_key(slate, contest_bytes, daily_bytes))
        if reviewed_upload is not None:
            review_bytes = reviewed_upload.getvalue()
        elif saved_uploads:
            review_bytes = saved_uploads.get(AGREEMENT_REVIEW_UPLOAD)
        if review_bytes is not None:
            try:
                if len(review_bytes) > MAX_BYTES:
                    raise ValueError('Numerical review exceeds 8 MiB.')
                packet = json.loads(review_bytes)
                validate_review_scope(packet, contest_bytes, daily_bytes, slate)
                review_packet, review_schedule = packet, public_slate_schedule(slate)
            except (ValueError, TypeError, KeyError, AttributeError) as exc:
                st.warning(f'Optional numerical review could not be applied: {exc}')
                review_bytes = None
    numerical = agreement_options('agreement' if experiment else 'strict',
                                  match_public(pool, [*projections, *saved_points], slate=slate) if experiment else None,
                                  match_public(pool, [*notes, *saved_notes], slate=slate) if experiment else None,
                                  agreement_review=review_packet, agreement_schedule=review_schedule)
    try:
        scored, audit = score_slate(pool, historical, matched_notes, matched_points, scoring_as_of,
                                  manual_minutes=minutes, manual_history=minutes_history, **numerical)
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        if review_packet is None:
            raise
        st.warning(f'Optional numerical review could not be applied: {exc}')
        review_bytes = None
        numerical.pop('agreement_review')
        numerical.pop('agreement_schedule')
        scored, audit = score_slate(pool, historical, matched_notes, matched_points, scoring_as_of,
                                  manual_minutes=minutes, manual_history=minutes_history, **numerical)
    include_questionable = st.checkbox('Include officially questionable players for a conditional scenario',
                                       value=False, key='slate_conditional_' + binding[0])
    scored = mark_conditional_pool(scored, include_questionable)
    from nba_reviewed_availability import (ARTIFACT as AVAILABILITY_UPLOAD, AUDIT as AVAILABILITY_AUDIT,
                                          apply_availability, availability_widget_key, read_availability)

    availability_packet = None
    with st.expander('Reviewed availability observations'):
        availability_key = availability_widget_key(contest_bytes)
        availability_upload = st.file_uploader('Reviewed availability JSON with original captures', type='json',
                                               key=availability_key + (suffix if generation else ''))
        availability_raw = availability_upload.getvalue() if availability_upload else None
        if availability_raw is None and saved_uploads and AVAILABILITY_UPLOAD in saved_uploads:
            if st.checkbox('Use saved reviewed availability', value=True, key=availability_key + '_saved' + suffix):
                availability_raw = saved_uploads[AVAILABILITY_UPLOAD]
        if availability_raw is not None:
            try:
                availability_packet = read_availability(availability_raw, contest_bytes, daily_bytes, slate)
                scored, availability_audit = apply_availability(
                    scored, audit, availability_packet, slate, scoring_as_of, include_questionable)
            except (ValueError, TypeError, KeyError) as exc:
                st.error(f'Reviewed availability could not be applied. {exc}')
                return
            numerical_uploads[AVAILABILITY_UPLOAD] = availability_raw
            numerical_uploads[AVAILABILITY_AUDIT] = availability_audit.to_csv(index=False).encode()
            st.dataframe(availability_audit.drop(columns='capture_sha256'), hide_index=True)
    scoring_receipt = None
    try:
        scoring_receipt = capture_scoring_inputs(
            contest_bytes, daily_bytes, slate, scoring_as_of, historical, matched_notes, matched_points,
            manual_minutes=minutes, manual_history=minutes_history,
            include_questionable=include_questionable,
            model_revision=st.session_state['nba_execution'][0]['model_version'],
            reviewed_availability=availability_packet, **numerical)
    except (ValueError, TypeError, KeyError) as exc:
        st.warning(f'Scoring input receipt unavailable: {exc}')
    if frozen_review is not None:
        with st.expander('Saved full-pool research and scoring decisions'):
            st.dataframe(frozen_review.merge(scored[['fanduel_id', 'minutes_method', 'blend_status',
                                                     'adjusted_fd_points']], on='fanduel_id', validate='one_to_one'),
                         hide_index=True)
    missing = int((scored.eligible & ~scored.adjusted_fd_points.gt(0)).sum())
    starters = int(scored.prelock_starter.eq('starter').sum())
    if ceiling is not None:
        numeric = pd.to_numeric(ceiling.ceiling_fd_points, errors='coerce')
        if ceiling.fanduel_id.duplicated().any() or not ceiling.fanduel_id.isin(scored.fanduel_id).all():
            st.error('Ceilings must contain unique player IDs from this FanDuel contest.')
        else:
            scored['ceiling_fd_points'] = scored.fanduel_id.map(dict(zip(ceiling.fanduel_id, numeric)))
    from nba_checkpoint_changes import compare_checkpoints
    previous_checkpoint = st.session_state.get('slate_reviewed_checkpoint')
    if previous_checkpoint is not None and previous_checkpoint[0] == checkpoint_key:
        try:
            changes = compare_checkpoints(previous_checkpoint[1], scored)
        except ValueError as exc:
            st.info(f'Checkpoint comparison unavailable: {exc}')
        else:
            if not changes.empty:
                st.warning(f'{len(changes)} players have changed eligibility, roles, confidence or projected values. Reassess candidates before lock.')
                with st.expander('Changes since previous reviewed pool', expanded=True):
                    st.dataframe(changes.drop(columns='fanduel_id').round(3), hide_index=True)
            elif refresh:
                st.caption('No player-level decision changes detected in this refresh. Source freshness and coverage still require review.')
    st.session_state['slate_reviewed_checkpoint'] = (checkpoint_key, scored.copy(deep=True))
    solver_pool = optimizer_pool_report(scored, exclude_uncertain=exclude)
    selectable = int(solver_pool.solver_decision.eq('selectable').sum())
    agreement_files = {}
    if experiment:
        fields = ['fanduel_id', 'fanduel_name', 'team', 'game', 'projected_minutes', 'projected_fd_points',
                  'adjusted_minutes', 'adjusted_fd_points', *(field for field in scored if field.startswith('agreement_'))]
        agreement_review = scored[fields]
        agreement_files['nba_agreement_review.csv'] = agreement_review.to_csv(index=False).encode()
        if review_bytes is not None:
            agreement_files[AGREEMENT_REVIEW_UPLOAD] = review_bytes
        changed = scored.adjusted_fd_points.ne(scored.agreement_strict_fd_points) & scored.agreement_channel.ne('')
        st.caption(f'Experimental agreement changed {int(changed.sum())} projections compared with the strict review.')
        with st.expander('Compare experimental agreement with strict projections'):
            st.dataframe(agreement_review, hide_index=True)
            st.download_button('Download full agreement review', agreement_files['nba_agreement_review.csv'],
                               'nba_agreement_review.csv', 'text/csv', on_click='ignore')
    save_stage('NBA','eligibility','passed',{'nba_solver_pool.csv':solver_pool.to_csv(index=False).encode()},
               f'{selectable}/{len(solver_pool)} original rows selectable. Each other row has a reason.')
    save_stage('NBA','projection_review','partial' if missing else 'passed',
               {'nba_reviewed_scores.csv':scored.to_csv(index=False).encode(),
                'nba_reviewed_news.csv':audit.to_csv(index=False).encode(),
                'nba_review_settings.json':json.dumps({'max_overlap':overlap, 'exclude_low_confidence':exclude,
                        'include_questionable_scenario':include_questionable,
                        'requested_lineups': delivery_count,
                        **({'contest_format': 'single_game'} if single_game else {}),
                        **({'numerical_policy': 'agreement'} if experiment else {})}).encode(),
                **({'nba_frozen_research.json':frozen_bytes} if frozen_bytes else {}), **numerical_uploads,
                **agreement_files},
               f'{missing} eligible players have no positive usable forecast. DAILY and source decisions retained.')
    st.caption(f'{selectable}/{len(solver_pool)} contest rows selectable under the current settings.')
    needs_baseline = scored.loc[~scored.daily_baseline_usable]
    if not needs_baseline.empty:
        resolved = int(needs_baseline.fallback_projection_applied.sum())
        held = int(needs_baseline.fallback_reason.eq('Availability or eligibility hold').sum())
        unresolved = len(needs_baseline) - resolved - held
        st.caption(f'DAILY unavailable or unusable for {len(needs_baseline)} players · '
                   f'{resolved} with fallback forecasts · {unresolved} unresolved · {held} availability or eligibility holds')
        with st.expander('Review fallback projections by game'):
            summary = needs_baseline.assign(
                Decision=needs_baseline.fallback_method.where(needs_baseline.fallback_projection_applied,
                                                              needs_baseline.fallback_reason))
            st.dataframe(summary.groupby(['game', 'Decision']).size().rename('Players').reset_index(), hide_index=True)
            fields = ['fanduel_id', 'fanduel_name', 'team', 'game', 'projected_fd_points', 'adjusted_minutes',
                      'fallback_fd_points', 'fallback_method', 'fallback_reason', 'confidence', 'fallback_inputs_json']
            st.download_button('Download exact fallback evidence and unresolved IDs',
                               needs_baseline[fields].to_csv(index=False), 'nba_fallback_review.csv', 'text/csv',
                               on_click='ignore')
    with st.expander('See why players were excluded'):
        st.dataframe(solver_pool.loc[solver_pool.solver_decision.ne('selectable')], hide_index=True)
    if missing:
        st.warning(f'{missing} eligible players lack usable projections. Results are provisional until those players are reviewed.')
    st.caption(f'{len(historical)} players with recent minutes evidence · {starters} reviewed starter marks')
    usable = scored.loc[scored.eligible & scored.adjusted_fd_points.gt(0)]
    blends = int(usable.blend_status.eq('60/40 blend applied').sum())
    independent_count = int(usable.projection_source_count.ge(2).sum())
    st.caption(f'Independent point coverage (2+ fresh sources): {independent_count}/{len(usable)} usable players · 60/40 blend applied: {blends}/{len(usable)}')
    if not blends:
        st.warning('No verified 60/40 blends applied. See the reviewed pool for baseline and fallback decisions.')
    if slate < now.date():
        st.info('Historical slate: this session does not reconstruct the original pre-lock research. Use frozen archived projections for a true historical replay.')
    with st.expander('Exact contest coverage by research provider'):
        from nba_acquisition_receipt import acquisition_receipt
        from slate_research import public_coverage

        acquisition = acquisition_receipt(slate, checked_at, source_status, notes, projections)
        coverage_table = public_coverage(scored, notes, projections)
        if frozen_review is not None:
            coverage_table['Capture'] = 'Live research'
            restored_coverage = public_coverage(scored, [row for row in saved_notes if row.get('player')], saved_points)
            coverage_table = pd.concat([coverage_table, restored_coverage.assign(Capture='Recovered research')],
                                       ignore_index=True)
        from coverage_queue import coverage_by_game, coverage_queue, coverage_summary
        player_coverage = coverage_queue(scored, solver_pool=solver_pool)
        game_coverage = coverage_by_game(player_coverage)
        coverage_totals = coverage_summary(player_coverage)
        player_coverage_csv = player_coverage.to_csv(index=False).encode()
        game_coverage_csv = game_coverage.to_csv(index=False).encode()
        independent_full = bool(len(usable) and independent_count == int(scored.eligible.sum()))
        has_capture = any(row.get('numerical_capture') for rows in (notes, projections) for row in rows)
        freshness = observed_freshness(
            pool, slate, contest_bytes, scoring_as_of,
            public_slate_schedule(slate) if has_capture and slate == now.date() else [],
            notes, projections, audit, revision=st.session_state['nba_execution'][0]['model_version'],
            previous=execution_files.get(OBSERVED_FRESHNESS))
        shadow_artifacts = {}
        if freshness is not None:
            shadow_artifacts[OBSERVED_FRESHNESS] = json.dumps(freshness, sort_keys=True).encode()
            changes = [row['last_value_change'] for row in freshness['rows'] if 'last_value_change' in row]
            shadow_timed = sum(row['shadow_timing_support'] for row in changes)
            st.caption(f'Observed projection freshness (shadow) · {len(changes)} retained value changes · '
                       f'{shadow_timed} with bounded timing and no publication timestamp.')
            st.download_button('Download observed projection freshness', shadow_artifacts[OBSERVED_FRESHNESS],
                               OBSERVED_FRESHNESS, 'application/json', on_click='ignore')
        save_stage('NBA','independent_research','passed' if independent_full else 'partial',
                   {'nba_numeric_sources.csv':coverage_table.to_csv(index=False).encode(),
                    'nba_source_attempts.json':json.dumps(source_status).encode(),
                    'nba_source_acquisition.json':acquisition.encode(),
                    'nba_player_coverage_queue.csv':player_coverage_csv,
                    'nba_scoring_coverage_by_game.csv':game_coverage_csv,
                    'nba_player_coverage_summary.json':json.dumps(coverage_totals).encode(),
                    **shadow_artifacts},
                   f'{independent_count}/{int(scored.eligible.sum())} eligible players have two fresh matched families.')
        st.caption('Every original contest ID appears in the game totals. Solver columns are mutually exclusive. Point-source counts and applied blends or fallbacks are shown separately.')
        st.dataframe(game_coverage, hide_index=True)
        st.download_button('Download per-game scoring coverage', game_coverage_csv,
                           file_name=f'{slate}-{contest_id}-scoring-coverage.csv', mime='text/csv', on_click='ignore')
        st.caption('Returned rows can include other contests or unmatched names. Matched eligible players are unique contest IDs, before freshness, disagreement and scoring checks. Zero coverage is not evidence that a player is unavailable.')
        st.dataframe(coverage_table, hide_index=True)
        st.caption(f"{coverage_totals['eligible_independent_gap_or_unknown']} eligible players require independent-source review; {coverage_totals['eligible_missing_usable_forecast']} lack a usable projection.")
        review = player_coverage.review_priority.ne('covered') | player_coverage.solver_decision.ne('selectable')
        st.dataframe(player_coverage.loc[review, ['fanduel_name', 'team', 'game', 'review_priority', 'projection_method',
                                                'solver_decision', 'import_issue']], hide_index=True)
        st.download_button('Download full player research queue', player_coverage_csv,
                           file_name=f'{slate}-{contest_id}-player-research-queue.csv', mime='text/csv', on_click='ignore')
        st.download_button('Download source coverage', coverage_table.to_csv(index=False),
                           file_name=f'{slate}-{contest_id}-source-coverage.csv', mime='text/csv')
    with st.expander('Scoring coverage and blend exclusions'):
        st.dataframe(scored.groupby('blend_status', dropna=False).size().rename('Players').reset_index(), hide_index=True)
        st.caption('Two fresh agreeing independent point sources are required for a blend. Reviewed minutes/status adjustments take priority; a missing blend is not automatically a reason to change weights.')

    from nba_research_triage import attach_rate_context, disagreement_queue, team_opportunity_review, paired_source_coverage
    queue = disagreement_queue(scored)
    paired_players, paired_providers = paired_source_coverage(scored, now)
    with st.expander('Independent production-rate source coverage'):
        two_pairs = int(paired_players['Paired providers'].ge(2).sum())
        st.caption(f'{two_pairs}/{len(paired_players)} eligible players have two or more fresh same-provider points/minutes pairs. This is an upper bound; injury timing and rate agreement still require review.')
        st.dataframe(paired_providers, hide_index=True)
        if two_pairs < len(paired_players):
            st.dataframe(paired_players.loc[paired_players['Paired providers'].lt(2)].merge(scored[['fanduel_id','fanduel_name','team']], on='fanduel_id', validate='one_to_one').drop(columns='fanduel_id'), hide_index=True)
    from nba_matchup_context import matchup_context
    from nba_shadow_research import freeze_research_features
    from nba_research_acquisition import extended_history_safe
    history_now = datetime.now(ET)
    history_schedule = public_slate_schedule(slate) if slate == history_now.date() else []
    history_early = extended_history_safe(history_schedule, games, datetime.now(ET), slate)
    with st.expander('Historical research window'):
        st.caption('The longer window feeds both discrepancy review and frozen experimental evidence. Reviewed live scoring continues to use its established recent rotation inputs.')
        longer = st.checkbox('Load a longer rotation window', value=history_early,
                             key=f'rotation_window_{contest_id}_{slate}')
        recover_roles = st.checkbox('Cross-check missing historical starter and bench roles', value=True,
                                    key=f'role_window_{contest_id}_{slate}')
        st.caption('New optional historical requests are limited to verified schedules with at least 90 minutes before the first contest tip. This buffer does not guarantee retrieval duration. Earlier same-contest history can be retained near lock.')
    rotation_rows, coverage = rotations, rotation_status
    long_snapshot = st.session_state.get('slate_long_rotation_snapshot')
    retained_long = long_snapshot is not None and long_snapshot[0] == research_scope
    used_longer = False
    if longer:
        if retained_long:
            rotation_rows, coverage = long_snapshot[1:3]
            used_longer = True
        if history_early and (refresh or not retained_long):
            try:
                with st.spinner('Checking up to ten recent team games…'):
                    extended_rows, extended_coverage = extended_rotations(slate, games)
                if extended_rows:
                    rotation_rows, coverage = extended_rows, extended_coverage
                    used_longer = True
                else:
                    st.info('No longer-window observations returned; retaining available earlier history.')
            except (OSError, ValueError, KeyError, TypeError) as exc:
                st.warning(f'Extended history unavailable: {exc}. Retaining available earlier history.')
        elif not history_early:
            st.caption('Using retained longer history; no new optional request near lock.' if retained_long
                       else 'Longer history deferred: schedule or time buffer not verified.')
    # Recheck the clock after extended retrieval. Optional role requests must
    # not start solely because there was time before the previous batch.
    role_early = extended_history_safe(history_schedule, games, datetime.now(ET), slate)
    if recover_roles and rotation_rows and role_early:
        try:
            with st.spinner('Cross-checking historical starting roles…'):
                rotation_rows, role_coverage = public_historical_roles(rotation_rows, slate, used_longer)
            st.caption(f'Historical starter/bench coverage: {role_coverage["known"]}/{role_coverage["total"]} played box observations. '
                       f'{role_coverage["attempted_games"]}/{role_coverage["pending_games"]} games with missing role flags checked.')
        except (OSError, ValueError, KeyError, TypeError) as exc:
            st.warning(f'Historical role recovery unavailable: {exc}. Unverified roles remain unknown.')
    elif recover_roles and not role_early:
        st.caption('New optional historical role requests deferred; retained role evidence is unchanged.')
    if used_longer:
        st.session_state['slate_long_rotation_snapshot'] = (research_scope, rotation_rows, coverage)
    recent_rates, recent_absences = opportunity_evidence(scored, rotation_rows, slate)
    review_now = datetime.now(ET)
    team_review = team_opportunity_review(scored, audit, review_now)
    save_stage('NBA','roles_and_allocation','partial',
               {'nba_team_opportunity.csv':team_review.to_csv(index=False).encode() or b'\n'},
               f'{len(team_review)} teammate opportunities reviewed. Coherent team redistribution remains experimental.')
    if not team_review.empty:
        st.warning(f'{len(team_review)} eligible players on teams with reviewed OUT or role-change confirmations. Recheck teammate opportunities before lock.')
        with st.expander('Team opportunity refresh review', expanded=True):
            st.caption('Source timestamps after confirmation do not prove that the provider incorporated the news. These are research checks only; no automatic point or minutes changes.')
            st.dataframe(team_review.drop(columns='fanduel_id'), hide_index=True)
            st.download_button('Download team opportunity review', team_review.to_csv(index=False),
                               file_name=f'{slate}-team-opportunity-review.csv', mime='text/csv')
    from nba_research_triage import full_pool_rate_review
    rate_review = pd.DataFrame()
    try:
        rate_review=full_pool_rate_review(scored,recent_rates,review_now,team_review=team_review)
        with st.expander('Full-pool production-rate review'):
            st.caption('Independent paired FD/minute and observed role history, held at reviewed minutes. Differences are research sensitivities, not automatic score adjustments; later observation does not prove news incorporation.')
            if not rate_review.empty:
                st.caption(f"{len(rate_review)} eligible players · {(rate_review['Paired rate families']>0).sum()} with fresh usable pairs · {rate_review['Observed FD/min'].notna().sum()} with supported historical rates")
                st.dataframe(rate_review.drop(columns='fanduel_id').round(3),hide_index=True)
                st.download_button('Download full-pool production-rate review',rate_review.to_csv(index=False),
                                   file_name=f'{slate}-{contest_id}-rate-review.csv',mime='text/csv')
    except (ValueError,TypeError,KeyError,AttributeError) as exc:
        st.warning(f'Production-rate review unavailable: {exc}')
    matchup = matchup_context(scored, rotation_rows, slate)
    # Retain the same historical evidence in manual exports and archive packets.
    reviewed_export = freeze_research_features(scored, recent_rates, recent_absences, matchup)
    from nba_window_shadow import attach_window_inputs
    reviewed_export = attach_window_inputs(reviewed_export, rotation_rows, slate)
    from nba_participation_capture import attach_participation_inputs
    reviewed_export = attach_participation_inputs(reviewed_export, rotation_rows, slate)
    from nba_pooled_history_shadow import attach_pooled_history
    reviewed_export = attach_pooled_history(reviewed_export, rotation_rows, slate)
    from nba_history_readiness import history_readiness
    readiness = history_readiness(reviewed_export, slate)
    reviewed_export = reviewed_export.merge(readiness, on='fanduel_id', how='left', validate='one_to_one')
    attached = int(readiness.history_eight_attached.sum())
    usable_windows = int(readiness.history_eight_usable.sum())
    recent_windows = int(readiness.history_eight_recent_usable.sum())
    pooled_windows = int(readiness.history_pooled_usable.sum())
    participation_windows = int((reviewed_export.eligible &
                                 reviewed_export.shadow_participation_history.ne('[]')).sum())
    st.caption(f'{len(readiness)} eligible players · Eight-game history: {attached} attached, '
               f'{usable_windows} usable, {recent_windows} also within seven days · '
               f'{pooled_windows} usable four-game pooled component forecasts · '
               f'{participation_windows} with six complete participation boxes. '
               'Research only; current scoring unchanged. Final pre-tip capture checks still apply.')
    if not queue.empty:
        queue = attach_rate_context(queue, recent_rates)
        if not matchup.empty:
            queue = queue.merge(matchup, on='fanduel_id', how='left', validate='one_to_one')
    with st.expander(f'Full-pool disagreement review ({len(queue)} eligible players)'):
        st.caption('Research priority only: large point/minute discrepancies and missing projections are surfaced without changing scores. Agreement against DAILY is distinct from conflict between independent providers. Time and rate effects use only same-provider paired points/minutes, and may cover fewer sources than the overall point consensus. Historical production is minutes-weighted over complete recent official box scores; sample size is shown. This is descriptive evidence, not a matchup or usage-adjusted forecast.')
        if queue.empty:
            st.info('No flagged discrepancies in available evidence; this does not certify complete source coverage.')
        else:
            st.dataframe(queue.drop(columns='research_priority'), hide_index=True)
            st.download_button('Download disagreement review CSV', queue.to_csv(index=False),
                               file_name=f'{slate}-research-disagreements.csv', mime='text/csv')
            if not matchup.empty:
                st.caption('Pace uses estimated possessions from complete final team box scores, normalized to 48 minutes. Defensive rating is opponent points per 100 estimated possessions; recent team samples are descriptive, not matchup-adjusted player projections.')
            if not recent_rates.empty:
                role_fields = ['fanduel_id', 'Player', 'Minutes as starter', 'Minutes off bench',
                               'FD/min as starter', 'FD/min off bench', 'Starter complete FD games',
                               'Bench complete FD games', 'Starter complete FD minutes',
                               'Bench complete FD minutes', 'Starter/bench FD rate evidence',
                               'Opportunities/min as starter', 'Opportunities/min off bench',
                               'Starter/bench opportunity evidence']
                role_review = recent_rates.loc[recent_rates.fanduel_id.isin(queue.fanduel_id), role_fields]
                if not role_review.empty:
                    st.caption('Observed starter and bench splits for flagged players. Neither role is inferred from missing starter status.')
                    st.dataframe(role_review.drop(columns='fanduel_id'), hide_index=True)
            if not recent_absences.empty:
                absence_review = recent_absences.loc[recent_absences.fanduel_id.isin(queue.fanduel_id)]
                if not absence_review.empty:
                    st.caption('Observed splits for flagged players with currently OUT teammates. Comparisons are not causal; overlapping absences must not be added together.')
                    st.dataframe(absence_review.drop(columns=['fanduel_id', 'Box-score sources']), hide_index=True)
                    st.download_button('Download flagged-player absence evidence', absence_review.to_csv(index=False),
                                       file_name=f'{slate}-disagreement-absence-evidence.csv', mime='text/csv')


    archived_ownership = None
    archived_matchwiz = None
    archived_market_events = ()
    reference_status = {}
    reference_boards = {}
    reference_queue = pd.DataFrame()
    reference_observed_at = checked_at
    if slate == now.date():
        with st.expander('Check all public projection reference boards'):
            st.caption('One refresh checks LineupExperts, FantasySportsEdge, Fantasy Team Advisors, MatchWiz, KeelStats and Edgehalla together. Reference estimates are not extra independent scoring votes.')
            now = datetime.now(ET)
            saved_reference = st.session_state.get('slate_reference_snapshot')
            if saved_reference is not None and saved_reference[0] == reference_key:
                # Legacy session snapshots have no recorded observation time.
                # Do not silently certify them as freshly retrieved.
                if len(saved_reference) >= 3:
                    reference_observed_at = saved_reference[2]
                    reference_boards, reference_status = saved_reference[1]
                else:
                    reference_status = {name: 'Legacy snapshot lacks observation timestamp; recheck board' for name in saved_reference[1][1]}
                reference_status = dict(reference_status)
                for name, result in reference_boards.items():
                    rows, stamp = result[:2]
                    if name == 'LineupExperts':
                        reference = pd.DataFrame(match_public(scored, rows))
                        if not reference.empty:
                            reference = reference.drop_duplicates('fanduel_id', keep=False)
                            compared = scored.loc[scored.eligible, ['fanduel_id','fanduel_name','projected_fd_points','adjusted_fd_points']].merge(
                                reference[['fanduel_id','reference_fd']], on='fanduel_id', validate='one_to_one')
                            compared['Reference minus model'] = (compared.reference_fd - compared.adjusted_fd_points).round(2)
                            st.dataframe(compared.drop(columns='fanduel_id'), hide_index=True)
                            matched_count = len(compared)
                        else:
                            matched_count = 0
                        reference_status[name] += f'; {matched_count} eligible matches; publication time unverified'
                    elif name in ('MatchWiz', 'KeelStats', 'Edgehalla'):
                        from slate_research import compare_keelstats
                        compared = compare_keelstats(scored, rows)
                        if name == 'MatchWiz':
                            archived_matchwiz = rows
                            caveat = 'Publication time unverified; partial stats and projected roles only.'
                        elif name == 'Edgehalla':
                            caveat = ('Minutes and FanDuel points assume the player plays. Points are calculated '
                                      'from projected box stats. Minutes and rate effects explain the gap '
                                      'from model points. Publication time is unverified.')
                        else:
                            caveat = 'Returning-player impact omitted from redistribution; historical L10 and starts are not projections.'
                        st.caption(f'{name}: {caveat}')
                        reference_status[name] += f'; {len(compared)} eligible matches'
                        if name in ('MatchWiz', 'Edgehalla'):
                            reference_status[name] += '; publication time unverified'
                        if not compared.empty:
                            st.dataframe(compared.drop(columns='fanduel_id'), hide_index=True)
                            st.download_button(f'Download {name} comparison', compared.to_csv(index=False),
                                               file_name=f'{slate}-{contest_id}-{name.lower()}.csv', mime='text/csv',
                                               key=f'all_refs_{name}_download')
                    else:
                        matched = render_reference_board(scored, rows, stamp, name,
                                                         'Reference only; independent provenance not verified.', key_prefix='all_refs_')
                        reference_status[name] += f'; {len(matched)} eligible matches'
                for name, status in reference_status.items():
                    st.write(f'**{name}** · {status}')
                from slate_research import reference_review_queue
                reference_queue = reference_review_queue(scored, reference_boards, now)
                st.caption('Research priorities: missing projections first, then large points or minutes discrepancies. Provider rows are not independent votes; undated estimates require verification.')
                if reference_queue.empty:
                    st.info('No actionable reference discrepancies found in the available boards. This does not establish complete coverage.')
                else:
                    st.write(f'{reference_queue.fanduel_id.nunique()} eligible players flagged for further research.')
                    st.dataframe(reference_queue.drop(columns='fanduel_id'), hide_index=True)
                    st.download_button('Download reference research priorities', reference_queue.to_csv(index=False),
                                       file_name=f'{slate}-{contest_id}-reference-review.csv', mime='text/csv',
                                       key='slate_reference_review_download')
    # Save the combined review before entering the optimization section.
    # Its inputs are already reviewed and no numerical scoring policy is changed.
    from nba_daily_research_review import daily_review
    try:
        unified_review, unified_summary = daily_review(player_coverage, paired_players, rate_review,
                                                       readiness, team_review, queue, reference_queue)
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        st.warning(f'Combined research review unavailable: {exc}')
        unified_evidence = {'nba_daily_review_status.json':json.dumps({'status':'unavailable','reason':str(exc)}).encode()}
    else:
        unified_evidence = {'nba_daily_player_review.csv':unified_review.to_csv(index=False).encode(),
                            'nba_daily_review_summary.json':json.dumps(unified_summary,sort_keys=True).encode()}
        with st.expander('Daily research priorities for the full eligible pool', expanded=True):
            st.caption(f"{unified_summary['players_needing_review']}/{unified_summary['eligible_players']} eligible players have outstanding research checks. No scoring or eligibility changes are made here.")
            st.dataframe(unified_review.loc[unified_review.gap_count.gt(0),
                         ['fanduel_name','team','salary','adjusted_fd_points','review_reasons']], hide_index=True)
            st.download_button('Download complete daily research priorities',unified_evidence['nba_daily_player_review.csv'],
                               file_name=f'{slate}-{contest_id}-daily-research.csv',mime='text/csv')
    from research_source_registry import research_checklist
    checklist = research_checklist('NBA', [*source_status, *reference_status.items()])
    from nba_reference_archive import freeze_reference_boards
    frozen_references, early_reference_coverage = freeze_reference_boards(
        scored, reference_boards, reference_status, slate, reference_observed_at)
    historical_evidence = {
        'nba_rotation_history.json':pd.DataFrame(rotation_rows).to_json(orient='records').encode(),
        'nba_production_context.json':pd.DataFrame(recent_rates).to_json(orient='records').encode(),
        'nba_rate_review.csv':rate_review.to_csv(index=False).encode(),
        'nba_history_readiness.csv':readiness.to_csv(index=False).encode(),
        'nba_paired_players.csv':paired_players.to_csv(index=False).encode(),
        'nba_paired_providers.csv':paired_providers.to_csv(index=False).encode(),
        'nba_disagreement_review.csv':queue.to_csv(index=False).encode(),
        'nba_reference_review.csv':reference_queue.to_csv(index=False).encode(),
        'nba_reference_forecasts.csv':frozen_references[['fanduel_id','replay_reference_forecasts_json',
                                                       'replay_reference_coverage_json']].to_csv(index=False).encode(),
        'nba_reference_coverage.csv':early_reference_coverage.to_csv(index=False).encode(),
        'nba_research_checklist.csv':checklist.to_csv(index=False).encode(),
        **unified_evidence}
    save_stage('NBA','historical_research','partial',historical_evidence,
               f'{len(historical)} matched rotation contexts; full-pool research review saved before optimization. Unverified gaps remain visible.')
    with st.expander('Complete saved NBA research checklist'):
        st.caption('This is the full saved research stack, not just accepted numerical estimates. A reference or manual source is not marked verified merely because it is listed.')
        st.dataframe(checklist, hide_index=True)
    with st.expander('Sources and checks'):
        st.caption(f'Research checked {checked_at:%b %d, %I:%M %p ET}. Statuses and starters only count when sourced.')
        for name, status in source_status:
            st.write(f'**{name}** · {status}')
        st.caption('With two agreeing independent sources, the projection uses 60% DAILY and 40% independent estimates weighted by recency. Confirmed status and verified minutes adjustments take priority.')
        if extra:
            st.write(f'{extra} DAILY rows are outside the exact match to this contest or need identity review.')
        st.markdown('**Reviewed research references** · '
                    '[LineupExperts](https://www.lineupexperts.com/basketball/projections?flt_pos=Utility&flt_proj_time_period=Today) · '
                    '[NBA House](https://nbahouse.net/lab) · '
                    '[WalterPicks](https://www.walterpicks.com/)')
        if slate == now.date() and st.button('Compare with free LineupExperts projections'):
            try:
                reference = pd.DataFrame(match_public(pool, public_lineupexperts_reference(slate, now.date())))
                if reference.empty:
                    st.info('No unambiguous team and matchup matches in the current LineupExperts view.')
                else:
                    reference = reference.drop_duplicates('fanduel_id', keep=False)
                    compared = scored[['fanduel_id', 'fanduel_name', 'projected_fd_points']].merge(
                        reference[['fanduel_id', 'reference_fd']], on='fanduel_id', validate='one_to_one')
                    compared['Difference'] = (compared.reference_fd - compared.projected_fd_points).round(2)
                    st.caption('FanDuel points calculated from public projected stats. The source does not publish a verified update time. Reference only.')
                    st.dataframe(compared.drop(columns='fanduel_id').rename(columns={
                        'fanduel_name': 'Player', 'projected_fd_points': 'DAILY FD', 'reference_fd': 'LineupExperts FD',
                    }), hide_index=True)
            except (OSError, ValueError, KeyError, TypeError):
                st.info('The free LineupExperts comparison is currently unavailable.')
        st.caption('Use optional reviewed inputs for LineupExperts, FantasyProjections, Linemate and WalterPicks when a dated feed is unavailable.')
        st.markdown('[DraftEdge NBA projection board](https://draftedge.com/nba/nba-daily-projections/)')
        if slate == now.date():
            st.markdown(f'[Fantasy Team Advisors FanDuel board]({FTA_NBA_BOARD})')
            if st.button('Check FantasySportsEdge'):
                try:
                    rows, stamp = fantasysportsedge_reference(slate, now)
                    render_reference_board(scored, rows, stamp, 'FantasySportsEdge',
                                           'FanDuel main-slate estimates. Upstream source overlap is unverified.')
                except (OSError, TypeError, ValueError, KeyError):
                    st.info('FantasySportsEdge comparison is unavailable for this slate.')
            if st.checkbox('Include Fantasy Team Advisors estimates in the slate save', key=f'fta_{slate}_{contest_id}'):
                try:
                    rows, stamp, label, total = public_fta_reference(slate, checked_at, tuple(sorted(set(pool.game))))
                    matched = render_reference_board(scored, rows, stamp, 'Fantasy Team Advisors',
                                                     f'{label} public preview covers {len(rows)} of {total} source players. Ownership and ceilings are provider estimates.')
                    if not matched.empty and matched.reference_ownership.notna().any():
                        archived_ownership = (matched, stamp, FTA_NBA_BOARD, label)
                except (OSError, TypeError, ValueError, KeyError):
                    st.info('No current Fantasy Team Advisors FanDuel preview matched every game in this contest.')
        market_file = st.file_uploader('Optional NBA market snapshot (Odds API JSON)', type='json', key='nba_market')
        saved_market = st.session_state['nba_execution'][1].get('nba_market_context.json')
        if market_file is not None or (saved_market and saved_market != b'[]'):
            try:
                if market_file is not None and market_file.size > 1024 * 1024:
                    raise ValueError('Market snapshot exceeds 1 MiB.')
                events = json.loads(market_file.getvalue() if market_file is not None else saved_market)
                if isinstance(events, dict):
                    events = events.get('data', [events])
                    if isinstance(events, dict):
                        events = [events]
                if not isinstance(events, list) or any(not isinstance(event, dict) for event in events):
                    raise ValueError('Expected a list of market events.')
                market = game_market_evidence(events, slate, now, set(pool.game))
                player_markets = player_market_evidence(events, slate, now, pool)
                market_raw = json.dumps(events,allow_nan=False).encode()
            except (ValueError, TypeError, KeyError, AttributeError):
                st.warning('Use a valid Odds API snapshot with decimal odds.')
            else:
                if market.empty:
                    st.info('No fresh, pre-tip totals and spreads matched the contest games.')
                else:
                    st.caption('Market-implied team totals are research estimates. Fair over probability uses matched decimal prices at the displayed total. Markets are shown for comparison.')
                    st.dataframe(market, hide_index=True)
                if not market.empty or not player_markets.empty:
                    archived_market_events = events
                    save_stage('NBA','game_environment','partial',
                               {'nba_market_context.json':market_raw},
                               'Matched pre-tip market evidence captured; advisory only.')
                if not player_markets.empty:
                    st.caption('Compare each DAILY stat forecast with its sportsbook threshold. A positive gap means '
                               'DAILY is above the line. Market thresholds and fair over probabilities are research '
                               'references. Gaps are blank when DAILY has no matching stat.')
                    st.dataframe(player_markets.drop(columns='fanduel_id'), hide_index=True)
                    st.download_button('Download matched player props', player_markets.to_csv(index=False),
                                       'nba_player_props.csv', mime='text/csv')
        if len(audit):
            st.dataframe(audit[['fanduel_id', 'source', 'observed_at', 'status', 'starter', 'role', 'review']],
                         hide_index=True)
    with st.expander('Rotation and injury opportunity evidence'):
        rotation_summary, absence_splits = recent_rates, recent_absences
        st.caption(coverage)
        if rotation_summary.empty:
            st.info('No verified prior box scores matched this player pool.')
        else:
            st.dataframe(rotation_summary.drop(columns=['fanduel_id', 'Box-score sources']), hide_index=True)
        if not absence_splits.empty:
            st.caption('These comparisons use explicit box-score absences for teammates currently unavailable. Role-matched columns compare only known starter/bench roles; isolated columns also require other currently unavailable teammates to have played. Small samples are shrunk toward zero; no overlap means unknown, not zero effect. These descriptive comparisons do not change projections.')
            st.dataframe(absence_splits.drop(columns=['fanduel_id', 'Box-score sources']), hide_index=True)
            st.download_button('Download rotation evidence', absence_splits.to_csv(index=False),
                               'rotation_absences.csv', mime='text/csv')
    issue_count = int(scored.import_issue.ne('').sum())
    with st.expander(f'Full player pool · {len(scored)} players · {issue_count} import flags'):
        display = scored[['fanduel_name', 'adjusted_fd_points', 'research_attention', 'team', 'salary',
                          'roster_eligibility', 'injury_flag',
                          'prelock_status', 'prelock_starter', 'prelock_role', 'projected_minutes', 'recent_mpg', 'independent_minutes',
                          'adjusted_minutes', 'projected_fd_points', 'independent_fd_points',
                          'blended_fd_points', 'fallback_fd_points', 'fallback_reason', 'projection_source_estimates',
                          'projection_source_count', 'projection_method', 'blend_status',
                          'minutes_method', 'import_issue', 'identity_match']]
        st.dataframe(display.rename(columns={
            'fanduel_name':'Player', 'projected_fd_points':'DAILY FD', 'adjusted_fd_points':'Adjusted FD',
            'independent_fd_points':'Independent FD', 'blended_fd_points':'Weighted blend FD', 'recent_mpg':'Recent minutes',
            'prelock_status':'Official status', 'prelock_starter':'Starter',
        }), hide_index=True)
        st.caption('Manual export includes historical rate, role and matchup evidence. It is not a certified pre-tip archive receipt.')
        st.download_button('Download reviewed pool', reviewed_export.to_csv(index=False), 'reviewed_pool.csv', mime='text/csv')

    st.header('3. Challenge and optimize')
    objective = 'adjusted_fd_points'
    ceiling_delivery = None
    if 'ceiling_fd_points' in scored:
        covered = solver_pool.solver_decision.eq('selectable')
        ceilings = scored.loc[covered, 'ceiling_fd_points']
        if covered.any() and (ceilings.ge(scored.loc[covered, 'adjusted_fd_points']) & ceilings.lt(float('inf'))).all():
            if st.checkbox('Prioritize researched GPP upside', value=True, key='slate_gpp'):
                settings = POLICY['NBA']
                scored['gpp_objective'] = (settings['mean_points_weight'] * scored.adjusted_fd_points
                                           + settings['reviewed_ceiling_weight'] * scored.ceiling_fd_points)
                objective = 'gpp_objective'
        else:
            from nba_delivery_ceilings import fringe_review, snapshot_key

            st.warning('Strict GPP ceiling coverage is incomplete. Mean-only delivery uses the full selectable pool.')
            scope_key = snapshot_key(scored, checkpoint_key)
            selectable_ids = set(solver_pool.loc[solver_pool.solver_decision.eq('selectable'), 'fanduel_id'])
            with st.expander('Review missing ceilings for minimum-salary players'):
                st.caption('Add a review note only after checking the player has no positive role or conflicting independent evidence. The review belongs to this exact scored snapshot.')
                fringe_file = st.file_uploader('Snapshot-bound fringe reviews CSV', type='csv', key='nba_fringe_' + manual_suffix)
                try:
                    reviews = read_optional(fringe_file, {'fanduel_id', 'snapshot_sha256', 'review_note'}, id_column='fanduel_id')
                    ceiling_delivery = fringe_review(scored, selectable_ids, scope_key, reviews)
                    malformed = ceiling.ceiling_fd_points.astype('string').fillna('').str.strip().ne('') & numeric.isna()
                    if set(ceiling.loc[malformed, 'fanduel_id']) & set(ceiling_delivery['held_ids']):
                        ceiling_delivery = fringe_review(scored, selectable_ids, scope_key)
                except (ValueError, TypeError, AttributeError) as exc:
                    st.warning(f'Fringe reviews could not be used. {exc}')
                    ceiling_delivery = fringe_review(scored, selectable_ids, scope_key)
                review_table = pd.DataFrame(ceiling_delivery['review_rows'])
                if not review_table.empty:
                    st.dataframe(review_table, hide_index=True)
                    st.download_button('Download fringe review template', review_table.to_csv(index=False),
                                       'nba_fringe_review.csv', 'text/csv', on_click='ignore')
                if ceiling_delivery['held_ids'] and st.checkbox('Use 75/25 delivery with these reviewed fringe holds',
                                                               key='nba_fringe_weighted_' + scope_key):
                    scored = scored.assign(ceiling_delivery_hold=scored.fanduel_id.isin(ceiling_delivery['held_ids']))
                    settings = POLICY['NBA']
                    scored['gpp_objective'] = (settings['mean_points_weight'] * scored.adjusted_fd_points
                                               + settings['reviewed_ceiling_weight'] * scored.ceiling_fd_points)
                    objective = 'gpp_objective'
                    st.caption(f"{len(ceiling_delivery['held_ids'])} exact-snapshot holds apply to weighted delivery.")
                ceiling_delivery['mode'] = 'weighted_fringe_holds' if objective == 'gpp_objective' else 'mean_only'
    if objective == 'adjusted_fd_points':
        st.caption('Ranks by adjusted FanDuel points. Review ceiling, correlation and ownership as GPP inputs become available.')
    else:
        st.caption('Ranks by 75% adjusted points and 25% reviewed ceiling. This score does not estimate ownership or correlation.')
    # Research can take time: calculate lock state from a fresh clock.
    now = datetime.now(ET)
    started = set()
    research_replay = slate < now.date()
    schedule = []
    complete = False
    if slate == now.date():
        schedule = public_slate_schedule(slate)
        started, complete = started_contest_games(schedule, pool.game, now)
        if started:
            st.warning(f'{len(started)} contest games have reached tip. Fresh lineup generation is closed.')
            if not complete:
                st.info('Late swap requires verified NBA tip times for every contest game.')
        elif not complete:
            st.info('NBA tip times could not be verified for every contest game. Confirm the contest lock in FanDuel.')
    direct_artifacts = ('nba_direct_swap_options.csv', 'nba_direct_swap_receipt.json')
    swap_artifacts = ('nba_entered_swap.csv', 'nba_swap_actions.json', 'nba_late_swap_objective.json')
    swap_archives = ('nba_saved_direct_swap_review.json', 'nba_saved_late_swap_review.json')
    save_stage('NBA','lock_and_swaps','partial',
               {'nba_game_locks.json':json.dumps(dict(schedule=schedule, started=sorted(started),
                                                     verified_league_schedule=complete)).encode()},
               'League tip times recorded when available. Operator contest lock and entered slots require review.',
               retain=('nba_contingencies.json', *swap_artifacts, *direct_artifacts))
    tips = []
    if complete:
        scoped = set(pool.game.map(matchup_key))
        tips = [str(entry.get('gameTimeUtc')) for entry in schedule
                if matchup_key('@'.join(team_code((entry.get(side) or {}).get('teamTricode',''))
                                        for side in ('awayTeam','homeTeam'))) in scoped]
        if tips:
            with st.expander('Deadlines relative to the first league tip'):
                table = deadlines(min(tips, key=pd.Timestamp))
                st.dataframe([{'Review':k.replace('_',' '),'ET':pd.Timestamp(v).tz_convert(ET).strftime('%I:%M %p')}
                              for k,v in table.items()],hide_index=True)
    starter_receipt = audit_starters(scored, starter_notes, schedule, slate=slate, checked_at=now,
                                     freshness_minutes=POLICY['NBA']['starter_capture_max_age_minutes'])
    teams = starter_receipt['teams']
    confirmed = starter_receipt['confirmed_teams']
    save_stage('NBA','final_availability','partial',
               {'nba_availability.csv':scored[['fanduel_id','team','game','prelock_status','prelock_starter']].to_csv(index=False).encode(),
                'nba_starter_coverage.json':json.dumps(starter_receipt, sort_keys=True).encode(),
                **({injury_artifact: json.dumps(injury_watch_receipt, sort_keys=True).encode()}
                   if injury_watch_receipt is not None else {})},
               f'{confirmed}/{len(teams)} teams with a current, fully matched provider-confirmed five. Final availability and entry still require verification.',
               retain=(news_artifact('NBA'), injury_artifact))
    ledger, artifacts = st.session_state['nba_execution']
    previous_archive = artifacts.get(STARTER_ARCHIVE)
    saved_starters = preserve_pretip_starters(starter_receipt, previous_archive)
    if saved_starters['teams']:
        previous_stage = ledger['stages'].get('preservation', {})
        save_stage('NBA', 'preservation', previous_stage.get('status','partial'),
                   {STARTER_ARCHIVE:json.dumps(saved_starters, sort_keys=True).encode()},
                   previous_stage.get('detail', 'Dated pre-tip starter evidence saved. Full checkpoint assembly is pending.'),
                   retain=('nba_reviewed_evidence.csv', *swap_archives))
    if slate == now.date():
        with st.expander('Current confirmed-starter coverage'):
            st.caption(f'{confirmed}/{len(teams)} contest teams with five confirmed starters matched to the pool.')
            coverage = pd.DataFrame(teams)[['team', 'game', 'tip', 'source_type', 'retrieved_at', 'reasons']]
            origins = {'provider_reported_confirmed': 'Provider reported', 'nba_live_box': 'NBA league box'}
            st.dataframe(coverage.assign(source_type=coverage.source_type.map(origins)), hide_index=True)
            if saved_starters['teams']:
                st.caption(f"Saved pre-tip confirmations for {len(saved_starters['teams'])} teams. Earlier evidence stays available after tip.")
    minutes_shadow = None
    if complete and not started:
        from nba_research_triage import large_minutes_disagreement_shadow
        minutes_shadow = large_minutes_disagreement_shadow(scored, now)
        if not minutes_shadow.empty:
            with st.expander('Large minutes disagreements with corroborating evidence'):
                st.caption('Experimental comparison of time-only and combined time and scoring-rate forecasts.')
                st.dataframe(minutes_shadow.merge(scored[['fanduel_id', 'fanduel_name', 'team']], on='fanduel_id',
                                                 validate='one_to_one').round(2), hide_index=True)
    if research_replay:
        st.caption('Historical replay. Generated lineups are for research.')
    if not started:
        render_challenger(scored, exclude_uncertain=exclude)
    signature = sha256(f'{slate}:{overlap}:{exclude}:{objective}:'.encode() + scored.to_csv(index=False).encode()).hexdigest()
    if single_game or delivery_count != POLICY['NBA']['lineup_count']:
        signature = sha256(f'{signature}:{delivery_count}'.encode()).hexdigest()
    prepared_key = (str(contest_id), str(slate), sha256(contest_bytes).hexdigest(), sha256(daily_bytes).hexdigest())
    from nba_checkpoint_changes import candidate_fingerprint, can_reuse_candidates
    try:
        candidate_key = candidate_fingerprint(scored, prepared_key,
                                              overlap, exclude, objective, number=delivery_count)
    except ValueError:
        candidate_key = signature
    if experiment:
        candidate_key = sha256(f'{candidate_key}:numerical-agreement-v1'.encode()).hexdigest()
    near_first_tip = bool(tips) and min(map(pd.Timestamp, tips)) - now <= timedelta(
        minutes=POLICY['minutes_before_first_lock']['late_news_only'])
    solve_settings = dict(requested_lineups=delivery_count, max_overlap=overlap, exclude_low_confidence=exclude,
                          objective=objective, numerical_policy='agreement' if experiment else 'strict')

    def archive_swap_review(name, checked_at, evidence):
        ledger = st.session_state['nba_execution'][0]
        preservation = ledger['stages'].get('preservation', {})
        receipt = {
            'version': 1, 'status': 'reviewed_alternative', 'reviewed_at': checked_at.isoformat(),
            'contest_id': ledger['contest_id'], 'slate_date': ledger['slate_date'],
            'model_version': ledger['model_version'], 'review_signature': signature,
            'started_games': sorted(started),
            'input_sha256': ledger['stages']['import']['evidence'],
            'files': {filename: raw.decode('utf-8') for filename, raw in evidence.items()},
        }
        save_stage('NBA', 'preservation', preservation.get('status', 'partial'),
                   {name: json.dumps(receipt, sort_keys=True).encode()},
                   preservation.get('detail', 'Earlier lineup review saved for audit.'),
                   retain=tuple(preservation.get('evidence', ())))

    if complete and (started or near_first_tip) and len(started) < pool.game.map(matchup_key).nunique():
        with st.expander('Find a late swap'):
            locked_ids = set(scored.loc[scored.game.map(matchup_key).isin(started), 'fanduel_id'])
            st.caption('Match the players and slots in your FanDuel entry. Verify locks in FanDuel before applying a swap.')
            method = st.radio('How to enter your lineup', ['Select players', 'Upload CSV'], key='slate_swap_entry_method')
            roster = None
            if method == 'Upload CSV':
                st.caption('Include slot and fanduel_id columns. Keep the UTIL rows in entry order.')
                entered = st.file_uploader('Entered lineup CSV', type='csv', key='slate_late_swap')
                try:
                    roster = read_optional(entered, {'slot', 'fanduel_id'}, id_column='fanduel_id')
                except ValueError as exc:
                    st.error(str(exc))
            else:
                sorted_pool = scored.sort_values(['fanduel_name', 'fanduel_id'], kind='stable')
                eligibility = sorted_pool.roster_eligibility.map(allowed_slots)
                choices = []
                for index, (slot, label) in enumerate(zip(slots, labels, strict=True)):
                    players = sorted_pool.loc[eligibility.map(lambda positions: slot in positions)]
                    display_labels = {
                        row['fanduel_id']: f"{row['fanduel_name']} · {row['team']} · ${slot_salary(row, slot):,} · {row['fanduel_id']}"
                        + (' · Locked' if row['fanduel_id'] in locked_ids else '')
                        for row in players.to_dict('records')
                    }
                    choices.append(st.selectbox(label, players.fanduel_id.tolist(), index=None, format_func=display_labels.__getitem__,
                                                key=f'slate_swap_{contest_id}_{slate}_{index}'))
                if all(choices):
                    roster = pd.DataFrame({'slot': slots, 'fanduel_id': choices})
            if roster is not None:
                roster_hash = sha256(roster[['slot', 'fanduel_id']].to_csv(index=False).encode()).hexdigest()
                peer_upload = st.file_uploader('Other submitted model entries CSV', type='csv', key='nba_swap_peer_entries')
                st.caption('For portfolio overlap checks, include entry, slot and fanduel_id for each other submitted model entry.')
                peers = ()
                peer_rows = []
                peer_ok = True
                if peer_upload is None:
                    saved_peers = _saved_swap_peers(st.session_state['nba_execution'], swap_archives, now)
                    if saved_peers:
                        choice = st.radio('Confirm recovered peer entries', (
                            'Check my current FanDuel entries', 'Use saved peers I have rechecked',
                            'I have no other current model entries'), key='nba_saved_peer_choice_' + roster_hash)
                        if choice == 'Use saved peers I have rechecked':
                            peer_upload = SlateUpload('saved_peer_entries.csv', saved_peers)
                        peer_ok = choice != 'Check my current FanDuel entries'
                peer_capture = ({'nba_swap_peer_entries_upload.csv': peer_upload.getvalue()}
                                if peer_upload is not None else {})
                try:
                    peer_csv = read_optional(peer_upload, {'entry', 'slot', 'fanduel_id'}, id_column='fanduel_id')
                    if peer_csv is not None:
                        from model import reconcile_entered_lineup

                        groups = peer_csv.entry.astype('string').str.strip().fillna('')
                        if not 1 <= groups.nunique() <= 3 or groups.eq('').any():
                            raise ValueError('Provide one to three exact peer entry IDs.')
                        peers = tuple(reconcile_entered_lineup(scored, group) for _, group in peer_csv.groupby(groups, sort=True))
                        peer_rows = [peer[['slot', 'fanduel_id']].to_dict('records') for peer in peers]
                except (ValueError, TypeError) as exc:
                    peer_ok = False
                    st.error(f'Other entries could not be reconciled. {exc}')
                swap_key = (prepared_key, signature, roster_hash, tuple(sorted(started)), peer_ok, json.dumps(peer_rows))
                st.caption('Late-swap objective: 75/25 reviewed GPP upside.' if objective == 'gpp_objective'
                           else 'Late-swap objective: reviewed mean FanDuel points.')
                from nba_swap_execution import direct_replacement_options
                target_slot = st.selectbox('Entered slot to replace', labels, index=None, key='nba_direct_swap_slot')
                if st.button('Compare direct replacements', key='nba_direct_swap_run', disabled=target_slot is None or not peer_ok):
                    st.session_state.pop('nba_direct_swap_result', None)
                    try:
                        options = direct_replacement_options(scored, roster, target_slot, locked_ids,
                                                             exclude_uncertain=exclude)
                        for peer in peers:
                            if options.empty:
                                break
                            other = set(peer.fanduel_id)
                            options = options.loc[options.apply(lambda row: len(other & (
                                set(roster.fanduel_id) - {row.out_id} | {row.in_id})) <= overlap, axis=1).astype(bool)]
                        if objective == 'gpp_objective' and not options.empty:
                            values = scored.set_index('fanduel_id')[objective]
                            options = options.assign(objective_delta=
                                (options.in_id.map(values) - options.out_id.map(values))
                                * point_multiplier(slots[labels.index(target_slot)]))
                            options = options.sort_values(['objective_delta', 'in_id'], ascending=[False, True], kind='stable')
                        checked_schedule = public_slate_schedule(slate)
                        checked = datetime.now(ET)
                        checked_started, checked_complete = started_contest_games(
                            checked_schedule, pool.game, checked)
                        if not checked_complete or checked_started != started:
                            raise ValueError('Game locks changed; refresh before comparing replacements.')
                    except ValueError as exc:
                        st.error(str(exc))
                    else:
                        st.session_state['nba_direct_swap_result'] = (swap_key, target_slot, options, checked)
                        direct_evidence = {
                            direct_artifacts[0]: options.to_csv(index=False).encode(),
                            direct_artifacts[1]: json.dumps({
                                'reviewed_at': checked.isoformat(), 'slot': target_slot,
                                'entered_lineup': roster[['slot', 'fanduel_id']].to_dict('records'),
                                'review_signature': signature, 'started_games': sorted(started),
                                'options': len(options), 'objective': objective, 'max_overlap': overlap,
                                'peer_entries': peer_rows,
                            }).encode(),
                        }
                        save_stage('NBA', 'lock_and_swaps', 'partial', direct_evidence,
                                   'Direct replacements reviewed with exact entered slots, current lock checks and contest salaries.',
                                   retain=('nba_game_locks.json','nba_contingencies.json', *swap_artifacts))
                        archive_swap_review(swap_archives[0], checked, {**direct_evidence, **peer_capture})
                direct = st.session_state.get('nba_direct_swap_result')
                if direct is not None and direct[:2] == (swap_key, target_slot):
                    if direct[2].empty:
                        st.info('No single-slot replacement fits the current lineup, available players and salary cap.')
                    else:
                        st.caption(f'Salary and reviewed points as of {direct[3]:%I:%M:%S %p ET}. Verify FanDuel locks before editing.')
                        st.dataframe(direct[2], hide_index=True)
                if started and st.button('Find strongest legal lineup', key='slate_late_swap_run', disabled=not peer_ok):
                    st.session_state.pop('late_swap_result', None)
                    try:
                        current = datetime.now(ET)
                        current_started, current_complete = started_contest_games(
                            schedule, pool.game, current)
                        if not current_complete or current_started != started:
                            raise ValueError('Game locks changed; refresh before solving.')
                        open_games = set(pool.game.map(matchup_key)) - current_started
                        next_tips = []
                        for entry in schedule:
                            away, home = (team_code((entry.get(side) or {}).get('teamTricode', ''))
                                          for side in ('awayTeam', 'homeTeam'))
                            if matchup_key(f'{away}@{home}') not in open_games:
                                continue
                            tip = pd.to_datetime(entry.get('gameTimeUtc'), utc=True, errors='coerce')
                            if pd.notna(tip) and tip.tz_convert(ET).date() == current.date():
                                next_tips.append(tip)
                        if not next_tips:
                            raise ValueError('Cannot verify the next open game tip.')
                        budget = min(35.0, (min(next_tips)-current).total_seconds()-30)
                        if budget <= 0:
                            raise ValueError('Too close to the next game lock for a new late-swap solve.')
                        swap = optimize_late_swap(scored, roster, locked_ids, exclude_uncertain=exclude,
                                                  time_budget_seconds=budget, objective_column=objective,
                                                  peer_rosters=peers, max_overlap=overlap)
                        fresh_started, fresh_complete = started_contest_games(
                            public_slate_schedule(slate), pool.game, datetime.now(ET))
                        if not fresh_complete or fresh_started != started:
                            raise ValueError('Game locks changed during optimization; refresh before applying any swaps.')
                    except ValueError as exc:
                        st.error(str(exc))
                        blocked = dict(status='blocked', reason=str(exc), objective=objective,
                                       max_overlap=overlap, peer_entries=peer_rows,
                                       entered_lineup=roster[['slot', 'fanduel_id']].to_dict('records'),
                                       started_games=sorted(started), review_signature=signature)
                        save_stage('NBA', 'lock_and_swaps', 'partial', {swap_artifacts[2]:json.dumps(blocked).encode()},
                                   'Late swap blocked for the entered lineup. Check current locks and the reviewed pool.',
                                   retain=('nba_game_locks.json', 'nba_contingencies.json', *direct_artifacts))
                    else:
                        st.session_state['late_swap_result'] = (swap_key, swap)
                saved_swap = st.session_state.get('late_swap_result')
                if saved_swap is not None and saved_swap[0] == swap_key:
                    swap = saved_swap[1]
                    if not swap.solver_optimal.all():
                        st.warning('The solver found a legal candidate. Its optimality is unverified.')
                    from nba_swap_execution import find_executable_layout
                    try:
                        layout, steps = find_executable_layout(
                            scored, swap.entered_fanduel_id.tolist(), swap.fanduel_id.tolist(), locked_ids)
                    except ValueError as exc:
                        st.error(f'Candidate is not executable: {exc}. Keep your current entry.')
                        layout, steps = None, None
                    checked_schedule = public_slate_schedule(slate)
                    checked = datetime.now(ET)
                    checked_started, checked_complete = started_contest_games(
                        checked_schedule, pool.game, checked)
                    if not checked_complete or checked_started != started:
                        st.session_state.pop('late_swap_result', None)
                        steps = None
                        st.warning('Game locks changed during validation; refresh and recheck before editing.')
                    if steps is None:
                        st.warning('No verified direct replacement sequence found within the search limit. Keep your current entry.')
                    else:
                        swap_evidence = {swap_artifacts[0]:swap.to_csv(index=False).encode(),
                                         swap_artifacts[1]:json.dumps(steps, default=str).encode(),
                                         swap_artifacts[2]:json.dumps(dict(
                                             objective=objective, max_overlap=overlap, peer_entries=peer_rows,
                                             status='reviewed_alternative' if steps else 'no_change',
                                             started_games=sorted(started), review_signature=signature)).encode()}
                        save_stage('NBA','lock_and_swaps','partial', swap_evidence,
                                   'Entered roster, locked slots and an executable late-swap sequence were checked.',
                                   retain=('nba_game_locks.json','nba_contingencies.json', *direct_artifacts))
                        if not steps:
                            st.info('Keep the current lineup; no replacements required.')
                        lookup = scored.set_index('fanduel_id')
                        final = lookup.loc[list(layout), ['fanduel_name', 'team', 'salary']].reset_index()
                        final['salary'] = [slot_salary(lookup.loc[pid], slot)
                                           for pid, slot in zip(layout, slots, strict=True)]
                        final.insert(0, 'slot', labels)
                        final['entered_player'] = swap.entered_player.tolist()
                        final['locked'] = final.fanduel_id.isin(locked_ids)
                        if len(saved_swap) == 2:
                            archive_swap_review(swap_archives[1], checked, {
                                **swap_evidence, **peer_capture,
                                'late_swap_candidate.csv': final.to_csv(index=False).encode(),
                            })
                            st.session_state['late_swap_result'] = (*saved_swap, checked)
                        st.caption(f'{int(final.locked.sum())} locked · {len(steps)} ordered replacements · '
                                   f'${int(swap.entered_salary.sum()):,} before · ${int(final.salary.sum()):,} after')
                        if swap.fd_points_delta.notna().all():
                            st.caption(f'Projected points change {swap.fd_points_delta.sum():+.2f}')
                        st.dataframe(final, hide_index=True)
                        if steps:
                            st.caption('Apply these replacements in order. Recheck every game lock and player status in FanDuel first.')
                            st.dataframe(pd.DataFrame(steps), hide_index=True)
                            st.download_button('Download ordered swap instructions', pd.DataFrame(steps).to_csv(index=False),
                                               'late_swap_steps.csv', key='slate_swap_steps_download')
                            st.download_button('Download late-swap candidate', final.to_csv(index=False),
                                               'late_swap_candidate.csv', key='slate_late_swap_download')
    key = 'slate_results'
    active_before = st.session_state.get(key)
    if active_before is not None:
        same_inputs = active_before[0] == candidate_key
        same_evidence = len(active_before) == 3 and active_before[2] == signature
        if not same_inputs or (not same_evidence and not can_reuse_candidates(active_before[1], pool, number=delivery_count)):
            st.session_state.pop(key, None)
            st.info('Candidate inputs changed or the earlier solve was incomplete. Fresh optimization is required.')
        elif not same_evidence:
            st.session_state[key] = (candidate_key, active_before[1], signature)
            st.caption('Exact candidate inputs unchanged; retained the previously proven-optimal portfolio and alternative. Review current research and locks before entry.')
    previous_portfolio = st.session_state.get('last_complete_portfolio')
    auto_reopt = (refresh and slate == datetime.now(ET).date() and complete and not started
                  and previous_portfolio is not None and previous_portfolio[0] == prepared_key
                  and key not in st.session_state)
    no_verified_single_game_lock = single_game and slate == datetime.now(ET).date() and not complete
    requested = st.button('Generate four lineups' if delivery_count == 4 else 'Generate two lineups',
                          type='primary', key='slate_optimize', disabled=bool(started) or no_verified_single_game_lock)
    if requested or auto_reopt:
        try:
            with st.spinner('Optimizing and checking legal alternatives…'):
                budget = float(POLICY['NBA']['initial_solver_seconds'])
                if slate == datetime.now(ET).date() and complete:
                    current = datetime.now(ET)
                    current_started, still_complete = started_contest_games(schedule, pool.game, current)
                    if current_started or not still_complete:
                        raise ValueError('Contest lock changed. Refresh before generating or entering a lineup.')
                    matchups = {matchup_key(game) for game in pool.game}
                    tips = [pd.to_datetime(entry.get('gameTimeUtc'), utc=True, errors='coerce')
                            for entry in schedule
                            if matchup_key('@'.join(team_code((entry.get(side) or {}).get('teamTricode', ''))
                                                      for side in ('awayTeam', 'homeTeam'))) in matchups]
                    tips = [tip for tip in tips if pd.notna(tip) and tip.tz_convert(ET).date() == current.date()]
                    if not tips:
                        raise ValueError('Cannot verify the first contest tip.')
                    late_review = min(tips) - current <= timedelta(minutes=POLICY['minutes_before_first_lock']['late_news_only'])
                    has_earlier_candidates = (previous_portfolio is not None and previous_portfolio[0] == prepared_key
                                              and st.session_state.get('last_complete_portfolio_settings') == solve_settings)
                    if late_review and not has_earlier_candidates and not _recovered_portfolio_for_refresh(
                            st.session_state.get('nba_recovered_candidate_execution'),
                            slate, contest_id, contest_bytes, daily_bytes, pool, number=delivery_count,
                            expected_settings=solve_settings):
                        raise ValueError('The final 15 minutes are reserved for late news. Recover an earlier portfolio before refreshing candidates.')
                    budget = min(budget, (min(tips) - current).total_seconds() - 30)
                    if budget <= 0:
                        raise ValueError('Too close to contest lock for a new solve; recheck existing entries.')
                result = generate_and_challenge(scored, overlap, exclude, objective,
                                                time_budget_seconds=budget, number=delivery_count)
                if slate == datetime.now(ET).date() and complete:
                    fresh_started, fresh_complete = started_contest_games(schedule, pool.game, datetime.now(ET))
                    if fresh_started or not fresh_complete:
                        raise ValueError('Lock changed during optimization. Do not enter these pre-tip candidates.')
                if not result[0].empty:
                    result = (ordered_candidates(pool, result[0]), result[1], ordered_candidates(pool, result[2]))
                    st.session_state[key] = (candidate_key, result, signature)
                    reusable = can_reuse_candidates(result, pool, number=delivery_count)
                    st.session_state['slate_optimizer_execution'] = (candidate_key, {
                        'version': 1, 'objective': objective, 'requested_lineups': delivery_count,
                        'objective_weights': ({'adjusted_fd_points': .75, 'ceiling_fd_points': .25}
                                              if objective == 'gpp_objective' else {'adjusted_fd_points': 1.}),
                        'max_overlap': overlap, 'exclude_low_confidence': exclude,
                        'time_budget_seconds': budget, 'salary_cap': 60000,
                        'slots': slots, 'optimized_at_utc': datetime.now(timezone.utc).isoformat(),
                        **({'contest_format': 'single_game'} if single_game else {}),
                        'input_signature': signature,
                        'solver_proven': reusable,
                        **({'numerical_policy': 'agreement'} if experiment else {}),
                    })
                    projection_ready = st.session_state['nba_execution'][0]['stages']['projection_review']['status']=='passed'
                    save_stage('NBA','optimization','passed' if reusable and projection_ready else 'partial',
                               {'nba_candidates.csv':result[0].to_csv(index=False).encode(),
                                'nba_fanduel_upload.csv':fanduel_upload_csv(result[0], pool),
                                'nba_solver_settings.json':json.dumps(st.session_state['slate_optimizer_execution'][1]).encode(),
                                **({'nba_ceiling_delivery_review.json':json.dumps(ceiling_delivery).encode(),
                                    'nba_delivery_solver_pool.csv':optimizer_pool_report(
                                         scored, exclude_uncertain=exclude).to_csv(index=False).encode()}
                                   if ceiling_delivery is not None else {})},
                               'Generated legal candidates on the documented selectable pool.')
                    save_stage('NBA','challengers','partial',
                               {'nba_alternative.csv':result[2].to_csv(index=False).encode() or b'\n',
                                'nba_challenger_comparison.csv':result[1].to_csv(index=False).encode() or b'\n'},
                               'Whole-lineup comparison saved. Full per-player challenger validation remains separate.')
                    if reusable:
                        # Preserve a complete proven-optimal portfolio independently of changing
                        # research inputs. Never relabel its old projections as current.
                        earlier = st.session_state.get('last_complete_portfolio')
                        if earlier is not None and earlier[0] == prepared_key and len(earlier) == 4:
                            from nba_checkpoint_changes import compare_portfolio_exposure
                            try:
                                exposure_changes = compare_portfolio_exposure(
                                    earlier[3], scored, earlier[2], result[0], number=delivery_count)
                            except ValueError as exc:
                                st.session_state.pop('portfolio_exposure_review', None)
                                st.caption(f'Portfolio comparison unavailable: {exc}')
                            else:
                                st.session_state['portfolio_exposure_review'] = (
                                    prepared_key, candidate_key, exposure_changes)
                        else:
                            st.session_state.pop('portfolio_exposure_review', None)
                        st.session_state['last_complete_portfolio'] = (
                            prepared_key, candidate_key, result[0].copy(deep=True), scored.copy(deep=True))
                        st.session_state['last_complete_portfolio_settings'] = solve_settings
                else:
                    st.warning('No legal candidate returned within the budget. Existing results were not replaced.')
        except ValueError as exc:
            st.error(str(exc))
    st.header('4. Review results')
    archived = st.session_state.get('nba_archived_candidate_reference')
    if archived is not None:
        if archived[0] == prepared_key:
            _show_archived_candidates(pool, archived[1], archived[2], expanded=key not in st.session_state)
        else:
            st.session_state.pop('nba_archived_candidate_reference', None)
    prior = st.session_state.get('last_complete_portfolio')
    if prior is not None and prior[0] == prepared_key:
        active = st.session_state.get(key)
        if (prior[1] != candidate_key or active is None
                or active[1][0].lineup.nunique() < delivery_count):
            with st.expander('Last complete portfolio — reference only', expanded=True):
                st.warning('Earlier candidate snapshot, not a verified current entry or fresh recommendation. Do not submit these unchanged without checking current statuses, projections and locks.')
                historical = prior[2][['lineup','entry_slot','fanduel_id','player','team','game','salary','adjusted_fd_points']].copy()
                historical = historical.rename(columns={'adjusted_fd_points':'previous_fd_points'})
                lookup = scored.set_index('fanduel_id')
                historical['current_fd_points'] = historical.fanduel_id.map(lookup.adjusted_fd_points)
                historical['current_eligible'] = historical.fanduel_id.map(lookup.eligible).fillna(False)
                historical['current_game_started'] = historical.fanduel_id.map(
                    lookup.game.map(matchup_key).isin(started)).fillna(False)
                st.dataframe(historical, hide_index=True)
                st.caption('No historical portfolio is substituted into current optimization or the reviewed-slate archive. Started-game flags depend on the schedule available to this session.')
    lineups = None
    if key in st.session_state:
        lineups, comparison, alternative = st.session_state[key][1]
        if started:
            st.caption('Saved pre-tip candidates for this session.')
        show_results(scored, lineups, comparison, alternative,
                     blockers=entry_blockers(st.session_state['nba_execution']),
                     entry_open=complete and not started and not research_replay and capacity != 'Full',
                     number=delivery_count)
        exposure_review = st.session_state.get('portfolio_exposure_review')
        if exposure_review is not None and exposure_review[:2] == (prepared_key, candidate_key):
            with st.expander('Changes since previous complete portfolio'):
                st.caption('Observed exposure changes and own-projection evidence, not proof of solver causality. A player may disappear even with an unchanged or rising projection because other combinations improve.')
                if exposure_review[2].empty:
                    st.info('No exposure changes across the four candidates.')
                else:
                    st.dataframe(exposure_review[2].round(3), hide_index=True)
                    st.download_button('Download exposure change review', exposure_review[2].to_csv(index=False),
                                       'portfolio_exposure_changes.csv', mime='text/csv')
        if not single_game and not started and not lineups.empty:
            from nba_candidate_breadth_ui import render_candidate_breadth
            render_candidate_breadth(scored, lineups, candidate_key=candidate_key,
                                     exclude_uncertain=exclude, historical_replay=research_replay,
                                     first_tip=min(tips, key=pd.Timestamp) if complete and tips else None,
                                     clock=lambda: datetime.now(ET))
            with st.expander('Historical minutes and production sensitivity'):
                st.caption('Fixed legal candidates under the existing 20% historical challengers. Unsupported players keep reviewed scores; this is sensitivity only, not a new optimization or a validated scoring rule.')
                try:
                    from nba_window_shadow import candidate_window_sensitivity
                    window_review=candidate_window_sensitivity(reviewed_export,lineups,slate)
                    st.dataframe(window_review.round(3),hide_index=True)
                    st.download_button('Download historical candidate sensitivity',window_review.to_csv(index=False),
                                       file_name=f'{slate}-{contest_id}-candidate-history-sensitivity.csv',mime='text/csv')
                except (ValueError,TypeError,KeyError,AttributeError) as exc:
                    st.warning(f'Historical candidate sensitivity unavailable: {exc}')
            with st.expander('Independent minutes and production sensitivity'):
                st.caption('Each provider uses its own paired minutes and FD points, observed within six hours and after any recorded team confirmation. Unsupported players retain reviewed points; these are fixed roster sensitivities, not ranges or automatic selections.')
                try:
                    from nba_candidate_paired_sensitivity import candidate_paired_sensitivity
                    paired_candidates=candidate_paired_sensitivity(scored,lineups,review_now,team_review=team_review)
                    if paired_candidates.empty:
                        st.info('No supported paired forecasts for these candidates.')
                    else:
                        st.dataframe(paired_candidates.round(3),hide_index=True)
                        st.download_button('Download independent candidate sensitivity',
                                           paired_candidates.to_csv(index=False),
                                           file_name=f'{slate}-{contest_id}-candidate-paired-sensitivity.csv',mime='text/csv')
                except (ValueError,TypeError,KeyError,AttributeError) as exc:
                    st.warning(f'Independent candidate sensitivity unavailable: {exc}')

        if not lineups.empty:
            with st.expander('Experimental simulated candidate comparison'):
                st.caption('Conditional on playing, with independent player residuals. Uses reviewed adjusted minutes and FD points, not raw DAILY. No ownership, game correlation or contest win probability is inferred; optimizer rankings are unchanged.')
                import os
                from history_panel import owner_can_view_history
                from nba_archive_training import load_prior_replays, prior_contests
                owner = os.environ.get('DFS_HISTORY_OWNER_EMAIL', '').strip()
                token = (os.environ.get('DFS_HISTORY_SNAPSHOT_TOKEN') or
                         os.environ.get('DFS_HISTORY_INTAKE_TOKEN', '')).strip()
                archive_available = bool(owner and token and owner_can_view_history(owner, st.user)
                                         and prior_contests(history, slate))
                use_archive = (st.checkbox('Use earlier private slate archives automatically', value=True,
                                           key='slate_simulation_archive') if archive_available else False)
                files = [] if use_archive else st.file_uploader(
                    'Earlier verified player_replay.csv exports', type='csv',
                    accept_multiple_files=True, key='slate_simulation_history')
                if use_archive:
                    st.caption('Checks up to three earlier saved dates, one broadest contest per date, and eight versions per contest. Uses the latest valid full pre-tip capture and verified final NBA games.')
                stress = st.checkbox('Compare hypothetical game/team dependence and candidate ceilings', value=True,
                                     key='slate_simulation_stress')
                if (use_archive or files) and st.button('Simulate current candidates', key='slate_simulation_run'):
                    try:
                        from nba_simulation import candidate_range_receipt, simulate_reviewed_candidates
                        if use_archive:
                            with st.spinner('Verifying earlier private captures and final NBA box scores…'):
                                training, coverage = load_prior_replays(history, slate, token)
                            st.dataframe(coverage, hide_index=True)
                            if training.empty:
                                raise ValueError('No verified earlier frozen replay found. Use the CSV fallback if available.')
                        else:
                            if sum(file.size for file in files) > 8 * 1024 * 1024:
                                raise ValueError('Combined replay files must be smaller than 8 MiB.')
                            training = pd.concat([pd.read_csv(file, dtype={'fanduel_id': str})
                                                  for file in files], ignore_index=True).drop_duplicates()
                        from nba_source_accuracy import compare_minutes_consensus, review_source_dates
                        source_summary = pd.DataFrame()
                        try:
                            source_details, source_daily, source_summary = review_source_dates(training, slate)
                        except ValueError as exc:
                            st.warning(f'Source accuracy review unavailable: {exc}')
                        else:
                            if not source_summary.empty:
                                st.caption('Historical provider accuracy: equal weight per earlier date, matched forecast comparisons only. Descriptive, not automatic scoring weights.')
                                st.dataframe(source_summary.round(3), hide_index=True)
                                st.dataframe(source_daily.round(3), hide_index=True)
                                st.download_button('Download dated source accuracy', source_details.to_csv(index=False),
                                                   file_name=f'{slate}-prior-source-accuracy.csv',
                                                   mime='text/csv', key='slate_prior_source_accuracy')
                            else:
                                st.caption('No qualifying frozen independent provider forecasts in these earlier replays.')
                            from research_source_registry import predictive_coverage
                            matched = {(row.provider, row.metric): row.paired_forecasts
                                       for row in source_summary.itertuples()}
                            st.caption('Predictive evidence across saved NBA sources')
                            st.dataframe(predictive_coverage('NBA', matched=matched), hide_index=True, height=245)
                        from nba_reference_accuracy import review_reference_dates
                        try:
                            ref_details, ref_daily, ref_summary, ref_coverage = review_reference_dates(training, slate)
                        except ValueError as exc:
                            st.warning(f'Reference accuracy review unavailable: {exc}')
                        else:
                            if not ref_coverage.empty:
                                st.caption('Archived reference coverage: publication unknown, stale and post-news holds remain separate from dated predictive evidence.')
                                st.dataframe(ref_coverage, hide_index=True)
                            if not ref_summary.empty:
                                st.caption('Reference-only predictive accuracy: matched played outcomes, equal date weighting. Not independent consensus or scoring weights.')
                                st.dataframe(ref_summary.round(3), hide_index=True)
                                st.download_button('Download reference accuracy details', ref_details.to_csv(index=False),
                                                   file_name=f'{slate}-prior-reference-accuracy.csv', mime='text/csv',
                                                   key='slate_prior_reference_accuracy')
                        from nba_reference_accuracy import review_reference_components
                        try:
                            component_details, _, component_summary, component_coverage = review_reference_components(training, slate)
                        except ValueError as exc:
                            st.info(f'Component reference review unavailable: {exc}')
                        else:
                            with st.expander('Matched reference component accuracy'):
                                st.caption('Exact common counting-stat support against DAILY and official played outcomes. Shared reviewed minutes compare both rates at the same workload; not independent reviewed box forecasts. Publication-unknown observations remain exploratory.')
                                if not component_summary.empty:
                                    st.dataframe(component_summary.round(3), hide_index=True)
                                    st.download_button('Download matched component details', component_details.to_csv(index=False),
                                                       file_name=f'{slate}-prior-component-accuracy.csv', mime='text/csv',
                                                       key='slate_prior_component_accuracy')
                                else:
                                    st.caption('No comparable archived component observations yet.')
                                if not component_coverage.empty:
                                    st.dataframe(component_coverage, hide_index=True)
                        if not source_summary.empty:
                            consensus_review = compare_minutes_consensus(source_details)
                            if not consensus_review.empty:
                                st.caption('Historical minutes challenger for players with at least two verified forecasts. Includes a 50% blend with reviewed minutes.')
                                st.dataframe(consensus_review.round(3), hide_index=True)
                            from nba_source_rate_accuracy import review_source_rates
                            rate_details, rate_daily, rate_summary = review_source_rates(training, slate, source_details=source_details)
                            if not rate_summary.empty:
                                st.caption('Same-provider FD points per minute accuracy; minimum ten projected and actual minutes. Matched samples, equal weight per date, descriptive only.')
                                st.dataframe(rate_summary.round(3), hide_index=True)
                                from nba_source_rate_accuracy import fixed_minutes_rate_review
                                fixed_days, fixed_summary = fixed_minutes_rate_review(rate_details)
                                if not fixed_summary.empty:
                                    st.caption('Offline sensitivity: substitute provider or DAILY rates while holding reviewed minutes constant. Matched players only; not a live scoring rule.')
                                    st.dataframe(fixed_summary.round(3), hide_index=True)
                                    st.download_button('Download fixed-minutes rate comparison', fixed_days.to_csv(index=False),
                                                       file_name=f'{slate}-prior-fixed-minutes-rate.csv', mime='text/csv',
                                                       key='slate_prior_fixed_rate_accuracy')
                                from nba_source_rate_accuracy import fixed_rate_shrinkage_review
                                shrink_days, shrink_summary = fixed_rate_shrinkage_review(rate_details)
                                if not shrink_summary.empty:
                                    st.caption('Experimental fixed-rate blends (0/20/40/100% independent): same minutes and matched players, equal date weight. No live scoring changes.')
                                    st.dataframe(shrink_summary.round(3), hide_index=True)
                                    st.download_button('Download dated rate blend sensitivity', shrink_days.to_csv(index=False),
                                                       file_name=f'{slate}-prior-rate-blends.csv', mime='text/csv',
                                                       key='slate_prior_rate_blends')
                                from nba_source_rate_accuracy import paired_rate_attribution
                                attribution_days, attribution = paired_rate_attribution(rate_details)
                                if not attribution.empty:
                                    st.caption('Compare replacing playing time, scoring rate or both on the same verified player outcomes.')
                                    st.dataframe(attribution.round(3), hide_index=True)
                                    st.download_button('Download minutes and rate comparison', attribution_days.to_csv(index=False),
                                                       file_name=f'{slate}-prior-rate-attribution.csv', mime='text/csv',
                                                       key='slate_prior_rate_attribution')
                                st.download_button('Download provider production-rate accuracy', rate_details.to_csv(index=False),
                                                   file_name=f'{slate}-prior-rate-accuracy.csv', mime='text/csv',
                                                   key='slate_prior_rate_accuracy')
                        from nba_simulation import compare_residual_training
                        residual_days, residual_summary = compare_residual_training(training, slate)
                        if not residual_summary.empty:
                            st.caption('Held-out residual calibration: same verified played samples and reviewed target projections. Lower 80% interval score is better; no automatic simulator changes.')
                            st.dataframe(residual_summary.round(3), hide_index=True)
                            st.download_button('Download residual calibration by date', residual_days.to_csv(index=False),
                                               'residual_training_calibration.csv', mime='text/csv')
                            rate_sim_days, rate_sim_summary = compare_residual_training(training, slate, rate_scale_comparison=True)
                            if not rate_sim_summary.empty:
                                st.caption('Test whether scoring-rate errors should expand or shrink with simulated minutes. Both methods train on the same earlier players.')
                                st.dataframe(rate_sim_summary.round(3), hide_index=True)
                                st.download_button('Download simulated rate-error comparison', rate_sim_days.to_csv(index=False),
                                                   'simulated_rate_error_calibration.csv', mime='text/csv')
                        else:
                            st.caption('Need at least two distinct verified pre-tip dates for matched residual calibration.')
                        candidate_columns = ['fanduel_id', 'slot', 'score_multiplier'] if single_game else ['fanduel_id']
                        candidates = lineups[['lineup', *candidate_columns]].copy()
                        candidates['lineup'] = candidates.lineup.map(lambda n: f'Lineup {n}')
                        if not alternative.empty:
                            candidates = pd.concat([candidates, alternative[candidate_columns].assign(
                                lineup='Best distinct alternative')], ignore_index=True)
                        simulation_seed = POLICY['NBA']['simulation_seed']
                        ranges, pairs, count, outcomes = simulate_reviewed_candidates(
                            training, scored, candidates, slate, seed=simulation_seed,
                            draws=POLICY['NBA']['simulation_draws'], return_draws=True)
                        st.caption(f'{count} earlier verified played training rows; 4,000 shared outcome draws.')
                        st.dataframe(ranges, hide_index=True)
                        captured = datetime.now(ET)
                        refreshed = public_slate_schedule(slate) if slate == captured.date() else []
                        started_now, schedule_complete = started_contest_games(refreshed, pool.game, captured)
                        timing = ('at_or_after_cutoff' if started_now else
                                  'before_scheduled_tip' if schedule_complete else 'schedule_unverified')
                        receipt = candidate_range_receipt(
                            scored, candidates, ranges, slate=slate, captured_at=captured,
                            timing=timing, draws=len(outcomes.fd_points), seed=simulation_seed, training_players=count)
                        render_candidate_range_download(receipt, slate)
                        from nba_simulation_evidence import simulation_evidence
                        sim_files=simulation_evidence(receipt,outcomes,training)
                        if not residual_summary.empty:
                            sim_files['nba_residual_calibration.csv']=residual_summary.to_csv(index=False).encode()
                            sim_files['nba_residual_calibration_by_date.csv']=residual_days.to_csv(index=False).encode()
                        save_stage('NBA','simulation','partial',sim_files,
                                   'Candidate ranges, exact shared draws, paired comparisons and training inputs saved. Contest-field calibration remains experimental.')
                        if not pairs.empty:
                            st.dataframe(pairs, hide_index=True)
                        if stress:
                            from nba_candidate_sensitivity import candidate_sensitivity, compare_portfolio_subsets
                            ceiling, portfolio = candidate_sensitivity(outcomes, scored, candidates)
                            st.caption('Fixed hypothetical latent dependence scenarios, not measured correlations. Player distributions are preserved. Best-candidate shares compare only these supplied lineups, not the contest field; P99 is especially noisy.')
                            st.dataframe(ceiling.round(3), hide_index=True)
                            st.dataframe(portfolio.round(2), hide_index=True)
                            portfolio_files = {'nba_portfolio_sensitivity.csv':portfolio.to_csv(index=False).encode(),
                                               'nba_candidate_dependence.csv':ceiling.to_csv(index=False).encode()}
                            current = [f'Lineup {i}' for i in lineups.lineup.unique()]
                            if len(current)>1 and not alternative.empty:
                                subsets = compare_portfolio_subsets(outcomes,candidates,
                                    scored.set_index('fanduel_id').adjusted_fd_points,current,max_overlap=overlap)
                                if not subsets.empty:
                                    st.caption('Compare equal-size portfolios on shared draws, using the original portfolio’s simulated P90 as the score target.')
                                    st.dataframe(subsets.round(3),hide_index=True)
                                    portfolio_files['nba_equal_size_portfolios.csv'] = subsets.to_csv(index=False).encode()
                            save_stage('NBA','portfolio','partial',portfolio_files,
                                       'Shared dependence scenarios compared. Contest field, ownership and duplication are unverified.')
                            from nba_dependence import reviewed_dependence_evidence
                            detail, measured = reviewed_dependence_evidence(training, slate)
                            if measured.empty:
                                st.info('Insufficient earlier verified games for a held-out dependence audit. Hypothetical scenarios remain uncalibrated.')
                            else:
                                st.caption('Historical adjusted-score error cross-products, tested on later dates against a zero-dependence benchmark. These are not correlation coefficients and do not set simulation weights.')
                                st.dataframe(measured.round(3), hide_index=True)
                                st.download_button('Download held-out dependence audit', detail.to_csv(index=False),
                                                   'reviewed_dependence_audit.csv', mime='text/csv')
                            st.download_button('Download candidate sensitivity', ceiling.to_csv(index=False),
                                               'candidate_dependence_sensitivity.csv', mime='text/csv')
                    except (ValueError, KeyError, TypeError, OSError) as exc:
                        st.warning(f'Simulation unavailable: {exc}')
                elif not use_archive and not files:
                    st.info('Sign in to use eligible private archives, or supply verified earlier replay exports. Generic historical results are not substitutes for frozen DAILY points.')
        if not started and not lineups.empty and lineups.lineup.nunique() >= 2:
            with st.expander('Experimental shared lineup-core challenge'):
                st.caption('Compare legal alternatives with heavily repeated players omitted. This is a sensitivity review, not a scratch prediction or exposure cap.')
                repeated=lineups.groupby(['fanduel_id','player']).lineup.nunique().rename('Entries').reset_index()
                st.dataframe(repeated.sort_values(['Entries','fanduel_id'],ascending=[False,True]).drop(columns='fanduel_id'),hide_index=True)
                broader=st.checkbox('Review all heavily repeated players and shared-core pairs',value=True,key='expanded_core_review')
                if st.button('Challenge shared lineup cores', key='shared_core_challenge'):
                    from nba_core_challenge import challenge_shared_core
                    try:
                        if not can_reuse_candidates((lineups, comparison, alternative), pool, number=delivery_count):
                            raise ValueError('Complete and verify the original candidate comparison first.')
                        budget=45.0 if broader else 15.0
                        if slate == datetime.now(ET).date():
                            current=datetime.now(ET)
                            fresh_schedule=public_slate_schedule(slate)
                            current_started,current_complete=started_contest_games(fresh_schedule,pool.game,current)
                            if current_started or not current_complete:
                                raise ValueError('Verify the complete pre-tip contest schedule before starting this optional review.')
                            matchups={matchup_key(game) for game in pool.game}
                            tips=[pd.to_datetime(entry.get('gameTimeUtc'),utc=True,errors='coerce')
                                  for entry in fresh_schedule
                                  if matchup_key('@'.join(team_code((entry.get(side) or {}).get('teamTricode',''))
                                            for side in ('awayTeam','homeTeam'))) in matchups]
                            tips=[tip for tip in tips if pd.notna(tip) and tip.tz_convert(ET).date()==current.date()]
                            if not tips:
                                raise ValueError('Cannot verify first contest tip.')
                            budget=min(budget,(min(tips)-current).total_seconds()-30)
                            if budget<=0:
                                raise ValueError('Too close to lock for optional core review.')
                        with st.spinner('Checking alternate roster cores…'):
                            core_report, core_alternatives = challenge_shared_core(
                                scored,lineups,exclude_uncertain=exclude,objective_column=objective,
                                expanded=broader,max_players=len(slots) if broader else 3,time_budget_seconds=budget)
                        if slate==datetime.now(ET).date():
                            now_started,now_complete=started_contest_games(public_slate_schedule(slate),pool.game,datetime.now(ET))
                            if now_started or not now_complete:
                                raise ValueError('Game locks changed during review; do not use these pre-tip alternatives.')
                        if core_report.empty:
                            st.info('No players shared by multiple candidates.')
                        else:
                            st.dataframe(core_report.round(2),hide_index=True)
                            if not core_report.Status.str.startswith('Certified').all():
                                st.warning('Some planned exposure challenges were not certified; do not infer a strong numerical edge from an incomplete search.')
                        if not core_alternatives.empty:
                            st.dataframe(core_alternatives,hide_index=True)
                            st.download_button('Download alternative cores',core_alternatives.to_csv(index=False),
                                               'core_challenge_candidates.csv',mime='text/csv')
                        st.caption('Research alternatives only; refresh availability and lock status before entry. Original candidates remain unchanged.')
                    except (ValueError,TypeError,KeyError,OSError) as exc:
                        st.warning(f'Core challenge unavailable: {exc}')
        if not started and not lineups.empty:
            with st.expander('Prepare injury contingencies'):
                st.caption('Prepare before lock. These are hypothetical single-player and paired OUT portfolios, not news or late-swap instructions. Other players retain the reviewed projections.')
                contingency_key = (signature, sha256(lineups.to_csv(index=False).encode()).hexdigest())
                if st.button('Prepare scratch alternatives', key='slate_contingencies_run'):
                    try:
                        from nba_injury_contingency import prepare_contingencies
                        budget = 45.0
                        if slate == datetime.now(ET).date():
                            current = datetime.now(ET)
                            current_started, current_complete = started_contest_games(schedule, pool.game, current)
                            if current_started:
                                raise ValueError('A contest game reached tip; use lock-aware late swap instead.')
                            if current_complete:
                                matchups = {matchup_key(game) for game in pool.game}
                                tips = [pd.to_datetime(entry.get('gameTimeUtc'), utc=True, errors='coerce')
                                        for entry in schedule
                                        if matchup_key('@'.join(team_code((entry.get(side) or {}).get('teamTricode', ''))
                                                                  for side in ('awayTeam', 'homeTeam'))) in matchups]
                                tips = [tip for tip in tips if pd.notna(tip) and tip.tz_convert(ET).date() == current.date()]
                                if not tips:
                                    raise ValueError('Cannot verify contest tip times.')
                                budget = min(budget, (min(tips)-current).total_seconds()-30)
                            else:
                                budget = min(budget, 15.0)
                                st.warning('Tip times unverified. Alternatives are research only; check FanDuel.')
                        if budget <= 0:
                            raise ValueError('Too close to lock to prepare new scratch scenarios.')
                        report = prepare_contingencies(scored, lineups, time_budget_seconds=budget,
                            max_overlap=overlap, exclude_uncertain=exclude, objective_column=objective,
                            max_joint_scenarios=1)
                        if slate == datetime.now(ET).date():
                            fresh_started, _ = started_contest_games(schedule, pool.game, datetime.now(ET))
                            if fresh_started:
                                raise ValueError('Contest reached tip during the solve; do not apply these pre-tip alternatives.')
                        st.session_state['slate_contingencies_result'] = (contingency_key, report)
                        st.session_state['prepared_contingency_archive'] = (prepared_key, report)
                        frozen_scenarios = [
                            {**{k:v for k,v in case.items() if k!='candidates'},
                             'candidates_csv':case['candidates'].to_csv(index=False)}
                            for case in report['scenarios']]
                        save_stage('NBA','lock_and_swaps','partial',
                                   {'nba_contingencies.json':json.dumps(
                                       {**report,'scenarios':frozen_scenarios},default=str).encode()},
                                   'Conditional scratch alternatives saved. Verify operator lock and entered slots before swapping.',
                                   retain=('nba_game_locks.json', *swap_artifacts, *direct_artifacts))
                    except (ValueError, KeyError) as exc:
                        st.warning(str(exc))
                saved = st.session_state.get('slate_contingencies_result')
                if saved is not None and saved[0] == contingency_key:
                    report = saved[1]
                    st.caption(f"{report['completed_scenarios']}/{report['uncertain_selected_players']} selected uncertain players have complete alternative portfolios.")
                    if report['joint_scenarios_possible']:
                        st.caption(f"Paired scratch coverage: {report['joint_scenarios_completed']}/{report['joint_scenarios_requested']} requested; {report['joint_scenarios_possible']} possible pairs.")
                    if report['scenarios']:
                        st.dataframe(pd.DataFrame([{k:v for k,v in scenario.items() if k!='candidates'}
                                                    for scenario in report['scenarios']]), hide_index=True)
                        for scenario in report['scenarios']:
                            candidates = scenario['candidates']
                            if scenario['status'] == 'complete' and not candidates.empty:
                                st.download_button(f"Download {scenario['player']} OUT alternatives",
                                    candidates.to_csv(index=False), f"scratch_{scenario['out_id']}.csv",
                                    key=f"scratch_download_{scenario['out_id']}")
                    else:
                        st.info('No selected players have an unresolved probable, questionable or doubtful designation.')
        # Informational guard: this check ranks adjusted FD means, not GPP ceiling blends.
        if objective != 'adjusted_fd_points':
            st.info('Pre-lock mean-FD ranking sensitivity is not shown for the GPP ceiling-weighted objective; a GPP-objective sensitivity check is not yet validated.')
        else:
            # Informational guard: rank fragility never changes the selected optimizer lineups.
            try:
                from nba_live_prelock_fragility import rank_fragility
                fragility = rank_fragility(scored, lineups, minute_spread=2.0)
                if fragility.get('differential_players_total') is not None:
                    st.caption(
                        f"Pre-lock sensitivity coverage: {fragility['tested_differential_players']}/"
                        f"{fragility['differential_players_total']} differential players checked."
                    )
                if fragility.get('fragile'):
                    st.warning('Pre-lock ranking sensitivity: a ±2-minute player scenario changes the leading candidate. Review minutes sources before entry.')
                    with st.expander('Inspect ranking-sensitive players'):
                        st.dataframe(pd.DataFrame(fragility['rows']), hide_index=True)
                        st.caption(fragility['reason'])
                elif fragility.get('differential_players_total') is None:
                    st.info('Pre-lock ranking comparison unavailable: at least two candidate lineups are required.')
                else:
                    st.caption('Pre-lock ±2-minute differential-player check: no candidate ranking reversal detected in the tested scenarios. This does not certify projections or lock status.')
            except (ValueError, KeyError, TypeError) as exc:
                st.info(f'Pre-lock fragility audit unavailable: {exc}')

    else:
        st.caption('Generated lineups and their alternatives appear here.')
    prepared = st.session_state.get('prepared_contingency_archive')
    if prepared is not None and prepared[0] == prepared_key:
        usable = [case for case in prepared[1]['scenarios']
                  if case['status']=='complete' and not case['candidates'].empty]
        if usable:
            with st.expander('Check a prepared alternative against your current entry'):
                st.caption('Saved for this contest during this session. Refresh research first. Only complete saved scenarios are shown; current scores, status and locks are rechecked. This is a single-entry check, not portfolio optimization.')
                chosen = st.selectbox('Prepared scenario', range(len(usable)),
                                     format_func=lambda i: usable[i]['player']+' OUT',
                                     key='prepared_case_selection')
                upload = st.file_uploader('Current entered roster CSV', type='csv',
                                          key='prepared_entered_roster')
                st.caption('CSV: slot and fanduel_id, with the UTIL rows in entry order.')
                activate = st.checkbox('Check confirmed scratch against live entry (not a hypothetical preview)',
                                       key='prepared_activate')
                if st.button('Validate prepared alternative', key='prepared_validate'):
                    try:
                        from nba_contingency_execution import plan_contingency_entry
                        entry = read_optional(upload, {'slot','fanduel_id'}, id_column='fanduel_id')
                        if entry is None:
                            raise ValueError('Supply the exact current entered roster.')
                        case = usable[chosen]
                        current = datetime.now(ET)
                        current_started, current_complete = (started_contest_games(
                            public_slate_schedule(slate), pool.game, current)
                            if slate == current.date() else (set(), False))
                        if activate and (slate != current.date() or not current_complete):
                            raise ValueError('Live validation needs verified current contest tip times.')
                        locks = set(scored.loc[scored.game.map(matchup_key).isin(current_started), 'fanduel_id'])
                        report = plan_contingency_entry(scored, entry, case['candidates'],
                            case['out_ids'], closed_players=locks, preview=not activate,
                            schedule_verified=current_complete, audit=audit, as_of=current)
                        if activate:
                            final_started, final_complete = started_contest_games(
                                public_slate_schedule(slate), pool.game, datetime.now(ET))
                            if final_started != current_started or not final_complete:
                                raise ValueError('Lock state changed during validation. Refresh and recheck.')
                        if not report['options']:
                            st.warning('No verified direct transition from this entry. Keep the entry or use a fresh lock-aware solve; check any scratch in FanDuel.')
                        else:
                            best = report['options'][0]
                            st.caption(f"{report['status']} · Candidate {best['candidate']} · Salary ${best['salary']:,}")
                            if best['current_fd_points'] is not None:
                                st.caption(f"Current projected FD: {best['current_fd_points']:.2f}")
                            if not activate:
                                st.info('Hypothetical preview only. Do not apply without current official scratch and FanDuel lock verification.')
                            else:
                                st.warning('Validated at this snapshot only. Verify FanDuel locks and all remaining availability before any edit. Recheck if news or entry changes.')
                            if best['steps']:
                                st.dataframe(pd.DataFrame(best['steps']), hide_index=True)
                            else:
                                st.info('No edits required for this candidate.')
                    except (ValueError, KeyError, TypeError) as exc:
                        st.warning(str(exc))
    if archived_ownership and lineups is not None and not lineups.empty:
        with st.expander('Candidate ownership and exposure review'):
            st.caption('Provider reference ownership, not actual contest ownership. Exposure is the share of supplied candidate lineups containing each player. Unknown estimates remain unknown; partial lineup totals are not ranked.')
            try:
                from nba_ownership import candidate_ownership_review
                ownership_pool = archive_ownership(scored, *archived_ownership)
                ownership_summary, exposure = candidate_ownership_review(
                    ownership_pool, lineups, datetime.now(ET), slate)
                st.dataframe(ownership_summary.round(2), hide_index=True)
                st.dataframe(exposure.round(2), hide_index=True)
                save_stage('NBA','ownership','partial',
                           {'nba_ownership_summary.csv':ownership_summary.to_csv(index=False).encode(),
                            'nba_candidate_exposure.csv':exposure.to_csv(index=False).encode()},
                           'Observed provider ownership and portfolio exposure saved. Actual field duplication is unverified.')
                st.download_button('Download candidate exposure review', exposure.to_csv(index=False),
                                   'candidate_ownership_exposure.csv', mime='text/csv')
            except (ValueError, TypeError, KeyError) as exc:
                st.warning(f'Ownership comparison unavailable: {exc}')
    hashes = (sha256(contest_bytes).hexdigest(), sha256(daily_bytes).hexdigest())
    archive_pool = archive_ownership(reviewed_export, *archived_ownership) if archived_ownership else reviewed_export
    from nba_position_component_ui import ARTIFACT as COMPONENT_SHADOW, render_position_component_shadow
    component_receipt, component_summary = render_position_component_shadow(
        scored, rotation_rows, solver_pool, slate=slate, schedule=schedule, complete=complete,
        started=started, clock=lambda: datetime.now(ET), scoring_as_of=scoring_as_of,
        scoring_receipt=scoring_receipt, execution=st.session_state['nba_execution'],
        settings=dict(max_overlap=overlap, exclude_low_confidence=exclude, objective=objective,
                      include_questionable_scenario=include_questionable),
    )
    if component_summary is not None:
        archive_pool = archive_pool.join(component_summary, on='fanduel_id', validate='one_to_one')
    execution = st.session_state.get('slate_optimizer_execution')
    if lineups is not None and execution is not None and execution[0] == candidate_key:
        archive_pool = archive_pool.assign(replay_optimizer_execution_json=json.dumps(
            {**execution[1], 'generated_lineups_csv_sha256': sha256(lineups.to_csv(index=False).encode()).hexdigest()},
            sort_keys=True))
    if archived_matchwiz is not None:
        from matchwiz_reference import freeze_matchwiz_reference
        archive_pool = freeze_matchwiz_reference(archive_pool, archived_matchwiz, slate, datetime.now(ET))
    if minutes_shadow is not None:
        columns = ['estimated_minutes', 'time_only_fd', 'time_and_rate_fd', 'capped_time_only_fd']
        lookup = minutes_shadow.set_index('fanduel_id')
        archive_pool = archive_pool.assign(shadow_large_minutes_policy='2026-11-26',
                                           shadow_large_minutes_as_of=now.isoformat(),
                                           **{'shadow_large_minutes_' + c: archive_pool.fanduel_id.map(lookup[c])
                                              for c in columns})
    archive_pool = archive_pool.assign(replay_source_acquisition_json=acquisition)
    from nba_reference_archive import freeze_reference_boards
    archive_pool, reference_coverage = freeze_reference_boards(
        archive_pool, reference_boards, reference_status, slate, reference_observed_at)
    if 'nba_market_context.json' not in st.session_state['nba_execution'][1]:
        save_stage('NBA','game_environment','unavailable',
                   {'nba_market_context.json':b'[]'},
                   'No matched market evidence captured. Missing quotes do not affect the baseline.')
    save_stage('NBA','preservation','passed',
               {'nba_reviewed_evidence.csv':archive_pool.to_csv(index=False).encode(),
                **({SCORING_INPUTS:scoring_receipt} if scoring_receipt is not None else {}),
                **({COMPONENT_SHADOW:component_receipt} if component_receipt is not None else {})},
               'Full reviewed evidence included in the recoverable packet. Hosted backup verification is separate.',
               retain=(STARTER_ARCHIVE, ENTRY_STATUS_ARTIFACT, supplemental_news_artifact('NBA'), *swap_archives))
    saved_reviews = st.session_state['nba_execution'][1]
    if any(name in saved_reviews for name in swap_archives):
        with st.expander('Earlier lineup reviews'):
            st.caption('Saved review evidence. Confirm your FanDuel roster, current availability and locks before making any changes.')
            for name, label in zip(swap_archives, ('direct replacement review', 'late-swap review'), strict=True):
                if name in saved_reviews:
                    st.download_button(f'Download earlier {label}', saved_reviews[name], name,
                                       'application/json', key=name, on_click='ignore')
    with st.expander('Archived reference-board coverage'):
        st.caption('Matched numerical references preserved for later research. Unknown publication times and unavailable sources do not become accepted projections.')
        st.dataframe(reference_coverage, hide_index=True)
    render_slate_archive(archive_pool, slate_date=slate, generated_lineups=lineups,
                         replay_inputs=(audit, hashes), market_events=archived_market_events)
    show_checkpoint('NBA')


def render_site():
    st.set_page_config(page_title='DFS Model 2.0', layout='centered')
    st.title('DFS Model 2.0')
    render_archive_receipt_check()
    view = st.radio('Workspace', ('Build a slate', 'Post-slate review', 'History and advanced'), horizontal=True,
                    label_visibility='collapsed', key='site_view')
    if view == 'Build a slate':
        workflow = st.container()
        history = st.container()
        with workflow:
            render_slate(history)
    elif view == 'Post-slate review':
        render_post_slate()
    else:
        render_history_panel()
        render_advanced()
