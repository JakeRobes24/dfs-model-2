"""Acquire and reconcile public PBP/FTN charting; research only."""
import argparse
import csv
import gzip
import io
import json
from collections import Counter, defaultdict
from pathlib import Path
import nfl_public_weekly_research as base
from nfl_snap_pressure_research import calendar, stat_index

READS={'0','1','2','CHK','DES','SD'}

def chart_index(raw,year,games):
    rows,fields=base.parse_csv(raw)
    req={'nflverse_game_id','nflverse_play_id','season','week','read_thrown'}
    if not req<=set(fields):raise ValueError('Missing FTN fields: '+','.join(sorted(req-set(fields))))
    result={};counts=Counter()
    for r in rows:
        if r['season']!=str(year):continue
        gid=r['nflverse_game_id'];week=int(r['week'])
        if gid not in games or games[gid][:2]!=(year,week):
            counts['outside_schedule']+=1;continue
        pid=base.num(r['nflverse_play_id'],integer=True,nonnegative=True)
        if pid is None:counts['missing_play_id']+=1;continue
        key=(gid,pid)
        if key in result:raise ValueError('Duplicate FTN play key')
        val=r['read_thrown'].strip().upper()
        if val in ('0.0','1.0','2.0'):val=val[0]
        if val not in READS:
            counts['unknown_or_blank_read']+=1;val=None
        result[key]=val
    return result,dict(counts)

def extract(raw,year,games,chart,*,include_kneels=False,include_td_locations=False):
    fields={'game_id','play_id','season','week','season_type','posteam','defteam','play_type',
            'rush_attempt','pass_attempt','two_point_attempt','yardline_100','rusher_player_id','receiver_player_id'}
    if include_td_locations:
        fields.update(('rush_touchdown','pass_touchdown'))
    reader=csv.DictReader(io.TextIOWrapper(gzip.GzipFile(fileobj=io.BytesIO(raw)),encoding='utf-8-sig'))
    if not fields<=set(reader.fieldnames or []):raise ValueError('Missing PBP fields: '+','.join(sorted(fields-set(reader.fieldnames or []))))
    out=defaultdict(Counter);seen=set();counts=Counter();seen_chart=set()
    for r in reader:
        if r['season_type']!='REG' or r['season']!=str(year):continue
        gid=r['game_id'];week=int(r['week'])
        if gid not in games:continue
        t,o=r['posteam'],r['defteam']
        if games[gid] not in ((year,week,t,o),(year,week,o,t)):continue
        play=base.num(r['play_id'],integer=True,nonnegative=True)
        if play is None:counts['missing_play_id']+=1;continue
        k=(gid,play)
        if k in seen:raise ValueError('Duplicate PBP play key')
        seen.add(k)
        if r['play_type'] in ('no_play','') or base.num(r['two_point_attempt'])==1:continue
        kneel=r['play_type']=='qb_kneel'
        if r['play_type'] not in ('run','pass') and not (include_kneels and kneel):continue
        yard=base.num(r['yardline_100'])
        # Officially attributed attempts only; no inferred identity or missing yardline zero.
        for metric,attempt,idfield in (('carries','rush_attempt','rusher_player_id'),('targets','pass_attempt','receiver_player_id')):
            if kneel and metric!='carries':continue
            if base.num(r[attempt])!=1:continue
            p=r[idfield]
            if not p or p in ('NA','null'):counts['missing_'+metric+'_identity']+=1;continue
            rec=out[gid,t,p];rec[metric]+=1
            if kneel:
                rec['kneels']+=1
                counts['attributed_kneels']+=1
            if yard is not None and 0<=yard<=100:
                rec[metric+'_yardline_known']+=1
                # Kneels count toward official carries if attributed, but not
                # competitive scoring opportunities. Preserve the distinction.
                if not kneel and yard<=20:rec['rz_'+metric]+=1
                if not kneel and yard<=5:rec['inside5_'+metric]+=1
                if include_td_locations and not kneel:
                    td=base.num(r['rush_touchdown' if metric=='carries' else 'pass_touchdown'])
                    if td in (0,1):
                        band='inside5' if yard<=5 else 'red_zone' if yard<=20 else 'outside20'
                        rec['loc_'+metric+'_'+band]+=1
                        rec['td_'+metric+'_'+band]+=int(td)
            else:counts['missing_yardline']+=1
            if metric=='targets':
                if k in chart:seen_chart.add(k);rec['chart_joined_targets']+=1
                val=chart.get(k)
                if val in READS:
                    rec['read_known_targets']+=1;rec['read_'+val]+=1
    counts['pbp_play_keys']=len(seen);counts['chart_keys']=len(chart);counts['chart_target_joins']=len(seen_chart)
    return out,dict(counts)

def reconcile(extracted,stats):
    rows=[];coverage=Counter()
    for (g,t,p),s in stats.items():
        if s['position'] not in ('RB','WR','TE','QB'):continue
        e=extracted.get((g,t,p),{})
        for m in ('carries','targets'):
            n=s[m]
            if n is None or n<=0:continue
            coverage[m+'_positive_weekly_rows']+=1
            if e.get(m,0)!=n:
                coverage[m+'_count_mismatch']+=1;continue
            coverage[m+'_count_match']+=1
            if e.get(m+'_yardline_known',0)!=n:
                coverage[m+'_yardline_incomplete']+=1;continue
            row=dict(year=s['year'],week=s['week'],game=g,team=t,opponent=s['opp'],id=p,position=s['position'],
                     channel=m,opportunities=n,red_zone=e.get('rz_'+m,0),inside5=e.get('inside5_'+m,0))
            if m=='targets':
                known=e.get('read_known_targets',0)
                row.update(chart_joined=e.get('chart_joined_targets',0),read_known=known,
                           read_counts={v:e.get('read_'+v,0) for v in sorted(READS)})
                if known==n:coverage['targets_all_reads_known']+=1
                if known:coverage['targets_some_reads_known']+=1
            rows.append(row)
    return rows,dict(coverage)

def main(output):
    output.mkdir(parents=True,exist_ok=True)
    base.SOURCES.clear()
    base.SOURCES.update({'schedule':'schedules/games.csv',
        **{f'player_{y}':f'stats_player/stats_player_week_{y}.csv' for y in base.YEARS},
        **{f'pbp_{y}':f'pbp/play_by_play_{y}.csv.gz' for y in base.YEARS},
        **{f'ftn_{y}':f'ftn_charting/ftn_charting_{y}.csv' for y in base.YEARS}})
    raw={};provenance={};errors={}
    for name in base.SOURCES:
        try:
            raw[name],provenance[name]=base.download(name)
            (output/(name+('.csv.gz' if name.startswith('pbp') else '.csv'))).write_bytes(raw[name])
        except Exception as exc:errors[name]=str(exc)
    summary=dict(research_only=True,provenance=provenance,errors=errors)
    if not errors:
        try:
            games,team_calendar=calendar(raw['schedule'])
            summary['seasons']={}
            combined=[]; supported_zeros=[]; all_stats={}; kneel_diagnostics=[]
            qb_official=[]; qb_competitive=[]; qb_excluded=Counter()
            for year in base.YEARS:
                stats,se=stat_index(raw[f'player_{year}'],year,games)
                chart,ce=chart_index(raw[f'ftn_{year}'],year,games)
                extracted,pe=extract(raw[f'pbp_{year}'],year,games,chart)
                rows,coverage=reconcile(extracted,stats)
                combined.extend(rows)
                from nfl_high_value_opportunity import zero_channel_rows
                supported_zeros.extend(zero_channel_rows(extracted,stats))
                all_stats.update(stats)
                expanded_pbp,expanded_counts=extract(raw[f'pbp_{year}'],year,games,chart,include_kneels=True)
                from nfl_high_value_opportunity import qb_competitive_rows
                official,competitive,qb_skip=qb_competitive_rows(expanded_pbp,stats)
                qb_official.extend(official);qb_competitive.extend(competitive);qb_excluded.update(qb_skip)
                for (g,t,p),s in stats.items():
                    if s['position']!='QB' or not s['carries']:
                        continue
                    original=extracted.get((g,t,p),{})
                    candidate=expanded_pbp.get((g,t,p),{})
                    kneel_diagnostics.append(dict(year=year,week=s['week'],game=g,team=t,id=p,
                        weekly_carries=s['carries'],original_count=original.get('carries',0),
                        expanded_count=candidate.get('carries',0),attributed_kneels=candidate.get('kneels',0),
                        expanded_yardline_known=candidate.get('carries_yardline_known',0),
                        original_match=original.get('carries',0)==s['carries'],
                        expanded_match=candidate.get('carries',0)==s['carries']))
                summary['seasons'][str(year)]=dict(rows=len(rows),weekly_exclusions=se,chart_exclusions=ce,pbp_coverage=pe,reconciliation=coverage)
            (output/'opportunity-rows.json').write_text(json.dumps(combined,allow_nan=False))
            from nfl_high_value_opportunity import pairs,evaluate
            benchmark,excluded,coverage=pairs(combined,team_calendar)
            summary['high_value_opportunity_benchmark']=dict(
                coverage=coverage,exclusions=excluded,results=evaluate(benchmark),
                warning='Positive-opportunity conditional historical cohort. Fit 2025 only; repeated 2026 sample is exploratory. No touchdown probability or scoring change.')
            (output/'high-value-opportunity-pairs.json').write_text(json.dumps(benchmark,allow_nan=False))
            from nfl_high_value_opportunity import counting_coverage
            expanded,expanded_exclusions,expanded_coverage=pairs(combined+supported_zeros,team_calendar,
                                                                 include_explicit_zero=True)
            summary['high_value_expanded_benchmark']=dict(
                counting_coverage=counting_coverage(all_stats,combined,supported_zeros),
                explicit_zero_rows=len(supported_zeros),coverage=expanded_coverage,
                zero_target_channel_pairs=sum(r['actual_volume']==0 and r['metric']=='red_zone' for r in expanded),
                exclusions=expanded_exclusions,results=evaluate(expanded),
                warning='Includes only explicitly zero channel counts with another observed offensive opportunity. Coverage supported_rows includes reconciled positive and supported zero counts. Still conditional on observed participation; no scoring change.')
            (output/'high-value-expanded-pairs.json').write_text(json.dumps(expanded,allow_nan=False))
            (output/'explicit-zero-opportunity-rows.json').write_text(json.dumps(supported_zeros,allow_nan=False))
            summary['qb_kneel_reconciliation_diagnostic']={}
            for year in base.YEARS:
                cohort=[r for r in kneel_diagnostics if r['year']==year]
                summary['qb_kneel_reconciliation_diagnostic'][str(year)]=dict(
                    positive_qb_rows=len(cohort),
                    original_matches=sum(r['original_match'] for r in cohort),
                    expanded_matches=sum(r['expanded_match'] for r in cohort),
                    newly_matched=sum(r['expanded_match'] and not r['original_match'] for r in cohort),
                    lost_matches=sum(r['original_match'] and not r['expanded_match'] for r in cohort),
                    expanded_complete_yardline=sum(r['expanded_match'] and
                        r['expanded_yardline_known']==r['weekly_carries'] for r in cohort),
                    attributed_kneels=sum(r['attributed_kneels'] for r in cohort))
            (output/'qb-kneel-diagnostic.json').write_text(json.dumps(kneel_diagnostics,allow_nan=False))
            from nfl_high_value_opportunity import qb_competitive_comparison
            comparison,matched=qb_competitive_comparison(qb_official,qb_competitive,team_calendar)
            summary['qb_competitive_opportunity_benchmark']=dict(
                comparison,weekly_rows=len(qb_official),excluded=dict(qb_excluded))
            (output/'qb-competitive-rows.json').write_text(json.dumps(qb_competitive,allow_nan=False))
            (output/'qb-competitive-pairs.json').write_text(json.dumps(matched,allow_nan=False))
        except Exception as exc:errors['reconciliation']=str(exc)
    summary['warning']='No routes denominator. First read only read_thrown=0; designed/checkdown/scramble drill distinct. Missing chart values not zero. Count-mismatched weekly records excluded. Not a forecast or live score.'
    (output/'summary.json').write_text(json.dumps(summary,indent=2,allow_nan=False))
    print(json.dumps(summary,indent=2,allow_nan=False))
    if errors:raise SystemExit(1)

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    main(parser.parse_args().output)
