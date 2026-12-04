import json
from hashlib import sha256

import pytest

from nfl_daily_audit import audit_nfl_daily
from nfl_full_pool_challenger import optimize_reviewed_nfl
from nfl_official_inactives import review_official_inactives
from test_nfl_full_pool_challenger import roster_rows, single
from test_nfl_reviewed_candidates import DATE, TIME


URL = 'https://www.nfl.com/news/week-13-thursday-night-inactives-kansas-city-chiefs-at-buffalo-bills'
PUBLISHED = '2026-11-26T15:12:00Z'
RETRIEVED = '2026-11-26T15:20:00Z'
KICKOFF = '2026-11-26T16:30:00Z'


def article(*, modified=PUBLISHED, listed_player='Player 6'):
    metadata = json.dumps({'@type':'NewsArticle', 'url':URL, 'datePublished':PUBLISHED,
                           'dateModified':modified,
                           'headline':'Week 13 Thursday night inactives: Kansas City Chiefs at Buffalo Bills'})
    return f'''<link rel="canonical" href="{URL}">
    <script type="application/ld+json">{metadata}</script>
    <div class="story-part-rich-text-editor-wrapper">
    <h3>CHIEFS</h3><ul><li>WR <a href="/players/latest-role-update">{listed_player}</a></li></ul>
    <h3>BILLS</h3><ul><li>G <a href="/players/no-contest-id">Non Contest Player</a></li></ul>
    <p>Player 4 was elevated from the practice squad and is expected to play.</p></div>'''.encode()


def review(raw, **kwargs):
    contest, daily, _ = single()
    report = audit_nfl_daily(contest, daily, contest_id='137123', single_game=True)
    return review_official_inactives(report, raw, **dict(
        dict(source_url=URL, slate_date=DATE, game_key='KC@BUF', kickoff_utc=KICKOFF,
             retrieved_at=RETRIEVED, cutoff_utc=TIME), **kwargs))


def test_exact_inactives_feed_existing_gate_and_solver():
    raw = article()
    report = review(raw)
    assert not report['active_coverage_certified']
    assert report['raw_sha256'] == sha256(raw).hexdigest()
    assert not report['archive_only_reasons']
    assert [r['identity'] for r in report['listed_inactives']] == ['matched', 'missing_contest_identity']
    inactive = report['game_day_roster_evidence']
    assert [(e['player_id'], e['status']) for e in inactive] == [('137123-7', 'inactive')]
    contest, daily, kwargs = single()
    baseline = optimize_reviewed_nfl(contest, daily, **kwargs, number=1)
    assert '137123-7' in baseline['candidates'][0]['player_ids']
    partial = optimize_reviewed_nfl(contest, daily, **kwargs, number=1, game_day_roster_evidence=inactive)
    assert partial['status'] == 'blocked_by_incomplete_review'
    assert partial['review']['excluded_out_ids'] == ['137123-7']
    assert len(partial['review']['unresolved']) == 6
    independent_actives = roster_rows(baseline['review']['accepted_players'][:-1], inactive_id=None)
    reviewed = optimize_reviewed_nfl(contest, daily, **kwargs, number=1,
                                    game_day_roster_evidence=independent_actives + inactive)
    assert reviewed['status'] == 'complete'
    assert '137123-7' not in reviewed['candidates'][0]['player_ids']
    assert reviewed['candidates'][0]['projected_fd'] < baseline['candidates'][0]['projected_fd']


@pytest.mark.parametrize(('modified', 'retrieved', 'cutoff', 'reason'), [
    (PUBLISHED, RETRIEVED, '2026-11-26T15:10:00Z', 'published_after_cutoff'),
    ('2026-11-26T15:17:00Z', RETRIEVED, '2026-11-26T15:16:00Z', 'article_edition_after_cutoff'),
    (PUBLISHED, '2026-11-26T16:10:00Z', TIME, 'retrieved_after_cutoff'),
    (PUBLISHED, RETRIEVED, KICKOFF, 'kickoff_reached'),
])
def test_archive_only_clocks(modified, retrieved, cutoff, reason):
    audited = review(article(modified=modified), retrieved_at=retrieved, cutoff_utc=cutoff)
    assert reason in audited['archive_only_reasons']
    assert not audited['game_day_roster_evidence']
    assert audited['listed_inactives'][0]['player_id'] == '137123-7'


@pytest.mark.parametrize(('changes', 'kwargs', 'reason'), [
    ({}, {'slate_date':'2026-11-25'}, 'kickoff must match'),
    ({}, {'game_key':'BUF@KC'}, 'both clubs in the exact contest'),
    ({}, {'source_url':'https://www.nfl.com.example.org/news/test'}, 'official|canonical'),
    ({}, {'retrieved_at':'2026-11-26T15:11:00Z'}, 'chronology'),
    ({}, {'retrieved_at':'2026-11-26T15:20:00'}, 'Timezone-aware'),
    ({'modified':None}, {}, 'Timezone-aware'),
])
def test_reject_wrong_scope_or_unverified_source_clocks(changes, kwargs, reason):
    with pytest.raises(ValueError, match=reason):
        review(article(**changes), **kwargs)


def test_missing_team_or_nonplayer_link_rejects_report():
    raw = article()
    with pytest.raises(ValueError, match='both game teams'):
        review(raw.replace(b'BILLS</h3>', b'PATRIOTS</h3>'))
    with pytest.raises(ValueError, match='unique NFL player profile'):
        review(raw.replace(b'/players/latest-role-update', b'https://example.org/players/latest-role-update'))


def test_same_exact_name_on_other_team_cannot_confirm_inactive():
    reviewed = review(article(listed_player='Player 5'))
    assert reviewed['listed_inactives'][0]['identity'] == 'missing_contest_identity'
    assert not reviewed['game_day_roster_evidence']
