import hashlib
import json
import pytest
from nfl_candidate_receipt import build_nfl_candidate_receipt
from nfl_prelock_pipeline import run_nfl_prelock_pipeline

DAY="2026-11-29"
T="2026-11-29T16:00:00Z"
C="2026-11-29T17:00:00Z"
LOCK="2026-11-29T18:00:00Z"
HEAD="Id,Nickname,Position,Roster Position,Salary,Team,Game,Injury Indicator"
SLOTS=["QB","RB1","RB2","WR1","WR2","WR3","TE","FLEX","DEF"]
POS=["QB","RB","RB","WR","WR","WR","TE","RB","D"]


def fixture(single=False):
    if single:
        csv=HEAD+",MVP 1.5x Salary\n"+"\n".join(
            f"99-{i},Player{i},QB,MVP - 1.5x Points/ANYFLEX,8000,{'DAL' if i<=3 else 'NYG'},DAL@NYG,,12000"
            for i in range(1,8))
        slots=["MVP"]+["FLEX"]*5
    else:
        teams=["DAL","DAL","DAL","NYG","NYG","NYG","WAS","WAS","WAS","WAS"]
        positions=POS+["WR"]
        csv=HEAD+"\n"+"\n".join(
            f"99-{i},Player{i},{pos},{'DEF' if pos=='D' else pos+'/FLEX' if pos in ('RB','WR','TE') else pos},5000,{team},{'DAL@NYG' if team!='WAS' else 'WAS@ARI'},{'O' if i==10 else ''}"
            for i,(pos,team) in enumerate(zip(positions,teams),1))
        slots=SLOTS
    projections=[dict(player_id=f"99-{i}",projection_fd=10,asof_utc=T)
                 for i in range(1,len(slots)+1)]
    entries=[dict(lineup="a",slot=slot,id=f"99-{i}",reported_total=65 if single else 90,
                  created_utc=T) for i,slot in enumerate(slots,1)]
    kw=dict(contest_id="99",slate_date=DAY,source_version="fixture",
            format_name="NFL_SINGLE" if single else "NFL_MAIN",
            decision_cutoff=T,captured_at=C,lock_utc=LOCK)
    return csv,projections,entries,kw


def test_single_preserves_full_pool_and_mvp():
    csv,p,e,kw=fixture(True)
    r=build_nfl_candidate_receipt(csv,p,e,**kw)
    j=json.loads(r["payload"])
    assert hashlib.sha256(r["payload"].encode()).hexdigest()==r["sha256"]
    assert j["audit"]["lineups"][0]["salary"]=="52000.0"
    assert j["missing_projection_ids"]==["99-7"]
    assert not r["certified"] and j["kind"]=="generated_candidate"
    assert r==build_nfl_candidate_receipt(csv,p,e,**kw)


def test_late_projection_refused():
    csv,p,e,kw=fixture()
    p[0]["asof_utc"]=C
    with pytest.raises(ValueError,match="after decision"):
        build_nfl_candidate_receipt(csv,p,e,**kw)


def test_late_capture_refused():
    csv,p,e,kw=fixture()
    kw["captured_at"]=LOCK
    with pytest.raises(ValueError,match="capture < lock"):
        build_nfl_candidate_receipt(csv,p,e,**kw)


def test_changed_reported_total_refused():
    csv,p,e,kw=fixture(True)
    for row in e: row["reported_total"]=66
    with pytest.raises(ValueError,match="total differs"):
        build_nfl_candidate_receipt(csv,p,e,**kw)


def test_wrong_slot_refused():
    csv,p,e,kw=fixture()
    e[0]["id"],e[1]["id"]=e[1]["id"],e[0]["id"]
    with pytest.raises(ValueError,match="slot"):
        build_nfl_candidate_receipt(csv,p,e,**kw)


def test_pipeline_capture_keeps_full_contest():
    csv,p,e,kw=fixture()
    candidates=[dict(candidate_id="a",contest_id="99",slate_date=DAY,
                     created_utc=T,slots={r["slot"]:r["id"] for r in e})]
    r=run_nfl_prelock_pipeline(csv,p,candidates,contest_id="99",slate_date=DAY,
                              source_version="fixture",cutoff_utc=T,
                              receipt_capture_utc=C,receipt_lock_utc=LOCK)
    assert r["ready"]
    packet=json.loads(r["candidate_receipt"]["payload"])
    assert packet["audit"]["arithmetic_matches"]
    assert packet["missing_projection_ids"]==["99-10"]
    assert not packet["certified"]
