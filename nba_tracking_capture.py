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

from bs4 import BeautifulSoup

from nba_historical_roles import minutes
from nba_tracking_challenge import tracked_box_rows
from slate_import import player_key, team_code
from slate_research import ET, NBA_WEB, games_for_date

STATS = 'https://stats.nba.com/stats/'
ENDPOINTS = {'tracking':'boxscoreplayertrackv3','traditional':'boxscoretraditionalv3',
             'hustle':'hustlestatsboxscore'}
CDN = 'https://cdn.nba.com/static/json/liveData/boxscore/'
RANGES = dict(StartPeriod=0, EndPeriod=0, StartRange=0, EndRange=0, RangeType=0)


def fetch_bytes(url, accept, maximum):
    headers = {'User-Agent':'DFS Model 2.0 historical research', 'Referer':'https://www.nba.com/',
               'Accept':accept}
    with urlopen(Request(url,headers=headers),timeout=7) as result:
        raw=result.read(maximum+1)
    if len(raw)>maximum:
        raise ValueError('NBA Stats response exceeded capture limit')
    return raw


def fetch_json(url):
    raw = fetch_bytes(url,'application/json',2_000_000)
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


def counting_rows(scheduled, box):
    day,gid,away,home = scheduled
    if str(box['gameId']) != gid:
        raise ValueError('Counting box game does not match')
    rows = []
    for side, club in (('awayTeam',away),('homeTeam',home)):
        team = box[side]
        if team_code(team['teamTricode']) != club or type(team['teamId']) is not int:
            raise ValueError('Counting box team does not match')
        players = team['players']
        if len({str(p['personId']) for p in players}) != len(players):
            raise ValueError('Duplicate counting player identity')
        resolved = []
        for player in players:
            stats = player.get('statistics') or {}
            played = minutes(stats.get('minutes'))
            if played is None or played <= 0:
                continue
            pid = str(player['personId'])
            name = player_key(f"{player['firstName']} {player['familyName']}")
            counts = {k:stats[v] for k,v in {'assists':'assists','rebounds':'reboundsTotal','blocks':'blocks',
                      'steals':'steals','field_goals':'fieldGoalsMade','shots':'fieldGoalsAttempted','points':'points'}.items()}
            if not re.fullmatch(r'[1-9]\d{0,12}',pid) or not name or any(type(v) is not int or v<0 for v in counts.values()):
                raise ValueError('Invalid counting player row')
            if counts['field_goals'] > counts['shots']:
                raise ValueError('Impossible field-goal count')
            resolved.append(dict(date=day,game_id=gid,game=f'{away}@{home}',team=club,team_id=team['teamId'],
                                 nba_id=pid,name=name,minutes=played,rounded_minutes=int(played+.5),**counts))
        if len(resolved)<5:
            raise ValueError('Incomplete counting box team')
        published = team.get('score')
        if type(published) is int and sum(r['points'] for r in resolved) != published:
            raise ValueError('Counting box point total does not match final score')
        rows.extend(resolved)
    if len({r['nba_id'] for r in rows}) != len(rows):
        raise ValueError('Player listed for both counting box teams')
    return rows


def load_public_counting(game, directory):
    _,gid,away,home = game
    urls = (('liveData',CDN+f'boxscore_{gid}.json'),
            ('league_box_page',f'{NBA_WEB}/game/{away.lower()}-vs-{home.lower()}-{gid}/box-score'))
    receipts = {}
    for source,url in urls:
        try:
            if source == 'liveData':
                raw, data = fetch_json(url)
                box = data['game']
            else:
                raw = fetch_bytes(url,'text/html',10_000_000)
                script = BeautifulSoup(raw,'html.parser').select_one('#__NEXT_DATA__')
                if script is None or not script.string:
                    raise ValueError('No embedded public league box')
                box = json.loads(script.string)['props']['pageProps']['game']
            if box.get('gameStatus') != 3:
                raise ValueError('Public counting box is not final')
            rows = counting_rows(game,box)
            if source == 'league_box_page':
                raw = json.dumps(box,separators=(',',':')).encode()
            (directory/f'{gid}-{source}.json').write_bytes(raw)
            receipts[source] = dict(status='captured',url=url,sha256=sha256(raw).hexdigest(),
                                    encoding='source_json' if source=='liveData' else 'page_game_object_json',
                                    observed_at=datetime.now(timezone.utc).isoformat())
            return box,rows,source,receipts
        except (OSError,ValueError,TypeError,KeyError) as exc:
            receipts[source] = dict(status='unavailable',url=url,error=f'{type(exc).__name__}: {str(exc)[:160]}')
    return None,[],'',receipts


def fetch_game(game,directory):
    day,gid,away,home = game
    box, rows, counting_source, alternatives = load_public_counting(game,directory)
    meta=dict(counting_attempts=alternatives); products={}
    for kind,name in ENDPOINTS.items():
        if kind == 'traditional' and box is not None:
            continue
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
    if box is None and 'traditional' in products:
        try:
            box = products['traditional']['boxScoreTraditional']
            rows = counting_rows(game,box)
            counting_source = 'traditional'
        except (ValueError,TypeError,KeyError) as exc:
            box = None
            meta['counting_join']=dict(status='unavailable',error=str(exc)[:160])
    meta['counting_source'] = counting_source or None
    if box is not None and 'tracking' in products:
        try:
            # Tracking normalizes displayed minutes to mm:ss. The public CDN
            # uses ISO durations, which the shared adapter now understands.
            tracked=tracked_box_rows(game,products['tracking'],{'boxScoreTraditional':box})
            joined={r['nba_id']:r for r in tracked}
            fields=('contested_shots','rebound_chances','defended_rim_attempts','touches','passes',
                    'contested_makes','uncontested_makes')
            for r in rows:
                if r['nba_id'] in joined:
                    r.update({k:joined[r['nba_id']][k] for k in fields})
        except (ValueError,TypeError,KeyError) as exc:
            meta['tracking_join']=dict(status='unavailable',error=str(exc)[:160])
    if rows and 'hustle' in products:
        try:
            join_hustle(rows,products['hustle'],gid)
        except (ValueError,TypeError,KeyError) as exc:
            meta['hustle_join']=dict(status='unavailable',error=str(exc)[:160])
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
                counting_player_games=len(rows),counting_games=sum(bool(r['counting_source']) for r in receipts.values()),
                joined_player_games=sum(any(r.get(f) is not None for f in fields) for r in rows),
                availability={f:stats[f] for f in fields},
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
