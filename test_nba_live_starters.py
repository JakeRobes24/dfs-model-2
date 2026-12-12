from copy import deepcopy
from datetime import date, datetime
from hashlib import sha256
import json
from urllib.error import HTTPError

import pandas as pd
import pytest

import slate_research
from nba_live_starters import official_starter_research, starter_window
from nba_prelock_availability_receipt import audit_starters


DAY = date(2026, 12, 4)
TIP = '2026-12-05T00:00:00Z'
CHECK = datetime.fromisoformat('2026-12-04T23:50:00Z')
SCHEDULE = dict(gameId='0022601202', gameStatus=1, gameTimeUtc=TIP,
                awayTeam=dict(teamTricode='PHI', teamId=1610612755),
                homeTeam=dict(teamTricode='ATL', teamId=1610612737))
SOURCE = 'https://www.nba.com/game/phi-vs-atl-0022601202/box-score'


def player(index, starter):
    return dict(personId=10000 + index, firstName='Player', familyName=chr(65 + index),
                status='ACTIVE', starter=starter, played='0', statistics={'minutes': 'PT0S'})


def live_box():
    game = {key: deepcopy(SCHEDULE[key]) for key in ('gameId', 'gameStatus', 'awayTeam', 'homeTeam')}
    game.update(gameTimeUTC=TIP, gameCode='20261204/PHIATL', gameStatusText='7:00 pm ET', period=0)
    game['awayTeam'].update(score=0, players=[player(i, '1' if i < 5 else '0') for i in range(7)])
    game['homeTeam'].update(score=0, players=[player(i, '1' if i < 12 else '0') for i in range(7, 14)])
    return game


def box_html(game):
    data = {'props': {'pageProps': {'game': game}}}
    return f'<script id="__NEXT_DATA__">{json.dumps(data)}</script>'.encode()


def acquire(game, **kwargs):
    raw = box_html(game)
    calls = []

    def load(url):
        calls.append(url)
        return raw

    args = dict(load=load, clock=lambda: CHECK)
    args.update(kwargs)
    notes, detail = official_starter_research(DAY, [SCHEDULE], ['PHI@ATL'], CHECK, **args)
    return notes, detail, raw, calls


def test_complete_league_capture_keeps_claim_scope_and_provenance():
    clock = iter([CHECK, datetime.fromisoformat('2026-12-04T23:50:01Z')])
    notes, detail, raw, calls = acquire(live_box(), clock=lambda: next(clock))
    assert calls == [SOURCE]
    assert detail == 'PHI@ATL: 2/2 explicit starter fives'
    assert {row['nba_id'] for row in notes} == {str(i) for i in (*range(10000, 10005), *range(10007, 10012))}
    assert all(row['official'] is True and row['starter'] == 'starter' and row['status'] == ''
               and row['role'] == '' and row['minutes'] is None for row in notes)
    assert all(row['published_at'] is None and row['requested_at'] == CHECK.isoformat()
               and row['retrieved_at'] == row['observed_at'] == '2026-12-04T23:50:01+00:00'
               and row['capture_sha256'] == sha256(raw).hexdigest() for row in notes)


def test_league_pregame_zero_flags_and_incomplete_five_leave_team_unconfirmed():
    game = live_box()
    game['awayTeam']['players'] = []
    game['homeTeam']['players'][0]['starter'] = '0'
    notes, detail, _, _ = acquire(game)
    assert notes == []
    assert detail == 'PHI@ATL: 0/2 explicit starter fives'


@pytest.mark.parametrize('field,value', [
    ('gameId', '0022601203'), ('gameStatus', 2), ('gameStatus', 3), ('period', 1),
    ('actualStartTimeUTC', TIP), ('gameTimeUTC', '2026-12-03T00:00:00Z'),
    ('gameCode', '20261203/PHIATL'), ('gameStatusText', 'Postponed'),
])
def test_rejects_wrong_game_or_started_payload(field, value):
    notes, detail, _, _ = acquire(dict(live_box(), **{field: value}))
    assert notes == []
    assert 'Unavailable' in detail


@pytest.mark.parametrize('field,value', [
    ('personId', 10001), ('starter', True), ('status', 'INACTIVE'), ('played', '1'),
    ('statistics', {'minutes': 'PT1M'}),
])
def test_rejects_inconsistent_pretip_player_evidence(field, value):
    game = live_box()
    game['awayTeam']['players'][0][field] = value
    assert acquire(game)[0] == []


def test_fetch_abandons_sample_that_crossed_tip():
    checks = iter([CHECK, datetime.fromisoformat(TIP)])
    assert acquire(live_box(), clock=lambda: next(checks))[0] == []


@pytest.mark.parametrize('day,schedule,games,checked_at', [
    (date(2026, 12, 3), [SCHEDULE], ['PHI@ATL'], CHECK),
    (DAY, [SCHEDULE, SCHEDULE], ['PHI@ATL'], CHECK),
    (DAY, [SCHEDULE], ['DET@DEN'], CHECK),
    (DAY, [SCHEDULE], ['PHI@ATL'], datetime.fromisoformat('2026-12-04T23:35:00Z')),
    (DAY, [SCHEDULE], ['PHI@ATL'], datetime.fromisoformat(TIP)),
])
def test_official_requests_are_scoped_before_network_access(day, schedule, games, checked_at):
    def unexpected(url):
        pytest.fail(f'Unexpected request {url}')

    assert official_starter_research(day, schedule, games, checked_at, load=unexpected)[0] == []
    assert starter_window(schedule, games, checked_at, day) == set()


def test_access_denial_is_an_explicit_source_result():
    def denied(url):
        raise HTTPError(url, 403, 'Forbidden', {}, None)

    notes, detail, _, _ = acquire(live_box(), load=denied)
    assert not notes
    assert detail == 'PHI@ATL: Unavailable: access denied'


def test_starter_receipt_keeps_independent_fives_and_records_conflict():
    from nba_injury_watch import review_watched_starters, watched_starter_notes

    notes, _, _, _ = acquire(live_box())
    teams = ['PHI'] * 7 + ['ATL'] * 7
    pool = pd.DataFrame([dict(fanduel_id=f'137533-{i}', fanduel_name=f'Player {chr(65 + i)}', team=team,
                              game='PHI@ATL') for i, team in enumerate(teams)])
    other = [dict(row, source=slate_research.RW_LINEUPS, independent_group='rotowire')
             for row in notes if row['team'] == 'PHI']
    combined = audit_starters(pool, notes + other, [SCHEDULE], slate=DAY, checked_at=CHECK, freshness_minutes=5)
    assert combined['confirmed_teams'] == 2
    phi = next(row for row in combined['teams'] if row['team'] == 'PHI')
    assert phi['source'] == SOURCE
    assert [row['source_type'] for row in phi['provider_captures']] == ['nba_live_box', 'provider_reported_confirmed']
    watched = review_watched_starters(pool, [], notes, None, [SCHEDULE], {'ATL/PHI'}, DAY, CHECK, 5)
    assert len(watched['marks']['ATL/PHI', 'PHI']) == 5

    other[0]['player'] = 'Player F'
    disputed = audit_starters(pool, notes + other, [SCHEDULE], slate=DAY, checked_at=CHECK, freshness_minutes=5)
    phi = next(row for row in disputed['teams'] if row['team'] == 'PHI')
    assert disputed['confirmed_teams'] == 1
    assert phi['reasons'] == ['confirmed_starter_sources_disagree']
    watched = review_watched_starters(pool, notes, other, watched, [SCHEDULE], {'ATL/PHI'}, DAY, CHECK, 5)
    scored_notes, observed = watched_starter_notes(notes, watched)
    assert watched['disputes'] == ['PHI']
    assert all(row['team'] == 'ATL' for row in scored_notes)
    assert {row['source'] for row in observed if row['team'] == 'PHI'} == {SOURCE, slate_research.RW_LINEUPS}

    extra = dict(other[0], player='Unknown player')
    report = audit_starters(pool, other + [extra] + [row for row in notes if row['team'] == 'ATL'], [SCHEDULE],
                            slate=DAY, checked_at=CHECK, freshness_minutes=5)
    phi = next(row for row in report['teams'] if row['team'] == 'PHI')
    assert report['confirmed_teams'] == 1
    assert phi['reasons'] == ['incomplete_or_ambiguous_starter_identities']


def test_fast_rotowire_path_fetches_only_the_lineups_page(monkeypatch):
    rows = ''.join(f'<li><span class="lineup__pos"></span><a title="Player {chr(65 + i)}"></a></li>'
                   for i in range(5))
    raw = f'''<main data-gamedate="{DAY}"><div class="lineup is-nba">
        <span class="lineup__time">7:00 PM ET</span>
        <span class="lineup__team is-visit"><img alt="PHI"></span>
        <span class="lineup__team is-home"><img alt="ATL"></span>
        <ul class="lineup__list is-visit"><li class="lineup__status is-confirmed"></li>{rows}</ul>
        <ul class="lineup__list is-home"><li class="lineup__status is-expected"></li>{rows}</ul>
        </div></main>'''.encode()
    calls = []

    def fetch(url):
        calls.append(url)
        return raw

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return CHECK.astimezone(tz)

    monkeypatch.setattr(slate_research, 'fetch', fetch)
    monkeypatch.setattr(slate_research, 'datetime', Clock)
    notes, pretip = slate_research.rotowire_starter_research(DAY, CHECK)
    assert pretip == {'PHI': 'PHI@ATL', 'ATL': 'PHI@ATL'}
    assert starter_window([SCHEDULE], ['PHI@ATL'], CHECK, DAY) == {'ATL/PHI'}
    assert calls == [slate_research.RW_LINEUPS]
    assert len(notes) == 5 and {row['team'] for row in notes} == {'PHI'}
    assert all(row['capture_sha256'] == sha256(raw).hexdigest() and row['published_at'] is None for row in notes)
