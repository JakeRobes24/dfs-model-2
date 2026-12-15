"""Evaluate shot-location shrinkage against exact historical box counts."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from statistics import mean
from zipfile import ZipFile

import numpy as np
import pandas as pd

GRID = (0,10,20,40,80,160,320,640)
VOLUME_GRID = (0.,.25,.5,.75,1.)
CUTOFF = '2026-12-01'
SEASONS = (2026,2027)


def archive_inputs(path, fingerprint):
    with path.open('rb') as stream:
        if path.stat().st_size > 32_000_000:
            raise ValueError('Oversized shot archive')
        if sha256(stream.read()).hexdigest() != fingerprint:
            raise ValueError('Shot archive fingerprint mismatch')
        with ZipFile(stream) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)):
                raise ValueError('Duplicate shot archive paths')
            if archive.getinfo('capture-receipt.json').file_size > 256_000:
                raise ValueError('Oversized capture receipt')
            receipt = json.loads(archive.read('capture-receipt.json'))
            if receipt['errors']:
                raise ValueError('Incomplete source capture')
            raw = {}
            for name,meta in receipt['provenance'].items():
                member = archive.getinfo(name)
                if not 0 < member.file_size == meta['bytes'] <= 32_000_000:
                    raise ValueError(f'Shot member size mismatch: {name}')
                data = archive.read(name)
                if sha256(data).hexdigest() != meta['sha256']:
                    raise ValueError(f'Shot member digest mismatch: {name}')
                raw[name] = data
    return raw, receipt


def bucket_shots(shots):
    """Use basket distance from the published ESPN frame. Exclude free throws."""
    result = shots.loc[~shots.type_text.fillna('').str.contains(r'free\s+throw',case=False,regex=True)].copy()
    x,y = result.coordinate_x, result.coordinate_y
    distance = np.hypot(41.75-x.abs(),y)
    zone = np.searchsorted([4,10,16,22,27],distance,side='right')
    valid = (x.abs().le(47) & y.abs().le(25) &
             result.scoring_play.isin([True,False]) &
             ((result.scoring_play.eq(True) & result.score_value.isin([2,3])) |
              (result.scoring_play.eq(False) & result.score_value.eq(0))))
    result['zone'] = np.where(valid,zone,-1)
    # For recorded heaves the nearest basket convention is invalid.
    result.loc[valid & result.type_text.str.contains('heave',case=False,na=False),'zone'] = 6
    result['made'] = result.scoring_play.eq(True)
    return result


def reconciled_games(raw, season, cutoff):
    def csv(name, cols):
        return pd.read_csv(BytesIO(raw[f'espn_boxes/{name}_{season}.csv']),usecols=cols)

    final = csv('nba_schedule',['game_id','season','season_type','game_date','away_id','home_id','status_type_completed'])
    final = final.loc[final.season.eq(season) & final.season_type.eq(2) & final.game_date.lt(cutoff)].copy()
    if not final.game_id.is_unique:
        raise ValueError('Duplicate schedule game')
    schedule = defaultdict(list)
    for r in final.sort_values(['game_date','game_id']).itertuples():
        for team in (r.away_id,r.home_id):
            schedule[team].append(r.game_id)
    eligible = {r.game_id:(r.game_date,r.away_id,r.home_id) for r in final.itertuples()
                if r.status_type_completed is True}
    boxes = csv('player_box',['game_id','team_id','athlete_id','minutes','did_not_play',
                            'field_goals_attempted','field_goals_made'])
    boxes = boxes.loc[boxes.game_id.isin(eligible) & boxes.did_not_play.eq(False) & boxes.minutes.gt(0)]
    cols = ['game_id','team_id','athlete_id_1','season','type_text','coordinate_x','coordinate_y','scoring_play','score_value']
    shots = pd.read_parquet(BytesIO(raw[f'espn_shots/shots_{season}.parquet']),columns=cols)
    shots = bucket_shots(shots.loc[shots.game_id.isin(eligible) & shots.season.eq(season)])
    shots_by_id = {k:g for k,g in shots.groupby(['game_id','team_id','athlete_id_1'])}
    player_rows = []
    excluded = Counter()
    dup = boxes.duplicated(['game_id','team_id','athlete_id'],keep=False)
    excluded['duplicate_box_identity'] = int(dup.sum())
    for p in boxes.loc[~dup].itertuples():
        day,away,home = eligible[p.game_id]
        if p.team_id not in (away,home) or pd.isna(p.athlete_id):
            excluded['wrong_team_or_player'] += 1
            continue
        key = (p.game_id,p.team_id,p.athlete_id)
        events = shots_by_id.get(key)
        n, made = (0,0) if events is None else (len(events),int(events.made.sum()))
        if (n,made)!=(p.field_goals_attempted,p.field_goals_made):
            excluded['shot_count_mismatch'] += 1
            continue
        if events is not None and events.zone.lt(0).any():
            excluded['invalid_location_or_result'] += 1
            continue
        attempts = [0]*7 if events is None else np.bincount(events.zone,minlength=7).tolist()
        makes = [0]*7 if events is None else np.bincount(events.loc[events.made,'zone'].to_numpy(dtype=int),minlength=7).tolist()
        player_rows.append(dict(day=day,game=int(p.game_id),team=int(p.team_id),player=int(p.athlete_id),
                                attempts=attempts,makes=makes,minutes=float(p.minutes)))
    report = dict(final_games=len(eligible),played_box_rows=len(boxes),matched_player_games=len(player_rows),
                  matched_shots=sum(sum(r['attempts']) for r in player_rows),
                  scope_last_matched_date=max((r['day'] for r in player_rows),default=None),
                  exclusions=dict(excluded))
    return player_rows,schedule,report


def forecasts(rows, schedule):
    sequences = {team:{g:i for i,g in enumerate(games)} for team,games in schedule.items()}
    league = np.zeros((2,7),dtype=np.int64)
    totals = defaultdict(lambda:np.zeros((2,7),dtype=np.int64))
    history = defaultdict(dict)
    output = []
    by_day=defaultdict(list)
    for row in rows:
        by_day[row['day']].append(row)
    for day,group in sorted(by_day.items()):
        for row in group:
            team, player = row['team'],row['player']
            index = sequences[team][row['game']]
            prior = [history[team,player].get(i) for i in range(index-4,index)]
            if None in prior:
                continue
            counts = np.array([p['attempts'] for p in prior])
            tries = counts.sum(axis=0)
            reference = league-totals[player]
            if tries.sum()<4 or reference[0].sum()<500:
                continue
            league_rate = reference[1].sum()/reference[0].sum()
            by_zone = (reference[1]+30*league_rate)/(reference[0]+30)
            output.append(dict(day=day,game=row['game'],player=player,team=team,
                               actual_makes=sum(row['makes']),actual_attempts=sum(row['attempts']),
                               prior_makes=sum(sum(p['makes']) for p in prior),prior_attempts=int(tries.sum()),
                               forecast_attempts=float(tries.sum()/4),recent_attempts=float(counts[-2:].sum()/2),
                               league_rate=float(league_rate),location_rate=float(tries.dot(by_zone)/tries.sum())))
        # No same-date observations enter any forecast, including league priors.
        for row in group:
            player,team = row['player'],row['team']
            value = np.array([row['attempts'],row['makes']])
            totals[player] += value
            league += value
            history[team,player][sequences[team][row['game']]]=row
    return output


def score(rows, volume_weight, prior, strength):
    dates = defaultdict(list)
    for r in rows:
        n = r['forecast_attempts']+volume_weight*(r['recent_attempts']-r['forecast_attempts'])
        p = (r['prior_makes']+strength*r[prior])/(r['prior_attempts']+strength)
        dates[r['day']].append((abs(n-r['actual_attempts']),abs(n*p-r['actual_makes']),
                                abs(r['actual_attempts']*p-r['actual_makes'])))
    return dict(n=len(rows),dates=len(dates),
                **{name:mean(mean(row[i] for row in group) for group in dates.values()) for i,name in enumerate(
                    ('fga_mae','fgm_mae','conditional_fgm_mae'))})


def evaluate(train, holdout):
    if len(train)<100 or len(holdout)<100 or max(r['day'] for r in train)>=min(r['day'] for r in holdout):
        return {'status':'insufficient_chronological_support','train':len(train),'holdout':len(holdout)}
    volume_weight = min(VOLUME_GRID,key=lambda w:(score(train,w,'league_rate',0)['fga_mae'],w))
    strengths = {k:min(GRID,key=lambda w:(score(train,0,k,w)['fgm_mae'],w))
                 for k in ('league_rate','location_rate')}
    policies = {'personal_four':(0,'league_rate',0),
                'league_shrinkage':(0,'league_rate',strengths['league_rate']),
                'location_shrinkage':(0,'location_rate',strengths['location_rate']),
                'location_and_recent_volume':(volume_weight,'location_rate',strengths['location_rate'])}
    return {'status':'historical_research_only','volume_weight':volume_weight,'strengths':strengths,
            'train':{k:score(train,*v) for k,v in policies.items()},
            'holdout':{k:score(holdout,*v) for k,v in policies.items()}}


def audit_official_chart(raw, path, fingerprint):
    with path.open('rb') as stream:
        if path.stat().st_size > 8_000_000 or sha256(stream.read()).hexdigest() != fingerprint:
            raise ValueError('Official counting archive fingerprint mismatch')
        with ZipFile(stream) as archive:
            if archive.getinfo('normalized.json').file_size > 8_000_000:
                raise ValueError('Oversized official counting records')
            normalized = pd.DataFrame(json.loads(archive.read('normalized.json')))
    keys = ['game_id','nba_id','team_id']
    if not len(normalized) or normalized.duplicated(keys).any():
        raise ValueError('No unique final official count observations')
    normalized.nba_id = normalized.nba_id.astype(str)
    cols = ['game_id','person_id','team_id','shot_result','shot_value','shot_distance']
    events = pd.read_parquet(BytesIO(raw['nba_shots/shots_2027.parquet']),columns=cols)
    events = events[events.game_id.isin(normalized.game_id)].copy()
    events['nba_id'] = events.person_id.astype(str)
    events['made'] = events.shot_result.eq('Made')
    events['valid'] = (events.shot_result.isin(['Made','Missed']) &
                       events.shot_value.isin([2,3]) & events.shot_distance.between(0,94))
    grouped = events.groupby(keys).agg(chart_makes=('made','sum'),chart_attempts=('made','size'),
                                      valid=('valid','all')).reset_index()
    paired = normalized.merge(grouped,on=keys,how='left',validate='one_to_one')
    matched = (paired.chart_makes.eq(paired.field_goals) & paired.chart_attempts.eq(paired.shots)
               & paired.valid.eq(True))
    return dict(counting_archive_sha256=fingerprint,final_games=int(normalized.game_id.nunique()),
                official_players=len(paired),exact_positive_shooters=int(matched.sum()),
                positive_shooters=int(paired.shots.gt(0).sum()),
                matched_attempts=int(paired.loc[matched,'shots'].sum()),
                zero_attempt_players=int(paired.shots.eq(0).sum()),
                coverage_by_game={str(g):dict(official_positive=int(f.shots.gt(0).sum()),
                                              exact_positive=int(matched.loc[f.index].sum()))
                                  for g,f in paired.groupby('game_id')})


def main(archive, fingerprint, output, official_archive=None, official_sha=None):
    raw,receipt = archive_inputs(archive,fingerprint)
    charts = {}
    support = {}
    for season in SEASONS:
        rows,schedule,support[season]=reconciled_games(raw,season,CUTOFF)
        charts[season]=forecasts(rows,schedule)
    output.mkdir(parents=True,exist_ok=True)
    report = dict(research_only=True,archive_sha256=fingerprint,cutoff_exclusive=CUTOFF,
                  source_schemas=receipt['schemas'],coverage=support,
                  results=evaluate(charts[2026],charts[2027]),
                  warning='ESPN shot locations and counting boxes. No defender spacing or official xFG. Historical support only.')
    if official_archive is not None:
        report['official_nba_chart_crosscheck'] = audit_official_chart(raw,official_archive,official_sha)
    (output/'summary.json').write_text(json.dumps(report,indent=2,allow_nan=False)+'\n')
    (output/'matched.json').write_text(json.dumps(charts,allow_nan=False))
    print(json.dumps(report,indent=2,allow_nan=False))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    parser.add_argument('--sha256',required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--official-counting-archive',type=Path)
    parser.add_argument('--official-counting-sha256')
    args = parser.parse_args()
    if not re.fullmatch(r'[0-9a-f]{64}',args.sha256):
        parser.error('Require the exact independently recorded archive SHA-256')
    if args.official_counting_archive is not None or args.official_counting_sha256 is not None:
        if args.official_counting_archive is None or not re.fullmatch(r'[0-9a-f]{64}',args.official_counting_sha256 or ''):
            parser.error('Provide both official counting archive and its SHA-256')
    main(args.archive,args.sha256,args.output,args.official_counting_archive,args.official_counting_sha256)
