from itertools import combinations
from hashlib import sha256
import pytest
from nfl_full_pool_challenger import optimize_reviewed_nfl
from test_nfl_reviewed_candidates import HEAD,DAILY,DATE,TIME,fixture


def single():
    c,d,kw=fixture(True)
    c+=b'\n137123-7,Player 6,WR,MVP - 1.5X Points/AnyFLEX,6000,KC,KC@BUF,,9000'
    d+=b'\nPlayer 6,KC,KC@BUF,6000,2,0/0,0,0,0,0,0,0,0,0,0,0,20,,,'
    kw.pop('candidates')
    kw['daily_capture']['daily_sha256']=sha256(d).hexdigest()
    return c,d,kw


def test_single_matches_exhaustive_and_reoptimizes():
    c,d,kw=single()
    out=optimize_reviewed_nfl(c,d,**kw,number=2)
    assert out['status']=='complete'
    assert len(out['candidates'])==2
    assert len(set(out['candidates'][0]['player_ids'])&set(out['candidates'][1]['player_ids']))==5
    pool=out['review']['accepted_players']
    scores=[sum(r['projection_fd'] for r in group)+.5*m['projection_fd']
            for group in combinations(pool,6) for m in group
            if len({r['team'] for r in group})==2 and
            sum(r['salary'] for r in group)+m['mvp_salary']-m['salary']<=60000]
    assert out['candidates'][0]['projected_fd']==max(scores)==80
    assert all(x.get('cost_proven') for x in out['exclusion_challenges'])
    assert len(out['exclusion_challenges'])==6


def classic():
    positions=['QB','RB','RB','WR','WR','WR','TE','RB','DEF','QB','WR']
    teams=['KC','BUF','MIA','NYJ','KC','BUF','MIA','NYJ','KC','MIA','BUF']
    cont=[]; daily=[]; evidence=[]
    for i,(pos,t) in enumerate(zip(positions,teams)):
        pid=f'137123-{i+1}'
        g='KC@BUF' if t in ('KC','BUF') else 'MIA@NYJ'
        name=f'Player {i}' if pos!='DEF' else 'Kansas City Chiefs'
        roster=pos+'/FLEX' if pos in ('RB','WR','TE') else pos
        cont.append(f'{pid},{name},{pos},{roster},5000,{t},{g},')
        if pos!='DEF':
            daily.append(f'{name},{t},{g},5000,2,0/0,0,0,0,0,0,0,0,0,0,0,{10+i},,,')
        else:
            for family in ('a','b'):
                evidence.append(dict(player_id=pid,contest_id='137123',slate_date=DATE,team=t,game=g,scoring='FanDuel',source=family,source_family=family,source_record_id='record',independence_reviewed=True,asof_utc=TIME,observed_at=TIME,projection_fd=10))
    c=(HEAD+'\n'+'\n'.join(cont)).encode()
    d=(DAILY+'\n'+'\n'.join(daily)).encode()
    kw=dict(contest_id='137123',single_game=False,slate_date=DATE,cutoff_utc=TIME,
            daily_capture=dict(daily_sha256=sha256(d).hexdigest(),slate_date=DATE,contest_id='137123',source_record_id='fixture',reviewed=True,observed_at=TIME),
            evidence=evidence,salary_cap=60000)
    return c,d,kw


def test_classic_full_pool_alternatives_and_team_composition():
    c,d,kw=classic()
    out=optimize_reviewed_nfl(c,d,**kw,number=2)
    assert out['status']=='complete'
    best=out['candidates'][0]
    pool=out['review']['accepted_players']
    scores=[]
    for group in combinations(pool,9):
        positions=[r['positions'][0] for r in group]
        teams=[r['team'] for r in group]
        if (positions.count('QB')==positions.count('DEF')==1
                and positions.count('RB')>=2 and positions.count('WR')>=3 and positions.count('TE')>=1
                and len(set(teams))>=3 and max(teams.count(t) for t in set(teams))<=4
                and sum(r['salary'] for r in group)<=60000):
            scores.append(sum(r['projection_fd'] for r in group))
    assert scores
    assert best['status']=='optimal'
    assert best['projected_fd']==pytest.approx(max(scores))
    assert best['salary']==45000
    assert len(best['entries'])==9
    assert len(set(best['player_ids']))==9
    assert len(set(best['player_ids'])&set(out['candidates'][1]['player_ids']))<=8
    assert any(x['status']=='infeasible' for x in out['exclusion_challenges'])


def test_incomplete_review_and_impossible_salary():
    c,d,kw=classic()
    assert optimize_reviewed_nfl(c,d,**dict(kw,evidence=[]))['status']=='blocked_by_incomplete_review'
    result=optimize_reviewed_nfl(c,d,**dict(kw,salary_cap=40000),number=1)
    assert result['stopped_reason']=='infeasible' and not result['candidates']


def test_two_team_classic_fixture_cannot_be_optimized():
    c,d,kw=fixture()
    kw.pop('candidates')
    r=optimize_reviewed_nfl(c,d,**kw,number=1)
    assert r['stopped_reason']=='infeasible'
