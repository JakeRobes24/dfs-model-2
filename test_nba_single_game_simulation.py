from datetime import date
import json

import numpy as np
import pandas as pd
import pytest

from nba_simulation import OutcomeDraws, candidate_range_receipt
from nba_simulation_evidence import draw_archive, recover_draw_archive


def test_mvp_multiplier_survives_simulation_draw_checkpoint():
    players = pd.Index([f'137000-{i}' for i in range(6)])
    points = np.array([[42., 36., 30., 26., 19., 13.], [51., 32., 28., 21., 17., 10.]])
    draws = OutcomeDraws(players, np.full(points.shape, 30.), points)
    first = pd.DataFrame(dict(lineup='First', fanduel_id=players,
                              slot=['MVP', 'UTIL', 'UTIL', 'UTIL', 'UTIL', 'UTIL'],
                              score_multiplier=[1.5, 1., 1., 1., 1., 1.]))
    second = first.assign(lineup='Second', fanduel_id=players[[1, 0, 2, 3, 4, 5]])
    rosters = pd.concat([first, second], ignore_index=True)
    expected = {'First': points.sum(axis=1) + .5 * points[:, 0],
                'Second': points.sum(axis=1) + .5 * points[:, 1]}
    ranges = draws.lineup_ranges(rosters)
    ranges['reviewed_fd'] = ranges.lineup.map({key: values[0] for key, values in expected.items()})
    assert ranges.fd_p50.tolist() == [expected[key].mean() for key in ranges.lineup]
    pool = pd.DataFrame(dict(fanduel_id=players, adjusted_minutes=30., adjusted_fd_points=points[0],
                             contest_format='single_game'))
    receipt = candidate_range_receipt(pool, rosters, ranges, slate=date(2026, 12, 11),
                                       captured_at='2026-12-11T19:00:00-05:00',
                                       timing='before_scheduled_tip', draws=2, seed=42, training_players=20)
    archive, comparisons = draw_archive(receipt, draws)
    assert comparisons.lineup_ahead_share.tolist() == [1.]
    reloaded = recover_draw_archive(receipt, archive)
    pd.testing.assert_frame_equal(reloaded.lineup_ranges(rosters), draws.lineup_ranges(rosters))
    tampered = json.loads(receipt)
    tampered['players'][0]['score_multiplier'] = 1.
    with pytest.raises(ValueError, match='multipliers disagree'):
        recover_draw_archive(json.dumps(tampered), archive)
    with pytest.raises(ValueError, match='original roster slots'):
        candidate_range_receipt(pool, rosters.drop(columns='score_multiplier'), ranges,
                                slate=date(2026, 12, 11), captured_at='2026-12-11T19:00:00-05:00',
                                timing='before_scheduled_tip', draws=2, seed=42, training_players=20)
