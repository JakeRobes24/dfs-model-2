import pytest
from nfl_receiving_workload_shadow import direct, coherent, receiving_trial, workload_trial


def test_zero_shrink_coherent_equals_direct():
    r=dict(t=40,r=24,y=300,peer_catch=.5,peer_ypt=5,peer_ypr=10)
    assert direct(r,0)==pytest.approx(coherent(r,0,0))


def seasons():
    return {str(y):[dict(id=f"00-{i:07}",position="WR",team="NYG",traded=False,t=50,r=30,
                        y=300+i,w=12) for i in range(25)] for y in range(2023,2027)} | {
        str(y):[dict(id=f"00-{i:07}",position="RB",team="NYG",traded=False,t=50,r=30,
                    y=300+i,w=12) for i in range(25)] for y in []}


def test_receiving_fit_independent_of_holdout():
    s=seasons()
    a=receiving_trial(s)
    for r in s["2026"]:
        r["y"]+=100
    b=receiving_trial(s)
    assert a["fit_direct"]==b["fit_direct"]
    assert a["fit_coherent"]==b["fit_coherent"]
    assert b["holdout"]["raw"]["mae"]>a["holdout"]["raw"]["mae"]
    assert a["holdout_n"]==25


def workload():
    return [dict(season=y,game=f"{y}_{i}",player_id="p",metric="carries",
                 four_game=1 if i<20 else 10,actual=(1 if i<20 else 13))
            for y in (2025,2026) for i in range(40)]


def test_interval_fit_does_not_use_holdout():
    rows=workload()
    a=workload_trial(rows)["carries"]
    for r in rows:
        if r["season"]==2026:r["actual"]+=100
    b=workload_trial(rows)["carries"]
    assert a["bands"]==b["bands"]
    assert a["pooled"]["interval_score"]<b["pooled"]["interval_score"]
    assert a["train_n"]==40


def test_duplicate_rejected_and_missing_metrics_abstain():
    rows=workload()
    assert workload_trial(rows)["targets"]["status"]=="insufficient"
    with pytest.raises(ValueError,match="duplicate"):
        workload_trial(rows+[rows[0]])
