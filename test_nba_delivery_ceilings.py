from datetime import datetime, timedelta
from hashlib import sha256
from io import BytesIO
import json

import pandas as pd
from streamlit.testing.v1 import AppTest

from nba_delivery_ceilings import fringe_review, snapshot_key
from test_nba_csv_pipeline_integration import synthetic_exports
from test_nba_injury_watch import APP, FIRST, SCHEDULE


def test_fringe_holds_require_complete_exact_snapshot_reviews():
    pool = pd.DataFrame([
        dict(fanduel_id='1', fanduel_name='Covered', salary=5000, projected_minutes=30, adjusted_minutes=30,
             projected_fd_points=30, adjusted_fd_points=30, ceiling_fd_points=42),
        dict(fanduel_id='2', fanduel_name='Fringe', salary=3500, projected_minutes=2, adjusted_minutes=2,
             projected_fd_points=2, adjusted_fd_points=2, ceiling_fd_points=None),
        dict(fanduel_id='3', fanduel_name='More workload', salary=3500, projected_minutes=4, adjusted_minutes=4,
             projected_fd_points=2, adjusted_fd_points=2, ceiling_fd_points=None),
    ])
    scope = ('fixture',)
    digest = snapshot_key(pool, scope)
    reviews = pd.DataFrame([dict(fanduel_id='2', snapshot_sha256=digest, review_note='Verified no positive role')])
    assert fringe_review(pool, {'1', '2'}, digest, reviews)['held_ids'] == ['2']
    assert fringe_review(pool, {'1', '2', '3'}, digest, reviews)['held_ids'] == []
    refreshed = pool.assign(prelock_starter=['', 'starter', ''])
    assert fringe_review(refreshed, {'1', '2'}, snapshot_key(refreshed, scope), reviews)['held_ids'] == []
    assert fringe_review(refreshed, {'1', '2'}, digest, reviews)['held_ids'] == []


def test_ordinary_app_delivers_mean_then_verified_75_25_fringe(monkeypatch):
    now = FIRST - timedelta(hours=1)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz else now.replace(tzinfo=None)

    for name in ('DFS_HISTORY_OWNER_EMAIL', 'DFS_ACTIVE_SLATE_DIR', 'DFS_HISTORY_DB'):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr('site_ui.datetime', Clock)
    monkeypatch.setattr('site_ui.public_research', lambda *_: ([], [], []))
    monkeypatch.setattr('site_ui.public_rotations', lambda *_: ([], 'Fixture'))
    monkeypatch.setattr('site_ui.public_slate_schedule', lambda *_: SCHEDULE)
    monkeypatch.setattr('site_ui.render_slate_archive', lambda *_, **__: None)
    monkeypatch.setattr('slate_research.get_reference_research', lambda *_: ({}, {}))
    contest, raw_daily = synthetic_exports()
    daily = pd.read_csv(BytesIO(raw_daily))
    daily.loc[daily.player.eq('Fixture Player 35'), ['minutes', 'fantasy']] = [2, 2]
    ceilings = pd.DataFrame({'fanduel_id': [f'99999-{i+1000}' for i in range(35)],
                             'ceiling_fd_points': daily.fantasy.iloc[:35] + 8})
    app = AppTest.from_file(str(APP), default_timeout=45).run()
    app.file_uploader(key='slate_contest').upload(f'{FIRST.date()}-contest.csv', contest, 'text/csv')
    app.file_uploader(key='slate_daily').upload('daily.csv', daily.to_csv(index=False).encode(), 'text/csv').run()
    ceiling_upload = next(widget for widget in app.file_uploader if widget.key.startswith('slate_manual_ceiling'))
    ceiling_upload.upload('ceilings.csv', ceilings.to_csv(index=False).encode(), 'text/csv').run()
    app.button(key='slate_optimize').click().run()
    assert not app.exception and not app.error
    files = app.session_state['nba_execution'][1]
    assert json.loads(files['nba_ceiling_delivery_review.json'])['mode'] == 'mean_only'
    assert json.loads(files['nba_solver_settings.json'])['objective'] == 'adjusted_fd_points'
    review = next(table.value.copy() for table in app.dataframe if 'eligible_for_fringe_review' in table.value)
    assert review.fanduel_id.tolist() == ['99999-1035'] and review.eligible_for_fringe_review.all()
    review['review_note'] = 'Reviewed exact fixture and no higher workload.'
    fringe = next(widget for widget in app.file_uploader if widget.key.startswith('nba_fringe_'))
    fringe.upload('fringe.csv', review.to_csv(index=False).encode(), 'text/csv').run()
    option = next(widget for widget in app.checkbox if widget.key.startswith('nba_fringe_weighted_'))
    option.check().run()
    app.button(key='slate_optimize').click().run()
    assert not app.exception and not app.error
    _, files = app.session_state['nba_execution']
    delivery = json.loads(files['nba_ceiling_delivery_review.json'])
    settings = json.loads(files['nba_solver_settings.json'])
    assert delivery['mode'] == 'weighted_fringe_holds' and delivery['held_ids'] == ['99999-1035']
    assert settings['objective_weights'] == {'adjusted_fd_points': .75, 'ceiling_fd_points': .25}
    candidates = pd.read_csv(BytesIO(files['nba_candidates.csv']))
    assert len(candidates) == 36 and candidates.groupby('lineup').fanduel_id.nunique().eq(9).all()
    assert not candidates.fanduel_id.eq('99999-1035').any()
    decisions = pd.read_csv(BytesIO(files['nba_delivery_solver_pool.csv'])).set_index('fanduel_id')
    assert decisions.at['99999-1035', 'solver_decision'] == 'reviewed_fringe_ceiling_hold'
    assert sha256(files['contest.csv']).digest() == sha256(contest).digest()
