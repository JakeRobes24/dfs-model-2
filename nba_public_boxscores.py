"""Export dated ESPN NBA final box scores for an explicitly scoped set of games.

Official NBA box scores remain the preferred verification source. ESPN data is
an independently retrieved secondary source, not FanDuel contest scoring.
"""
import csv
import json
from math import isfinite
import sys
from urllib.request import Request, urlopen

GAMES = {"BOS@GSW", "DAL@UTA", "DEN@CHI", "IND@NYK", "OKC@MIA", "ORL@WAS"}
STAT_LABELS = dict(points='PTS', rebounds='REB', assists='AST', steals='STL', blocks='BLK', turnovers='TO')


def fetch(url):
    with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0 DFS-research-audit"}), timeout=25) as response:
        return json.load(response)


def minutes(value):
    if ":" in str(value):
        m, s = value.split(":", 1)
        return round(float(m) + float(s) / 60, 3)
    return float(value)


def played_stats(labels, values):
    if len(labels) != len(values) or len(set(labels)) != len(labels):
        raise ValueError('Incomplete or duplicate ESPN box labels')
    row = dict(zip(labels, values))
    minimum = {'MIN', *STAT_LABELS.values()}
    if not minimum <= row.keys():
        raise ValueError('Incomplete ESPN box statistics')
    playing_time = minutes(row['MIN'])
    fields = {key: float(row[label]) for key, label in STAT_LABELS.items()}
    if not 0 < playing_time <= 60 or not all(isfinite(value) and value.is_integer() and value >= 0
                                             for value in fields.values()):
        raise ValueError('Invalid ESPN box statistics')
    return playing_time, fields


def export():
    schedule = fetch("https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates=20261122")
    writer = csv.writer(sys.stdout)
    writer.writerow(["game", "name", "team", "minutes", "points", "rebounds", "assists", "steals", "blocks", "turnovers", "fd_points", "source"])
    covered = set()
    for event in schedule.get("events", []):
        comp = event["competitions"][0]
        teams = {c["homeAway"]: c["team"]["abbreviation"] for c in comp["competitors"]}
        code = teams["away"] + "@" + teams["home"]
        aliases = {"UTAH": "UTA", "NY": "NYK", "GS": "GSW", "WSH": "WAS"}
        code = aliases.get(teams["away"], teams["away"]) + "@" + aliases.get(teams["home"], teams["home"])
        if code not in GAMES:
            continue
        if comp.get("status", {}).get("type", {}).get("completed") is not True:
            raise ValueError("Game not final: " + code)
        summary_url = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event=" + str(event["id"])
        data = fetch(summary_url)
        covered.add(code)
        for side in data["boxscore"]["players"]:
            team = side["team"]["abbreviation"]
            for group in side["statistics"]:
                labels = group.get("labels", [])
                for item in group.get("athletes", []):
                    if item.get('didPlay') is False and not item.get('stats'):
                        print("DNP|" + code + "|" + item["athlete"]["displayName"] + "|" + team, file=sys.stderr)
                        continue
                    try:
                        if item.get('didPlay') is False:
                            raise ValueError('Secondary DNP and statistics conflict')
                        mins, fields = played_stats(labels, item.get('stats', []))
                    except (ValueError, TypeError) as exc:
                        print('UNRESOLVED', code, item['athlete']['displayName'], team, str(exc),
                              sep='|', file=sys.stderr)
                        continue
                    fd = fields["points"] + 1.2 * fields["rebounds"] + 1.5 * fields["assists"] + 3 * fields["steals"] + 3 * fields["blocks"] - fields["turnovers"]
                    writer.writerow([code, item["athlete"]["displayName"], team, mins,
                                     *(fields[k] for k in ("points", "rebounds", "assists", "steals", "blocks", "turnovers")),
                                     round(fd, 2), summary_url])
    if covered != GAMES:
        raise ValueError("Missing contest games: " + repr(sorted(GAMES - covered)))


if __name__ == "__main__":
    export()
