"""Replay rim workload and shot-contest mix at common prior-only minutes or shots."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean

import pandas as pd

from nba_possession_validation import _scheduled_player_rows
from nba_tracking_challenge import tracked_box_rows

SPLIT = '2026-11-17'
WEIGHTS = (0, 20, 40, 80, 160)


def historical_rows(schedule, track_dir, traditional_dirs):
    rows, excluded, hashes = [], Counter(), {}
    for game in schedule:
        _, gid, _, _ = game
        box = next((d/f'{gid}-traditional.json' for d in traditional_dirs if (d/f'{gid}-traditional.json').is_file()),None)
        track = track_dir/f'{gid}.json'
        if not track.is_file() or box is None:
            excluded['missing_pair'] += 1
            continue
        raw, box_raw = track.read_bytes(), box.read_bytes()
        try:
            paired = tracked_box_rows(game,json.loads(raw),json.loads(box_raw))
        except (ValueError,TypeError,KeyError):
            excluded['incoherent_pair'] += 1
            continue
        rows.extend(paired)
        hashes[gid] = dict(tracking=sha256(raw).hexdigest(), traditional=sha256(box_raw).hexdigest())
    return pd.DataFrame(rows),dict(excluded),hashes


def make_forecasts(frame, schedule):
    rows = _scheduled_player_rows(frame, schedule)
    if rows.duplicated(['game_id','nba_id']).any():
        raise ValueError('Duplicate normalized tracking identities')
    out = defaultdict(list)
    rows = rows.sort_values(['date','game_id','nba_id'])
    preceding, personal = Counter(), defaultdict(Counter)
    band_totals, band_personal = defaultdict(Counter), defaultdict(Counter)
    history = defaultdict(list)
    for day, batch in rows.groupby('date',sort=True):
        for p in batch.itertuples():
            h=history[p.team,p.nba_id][-4:]
            if len(h)!=4 or [r.sequence for r in h]!=list(range(p.sequence-4,p.sequence)):
                continue
            ref=preceding-personal[p.nba_id]
            m=sum(r.minutes for r in h)
            if all(pd.notna(r.blocks) and pd.notna(r.defended_rim_attempts) for r in [*h,p]) and ref['minutes']>=100:
                band=_rim_band(sum(r.defended_rim_attempts for r in h)/m)
                group=band_totals[band]-band_personal[band,p.nba_id]
                if group['minutes']>=100:
                    out['blocks'].append(dict(date=day,game_id=p.game_id,nba_id=p.nba_id,actual=p.blocks,
                        volume=m/4,prior_n=m,prior_count=sum(r.blocks for r in h),
                        baseline_rate=ref['blocks']/ref['minutes'],tracking_rate=group['blocks']/group['minutes']))
            shooting=('shots','contested_shots','contested_makes','uncontested_makes')
            if (all(all(pd.notna(getattr(r,k)) for k in shooting) for r in [*h,p])
                    and ref['contested_shots']>=50 and ref['uncontested_shots']>=50):
                attempts=sum(r.shots for r in h)
                contested=sum(r.contested_shots for r in h)
                if attempts>=4:
                    share=contested/attempts
                    tracked=share*ref['contested_makes']/ref['contested_shots']
                    tracked+=(1-share)*ref['uncontested_makes']/ref['uncontested_shots']
                    out['field_goals'].append(dict(date=day,game_id=p.game_id,nba_id=p.nba_id,actual=p.field_goals,
                        volume=attempts/4,prior_n=attempts,prior_count=sum(r.field_goals for r in h),
                        baseline_rate=(ref['contested_makes']+ref['uncontested_makes'])/(ref['contested_shots']+ref['uncontested_shots']),
                        tracking_rate=tracked))
        for p in batch.itertuples():
            # Current observed rim looks establish the reference group for earlier
            # completed games only. A target's group uses its own prior four looks.
            if pd.notna(p.blocks) and pd.notna(p.defended_rim_attempts):
                b=_rim_band(p.defended_rim_attempts/p.minutes)
                stats={'minutes':p.minutes,'blocks':p.blocks}
                band_totals[b].update(stats)
                band_personal[b,p.nba_id].update(stats)
                preceding.update(stats)
                personal[p.nba_id].update(stats)
            if pd.notna(p.contested_makes) and pd.notna(p.uncontested_makes):
                stats={'contested_makes':p.contested_makes,'uncontested_makes':p.uncontested_makes,
                       'contested_shots':p.contested_shots,'uncontested_shots':p.shots-p.contested_shots}
                preceding.update(stats)
                personal[p.nba_id].update(stats)
            history[p.team,p.nba_id].append(p)
    return out


def _rim_band(rate):
    return int(rate>=.08)+int(rate>=.16)


def evaluate(rows):
    result={}
    for channel, pairs in rows.items():
        early=[r for r in pairs if r['date']<SPLIT]
        late=[r for r in pairs if r['date']>=SPLIT]
        if min(len(early),len(late))<40:
            result[channel]=dict(status='insufficient_support',early=len(early),late=len(late))
            continue
        def score(sample, rate, weight):
            errors=defaultdict(list)
            for r in sample:
                estimate=r['volume']*(r['prior_count']+weight*r[rate])/(r['prior_n']+weight)
                errors[r['date']].append(abs(estimate-r['actual']))
            return mean(mean(g) for g in errors.values())
        rates=('baseline_rate','tracking_rate')
        fits={k:min(WEIGHTS,key=lambda w:(score(early,k,w),w)) for k in rates}
        result[channel]=dict(early=len(early),late=len(late),dates=len({r['date'] for r in late}),
                    games=len({r['game_id'] for r in late}),fitted=fits,
                    baseline=score(late,rates[0],0), holdout={k:score(late,k,w) for k,w in fits.items()})
    return result


def run(schedule_raw, track_dir, traditional_dirs):
    schedule=json.loads(schedule_raw)
    rows, skipped, checks=historical_rows(schedule,track_dir,traditional_dirs)
    support={k:int(rows[k].notna().sum()) for k in ('touches','passes','defended_rim_attempts','contested_makes')}
    return dict(research_only=True, schedule_sha256=sha256(schedule_raw).hexdigest(),
                scheduled=len(schedule),joined_rows=len(rows),matched_games=len(checks),
                support=support,skipped=skipped,results=evaluate(make_forecasts(rows,schedule))), checks


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--schedule',type=Path,required=True)
    parser.add_argument('--tracking',type=Path,required=True)
    parser.add_argument('--traditional',type=Path,nargs='+',required=True)
    parser.add_argument('--output',type=Path,required=True)
    a=parser.parse_args()
    result, sources=run(a.schedule.read_bytes(),a.tracking,a.traditional)
    a.output.write_text(json.dumps(dict(result,source_sha256=sources),indent=2,allow_nan=False)+'\n')
