"""Read-only FanDuel NFL DAILY coverage audit. No lock or scoring certification."""
import csv
import hashlib
import io
import math
import re
from collections import Counter, defaultdict
from copy import deepcopy
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
from cross_slate_identity import nfl_contest_name_keys
from nfl_contest_import import import_nfl_contest

TEAMS = dict(item.split(":") for item in (
    "ARI:Arizona Cardinals;ATL:Atlanta Falcons;BAL:Baltimore Ravens;BUF:Buffalo Bills;"
    "CAR:Carolina Panthers;CHI:Chicago Bears;CIN:Cincinnati Bengals;CLE:Cleveland Browns;"
    "DAL:Dallas Cowboys;DEN:Denver Broncos;DET:Detroit Lions;GB:Green Bay Packers;"
    "HOU:Houston Texans;IND:Indianapolis Colts;JAX:Jacksonville Jaguars;KC:Kansas City Chiefs;"
    "LAC:Los Angeles Chargers;LAR:Los Angeles Rams;LV:Las Vegas Raiders;MIA:Miami Dolphins;"
    "MIN:Minnesota Vikings;NE:New England Patriots;NO:New Orleans Saints;NYG:New York Giants;"
    "NYJ:New York Jets;PHI:Philadelphia Eagles;PIT:Pittsburgh Steelers;SEA:Seattle Seahawks;"
    "SF:San Francisco 49ers;TB:Tampa Bay Buccaneers;TEN:Tennessee Titans;WAS:Washington Commanders"
).split(";"))

def norm(value):
    return re.sub(r"[^a-z0-9]", "", str(value).lower())

TEAM_KEYS = {norm(v): k for k, v in TEAMS.items()}
TEAM_KEYS.update({norm(k): k for k in TEAMS})
TEAM_KEYS.update({"la": "LAR", "jac": "JAX", "wsh": "WAS"})

# Operator-verified exact Dec 10 FanDuel and DAILY pair. The same provider
# suffix can be used elsewhere, so this exception never follows that suffix.
VERIFIED_SNAPSHOT_ALIASES = {
    ("137700", "b899ddc0e47d32d2bdfb50bb85d674169e56eb9717234836ee9ed0e349bfac40",
     "6108ad391e3ae832a29c0cce9fcfb04c40415f0edce67c846d88f3ecf085bbd5"): {
        "137700-40442": ("aaronjonessr", "aaronjones", "MIN", "MIN@NE", "RB", 10200),
    },
}
SPECIAL_LAYOUTS = {"DEF": "dst_owner_approved", "K": "kicker_owner_approved"}

def team(value):
    return TEAM_KEYS.get(norm(value), "")

def game(value):
    parts = [team(p) for p in str(value).split("@")]
    return "@".join(parts) if len(parts) == 2 and all(parts) and parts[0] != parts[1] else ""

def number(value):
    try:
        n = float(str(value).replace("$", "").replace(",", ""))
        return n if math.isfinite(n) else None
    except (TypeError, ValueError):
        return None

def raw_bytes(raw):
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    if not isinstance(raw, bytes) or len(raw) > 8 * 1024 * 1024:
        raise ValueError("Expected CSV below 8 MiB")
    return raw


def defense_name_matches(name, club):
    full_name = TEAMS[club]
    if norm(name) == norm(full_name):
        return True
    city, nickname = full_name.rsplit(" ", 1)
    return any(norm(name) == norm(label) + "dst" for label in (club, full_name, city, nickname))


def special_projection(row, index):
    """Check the owner-approved field against the original displayed FD value."""
    if row[-2:] != ["", ""] or not all(re.fullmatch(r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)", cell)
                                          and number(cell) is not None for cell in row[5:index+1]):
        return None, "invalid_daily_special_layout"
    salary = number(row[3])
    if salary is None or not re.fullmatch(r"\$?(?:\d+|\d{1,3}(?:,\d{3})+)", row[3]) or not 0 < salary <= 60000:
        return None, "invalid_daily_special_salary"
    if not re.fullmatch(r"[+-]?(?:\d+(?:\.\d{1,2})?|\.\d{1,2})", row[4]):
        return None, "daily_special_value_mismatch"
    points = Decimal(row[index])
    if not -30 <= points <= 150:
        return None, "invalid_daily_special_layout"
    expected = (points * 1000 / Decimal(int(salary))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    if Decimal(row[4]) != expected:
        return None, "daily_special_value_mismatch"
    return float(points), None


def read_daily(raw):
    raw = raw_bytes(raw)
    rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
    if not rows:
        raise ValueError("Empty DAILY export")
    header = [norm(x) for x in rows[0]]
    expected = ["player","team","gameinfo","salary","value","completionsattempts",
                "passingyards","passingtouchdowns","interceptionsthrown","rushingattempts",
                "rushingyards","rushingtouchdowns","receptions","targets","receivingyards",
                "receivingtouchdowns","fantasy","positionrank","overallrank","opponentdefensiverank"]
    if header != expected:
        raise ValueError("Unrecognized NFL DAILY export header")
    out = []
    for i, row in enumerate(rows[1:], 2):
        if not any(row):
            continue
        if len(row) < 5:
            raise ValueError(f"Malformed DAILY row {i}")
        name, raw_team, raw_game, sal, value = row[:5]
        t, g = team(raw_team), game(raw_game)
        if not name or not t or not g or t not in g.split("@"):
            raise ValueError(f"Invalid DAILY identity at row {i}")
        defense = defense_name_matches(name, t)
        layout, points, field = "unrecognized", None, None
        layout_issue = None
        if len(row) == 20 and re.fullmatch(r"\d+(?:\.\d+)?/\d+(?:\.\d+)?", row[5]):
            layout = "offense_header"
            points = number(row[16])
        elif (defense and len(row) == 14) or (not defense and len(row) == 17):
            layout, index = (SPECIAL_LAYOUTS["DEF"], 11) if defense else (SPECIAL_LAYOUTS["K"], 14)
            points, layout_issue = special_projection(row, index)
            field = {"schema": layout, "field_index": index, "raw": row[index], "displayed_value": row[4]}
        components = {}
        if layout == "offense_header":
            completions, attempts = (number(x) for x in row[5].split("/"))
            components = dict(zip(("passing_yards","passing_td","interceptions","rushing_attempts",
                                  "rushing_yards","rushing_td","receptions","targets",
                                  "receiving_yards","receiving_td"), (number(x) for x in row[6:16])))
            components.update(completions=completions,pass_attempts=attempts)
        out.append({"row": i, "name": name, "team": t, "game": g,
                    "offensive_components": components,
                    "salary": number(sal), "layout": layout, "projection_fd": points,
                    "defense": defense, "special_projection_field": field, "layout_issue": layout_issue,
                    "rushing_attempts": number(row[9]) if layout == "offense_header" else None,
                    "targets": number(row[13]) if layout == "offense_header" else None})
    return out

def audit_nfl_daily(contest_raw, daily_raw, *, contest_id, single_game=False, verified_snapshot_aliases=False):
    contest_raw, daily_raw = raw_bytes(contest_raw), raw_bytes(daily_raw)
    if type(verified_snapshot_aliases) is not bool:
        raise ValueError("Verified NFL snapshot aliases require explicit boolean opt-in")
    # Intake, scoring and final validation share immutable import inputs.
    # Return an isolated copy so current review output cannot alter the next stage.
    return deepcopy(_exact_daily_audit(contest_raw, daily_raw, contest_id, single_game, verified_snapshot_aliases))


@lru_cache(maxsize=2, typed=True)
def _exact_daily_audit(contest_raw, daily_raw, contest_id, single_game, verified_snapshot_aliases):
    contest_hash = hashlib.sha256(contest_raw).hexdigest()
    daily_hash = hashlib.sha256(daily_raw).hexdigest()
    snapshot_aliases = VERIFIED_SNAPSHOT_ALIASES.get((str(contest_id), contest_hash, daily_hash), {})
    if verified_snapshot_aliases and not snapshot_aliases:
        raise ValueError("No verified NFL aliases for these exact contest and DAILY bytes")
    pool = import_nfl_contest(contest_raw, expected_contest_id=contest_id, single_game=single_game)
    daily = read_daily(daily_raw)
    keyed = defaultdict(list)
    for d in daily:
        key = "DST" if d["defense"] else norm(d["name"])
        keyed[(key, d["team"], d["game"])].append(d)
    contest_keys = []
    alias_receipts = []
    for p in pool:
        t, g = team(p["team"]), game(p["game"])
        if not t or not g:
            raise ValueError("Unrecognized contest team or game")
        k = "DST" if p["positions"] == ["DEF"] else norm(p["player"])
        approved = snapshot_aliases.get(p["player_id"]) if verified_snapshot_aliases else None
        if approved:
            contest_name, export_name, club, matchup, position, salary = approved
            identity = k, t, g, p["positions"], p["salary"]
            prospects = keyed[(export_name, club, matchup)]
            if (identity != (contest_name, club, matchup, [position], salary)
                    or len(prospects) != 1 or prospects[0]["salary"] != salary
                    or keyed.get((k, t, g))):
                raise ValueError("Verified NFL alias does not match a unique, exact identity and salary")
            k = export_name
            alias_receipts.append({"player_id": p["player_id"], "contest_name": p["player"],
                                   "daily_name": prospects[0]["name"], "daily_row": prospects[0]["row"],
                                   "team": t, "game": g, "position": position, "salary": salary})
        names = {k} if approved or k == "DST" else nfl_contest_name_keys(p)
        contest_keys.append([(name, t, g) for name in sorted(names)])
    counts = Counter(key for keys in contest_keys for key in keys)
    used = set()
    output = []
    for p, keys in zip(pool, contest_keys):
        matches = [row for key in keys for row in keyed.get(key, [])]
        issues = []
        d = None
        if len(matches) > 1 or any(counts[key] > 1 and keyed.get(key) for key in keys):
            issues.append("ambiguous_identity")
        elif not matches:
            issues.append("missing_identity")
        else:
            d = matches[0]
            used.add(d["row"])
            position = p["positions"][0]
            expected = SPECIAL_LAYOUTS.get(position, "offense_header")
            if d["layout"] != expected:
                issues.append("position_layout_mismatch")
            if d["salary"] is None:
                issues.append("daily_salary_missing")
            elif d["salary"] != p["salary"]:
                issues.append("daily_salary_mismatch")
            if d["layout_issue"]:
                issues.append(d["layout_issue"])
            elif d["projection_fd"] is None:
                issues.append("invalid_or_missing_score")
            if (not (verified_snapshot_aliases and p["player_id"] in snapshot_aliases)
                    and p["positions"] != ["DEF"] and norm(d["name"]) != norm(p["player"])
                    and d["salary"] == p["salary"] and not issues):
                alias_receipts.append({"player_id": p["player_id"], "contest_name": p["player"],
                                       "daily_name": d["name"], "daily_row": d["row"], "team": d["team"],
                                       "game": d["game"], "position": position, "salary": p["salary"]})
        layout_matches = d is not None and "position_layout_mismatch" not in issues
        salary_matches = layout_matches and d["salary"] == p["salary"]
        special = d["special_projection_field"] if layout_matches else None
        output.append({**p, "daily_name": d["name"] if d else None,
                       "daily_row": d["row"] if d else None,
                       "daily_salary": d["salary"] if d else None,
                       "projection_fd": d["projection_fd"] if layout_matches and (
                           salary_matches or special is None and norm(d["name"]) == norm(p["player"])
                       ) else None,
                       "unlabeled_fd_candidate": None,
                       **({"daily_special_projection_field": special} if special is not None else {}),
                       "rushing_attempts": d["rushing_attempts"] if d else None,
                       "targets": d["targets"] if d else None,
                       "offensive_components": d["offensive_components"] if d and "position_layout_mismatch" not in issues else {},
                       "issues": issues})
    active = [p for p in output if p["status"] != "out"]
    report = {"contest_id": str(contest_id), "single_game": single_game,
            "contest_sha256": contest_hash, "daily_sha256": daily_hash,
            "contest_players": len(pool), "eligible_players": len(active),
            "daily_rows": len(daily), "matched": sum(p["daily_row"] is not None for p in output),
            "eligible_header_scores": sum(p["projection_fd"] is not None and "daily_special_projection_field" not in p for p in active),
            "eligible_special_scores": sum(p["projection_fd"] is not None and "daily_special_projection_field" in p for p in active),
            "unused_daily_rows": [d["row"] for d in daily if d["row"] not in used],
            "certified": False, "players": output,
            "warning": "Coverage audit only. Special-position DAILY fields use the owner-approved layout."}
    if alias_receipts:
        report["verified_snapshot_aliases" if verified_snapshot_aliases else "verified_identity_aliases"] = alias_receipts
    return report
