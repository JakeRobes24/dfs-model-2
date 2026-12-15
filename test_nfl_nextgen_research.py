import pytest
from io import BytesIO
from nfl_nextgen_research import matched_rows, build_pairs, evaluate, release_assets, stat_rows


def test_release_metadata_uses_read_token_without_forwarding_it(monkeypatch):
    responses = iter((b'{"tag_name":"nextgen_stats","id":123}', b'[]'))

    def open_release(request, **kwargs):
        assert request.host == 'api.github.com'
        assert request.unredirected_hdrs['Authorization'] == 'Bearer fixture'
        assert 'Authorization' not in request.headers
        return BytesIO(next(responses))

    monkeypatch.setenv('NGS_RELEASE_TOKEN', 'fixture')
    monkeypatch.setattr('nfl_nextgen_research.urllib.request.urlopen', open_release)
    assert release_assets() == []

def test_ngs_exact_count_and_week_scope():
    raw=b'season,week,season_type,team_abbr,player_gsis_id,attempts,completions,expected_completion_percentage\n2025,1,REG,KC,00-1,20,12,65\n2025,0,REG,KC,00-1,20,12,65\n2025,2,REG,KC,00-1,21,12,65\n'
    stats={(2025,w,'KC','00-1'):dict(game=f'g{w}',position='QB',attempts=20,completions=12) for w in (1,2)}
    rows,skips=matched_rows(raw,'passing',stats)
    assert len(rows)==1 and rows[(2025,1,'KC','00-1')]['expected']==13
    assert skips['outside_week_scope']==1 and skips['incomplete_or_count_mismatch']==1

def test_duplicate_ngs_identity_is_not_a_vote():
    header=b'season,week,season_type,team_abbr,player_gsis_id,rush_attempts,rush_yards,expected_rush_yards\n'
    row=b'2025,1,REG,KC,00-1,12,60,48\n'
    stats={(2025,1,'KC','00-1'):dict(game='g',position='RB',carries=12,rushing_yards=60)}
    rows,skip=matched_rows(header+row+row,'rushing',stats)
    assert not rows and skip['ambiguous_ngs_identity']==2

def test_receiving_expected_yac_replaces_only_yac():
    raw=b'season,week,season_type,team_abbr,player_gsis_id,targets,yards,avg_expected_yac,receptions,avg_yac\n2025,1,REG,KC,00-1,8,70,5,6,7\n'
    stats={(2025,1,'KC','00-1'):dict(game='g',position='WR',targets=8,receiving_yards=70,receptions=6)}
    rows,_=matched_rows(raw,'receiving',stats)
    assert rows[(2025,1,'KC','00-1')]['expected']==58

def test_pairs_use_four_scheduled_prior_games_not_current_volume():
    rows={(2025,w,'KC','00-1'):dict(game=f'g{w}',position='QB',n=20 if w<5 else 30,actual=10,expected=12) for w in range(1,6)}
    teams={(2025,'KC'):{w:(f'g{w}','BUF') for w in range(1,6)}}
    pair=build_pairs(rows,teams)[0][0]
    assert pair['history_weeks']==[1,2,3,4] and pair['forecast_volume']==20
    assert pair['actual_volume']==30
    del rows[(2025,2,'KC','00-1')]
    assert not build_pairs(rows,teams)[0]

def test_train_fit_is_not_selected_using_holdout():
    rows=[dict(year=y,id=str(i),position='QB',forecast_volume=20,baseline_rate=.5,ngs_rate=.6,
               actual=12 if y==2025 else 10,actual_volume=20)
          for y in (2025,2026) for i in range(60)]
    r=evaluate(rows)
    assert r['weight']==1 and r['train']['candidate_mae']==0
    assert r['holdout']['candidate_mae']==2 and r['holdout']['baseline_mae']==0

def test_small_sample_not_promoted():
    assert evaluate([])['status']=='insufficient_support'


def test_release_manifest_supports_season_assets_and_combined_formats():
    from nfl_nextgen_research import choose_assets, RELEASE_BASE
    def asset(name):
        return dict(name=name,browser_download_url=RELEASE_BASE+name)
    both=[asset('ngs_2025_passing.parquet'),asset('ngs_2026_passing.csv.gz')]
    assert choose_assets(both,'passing')==['ngs_2025_passing.parquet','ngs_2026_passing.csv.gz']
    assert choose_assets(both[:1]+[asset('ngs_passing.parquet')],'passing')==['ngs_passing.parquet']
    with pytest.raises(ValueError):
        choose_assets(both[:1],'passing')
    with pytest.raises(ValueError):
        choose_assets([dict(name='ngs_passing.csv',browser_download_url='https://example.org/file')],'passing')

def test_gzip_normalization_and_merging_preserves_rows():
    import gzip
    from nfl_nextgen_research import normalize_csv, merge_assets
    first=b'season,week\n2025,1\n'
    second=b'week,season\n2,2026\n'
    merged=merge_assets([normalize_csv(gzip.compress(first),'file.csv.gz'),second])
    from nfl_public_weekly_research import parse_csv
    assert parse_csv(merged)[0]==[dict(season='2025',week='1'),dict(season='2026',week='2')]
    with pytest.raises(ValueError):
        merge_assets([first,b'season,other\n2026,2\n'])


def test_historical_coverage_counts_missing_positive_opportunity_rows():
    from nfl_nextgen_research import historical_coverage
    a=(2025,1,'KC','00-1'); b=(2025,1,'KC','00-2'); c=(2025,1,'KC','00-3')
    stats={a:dict(position='QB',attempts=20),b:dict(position='QB',attempts=3),
           c:dict(position='QB',attempts=0)}
    rows=historical_coverage('passing',stats,{a:{}},[])
    assert rows[0]['positive_opportunity_rows']==2
    assert rows[0]['matched_tracking_rows']==1 and rows[0]['unmatched_tracking_rows']==1
    assert rows[0]['matched_pct']==50 and rows[0]['four_game_pairs']==0
    assert rows[1]['matched_pct'] is None

def test_actual_volume_diagnostic_does_not_replace_forecast_volume():
    rows=[dict(year=y,id=str(i),position='QB',forecast_volume=20,baseline_rate=.5,ngs_rate=.6,
               actual=12,actual_volume=24) for y in (2025,2026) for i in range(60)]
    r=evaluate(rows)
    assert r['weight']==1 and r['holdout']['candidate_mae']==0
    assert r['holdout']['conditional_actual_volume_baseline_mae']==0
    assert r['holdout']['conditional_actual_volume_candidate_mae']>2


def test_counting_pair_uses_only_prior_tracking_and_preserves_explicit_zero():
    from nfl_nextgen_research import build_counting_pairs

    keys = [(2025,w,'KC','00-1') for w in range(1,6)]
    stats = {key:dict(game=f'g{key[1]}',position='RB',attempts=0,targets=1,
                      carries=2 if key[1]<5 else 0,rushing_yards=8 if key[1]<5 else 0)
             for key in keys}
    teams = {(2025,'KC'):{w:(f'g{w}','BUF') for w in range(1,6)}}
    tracked = {key:dict(n=2,actual=8,expected=6) for key in keys[:2]}
    pairs,_ = build_counting_pairs('rushing',stats,tracked,teams)
    pair, = pairs
    assert not pair['target_tracked'] and pair['actual_volume'] == 0
    assert pair['forecast_volume'] == pair['recent_volume'] == 2
    assert pair['baseline_rate'] == 4 and pair['ngs_rate'] == 3.5
    with_target,_ = build_counting_pairs('rushing',stats,{**tracked,keys[-1]:{}},teams)
    assert with_target == [dict(pair,target_tracked=True)]
    stats.pop(keys[2])
    assert not build_counting_pairs('rushing',stats,tracked,teams)[0]


def test_workload_and_rate_fit_separately_without_holdout_inputs():
    from nfl_nextgen_research import evaluate_workload_efficiency
    rows = [dict(year=year,week=5,id=str(i),position='RB',forecast_volume=10,
                 recent_volume=14,baseline_rate=4,ngs_rate=5,actual_volume=volume,
                 actual=actual)
            for year, volume, actual in ((2025,14,70),(2026,10,40)) for i in range(60)]
    result = evaluate_workload_efficiency(rows)
    assert result['weights'] == {'volume':1.,'efficiency':1.}
    holdout = result['holdout']
    assert holdout['volume_mae'] == {'baseline':0,'fitted':4}
    assert holdout['projected_volume_mae_by_policy'] == {
        'baseline':0,'workload_only':16,'efficiency_only':10,'combined':30,
    }


def test_offline_archive_rejects_wrong_outer_and_inner_fingerprints(tmp_path):
    from hashlib import sha256
    from json import dumps
    from zipfile import ZipFile
    from nfl_nextgen_research import archive_inputs

    path = tmp_path/'capture.zip'
    with ZipFile(path,'w') as archive:
        archive.writestr('summary.json',dumps({'provenance':{
            'player_2025':{'size':1,'sha256':sha256(b'a').hexdigest()},
        }}))
        archive.writestr('ngs-release-assets.json','[]')
        archive.writestr('player_2025.csv','b')
    with pytest.raises(ValueError,match='archive SHA-256 mismatch'):
        archive_inputs(path,'0'*64)
    with pytest.raises(ValueError,match='source fingerprint mismatch: player_2025.csv'):
        archive_inputs(path,sha256(path.read_bytes()).hexdigest())


def test_coverage_fit_uses_prior_volume_and_has_no_target_tracking_dependency():
    from nfl_nextgen_research import evaluate_prior_coverage
    rows = [dict(year=year,actual=40 if n==10 else 50,actual_volume=10,
                 prior_tracked_volume=n,forecast_volume=10,baseline_rate=4,ngs_rate=5,
                 target_tracked=i%2==0)
            for year in (2025,2026) for n in (10,40) for i in range(50)]
    report = evaluate_prior_coverage(rows)
    assert (report['low_weight'],report['high_weight']) == (0.,1.)
    assert report['holdout']['mae']['coverage_conditioned'] == 0
    assert report == evaluate_prior_coverage([dict(r,target_tracked=not r['target_tracked']) for r in rows])
