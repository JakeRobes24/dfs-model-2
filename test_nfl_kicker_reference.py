from datetime import datetime, timezone
from io import BytesIO

import pytest

from nfl_public_projection_reference import collect_4for4_reference, parse_4for4_page


PAGE = '''<h1>2026 Fantasy Football Projections - FanDuel - K - Week 12</h1>
<p>Projections as of Saturday, November 28, 2026 at 12:17 PM EST</p>
<table class="table_4for4"><thead><tr><th>Player</th><th>Team</th><th>Opp</th>
<th>FF Pts</th><th>XP</th><th>FG</th></tr></thead><tbody>
<tr><td><a href="/player/cam-little">Cam Little</a></td><td>JAX</td><td>TEN</td>
<td>9.3</td><td>3.6</td><td>1.9</td></tr></tbody></table>'''


def test_kicker_keeps_source_score_separate_from_components():
    published, rows = parse_4for4_page(PAGE, season=2026, week=12, position='K')
    assert published.isoformat() == '2026-11-28T12:17:00-05:00'
    assert rows[0]['projection_fd'] == 9.3
    assert rows[0]['game'] == 'TEN@JAX'
    assert rows[0]['components'] == {'extra_points': 3.6, 'field_goals': 1.9}


@pytest.mark.parametrize('html', [PAGE.replace('FanDuel','Standard'), PAGE.replace('<th>FG</th>','<th>Other</th>')])
def test_kicker_format_and_schema_gate(html):
    with pytest.raises(ValueError):
        parse_4for4_page(html, season=2026, week=12, position='K')


def test_kicker_exact_contest_position_and_cutoff(monkeypatch):
    def response(request, **kwargs):
        out = BytesIO(PAGE.encode())
        out.geturl = lambda: request.full_url
        return out

    monkeypatch.setattr('nfl_public_projection_reference.urlopen', response)
    p = dict(player_id='123-1', player='Cam Little', team='JAX', game='TEN@JAX',
             positions=['K'], status='', projection_fd=None)
    audit = dict(players=[p], contest_id='123', contest_sha256='cont', daily_sha256='daily')
    now = lambda: datetime(2026, 11, 29, 10, tzinfo=timezone.utc)
    args = dict(season=2026, week=12, cutoff_utc='2026-11-29T16:00:00Z', now=now)
    result = collect_4for4_reference(audit, **args)
    assert len(result['rows']) == 1
    assert result['rows'][0]['player_id'] == '123-1'
    assert result['rows'][0]['daily_fd'] is None
    audit['players'] = [dict(p, positions=['WR'])]
    assert not collect_4for4_reference(audit, **args)['rows']
