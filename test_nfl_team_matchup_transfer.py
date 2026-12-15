import pytest
from nfl_team_matchup_transfer import METRICS, review_matchup_transfer, forecasts


def sample():
    rows=[]
    for year, end in ((2025,18),(2026,10)):
        for week in range(1,end+1):
            for club,other,passing in (('KC','BUF',35),('BUF','KC',25)):
                rows.append(dict(season=year,week=week,game_id=f'{year}_{week:02d}_KC_BUF',
                                 team=club,opponent=other,plays=60,passPlays=passing,
                                 rushPlays=60-passing,epaSum=0.,epaPlays=60,
                                 passEpaSum=0.,passEpaPlays=passing,rushEpaSum=0.,
                                 rushEpaPlays=60-passing,successes=30,successPlays=60))
    return rows


def test_chronological_weights_and_consistent_volume():
    result=review_matchup_transfer(sample())
    assert set(result['summary'])==set(METRICS)
    for metric in METRICS:
        assert result['summary'][metric]['weight']==0
        assert result['summary'][metric]['evaluation']['fitted']==0
    by_key={}
    for row in result['forecasts']:
        assert all(int(g.split('_')[1])<row['week']
                   for g in row['offense_history_games']+row['defense_history_games'])
        by_key.setdefault((row['game_id'],row['team']),{})[row['metric']]=row
    for metrics in by_key.values():
        for field in ('actual','baseline','opponent'):
            assert metrics['plays'][field]==metrics['pass_plays'][field]+metrics['rush_plays'][field]


def test_future_evaluation_does_not_fit_weight():
    rows=sample()
    before=review_matchup_transfer(rows)
    for row in rows:
        if row['season']==2026:
            row['successes']=5
    after=review_matchup_transfer(rows)
    assert before['summary']['success']['weight']==after['summary']['success']['weight']


@pytest.mark.parametrize('problem',['duplicate','missing_pair','future_week','negative','bad_denominator','nan','identity'])
def test_fail_closed(problem):
    rows=sample()
    if problem=='duplicate':
        rows.append(dict(rows[0]))
    elif problem=='missing_pair':
        rows.pop()
    elif problem=='future_week':
        rows[-1].update(week=12,game_id='2026_12_KC_BUF')
    elif problem=='negative':
        rows[0]['rushPlays']=-1
    elif problem=='bad_denominator':
        rows[0]['passEpaPlays']=0
    elif problem=='nan':
        rows[0]['passEpaSum']=float('nan')
    elif problem=='identity':
        rows[0]['opponent']='DEN'
    with pytest.raises(ValueError):
        forecasts(rows)
