"""Exact-contest NFL player prop evidence; advisory, never a scoring vote."""
from collections import defaultdict
from datetime import date,timedelta
from statistics import median
from zoneinfo import ZoneInfo
import math

from nfl_daily_audit import game,team
from nfl_projection_review import stamp
from market_evidence import fair_over_probability

ET=ZoneInfo('America/New_York')
DAILY_FIELDS={'passing_yards':'passing_yards','passing_completions':'completions',
              'passing_touchdowns':'passing_td','rushing_yards':'rushing_yards',
              'rushing_attempts':'rushing_attempts','receiving_yards':'receiving_yards','receptions':'receptions'}
# Explicit two-way statistical lines only; no anytime-TD or payout conversion.
MARKETS={
    'passing_yards':(('QB',),0,700),
    'passing_completions':(('QB',),0,65),
    'passing_touchdowns':(('QB',),0,10),
    'rushing_yards':(('QB','RB','WR','TE'),0,350),
    'rushing_attempts':(('QB','RB','WR','TE'),0,65),
    'receiving_yards':(('RB','WR','TE'),0,350),
    'receptions':(('RB','WR','TE'),0,30),
}


def number(value,lo,hi):
    if type(value) not in (int,float) or not math.isfinite(value) or not lo<=value<=hi:
        raise ValueError('Invalid market number')
    return float(value)


def review_player_markets(audit,packet,*,slate_date,cutoff_utc):
    scope=('contest_id','contest_sha256','daily_sha256')
    if any(not audit.get(k) or packet.get(k)!=audit[k] for k in scope):
        raise ValueError('Player market packet scope mismatch')
    if packet.get('slate_date')!=slate_date:
        raise ValueError('Player market packet date mismatch')
    cutoff=stamp(cutoff_utc)
    day=date.fromisoformat(slate_date)
    players={p['player_id']:p for p in audit['players']}
    if not players or len(players)!=len(audit['players']):
        raise ValueError('Unique contest player identities required')
    if not isinstance(packet.get('rows'),list):
        raise ValueError('Player market rows required')
    groups=defaultdict(list); rejected=[]
    for i,r in enumerate(packet['rows'],1):
        try:
            pid=r['player_id']; p=players.get(pid)
            if (p is None or team(r['team'])!=team(p['team'])
                    or not team(p['team']) or game(r['game'])!=game(p['game']) or not game(p['game'])):
                raise ValueError('Player, team or game mismatch')
            key=r['market']
            if key not in MARKETS or not set(p['positions']).intersection(MARKETS[key][0]):
                raise ValueError('Unsupported player market or position')
            kickoff,observed,quoted=map(stamp,(r['kickoff'],r['observed_at'],r['quoted_at']))
            if (kickoff.astimezone(ET).date()!=day or not quoted<=observed<=cutoff<kickoff
                    or cutoff-quoted>timedelta(hours=2)):
                raise ValueError('Stale or invalid pregame quote window')
            for field in ('source','source_url','book'):
                if not isinstance(r.get(field),str) or not r[field].strip():
                    raise ValueError('Missing market provenance')
            if not r['source_url'].startswith('https://'):
                raise ValueError('Source URL required')
            line=number(r['line'],*MARKETS[key][1:])
            # Whole lines allow a push; keep the probability conditional on
            # a decisive result rather than silently treating pushes as losses.
            over=number(r['over_decimal'],1.000001,1000)
            under=number(r['under_decimal'],1.000001,1000)
            if r.get('paired_same_line') is not True:
                raise ValueError('Require same-book same-line two-way price pair')
            book=r['book'].strip().casefold()
            groups[pid,key,book].append((i,dict(player_id=pid,market=key,book=book,
                line=line,over_decimal=over,under_decimal=under,
                fair_over_conditional=fair_over_probability(over,under),
                push_possible=line.is_integer(),kickoff=r['kickoff'],
                quoted_at=r['quoted_at'],observed_at=r['observed_at'],
                source=r['source'],source_url=r['source_url'])))
        except (ValueError,TypeError,KeyError,AttributeError) as exc:
            rejected.append(dict(row=i,reason=str(exc)))
    by_player=defaultdict(list)
    for (pid,key,book),versions in groups.items():
        newest=max(stamp(r['quoted_at']) for _,r in versions)
        latest=[(i,r) for i,r in versions if stamp(r['quoted_at'])==newest]
        signatures={(r['line'],r['over_decimal'],r['under_decimal'],stamp(r['kickoff'])) for _,r in latest}
        if len(signatures)!=1:
            rejected.extend(dict(row=i,reason='Conflicting current book market') for i,_ in latest)
            continue
        by_player[pid].append(min(latest,key=lambda v:(stamp(v[1]['observed_at']),v[1]['source'],v[1]['source_url']))[1])
    output=[]
    for pid,p in sorted(players.items()):
        refs=sorted(by_player[pid],key=lambda r:(r['market'],r['line'],r['book']))
        # Compare only identical thresholds and kickoff times. Different
        # lines are informative but cannot be averaged into one probability.
        buckets=defaultdict(list)
        for r in refs:
            buckets[r['market'],r['line'],stamp(r['kickoff']).isoformat()].append(r)
        summaries=[]
        for (key,line,kickoff),rows in sorted(buckets.items()):
            probabilities=[r['fair_over_conditional'] for r in rows]
            components=p.get('offensive_components',{})
            daily=components.get(DAILY_FIELDS[key]) if isinstance(components,dict) else None
            if (set(p.get('issues',[])).intersection({'ambiguous_identity','position_layout_mismatch','daily_salary_mismatch'})
                    or type(daily) not in (int,float) or not math.isfinite(daily) or not MARKETS[key][1]<=daily<=MARKETS[key][2]):
                daily=None
            summaries.append(dict(market=key,line=line,kickoff=kickoff,books=len(rows),
                daily_component=daily,daily_minus_line=daily-line if daily is not None else None,
                median_fair_over_conditional=median(probabilities),
                low_fair_over_conditional=min(probabilities),
                high_fair_over_conditional=max(probabilities),push_possible=line.is_integer()))
        output.append(dict(player_id=pid,player=p['player'],team=p['team'],game=p['game'],
            status=p['status'],market_count=len({r['market'] for r in refs}),
            quote_count=len(refs),summaries=summaries,references=refs))
    return {**{k:audit[k] for k in scope},'slate_date':slate_date,'cutoff_utc':cutoff_utc,
            'players':output,'coverage':dict(contest_players=len(output),
                players_with_quotes=sum(bool(r['quote_count']) for r in output),
                players_without_quotes=sum(not r['quote_count'] for r in output)),
            'rejected':sorted(rejected,key=lambda r:r['row']),'certified':False,
            'warning':'Reviewer-supplied timed player props, not authenticated quotes or full projections. Fair over is conditional on no push. Missing markets are not zero; no scoring adjustment.'}
