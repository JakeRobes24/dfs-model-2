"""Audit timestamped official injury designations against completed-game records."""
import argparse,json
from collections import Counter,defaultdict
from datetime import datetime,timezone
from pathlib import Path
from zoneinfo import ZoneInfo
import nfl_public_weekly_research as base
from nfl_snap_pressure_research import calendar,crosswalk,records

def timestamp(value):
    if not value or value in ('NA','null'):return None
    try:
        d=datetime.fromisoformat(value.replace(' UTC','+00:00').replace('Z','+00:00'))
        # nflreadr CSV reader uses UTC for unmarked timestamps.
        return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)
    except ValueError:return None

def kickoffs(raw,games):
    out={}
    for r in records(raw,('game_id','gameday','gametime')):
        if r['game_id'] not in games:continue
        try:
            d=datetime.fromisoformat(r['gameday']+'T'+r['gametime']).replace(tzinfo=ZoneInfo('America/New_York'))
        except ValueError:continue
        out[r['game_id']]=d.astimezone(timezone.utc)
    return out

def injuries(raw,year,teams,kicks):
    rows,fields=base.parse_csv(raw)
    needed={'season','week','team','gsis_id','position','report_status','date_modified'}
    if not needed<=set(fields):raise ValueError('Missing injury fields: '+','.join(sorted(needed-set(fields))))
    season_col=next((k for k in ('season_type','game_type') if k in fields),None)
    if season_col is None:raise ValueError('Missing injury season type')
    groups=defaultdict(list);counts=Counter()
    for r in rows:
        if r['season']!=str(year) or r[season_col]!='REG':continue
        w=int(r['week']);t=r['team'];p=r['gsis_id']
        info=teams.get((year,t),{}).get(w)
        if info is None:counts['outside_scope']+=1;continue
        if not p or p in ('NA','null'):counts['missing_identity']+=1;continue
        g,_=info;cut=kicks.get(g);ts=timestamp(r['date_modified'])
        if ts is None or cut is None:counts['missing_timestamp']+=1;continue
        if ts>=cut:counts['at_or_after_kickoff']+=1;continue
        groups[g,t,p].append((ts,r['report_status'].strip().lower(),r['position']))
    result={}
    for key,observed in groups.items():
        last=max(x[0] for x in observed);latest={(s,p) for ts,s,p in observed if ts==last}
        if len(latest)!=1:counts['conflicting_latest']+=1;continue
        status,position=next(iter(latest))
        counts['retained_'+(status or 'blank')]+=1
        if status=='out':result[key]=dict(status=status,position=position,modified_at=last.isoformat(),kickoff=kicks[key[0]].isoformat())
    return result,dict(counts)

def untimestamped_injuries(raw,year,teams):
    """Retrospective report labels only. Never emit a pregame qualification."""
    rows,fields=base.parse_csv(raw)
    needed={'season','week','team','gsis_id','position','report_status'}
    if not needed<=set(fields):raise ValueError('Missing injury fields: '+','.join(sorted(needed-set(fields))))
    season_col=next((k for k in ('season_type','game_type') if k in fields),None)
    if season_col is None:raise ValueError('Missing injury season type')
    groups=defaultdict(list);counts=Counter()
    for r in rows:
        if r['season']!=str(year) or r[season_col]!='REG':continue
        info=teams.get((year,r['team']),{}).get(int(r['week']))
        if info is None:counts['outside_scope']+=1;continue
        p=r['gsis_id']
        if not p or p in ('NA','null'):counts['missing_identity']+=1;continue
        groups[info[0],r['team'],p].append((r['report_status'].strip().lower(),r['position']))
    result={}
    for key,values in groups.items():
        statuses={s for s,p in values if s and s not in ('na','null')}
        positions={p for s,p in values if p and p not in ('NA','null')}
        if len(statuses)>1 or len(positions)!=1:counts['conflicting_report']+=1;continue
        status=next(iter(statuses),'')
        counts['retained_'+(status or 'blank')]+=1
        if status=='out':
            result[key]=dict(status=status,position=next(iter(positions)),
                             modified_at=None,prelock_verified=False,
                             evidence_class='untimestamped_report_label')
    return result,dict(counts)


def snaps_by_id(raw,year,games,ids):
    out={};skip=Counter()
    for r in records(raw,('game_id','season','week','game_type','team','opponent','pfr_player_id','offense_snaps')):
        if r['season']!=str(year) or r['game_type']!='REG':continue
        g,t,o=r['game_id'],r['team'],r['opponent'];w=int(r['week'])
        if games.get(g) not in ((year,w,t,o),(year,w,o,t)):continue
        p=ids.get(r['pfr_player_id'])
        if not p:skip['unmapped']+=1;continue
        k=g,t,p
        if k in out:raise ValueError('Duplicate snap record')
        out[k]=base.num(r['offense_snaps'],integer=True,nonnegative=True)
    return out,dict(skip)

def audit(designations,snaps):
    out=[];counts=Counter()
    for (g,t,p),r in designations.items():
        k=(g,t,p);s=snaps.get(k)
        state='missing_snap_record' if s is None else ('explicit_zero' if s==0 else 'positive_offensive_snaps')
        counts[r['position']+'_'+state]+=1
        out.append(dict(game=g,team=t,id=p,**r,observed_offensive_snaps=s,observed_state=state))
    return out,dict(counts)

def main(output):
    output.mkdir(parents=True,exist_ok=True)
    base.SOURCES.clear()
    base.SOURCES.update({'schedule':'schedules/games.csv','players':'players/players.csv',
      **{f'injuries_{y}':f'injuries/injuries_{y}.csv' for y in base.YEARS},
      **{f'snaps_{y}':f'snap_counts/snap_counts_{y}.csv' for y in base.YEARS},
      **{f'rosters_{y}':f'weekly_rosters/roster_weekly_{y}.csv' for y in base.YEARS}})
    raw={};meta={};errors={}
    for name in base.SOURCES:
        try:
            raw[name],meta[name]=base.download(name);(output/(name+'.csv')).write_bytes(raw[name])
        except Exception as exc:errors[name]=str(exc)
    summary=dict(research_only=True,provenance=meta,errors=errors)
    if not errors:
        try:
            games,teams=calendar(raw['schedule']);kicks=kickoffs(raw['schedule'],games);ids=crosswalk(raw['players']);out=[];retrospective=[]
            summary['seasons']={}
            for y in base.YEARS:
                _,fields=base.parse_csv(raw[f'injuries_{y}'])
                timestamp_present='date_modified' in fields
                if timestamp_present:
                    d,c=injuries(raw[f'injuries_{y}'],y,teams,kicks)
                    mode='timestamp_before_kickoff_proxy'
                else:
                    d,c=untimestamped_injuries(raw[f'injuries_{y}'],y,teams)
                    mode='retrospective_only_missing_timestamp'
                s,sc=snaps_by_id(raw[f'snaps_{y}'],y,games,ids);a,ac=audit(d,s)
                (out if timestamp_present else retrospective).extend(a)
                rr,rf=base.parse_csv(raw[f'rosters_{y}'])
                summary['seasons'][str(y)]=dict(evidence_mode=mode,prelock_verified=False,out_designations=len(a),injury_audit=c,snap_audit=sc,outcome_audit=ac,roster_rows=len(rr),roster_fields=rf)
            (output/'before-kickoff-proxy-out-records.json').write_text(json.dumps(out,allow_nan=False))
            (output/'retrospective-out-records.json').write_text(json.dumps(retrospective,allow_nan=False))
        except Exception as exc:errors['audit']=str(exc)
    summary['warning']='Untimestamped designations are retrospective only; timestamp-present rows are last-modified proxies, not archived point-in-time publication. Strictly before individual kickoff, not contest lock. Missing snap row remains unknown. Weekly rosters captured but not treated as pregame availability. No live scoring.'
    (output/'summary.json').write_text(json.dumps(summary,indent=2,allow_nan=False));print(json.dumps(summary,indent=2))
    if errors:raise SystemExit(1)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);main(p.parse_args().output)
