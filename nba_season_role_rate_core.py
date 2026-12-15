"""Research-only recent production component mixture at unchanged playing time."""
from math import isfinite
from nba_season_component_core import predict,WEIGHTS
STRENGTH=dict(zip(WEIGHTS,(30,60,30,240,30,120)))
GRID=(0,.25,.5,.75,1)

def mix(six,two,w):
    if set(six)!=set(two) or not isfinite(w) or not 0<=w<=1:
        raise ValueError('Invalid mix')
    return {k:(1-w)*six[k]+w*two[k] for k in six}

def regime(shift):
    if not isfinite(shift):raise ValueError('Invalid minutes shift')
    return 'shift' if abs(shift)>=4 else 'steady'

def variants(row,reference):
    """Identical projected minutes and fixed prior across both windows."""
    a=predict(row,reference,STRENGTH,factorized=True,shot_weight=30,conversion_weight=120)
    b=predict(dict(row,prior=row['recent']),reference,STRENGTH,factorized=True,shot_weight=30,conversion_weight=120)
    return a,b
