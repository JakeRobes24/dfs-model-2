"""Bounded, read-only historical capture of documented NBA Stats endpoints."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from nba_tracking_challenge import tracked_box_rows
from slate_import import team_code
from slate_research import ET, games_for_date

STATS = 'https://stats.nba.com/stats/'
ENDPOINTS = {'tracking':'boxscoreplayertrackv3','traditional':'boxscoretraditionalv3',
             'hustle':'hustlestatsboxscore'}
RANGES = dict(StartPeriod=0, EndPeriod=0, StartRange=0, EndRange=0, RangeType=0)


def fetch_json(url):
    headers = {'User-Agent':'DFS Model 2.0 historical research', 'Referer':'https://www.nba.com/',
               'Accept':'application/json'}
    with urlopen(Request(url,headers=headers),timeout=7) as result:
        raw=result.read(2_000_001)
    if len(raw)>2_000_000:
        raise ValueError('NBA Stats response exceeded capture limit')
    return raw,json.loads(raw)


def daily_passing_url(day):
    start = day.year - (day.month < 7)
    exact = day.strftime('%m/%d/%Y')
    params = dict(LeagueID='00',PlayerOrTeam='Player',PtMeasureType='Passing',PerMode='Totals',
                  Season=f'{start}-{(start+1)%100:02d}',SeasonType='Regular Season',
                  DateFrom=exact,DateTo=exact,LastNGames=0,Month=0,OpponentTeamID=0)
    for name in ('College','Conference','Country','Division','DraftPick','DraftYear','GameScope','Height',
                 'ISTRound','Location','Outcome','PORound','PlayerExperience','PlayerPosition','SeasonSegment',
                 'StarterBench','TeamID','VsConference','VsDivision','Weight'):
        params[name]=''
    return STATS+'leaguedashptstats?'+urlencode(params)


def tabular(payload, required):
    sets = payload.get('resultSets',payload.get('resultSet'))
    if isinstance(sets,dict):
        sets=[sets]
    if not isinstance(sets,list):
        raise ValueError('No NBA Stats tabular results')
    matches=[x for x in sets if required<=set(x.get('headers',[]))]
    if len(matches)!=1:
        raise ValueError('Missing or ambiguous NBA Stats table')
    headers = matches[0]['headers']
    source = matches[0]['rowSet']
    if len(headers)!=len(set(headers)) or any(len(r)!=len(headers) for r in source):
        raise ValueError('Malformed NBA Stats rows')
    return [dict(zip(headers,r)) for r in source]


def verified_passing(payload, day):
    params = payload.get('parameters', {})
    value = day.strftime('%m/%d/%Y')
    if (params.get('DateFrom'), params.get('DateTo'), params.get('PtMeasureType'), params.get('PerMode')) != (
            value, value, 'Passing', 'Totals'):
        raise ValueError('Passing response did not confirm exact one-date totals')
    return tabular(payload, {'PLAYER_ID','TEAM_ID','GP','AST','POTENTIAL_AST'})


def merge_daily_passing(normalized, payload, day):
    """One-date and one-game board. Existing exact player/team and count checks stay mandatory."""
    board = verified_passing(payload, day)
    keyed = {(str(row['PLAYER_ID']),row['TEAM_ID']):row for row in board if row['GP']==1}
    if len(keyed)!=sum(row['GP']==1 for row in board):
        raise ValueError('Duplicate passing player/team rows')
    for row in normalized:
        item=keyed.get((row['nba_id'],row['team_id']))
        if item and row['assists']==item['AST'] and type(item['POTENTIAL_AST']) is int and 0<=item['AST']<=item['POTENTIAL_AST']<=60:
            row['potential']=item['POTENTIAL_AST']


def fetch_game(game,directory):
    day,gid,away,home = game
    meta={}; products={}
    for kind,name in ENDPOINTS.items():
        address=STATS+name+'?'+urlencode({'GameID':gid,**(RANGES if kind!='hustle' else {})})
        try:
            raw, payload = fetch_json(address)
            if kind=='hustle':
                table=tabular(payload,{'GAME_ID','TEAM_ID','PLAYER_ID','DEFLECTIONS','CONTESTED_SHOTS_2PT'})
                if not table or any(r['GAME_ID']!=gid for r in table):
                    raise ValueError('Missing or out-of-scope hustle rows')
            else:
                box=payload['boxScorePlayerTrack' if kind=='tracking' else 'boxScoreTraditional']
                if box['gameId']!=gid:
                    raise ValueError('Wrong NBA game')
            products[kind]=payload
            file=directory/(gid+'-'+kind+'.json')
            file.write_bytes(raw)
            meta[kind]=dict(status='captured',sha256=sha256(raw).hexdigest(),url=address,
                            observed_at=datetime.now(timezone.utc).isoformat())
        except (OSError,ValueError,TypeError,KeyError) as exc:
            meta[kind]=dict(status='unavailable',error=f'{type(exc).__name__}: {str(exc)[:160]}',url=address)
    rows=[]
    if 'tracking' in products and 'traditional' in products:
        try:
            rows=tracked_box_rows(game,products['tracking'],products['traditional'])
            if 'hustle' in products:
                join_hustle(rows,products['hustle'],gid)
        except (ValueError,TypeError,KeyError) as exc:
            meta['join']=dict(status='unavailable',error=str(exc)[:160])
    return gid,meta,rows


def join_hustle(rows, payload, gid):
    verified = tabular(payload,{'GAME_ID','TEAM_ID','PLAYER_ID','DEFLECTIONS','CONTESTED_SHOTS_2PT'})
    by_id = {(r['TEAM_ID'],str(r['PLAYER_ID'])):r for r in verified}
    if len(by_id)!=len(verified) or any(r['GAME_ID']!=gid for r in verified):
        raise ValueError('Invalid hustle identity scope')
    for r in rows:
        h=by_id.get((r['team_id'],r['nba_id']),{})
        for source,target in [('DEFLECTIONS','deflections'),('CONTESTED_SHOTS_2PT','defensive_contested_twos')]:
            n=h.get(source)
            if type(n) is int and 0<=n<=70:
                r[target]=n


def capture(days, directory):
    directory.mkdir(parents=True,exist_ok=True)
    scheduled, failures, passing = [], {}, {}
    for day in days:
        key=day.isoformat()
        try:
            games=games_for_date(day)
            for game in games:
                gid=str(game.get('gameId',''))
                if game.get('gameStatus')!=3 or not re.fullmatch(r'002\d{7}',gid):
                    continue
                away,home=(team_code(game[side]['teamTricode']) for side in ('awayTeam','homeTeam'))
                if not away or not home or away==home:
                    raise ValueError('Incomplete official schedule teams')
                scheduled.append((key,gid,away,home))
        except (OSError,KeyError,ValueError,TypeError) as exc:
            failures[key]=f'{type(exc).__name__}: {str(exc)[:160]}'
        address=daily_passing_url(day)
        try:
            raw, payload=fetch_json(address)
            verified_passing(payload,day)
            (directory/(key+'-passing.json')).write_bytes(raw)
            passing[key]=dict(status='captured',sha256=sha256(raw).hexdigest(),url=address,
                              observed_at=datetime.now(timezone.utc).isoformat())
        except (OSError,KeyError,ValueError,TypeError) as exc:
            passing[key]=dict(status='unavailable',url=address,error=f'{type(exc).__name__}: {str(exc)[:160]}')
    if len(scheduled)>45 or len({g[1] for g in scheduled})!=len(scheduled):
        raise ValueError('Scope too large or duplicate scheduled game IDs')
    receipts={}; rows=[]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for gid,meta,found in pool.map(lambda g:fetch_game(g,directory), scheduled):
            receipts[gid]=meta
            rows.extend(found)
    for key,status in passing.items():
        if status['status']=='captured':
            try:
                merge_daily_passing([r for r in rows if r['date']==key],
                                    json.loads((directory/(key+'-passing.json')).read_bytes()),date.fromisoformat(key))
            except (ValueError,TypeError,KeyError) as exc:
                status['join_error']=str(exc)[:160]
    fields=('potential','rebound_chances','touches','passes','deflections','defensive_contested_twos','defended_rim_attempts')
    stats=Counter(f for r in rows for f in fields if r.get(f) is not None)
    report=dict(research_only=True,scheduled_final_games=len(scheduled),schedule_failures=failures,
                joined_player_games=len(rows),availability={f:stats[f] for f in fields},
                attempt_receipts=receipts,passing_receipts=passing)
    (directory/'schedule.json').write_text(json.dumps(scheduled,indent=2)+'\n')
    (directory/'normalized.json').write_text(json.dumps(rows,allow_nan=False)+'\n')
    (directory/'summary.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps({k:v for k,v in report.items() if not k.endswith('_receipts')},indent=2))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--date',type=date.fromisoformat,action='append')
    p.add_argument('--output',type=Path,required=True)
    a=p.parse_args()
    today=datetime.now(ET).date()
    days=sorted(set(a.date or [today-timedelta(days=1)]))
    if len(days)>3 or any(d>=today for d in days):
        p.error('Use at most three completed Eastern calendar dates')
    capture(days,a.output)
