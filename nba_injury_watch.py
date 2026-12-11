"""Bounded public league injury evidence for the active contest review."""
from datetime import datetime, timedelta
import json
import re

import pandas as pd

from nba_distribution_review import timestamp
from prelock import OFFICIAL_STATUS, REQUIRED, review_prelock_evidence
from slate_import import matchup_key, team_code
from slate_research import ET, INJURY_HOST, REPORT_FILENAME, match_public


def report_window(schedule, games, started, complete, now, slate):
    """Return open contest games during the pre-tip and late-swap review window."""
    if not complete or now.date() != slate:
        return set()
    opened = {matchup_key(game) for game in games} - started
    tips = {}
    for entry in schedule:
        away, home = (team_code((entry.get(side) or {}).get('teamTricode', ''))
                      for side in ('awayTeam', 'homeTeam'))
        game = matchup_key(f'{away}@{home}')
        if game in opened:
            tip = timestamp(entry.get('gameTimeUtc'))
            if game in tips or tip is None or tip <= now:
                return set()
            tips[game] = tip
    if not tips or tips.keys() != opened:
        return set()
    return opened if started or min(tips.values()) - now <= timedelta(minutes=30) else set()


def _report_key(row):
    return tuple(row.get(key) for key in ('player', 'team', 'game', 'source', 'status', 'observed_at'))


def merge_reports(earlier, records, now):
    """Retain first observation times and deduplicate repeat downloads."""
    seen = {}
    cutoff = now - timedelta(hours=6)
    for row in (*earlier, *records):
        stamp = timestamp(row.get('observed_at'))
        if stamp is None or not cutoff <= stamp <= now:
            continue
        seen.setdefault(_report_key(row), row)
    return list(seen.values())


def supplement_reports(notes, records):
    """Use the watch copy of a report row when the baseline also has it."""
    identities = {_report_key(row) for row in records}
    return [*records, *(row for row in notes if _report_key(row) not in identities)]


def restore_watch_records(raw, pool, slate, now):
    """Recover only timely report rows with their original league identity and clocks."""
    if not raw or now.date() != slate:
        return []
    try:
        rows = json.loads(raw)['records']
    except (ValueError, KeyError, TypeError):
        return []
    if not isinstance(rows, list):
        return []
    validated = []
    for row in rows:
        if (not isinstance(row, dict) or row.get('official') is not True
                or row.get('independent_group') != 'nba' or str(row.get('status')) not in OFFICIAL_STATUS
                or row.get('slate_date') != slate.isoformat() or row.get('starter') or row.get('role')
                or row.get('minutes') is not None or not re.fullmatch(r'[a-f0-9]{64}', str(row.get('raw_sha256')))):
            continue
        url = row.get('source', '')
        if not isinstance(url, str) or not url.startswith(INJURY_HOST):
            continue
        match = REPORT_FILENAME.fullmatch(url.removeprefix(INJURY_HOST))
        if match is None:
            continue
        try:
            issued = datetime.strptime(' '.join(match.groups()), '%Y-%m-%d %I_%M%p').replace(tzinfo=ET)
        except ValueError:
            continue
        published = timestamp(row.get('published_at'))
        acquired = timestamp(row.get('retrieved_at'))
        if (published is not None and acquired is not None
                and now - timedelta(hours=6) <= published <= acquired <= now
                and published == timestamp(row.get('observed_at')) == issued):
            validated.append(row)
    return match_public(pool, validated, slate=slate)


def _starter_team(row):
    return matchup_key(row['game']), row['team']


def review_watched_starters(pool, baseline, received, previous, schedule, games, slate, now, freshness):
    """Keep first coherent observations for scoring and latest captures for review."""
    from nba_prelock_availability_receipt import audit_starters

    previous = previous or {}
    earliest = now - timedelta(minutes=freshness)
    captures = {}
    for row in [*previous.get('captures', []), *received]:
        stamp = timestamp(row.get('retrieved_at'))
        if stamp is not None and earliest <= stamp <= now:
            captures[(row['source'], *_starter_team(row), row['player'], stamp)] = row
    marks = previous.get('marks', {}).copy()
    disputes = []
    if games:
        candidates = {(*_starter_team(row), row.get('source'), row.get('player'), row.get('retrieved_at')): row
                      for row in [*baseline, *captures.values()] if row.get('starter') == 'starter'}
        evidence = list(candidates.values())
        reports = audit_starters(pool, evidence, schedule, slate=slate, checked_at=now, freshness_minutes=freshness)
        matched = match_public(pool, evidence, slate=slate)
        for report in reports['teams']:
            team = report['game'], report['team']
            if team[0] not in games:
                continue
            if 'confirmed_starter_sources_disagree' in report['reasons']:
                disputes.append(team[1])
                marks[team] = []
            if report['reasons'] or set(report['starter_ids']) == {row['fanduel_id'] for row in marks.get(team, [])}:
                continue
            marks[team] = [row for row in matched if _starter_team(row) == team
                           and row['source'] == report['source'] and row['fanduel_id'] in report['starter_ids']
                           and timestamp(row.get('retrieved_at')) == timestamp(report['retrieved_at'])]
    return dict(captures=list(captures.values()), marks=marks, disputes=disputes)


def watched_starter_notes(notes, watched):
    if not watched:
        return notes, notes
    marks = watched['marks']
    scored = [row for row in notes if row.get('starter') != 'starter' or _starter_team(row) not in marks]
    scored.extend(row for rows in marks.values() for row in rows)
    observed = {_report_key(row): row for row in [*notes, *watched['captures']]}
    return scored, list(observed.values())


def changed_statuses(pool, previous, current, open_games, now):
    """Return actionable latest league statuses in games that can still be edited."""
    columns = sorted(REQUIRED | {'retrieved_at'})

    def latest(records):
        matched = match_public(pool, records, slate=now.astimezone(ET).date())
        if not matched:
            return {}
        frame = review_prelock_evidence(pool, pd.DataFrame(matched).reindex(columns=columns), now)
        frame = frame.loc[frame.official & frame.review.eq('Reviewed') &
                          frame.independent_group.eq('nba') & frame.status.isin(OFFICIAL_STATUS)]
        frame = frame.loc[frame.observed_at.eq(frame.groupby('fanduel_id').observed_at.transform('max'))]
        return frame.groupby('fanduel_id').agg(
            status=('status', lambda values: tuple(sorted(set(values)))),
            published_at=('observed_at', 'max'),
            sources=('source', lambda values: sorted(set(values))),
        ).to_dict('index')

    before, after = latest(previous), latest(current)
    changes = []
    players = pool.set_index('fanduel_id')
    for pid, news in sorted(after.items()):
        status = news['status']
        row = players.loc[pid]
        if matchup_key(row.game) not in open_games:
            continue
        prior = before.get(pid, {}).get('status')
        contest_hold = str(row.get('injury_flag', '')).strip().upper() in {'O', 'OUT', 'D', 'Q', 'GTD'}
        if status == prior or (prior is None and status in {('available',), ('probable',)} and not contest_hold):
            continue
        changes.append(dict(fanduel_id=pid, player=row.fanduel_name, team=row.team, game=row.game,
                            status=' / '.join(status), previous_status=' / '.join(prior or ()),
                            published_at=news['published_at'].isoformat(), sources=news['sources'],
                            publication_to_detection_seconds=(now - news['published_at']).total_seconds()))
    return changes
