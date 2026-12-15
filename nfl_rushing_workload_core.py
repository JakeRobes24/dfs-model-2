"""Research-only rushing efficiency, conditioned on a supplied carry forecast."""
import math

def workload_band(carries):
    if not math.isfinite(carries) or carries<0:
        raise ValueError('Invalid carry forecast')
    return 0 if carries<5 else 1 if carries<12 else 2

def rushing_yards(carries, prior_carries, prior_yards, reference, strength, conditioned=False):
    """Shrink personal yards per carry toward a previously frozen reference."""
    if not all(math.isfinite(v) for v in (carries,prior_carries,prior_yards,strength)) or min(carries,prior_carries,strength)<0 or prior_carries+strength<=0:
        raise ValueError('Invalid rushing inputs')
    b=workload_band(carries)
    pool=reference.get(str(b),reference['all']) if conditioned else reference['all']
    n,y=pool['carries'],pool['yards']
    if not all(math.isfinite(v) for v in (n,y)) or n<=0:
        raise ValueError('Invalid reference')
    return carries*(prior_yards+strength*y/n)/(prior_carries+strength)
