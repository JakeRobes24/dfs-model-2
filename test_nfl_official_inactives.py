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
TEAM_URL = 'https://www.patriots.com/news/week-12-inactives-patriots-at-bills'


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


def roundup_article():
    return (article().replace(b'Week 13 Thursday night inactives: Kansas City Chiefs at Buffalo Bills',
                              b'NFL Week 13 inactives: Players ruled out for Sunday games')
            .replace(b'<a href="/players/latest-role-update">Player 6</a>', b'Player 6')
            .replace(b'<p>Player 4 was elevated from the practice squad and is expected to play.</p>', b''))


def test_roundup_matches_two_exact_clubs_without_inferred_actives():
    raw = roundup_article()
    result = review(raw)
    assert result['article_layout'] == 'league_roundup'
    assert not result['active_coverage_certified']
    assert [(row['player_id'], row['status'], row['listed_player'])
            for row in result['game_day_roster_evidence']] == [('137123-7', 'inactive', 'Player 6')]
    assert not review(raw, retrieved_at='2026-11-26T16:01:00Z')['game_day_roster_evidence']
    with pytest.raises(ValueError, match='exact matchup'):
        review(raw.replace(b'BILLS</h3>', b'PACKERS</h3>'))
    with pytest.raises(ValueError, match='incomplete'):
        review(raw.replace(b'<h3>BILLS', b'<p>Player 4 is active</p><h3>BILLS'))


def test_saturday_doubleheader_requires_a_declared_matchup_and_exact_day():
    raw = roundup_article().replace(b'NFL Week 13 inactives: Players ruled out for Sunday games',
        b'Week 13 Saturday inactives: Chiefs-Bills; Seahawks-Eagles').replace(b'2026-11-26', b'2026-11-28')
    saturday = {key: value.replace('2026-11-26', '2026-11-28') for key, value in
                dict(slate_date=DATE, kickoff_utc=KICKOFF, retrieved_at=RETRIEVED, cutoff_utc=TIME).items()}
    edition = review(raw, **saturday)
    assert edition['article_layout'] == 'league_saturday_doubleheader'
    assert [r['player_id'] for r in edition['game_day_roster_evidence']] == ['137123-7']
    assert not edition['active_coverage_certified']
    with pytest.raises(ValueError, match='exact scheduled matchup'):
        review(raw.replace(b'Chiefs-Bills;', b'Chiefs-Jets;'), **saturday)
    with pytest.raises(ValueError, match='Saturday slate'):
        review(raw.replace(b'2026-11-28', b'2026-11-26'))


def team_fixture():
    contest, daily, kwargs = single()
    contest, daily = (raw.replace(b'KC', b'NE') for raw in (contest, daily))
    kwargs['daily_capture']['daily_sha256'] = sha256(daily).hexdigest()
    metadata = json.dumps({
        '@type': 'NewsArticle', 'url': TEAM_URL, 'datePublished': PUBLISHED,
        'dateModified': PUBLISHED, 'headline': 'Week 12 Inactives: Patriots at Bills',
    })
    article = f'''<link rel="canonical" href="{TEAM_URL}">
    <script type="application/ld+json">{metadata}</script>
    <main><article class="nfl-c-article">
    <h2 class="nfl-c-article__description">New England Patriots and Buffalo Bills on November 26, 2026.</h2>
    <div class="nfl-c-body-part--text"><h3>NEW ENGLAND PATRIOTS INACTIVES</h3></div>
    <blockquote><p>Supplemental social embed, not an inactive list.</p></blockquote>
    <div class="nfl-c-body-part--text"><p>WR Player 6<br>DT Non Contest Player</p></div>
    <div class="nfl-c-body-part--text"><h3>BUFFALO BILLS INACTIVES</h3></div>
    <div class="nfl-c-body-part--text"><p>G Player 2</p></div>
    </article></main>'''.encode()
    return contest, daily, kwargs, article


def team_review(raw, **kwargs):
    contest, daily, _, _ = team_fixture()
    report = audit_nfl_daily(contest, daily, contest_id='137123', single_game=True)
    return review_official_inactives(report, raw, **dict(
        dict(source_url=TEAM_URL, slate_date=DATE, game_key='NE@BUF', kickoff_utc=KICKOFF,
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


def test_team_article_uses_exact_team_and_preserves_explicit_only():
    contest, daily, kwargs, raw = team_fixture()
    review = team_review(raw)
    assert [row['identity'] for row in review['listed_inactives']] == [
        'matched', 'missing_contest_identity', 'missing_contest_identity']
    rows = review['game_day_roster_evidence']
    assert len(rows) == 1
    assert rows[0]['player_id'] == '137123-7' and rows[0]['listed_player'] == 'Player 6'
    assert rows[0]['nfl_profile_url'] is None
    assert rows[0]['record_id'] == sha256(raw).hexdigest() + ':NE:player6'
    result = optimize_reviewed_nfl(contest, daily, **kwargs, number=1, game_day_roster_evidence=rows)
    assert result['status'] == 'blocked_by_incomplete_review'
    assert result['review']['excluded_out_ids'] == ['137123-7']
    assert len(result['review']['unresolved']) == 6
    assert not team_review(raw, retrieved_at='2026-11-26T16:01:00Z')['game_day_roster_evidence']


@pytest.mark.parametrize(('before', 'after', 'reason'), [
    (b'November 26, 2026', b'November 19, 2026', 'description does not match'),
    (b'Patriots at Bills', b'Bills at Patriots', 'exact scheduled matchup'),
    (b'NEW ENGLAND PATRIOTS INACTIVES', b'NEW ENGLAND PATRIOTS PROBABLES', 'both game teams'),
    (b'DT Non Contest Player', b'WR Player 6', 'Duplicate'),
    (b'DT Non Contest Player', b'Actives list unavailable', 'explicit position'),
])
def test_invalid_team_article_rejected(before, after, reason):
    _, _, _, article = team_fixture()
    with pytest.raises(ValueError, match=reason):
        team_review(article.replace(before, after))
