"""Known source and upstream identities. This module grants no data or forecast access."""
import re
from urllib.parse import urlsplit


_DOMAINS = {
    'dailyfantasyfuel.com': 'daily-fantasy-fuel', 'fanduel.com': 'daily', 'numberfire.com': 'daily',
    '4for4.com': '4for4', 'propsims.com': 'propsims', 'rotogrinders.com': 'rotogrinders',
    'rotowire.com': 'rotowire', 'lineupexperts.com': 'lineupexperts', 'nbahouse.net': 'nba-house',
    'fantasypoints.com': 'fantasypoints', 'fantasypointsdata.com': 'fantasypoints',
    'rotoql.com': 'rotoql-stat-api', 'stat-api.com': 'rotoql-stat-api',
    'dailyfantasy.tips': 'dailyfantasy-tips', 'fantasysportsedge.com': 'fantasysportsedge',
    'dfs.studio': 'dfs-studio', 'footballguys.com': 'footballguys',
    # FF Wrapped's published comparison forecasts use Sleeper's feed.
    'ffwrapped.com': 'sleeper', 'sleeper.com': 'sleeper', 'sleeper.app': 'sleeper',
}

_LABELS = {
    'daily': 'daily', 'dailycsv': 'daily', 'dailybaseline': 'daily', 'dailyexport': 'daily',
    'dailyprojection': 'daily', 'dailyprojections': 'daily', 'numberfire': 'daily',
    'fanduelresearchnumberfire': 'daily', 'ffwrapped': 'sleeper',
    'fanduel': 'daily', 'fanduelresearch': 'daily', 'dailyfantasyfuel': 'daily-fantasy-fuel',
    'dff': 'daily-fantasy-fuel', 'fantasypointsdata': 'fantasypoints',
    'fantasypointsdatasuite': 'fantasypoints', 'rotoql': 'rotoql-stat-api', 'statapi': 'rotoql-stat-api',
    'johnpaulsen4for4': '4for4', 'nflverse': 'nflverse', 'nflversedata': 'nflverse',
    'ftnvianflverse': 'ftn', 'nflnextgenstats': 'nfl-next-gen-stats',
}
_LABELS.update({re.sub('[^a-z0-9]', '', name): name for name in _DOMAINS.values()})
_LABELS.update({re.sub('[^a-z0-9]', '', domain): name for domain, name in _DOMAINS.items()})
_SUFFIXES = ('publicprojections', 'projectionmodel', 'projections', 'projection', 'internal',
             'derivative', 'derived', 'feed', 'model')


def _key(value):
    return re.sub('[^a-z0-9]', '', value.casefold())


def provider_family(value):
    """Resolve reviewed brands and exact domains without guessing unknown suppliers."""
    if not isinstance(value, str):
        return None
    label = value.strip().casefold()
    if '://' in label:
        try:
            address = urlsplit(label)
            if address.scheme != 'https' or address.username or address.password or address.port not in (None, 443):
                return None
            label = address.hostname or ''
        except ValueError:
            return None
    host = label.removeprefix('www.')
    for domain, family in _DOMAINS.items():
        if host == domain or host.endswith('.' + domain):
            return family
    return _LABELS.get(_key(label)) if '.' not in label else None


def upstream_key(value):
    """Keep unknown upstream declarations distinct. Collapse known aliases and descriptions."""
    if not isinstance(value, str):
        return ''
    known = provider_family(value)
    if known:
        return known
    key = _key(value)
    for suffix in _SUFFIXES:
        if key.endswith(suffix) and key.removesuffix(suffix) in _LABELS:
            return _LABELS[key.removesuffix(suffix)]
    return key


def forecast_lineage_keys(record, family=None):
    """Identify an observation's provider, declared upstream feeds and original bytes."""
    family = family or record.get('family') or record.get('independent_group')
    names = [family, provider_family(record.get('source'))]
    for section in (record, record.get('review'), record.get('registered_review')):
        if not isinstance(section, dict):
            continue
        declared = section.get('projection_lineages') or section.get('reviewed_projection_lineages')
        if isinstance(declared, str):
            declared = declared.split('|')
        if isinstance(declared, (list, tuple)):
            names.extend(declared)
    keys = {('feed', name) for name in map(upstream_key, names) if name not in {'', 'unknown', 'unverified'}}
    capture = record.get('numerical_capture')
    hashes = (record.get('capture_sha256'), record.get('raw_sha256'),
              capture.get('sha256') if isinstance(capture, dict) else None)
    keys.update(('capture', digest.lower()) for digest in hashes
                if isinstance(digest, str) and re.fullmatch('[a-fA-F0-9]{64}', digest))
    return keys


def deduplicate_forecasts(records, *, signature):
    """Count each connected forecast lineage once, holding contradictory copies."""
    clusters = []
    for record in records:
        keys = forecast_lineage_keys(record)
        if ('feed', 'daily') in keys:
            continue
        same = [group for group in clusters if keys & group[0]]
        rows = [item for group in same for item in group[1]] + [record]
        for group in same:
            keys.update(group[0])
            clusters.remove(group)
        clusters.append((keys, rows))
    unique, conflict = [], False
    for _, rows in clusters:
        if len({signature(row) for row in rows}) == 1:
            unique.append(rows[0])
        else:
            conflict = True
    return unique, conflict
