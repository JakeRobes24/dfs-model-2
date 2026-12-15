from datetime import date, datetime, timezone
from io import BytesIO
from unittest.mock import patch

from nfl_public_projection_reference import (collect_4for4_reference, collect_propsims_reference,
                                             match_propsims_contest, parse_4for4_page, parse_propsims_fanduel)
from nfl_public_projection_reference import DFF_NFL, DFF_NFL_HTML, DFF_NFL_SINGLE, reparse_dff_nfl_capture
from nfl_public_projection_reference import (DFS_STUDIO_HTML, FOOTBALLGUYS_FD, FOOTBALLGUYS_HTML,
                                             dfs_studio_url, reparse_untimed_nfl_capture)
import pytest

PAGE = '''<h1>2026 Fantasy Football Projections - FanDuel - RB - Week 12</h1>
<p>Projections as of Wednesday, November 25, 2026 at 7:40 PM EST</p>
<table class="table_4for4"><thead><tr><th>Player</th><th>Team</th><th>Opp</th>
<th>FF Pts</th><th>RuAtt</th></tr></thead><tbody>
<tr><td><a href="/player/james-cook">James Cook</a><small>Injury popup</small></td>
<td>BUF</td><td>KC</td><td>16.3</td><td>18.2</td></tr></tbody></table>'''
OBS = datetime(2026, 11, 26, 10, tzinfo=timezone.utc)
DST_PAGE = '''<h1>2026 Fantasy Football Projections - FanDuel - DEF - Week 12</h1>
<p>Projections as of Thursday, November 26, 2026 at 7:12 PM EST</p>
<table class="table_4for4"><thead><tr><th>#</th><th>Team Defense</th><th>VS</th><th>M/U</th>
<th>Game Outcome</th><th>FF Pts</th><th>Points Allowed</th><th>Yds Allowed</th>
<th>Sacks</th><th>Forced Turnovers</th></tr></thead><tbody>
<tr><td>6</td><td><a href="/news/team/denver-broncos">Broncos</a></td>
<td>@PIT</td><td>16</td><td>win</td><td>6.7</td><td>16.5</td><td>298.3</td><td>2.2</td><td>1.4</td></tr>
</tbody></table>'''
PROPSIMS = '''<h1>FanDuel projections: Week 12 main slate</h1>
<time datetime="2026-11-27T01:00:00Z"></time>
<table id="dfstable"><thead><tr><th>Player</th><th>Salary</th><th>Median</th>
<th>Ceiling</th><th>Value</th></tr></thead><tbody>
<tr><td><span class="pn"><a href="/players/sample/">Sample Player</a></span>
<span class="psub">RB · SF vs SEA</span></td><td>$6000</td>
<td>12</td><td>19</td><td>2</td></tr></tbody></table>'''


def test_public_table_uses_player_link_and_checks_header_date_format():
    published, rows = parse_4for4_page(PAGE, season=2026, week=12, position='RB')
    assert published.isoformat() == '2026-11-25T19:40:00-05:00'
    assert rows[0]['player'] == 'James Cook' and rows[0]['game'] == 'KC@BUF'
    assert rows[0]['components'] == {'rushing_attempts': 18.2}
    for invalid in [PAGE.replace('FanDuel','DraftKings'), PAGE.replace('EST','EDT')]:
        with pytest.raises(ValueError):
            parse_4for4_page(invalid, season=2026, week=12, position='RB')


def test_4for4_opportunity_context_is_separate_from_scoring_components():
    page = PAGE.replace('<th>RuAtt</th>', '<th>RuAtt</th><th>Ru1D</th><th>Fum</th>')
    page = page.replace('<td>18.2</td>', '<td>18.2</td><td>3.3</td><td>0</td>')
    _, (legacy,) = parse_4for4_page(page, season=2026, week=12, position='RB')
    _, (reviewed,) = parse_4for4_page(page, season=2026, week=12, position='RB',
                                      include_opportunity_context=True)
    assert reviewed.pop('opportunity_context') == {'rushing_first_downs': 3.3, 'fumbles': 0.0}
    assert reviewed == legacy


def test_dff_single_game_requires_exact_fanduel_board_and_date():
    raw = b"""<h1>NFL PROJECTIONS: SHOWDOWN &amp; SINGLE-GAME</h1>
    <time data-type="updated" itemprop="dateModified" datetime="2026-11-26T15:05:00Z">Thu, Nov 26, 2026, 10:05 AM ET</time>
    <table><tr><th>FD FP PROJECTED</th></tr>
    <tr class="projections-listing" data-start_date="2026-11-26" data-week="12" data-name="James Cook III"
        data-pos="RB" data-team="BUF" data-opp="KC" data-loc="vs" data-ppg_proj="14" data-salary="7000"
        data-player_id="james-cook"></tr></table>"""
    scope = dict(contest_id='123', contest_sha256='cont', daily_sha256='daily')
    player = dict(player_id='123-1', player='James Cook III', team='BUF', game='KC@BUF',
                  positions=['RB'], status='', projection_fd=17.9, salary=7000)
    audit = dict(scope, players=[player], single_game=True)
    capture = dict(scope, format=DFF_NFL_HTML, source=DFF_NFL_SINGLE, week=12, slate_date='2026-11-26',
                   published_at='2026-11-26T15:05:00Z')
    _, [(matched, row)] = reparse_dff_nfl_capture(raw, capture, audit)
    assert matched['player_id'] == player['player_id'] and row['projection_fd'] == 14
    assert not reparse_dff_nfl_capture(raw, dict(capture, slate_date='2026-11-27'), audit)[1]
    with pytest.raises(ValueError, match='FanDuel board'):
        reparse_dff_nfl_capture(raw.replace(b'FD FP PROJECTED', b'DK FP PROJECTED'), capture, audit)
    with pytest.raises(ValueError, match='scope'):
        reparse_dff_nfl_capture(raw, dict(capture, source=DFF_NFL), audit)


def test_studio_original_observation_does_not_claim_publication():
    scope = dict(contest_id='123', contest_sha256='cont', daily_sha256='daily')
    player = dict(player_id='123-1', player='James Cook III', team='BUF', game='KC@BUF',
                  positions=['RB'], status='', salary=7000)
    audit = dict(scope, players=[player], single_game=True)
    source = dfs_studio_url(audit, '2026-11-26')
    raw = f'''<link rel="canonical" href="{source}"><h1>FanDuel NFL projections: Chiefs at Bills</h1>
    <section><h2>Top 10 by projection</h2><table><thead><tr><th>#</th><th>Player</th><th>Salary</th>
    <th>Proj</th><th>Value</th></tr></thead><tbody><tr><td>1</td><th>
    <a href="/projections/nfl/players/james-cook">James Cook III</a>
    <span class="p-sub">RB · BUF vs KC</span></th><td>$7,000</td><td>15.3</td><td>2.1</td>
    </tr></tbody></table></section>'''.encode()
    capture = dict(scope, source=source, format=DFS_STUDIO_HTML, slate_date='2026-11-26')
    publication, [(matched, item)] = reparse_untimed_nfl_capture(raw, capture, audit)
    assert publication is None and matched['player_id'] == '123-1' and item['projection_fd'] == 15.3
    assert not reparse_untimed_nfl_capture(raw.replace(b'BUF vs KC', b'BUF @ KC'), capture, audit)[1]
    with pytest.raises(ValueError, match='postgame'):
        reparse_untimed_nfl_capture(raw.replace(b'NFL projections', b'NFL perfect lineup'), capture, audit)
    with pytest.raises(ValueError, match='publication'):
        reparse_untimed_nfl_capture(raw, dict(capture, published_at='2026-11-26T15:05:00Z'), audit)


def test_footballguys_requires_exact_fanduel_week_matchup_and_salary():
    scope = dict(contest_id='123', contest_sha256='cont', daily_sha256='daily')
    player = dict(player_id='123-1', player='Josh Allen', team='BUF', game='BUF@GB',
                  positions=['QB'], status='', salary=9000)
    audit = dict(scope, players=[player], single_game=False)
    raw = b'''<h1>FanDuel 2026 Week 14 Projections</h1><table id="projections_table">
    <thead><tr><th>Rank</th><th>Player</th><th>Pos</th><th>Salary</th><th>Matchup</th><th>Points</th></tr></thead>
    <tbody><tr data-playername="Josh Allen" data-playerid="AlleJo01"><td>1</td>
    <td>Josh Allen<span class="team">BUF</span></td><td>QB</td><td>9000</td>
    <td>@ <a>GB</a> <small>Sun 8:20 PM ET</small></td><td>21.86</td></tr></tbody></table>'''
    capture = dict(scope, source=FOOTBALLGUYS_FD, format=FOOTBALLGUYS_HTML, slate_date='2026-12-13', season=2026, week=14)
    publication, [(matched, item)] = reparse_untimed_nfl_capture(raw, capture, audit)
    assert publication is None and matched['player_id'] == '123-1' and item['projection_fd'] == 21.86
    assert not reparse_untimed_nfl_capture(raw.replace(b'9000', b'12800'), capture, audit)[1]
    assert not reparse_untimed_nfl_capture(raw.replace(b'Sun 8:20 PM ET', b'Mon 8:20 PM ET'), capture, audit)[1]
    with pytest.raises(ValueError, match='season or week'):
        reparse_untimed_nfl_capture(raw, dict(capture, week=13), audit)


def test_exact_contest_and_unbackdated_reference():
    def response(request, **kwargs):
        out = BytesIO(PAGE.encode())
        out.geturl = lambda: request.full_url
        return out
    player = dict(player_id='123-91626', player='James Cook III', team='BUF', game='KC@BUF',
                  positions=['RB'], status='', projection_fd=17.9)
    audit = dict(players=[player], contest_id='123', contest_sha256='cont', daily_sha256='daily')
    with patch('nfl_public_projection_reference.urlopen', side_effect=response):
        report = collect_4for4_reference(audit, season=2026, week=12,
                                         cutoff_utc='2026-11-26T17:30:00Z', now=lambda: OBS)
        assert report['rows'][0]['daily_fd'] == 17.9
        assert report['rows'][0]['observed_at'] == OBS.isoformat()
        assert not collect_4for4_reference(audit, season=2026, week=12,
                                          cutoff_utc='2026-11-26T09:00:00Z', now=lambda: OBS)['rows']
        audit['players'] = [dict(player, game='BUF@KC')]
        assert not collect_4for4_reference(audit, season=2026, week=12,
                                          cutoff_utc='2026-11-26T17:30:00Z', now=lambda: OBS)['rows']


def test_public_defenses_require_verified_team_link_matchup_and_cutoff(monkeypatch):
    published, rows = parse_4for4_page(DST_PAGE, season=2026, week=12, position='DEF')
    assert published.isoformat() == '2026-11-26T19:12:00-05:00'
    assert (rows[0]['player'], rows[0]['game'], rows[0]['projection_fd']) == ('Denver Broncos', 'DEN@PIT', 6.7)
    assert rows[0]['components'] == {'points_allowed': 16.5, 'yards_allowed': 298.3,
                                     'sacks': 2.2, 'forced_turnovers': 1.4}
    wrong = DST_PAGE.replace('denver-broncos', 'las-vegas-raiders')
    assert not parse_4for4_page(wrong, season=2026, week=12, position='DEF')[1]

    def response(request, **kwargs):
        out = BytesIO(DST_PAGE.encode())
        out.geturl = lambda: request.full_url
        return out

    monkeypatch.setattr('nfl_public_projection_reference.urlopen', response)
    observed = datetime(2026, 11, 27, 8, tzinfo=timezone.utc)
    player = dict(player_id='123-1', player='Broncos Defense', team='DEN', game='DEN@PIT',
                  positions=['DEF'], status='unknown', projection_fd=None)
    audit = dict(players=[player], contest_id='123', contest_sha256='cont', daily_sha256='daily')
    args = dict(season=2026, week=12, cutoff_utc='2026-11-27T20:00:00Z', now=lambda: observed)
    report = collect_4for4_reference(audit, **args)
    assert report['rows'][0]['player_id'] == player['player_id']
    assert report['rows'][0]['daily_fd'] is None
    assert not collect_4for4_reference(audit, **dict(args, cutoff_utc='2026-11-27T07:00:00Z'))['rows']
    audit['players'] = [dict(player, game='PIT@DEN')]
    assert not collect_4for4_reference(audit, **args)['rows']


def test_propsims_exact_sunday_schedule_and_timestamp():
    html = PROPSIMS
    args = dict(week=12, observed_at='2026-11-27T03:00:00Z')
    rows = parse_propsims_fanduel(html, **args, games={'SEA@SF':'2026-11-29T21:25:00Z'})
    assert len(rows) == 1 and (rows[0]['median_fd'], rows[0]['p85_fd']) == (12, 19)
    wrong_orientation = html.replace('SF vs SEA', 'SF @ SEA')
    assert parse_propsims_fanduel(wrong_orientation, **args, games={'SEA@SF':'2026-11-29T21:25:00Z'}) == []
    assert parse_propsims_fanduel(html, **args, games={}) == []
    assert parse_propsims_fanduel(html, **args, games={'SEA@SF':'2026-11-26T21:25:00Z'}) == []


def test_propsims_collects_exact_classic_pool_and_preserves_observation(monkeypatch):
    event = dict(season=dict(year=2026, type=2), week=dict(number=12), competitions=[{
        'date': '2026-11-29T21:25:00Z', 'status': {'type': {'state': 'pre'}},
        'competitors': [dict(homeAway='home', team=dict(abbreviation='SF')),
                        dict(homeAway='away', team=dict(abbreviation='SEA'))],
    }])
    monkeypatch.setattr('nfl_weather.fetch_json', lambda url: {'events': [event]})

    def response(request, **kwargs):
        out = BytesIO(PROPSIMS.encode())
        out.geturl = lambda: request.full_url
        return out

    monkeypatch.setattr('nfl_public_projection_reference.urlopen', response)
    player = dict(player_id='123-1', player='Sample Player', team='SF', game='SEA@SF',
                  positions=['RB'], status='', projection_fd=17.9)
    audit = dict(players=[player], contest_id='123', contest_sha256='cont', daily_sha256='daily',
                 single_game=False)
    observed = datetime(2026, 11, 27, 3, tzinfo=timezone.utc)
    args = dict(season=2026, week=12, slate=date(2026, 11, 29), cutoff_utc='2026-11-29T21:30:00Z')
    report = collect_propsims_reference(audit, **args, now=lambda: observed)
    assert report['coverage']['contest_matched_rows'] == 1
    assert report['rows'][0]['daily_fd'] == 17.9
    assert report['rows'][0]['observed_at'] == observed.isoformat()
    assert report['decision_deadline'] == '2026-11-29T21:25:00+00:00'
    stale = datetime(2026, 11, 28, 3, tzinfo=timezone.utc)
    assert not collect_propsims_reference(audit, **args, now=lambda: stale)['rows']
    assert match_propsims_contest(audit, report['rows'] * 2) == ([], ['123-1'])
    assert match_propsims_contest(dict(audit, players=[dict(player, status='out')]), report['rows']) == ([], [])
    with pytest.raises(ValueError, match='decision window'):
        collect_propsims_reference(audit, **args, now=lambda: datetime(2026, 11, 29, 21, 25, tzinfo=timezone.utc))
    event['season']['year'] = 2025
    with pytest.raises(ValueError, match='schedule'):
        collect_propsims_reference(audit, **args, now=lambda: observed)
