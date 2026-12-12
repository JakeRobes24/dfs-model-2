import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from nfl_coherent_receiving import RECEIVING
from nfl_receiving_shadow_capture import build_receiving_shadow
from test_nfl_daily_audit import export

CONTEST = (
    'Id,Nickname,Position,Roster Position,Salary,Team,Game,Injury Indicator\n'
    '137125-1,Test Receiver,WR,WR/FLEX,6200,DAL,DAL@NYG,\n'
    '137125-2,Unknown Receiver,WR,WR/FLEX,6400,NYG,DAL@NYG,'
)
DAILY = export('Test Receiver,Dallas Cowboys,DAL @ NYG,$6200,2.5,0/0,0,0,0,0,0,0,4,6,60,0.4,10.4,,,')
IDENTITY = 'id,gsis_id,team,observed_at,source\n137125-1,00-0031234,DAL,2026-11-29T16:01:00Z,official roster'
POLICY = json.dumps({
    'train_year': 2025, 'test_year': 2026,
    'incumbent_strengths': dict.fromkeys(RECEIVING, 0),
    'coherent_strengths': dict.fromkeys(RECEIVING, 40),
    'direct_td_brier_strength': 160,
}).encode()


@pytest.fixture
def archive(tmp_path, monkeypatch):
    Path(tmp_path, 'schedule.csv').write_text(
        'season,week,game_type,away_team,home_team,gameday,gametime\n2026,12,REG,DAL,NYG,2026-11-29,13:00\n'
    )
    Path(tmp_path, 'summary.json').write_text('{"provenance":{"player_2025":{},"player_2026":{}}}')
    teams = {(2026, 'DAL', week): (str(week), 'NYG') for week in range(8, 12)}
    rows = {}
    for game, _ in teams.values():
        rows[game, 'DAL', '00-0031234'] = SimpleNamespace(
            season=2026, week=int(game), position='WR', offense_snaps=50,
            targets=10, receptions=6, receiving_tds=1, receiving_yards=70,
        )
        rows[game, 'DAL', '00-0031235'] = SimpleNamespace(
            season=2026, week=int(game), position='WR', offense_snaps=33,
            targets=5, receptions=3, receiving_tds=0, receiving_yards=30,
        )

    def load(_, *, limits):
        assert limits == {2025: 18, 2026: 11}
        return {'player_2026': {'sha256': 'hash'}}, teams, {}, rows, {}

    monkeypatch.setattr('nfl_receiving_shadow_capture.load', load)
    return tmp_path


def test_original_exports_feed_the_forward_shadow_receipt(archive):
    receipt = build_receiving_shadow(
        archive, CONTEST, DAILY, IDENTITY, POLICY,
        contest_id='137125', season=2026, week=12, captured_at='2026-11-29T17:50:00Z',
    )
    assert receipt['coverage'] == {'contest_players': 2, 'predicted': 1, 'excluded': {'unverified_identity': 1}}
    assert receipt['player_status']['137125-1'] == 'forecast'
    assert receipt['hashes']['daily']
    player = receipt['projections'][0]
    assert player['daily_targets'] == 6
    assert player['forecasts']['history_direct']['receiving_tds'] == pytest.approx(.6)
    assert player['forecasts']['td_calibrated']['receiving_tds'] < .6
    assert 0 <= player['forecasts']['coherent']['any_receiving_td_probability'] <= 1


@pytest.mark.parametrize(('captured_at', 'match'), [
    ('2026-11-29T16:00:00Z', 'observed after capture'),
    ('2026-11-29T18:00:00Z', 'precedes every contest kickoff'),
    ('2026-11-29T18:00:00', 'timezone'),
])
def test_rejects_unverifiable_capture_times(archive, captured_at, match):
    with pytest.raises(ValueError, match=match):
        build_receiving_shadow(
            archive, CONTEST, DAILY, IDENTITY, POLICY,
            contest_id='137125', season=2026, week=12, captured_at=captured_at,
        )


def test_single_game_uses_original_mvp_salary_rules(archive):
    lines = CONTEST.splitlines()
    single_contest = '\n'.join([
        lines[0] + ',MVP 1.5x Salary',
        lines[1].replace('WR/FLEX', 'MVP - 1.5X POINTS/ANYFLEX') + ',9300',
        lines[2].replace('WR/FLEX', 'MVP - 1.5X POINTS/ANYFLEX') + ',9600',
    ])
    receipt = build_receiving_shadow(
        archive, single_contest, DAILY, IDENTITY, POLICY,
        contest_id='137125', season=2026, week=12, captured_at='2026-11-29T17:50:00Z', single_game=True,
    )
    assert receipt['single_game'] is True
    assert receipt['coverage']['predicted'] == 1


def test_crosswalk_cannot_reuse_identity_for_two_players(archive):
    ambiguous = IDENTITY + '\n137125-2,00-0031234,NYG,2026-11-29T16:01:00Z,official roster'
    with pytest.raises(ValueError, match='Ambiguous or mismatched contest identity'):
        build_receiving_shadow(
            archive, CONTEST, DAILY, ambiguous, POLICY,
            contest_id='137125', season=2026, week=12, captured_at='2026-11-29T17:50:00Z',
        )
