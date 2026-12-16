"""Freeze season-scale component transfer before tip, with no live score changes.

Uses fixed pooled reference because official history lacks comparable historical
position labels in legacy captures. The opt-in position challenger uses the
archived position references and a verified six-game window.
"""
from collections import Counter, defaultdict
from datetime import date, timedelta
import json
import math
import numpy as np
import pandas as pd
from nba_window_shadow import _capture_day,_row_predictions
from nba_component_history import _day, _number
from nba_distribution_review import bounded, timestamp
from nba_season_component_core import predict,WEIGHTS
from slate_import import contest_player_keys, player_key

DECLARED=date(2026,11,30)
VERSION='2026-11-30-season-component-pooled-v1'
REFERENCE={'ALL':{'n':4515,'rates':{'points':0.49088379153314216,'rebounds':0.17862202732332602,'assists':0.1122280317085512,'steals':0.034491482543430596,'blocks':0.018848035081801315,'turnovers':0.057809074042840275,'opp':0.42045876201720356},'conversion':1.1674956877532192}}
STRENGTHS=dict(zip(WEIGHTS,(30,60,30,240,30,120)))

# Frozen from the November 30 season replay summary.json, result.reference.
POSITION_REFERENCE = {
    **REFERENCE,
    'F': {'n': 1583, 'rates': {'points': 0.48775823397473733, 'rebounds': 0.19116987368669577,
          'assists': 0.08948176130326999, 'steals': 0.03163735096210601, 'blocks': 0.020587888088773463,
          'turnovers': 0.055672293707944756, 'opp': 0.41822122535710066}, 'conversion': 1.1662684828065866},
    'C': {'n': 641, 'rates': {'points': 0.5067655236329935, 'rebounds': 0.30435588507877664,
          'assists': 0.09607661414890331, 'steals': 0.02885387704664813, 'blocks': 0.039604572134692616,
          'turnovers': 0.059932035835650294, 'opp': 0.4052072907012666}, 'conversion': 1.2506327878651111},
    'G': {'n': 2271, 'rates': {'points': 0.4896956485285487, 'rebounds': 0.134937536681479,
          'assists': 0.13312651966127273, 'steals': 0.03803135742433135, 'blocks': 0.011972834744696906,
          'turnovers': 0.05900897124172046, 'opp': 0.4266179257147648}, 'conversion': 1.1478553033328407},
}
POSITION_VERSION = '2026-11-30-season-component-position-v1'
POSITION_FIELDS = tuple('shadow_component_' + field for field in (
    'version', 'support', 'captured_at', 'tip', 'scenario', 'minutes', 'minutes_basis',
    'rate_fd', 'conditional_fd', 'p_play', 'unconditional_fd', 'components_json', 'inputs_json',
))
BOX_STATS = {**{key: key for key in WEIGHTS}, 'rebounds': 'reboundsTotal',
             'fga': 'fieldGoalsAttempted', 'fta': 'freeThrowsAttempted'}


def _timed_input(record, cutoff, *, verified_final=False):
    retrieved = timestamp(record.get('retrieved_at'))
    published = timestamp(record.get('published_at'))
    effective = published
    if verified_final and record.get('published_at') in (None, '') and (
            record.get('effective_basis') == 'verified_final_observation'):
        effective = timestamp(record.get('effective_at'))
    if effective is None or retrieved is None or not effective <= retrieved <= cutoff:
        return None
    return effective


def _position_window(rows, slate, cutoff):
    """Validate the six immediately prior scheduled appearances and their chronology."""
    if len(rows) != 6 or {row.get('prior_team_game_rank') for row in rows} != set(range(1, 7)):
        raise ValueError('Need six complete prior scheduled games')
    rows = sorted(rows, key=lambda row: row['prior_team_game_rank'], reverse=True)
    days = [_day(row['game_date']) for row in rows]
    ids = [str(row.get('game_id') or '') for row in rows]
    players = {str(row.get('nba_id') or '') for row in rows}
    if (days != sorted(set(days)) or any(not slate - timedelta(days=40) <= day < slate for day in days)
            or len(players) != 1 or not next(iter(players)).isdigit() or len(set(ids)) != 6
            or any(len(gid) != 10 or not gid.isdigit() or not gid.startswith('002') for gid in ids)):
        raise ValueError('Prior games or identity could not be verified')
    prior = dict.fromkeys((*WEIGHTS, 'opp', 'm'), 0.0)
    observations = []
    for row, day, gid in zip(rows, days, ids, strict=True):
        source = row.get('source')
        game = row.get('game')
        effective = _timed_input(row, cutoff, verified_final=True)
        minutes = row.get('minutes')
        stats = {name: row.get(field) for name, field in BOX_STATS.items()}
        if (not isinstance(source, str) or not source.startswith('https://www.nba.com/game/')
                or not source.endswith(f'-{gid}/box-score') or not isinstance(game, str)
                or len(set(game.split('@'))) != 2 or row['team'] not in game.split('@')
                or effective is None or effective.tz_convert('America/New_York').date() < day
                or not _number(minutes, 5, 98)
                or any(not _number(value, 0, 150) or value != int(value) for value in stats.values())):
            raise ValueError('Incomplete, mistimed or unverified prior box evidence')
        opportunity = stats['fga'] + .44 * stats['fta']
        if not opportunity and stats['points']:
            raise ValueError('Prior scoring has no recorded shot attempts')
        for key in WEIGHTS:
            prior[key] += stats[key]
        prior['opp'] += opportunity
        prior['m'] += minutes
        observations.append(dict(
            game_id=gid, game=game, game_date=day.isoformat(), rank=row['prior_team_game_rank'],
            team=row['team'], player=row['player'], nba_id=row['nba_id'], source=source,
            published_at=row.get('published_at') or None, effective_at=effective.isoformat(),
            effective_basis='provider_publication' if row.get('published_at') else 'verified_final_observation',
            retrieved_at=timestamp(row['retrieved_at']).isoformat(), minutes=minutes, stats=stats,
            position=row.get('position'), started=row.get('started'),
        ))
    if not prior['opp']:
        raise ValueError('No verified prior shot opportunities')
    return prior, observations


def _scenario_input(records, cutoff, scenario, field, *, basis, bounds):
    if len(records) != 1:
        return None
    record = records[0]
    effective = _timed_input(record, cutoff)
    value = bounded(record.get(field), *bounds)
    if (record.get(field + '_basis') != basis or record.get('scenario') != scenario or value is None
            or effective is None or effective < cutoff - pd.Timedelta(hours=6)
            or not str(record.get('source') or '').strip()):
        return None
    return dict(source=record['source'], published_at=effective.isoformat(),
                retrieved_at=timestamp(record['retrieved_at']).isoformat(), scenario=scenario,
                **{field: value, field + '_basis': basis})


def attach_position_component_shadow(pool, rotations, *, slate, as_of, tips, workload=(),
                                     scenario='standard', availability=()):
    """Freeze a full-pool, pre-tip rate challenger without modifying incumbent values."""
    required = {'fanduel_id', 'fanduel_name', 'game', 'team', 'eligible', 'adjusted_minutes'}
    if (type(slate) is not date or scenario not in {'standard', 'questionable_active'}
            or not required <= set(pool) or pool.fanduel_id.isna().any() or not pool.fanduel_id.is_unique):
        raise ValueError('Component research requires an exact slate, scenario and unique contest pool')
    cutoff = timestamp(as_of)
    game_tips = {game: timestamp(tips.get(game)) for game in pool.game.unique()}
    before_tip = bool(game_tips) and cutoff is not None and all(
        tip is not None and cutoff < tip and tip.tz_convert('America/New_York').date() == slate
        for tip in game_tips.values())
    pool_rows = list(pool.itertuples())
    pool_ids = set(pool.fanduel_id)
    aliases = [contest_player_keys(row.fanduel_name, row.fanduel_id, team=row.team, game=row.game) for row in pool_rows]
    counts = Counter((row.team, alias) for row, names in zip(pool_rows, aliases) for alias in names)
    boxes, minutes_by_id, probability_by_id = defaultdict(list), defaultdict(list), defaultdict(list)
    for record in rotations:
        if record.get('prior_team_game_rank') in range(1, 7):
            boxes[record.get('team'), player_key(record.get('player') or '')].append(record)
    for records, index in ((workload, minutes_by_id), (availability, probability_by_id)):
        for record in records:
            if record.get('fanduel_id') in pool_ids:
                index[record['fanduel_id']].append(record)
    histories = [[box for alias in names for box in boxes[row.team, alias]]
                 for row, names in zip(pool_rows, aliases)]
    owners = Counter(nba_id for history in histories for nba_id in {str(box.get('nba_id')) for box in history})
    output = []
    for row, names, history in zip(pool_rows, aliases, histories):
        tip = game_tips[row.game]
        result = dict(version=POSITION_VERSION, captured_at=cutoff.isoformat() if cutoff is not None else None,
                      tip=tip.isoformat() if tip is not None else None, scenario=scenario)
        output.append(result)
        if not before_tip:
            result['support'] = 'A verified simultaneous pre-tip capture is required'
            continue
        status = str(getattr(row, 'prelock_status', '')).casefold()
        probability = _scenario_input(probability_by_id[row.fanduel_id], cutoff, scenario, 'p_play',
                                      basis='unconditional_play_probability', bounds=(0, 1))
        p_play = probability['p_play'] if probability is not None else None
        inputs = dict(status=status, starter=str(getattr(row, 'prelock_starter', '')), availability=probability)
        result.update(p_play=p_play, inputs_json=json.dumps(inputs, sort_keys=True, allow_nan=False))
        if (str(row.eligible).casefold() != 'true' or status in {'out', 'inactive', 'suspended', 'doubtful'}
                or str(getattr(row, 'questionable_hold', '')).casefold() == 'true'
                or (status == 'questionable' and scenario != 'questionable_active')):
            result['support'] = 'Availability or eligibility hold'
            continue
        minutes = _scenario_input(minutes_by_id[row.fanduel_id], cutoff, scenario, 'minutes',
                                  basis='conditional_on_playing', bounds=(0, 60))
        if (minutes is None or not minutes['minutes'] > 0
                or bounded(row.adjusted_minutes, 0, 60) != minutes['minutes']):
            result['support'] = 'Need explicit conditional incumbent minutes for this scenario'
            continue
        result.update(minutes=minutes['minutes'], minutes_basis=minutes['minutes_basis'])
        inputs['workload'] = minutes
        result['inputs_json'] = json.dumps(inputs, sort_keys=True, allow_nan=False)
        if any(counts[row.team, name] != 1 for name in names) or any(
                owners[str(box.get('nba_id'))] != 1 for box in history):
            result['support'] = 'Ambiguous prior player identity'
            continue
        try:
            prior, observations = _position_window(history, slate, cutoff)
            position = observations[-1]['position']
            position = position if isinstance(position, str) and position in POSITION_REFERENCE else 'ALL'
            components = predict(dict(prior=prior, minutes=minutes['minutes'], position=position),
                                 POSITION_REFERENCE, STRENGTHS, factorized=True,
                                 shot_weight=30, conversion_weight=120)
            fd = sum(components[key] * weight for key, weight in WEIGHTS.items())
        except (ValueError, KeyError, TypeError, OverflowError) as exc:
            result['support'] = str(exc)
            continue
        result.update(support='supported', conditional_fd=fd, rate_fd=fd / minutes['minutes'],
                      unconditional_fd=fd * p_play if p_play is not None else None,
                      components_json=json.dumps(components, sort_keys=True, allow_nan=False),
                      inputs_json=json.dumps(dict(inputs, reference_position=position, history=observations),
                                             sort_keys=True, allow_nan=False))
    added = pd.DataFrame(output, index=pool.index).add_prefix('shadow_component_').reindex(columns=POSITION_FIELDS)
    return pool.assign(**{column: added[column].to_numpy() for column in POSITION_FIELDS})
POLICIES={
    'Season component transfer — personal':'shadow_season_personal_fd',
    'Season component transfer — pooled':'shadow_season_pooled_fd',
    'Season component transfer — factorized':'shadow_season_factorized_fd',
}
FROZEN_FIELDS=('shadow_season_version','shadow_season_captured_at','shadow_season_components_json',*POLICIES.values())

def _forecast(row,day):
    if _row_predictions(row,day) is None:return None
    try:
        logs=json.loads(row.shadow_hw_history_json)[-6:]
        prior={k:sum(r['reboundsTotal' if k=='rebounds' else k] for r in logs) for k in WEIGHTS}
        prior['m']=sum(r['minutes'] for r in logs)
        prior['opp']=sum(r['fieldGoalsAttempted']+.44*r['freeThrowsAttempted'] for r in logs)
        # Identical pre-tip reviewed minutes, to isolate rate effects.
        inputs=dict(prior=prior,minutes=float(row.adjusted_minutes),position='ALL')
        forecasts=[predict(inputs,REFERENCE,dict.fromkeys(WEIGHTS,0)),
                   predict(inputs,REFERENCE,STRENGTHS),
                   predict(inputs,REFERENCE,STRENGTHS,factorized=True,shot_weight=30,conversion_weight=120)]
        totals=[sum(p[k]*w for k,w in WEIGHTS.items()) for p in forecasts]
        if not all(math.isfinite(x) and 0<x<=150 for x in totals):return None
        details=json.dumps(dict(zip(('personal','pooled','factorized'),forecasts)),sort_keys=True,separators=(',',':'),allow_nan=False)
        return (details,*totals)
    except (ValueError,TypeError,KeyError,OverflowError,AttributeError):return None

def freeze_season_components(frame):
    day=_capture_day(frame)
    out=frame.copy()
    if day is None or day<DECLARED:return out
    values=[_forecast(r,day) or (None,)*4 for r in frame.itertuples()]
    out['shadow_season_version']=VERSION
    out['shadow_season_captured_at']=out.replay_captured_at_utc
    for i,k in enumerate(FROZEN_FIELDS[2:]):out[k]=[v[i] for v in values]
    return out

def compare_frozen_season_components(frame):
    reports=[{'Policy':p,'Paired players':0} for p in POLICIES]
    required={*FROZEN_FIELDS,'verified_outcome','nba_source','actual_points','actual_minutes','daily_points'}
    if not required<=set(frame):return pd.DataFrame(reports)
    frame=frame.reset_index(drop=True)
    day=_capture_day(frame)
    if day is None or day<DECLARED:return pd.DataFrame(reports)
    expected=freeze_season_components(frame)
    cols=list(POLICIES.values())
    n=frame[['daily_points','adjusted_fd_points','actual_points','actual_minutes',*cols]].apply(pd.to_numeric,errors='coerce')
    eligible=frame.eligible.astype(str).str.lower().eq('true')
    base=(eligible & frame.verified_outcome.eq('played') & frame.nba_source.fillna('').astype(str).str.strip().ne('') & n.actual_minutes.between(10,60) & np.isfinite(n[['daily_points','adjusted_fd_points','actual_points']]).all(axis=1))
    supported=(eligible & frame.shadow_season_version.eq(VERSION) & frame.shadow_season_captured_at.map(timestamp).notna() & frame.shadow_season_captured_at.map(timestamp).eq(frame.replay_captured_at_utc.map(timestamp)) & frame.shadow_season_components_json.eq(expected.shadow_season_components_json))
    for k in cols:supported &= np.isfinite(n[k]) & np.isclose(n[k],pd.to_numeric(expected[k],errors='coerce'),rtol=1e-9,atol=1e-8)
    sample=n.loc[base & supported]
    for report,k in zip(reports,cols):
        report.update({'Eligible pre-tip players':int(eligible.sum()),'Frozen supported players':int(supported.sum()),'Eligible played with baseline':int(base.sum()),'Paired players':len(sample)})
        if len(sample):
            err=sample[k]-sample.actual_points
            incumbent=(sample.adjusted_fd_points-sample.actual_points).abs()
            report.update({'DAILY MAE':(sample.daily_points-sample.actual_points).abs().mean(),'Reviewed MAE':incumbent.mean(),'Shadow MAE':err.abs().mean(),'MAE improvement vs reviewed':(incumbent-err.abs()).mean(),'Shadow bias':err.mean()})
    return pd.DataFrame(reports)
