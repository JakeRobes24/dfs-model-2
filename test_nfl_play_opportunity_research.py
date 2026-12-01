import gzip
import pytest
from nfl_play_opportunity_research import chart_index,extract,reconcile

G={'g':(2025,1,'BUF','KC')}
HEADER='game_id,play_id,season,week,season_type,posteam,defteam,play_type,rush_attempt,pass_attempt,two_point_attempt,yardline_100,rusher_player_id,receiver_player_id\n'

def test_chart_read_types_and_duplicate_guard():
    raw=b'nflverse_game_id,nflverse_play_id,season,week,read_thrown\ng,1,2025,1,0\ng,2,2025,1,DES\ng,3,2025,1,NA\n'
    result,_=chart_index(raw,2025,G)
    assert result=={('g',1):'0',('g',2):'DES',('g',3):None}
    with pytest.raises(ValueError,match='Duplicate'):
        chart_index(raw+b'g,1,2025,1,1\n',2025,G)

def test_redzone_and_unknown_reads():
    rows='g,1,2025,1,REG,KC,BUF,pass,0,1,0,5,,p\ng,2,2025,1,REG,KC,BUF,pass,0,1,0,20,,p\ng,3,2025,1,REG,KC,BUF,pass,0,1,1,2,,p\n'
    data,_=extract(gzip.compress((HEADER+rows).encode()),2025,G,{('g',1):'0'})
    stats={('g','KC','p'):dict(year=2025,week=1,opp='BUF',position='WR',targets=2,carries=0)}
    records,coverage=reconcile(data,stats)
    assert len(records)==1
    r=records[0]
    assert (r['red_zone'],r['inside5'],r['read_known'],r['read_counts']['0'])==(2,1,1,1)
    assert 'targets_all_reads_known' not in coverage
    stats[('g','KC','p')]['targets']=3
    records,coverage=reconcile(data,stats)
    assert not records and coverage['targets_count_mismatch']==1

def test_missing_yardline_not_zero():
    rows='g,1,2025,1,REG,KC,BUF,run,1,0,0,NA,p,\n'
    data,_=extract(gzip.compress((HEADER+rows).encode()),2025,G,{})
    stats={('g','KC','p'):dict(year=2025,week=1,opp='BUF',position='RB',targets=0,carries=1)}
    records,c=reconcile(data,stats)
    assert not records and c['carries_yardline_incomplete']==1


def test_kneel_diagnostic_counts_official_attempt_without_scoring_opportunity():
    rows='g,1,2025,1,REG,KC,BUF,qb_kneel,1,0,0,5,p,\n'
    raw=gzip.compress((HEADER+rows).encode())
    old,_=extract(raw,2025,G,{})
    expanded,c=extract(raw,2025,G,{},include_kneels=True)
    assert not old
    assert expanded['g','KC','p']['carries']==1
    assert expanded['g','KC','p']['kneels']==1
    assert expanded['g','KC','p']['carries_yardline_known']==1
    assert expanded['g','KC','p']['rz_carries']==0
    assert c['attributed_kneels']==1
