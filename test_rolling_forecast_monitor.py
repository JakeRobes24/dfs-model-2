import pytest
from rolling_forecast_monitor import monitor


def rows(day, err, *, n=20, sport="NBA", scope="classic", policy="v1", stage="review"):
    return [dict(date=f"2026-11-{day:02}", contest=str(day), id=f"{day}-{i}",
                 sport=sport, scope=scope, policy=policy, stage=stage,
                 actual=10, baseline=11, reviewed=10+err, outcome_status="played")
            for i in range(n)]


def test_warning_only_after_three_prior_dates_and_same_sample():
    x=monitor(sum([rows(d,0) for d in (20,21,22)]+[rows(23,3)],[]),as_of="2026-11-24")
    assert [r["warning"] for r in x["rows"]]==["insufficient"]*3+["review"]
    assert x["rows"][-1]["deterioration_delta"]==3
    assert x["rows"][-1]["baseline_mae"]==1
    assert x["certified"] is False


def test_prior_only_shadow_shrinks_and_does_not_use_future():
    x=monitor(rows(20,2)+rows(21,2)+rows(22,2)+rows(23,100),as_of="2026-11-23")
    r=x["rows"][-1]
    assert x["at_or_after_cutoff"]==20
    assert r["bias_shadow"]["offset"]==pytest.approx(80/70)
    assert r["bias_shadow"]["mae"]==pytest.approx(2-80/70)


def test_streams_separate_and_missing_not_zero():
    a=rows(20,2)+rows(21,2)+rows(22,2,policy="v2")+rows(22,2,sport="NFL")
    a[0]["actual"]=""
    a[1]["outcome_status"]="unresolved"
    x=monitor(a,as_of="2026-11-23")
    assert x["excluded"]==2
    assert len(x["rows"])==4
    assert all(r["bias_shadow"] is None for r in x["rows"])


def test_duplicate_and_wrong_contest_fail():
    a=rows(20,0)
    with pytest.raises(ValueError,match="Duplicate"):
        monitor(a+a,as_of="2026-11-21")
    a[0]["id"]="wrong-1"
    with pytest.raises(ValueError,match="exact contest"):
        monitor(a,as_of="2026-11-21")


def test_equal_day_weight_and_same_day_not_training():
    a=rows(20,2,n=20)+rows(21,4,n=80)+rows(22,0)
    b=[dict(r,contest="99",id="99-"+str(i)) for i,r in enumerate(rows(22,0))]
    x=monitor(a+b,as_of="2026-11-23",shrink=0)
    r=x["rows"][-1]
    assert r["n"]==40
    assert r["bias_shadow"]["offset"]==3
    assert r["bias_shadow"]["training_rows"]==100
