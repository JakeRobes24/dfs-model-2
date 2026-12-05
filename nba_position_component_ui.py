"""Freeze the November 30 rate challenger inside the ordinary NBA review."""
from datetime import timedelta
from hashlib import sha256
import json

import pandas as pd
import streamlit as st

from nba_season_component_capture import attach_position_component_shadow
from slate_execution import CONFIG_BYTES, POLICY
from slate_import import matchup_key, team_code


ARTIFACT = 'nba_position_component_shadow.json'
SUMMARY_FIELDS = (
    'shadow_component_conditional_fd', 'shadow_component_unconditional_fd',
    'shadow_component_rate_fd', 'shadow_component_p_play',
    'shadow_component_minutes', 'shadow_component_minutes_basis',
    'shadow_component_support', 'shadow_component_scenario', 'shadow_component_captured_at',
)


def _contest_tips(games, schedule):
    expected = {matchup_key(game): game for game in games}
    tips = {}
    for entry in schedule:
        away, home = (team_code((entry.get(side) or {}).get('teamTricode', ''))
                      for side in ('awayTeam', 'homeTeam'))
        game = expected.get(matchup_key(f'{away}@{home}'))
        if game is None:
            continue
        if game in tips or entry.get('gameStatus') not in (1, '1'):
            return {}
        try:
            stamp = pd.Timestamp(entry.get('gameTimeUtc'))
        except (ValueError, TypeError, OverflowError):
            return {}
        if pd.isna(stamp) or stamp.tzinfo is None:
            return {}
        tips[game] = stamp
    return tips if set(tips) == set(games) else {}


def _before_final_window(stamp, tips):
    reserve = timedelta(minutes=POLICY['minutes_before_first_lock']['late_news_only'])
    return bool(tips) and stamp + reserve < min(tips.values())


def _freeze(scored, rotation_rows, solver_pool, *, slate, as_of, tips, scoring_as_of,
            scoring_receipt, binding, settings, files):
    if scoring_as_of > as_of:
        raise ValueError('The score cutoff is later than the capture time.')
    scenario = 'questionable_active' if settings['include_questionable_scenario'] else 'standard'
    workload = [
        dict(fanduel_id=row.fanduel_id, minutes=row.adjusted_minutes,
             source='Incumbent reviewed minutes',
             minutes_basis='conditional_on_playing', scenario=scenario,
             published_at=scoring_as_of.isoformat(), retrieved_at=scoring_as_of.isoformat())
        for row in scored.itertuples()
    ]
    # The ordinary rotation pipeline also carries a rank over all competitions.
    # The challenger uses only prior scheduled regular-season games.
    ranked = [dict(row, prior_team_game_rank=row['prior_team_regular_game_rank'])
              for row in rotation_rows if row.get('prior_team_regular_game_rank') is not None]
    shadows = attach_position_component_shadow(
        scored, ranked, slate=slate, as_of=as_of, tips=tips, workload=workload, scenario=scenario)
    metadata = ['fanduel_id', 'team', 'game', 'eligible', 'prelock_status',
                'prelock_starter', 'prelock_role', 'projected_fd_points', 'projected_minutes',
                'adjusted_fd_points', 'adjusted_minutes']
    forecast = shadows[metadata + [name for name in shadows if name.startswith('shadow_component_')]].rename(
        columns={'projected_fd_points': 'daily_points', 'projected_minutes': 'daily_minutes',
                 'adjusted_fd_points': 'reviewed_points', 'adjusted_minutes': 'reviewed_minutes'})
    forecast = forecast.merge(solver_pool[['fanduel_id', 'solver_decision']], on='fanduel_id',
                              validate='one_to_one')
    # The scorer receipt already holds the actual provider/official inputs and
    # policy. Keep the original transaction bound even after a later live refresh.
    candidates = files.get('nba_candidates.csv')
    payload = dict(
        version=1, **binding, captured_at=as_of.isoformat(), scoring_as_of=scoring_as_of.isoformat(),
        scenario=scenario, tips={game: stamp.isoformat() for game, stamp in tips.items()},
        policy_sha256=sha256(CONFIG_BYTES).hexdigest(), settings=settings,
        workload_basis_attestation='Operator attested reviewed minutes as conditional for this capture.',
        scoring_inputs_sha256=sha256(scoring_receipt).hexdigest(),
        scoring_inputs_json=scoring_receipt.decode(),
        candidates_sha256=sha256(candidates).hexdigest() if candidates else None,
        forecasts=json.loads(forecast.to_json(orient='records', double_precision=15)),
    )
    return json.dumps(payload, allow_nan=False, sort_keys=True, separators=(',', ':')).encode()


def render_position_component_shadow(scored, rotation_rows, solver_pool, *, slate,
                                     schedule, complete, started, clock, scoring_as_of,
                                     scoring_receipt, settings, execution):
    """Return a read-only frozen receipt and columns for the normal archive."""
    manifest, files = execution
    binding = dict(
        contest_id=manifest['contest_id'], slate_date=manifest['slate_date'],
        contest_sha256=sha256(files['contest.csv']).hexdigest(),
        daily_sha256=sha256(files['daily.csv']).hexdigest(), model_revision=manifest['model_version'],
    )
    raw = files.get(ARTIFACT)
    cohort = None
    with st.expander('Position-adjusted production-rate shadow'):
        st.caption('Freeze the November 30 rate challenger at the same reviewed minutes. DAILY and reviewed forecasts stay separate.')
        st.caption('The model uses shot opportunities from field-goal and weighted free-throw attempts.')
        if raw is None:
            current = clock()
            tips = _contest_tips(scored.game.unique(), schedule) if complete and not started else {}
            if not _before_final_window(current, tips):
                st.caption('Capture requires verified game tips and time before the final late-news window.')
                return None, None
            if not scoring_receipt or not binding['model_revision']:
                st.caption('Capture requires a verified model revision and a reproducible score receipt.')
                return None, None
            attested = st.checkbox('Use reviewed minutes as conditional on playing for this capture',
                                   key='component_shadow_minutes_' + binding['contest_sha256'])
            if st.button('Freeze production-rate shadow', disabled=not attested, key='freeze_component_shadow'):
                try:
                    capture_time = clock()
                    if not _before_final_window(capture_time, tips):
                        raise ValueError('The final late-news window has started.')
                    raw = _freeze(scored, rotation_rows, solver_pool, slate=slate, as_of=capture_time,
                                  tips=tips, scoring_as_of=scoring_as_of, scoring_receipt=scoring_receipt,
                                  binding=binding, settings=settings, files=files)
                    if not _before_final_window(clock(), tips):
                        raise ValueError('Capture crossed the final late-news window.')
                except (ValueError, TypeError, KeyError) as exc:
                    st.warning(f'Production-rate capture unavailable. {exc}')
                    return None, None
        if raw is not None:
            try:
                receipt = json.loads(raw)
                for field in ('contest_id', 'slate_date', 'contest_sha256', 'daily_sha256'):
                    if receipt[field] != binding[field]:
                        raise ValueError('Saved production-rate shadow belongs to different original inputs.')
                cohort = pd.DataFrame(receipt['forecasts']).set_index('fanduel_id')
                if not cohort.index.is_unique or set(cohort.index) != set(scored.fanduel_id):
                    raise ValueError('Saved production-rate shadow has different contest IDs.')
                cohort = cohort[[*SUMMARY_FIELDS, 'daily_points', 'daily_minutes',
                                 'reviewed_points', 'reviewed_minutes']]
            except (ValueError, TypeError, KeyError, AttributeError) as exc:
                st.warning(f'Saved production-rate receipt unavailable. {exc}')
                return raw, None
            supported = int(cohort.shadow_component_conditional_fd.notna().sum())
            st.caption(f'{supported}/{len(cohort)} contest players supported at {receipt["captured_at"]}. '
                       f'Saved scenario: {receipt["scenario"]}.')
            st.download_button('Download frozen production-rate receipt', raw, ARTIFACT,
                               'application/json', on_click='ignore')
    if cohort is not None:
        cohort = cohort.rename(columns={name: 'shadow_component_' + name for name in
                                       ('daily_points', 'daily_minutes', 'reviewed_points', 'reviewed_minutes')})
    return raw, cohort
