import pytest
from source_uncertainty_shadow import source_weight_trial, uncertainty_trial


def rows(day,n=20,*,actual=20,reviewed=10,source=20,salary=6000,scope="NBA:FD:recovered"):
    return [dict(date=f"2026-11-{day:02}",id=f"{day}-{i}",actual=actual,reviewed=reviewed,
                 daily=reviewed,source=source,salary=salary,scope=scope,outcome_status="played",
                 stable_player_id=str(i)) for i in range(n)]


def test_weight_prior_only_and_bounded():
    r=source_weight_trial(rows(20)+rows(21)+rows(22,actual=0)+rows(23,actual=100),
                          target="2026-11-22",scope="NBA:FD:recovered")
    assert r["weight"]==pytest.approx(.5*40/70)
    assert r["training_rows"]==40
    assert r["learned_mae"]>r["reviewed_mae"]
    assert r["certified"] is False


def test_scope_and_duplicate_fail_closed():
    a=rows(20)
    with pytest.raises(ValueError,match="Duplicate"):
        uncertainty_trial(a+a,target="2026-11-21",scope="NBA:FD:recovered")
    with pytest.raises(ValueError,match="scope"):
        source_weight_trial(a,target="2026-11-21",scope="NFL")


def test_missing_and_insufficient_dates():
    a=rows(20,n=40)+rows(21)
    assert source_weight_trial(a,target="2026-11-21",scope="NBA:FD:recovered")["status"]=="insufficient"
    for r in a[40:]:
        r["actual"]=None
    assert uncertainty_trial(a,target="2026-11-22",scope="NBA:FD:recovered")["status"]=="insufficient"


def test_quantile_and_personal_fallback():
    a=rows(20,actual=8)+rows(21,actual=12)+rows(22,actual=10)
    r=uncertainty_trial(a,target="2026-11-22",scope="NBA:FD:recovered")
    assert r["pool"]==(-2,2)
    assert r["pooled"]["coverage"]==1
    assert r["pooled"]["width"]==4
    assert r["personalized"]==r["conditional"]
    assert r["personal_supported"]==0


def test_personal_uses_prior_distinct_days_only():
    a=sum([rows(d,actual=10+d%2) for d in range(20,26)],[])
    r=uncertainty_trial(a,target="2026-11-25",scope="NBA:FD:recovered")
    assert r["personal_supported"]==20
    assert r["training_rows"]==100
