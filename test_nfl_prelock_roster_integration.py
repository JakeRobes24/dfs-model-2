"""Integration regression for the optional strict NFL game-day roster path."""
import pytest
from nfl_prelock_pipeline import run_nfl_prelock_pipeline
from test_nfl_prelock_pipeline import inputs, TIME


def setup():
    csv, projections, candidates, kw = inputs()
    for p in projections:
        p.update(source="Provider", source_version="v1", source_record_id=p["player_id"])
    reports = [dict(player_id=p["player_id"], team="DAL", game="DAL@NYG",
                    official=True, source="Official game-day status", record_id=p["player_id"],
                    published_at="2026-11-22T16:00:00Z", observed_at=TIME,
                    status="active") for p in projections]
    return csv, projections, candidates, kw, reports


def run(change=None, **extra):
    csv, projections, candidates, kw, reports = setup()
    if change:
        change(reports)
    return run_nfl_prelock_pipeline(csv, projections, candidates, **kw,
                                   game_day_roster_evidence=reports, **extra)


def test_strict_active_overrides_advisory_developmental_label():
    r = run(roster_status_by_id={"136799-1": "DEV"})
    assert r["certified"] and r["ready"]
    assert r["rankings"][0]["projected_fd"] == 126
    assert r["game_day_roster_review"]["rows"][0]["decision"] == "confirmed_active"


def test_newer_inactive_blocks_stale_active():
    def change(reports):
        reports.append(dict(reports[0], status="inactive", record_id="new",
                            published_at="2026-11-22T16:30:00Z"))
    r = run(change)
    assert not r["ready"] and not r["rankings"]
    assert r["officially_out_conflict_ids"] == ["136799-1"]


def test_simultaneous_contradiction_blocks():
    r = run(lambda reports: reports.append(dict(reports[0], status="inactive", record_id="new")))
    assert not r["ready"]
    assert r["game_day_status_conflict_ids"] == ["136799-1"]


def test_post_cutoff_inactive_does_not_override():
    r = run(lambda reports: reports.append(dict(reports[0], status="inactive", record_id="late",
              published_at="2026-11-22T18:00:00Z", observed_at="2026-11-22T18:00:00Z")))
    assert r["ready"] and r["certified"]
    assert len(r["game_day_roster_review"]["rejected"]) == 1


def test_identity_mismatch_cannot_certify():
    r = run(lambda reports: reports[0].update(team="NYG"))
    assert r["ready"] and not r["certified"]
    assert r["uncertain_status_ids"] == ["136799-1"]


def test_contest_out_is_never_silently_unlocked():
    r = run(lambda reports: reports.append(dict(reports[0], player_id="136799-10", record_id="out")))
    assert not r["ready"]
    assert r["contest_out_conflict_ids"] == ["136799-10"]


def test_mixed_contract_rejected():
    with pytest.raises(ValueError, match="Choose either"):
        run(official_status_evidence=[])


def test_unknown_roster_label_id_rejected():
    with pytest.raises(ValueError, match="exact contest"):
        run(roster_status_by_id={"wrong": "DEV"})


def test_missing_report_never_certifies():
    r = run(lambda reports: reports.pop(0))
    assert r["ready"] and not r["certified"]
    assert r["uncertain_status_ids"] == ["136799-1"]
