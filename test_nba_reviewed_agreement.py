"""Synthetic source captures exercise the actual scorer, optimizer and replay."""
from base64 import b64encode
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd
import pytest

from model import optimize
from nba_reviewed_agreement import ARTIFACT, review_scope
from nba_scoring_inputs import (agreement_review_widget_key, agreement_widget_key, capture_scoring_inputs,
                                replay_scoring_inputs)
from nba_simulation import simulate_reviewed_candidates
from slate_import import reconcile_exports
from slate_research import DFF, ET, LINEUPEXPERTS_TODAY, NBA_HOUSE, RW_MINUTES, historical_context, score_slate
from test_nba_csv_pipeline_integration import synthetic_exports


NOW = datetime(2026, 11, 24, 17, tzinfo=ET)
TIP = NOW + timedelta(hours=2)


@pytest.fixture
def slate_inputs():
    contest, daily = synthetic_exports()
    pool, _, _ = reconcile_exports(contest, daily)
    player = pool.iloc[0]
    schedule = [dict(awayTeam={'teamTricode': 'ATL'}, homeTeam={'teamTricode': 'BOS'},
                     gameStatus=1, gameTimeUtc=TIP.isoformat())]
    history = historical_context(pool, pd.DataFrame(), [], NOW.date())
    return contest, daily, pool, player, schedule, history


def workload_body(provider, player, value):
    if provider == 'NBA House':
        return f'''<div class="minutes-page"><h1>Tuesday 24 November 2026</h1>
        <article class="mins-card" id="atl-at-bos"><header><time datetime="{TIP.isoformat()}"></time></header>
        <section class="mins-team" data-mins-side="away"><table class="mins-table"><tbody><tr>
        <td class="nm-t">{player.fanduel_name}</td><td class="mproj"><b>{value}</b></td>
        </tr></tbody></table></section></article></div>'''.encode()
    return f'''<main data-gamedate="2026-11-24"><div class="proj-min-box">
    <div class="lineup__team"><img alt="ATL"></div><div>
    <div class="lineups-viz__title">Starters</div><div><div class="lineups-viz__player">
    <div class="lineups-viz__player-name"><a>{player.fanduel_name}</a></div>
    <span data-proj="{value}"></span></div></div></div></div></main>'''.encode()


def capture(raw, url, stamp):
    return dict(url=url, retrieved_at=stamp.isoformat(), slate_date=NOW.date().isoformat(),
                sha256=sha256(raw).hexdigest(), payload_b64=b64encode(raw).decode())


def reviewed_row(player, provider, family, source, value, capture, *, metric='minutes', published=None,
                 method='bounded_agreement'):
    statistic = {'minutes': 'expected_minutes', 'points': 'expected_fd_points'}[metric]
    row = dict(provider=provider, source=source, value=value, metric=metric, platform='FanDuel',
               player=player.fanduel_name, fanduel_id=player.fanduel_id, game=player.game, team=player.team,
               salary=int(player.salary), slate_date=NOW.date().isoformat(), numerical_capture=capture,
               projection_basis='unconditional', conditional_on_playing=False,
               forecast_statistic=statistic, published_at=published)
    row['review'] = dict(decision='verified_current_slate_metric', provider=provider, metric=metric,
                         fanduel_id=player.fanduel_id, value=value, capture_sha256=capture['sha256'],
                         independent_family=family, reviewed_at=NOW.isoformat(), reason='Synthetic control',
                         basis_evidence='Documented unconditional expectation in this control',
                         lineage_evidence='Separate independent forecast in this control',
                         cache_and_update_evidence='Changed exact value in distinct captured bodies',
                         role_and_availability_evidence='Established unchanged rotation in this control',
                         permitted_access_evidence='Synthetic public response control',
                         agreement_decision=method)
    return row


def workload_packet(slate_inputs, house=33, wire=34, *, method='bounded_agreement'):
    contest, daily, _, player, _, _ = slate_inputs
    scope = review_scope(contest, daily, NOW.date())
    events, rows = [], []
    for provider, family, url, value in (('NBA House', 'nba-house', f'{NBA_HOUSE}/{NOW.date()}', house),
                                         ('RotoWire', 'rotowire', RW_MINUTES, wire)):
        before = capture(workload_body(provider, player, value-4), url, NOW-timedelta(minutes=25))
        after = capture(workload_body(provider, player, value), url, NOW-timedelta(minutes=5))
        events.extend(dict(provider=provider, capture=event, rows=[]) for event in (before, after))
        rows.append(reviewed_row(player, provider, family, url, value, after, method=method))
    return dict(scope, rows=rows, snapshot_history=events)


def score(inputs, packet=None, notes=(), agreement=True):
    _, _, pool, _, schedule, history = inputs
    result, _ = score_slate(pool, history, list(notes), [], NOW,
                            numerical_policy='agreement' if agreement else 'strict',
                            agreement_review=packet, agreement_schedule=schedule)
    return result


def test_opt_in_raw_clockless_observations_reach_receipt_optimizer_and_simulation(slate_inputs):
    contest, daily, _, player, schedule, history = slate_inputs
    strict, previous = score(slate_inputs, agreement=False), score(slate_inputs)
    pd.testing.assert_series_equal(previous.adjusted_fd_points, strict.adjusted_fd_points)
    packet = workload_packet(slate_inputs)
    updated = score(slate_inputs, packet)
    row = updated.iloc[0]
    expected_minutes = .6 * player.projected_minutes + .4 * 33.5
    expected_fd = (player.projected_fd_points / player.projected_minutes) * expected_minutes
    assert row.agreement_channel == 'minutes'
    assert row.agreement_weight == .4
    assert row.adjusted_minutes == pytest.approx(expected_minutes)
    assert row.adjusted_fd_points == pytest.approx(expected_fd)
    pd.testing.assert_series_equal(updated.projected_fd_points, strict.projected_fd_points)
    audit = json.loads(row.agreement_evidence_json)
    assert {entry['family'] for entry in audit['observations']['minutes']} == {'nba-house', 'rotowire'}
    for entry in audit['observations']['minutes']:
        assert entry['published_at'] is None
        assert entry['freshness_lower_bound'] < entry['retrieved_at']
        assert entry['observed_freshness']['before_sha256'] != entry['capture_sha256']
    raw = capture_scoring_inputs(contest, daily, NOW.date(), NOW, history, [], [],
                                 numerical_policy='agreement', agreement_review=packet, agreement_schedule=schedule)
    replay, _ = replay_scoring_inputs(raw, contest, daily, NOW.date())
    assert replay.agreement_evidence_json.tolist() == updated.agreement_evidence_json.tolist()
    assert replay.adjusted_fd_points.tolist() == pytest.approx(updated.adjusted_fd_points.tolist())
    candidates = optimize(replay, number=4, max_overlap=7)
    chosen = candidates.loc[candidates.fanduel_id.eq(player.fanduel_id)]
    assert len(candidates) == 36 and len(chosen) >= 1
    assert chosen.adjusted_fd_points.eq(round(expected_fd, 2)).all()
    outcomes = pd.DataFrame(dict(slate_date='2026-11-22', fanduel_id=[f'old-{i}' for i in range(24)],
                                 eligible=True, daily_minutes=30, daily_points=30, actual_minutes=30,
                                 actual_points=30, verified_outcome='played', nba_source='NBA official box',
                                 replay_before_full_slate_tip=True,
                                 replay_captured_at_utc='2026-11-22T18:00:00Z',
                                 replay_cutoff_utc='2026-11-22T23:00:00Z'))
    ranges, _, count = simulate_reviewed_candidates(outcomes, replay, candidates, NOW.date(), draws=32)
    assert count == 24 and len(ranges) == 4
    assert ranges.fd_p50.tolist() == pytest.approx(ranges.reviewed_fd.tolist())
    unrounded = candidates.assign(fd=candidates.fanduel_id.map(replay.set_index('fanduel_id').adjusted_fd_points))
    assert ranges.reviewed_fd.tolist() == pytest.approx(unrounded.groupby('lineup').fd.sum().tolist())


@pytest.mark.parametrize(('wire', 'method', 'reason'), [
    (36, 'bounded_agreement', 'Reasonable agreement'),
    (37, 'bounded_agreement', 'Decent agreement requires documented reconciliation'),
    (37, 'native_minutes_median', 'documented native minutes review'),
    (38, 'native_minutes_median', 'requires deeper review'),
])
def test_review_bands_keep_experimental_weights_and_route_eligible_workload(slate_inputs, wire, method, reason):
    row = score(slate_inputs, workload_packet(slate_inputs, wire=wire, method=method)).iloc[0]
    assert reason in row.agreement_reason
    if wire == 37 and method == 'native_minutes_median':
        assert row.adjusted_minutes == 35
        assert row.agreement_channel == 'minutes'
        assert pd.isna(row.agreement_weight)
    elif wire == 36:
        assert row.agreement_weight == .20
    else:
        assert row.agreement_weight == 0


def test_dated_fta_preview_can_join_reviewed_minutes_when_its_original_matches(slate_inputs):
    from slate_research import FTA_NBA_PREVIEW

    _, _, pool, player, _, _ = slate_inputs
    packet = workload_packet(slate_inputs, wire=37, method='native_minutes_median')
    columns = ['n', 'team', 'opp', 'sal', 'proj', 'min', 'own', 'p85']
    raw = json.dumps(dict(date=NOW.date().isoformat(), preview=True, generated='Nov 24, 4:45 PM ET',
        cols=columns, slates=[dict(site='FanDuel', games=2, label='Main', rows=[
            [player.fanduel_name, 'ATL', 'BOS', int(player.salary), 54, 33, None, 65],
            [pool.iloc[2].fanduel_name, 'NYK', 'CHI', int(pool.iloc[2].salary), 48, 31, None, 59]])])).encode()
    fta = capture(raw, FTA_NBA_PREVIEW, NOW - timedelta(minutes=5))
    packet['rows'][0] = reviewed_row(player, 'Fantasy Team Advisors', 'fantasy-team-advisors', FTA_NBA_PREVIEW,
        33, fta, published=(NOW - timedelta(minutes=15)).isoformat(), method='native_minutes_median')
    selected = score(slate_inputs, packet).iloc[0]
    assert selected.agreement_channel == 'minutes' and selected.adjusted_minutes == 35
    packet['rows'][0]['value'] = packet['rows'][0]['review']['value'] = 33.5
    assert score(slate_inputs, packet).iloc[0].agreement_channel == ''


@pytest.mark.parametrize('control', ['reviewed', 'unreviewed', 'official_out', 'native_minutes', 'opposing_points'])
def test_reviewed_minutes_can_supersede_provisional_rotation_only(slate_inputs, control):
    contest, daily, pool, player, schedule, history = slate_inputs
    history = pd.DataFrame([dict(player=player.fanduel_name, season_mpg=None, last5_mpg=None,
                                 last10_mpg=None, history_games=3, recent_mpg=34.)])
    published = (NOW - timedelta(minutes=40)).isoformat()
    retrieval = (NOW - timedelta(minutes=35)).isoformat()
    point = dict(fanduel_id=player.fanduel_id, player=player.fanduel_name, team=player.team,
                 game=player.game, source=DFF, points=54, observed_at=published,
                 published_at=published, retrieved_at=retrieval, projection_basis='unconditional',
                 forecast_statistic='expected_fd_points')
    notes, agreement_points = [], []
    if control == 'official_out':
        notes.append(dict(fanduel_id=player.fanduel_id, source='NBA', official=True,
                          status='out', observed_at=published, retrieved_at=retrieval))
    if control == 'native_minutes':
        for source, family in [(NBA_HOUSE, 'nba-house'), (RW_MINUTES, 'rotowire')]:
            notes.append(dict(fanduel_id=player.fanduel_id, source=source, independent_group=family,
                              minutes=32, observed_at=published, retrieved_at=retrieval, official=False))
    if control == 'opposing_points':
        agreement_points = [dict(point, points=47), dict(point, source=LINEUPEXPERTS_TODAY, points=48)]
    method = 'bounded_agreement' if control == 'unreviewed' else 'native_minutes_median'
    packet = workload_packet(slate_inputs, wire=37, method=method)
    strict, _ = score_slate(pool, history, notes, [point], NOW, agreement_schedule=schedule)
    result, _ = score_slate(pool, history, notes, [point], NOW, numerical_policy='agreement',
                            agreement_review=packet, agreement_schedule=schedule,
                            agreement_points=agreement_points)
    original, adjusted = strict.iloc[0], result.iloc[0]
    if control == 'official_out':
        assert adjusted.prelock_status == 'out' and not adjusted.eligible
    elif control == 'native_minutes':
        assert original.minutes_method == adjusted.minutes_method == 'prelock_independent_consensus'
        assert original.adjusted_minutes == adjusted.adjusted_minutes == 32
    else:
        assert original.minutes_method == 'provisional_corroborated_rotation'
        assert original.adjusted_minutes == pytest.approx(30 + 4/3)
    if control != 'reviewed':
        assert adjusted.agreement_channel == ''
        assert adjusted.adjusted_fd_points == original.adjusted_fd_points
        if control == 'opposing_points':
            assert 'opposing adjustments' in adjusted.agreement_reason
        return
    assert adjusted.agreement_strict_fd_points == original.adjusted_fd_points
    assert adjusted.agreement_channel == 'minutes' and adjusted.adjusted_minutes == 35
    assert adjusted.projection_warning == ''
    expected = player.projected_fd_points * 35 / player.projected_minutes
    assert adjusted.adjusted_fd_points == pytest.approx(expected)
    votes = json.loads(adjusted.agreement_evidence_json)['lanes']['minutes'][0]['votes']
    assert {v['capture_sha256'] for v in votes} == {r['numerical_capture']['sha256'] for r in packet['rows']}
    candidates = optimize(result, number=2, max_overlap=7)
    selected = candidates.loc[candidates.fanduel_id.eq(player.fanduel_id)]
    assert len(selected) and selected.adjusted_fd_points.eq(round(expected, 2)).all()


@pytest.mark.parametrize('problem', ['unchanged', 'stale', 'future', 'duplicate', 'wrong_team', 'wrong_game',
                                    'median', 'p85', 'conditional', 'unreliable', 'raw_mismatch'])
def test_invalid_clockless_records_cannot_corroborate(slate_inputs, problem):
    packet = workload_packet(slate_inputs)
    wire = packet['rows'][1]
    if problem == 'unchanged':
        packet['snapshot_history'].pop(2)
    elif problem in {'stale', 'future'}:
        delta = timedelta(minutes=-75 if problem == 'stale' else 10)
        for event in packet['snapshot_history'][2:]:
            clock = event['capture']
            clock['retrieved_at'] = (pd.Timestamp(clock['retrieved_at']) + delta).isoformat()
    elif problem == 'duplicate':
        packet['rows'][1] = dict(packet['rows'][0])
    elif problem == 'wrong_team':
        wire['team'] = 'BOS'
    elif problem == 'wrong_game':
        wire['game'] = 'TOR@NYK'
    elif problem == 'median':
        wire['forecast_statistic'] = 'overall_median'
    elif problem == 'p85':
        wire['forecast_statistic'] = 'fd_p85'
    elif problem == 'conditional':
        wire['conditional_on_playing'] = True
    elif problem == 'unreliable':
        wire['reliable'] = False
    else:
        wire['value'] += 1
        wire['review']['value'] += 1
    target = score(slate_inputs, packet).iloc[0]
    assert target.agreement_weight == 0
    assert target.adjusted_fd_points == target.agreement_strict_fd_points


@pytest.mark.parametrize('clearance', [False, True])
def test_after_news_lock_missing_baseline_and_scope(slate_inputs, clearance):
    contest, daily, pool, player, schedule, history = slate_inputs
    packet = workload_packet(slate_inputs)
    team_change = dict(fanduel_id=pool.iloc[4].fanduel_id, source='Official synthetic fixture',
                       independent_group='nba', official=True, status='out', starter='', role='',
                       minutes=None, observed_at=(NOW-timedelta(minutes=15)).isoformat())
    news = [team_change]
    if clearance:
        news = [dict(team_change, observed_at=(NOW-timedelta(minutes=30)).isoformat()),
                dict(team_change, status='available')]
    stale = score(slate_inputs, packet, news).iloc[0]
    assert stale.agreement_weight == 0
    assert all(entry['reason'] == 'Predates reviewed player or team change'
               for entry in json.loads(stale.agreement_evidence_json)['observations']['minutes'])
    started = [dict(schedule[0], gameStatus=2, actualStartTimeUTC=(NOW-timedelta(minutes=1)).isoformat())]
    assert score((contest, daily, pool, player, started, history), packet).iloc[0].agreement_weight == 0
    changed_pool = pool.copy()
    changed_pool.loc[0, 'projected_fd_points'] = None
    missing = score((contest, daily, changed_pool, player, schedule, history), packet).iloc[0]
    assert missing.agreement_weight == 0 and missing.agreement_reason == 'No usable DAILY baseline'
    with pytest.raises(ValueError, match='original contest'):
        capture_scoring_inputs(contest, daily + b'\n', NOW.date(), NOW, history, [], [],
                               numerical_policy='agreement', agreement_review=packet, agreement_schedule=schedule)


def test_clockless_fd_points_use_exact_reparsed_stats_and_native_bounded_blend(slate_inputs):
    contest, daily, pool, player, schedule, history = slate_inputs
    provider, url = 'LineupExperts', LINEUPEXPERTS_TODAY

    def page(points):
        return f'''<title>NBA Projections for Today</title>Today (11/24)
        <table><thead><tr><th>Player</th><th>Game Details</th>
        <th>PTS</th><th>RB</th><th>AST</th><th>STL</th><th>BLK</th><th>TO</th></tr></thead>
        <tbody><tr><td class="projectionsPlayerCell"><span class="hideForMobile">{player.fanduel_name}</span>
        <small>(ATL)</small></td><td><ul><li>@ BOS</li></ul></td><td>{points}</td><td>0</td><td>0</td>
        <td>0</td><td>0</td><td>0</td></tr></tbody></table>'''.encode()

    before = capture(page(51), url, NOW-timedelta(minutes=20))
    after = capture(page(54), url, NOW-timedelta(minutes=5))
    row = reviewed_row(player, provider, 'lineupexperts', url, 54, after, metric='points')
    packet = dict(review_scope(contest, daily, NOW.date()), rows=[row], snapshot_history=[
        dict(provider=provider, capture=event, rows=[]) for event in (before, after)])
    published = (NOW-timedelta(minutes=6)).isoformat()
    dated = dict(fanduel_id=player.fanduel_id, player=player.fanduel_name, team=player.team, game=player.game,
                 source=DFF, points=55, projection_basis='unconditional', forecast_statistic='mean',
                 published_at=published, retrieved_at=NOW.isoformat())
    native, _ = score_slate(pool, history, [], [], NOW, numerical_policy='agreement', agreement_points=[dated],
                            agreement_review=packet, agreement_schedule=schedule)
    baseline = native.iloc[0]
    assert baseline.agreement_channel == 'points' and baseline.agreement_weight == .40
    assert baseline.adjusted_fd_points == pytest.approx(.60 * 50 + .40 * 54.5)
    votes = json.loads(baseline.agreement_evidence_json)['lanes']['points'][0]['votes']
    assert next(vote for vote in votes if vote['source'] == url)['published_at'] is None
    assert next(vote for vote in votes if vote['source'] == DFF)['published_at'] is not None


def test_website_opt_in_reaches_candidates_and_recovered_checkpoint(slate_inputs, monkeypatch):
    from streamlit.testing.v1 import AppTest
    from slate_execution import pack

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)

    contest, daily, pool, player, schedule, _ = slate_inputs
    schedule = [dict(awayTeam={'teamTricode': away}, homeTeam={'teamTricode': home}, gameStatus=1,
                     gameTimeUtc=TIP.isoformat())
                for away, home in (game.split('@') for game in pool.game.unique())]
    monkeypatch.setattr('site_ui.datetime', Clock)
    monkeypatch.setattr('site_ui.public_research', lambda *_: ([], [], []))
    monkeypatch.setattr('site_ui.public_rotations', lambda *_: ([], 'Fixture rotations'))
    monkeypatch.setattr('site_ui.extended_rotations', lambda *_: ([], 'Fixture extended rotations'))
    monkeypatch.setattr('slate_research.get_reference_research', lambda *_: ({}, {}))
    monkeypatch.setattr('site_ui.public_slate_schedule', lambda _: schedule)
    monkeypatch.setattr('slate_execution_ui._model_revision', lambda: 'a' * 40)
    path = str(Path(__file__).with_name('app_staging.py'))
    first = AppTest.from_file(path, default_timeout=12).run()
    first.file_uploader(key='slate_contest').upload('2026-11-24-contest.csv', contest, 'text/csv')
    first.file_uploader(key='slate_daily').upload('daily.csv', daily, 'text/csv').run()
    experiment = agreement_widget_key(NOW.date(), contest, daily)
    review = agreement_review_widget_key(NOW.date(), contest, daily)
    assert not first.exception and not first.checkbox(key=experiment).value
    assert review not in {widget.key for widget in first.file_uploader}
    first.checkbox(key=experiment).check().run()
    raw = json.dumps(workload_packet(slate_inputs)).encode()
    first.file_uploader(key=review).upload('review.json', raw, 'application/json').run()
    first.button(key='slate_optimize').click().run()
    assert not first.exception
    files = first.session_state['nba_execution'][1]
    assert files[ARTIFACT] == raw
    scores, _ = replay_scoring_inputs(files['nba_scoring_inputs.json'], contest, daily, NOW.date())
    expected = scores.loc[scores.fanduel_id.eq(player.fanduel_id), 'adjusted_fd_points'].item()
    assert expected == pytest.approx(52.333333333333336) and b'52.33' in files['nba_candidates.csv']

    checkpoint = pack(first.session_state['nba_execution'])
    fresh = AppTest.from_file(path, default_timeout=12).run()
    fresh.file_uploader(key='nba_checkpoint_upload').upload('checkpoint.zip', checkpoint, 'application/zip').run()
    fresh.button(key='nba_checkpoint_recover').click().run()
    fresh.button(key='nba_checkpoint_continue').click().run()
    assert not fresh.exception and fresh.checkbox(key=experiment).value
    files = fresh.session_state['nba_execution'][1]
    assert files[ARTIFACT] == raw and (files['contest.csv'], files['daily.csv']) == (contest, daily)
    recovered_scores, _ = replay_scoring_inputs(files['nba_scoring_inputs.json'], contest, daily, NOW.date())
    pd.testing.assert_series_equal(scores.adjusted_fd_points, recovered_scores.adjusted_fd_points)


def test_propsims_workload_uses_capture_clock_and_keeps_p50(slate_inputs):
    from nba_reference_intake import numerical_review_queue, reviewed_numerical_choices
    from nba_registered_provider import normalize_reviewed_rows
    from slate_research import PROPSIMS, _parse_propsims_board

    _, _, pool, player, _, _ = slate_inputs
    published = NOW - timedelta(minutes=7)
    raw = f'''<h1>NBA DFS Tuesday, November 24</h1>
    <div class="updstamp"><time datetime="{published.isoformat()}"></time></div>
    <table><tr><td class="player"><a>{player.fanduel_name}</a>
    <div class="msub">ATL · PG vs BOS</div></td>
    <td data-f="fd_p50" data-v="31"></td><td data-f="min_p50" data-v="28"></td></tr></table>'''.encode()
    meta = dict(capture(raw, PROPSIMS, NOW - timedelta(minutes=2)), published_at=published.isoformat(),
                projection_basis='unconditional', forecast_statistic='overall_median')
    (workload, points), _ = _parse_propsims_board(raw, NOW.date(), NOW)
    workload[0]['numerical_capture'] = meta
    choices = numerical_review_queue({}, points, {meta['sha256']: meta}, [], pool, NOW.date(), NOW, workload=workload)
    [(token, choice)] = choices.items()
    assert choice['metric'] == 'minutes' and choice['published_at'] == published.isoformat()
    decisions = [dict(review_id=token, decision='approve', reviewer='Control', reason='Exact metric',
                      basis_evidence='Original min_p50 header', lineage_evidence='Synthetic independent provider',
                      access_evidence='Synthetic public board', role_evidence='No role changes in the control')]
    reviewed = reviewed_numerical_choices(decisions, choices, {meta['sha256']: meta}, NOW.date(), NOW)
    notes, points, ceilings, audit = normalize_reviewed_rows(reviewed, pool, NOW.date(), NOW)
    assert notes[0]['minutes'] == 28 and notes[0]['forecast_statistic'] == 'overall_median'
    assert not points and not ceilings
    changed = dict(reviewed[0], value=35, review=dict(reviewed[0]['review'], value=35))
    assert normalize_reviewed_rows([changed], pool, NOW.date(), NOW)[0] == []
    forged_mean = dict(reviewed[0], forecast_statistic='expected_minutes')
    assert normalize_reviewed_rows([forged_mean], pool, NOW.date(), NOW)[0] == []


def test_rotogrinders_aggregate_requires_exact_open_scheduled_game(slate_inputs):
    from slate_research import ROTOGRINDERS, parse_rotogrinders_capture

    _, _, _, player, schedule, _ = slate_inputs
    published = NOW - timedelta(minutes=5)
    raw = f'''<p><b>FPTS Updated</b><span data-role="localtime" data-value="{published.isoformat()}"></span></p>
    <a data-field="schedule" data-value="12|13">{NOW.date().isoformat()} 7:00pm</a>
    <table><thead><tr><th>PLAYER</th><th>TEAM</th><th>OPP</th><th>MINUTES</th><th>PTS</th>
    <th>REB</th><th>AST</th><th>STL</th><th>BLK</th><th>TO</th></tr></thead>
    <tbody><tr data-schedule="12"><td><a data-role="modal">{player.fanduel_name}</a></td>
    <td>ATL</td><td>BOS</td><td>31</td><td>20</td><td>2</td><td>3</td><td>1</td><td>1</td><td>3</td>
    </tr></tbody></table>'''.encode()
    meta = capture(raw, ROTOGRINDERS, NOW)
    (minutes, points), _ = parse_rotogrinders_capture(raw, NOW.date(), NOW, meta, schedule=schedule)
    assert (minutes[0]['game'], minutes[0]['minutes'], points[0]['points']) == ('ATL@BOS', 31, 29.9)
    with pytest.raises(ValueError, match='No verifiable'):
        parse_rotogrinders_capture(raw, NOW.date(), NOW, meta)
    with pytest.raises(ValueError, match='No verifiable'):
        parse_rotogrinders_capture(raw, NOW.date(), NOW, meta, schedule=[dict(schedule[0], gameStatus=2)])


@pytest.mark.parametrize('published,caption', [('2026-11-24T22:00:00Z', 'Nov 24, 05:00 PM ET'),
                                               ('2026-11-24', 'publication unverified'),
                                               (None, 'publication unverified')])
def test_reference_display_preserves_verified_time_or_unknown(monkeypatch, published, caption):
    from types import SimpleNamespace
    import site_ui

    comparison = pd.DataFrame([dict(fanduel_id='1', fanduel_name='Example', research_check='Review')])
    captions, downloads = [], []
    monkeypatch.setattr(site_ui, 'compare_reference', lambda *_: comparison)
    monkeypatch.setattr(site_ui, 'st', SimpleNamespace(
        caption=captions.append, dataframe=lambda *args, **kwargs: None,
        download_button=lambda label, data, *args, **kwargs: downloads.append(data)))
    result = site_ui.render_reference_board(None, [], published, 'Example board', 'Advisory')
    assert result.equals(comparison) and caption in captions[0]
    assert ('2026-11-24T17:00:00-05:00' in downloads[0]) == ('unverified' not in caption)


def test_observed_minutes_receipt_binds_native_selected_sources_only():
    from nba_snapshot_windows import verify_snapshot_effects
    from prelock import apply_prelock

    pid = '137123-1'
    before = NOW - timedelta(minutes=15)
    pool = pd.DataFrame([dict(fanduel_id=pid, adjusted_fd_points=30., adjusted_minutes=30., fppm=1., eligible=True,
                              minutes_method='DAILY_only_unverified', confidence='low')])
    common = dict(fanduel_id=pid, observed_at=before.isoformat(), official=False, status='', starter='', role='')
    capture_sha = 'a' * 64
    rows = [
        dict(common, source='https://matchwiz.ai/nba/lineups', independent_group='matchwiz',
             minutes=31., registered_review={'capture_sha256': capture_sha}),
        dict(common, source='https://propsims.com/nba/dfs/', independent_group='propsims', minutes=32.),
    ]
    scored, _ = apply_prelock(pool, pd.DataFrame(rows), NOW)
    scored['projection_source_count'] = 0
    assert scored.iloc[0].adjusted_fd_points == 31.5
    review = dict(fanduel_id=pid, provider='MatchWiz', metric='minutes', source=rows[0]['source'], value=31.,
                  snapshot_window=dict(current_sha256=capture_sha, lower_bound=before.isoformat()))
    [effect] = verify_snapshot_effects([review], scored)
    assert effect['applied_to_score'] and effect['actual_source_count'] == 2
    wrong = dict(review, snapshot_window=dict(review['snapshot_window'], current_sha256='b' * 64))
    with pytest.raises(ValueError, match='did not reach native consensus'):
        verify_snapshot_effects([wrong], scored)


@pytest.mark.parametrize(('minutes', 'probability', 'will_pass'), [
    (28.0, .95, True), (28.001, .95, False), (28.0, .949, False),
])
def test_retrieval_witness_preserves_minutes_and_participation_limits(minutes, probability, will_pass):
    from nba_retrieval_review import _checked_propsims_workload
    from slate_research import PROPSIMS

    published = '2026-12-18T17:45:00-05:00'
    seen = pd.Timestamp('2026-12-18T17:59:00-05:00')
    cutoff = pd.Timestamp('2026-12-18T18:01:00-05:00')
    capture = dict(url=PROPSIMS, sha256='a' * 64)
    row = dict(fanduel_id='one', value=26)
    index = ({'one': [dict(minutes=minutes, observed_at=published)]},
             {'one': [dict(play_probability=probability, published_at=published)]})
    if will_pass:
        result = _checked_propsims_workload(row, capture, seen, cutoff, index)
        assert result['role'] == 'corroboration_only'
        assert result['statistic'] == 'overall_minutes_median'
    else:
        with pytest.raises(ValueError, match='participation|two minutes'):
            _checked_propsims_workload(row, capture, seen, cutoff, index)
