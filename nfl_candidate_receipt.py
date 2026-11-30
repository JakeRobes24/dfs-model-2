"""Content-addressed NFL candidate receipts; no network write or settlement claim.

A receipt captures full contest and projection inputs, including missing values.
Supplied timing and source provenance still require independent verification.
Generated candidates are never identified as submitted entries.
"""
import base64
import csv
import hashlib
import io
import json
from collections import Counter
from datetime import date
from lock_receipt_audit import audit_lock_receipt, number, stamp
from nfl_contest_import import import_nfl_contest, attach_nfl_projections


def _csv(rows, fields):
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows({key: row.get(key) for key in fields} for row in rows)
    return buffer.getvalue().encode()


def build_nfl_candidate_receipt(contest_csv, projections, entries, *, contest_id,
                                slate_date, source_version, format_name,
                                decision_cutoff, captured_at, lock_utc, context=None):
    if format_name not in {"NFL_MAIN", "NFL_SINGLE"}:
        raise ValueError("Unsupported NFL receipt format")
    if not isinstance(source_version, str) or not source_version.strip():
        raise ValueError("Source version required")
    date.fromisoformat(slate_date)
    decision, captured, lock = map(stamp, (decision_cutoff, captured_at, lock_utc))
    if not decision <= captured < lock:
        raise ValueError("Require decision cutoff <= capture < lock")
    if not isinstance(contest_csv, (str, bytes)):
        raise ValueError("Original contest CSV required")
    raw = contest_csv if isinstance(contest_csv, bytes) else contest_csv.encode("utf-8")
    pool = import_nfl_contest(raw, expected_contest_id=contest_id,
                             single_game=format_name == "NFL_SINGLE")
    joined = attach_nfl_projections(pool, projections, slate_date=slate_date,
                                    source_version=source_version)
    by_id = {p["player_id"]: p for p in joined}
    for row in projections:
        val, asof = row.get("projection_fd"), row.get("asof_utc")
        if val is not None:
            number(str(val))
        if asof is not None and stamp(asof) > decision:
            raise ValueError("Projection published after decision cutoff")
    if not isinstance(entries, list) or not entries:
        raise ValueError("Candidate rows required")
    groups = {}
    for entry in entries:
        label = entry.get("lineup")
        pid = entry.get("id")
        if not isinstance(label, str) or not label.strip() or pid not in by_id:
            raise ValueError("Invalid candidate or contest ID")
        if stamp(entry.get("created_utc")) > decision:
            raise ValueError("Candidate created after decision cutoff")
        p = by_id[pid]
        if p["status"] == "out" or p["projection_fd"] is None or not p["asof_utc"]:
            raise ValueError("Selected player lacks eligible timestamped projection")
        slot = entry.get("slot", "")
        if format_name == "NFL_MAIN" and slot.rstrip("123") not in p["roster_eligibility"]:
            raise ValueError("Candidate slot violates contest eligibility")
        if format_name == "NFL_SINGLE" and slot == "MVP" and 2*p["mvp_salary"] != 3*p["salary"]:
            raise ValueError("MVP salary mismatch")
        groups.setdefault(label, []).append(p["team"])
    if format_name == "NFL_MAIN":
        for teams in groups.values():
            if len(set(teams)) < 3 or max(Counter(teams).values()) > 4:
                raise ValueError("Classic team composition is invalid")
    pool_bytes = _csv([dict(id=p["player_id"], projection_fd=p["projection_fd"],
                            salary=p["salary"]) for p in joined],
                      ("id", "projection_fd", "salary"))
    entry_bytes = _csv(entries, ("lineup", "slot", "id", "reported_total"))
    audit = audit_lock_receipt(
        pool_bytes, entry_bytes, contest_id=contest_id, format_name=format_name,
        expected_ids=list(by_id), recorded_at=captured_at, cutoff=lock_utc, evidence=None)
    if not audit["arithmetic_matches"]:
        raise ValueError("Candidate total differs from saved projections")
    packet = dict(version=1, kind="generated_candidate", contest_id=str(contest_id),
                  slate_date=slate_date, source_version=source_version, format_name=format_name,
                  decision_cutoff=decision_cutoff, captured_at=captured_at, lock_utc=lock_utc,
                  contest_input_kind="bytes" if isinstance(contest_csv, bytes) else "utf8_text",
                  contest_base64=base64.b64encode(raw).decode("ascii"),
                  contest_sha256=hashlib.sha256(raw).hexdigest(),
                  original_projections=projections, original_entries=entries,
                  normalized_pool_csv=pool_bytes.decode(), normalized_entries_csv=entry_bytes.decode(),
                  context=context, audit=audit, certified=False,
                  missing_projection_ids=[p["player_id"] for p in joined
                                          if p["projection_fd"] is None or not p["asof_utc"]])
    payload = json.dumps(packet, sort_keys=True, ensure_ascii=False, allow_nan=False,
                         separators=(",", ":"))
    return dict(sha256=hashlib.sha256(payload.encode()).hexdigest(), payload=payload,
                certified=False, kind="generated_candidate")
