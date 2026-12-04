"""Prepare operator-facing files from exact FanDuel contest candidate IDs."""
from csv import writer
from io import StringIO

import pandas as pd

from model import SLOTS, reconcile_entered_lineup
from nba_classic_rules import validate_team_roster
from nba_swap_execution import LABELS


ENTRY_STATUS_ARTIFACT = 'nba_operator_entry_status.json'


def ordered_candidates(pool, candidates):
    """Keep saved forecasts while checking identity, salary and native slot order."""
    if candidates.empty:
        return candidates
    if not {'lineup', 'slot', 'fanduel_id', 'player', 'salary'} <= set(candidates):
        raise ValueError('Candidate delivery requires lineup, slot, exact FanDuel ID, player and salary.')
    if candidates.lineup.isna().any():
        raise ValueError('Candidate delivery requires a lineup number on every row.')
    if 'adjusted_fd_points' not in pool:
        pool = pool.assign(adjusted_fd_points=None)
    if not pool.fanduel_id.is_unique or pool.fanduel_id.isna().any():
        raise ValueError('Candidate delivery requires unique FanDuel contest IDs.')
    original = pool.set_index('fanduel_id')
    ordered = []
    for _, roster in candidates.groupby('lineup', sort=True):
        entry = reconcile_entered_lineup(pool, roster)
        validate_team_roster(pool, entry.fanduel_id, require_teams=True)
        saved = roster.set_index('fanduel_id').loc[entry.fanduel_id].reset_index()
        if (not saved.player.eq(entry.fanduel_name).fillna(False).all()
                or not saved.salary.eq(entry.salary).fillna(False).all()):
            raise ValueError('Candidate name or salary conflicts with its exact FanDuel contest ID.')
        players = original.loc[entry.fanduel_id]
        ordered.append(saved.assign(slot=entry.slot, entry_slot=LABELS, team=players.team.to_numpy(),
                                    game=players.game.to_numpy(), roster_eligibility=entry.roster_eligibility))
    details = ['entry_slot', 'team', 'game', 'roster_eligibility']
    original_columns = [column for column in candidates if column not in details]
    return pd.concat(ordered, ignore_index=True)[original_columns + details]


def fanduel_upload_csv(candidates):
    """Encode validated rosters with the nine columns in the contest template."""
    output = StringIO(newline='')
    csv = writer(output)
    csv.writerow(SLOTS)
    for _, roster in candidates.groupby('lineup', sort=True):
        if tuple(roster.entry_slot) != LABELS or tuple(roster.slot) != tuple(SLOTS):
            raise ValueError('FanDuel delivery requires nine validated slots in native order.')
        csv.writerow(f'{pid}:{name}' for pid, name in zip(roster.fanduel_id, roster.player, strict=True))
    return output.getvalue().encode()
