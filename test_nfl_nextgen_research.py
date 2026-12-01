import pytest
from nfl_nextgen_research import matched_rows, build_pairs, evaluate, stat_rows

def test_ngs_exact_count_and_week_scope():
    raw=b'season,week,season_type,team_abbr,player_gsis_id,attempts,completions,expected_completion_percentage\n2025,1,REG,KC,00-1,20,12,65\n2025,0,REG,KC,00-1,20,12,65\n2025,2,REG,KC,00-1,21,12,65\n'
    stats={(2025,w,'KC','00-1'):dict(game=f'g{w}',position='QB',attempts=20,completions=12) for w in (1,2)}
    rows,skips=matched_rows(raw,'passing',stats)
    assert len(rows)==1 and rows[(2025,1,'KC','00-1')]['expected']==13
    assert skips['outside_week_scope']==1 and skips['incomplete_or_count_mismatch']==1

def test_duplicate_ngs_identity_is_not_a_vote():
    header=b'season,week,season_type,team_abbr,player_gsis_id,rush_attempts,rush_yards,expected_rush_yards\n'
    row=b'2025,1,REG,KC,00-1,12,60,48\n'
    stats={(2025,1,'KC','00-1'):dict(game='g',position='RB',carries=12,rushing_yards=60)}
    rows,skip=matched_rows(header+row+row,'rushing',stats)
    assert not rows and skip['ambiguous_ngs_identity']==2

def test_receiving_expected_yac_replaces_only_yac():
    raw=b'season,week,season_type,team_abbr,player_gsis_id,targets,yards,avg_expected_yac,receptions,avg_yac\n2025,1,REG,KC,00-1,8,70,5,6,7\n'
    stats={(2025,1,'KC','00-1'):dict(game='g',position='WR',targets=8,receiving_yards=70,receptions=6)}
    rows,_=matched_rows(raw,'receiving',stats)
    assert rows[(2025,1,'KC','00-1')]['expected']==58

def test_pairs_use_four_scheduled_prior_games_not_current_volume():
    rows={(2025,w,'KC','00-1'):dict(game=f'g{w}',position='QB',n=20 if w<5 else 30,actual=10,expected=12) for w in range(1,6)}
    teams={(2025,'KC'):{w:(f'g{w}','BUF') for w in range(1,6)}}
    pair=build_pairs(rows,teams)[0][0]
    assert pair['history_weeks']==[1,2,3,4] and pair['forecast_volume']==20
    assert pair['actual_volume']==30
    del rows[(2025,2,'KC','00-1')]
    assert not build_pairs(rows,teams)[0]

def test_train_fit_is_not_selected_using_holdout():
    rows=[dict(year=y,id=str(i),position='QB',forecast_volume=20,baseline_rate=.5,ngs_rate=.6,
               actual=12 if y==2025 else 10,actual_volume=20)
          for y in (2025,2026) for i in range(60)]
    r=evaluate(rows)
    assert r['weight']==1 and r['train']['candidate_mae']==0
    assert r['holdout']['candidate_mae']==2 and r['holdout']['baseline_mae']==0

def test_small_sample_not_promoted():
    assert evaluate([])['status']=='insufficient_support'
