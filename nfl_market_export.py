"""Normalize user-supplied NFL Odds API style exports; no remote acquisition."""
from collections import defaultdict
from datetime import date,timedelta
from zoneinfo import ZoneInfo
import math

from nfl_daily_audit import game,team,norm,ALIASES
from nfl_projection_review import stamp
from nfl_player_market_review import MARKETS,review_player_markets

ET=ZoneInfo('America/New_York')
KEYS={'player_pass_yds':'passing_yards','player_pass_completions':'passing_completions',
      'player_pass_tds':'passing_touchdowns','player_rush_yds':'rushing_yards',
      'player_rush_attempts':'rushing_attempts','player_reception_yds':'receiving_yards',
      'player_receptions':'receptions'}
SOURCE='https://the-odds-api.com/'


def import_player_markets(audit,events,*,slate_date,cutoff_utc,observed_at):
    day=date.fromisoformat(slate_date)
    cutoff,obs=map(stamp,(cutoff_utc,observed_at))
    if obs>cutoff:
        raise ValueError('Export observation is after decision cutoff')
    if not isinstance(events,list):
        raise ValueError('Expected a list of original market events')
    identities=defaultdict(set); players={}
    for p in audit['players']:
        pid=p['player_id']
        if pid in players:
            raise ValueError('Duplicate contest identity')
        players[pid]=p
        name=norm(p['player'])
        g=game(p['game'])
        if not name or not g:
            continue
        identities[g,name].add(pid)
        alias=ALIASES.get(pid.split('-')[-1])
        if alias and (name,team(p['team']))==(alias[0],alias[2]):
            identities[g,alias[1]].add(pid)
    games={game(p['game']) for p in players.values()}
    event_groups=defaultdict(list); skipped=[]
    for i,e in enumerate(events,1):
        try:
            if not isinstance(e,dict):
                raise ValueError('Invalid event object')
            if e.get('sport_key')!='americanfootball_nfl':
                raise ValueError('Not an NFL event')
            g=game(f"{e['away_team']}@{e['home_team']}")
            kickoff=stamp(e['commence_time'])
            if not g or g not in games or kickoff.astimezone(ET).date()!=day or cutoff>=kickoff:
                raise ValueError('Event outside exact upcoming contest')
            if not isinstance(e.get('bookmakers'),list):
                raise ValueError('Missing bookmaker array')
            event_groups[g].append((i,e))
        except (ValueError,TypeError,KeyError,AttributeError) as exc:
            skipped.append(dict(event=i,reason=str(exc)))
    rows=[]
    for g,entries in sorted(event_groups.items()):
        if len(entries)!=1:
            skipped.extend(dict(event=i,reason='Ambiguous duplicate contest event') for i,_ in entries)
            continue
        i,e=entries[0]
        candidates=defaultdict(list)
        for book in e['bookmakers']:
            if not isinstance(book,dict) or not isinstance(book.get('key'),str) or not book['key'].strip() or not isinstance(book.get('markets'),list):
                skipped.append(dict(event=i,reason='Malformed bookmaker'))
                continue
            bk=book['key'].strip().casefold()
            for market in book['markets']:
                if not isinstance(market,dict) or market.get('key') not in KEYS:
                    continue
                key=KEYS[market['key']]
                try:
                    quoted=stamp(market.get('last_update') or book.get('last_update'))
                    if not quoted<=obs or cutoff-quoted>timedelta(hours=2):
                        raise ValueError('Stale or future market timestamp')
                    if not isinstance(market.get('outcomes'),list):
                        raise ValueError('Missing market outcomes')
                except (ValueError,TypeError,AttributeError) as exc:
                    skipped.append(dict(event=i,book=bk,market=key,reason=str(exc)))
                    continue
                pairs=defaultdict(list)
                for quote in market['outcomes']:
                    if not isinstance(quote,dict):
                        continue
                    name,side,line,price=(quote.get(k) for k in ('description','name','point','price'))
                    if (not isinstance(name,str) or not name.strip() or side not in ('Over','Under')
                            or type(line) not in (int,float) or not math.isfinite(line)
                            or not MARKETS[key][1]<=line<=MARKETS[key][2]
                            or type(price) not in (int,float) or not math.isfinite(price) or not 1<price<=1000):
                        skipped.append(dict(event=i,book=bk,market=key,reason='Invalid decimal quote or line'))
                        continue
                    matches=identities[g,norm(name)]
                    if len(matches)!=1:
                        skipped.append(dict(event=i,book=bk,market=key,reason='Unmatched or ambiguous player name'))
                        continue
                    pid=next(iter(matches))
                    if not set(players[pid]['positions']).intersection(MARKETS[key][0]):
                        continue
                    pairs[pid,line].append((side,price))
                for (pid,line),quotes in pairs.items():
                    prices=dict(quotes)
                    if len(quotes)!=2 or set(prices)!={'Over','Under'}:
                        skipped.append(dict(event=i,book=bk,market=key,reason='Incomplete or duplicate same-line pair'))
                        continue
                    candidates[pid,key,bk].append(dict(player_id=pid,team=players[pid]['team'],
                        game=g,market=key,book=bk,line=line,over_decimal=prices['Over'],
                        under_decimal=prices['Under'],paired_same_line=True,kickoff=e['commence_time'],
                        quoted_at=quoted.isoformat(),observed_at=obs.isoformat(),
                        source='User-supplied Odds API format export',source_url=SOURCE))
        for token,versions in sorted(candidates.items()):
            newest=max(stamp(r['quoted_at']) for r in versions)
            latest=[r for r in versions if stamp(r['quoted_at'])==newest]
            if len({(r['line'],r['over_decimal'],r['under_decimal']) for r in latest})!=1:
                skipped.append(dict(event=i,book=token[2],market=token[1],reason='Conflicting current or alternate lines'))
                continue
            rows.append(latest[0])
    packet={k:audit[k] for k in ('contest_id','contest_sha256','daily_sha256')}
    packet.update(slate_date=slate_date,rows=rows)
    result=review_player_markets(audit,packet,slate_date=slate_date,cutoff_utc=cutoff_utc)
    result['import_skipped']=skipped
    result['export_observed_at']=obs.isoformat()
    return result
