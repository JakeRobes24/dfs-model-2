import pytest
from nfl_redzone_tempo_review import rate, team_review, back_review, FIELDS


def team_fixture():
    rows=[]
    for season,end in ((2025,18),(2026,10)):
        for a,b in (('KC','BUF'),('DAL','PHI')):
            for week in range(1,end+1):
                for team,opp in ((a,b),(b,a)):
                    rows.append(dict(season=season,week=week,team=team,opponent=opp,
                        game_id=f'{season}_{week:02d}_{a}_{b}',plays=60,passPlays=36,
                        proePlays=60,proePassPlays=36,proeXpassSum=30,rzTrips=3,
                        rzPlays=12,rzPassPlays=6,rzRushPlays=6,rzTdTrips=2,
                        neutralSeconds=300,neutralGaps=10,pointsScored=24))
    return rows


def test_constant_history_ties_favor_baseline():
    result=team_review(team_fixture())
    assert len(result)==7
    for r in result.values():
        assert r['fit']==0
        assert r['adjusted']==0


def test_rate_pools_denominator_and_preserves_missing():
    assert rate([dict(rzTrips=0,rzTdTrips=0)],'red_zone_td_rate') is None
    assert rate([dict(rzTrips=1,rzTdTrips=1),dict(rzTrips=3,rzTdTrips=0)],'red_zone_td_rate')==.25
    assert rate([dict(proePlays=10,proePassPlays=6,proeXpassSum=5)],'proe')==.1


def test_eval_cannot_refit():
    rows=team_fixture()
    a=team_review(rows)
    for r in rows:
        if r['season']==2026:
            r['rzTrips']=6
    b=team_review(rows)
    assert a['red_zone_trips']['train_mae']==b['red_zone_trips']['train_mae']


@pytest.mark.parametrize('problem',['duplicate','unpaired','bad_volume','bad_season'])
def test_reject_invalid_context(problem):
    rows=team_fixture()
    if problem=='duplicate': rows.append(dict(rows[0]))
    elif problem=='unpaired': rows.pop()
    elif problem=='bad_volume': rows[0]['rzTdTrips']=20
    else: rows[0]['season']=2027
    with pytest.raises(ValueError): team_review(rows)


def test_back_efficiency_keeps_channels_separate():
    rows=[dict(year=year,team='KC',player=str(i),date=f'{year}-10-01',
               metric=m,prior_n=10,prior_yards=40,pooled=6,actual=4,actual_n=10)
          for year in (2025,2026) for m in ('rushing','receiving') for i in range(12)]
    result=back_review(rows)
    assert all(r['fit']==0 and r['adjusted']==0 for r in result.values())
    rows[0]['actual_n']=0
    with pytest.raises(ValueError): back_review(rows)
