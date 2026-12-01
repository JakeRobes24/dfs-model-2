"""Research-only cross-season calibration of two-or-more offensive TDs for RBs."""
import argparse
import json
from pathlib import Path

import numpy as np

from nfl_joint_workload_efficiency import K, LIMIT, build, fit_volume, rate, volume
from nfl_td_probability import DISPERSION_GRID, brier, event_probability


def multi_td_probability(mu, dispersion=0.):
    """Count-tail probability at a fixed mean for Poisson or negative binomial."""
    any_td = event_probability(mu, dispersion)
    mu = np.asarray(mu, dtype=float)
    # P(N=1) = P(N=0) * mu / (1 + dispersion * mu).
    exactly_one = (1. - any_td) * mu / (1. + dispersion * mu)
    return np.clip(any_td - exactly_one, 0., 1.)


def paired_rbs(rows):
    common = ['season','week','game','team','id']
    rb = rows.loc[rows.position.eq('RB')]
    rush = rb.loc[rb.metric.eq('carries')].set_index(common)
    receive = rb.loc[rb.metric.eq('targets')].set_index(common)
    matched = rush.index.intersection(receive.index, sort=False)
    if not rush.index.is_unique or not receive.index.is_unique:
        raise ValueError('Ambiguous historical RB identity')
    return rush.loc[matched].reset_index(), receive.loc[matched].reset_index()


def _component(train, calibration, test, field):
    weights = fit_volume(train)
    train_load = volume(train, *weights)
    actual = field + '_actual'
    strength = min(K, key=lambda k: (brier(train[actual], event_probability(train_load * rate(train, field, k))), k))
    means = [volume(frame, *weights) * rate(frame, field, strength) for frame in (calibration, test)]
    return means, dict(workload_weights=weights, prior_opportunities=strength)


def replay(rows, *, train_year, test_year):
    if train_year >= test_year:
        raise ValueError('Fit season must precede evaluation season')
    rush, receive = paired_rbs(rows)
    def partitions(frame):
        year = frame.season.eq(train_year)
        return (frame.loc[year & frame.week.le(12)], frame.loc[year & frame.week.gt(12)],
                frame.loc[frame.season.eq(test_year)])
    rushing, receiving = partitions(rush), partitions(receive)
    if min(map(len, rushing)) < 100:
        raise ValueError('Insufficient matched historical RB games')
    rush_means, rush_settings = _component(*rushing, 'rushing_tds')
    receive_means, receive_settings = _component(*receiving, 'receiving_tds')
    calibration_mu, test_mu = [r + s for r, s in zip(rush_means, receive_means)]
    calibration_actual = rushing[1].rushing_tds_actual + receiving[1].receiving_tds_actual
    test_actual = rushing[2].rushing_tds_actual + receiving[2].receiving_tds_actual
    calibration_events = calibration_actual.ge(2).to_numpy()
    if calibration_events.sum() < 10:
        raise ValueError('Insufficient calibration multi-TD events')
    dispersion = min(DISPERSION_GRID, key=lambda a: (brier(calibration_events, multi_td_probability(calibration_mu, a)), a))
    poisson = multi_td_probability(test_mu)
    adjusted = multi_td_probability(test_mu, dispersion)
    # Frozen earlier incidence is a simple comparator, including when sparse tails
    # make a model score look better than the any-event baseline alone.
    flat = np.full(len(test_actual), calibration_events.mean())
    def grade(mask):
        actual = test_actual.loc[mask].ge(2).to_numpy()
        if not len(actual):
            return dict(rows=0)
        return dict(rows=len(actual), multi_td_games=int(actual.sum()), actual=float(actual.mean()),
                    probabilities={k:float(p[mask].mean()) for k,p in
                                   (('flat',flat),('poisson',poisson),('calibrated',adjusted))},
                    brier={k:brier(actual,p[mask]) for k,p in
                           (('flat',flat),('poisson',poisson),('calibrated',adjusted))})
    return dict(training_season=train_year, evaluation_season=test_year,
                train_rows=len(rushing[0]), calibration_rows=len(rushing[1]),
                calibration_multi_td_games=int(calibration_events.sum()),
                dispersion=dispersion, rush=rush_settings, receiving=receive_settings,
                evaluation=grade(np.ones(len(test_actual), dtype=bool)),
                by_forecast_td_count={'below_half':grade(test_mu.lt(.5).to_numpy()),
                                      'half_or_more':grade(test_mu.ge(.5).to_numpy())},
                by_week={int(w):grade(rushing[2].week.eq(w).to_numpy()) for w in sorted(rushing[2].week.unique())})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('older', 'recent', 'output'):
        parser.add_argument('--' + key, type=Path, required=True)
    args = parser.parse_args()
    results = []
    for folder, train, test in ((args.older,2023,2024), (args.recent,2025,2026)):
        rows, coverage, hashes = build(folder, minimum=0, limits={y:LIMIT.get(y,18) for y in (train, test)})
        results.append(dict(source_sha256=hashes, source_coverage=coverage, **replay(rows, train_year=train, test_year=test)))
    args.output.write_text(json.dumps(dict(research_only=True, results=results), indent=2, allow_nan=False) + '\n')


if __name__ == '__main__':
    main()
