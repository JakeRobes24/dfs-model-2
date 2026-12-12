import pytest
from nfl_scoreboard_tier_review import review_scoreboard_tiers


def sample():
    return [dict(game_id=f'{year}_{week:02d}_KC_{club}', season=year, week=week,
                 away_team='KC', home_team=club, away_score=10, home_score=30,
                 spread_line=10, total_line=40)
            for year in (2025,2026) for week in range(1,11) for club in ('BUF','DEN')]


def test_earlier_residuals_and_spread_sign():
    result = review_scoreboard_tiers(sample())
    assert result['train']['games']==20
    assert result['test']['games']==20
    assert result['rows'][0]['expected']==15
    assert result['rows'][1]['expected']==25
    assert result['test']['team_points_mae']==5
    assert not result.get('certified',False)


def test_evaluation_outcomes_do_not_fit_distribution():
    rows=sample()
    a=review_scoreboard_tiers(rows)
    for row in rows:
        if row['season']==2026:
            row['home_score']=0
    b=review_scoreboard_tiers(rows)
    assert [r['dist'] for r in a['rows']]==[r['dist'] for r in b['rows']]


@pytest.mark.parametrize('problem',['duplicate','future','bad_score','spread','few'])
def test_invalid_evidence(problem):
    rows=sample()
    if problem=='duplicate':
        rows.append(dict(rows[0]))
    elif problem=='future':
        rows[-1].update(week=12,game_id='2026_12_KC_DEN')
    elif problem=='bad_score':
        rows[0]['home_score']=float('nan')
    elif problem=='spread':
        rows[0]['spread_line']=50
    elif problem=='few':
        rows=rows[:25]
    with pytest.raises(ValueError):
        review_scoreboard_tiers(rows)
