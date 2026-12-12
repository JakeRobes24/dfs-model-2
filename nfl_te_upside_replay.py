"""Chronological opportunity and scoring-tail test for low-target NFL tight ends."""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
from statistics import mean

from nfl_joint_workload_efficiency import LIMIT, WEIGHTS, load

PRIOR_GAMES = 4
STRENGTHS = (2, 4, 8, 16, 32)
EVENTS = ('four_targets', 'six_receiving_fd')


def _events(row):
    fields = ('receptions', 'receiving_yards', 'receiving_tds')
    targets, catches, yards, tds = (row.targets, *(getattr(row, key) for key in fields))
    if (not all(isfinite(x) for x in (targets, catches, yards, tds))
            or not 0<=tds<=catches<=targets or (catches==0 and yards!=0)):
        return None
    receiving_fd = sum(getattr(row, field)*WEIGHTS[field] for field in fields)
    return dict(four_targets=bool(targets>=4), six_receiving_fd=bool(receiving_fd>=6))


def make_rows(teams, boxes):
    weeks = defaultdict(list)
    for (season, team, week), (game, _) in teams.items():
        weeks[season,team].append((week,game))
    for (game, team, pid), actual in boxes.items():
        if actual.position!='TE' or actual.offense_snaps<=0:
            continue
        recent = sorted((w,g) for w,g in weeks[actual.season,team] if w<actual.week)[-PRIOR_GAMES:]
        if len(recent)!=PRIOR_GAMES:
            continue
        history = [boxes.get((g,team,pid)) for _,g in recent]
        if any(r is None or r.position!='TE' or r.offense_snaps<=0 for r in history):
            continue
        targets = mean(r.targets for r in history)
        if not 0<=targets<=3:
            continue
        past = [_events(r) for r in history]
        observed = _events(actual)
        if observed is None or any(x is None for x in past):
            continue
        yield dict(season=int(actual.season), week=int(actual.week), game=game, team=team, id=pid,
                   previous_average_targets=targets, prior_games=[g for _,g in recent],
                   past_events={k:sum(r[k] for r in past) for k in EVENTS}, actual=observed)


def _grade(rows, event, forecast):
    weeks = defaultdict(list)
    probabilities = []
    for r in rows:
        p = forecast(r)
        probabilities.append(p)
        weeks[r['week']].append((p-r['actual'][event])**2)
    return dict(n=len(rows), games=len({r['game'] for r in rows}), weeks=len(weeks),
                events=sum(r['actual'][event] for r in rows), forecast_mean=mean(probabilities),
                equal_week_brier=mean(mean(values) for values in weeks.values()))


def replay(rows, earlier, later):
    if earlier>=later:
        raise ValueError('Fit season must precede testing')
    ref = [r for r in rows if r['season']==earlier and r['week']<=12]
    fit = [r for r in rows if r['season']==earlier and r['week']>12]
    test = [r for r in rows if r['season']==later]
    if min(map(len,(ref,fit,test)))<50:
        raise ValueError('Insufficient matched player-games')
    results = {}
    for event in EVENTS:
        base = mean(r['actual'][event] for r in ref)
        def shrunk(strength):
            return lambda row:(row['past_events'][event]+strength*base)/(PRIOR_GAMES+strength)
        strength = min(STRENGTHS, key=lambda k:(_grade(fit,event,shrunk(k))['equal_week_brier'], -k))
        results[event] = dict(reference_rate=base, fitted_strength=strength,
                              held_out={name:_grade(test,event,forecast) for name,forecast in {
                                  'flat':lambda _:base, 'shrunk':shrunk(strength)}.items()})
    return dict(reference_season=earlier, evaluation_season=later, reference_rows=len(ref),
                fitting_rows=len(fit), evaluations=results)


def run(older, recent):
    summaries, data = [], []
    for root, earlier, later in ((older,2023,2024),(recent,2025,2026)):
        provenance, teams, _, boxes, _ = load(root,limits={y:LIMIT.get(y,18) for y in (earlier,later)})
        rows = list(make_rows(teams, boxes))
        summaries.append(dict(input_sha256={k:v['sha256'] for k,v in provenance.items()},
                              **replay(rows,earlier,later)))
        data.append(rows)
    return dict(research_only=True, summaries=summaries), data


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('older','recent','output'):
        parser.add_argument('--'+name,required=True,type=Path)
    args = parser.parse_args()
    summary, rows = run(args.older,args.recent)
    forecast_sha = sha256(json.dumps(rows,allow_nan=False,sort_keys=True).encode()).hexdigest()
    args.output.write_text(json.dumps(dict(summary,cohort_sha256=forecast_sha),indent=2,allow_nan=False)+'\n')
