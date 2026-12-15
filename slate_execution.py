"""Verified recoverable evidence for the active slate workflow."""
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
import sqlite3
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile, ZipInfo

CONFIG_BYTES = Path(__file__).with_name('slate_execution_policy.json').read_bytes()
POLICY = json.loads(CONFIG_BYTES)
STAGES = {
    'import': (),
    'reconciliation': ('import',),
    'eligibility': ('reconciliation',),
    'independent_research': ('eligibility',),
    'historical_research': ('eligibility',),
    'roles_and_allocation': ('eligibility',),
    'projection_review': ('eligibility',),
    'game_environment': ('eligibility',),
    'simulation': ('projection_review',),
    'ownership': ('eligibility',),
    'optimization': ('projection_review',),
    'challengers': ('optimization',),
    'portfolio': ('optimization', 'simulation'),
    'final_availability': ('eligibility',),
    'lock_and_swaps': ('eligibility',),
    'preservation': ('import',),
}
FINAL_GATES = tuple(name for name in STAGES if name not in {'ownership', 'preservation'})
STATUSES = {'passed', 'partial', 'unavailable', 'blocked'}
LIMIT = 48 * 1024 * 1024
ARTIFACT = re.compile(r'[a-z][a-z0-9_.-]{0,95}')


def _digest(raw):
    return sha256(raw).hexdigest()


def _json(value):
    return (json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False) + '\n').encode()


def _stamp(value):
    if not isinstance(value, str):
        raise ValueError('Evidence needs a timezone-aware timestamp.')
    stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if stamp.tzinfo is None:
        raise ValueError('Evidence needs a timezone-aware timestamp.')
    return stamp.astimezone(timezone.utc)


def new_execution(sport, slate_date, contest_id, contest, daily, *, names, observed_at, model_version,
                  daily_omitted=False):
    if sport not in {'NBA', 'NFL'} or type(slate_date) is not date or not re.fullmatch(r'\d{1,12}', str(contest_id)):
        raise ValueError('Exact sport, slate date and contest ID required.')
    if (type(daily_omitted) is not bool or (daily_omitted and sport != 'NBA') or len(names) != 2
            or (daily_omitted and names[1] is not None)
            or any(not isinstance(n, str) or Path(n).name != n or not n
                   for n in (names[:1] if daily_omitted else names))):
        raise ValueError('Exact original filenames required.')
    if (not isinstance(contest, bytes) or not 0 < len(contest) <= 8*1024*1024
            or not isinstance(daily, bytes) or (daily != b'' if daily_omitted else not 0 < len(daily) <= 8*1024*1024)):
        raise ValueError('Two original CSVs of up to 8 MiB each are required.')
    model_version = model_version if re.fullmatch(r'[0-9a-f]{40}', model_version or '') else None
    manifest = dict(version=1, sport=sport, slate_date=slate_date.isoformat(), contest_id=str(contest_id),
                    model_version=model_version, original_names=list(names), stages={})
    if daily_omitted:
        manifest['daily_omitted'] = True
    files = {'contest.csv': contest, 'daily.csv': daily, 'execution_policy.json': CONFIG_BYTES}
    return record((manifest, files), 'import', 'passed', observed_at=observed_at,
                  evidence=files, detail=('Original contest bytes, explicit DAILY omission and the execution policy captured.'
                                          if daily_omitted else 'Original upload bytes and the execution policy captured.'))


def record(execution, stage, status, *, observed_at, evidence=None, detail):
    manifest, files = execution
    if stage not in STAGES or status not in STATUSES or not isinstance(detail, str) or not detail.strip():
        raise ValueError('Known stage, status, and evidence explanation required.')
    evidence = evidence or {}
    permitted_empty = {'daily.csv'} if stage == 'import' and manifest.get('daily_omitted') is True else set()
    if any(n == 'manifest.json' or not ARTIFACT.fullmatch(n) or not isinstance(data, bytes)
           or (not data and n not in permitted_empty)
           for n,data in evidence.items()):
        raise ValueError('Invalid checkpoint evidence.')
    if status == 'passed' and (not evidence or any(manifest['stages'].get(p, {}).get('status') != 'passed'
                                                  for p in STAGES[stage])):
        raise ValueError('Passed stages require evidence and passed prerequisites.')
    latest = dict(status=status, observed_at=_stamp(observed_at).isoformat(), detail=detail,
                  evidence={name:_digest(raw) for name,raw in evidence.items()})
    stages = dict(manifest['stages'])
    old = stages.get(stage, {})
    if old and {k:v for k,v in old.items() if k!='observed_at'} == {k:v for k,v in latest.items() if k!='observed_at'}:
        return execution
    if old and _stamp(latest['observed_at']) < _stamp(old['observed_at']):
        raise ValueError('Older evidence cannot replace the current stage.')
    changed = {stage}
    for name, parents in STAGES.items():
        if changed.intersection(parents):
            changed.add(name)
    for name in changed:
        stages.pop(name, None)
    stages[stage] = latest
    retained = {name for row in stages.values() for name in row['evidence']}
    updated = {k:v for k,v in {**files, **evidence}.items() if k in retained}
    if any(_digest(updated[k]) != v for row in stages.values() for k,v in row['evidence'].items()):
        raise ValueError('A stage cannot overwrite another stage’s evidence.')
    return {**manifest, 'stages': stages}, updated


def stage_report(execution):
    manifest, _ = execution
    return [dict(stage=k, status=manifest['stages'].get(k, {}).get('status', 'pending'),
                 explanation=manifest['stages'].get(k, {}).get('detail', 'No execution evidence saved.'))
            for k in STAGES]


def entry_blockers(execution):
    manifest, _ = execution
    blockers = [k for k in FINAL_GATES if manifest['stages'].get(k, {}).get('status') != 'passed']
    if not manifest['model_version']:
        blockers.append('exact_model_revision')
    return blockers


def deadlines(first_lock):
    lock = _stamp(first_lock)
    return {stage:(lock-timedelta(minutes=minutes)).isoformat()
            for stage, minutes in POLICY['minutes_before_first_lock'].items()}


def pack(execution):
    manifest, artifacts = execution
    if sum(map(len, artifacts.values())) > LIMIT:
        raise ValueError('Slate checkpoint exceeds the permitted size.')
    output = BytesIO()
    with ZipFile(output, 'w', ZIP_DEFLATED) as zipped:
        for name, raw in [('manifest.json', _json(manifest)), *sorted(artifacts.items())]:
            member = ZipInfo(name)
            member.compress_type = ZIP_DEFLATED
            zipped.writestr(member, raw)
    return output.getvalue()


def unpack(raw):
    if not isinstance(raw, bytes) or len(raw) > LIMIT:
        raise ValueError('Slate checkpoint exceeds the permitted size.')
    try:
        with ZipFile(BytesIO(raw)) as zipped:
            info = zipped.infolist()
            names = [x.filename for x in info]
            if (len(names) != len(set(names)) or not all(ARTIFACT.fullmatch(n) for n in names)
                    or sum(x.file_size for x in info) > LIMIT or 'manifest.json' not in names):
                raise ValueError('Invalid checkpoint members.')
            files = {name:zipped.read(name) for name in names}
        manifest = json.loads(files.pop('manifest.json'))
        if (manifest['version'] != 1 or manifest['sport'] not in {'NBA','NFL'}
                or not re.fullmatch(r'\d{1,12}', manifest['contest_id'])
                or (manifest['model_version'] is not None
                    and not re.fullmatch(r'[0-9a-f]{40}',manifest['model_version']))):
            raise ValueError('Invalid checkpoint scope.')
        date.fromisoformat(manifest['slate_date'])
        names = manifest['original_names']
        daily_omitted = manifest.get('daily_omitted', False)
        if (type(daily_omitted) is not bool or len(names) != 2
                or (daily_omitted and (manifest['sport'] != 'NBA' or names[1] is not None))
                or daily_omitted != (files['daily.csv'] == b'')
                or any(Path(n).name != n or not n for n in (names[:1] if daily_omitted else names))):
            raise ValueError('Invalid original filenames.')
        stages = manifest['stages']
        if (stages['import']['status'] != 'passed' or not
                {'contest.csv','daily.csv','execution_policy.json'} <= stages['import']['evidence'].keys()):
            raise ValueError('Missing original input or policy evidence.')
        all_evidence = set()
        for k, row in stages.items():
            parents = STAGES[k]
            _stamp(row['observed_at'])
            if (row['status'] not in STATUSES or not row['detail'].strip() or
                    (row['status'] == 'passed' and (not row['evidence'] or
                     any(stages[p]['status'] != 'passed' for p in parents)))):
                raise ValueError('Invalid saved stage status.')
            for n, digest in row['evidence'].items():
                if _digest(files[n]) != digest:
                    raise ValueError('Saved evidence fingerprint mismatch.')
                all_evidence.add(n)
        if set(files) != all_evidence:
            raise ValueError('Checkpoint contains unreferenced evidence.')
        return manifest, files
    except (BadZipFile, RuntimeError, TypeError, KeyError, AttributeError, UnicodeError) as exc:
        raise ValueError('Unreadable or incomplete slate checkpoint.') from exc


def checkpoint_key(execution):
    manifest, _ = execution
    return f"{manifest['sport']}/{manifest['slate_date']}/{manifest['contest_id']}"


def same_execution_inputs(left, right):
    """Candidate reuse requires identical original uploads, policy and known model."""
    if left is None or right is None:
        return False
    lm, lf = left
    rm, rf = right
    version = lm.get('model_version')
    return bool(version and version == rm.get('model_version')
                and checkpoint_key(left) == checkpoint_key(right)
                and all(lf.get(name) is not None and lf.get(name) == rf.get(name)
                        for name in ('contest.csv', 'daily.csv', 'execution_policy.json')))


def has_proven_candidates(execution):
    manifest, files = execution
    if not {'nba_candidates.csv', 'nfl_alternatives.json'}.intersection(files):
        return False
    settings = json.loads(files.get('nba_solver_settings.json', b'{}'))
    return (manifest['stages'].get('optimization', {}).get('status') == 'passed'
            or isinstance(settings, dict) and settings.get('solver_proven') is True)


def _connect(directory):
    root = Path(directory).expanduser().resolve(strict=True)
    path = root / 'active-slates.sqlite'
    if path.is_symlink():
        raise ValueError('Active slate database cannot be a symlink.')
    path.touch(mode=0o600, exist_ok=True)
    db = sqlite3.connect(path, timeout=5)
    db.execute('CREATE TABLE IF NOT EXISTS active_slates (scope TEXT PRIMARY KEY, revision TEXT NOT NULL, packet BLOB NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS candidate_checkpoints (scope TEXT PRIMARY KEY, revision TEXT NOT NULL, packet BLOB NOT NULL)')
    return db


def save_execution(directory, execution, *, expected_revision):
    """Atomically replace one slate on an exact revision; concurrent tabs cannot clobber it."""
    from contextlib import closing

    scope = checkpoint_key(execution)
    raw = pack(execution)
    revision = _digest(raw)
    with closing(_connect(directory)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        old = db.execute('SELECT revision FROM active_slates WHERE scope=?', (scope,)).fetchone()
        if (old[0] if old else None) != expected_revision:
            raise ValueError('A newer checkpoint already exists. Recover it before replacing it.')
        db.execute('INSERT OR REPLACE INTO active_slates VALUES (?, ?, ?)', (scope,revision,raw))
        prior = db.execute('SELECT revision,packet FROM candidate_checkpoints WHERE scope=?', (scope,)).fetchone()
        if prior is not None:
            if _digest(prior[1]) != prior[0]:
                raise ValueError('Stored candidate checkpoint fingerprint mismatch.')
            if not same_execution_inputs(execution, unpack(prior[1])):
                db.execute('DELETE FROM candidate_checkpoints WHERE scope=?', (scope,))
        if has_proven_candidates(execution):
            db.execute('INSERT OR REPLACE INTO candidate_checkpoints VALUES (?, ?, ?)', (scope,revision,raw))
    return revision


def load_execution(directory, scope, *, candidate_fallback=False):
    from contextlib import closing

    with closing(_connect(directory)) as db:
        table = 'candidate_checkpoints' if candidate_fallback else 'active_slates'
        row = db.execute(f'SELECT revision,packet FROM {table} WHERE scope=?', (scope,)).fetchone()
    if row is None:
        return None
    if _digest(row[1]) != row[0]:
        raise ValueError('Stored checkpoint fingerprint mismatch.')
    execution = unpack(row[1])
    if checkpoint_key(execution) != scope:
        raise ValueError('Stored checkpoint scope mismatch.')
    return row[0], execution


def checkpoint_scopes(directory, sport):
    from contextlib import closing

    with closing(_connect(directory)) as db:
        rows = db.execute('SELECT scope FROM active_slates WHERE scope LIKE ? ORDER BY scope DESC', (sport+'/%',)).fetchall()
    return [row[0] for row in rows]
