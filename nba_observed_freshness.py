"""Compare independently retrieved public responses for NBA research review."""
from collections import Counter
from datetime import timedelta
from hashlib import sha256
import json
import re

from evidence import source_family
from provider_identity import deduplicate_forecasts
from nba_distribution_review import bounded, timestamp
from prelock import official_changes, official_state_history, team_opportunity_changes
from slate_import import matchup_key, team_code
from slate_research import DFF, ET, NBA_HOUSE, PROPSIMS, ROTOGRINDERS, RW_MINUTES, match_public

ARTIFACT = 'nba_observed_projection_freshness.json'
MAX_BYTES = 8 * 1024 * 1024
WINDOW = timedelta(hours=6)
SOURCES = {'points': {DFF, PROPSIMS, ROTOGRINDERS},
           'minutes': {NBA_HOUSE, RW_MINUTES, PROPSIMS, ROTOGRINDERS}}
ASSUMPTIONS = ('basis', 'basis_attested', 'forecast_statistic', 'role', 'conditional_on_playing',
               'play_probability')


def scoring_observations(records, *, slate=None, as_of=None):
    """Keep normal admissions; admit explicitly reviewed ordinary point pairs.

    A review is not provider attestation. The original false attestation is
    retained, so missing-baseline fallback still rejects these observations.
    No timestamp is supplied by the review. Native news/identity/freshness
    checks and the pinned blend weights still apply after this step.
    """
    records = list(records)
    approved = set()
    if slate is not None and as_of is not None:
        cutoff = timestamp(as_of)
        groups = {}
        for index, row in enumerate(records):
            review = row.get('operator_consensus_review')
            capture = row.get('numerical_capture')
            if (not isinstance(review, dict) or not isinstance(capture, dict)
                    or row.get('fallback_basis_attested') is not False
                    or (row.get('source') not in SOURCES['points'] and not row.get('registered_review_family'))
                    or row.get('projection_basis') != 'unconditional'
                    or row.get('conditional_on_playing') not in (None, False)
                    or review.get('decision') != 'reviewed_ordinary_fd_points'
                    or review.get('slate_date') != slate.isoformat()
                    or review.get('fanduel_id') != row.get('fanduel_id')
                    or review.get('source') != row.get('source')
                    or review.get('capture_sha256') != capture.get('sha256')
                    or review.get('points') != row.get('points')
                    or not str(review.get('reason') or '').strip()
                    or capture.get('slate_date') != slate.isoformat()
                    or capture.get('url') != row.get('source')
                    or not re.fullmatch(r'[a-f0-9]{64}', str(capture.get('sha256', '')))):
                continue
            from nba_snapshot_windows import point_time
            published = timestamp(point_time(row))
            retrieved = timestamp(capture.get('retrieved_at'))
            point = bounded(row.get('points'), 0, 150)
            family = source_family(row['source'])
            if row.get('registered_review_family'):
                from nba_registered_provider import family_for_provider_url
                if family_for_provider_url(row['source']) != row['registered_review_family']:
                    continue
                family = row['registered_review_family']
            if (cutoff is None or published is None or retrieved is None or point is None
                    or family is None or not cutoff - WINDOW <= published <= retrieved <= cutoff
                    or retrieved.tz_convert(ET).date() != slate):
                continue
            key = (row.get('fanduel_id'), row.get('player'), row.get('team'), matchup_key(row.get('game', '')))
            if not all(key):
                continue
            groups.setdefault(key, []).append(dict(row, _position=index, family=family, points=point))
        for group in groups.values():
            if len({row['family'] for row in group}) != len(group):
                continue
            distinct, conflict = deduplicate_forecasts(group, signature=lambda item: item['points'])
            values = [item['points'] for item in distinct]
            if not conflict and len(values) >= 2 and max(values)-min(values) <= 4:
                approved.update(item['_position'] for item in distinct)
    for index, row in enumerate(records):
        if row.get('fallback_basis_attested') is not False or index in approved:
            result = {key: value for key, value in row.items() if key != 'numerical_capture'}
            if isinstance(row.get('numerical_capture'), dict) and (row.get('published_at') or index in approved):
                result['capture_sha256'] = row['numerical_capture'].get('sha256')
            if index in approved:
                result['retrieved_at'] = row['numerical_capture']['retrieved_at']
                result['reviewed_capture'] = dict(row['numerical_capture'])
            yield result


def _game_windows(schedule, slate):
    tips, ambiguous = {}, set()
    for entry in schedule:
        if not isinstance(entry, dict):
            continue
        away, home = (team_code((entry.get(side) or {}).get('teamTricode', ''))
                      for side in ('awayTeam', 'homeTeam'))
        game = matchup_key(f'{away}@{home}')
        if game in tips:
            ambiguous.add(game)
        tip = timestamp(entry.get('gameTimeUtc'))
        actual = timestamp(entry.get('actualStartTimeUTC'))
        status = str(entry.get('gameStatus'))
        if (not away or not home or away == home or tip is None or tip.tz_convert(ET).date() != slate
                or (status != '1' and (status not in {'2', '3'} or actual is None))):
            ambiguous.add(game)
            continue
        tips[game] = min(tip, actual) if actual is not None else tip
    return {game: tip for game, tip in tips.items() if game not in ambiguous}


def _collect(pool, slate, cutoff, schedule, notes, points):
    tips = _game_windows(schedule, slate)
    players = pool.set_index('fanduel_id')
    result = []
    for metric, records in [('points', points), ('minutes', notes)]:
        candidates = [row for row in records if row.get('source') in SOURCES[metric]
                      and isinstance(row.get('numerical_capture'), dict)]
        for row in match_public(pool, candidates, slate=slate):
            capture = row['numerical_capture']
            source, player_id = row['source'], row['fanduel_id']
            expected_url = f'{source}/{slate.isoformat()}' if source == NBA_HOUSE else source
            retrieved = timestamp(capture.get('retrieved_at'))
            published_raw = row.get('published_at', capture.get('published_at'))
            published = timestamp(published_raw)
            digest = capture.get('sha256')
            player = players.loc[player_id]
            tip = tips.get(matchup_key(player.game))
            value = bounded(row.get(metric), 0, 150 if metric == 'points' else 48)
            if (capture.get('slate_date') != slate.isoformat() or capture.get('url') != expected_url
                    or not isinstance(digest, str) or not re.fullmatch(r'[a-f0-9]{64}', digest)
                    or tip is None or retrieved is None or not cutoff - WINDOW <= retrieved <= cutoff
                    or retrieved.tz_convert(ET).date() != slate or retrieved >= tip or value is None
                    or (published_raw is not None and (published is None or published > retrieved))):
                continue
            basis = row.get('projection_basis', capture.get('projection_basis'))
            attested = row.get('fallback_basis_attested', basis is not None)
            result.append(dict(
                fanduel_id=player_id, player=player.fanduel_name, team=player.team, game=player.game,
                source=source, family=source_family(source), metric=metric, value=value,
                raw_url=expected_url, raw_sha256=digest, retrieved_at=retrieved.isoformat(),
                published_at=published.isoformat() if published is not None else None,
                input_basis_label=basis, basis=basis if attested else None, basis_attested=attested,
                forecast_statistic=row.get('forecast_statistic', capture.get('forecast_statistic')),
                role=row.get('role') or None, conditional_on_playing=row.get('conditional_on_playing'),
                play_probability=bounded(row.get('play_probability'), 0, 1),
            ))
    counts = Counter(map(_key, result))
    return {_key(row): row for row in result if counts[_key(row)] == 1}


def _key(row):
    return row['fanduel_id'], row['source'], row['metric']


def _load_prior(raw, scope, cutoff):
    if not raw or len(raw) > MAX_BYTES:
        return {}
    try:
        payload = json.loads(raw)
        if payload.get('scope') != scope or payload.get('version') != 1:
            return {}
        rows = payload['rows']
        saved = {_key(row['capture']): row for row in rows}
        if len(saved) != len(rows):
            return {}
        return {key: row for key, row in saved.items()
                if (t := timestamp(row['capture']['retrieved_at'])) is not None and t <= cutoff}
    except (ValueError, KeyError, TypeError, AttributeError):
        return {}


def _latest_news(pool, audit, cutoff):
    if audit.empty:
        return {}, {}
    events = official_changes(official_state_history(audit, cutoff))
    team = pool.set_index('fanduel_id').team
    team_events = team_opportunity_changes(pool, events)
    return (events.groupby('fanduel_id').observed_at.max().to_dict(),
            team_events.groupby(team_events.fanduel_id.map(team)).observed_at.max().to_dict())


def _comparison(previous, current, news):
    earlier, later = map(timestamp, (previous['retrieved_at'], current['retrieved_at']))
    prior_pub, current_pub = map(timestamp, (previous['published_at'], current['published_at']))
    status = 'No visible change'
    if any(previous[field] != current[field] for field in ASSUMPTIONS):
        status = 'Provider assumptions changed'
    elif prior_pub is not None and (current_pub is None or current_pub < prior_pub):
        status = 'Provider publication moved backward or disappeared'
    elif previous['value'] != current['value']:
        status = ('Observed value change' if previous['raw_sha256'] != current['raw_sha256']
                  else 'Conflicting values for the same response')
    news_context = None
    if news is not None:
        if news <= earlier:
            news_context = 'Entire interval after reviewed news'
        elif news <= later:
            news_context = 'Interval includes reviewed news'
        else:
            news_context = 'Interval predates reviewed news'
    return dict(status=status, interval_start=earlier.isoformat(), interval_end=later.isoformat(),
                reviewed_news_at=news.isoformat() if news is not None else None,
                news_context=news_context,
                shadow_timing_support=(status == 'Observed value change' and current_pub is None
                                       and (news is None or news <= earlier)))


def observed_freshness(pool, slate, contest, as_of, schedule, notes, points, audit, *, revision, previous=None):
    """Save same-provider intervals for review without producing scoring inputs.

    A response hash and bounded observations bracket visible values. They
    cannot establish publication, origin-server freshness, forecast basis,
    or an independent second source.
    """
    cutoff = timestamp(as_of)
    if cutoff is None:
        raise ValueError('Observed freshness requires a timezone-aware cutoff.')
    scope = dict(slate_date=slate.isoformat(), contest_sha256=sha256(contest).hexdigest(),
                 model_revision=revision)
    saved = _load_prior(previous, scope, cutoff) if revision else {}
    current = _collect(pool, slate, cutoff, schedule, notes, points)
    if not saved and not current:
        return None
    individual_news, team_news = _latest_news(pool, audit, cutoff)
    for key, capture in current.items():
        before = saved.get(key, {}).get('capture')
        if before is None:
            saved[key] = dict(capture=capture)
        elif (earlier := timestamp(before['retrieved_at'])) < timestamp(capture['retrieved_at']):
            last_change = saved[key].get('last_value_change')
            boundary = max((stamp for stamp in (individual_news.get(capture['fanduel_id']),
                                                team_news.get(capture['team'])) if stamp is not None),
                           default=None)
            comparison = (_comparison(before, capture, boundary) if earlier >= cutoff - WINDOW
                          else dict(status='Earlier observation was outside the review window'))
            if comparison['status'] == 'Observed value change':
                last_change = dict(previous=before, current=capture, **comparison)
            saved[key] = dict(capture=capture, **comparison)
            if last_change is not None:
                saved[key]['last_value_change'] = last_change
    return dict(version=1, scope=scope, use='shadow_reference_only',
                rows=[saved[key] for key in sorted(saved)])
