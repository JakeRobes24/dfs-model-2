from datetime import datetime,timezone
from nfl_injury_timestamp_research import injuries,audit,timestamp

def test_only_strictly_before_kickoff_and_latest_status():
    raw=b'season,season_type,week,team,gsis_id,position,report_status,date_modified\n2025,REG,1,KC,a,RB,Out,2025-09-01T10:00:00Z\n2025,REG,1,KC,a,RB,Questionable,2025-09-01T11:00:00Z\n2025,REG,1,KC,b,WR,Out,2025-09-01T12:00:00Z\n2025,REG,1,KC,c,WR,Out,2025-09-01T11:59:59Z\n'
    d,c=injuries(raw,2025,{(2025,'KC'):{1:('g','BUF')}},{'g':datetime(2025,9,1,12,tzinfo=timezone.utc)})
    assert set(d)=={('g','KC','c')} and c['at_or_after_kickoff']==1

def test_missing_snap_is_not_zero():
    d={('g','KC','a'):{'position':'RB'},('g','KC','b'):{'position':'RB'}}
    rows,c=audit(d,{('g','KC','b'):0})
    assert c=={'RB_missing_snap_record':1,'RB_explicit_zero':1}

def test_utc_normalization():
    assert timestamp('2025-09-01 10:00:00')==timestamp('2025-09-01T06:00:00-04:00')
    assert timestamp('NA') is None

def test_untimestamped_source_never_enters_pregame():
    from nfl_injury_timestamp_research import untimestamped_injuries
    raw=b'season,season_type,week,team,gsis_id,position,report_status\n2025,REG,1,KC,a,RB,Out\n2025,REG,1,KC,b,WR,Out\n2025,REG,1,KC,b,WR,Questionable\n2025,REG,1,KC,c,WR,\n'
    d,c=untimestamped_injuries(raw,2025,{(2025,'KC'):{1:('g','BUF')}})
    assert set(d)=={('g','KC','a')}
    assert d['g','KC','a']['modified_at'] is None
    assert d['g','KC','a']['prelock_verified'] is False
    assert c['conflicting_report']==1

def test_timestamp_path_still_rejects_missing_timestamp_column():
    import pytest
    raw=b'season,season_type,week,team,gsis_id,position,report_status\n2025,REG,1,KC,a,RB,Out\n'
    with pytest.raises(ValueError,match='date_modified'):
        injuries(raw,2025,{(2025,'KC'):{1:('g','BUF')}},{})
