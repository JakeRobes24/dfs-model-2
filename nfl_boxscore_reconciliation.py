"""Historical NFL box-score reconstruction; never a live projection adjustment."""
from decimal import Decimal

FIELDS = ('pass_yards','pass_td','interceptions','rush_yards','rush_td',
          'receptions','rec_yards','rec_td','lost_fumbles','two_point',
          'return_td','offensive_fumble_td')

def offensive_fd(stats):
    """Score complete, integer-valued final offensive stats, with yardage bonuses.

    Caller must independently verify roster identity, finality, and completeness.
    Missing fields are errors; a nonparticipant is not an offensive box score.
    """
    if any(type(stats.get(k)) is not int for k in FIELDS):
        raise ValueError('Complete integer scoring components required')
    if any(stats[k] < 0 for k in FIELDS if not k.endswith('_yards')):
        raise ValueError('Negative counting statistic')
    p,r,c = (stats[k] for k in ('pass_yards','rush_yards','rec_yards'))
    # Integer hundredths avoid float precision errors at bonus boundaries.
    cents = 4*p+10*r+10*c+400*stats['pass_td']-100*stats['interceptions']
    cents += 600*sum(stats[k] for k in ('rush_td','rec_td','return_td','offensive_fumble_td'))
    cents += 50*stats['receptions']-200*stats['lost_fumbles']+200*stats['two_point']
    cents += 300*(int(p>=300)+int(r>=100)+int(c>=100))
    return Decimal(cents)/100


def compare_outcome(*, stats, screenshot_fd=None, prior_estimate=None):
    """Keep operator observations authoritative; retain alternate score and conflicts.

    An approximate historical estimate is not certified just because it agrees.
    """
    calculated = offensive_fd(stats)
    screenshot = None if screenshot_fd is None else Decimal(str(screenshot_fd))
    prior = None if prior_estimate is None else Decimal(str(prior_estimate))
    conflict = screenshot is not None and screenshot != calculated
    return {'box_fd': str(calculated), 'screenshot_fd': None if screenshot is None else str(screenshot),
            'prior_estimate': None if prior is None else str(prior),
            'delta_vs_prior': None if prior is None else str(calculated-prior),
            'conflict': conflict,
            'review_fd': None if conflict else str(screenshot if screenshot is not None else calculated),
            'provenance': 'conflict' if conflict else ('operator_observed' if screenshot is not None else 'complete_box_reconstruction')}
