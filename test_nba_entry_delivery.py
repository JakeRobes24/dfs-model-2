"""Verify the same-initial/surname delivery and distinct lock/slot checks."""
import csv
from io import BytesIO, StringIO

import pandas as pd
import pytest

from model import SLOTS, consensus, optimize
from nba_entry_delivery import fanduel_upload_csv, ordered_candidates
from nba_swap_execution import LABELS, direct_replacement_options
from slate_import import reconcile_exports
from test_nba_csv_pipeline_integration import synthetic_exports


KEYONTE = '99999-1010'
KYSHAWN = '99999-1001'


def george_exports():
    contest, daily = (pd.read_csv(BytesIO(raw)) for raw in synthetic_exports())
    names = {'Fixture Player 10': 'Keyonte George', 'Fixture Player 1': 'Kyshawn George'}
    contest.Nickname = contest.Nickname.replace(names)
    contest.loc[contest.Id.eq(KEYONTE), 'Roster Position'] = 'PG'
    daily.player = daily.player.replace(names)
    daily.loc[daily.player.eq('Keyonte George'), 'fantasy'] = 52
    daily.loc[daily.player.eq('Kyshawn George'), 'fantasy'] = 51
    return tuple(frame.to_csv(index=False).encode() for frame in (contest, daily))


def test_delivery_keeps_exact_george_players_and_full_roster_slots():
    pool, _, _ = reconcile_exports(*george_exports())
    scored = consensus(pool)
    saved = optimize(scored, number=1)
    original = saved.copy()
    delivered = ordered_candidates(pool, saved)
    pd.testing.assert_frame_equal(saved, original)
    assert delivered.slot.tolist() == SLOTS and tuple(delivered.entry_slot) == LABELS
    assert delivered.set_index('fanduel_id').loc[KEYONTE, ['player', 'team', 'salary']].tolist() == [
        'Keyonte George', 'NYK', 6000]
    assert delivered.set_index('fanduel_id').at[KYSHAWN, 'player'] == 'Kyshawn George'
    header, roster = csv.reader(StringIO(fanduel_upload_csv(delivered).decode()))
    assert header == SLOTS
    assert roster == [f'{p.fanduel_id}:{p.player}' for p in delivered.itertuples()]
    assert roster[0] == f'{KEYONTE}:Keyonte George'
    assert f'{KYSHAWN}:Kyshawn George' in roster[1:]
    assert ordered_candidates(pool, delivered).equals(delivered)


def test_wrong_identity_wrong_slot_and_lock_are_distinct_rejections():
    pool, _, _ = reconcile_exports(*george_exports())
    scored = consensus(pool)
    # Hold a different SG in a later game so the late check tests the incoming player's lock.
    without_kyshawn = scored.assign(eligible=scored.eligible & ~scored.fanduel_id.eq(KYSHAWN))
    saved = optimize(without_kyshawn, number=1, fixed_slots={1: '99999-1006'})
    delivered = ordered_candidates(pool, saved)
    assert delivered.iloc[0].fanduel_id == KEYONTE
    assert KYSHAWN not in set(delivered.fanduel_id)
    mistaken_name = saved.copy()
    mistaken_name.loc[mistaken_name.fanduel_id.eq(KEYONTE), 'player'] = 'Kyshawn George'
    with pytest.raises(ValueError, match='name or salary conflicts'):
        ordered_candidates(pool, mistaken_name)

    wrong_position = saved.copy()
    wrong_position.loc[wrong_position.fanduel_id.eq(KEYONTE), ['fanduel_id', 'player']] = [
        KYSHAWN, 'Kyshawn George']
    with pytest.raises(ValueError, match='invalid slot'):
        ordered_candidates(pool, wrong_position)

    assert KYSHAWN not in set(direct_replacement_options(scored, delivered, 'PG').in_id)
    # Check the same identity in an eligible seat before and after its game locks.
    early_games = set(pool.loc[pool.game.eq('ATL@BOS'), 'fanduel_id'])
    assert KYSHAWN in early_games and KEYONTE not in early_games
    assert KYSHAWN in set(direct_replacement_options(scored, delivered, 'SG').in_id)
    assert KYSHAWN not in set(direct_replacement_options(scored, delivered, 'SG', early_games).in_id)
