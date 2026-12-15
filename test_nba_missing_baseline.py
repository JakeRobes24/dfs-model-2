from datetime import datetime, timedelta
import json
from urllib.error import HTTPError

import pandas as pd
import pytest

from slate_research import DFF, INJURY_INDEX, PROPSIMS, ROTOGRINDERS, historical_context, league_injuries, score_slate
from test_provisional_minutes_order import inputs


NOW = pd.Timestamp('2026-11-24T21:00:00Z')
PUBLISHED = '2026-11-24T20:15:00Z'
FETCHED = '2026-11-24T20:20:00Z'
PLAYER = '100-1'


def points(source, points=30, minutes=None, **changes):
    return dict(dict(fanduel_id=PLAYER, source=source, points=points, paired_minutes=minutes,
                     published_at=PUBLISHED, observed_at=PUBLISHED, retrieved_at=FETCHED,
                     projection_basis='unconditional'), **changes)


def missing_pool():
    pool, history, note = inputs()
    return pool.assign(team='BOS', projected_fd_points=float('nan'), projected_minutes=float('nan')), history, note


def test_positive_daily_keeps_the_incumbent_blend_with_same_inputs():
    pool, history, _ = inputs()
    forecasts = [points(DFF, 33), points(PROPSIMS, 34)]
    scored, _ = score_slate(pool, history, [], forecasts, NOW)
    assert not scored.at[0, 'fallback_projection_applied']
    assert scored.at[0, 'projected_fd_points'] == 31.2
    assert scored.at[0, 'adjusted_fd_points'] == pytest.approx(.6 * 31.2 + .4 * 33.5)


def test_shared_projected_points_do_not_trigger_strict_blend_or_recover_a_gap():
    pool, history, _ = inputs()
    feed = ['Shared basketball forecasts']
    forecasts = [points(DFF, 32, projection_lineages=feed), points(ROTOGRINDERS, 32, projection_lineages=feed)]
    for current in (pool, missing_pool()[0]):
        result, _ = score_slate(current, history, [], forecasts, NOW)
        row = result.iloc[0]
        assert row.projection_source_count == 1
        assert row.blend_status != '60/40 blend applied'
        assert not row.fallback_projection_applied


def test_dated_dff_board_without_availability_basis_cannot_vote_for_fallback(monkeypatch):
    from slate_research import dff_projections

    board = b'''Updated At: Tue, Nov 24, 2026, 3:15 PM ET
      <table><tr><th>FD FP PROJECTED</th></tr><tr class="projections-listing" data-start_date="2026-11-24"
        data-ppg_proj="33" data-name="Example Player" data-team="BOS" data-opp="NYK"></tr></table>'''
    monkeypatch.setattr('slate_research.fetch', lambda _: board)
    source_rows, _ = dff_projections(NOW.date(), NOW)
    assert source_rows[0]['fallback_basis_attested'] is False
    forecasts = [dict(source_rows[0], fanduel_id=PLAYER, retrieved_at=FETCHED), points(PROPSIMS, 34)]

    pool, history, _ = inputs()
    legacy, _ = score_slate(pool, history, [], forecasts, NOW)
    assert legacy.at[0, 'adjusted_fd_points'] == pytest.approx(.6 * 31.2 + .4 * 33.5)

    pool, history, _ = missing_pool()
    missing, _ = score_slate(pool, history, [], forecasts, NOW)
    assert not missing.at[0, 'fallback_projection_applied']
    assert pd.isna(missing.at[0, 'adjusted_fd_points'])
    evidence = json.loads(missing.at[0, 'fallback_inputs_json'])
    assert [item['family'] for item in evidence['points']] == ['propsims']


@pytest.mark.parametrize('bad', [
    dict(retrieved_at=None), dict(retrieved_at='2026-11-24T21:15:00Z'),
    dict(retrieved_at='2026-11-24T20:10:00Z'), dict(projection_basis='conditional'),
    dict(published_at='2026-11-24T13:00:00Z'), dict(published_at='2026-11-24 20:15'),
    dict(source=DFF), dict(points=44),
])
def test_unverified_or_disagreeing_sources_cannot_replace_daily(bad):
    pool, history, _ = missing_pool()
    forecasts = [points(DFF), dict(points(PROPSIMS, 31), **bad)]
    scored, _ = score_slate(pool, history, [], forecasts, NOW)
    assert not scored.at[0, 'fallback_projection_applied']
    assert pd.isna(scored.at[0, 'adjusted_fd_points'])
    assert scored.at[0, 'fallback_reason']


def test_direct_fallback_times_and_duplicate_conflicts():
    pool, history, _ = missing_pool()
    forecasts = [points(DFF, 30, 28), points(PROPSIMS, 32, 30)]
    scored, _ = score_slate(pool, history, [], forecasts, NOW)
    assert scored.at[0, 'fallback_fd_points'] == 31
    assert scored.at[0, 'adjusted_minutes'] == 29
    evidence = json.loads(scored.at[0, 'fallback_inputs_json'])
    assert {row['family'] for row in evidence['points']} == {'daily-fantasy-fuel', 'propsims'}
    assert all(row['retrieved_at'] == FETCHED for row in evidence['points'])
    conflict = [*forecasts, points(PROPSIMS, 33, 30), points(ROTOGRINDERS, 31, 29)]
    scored, _ = score_slate(pool, history, [], conflict, NOW)
    assert scored.at[0, 'fallback_reason'] == 'Conflicting current numerical or role evidence'
    assert pd.isna(scored.at[0, 'adjusted_fd_points'])


@pytest.mark.parametrize('statistic', ['overall_median', 'conditional_median', 'fd_p85', 'unknown'])
def test_incompatible_statistic_never_replaces_missing_daily(statistic):
    forecasts = [points(DFF, 30, 28, forecast_statistic='expected_fd_points'),
                 points(PROPSIMS, 32, 30, forecast_statistic=statistic)]
    pool, history, _ = missing_pool()
    scored, _ = score_slate(pool, history, [], forecasts, NOW)
    assert pd.isna(scored.at[0, 'adjusted_fd_points'])
    assert [item['family'] for item in json.loads(scored.at[0, 'fallback_inputs_json'])['points']]==['daily-fantasy-fuel']
    daily, history, _ = inputs()
    incumbent, _ = score_slate(daily, history, [], forecasts, NOW)
    assert incumbent.at[0, 'adjusted_fd_points']==pytest.approx(.6*31.2+.4*31)


def test_post_scratch_minutes_and_role_compatible_official_rate_can_replace_daily():
    pool, history, note = missing_pool()
    pool = pd.concat([pool, pool.assign(fanduel_id='100-2', fanduel_name='Teammate')], ignore_index=True)
    slate = NOW.date()
    boxes = []
    for age in (2, 4, 6):
        game_id = f'00226000{age:02d}'
        boxes.append(dict(player='Example Player', team='BOS', game_date=slate - timedelta(days=age),
                          nba_id='21', minutes=25, points=20, reboundsTotal=5, assists=4, steals=1,
                          blocks=0, turnovers=2, started=True, game_id=game_id,
                          source=f'https://www.nba.com/game/atl-vs-bos-{game_id}/box-score',
                          effective_basis='verified_final_observation', retrieved_at=FETCHED))
    history = historical_context(pool, pd.DataFrame(), boxes, slate)
    minutes = [dict(note(src, family, 30 + i * 2), observed_at=PUBLISHED, published_at=PUBLISHED,
                    retrieved_at=FETCHED, projection_basis='unconditional')
               for i, (src, family) in enumerate([(PROPSIMS, 'propsims'), (ROTOGRINDERS, 'rotogrinders')])]
    starter = dict(note('Official', 'league', None), official=True, starter='starter',
                   observed_at='2026-11-24T20:00:00Z')
    scratch = dict(starter, fanduel_id='100-2', status='out', starter='', observed_at='2026-11-24T20:25:00Z')
    scored, _ = score_slate(pool, history, [*minutes, starter, scratch], [], NOW)
    assert pd.isna(scored.at[0, 'fallback_fd_points'])
    refreshed = [dict(row, published_at='2026-11-24T20:30:00Z', retrieved_at='2026-11-24T20:35:00Z')
                 for row in minutes]
    scored, _ = score_slate(pool, history, [*refreshed, starter, scratch], [], NOW)
    assert scored.at[0, 'fallback_method'] == 'reviewed_minutes_times_historical_rate'
    assert scored.at[0, 'adjusted_minutes'] == 31
    assert scored.at[0, 'fallback_fd_points'] == pytest.approx(31 * 33 / 25)
    assert not scored.at[1, 'eligible'] and not scored.at[1, 'fallback_projection_applied']
    bench = dict(starter, starter='bench')
    scored, _ = score_slate(pool, history, [*refreshed, bench, scratch], [], NOW)
    assert not scored.at[0, 'fallback_projection_applied']


@pytest.mark.parametrize('status', ['questionable', 'doubtful', 'out'])
def test_fresh_availability_hold_overrides_two_agreeing_forecasts(status):
    pool, history, note = missing_pool()
    official = dict(note('Official', 'league', None), official=True, status=status)
    scored, _ = score_slate(pool, history, [official], [points(DFF), points(PROPSIMS, 31)], NOW)
    assert scored.at[0, 'fallback_reason'] == 'Availability or eligibility hold'
    assert not scored.at[0, 'fallback_projection_applied']


def test_live_injury_comparison_keeps_repeat_provenance_without_reviving_omitted_rows(monkeypatch):
    pool, history, note = missing_pool()
    teammate = pool.assign(fanduel_id='100-2', fanduel_name='Teammate')
    pool = pd.concat([pool, teammate], ignore_index=True)
    prior = pd.Timestamp('2026-11-24T20:00:00Z')
    current = pd.Timestamp('2026-11-24T20:30:00Z')
    monkeypatch.setattr('slate_research.report_links', lambda *_: [(current, 'recent'), (prior, 'earlier')])
    monkeypatch.setattr('slate_research.fetch', lambda url: url.encode())

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.to_pydatetime().astimezone(tz)

    monkeypatch.setattr('slate_research.datetime', Clock)

    def report(document, slate, stamp, url):
        teammate_row = dict(note(url, 'nba', None), fanduel_id='100-2', player='Teammate', team='BOS',
                            game='BOS@ATL', official=True, status='out', observed_at=stamp.isoformat())
        omitted = dict(teammate_row, fanduel_id=PLAYER, player='Example Player')
        return [teammate_row, omitted] if document == b'earlier' else [teammate_row]

    monkeypatch.setattr('slate_research.injury_records', report)
    timeline, details = league_injuries(NOW.date(), NOW)
    assert len(timeline) == 2 and all(row['fanduel_id'] == '100-2' for row in timeline)
    assert 'compared with' in details
    assert timeline[0]['published_at'] == prior.isoformat()
    assert pd.Timestamp(timeline[0]['retrieved_at']) == NOW
    assert timeline[0]['raw_sha256'] != timeline[1]['raw_sha256']
    forecasts = [points(DFF), points(PROPSIMS, 31)]
    scored, _ = score_slate(pool, history, timeline, forecasts, NOW)
    assert scored.at[0, 'fallback_projection_applied']
    assert not scored.at[1, 'eligible']


def test_injury_history_reaches_behind_two_repeated_reports(monkeypatch):
    from prelock import official_changes, official_state_history, review_prelock_evidence

    pool, _, note = missing_pool()
    second = pool.assign(fanduel_id='100-2', fanduel_name='Teammate')
    pool = pd.concat([pool, second], ignore_index=True)
    stamps = [pd.Timestamp(value) for value in ('2026-11-24T20:30Z', '2026-11-24T20:15Z',
                                                '2026-11-24T20:00Z', '2026-11-24T19:45Z')]
    monkeypatch.setattr('slate_research.report_links', lambda *_: [(stamp, str(i)) for i, stamp in enumerate(stamps)])
    monkeypatch.setattr('slate_research.fetch', lambda url: url.encode())

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.to_pydatetime().astimezone(tz)

    monkeypatch.setattr('slate_research.datetime', Clock)

    def report(document, slate, stamp, url):
        base = dict(note(url, 'nba', None), team='BOS', game='BOS@ATL', official=True,
                    observed_at=stamp.isoformat(), status='out')
        return [dict(base, fanduel_id=PLAYER, player='Example Player'),
                dict(base, fanduel_id='100-2', player='Teammate',
                     status='questionable' if document == b'3' else 'out')]

    monkeypatch.setattr('slate_research.injury_records', report)
    rows, _ = league_injuries(NOW.date(), NOW)
    reviewed = review_prelock_evidence(pool, pd.DataFrame(rows), NOW)
    events = official_changes(official_state_history(reviewed, NOW))
    assert len({row['raw_sha256'] for row in rows}) == 4
    assert events.groupby('fanduel_id').observed_at.max().to_dict() == {PLAYER: stamps[3], '100-2': stamps[2]}


def test_injury_report_continuation_preserves_team_across_page_decorations(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from slate_research import injury_records

    def page(rows):
        words = [dict(text=text, x0=x, top=top) for top, (_, row) in enumerate(rows) for text, x in row]
        lines = [dict(text=text, top=top) for top, (text, _) in enumerate(rows)]
        # Use separate vertical bands matching the PDF's physical rows.
        for record in [*words, *lines]:
            record['top'] *= 20
        return SimpleNamespace(extract_text_lines=lambda **_: lines, extract_words=lambda **_: words)

    first = page([('Matchup Team Player Name Current Status Reason',
                   [('Matchup', 200), ('Team', 264), ('Player', 425), ('Current', 585), ('Reason', 666)]),
                  ('First injury', [('11/24/2026', 23), ('BOS@ATL', 201), ('BOS', 265),
                                    ('Example,', 426), ('First', 460), ('Out', 586)]),
                  ('Page 1 of 2', [('Page', 398), ('1', 420), ('of', 427), ('2', 438)])])
    second = page([('Injury Report: 11/24/26 03:30 PM', [('Injury Report:', 350)]),
                   ('Continued injury', [('Example,', 426), ('Second', 460), ('Out', 586)]),
                   ('New team', [('ATL', 265), ('Example,', 426), ('Third', 460), ('Available', 586)])])
    monkeypatch.setattr('slate_research.pdfplumber.open', lambda _: nullcontext(SimpleNamespace(pages=[first, second])))
    rows = injury_records(b'fixture', NOW.date(), NOW, 'official')
    assert [(row['player'], row['team'], row['game'], row['status']) for row in rows] == [
        ('First Example', 'BOS', 'BOS@ATL', 'out'), ('Second Example', 'BOS', 'BOS@ATL', 'out'),
        ('Third Example', 'ATL', 'BOS@ATL', 'available')]


def test_latest_official_injury_report_retries_transient_failures_at_the_same_cutoff(monkeypatch):
    calls = []
    stamp = pd.Timestamp('2026-11-24T20:30:00Z')
    latest = 'https://ak-static.cms.nba.com/referee/injury/Injury-Report_2026-11-24_03_30PM.pdf'
    index = f'<a href="{latest}">Latest PDF</a>'.encode()

    def fetch(url):
        calls.append(url)
        if calls.count(url) == 1:
            raise HTTPError(url, 503, 'Fixture transient error', {}, None)
        return index if url == INJURY_INDEX else b'exact latest PDF bytes'

    def read(document, slate, as_of, url):
        assert (document, slate, as_of, url) == (b'exact latest PDF bytes', NOW.date(), stamp, latest)
        return [dict(fanduel_id=PLAYER, player='Example Player', game='BOS@ATL', team='BOS')]

    monkeypatch.setattr('slate_research.fetch', fetch)
    monkeypatch.setattr('slate_research.injury_records', read)
    timeline, detail = league_injuries(NOW.date(), NOW)

    assert len(timeline) == 1 and 'issued Nov 24 03:30 PM ET' in detail
    assert calls == [INJURY_INDEX, INJURY_INDEX, latest, latest]
