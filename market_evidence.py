"""Point-in-time NBA market evidence for an uploaded contest."""
from collections import defaultdict
from datetime import timedelta
from statistics import median
import json
import math
import re

import pandas as pd

from slate_import import contest_player_keys, matchup_key, player_key, team_code


def fair_over_probability(over, under):
    """Remove the two-way overround from decimal odds at the same line."""
    if not all(math.isfinite(value) and value > 1 for value in (over, under)):
        raise ValueError('Expected decimal odds above one.')
    return (1 / over) / (1 / over + 1 / under)


def market_timestamp(value):
    """Do not infer UTC for a provider timestamp that lacks an offset."""
    if not isinstance(value, str) or not re.search(r'(?:Z|[+-]\d{2}:?\d{2})$', value.strip()):
        return pd.NaT
    return pd.to_datetime(value, utc=True, errors='coerce')


def upcoming_markets(events, slate, as_of, games):
    expected = {matchup_key(game) for game in games}
    by_game = defaultdict(list)
    for event in events:
        away, home = map(team_code, (event.get('away_team', ''), event.get('home_team', '')))
        game = f'{away}@{home}'
        tip = market_timestamp(event.get('commence_time'))
        if (not away or not home or away == home or matchup_key(game) not in expected
                or pd.isna(tip) or tip <= as_of or tip.tz_convert('America/New_York').date() != slate):
            continue
        by_game[matchup_key(game)].append((game, event))
    return [entries[0] for entries in by_game.values() if len(entries) == 1]


def fresh_stamp(market, book, as_of):
    stamp = market_timestamp(market.get('last_update') or book.get('last_update'))
    return stamp if pd.notna(stamp) and as_of - timedelta(hours=2) <= stamp <= as_of else None


def game_market_evidence(events, slate, as_of, games):
    """Summarize fresh same-book totals and spreads for upcoming contest games."""
    result = []
    for game, event in upcoming_markets(events, slate, as_of, games):
        home = game.split('@')[1]
        books = {}
        conflicts = set()
        for book in event.get('bookmakers', []):
            quotes = {}
            ambiguous = set()
            for market in book.get('markets', []):
                stamp = fresh_stamp(market, book, as_of)
                if stamp is None:
                    continue
                key = market.get('key')
                if key in quotes:
                    ambiguous.add(key)
                quotes[key] = (market.get('outcomes', []), stamp)
            if not book.get('key') or not {'totals', 'spreads'} <= quotes.keys() or ambiguous.intersection({'totals','spreads'}):
                continue
            totals, totals_at = quotes['totals']
            spreads, spreads_at = quotes['spreads']
            total = {item.get('name'): item.get('point') for item in totals}
            spread = {team_code(item.get('name', '')): item.get('point') for item in spreads}
            if len(totals) != 2 or len(spreads) != 2 or set(total) != {'Over', 'Under'} or set(spread) != set(game.split('@')):
                continue
            values = [*total.values(), *spread.values()]
            if not all(type(value) in (int, float) and math.isfinite(value) for value in values):
                continue
            if total['Over'] != total['Under'] or abs(sum(spread.values())) > .001 or not 100 <= total['Over'] <= 350:
                continue
            game_total, home_spread = total['Over'], spread[home]
            if abs(home_spread) >= game_total:
                continue
            prices = {item['name']: item.get('price') for item in totals}
            fair_over = (fair_over_probability(prices['Over'], prices['Under'])
                         if all(type(price) in (int, float) and math.isfinite(price) and price > 1
                                for price in prices.values()) else None)
            quotes_at = min(totals_at, spreads_at)
            previous = books.get(book['key'])
            candidate = (quotes_at, game_total, home_spread, fair_over)
            if previous is None or quotes_at > previous[0]:
                books[book['key']] = candidate
                conflicts.discard(book['key'])
            elif quotes_at == previous[0] and candidate != previous:
                conflicts.add(book['key'])
        books = {key: value for key, value in books.items() if key not in conflicts}
        if books:
            total = median(quote[1] for quote in books.values())
            home_spread = median(quote[2] for quote in books.values())
            fair = [quote[3] for quote in books.values() if quote[1] == total and quote[3] is not None]
            result.append(dict(game=game, total=total, home_spread=home_spread,
                               implied_home=(total - home_spread) / 2,
                               implied_away=(total + home_spread) / 2,
                               fair_over_pct=100 * median(fair) if fair else None, bookmakers=len(books), oldest_quote=min(q[0] for q in books.values()).isoformat()))
    return pd.DataFrame(result)


PROP_MARKETS = {'player_points': 'Points', 'player_rebounds': 'Rebounds', 'player_assists': 'Assists'}
PROP_BOX_STATS = {'Points': 'points', 'Rebounds': 'reboundsTotal', 'Assists': 'assists'}


def player_market_evidence(events, slate, as_of, pool):
    """Return same-line two-way prop quotes keyed to unambiguous contest players."""
    identities = defaultdict(list)
    for player in pool.itertuples():
        for name in contest_player_keys(player.fanduel_name, player.fanduel_id, team=getattr(player, 'team', None), game=player.game):
            identities[matchup_key(player.game), name].append(player)
    rows = defaultdict(list)
    for game, event in upcoming_markets(events, slate, as_of, set(pool.game)):
        for book in event.get('bookmakers', []):
            if not book.get('key'):
                continue
            for market in book.get('markets', []):
                key = market.get('key')
                if key not in PROP_MARKETS:
                    continue
                stamp = fresh_stamp(market, book, as_of)
                if stamp is None:
                    continue
                pairs = defaultdict(list)
                for quote in market.get('outcomes', []):
                    name = quote.get('description')
                    side, line, price = (quote.get(k) for k in ('name', 'point', 'price'))
                    if (isinstance(name, str) and name.strip() and side in ('Over', 'Under')
                            and type(line) in (int, float) and 0 <= line <= 150
                            and type(price) in (int, float) and math.isfinite(price) and price > 1):
                        pairs[player_key(name), line].append((side, price))
                for (name, line), outcomes in pairs.items():
                    player = identities[matchup_key(game), name]
                    prices = dict(outcomes)
                    if len(player) == 1 and len(outcomes) == 2 and set(prices) == {'Over', 'Under'}:
                        person = player[0]
                        daily_stat = getattr(person, f'daily_{PROP_MARKETS[key].lower()}', None)
                        rows[person.fanduel_id, key, book['key']].append(dict(
                            fanduel_id=person.fanduel_id, player=person.fanduel_name, game=game,
                            stat=PROP_MARKETS[key], line=line, bookmaker=book['key'],
                            daily_stat=daily_stat,
                            daily_minus_line=round(daily_stat - line, 2) if pd.notna(daily_stat) else None,
                            quoted_at=stamp.isoformat(),
                            fair_over_pct=100 * fair_over_probability(prices['Over'], prices['Under'])))
    # Multiple main lines for the same player and book are ambiguous.
    return pd.DataFrame([quotes[0] for quotes in rows.values() if len(quotes) == 1])


def review_player_props(replay, results):
    """Score frozen thresholds only for unambiguously matched players who played."""
    if 'replay_player_props_json' not in replay:
        return pd.DataFrame()
    actuals = results.loc[results.outcome.eq('Played') & results.nba_source.fillna('').ne('')]
    archived = replay[['fanduel_id', 'replay_captured_at_utc', 'replay_player_props_json']]
    players = archived.merge(actuals, on='fanduel_id', validate='one_to_one')
    rows = []
    for player in players.itertuples():
        capture = pd.Timestamp(player.replay_captured_at_utc)
        try:
            quotes = json.loads(player.replay_player_props_json)
        except (TypeError, ValueError):
            continue
        if not isinstance(quotes, list):
            continue
        for quote in quotes:
            if not isinstance(quote, dict):
                continue
            stat = quote.get('stat')
            if not isinstance(stat, str) or stat not in PROP_BOX_STATS:
                continue
            book, line, over = (quote.get(key) for key in ('bookmaker', 'line', 'fair_over_pct'))
            quoted_at = quote.get('quoted_at')
            stamp = pd.to_datetime(quoted_at, errors='coerce', utc=True) if isinstance(quoted_at, str) else pd.NaT
            if (not isinstance(book, str) or not book.strip() or not pd.notna(stamp)
                    or not capture - timedelta(hours=2) <= stamp <= capture
                    or type(line) not in (int, float) or not 0 <= line <= 150
                    or type(over) not in (int, float) or not 0 <= over <= 100):
                continue
            actual = getattr(player, 'nba_' + PROP_BOX_STATS[stat])
            daily = quote.get('daily_stat')
            if pd.isna(actual):
                continue
            if type(daily) not in (int, float) or not math.isfinite(daily) or daily < 0:
                daily = None
            outcome = 'Push' if actual == line else 'Over' if actual > line else 'Under'
            rows.append(dict(
                fanduel_id=player.fanduel_id, stat=stat, bookmaker=book, quoted_at=stamp.isoformat(),
                line=line, daily_stat=daily, actual=actual, outcome=outcome, nba_source=player.nba_source,
                fair_over_pct=over, line_distance=abs(actual - line),
                daily_absolute_error=abs(actual - daily) if daily is not None else None,
                brier=(over / 100 - (outcome == 'Over')) ** 2 if outcome != 'Push' else None,
            ))
    return (pd.DataFrame(rows).drop_duplicates(['fanduel_id', 'stat', 'bookmaker'], keep=False)
            if rows else pd.DataFrame())


def summarize_player_props(quotes):
    """Compare medians of book thresholds and DAILY on equal player-stat samples."""
    if quotes.empty:
        return pd.DataFrame()
    players = quotes.groupby(['stat', 'fanduel_id'], sort=True).agg(
        market_threshold=('line', 'median'), books=('bookmaker', 'nunique'),
        actual=('actual', 'first'), daily_stat=('daily_stat', 'first'),
        daily_versions=('daily_stat', 'nunique'),
    )
    paired = players.loc[players.daily_versions.eq(1)].copy()
    if paired.empty:
        return pd.DataFrame()
    paired['daily_error'] = (paired.daily_stat - paired.actual).abs()
    paired['threshold_distance'] = (paired.market_threshold - paired.actual).abs()
    paired['threshold_closer'] = (paired.daily_error - paired.threshold_distance).round(2).gt(0)
    return paired.groupby('stat').agg(
        paired_players=('actual', 'size'), median_books=('books', 'median'),
        daily_mae=('daily_error', 'mean'), mean_threshold_distance=('threshold_distance', 'mean'),
        threshold_closer_players=('threshold_closer', 'sum'),
    ).reset_index()
