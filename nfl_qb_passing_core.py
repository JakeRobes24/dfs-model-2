"""Research-only coherent quarterback passing component forecast."""
import math

def coherent(attempts, a, c, y, pool_c, pool_yc, kc, ky):
    """Projected completions and passing yards from earlier-only counts/rates."""
    vals=(attempts,a,c,y,pool_c,pool_yc,kc,ky)
    if not all(math.isfinite(float(x)) for x in vals) or min(attempts,a,c,kc,ky)<0 or c>a or not 0<=pool_c<=1 or a+kc<=0 or c+ky<=0:
        raise ValueError('Invalid passing inputs')
    return attempts*(c+kc*pool_c)/(a+kc),attempts*(c+kc*pool_c)/(a+kc)*(y+ky*pool_yc)/(c+ky)

def direct(attempts,a,y,pool_ya,k):
    """Simple pooled yards-per-attempt comparator."""
    if not all(math.isfinite(float(x)) for x in (attempts,a,y,pool_ya,k)) or min(attempts,a,k)<0 or a+k<=0:
        raise ValueError('Invalid passing inputs')
    return attempts*(y+k*pool_ya)/(a+k)
