"""Regression controls for the three verified December 19 identity variants."""
from datetime import date

import pandas as pd
import pytest

from slate_import import contest_player_keys, player_key
from slate_research import match_public


@pytest.mark.parametrize("pid,team,game,contest_name,provider_name", [
    ("138232-110345", "ORL", "ORL@ATL", "Kevin Porter", "Kevin Porter Jr."),
    ("138232-228106", "POR", "POR@CHA", "Yang Hansen", "Hansen Yang"),
    ("138232-188425", "DAL", "CHI@DAL", "Dereck Lively", "Dereck Lively II"),
    ("138232-84708", "POR", "POR@CHA", "Robert Williams", "Robert Williams III"),
])
def test_verified_dec19_variants_do_not_escape_exact_contest_team_game(
        pid, team, game, contest_name, provider_name):
    expected = {player_key(contest_name), player_key(provider_name)}
    assert contest_player_keys(contest_name, pid, team=team, game=game) == expected
    assert contest_player_keys(provider_name, pid, team=team, game=game) == expected
    # A different contest, game or team must not inherit these aliases.
    other = "138233-" + pid.split("-")[1]
    assert contest_player_keys(contest_name, other, team=team, game=game) == {player_key(contest_name)}
    assert contest_player_keys(contest_name, pid, team=team, game=f"{team}@BOS") == {player_key(contest_name)}
    assert contest_player_keys(contest_name, pid, team="BOS", game=game) == {player_key(contest_name)}
    assert contest_player_keys("Different Person", pid, team=team, game=game) == {"differentperson"}

    pool = pd.DataFrame([dict(fanduel_id=pid, fanduel_name=contest_name, team=team, game=game)])
    day = date(2026, 12, 19)
    row = dict(player=provider_name, team=team, game=game, slate_date=day.isoformat())
    matched, = match_public(pool, [row], slate=day)
    assert matched["fanduel_id"] == pid
    assert not match_public(pool, [dict(row, fanduel_id=other)], slate=day)
    assert not match_public(pool, [dict(row, slate_date="2026-12-20")], slate=day)
    assert not match_public(pool, [dict(row, team="BOS")], slate=day)
    assert not match_public(pool, [dict(row, game=f"{team}@BOS")], slate=day)
    # No arbitrary choice if two original contest rows share an identity.
    duplicate = pd.concat([pool, pool.assign(fanduel_id=other, fanduel_name=provider_name)])
    assert not match_public(duplicate, [row], slate=day)
