"""Freeze and grade the fixed six-game NBA participation and minutes challenger."""
from collections import Counter, defaultdict
from datetime import date, timedelta
import json
from math import isfinite
from statistics import mean

import numpy as np
import pandas as pd

from nba_hoopr_participation import production_prediction
from nba_window_shadow import _capture_day
from slate_import import contest_player_keys, player_key

DECLARED = date(2026,12,1)
VERSION = '2026-12-01-six-game-participation-v1'
POLICY = 'Fixed participation and played minutes (25%)'
STATS = {'points':1, 'reboundsTotal':1.2, 'assists':1.5, 'steals':3, 'blocks':3, 'turnovers':-1}
OUTPUTS = ('shadow_participation_probability','shadow_participation_played_minutes',
           'shadow_participation_expected_minutes','shadow_participation_rate',
           'shadow_participation_fd')
FROZEN_FIELDS = ('shadow_participation_history','shadow_participation_version',
                 'shadow_participation_captured_at',*OUTPUTS)


def valid_number(value, low, high):
    return type(value) in (int,float) and isfinite(value) and low <= value <= high


def attach_participation_inputs(pool, rotations, slate):
    """Retain six consecutive final team boxes and explicit player participation."""
    if pool.fanduel_id.isna().any() or not pool.fanduel_id.is_unique:
        raise ValueError('Participation history requires unique contest IDs')
    groups = defaultdict(list)
    for row in rotations:
        rank = row.get('prior_team_game_rank')
        if type(rank) is int and 1<=rank<=6:
            groups[row['team'],rank].append(row)
    verified = {}
    for (team,rank), rows in groups.items():
        scopes = {(row['game_date'],row['game'],row['source']) for row in rows}
        if len(scopes)!=1 or any(not valid_number(row.get('minutes'),.001,60) for row in rows):
            continue
        day, game, source = next(iter(scopes))
        total = sum(row['minutes'] for row in rows)
        if (type(day) is not date or not slate-timedelta(days=30)<=day<slate
                or len(rows)<5 or min(abs(total-(240+25*k)) for k in range(6))>.50):
            continue
        playing = defaultdict(list)
        inactive_sets = []
        for row in rows:
            playing[player_key(row['player'])].append(row)
            inactive_sets.append(set(row.get('teammates_absent') or ()))
        if any(len(matches)!=1 for matches in playing.values()):
            continue
        explicit = set.intersection(*inactive_sets)-set(playing)
        verified[team,rank] = (day.isoformat(),game,source,playing,explicit)

    players = list(pool.itertuples())
    keys = [contest_player_keys(p.fanduel_name, p.fanduel_id, team=p.team, game=p.game) for p in players]
    users = Counter((p.team,alias) for p,aliases in zip(players,keys) for alias in aliases)

    def history(contest_player,aliases):
        if any(users[contest_player.team,a]>1 for a in aliases):
            return '[]'
        entries = []
        stable_ids = set()
        for rank in range(6,0,-1):
            box = verified.get((contest_player.team,rank))
            if box is None:
                return '[]'
            day, game, source, playing, inactive = box
            matches = list(aliases.intersection(playing))
            absent = aliases.intersection(inactive)
            if len(matches)==1 and not absent:
                row = playing[matches[0]][0]
                if any(not valid_number(row.get(field),0,150) for field in STATS):
                    return '[]'
                identity = str(row.get('nba_id',''))
                if not identity.isdigit():
                    return '[]'
                stable_ids.add(identity)
                entries.append(dict(day=day,game=game,source=source,nba_id=identity,played=True,
                    minutes=row['minutes'],fd=sum(row[k]*w for k,w in STATS.items())))
            elif not matches and len(absent)==1:
                entries.append(dict(day=day,game=game,source=source,nba_id=None,played=False,minutes=0.,fd=0.))
            else:
                return '[]'
        return json.dumps(entries,separators=(',',':')) if len(stable_ids)==1 else '[]'

    return pool.assign(shadow_participation_history=[history(p,k) for p,k in zip(players,keys)])


def forecast(row, day):
    if str(row.eligible).lower()!='true':
        return None
    try:
        six = json.loads(row.shadow_participation_history)
        dates = [date.fromisoformat(r['day']) for r in six]
        if len(six)!=6 or dates!=sorted(set(dates)) or any(not day-timedelta(days=30)<=d<day for d in dates):
            return None
        for r in six:
            if (row.team not in r['game'].split('@') or not r['source'].startswith('https://www.nba.com/game/')
                    or type(r['played']) is not bool or not valid_number(r['minutes'],0,60)
                    or not valid_number(r['fd'],-25,150)
                    or r['played']!=(r['minutes']>0) or (not r['played'] and r['fd']!=0)):
                return None
        active = [r for r in six if r['played']]
        ids = {r['nba_id'] for r in active}
        if len(ids)!=1 or not str(next(iter(ids))).isdigit():
            return None
        recent = [r['minutes'] for r in six[-2:] if r['played']]
        rates = dict(p6=len(active)/6,p2=len(recent)/2,played_minutes6=mean(r['minutes'] for r in active),
                     recent_played_minutes=mean(recent) if recent else None,
                     rate6=sum(r['fd'] for r in active)/sum(r['minutes'] for r in active))
        p,m,rate,points=production_prediction(rates,.25,.25,0)
        return p,m,p*m,rate,points
    except (AttributeError,KeyError,TypeError,ValueError,OverflowError):
        return None


def freeze_participation(frame):
    day = _capture_day(frame,FROZEN_FIELDS[:1])
    if day is None or day<DECLARED or FROZEN_FIELDS[0] not in frame:
        return frame.copy()
    values = [forecast(row,day) or (None,)*len(OUTPUTS) for row in frame.itertuples()]
    return frame.assign(shadow_participation_version=VERSION,
                        shadow_participation_captured_at=frame.replay_captured_at_utc,
                        **{key:[row[i] for row in values] for i,key in enumerate(OUTPUTS)})


def compare_participation(frame):
    required = {*FROZEN_FIELDS,'daily_points','daily_minutes','actual_points','actual_minutes',
                'adjusted_fd_points','adjusted_minutes','verified_outcome','nba_source'}
    if not required<=set(frame) or (day:=_capture_day(frame,FROZEN_FIELDS[:1])) is None or day<DECLARED:
        return pd.DataFrame()
    frozen = freeze_participation(frame)
    supported = frame.shadow_participation_version.eq(VERSION)
    eligible = frame.eligible.astype(str).str.lower().eq('true')
    supported &= (eligible & frame.shadow_participation_captured_at.eq(frame.replay_captured_at_utc))
    for key in OUTPUTS:
        current = pd.to_numeric(frame[key],errors='coerce')
        expected = pd.to_numeric(frozen[key],errors='coerce')
        supported &= np.isfinite(current) & np.isclose(current,expected,atol=1e-8,rtol=1e-9)
    baseline_fields = ['daily_points','daily_minutes','adjusted_fd_points','adjusted_minutes']
    values=frame[[*OUTPUTS,*baseline_fields,'actual_points','actual_minutes']].apply(pd.to_numeric,errors='coerce')
    resolved = frame.nba_source.fillna('').ne('')
    played = resolved & frame.verified_outcome.eq('played') & values.actual_minutes.gt(0) & np.isfinite(values.actual_points)
    dnp = resolved & frame.verified_outcome.eq('did_not_play')
    values.loc[dnp,['actual_points','actual_minutes']] = 0.
    baseline = eligible & np.isfinite(values[baseline_fields]).all(axis=1)
    report = []
    for label, subset in ((POLICY,played|dnp),(POLICY+' — played only',played)):
        full = baseline & subset
        selected = full & supported
        row = {'Policy':label,'Eligible pre-tip players':int(eligible.sum()),
               'Frozen supported players':int(supported.sum()),'Eligible played with baseline':int((baseline&played).sum()),
               'Eligible outcomes with baseline':int(full.sum()),'Paired players':int(selected.sum()),
               'Explicit DNP pairs':int((dnp&selected).sum())}
        sample = values.loc[selected]
        if len(sample):
            minute_col = OUTPUTS[1] if label.endswith('played only') else OUTPUTS[2]
            pred = sample[OUTPUTS[3]]*sample[OUTPUTS[1]] if label.endswith('played only') else sample[OUTPUTS[4]]
            reviewed = sample.adjusted_fd_points.sub(sample.actual_points).abs()
            err = pred.sub(sample.actual_points)
            row.update({'DAILY MAE':sample.daily_points.sub(sample.actual_points).abs().mean(),
                        'Reviewed MAE':reviewed.mean(),'Shadow MAE':err.abs().mean(),
                        'MAE improvement vs reviewed':(reviewed-err.abs()).mean(),'Shadow bias':err.mean(),
                        'DAILY minutes MAE':sample.daily_minutes.sub(sample.actual_minutes).abs().mean(),
                        'Reviewed minutes MAE':sample.adjusted_minutes.sub(sample.actual_minutes).abs().mean(),
                        'Shadow minutes MAE':sample[minute_col].sub(sample.actual_minutes).abs().mean()})
            if label==POLICY:
                row['Participation Brier'] = sample[OUTPUTS[0]].sub(played.loc[selected].astype(float)).pow(2).mean()
        report.append(row)
    return pd.DataFrame(report)
