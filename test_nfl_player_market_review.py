import pytest
from nfl_player_market_review import review_player_markets

DAY='2026-12-01'
CUTOFF='2026-12-01T23:00:00Z'

def fixture():
    a=dict(contest_id='100',contest_sha256='a'*64,daily_sha256='b'*64,
           players=[dict(player_id='100-1',player='Receiver',team='KC',game='BUF@KC',positions=['WR'],status=''),
                    dict(player_id='100-2',player='Back',team='BUF',game='BUF@KC',positions=['RB'],status='')])
    r=dict(player_id='100-1',team='KC',game='BUF@KC',market='receiving_yards',
           kickoff='2026-12-02T01:00:00Z',quoted_at='2026-12-01T22:30:00Z',
           observed_at='2026-12-01T22:45:00Z',source='reviewed board',source_url='https://example.com/',
           book='A',line=59.5,over_decimal=1.9,under_decimal=1.9,paired_same_line=True)
    p={k:a[k] for k in ('contest_id','contest_sha256','daily_sha256')}
    return a,dict(p,slate_date=DAY,rows=[r]),r

def review(a,p):
    return review_player_markets(a,p,slate_date=DAY,cutoff_utc=CUTOFF)

def test_exact_coverage_and_fair_probability():
    a,p,r=fixture()
    result=review(a,p)
    assert result['coverage']==dict(contest_players=2,players_with_quotes=1,players_without_quotes=1)
    assert result['players'][0]['summaries'][0]['median_fair_over_conditional']==.5
    assert not result['players'][1]['references']
    assert result['certified'] is False

def test_identical_thresholds_only_and_push_flag():
    a,p,r=fixture()
    p['rows'] += [dict(r,book='B',over_decimal=2.,under_decimal=1.8),dict(r,book='C',line=60.)]
    groups=review(a,p)['players'][0]['summaries']
    assert [x['books'] for x in groups]==[2,1]
    assert groups[0]['median_fair_over_conditional']==pytest.approx((.5+1.8/3.8)/2)
    assert not groups[0]['push_possible'] and groups[1]['push_possible']

def test_conflicting_same_book_and_newer_valid_quote():
    a,p,r=fixture()
    p['rows'] += [dict(r,book=' a ',line=60.5)]
    for rows in (p['rows'],list(reversed(p['rows']))):
        result=review(a,dict(p,rows=rows))
        assert result['coverage']['players_with_quotes']==0 and len(result['rejected'])==2
    p['rows'].append(dict(r,quoted_at='2026-12-01T22:40:00Z',line=61.5))
    assert review(a,p)['players'][0]['references'][0]['line']==61.5

@pytest.mark.parametrize('changes',[{'team':'BUF'},{'game':'KC@BUF'},
    {'market':'passing_yards'},{'quoted_at':'2026-12-01T20:00:00Z'},
    {'quoted_at':'2026-12-01T22:30:00'},{'observed_at':'2026-12-01T23:01:00Z'},
    {'paired_same_line':False},{'under_decimal':1.0},{'line':float('nan')}])
def test_bad_quotes_never_enter_coverage(changes):
    a,p,r=fixture()
    p['rows']=[dict(r,**changes)]
    result=review(a,p)
    assert len(result['rejected'])==1 and result['coverage']['players_with_quotes']==0

def test_wrong_original_inputs_rejected():
    a,p,r=fixture()
    with pytest.raises(ValueError,match='scope'):
        review(a,dict(p,daily_sha256='c'*64))
