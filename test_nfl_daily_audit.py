import unittest
from hashlib import sha256
import pytest
from nfl_daily_audit import VERIFIED_SNAPSHOT_ALIASES, audit_nfl_daily, read_daily
from test_nfl_contest_import import sample

HEADER="player,team,gameInfo,salary,value,completionsAttempts,passingYards,passingTouchdowns,interceptionsThrown,rushingAttempts,rushingYards,rushingTouchdowns,receptions,targets,receivingYards,receivingTouchdowns,fantasy,positionRank,overallRank,opponentDefensiveRank"
OFF="Dak Prescott,Dallas Cowboys,DAL @ NYG,$8200,2.5,20/32,250,2,1,2,10,0,0,0,0,0,20.8,,,"
DST="Buffalo D/ST,Buffalo Bills,BUF @ MIA,$4900,1,20,300,2,1,0.2,0.1,4.9,,"
K="Trey Smack,Green Bay Packers,GB @ LA,N/A,N/A,2,2,2,1,0,0.5,0.5,0.5,0.1,7.6,,"
def export(*rows):
    return HEADER+"\n"+"\n".join(rows)


def test_immutable_import_reuse_matches_full_recalculation_and_rekeys_daily():
    from nfl_daily_audit import _exact_daily_audit

    contest = sample()
    original = export(OFF, DST)
    options = {'contest_id': '136799'}
    cold = audit_nfl_daily(contest, original, **options)
    changed_review = audit_nfl_daily(contest, original, **options)
    changed_review['players'][0]['projection_fd'] = None
    assert _exact_daily_audit.cache_info().hits >= 1
    assert audit_nfl_daily(contest, original, **options) == cold
    different_daily = original + '\n'
    revised = audit_nfl_daily(contest, different_daily, **options)
    assert revised['daily_sha256'] != cold['daily_sha256']
    assert revised['players'] == cold['players']
    assert revised == _exact_daily_audit.__wrapped__(
        contest.encode() if isinstance(contest, str) else contest, different_daily.encode(), '136799', False, False)


def test_verified_snapshot_alias_requires_both_original_hashes_and_explicit_opt_in(monkeypatch):
    contest = (b'Id,Nickname,Position,Roster Position,Salary,Team,Game,Injury Indicator\n'
               b'137123-123,Aaron Jones Sr.,RB,RB/FLEX,10200,MIN,MIN@NE,')
    daily = export(OFF.replace('Dak Prescott,Dallas Cowboys,DAL @ NYG,$8200',
                               'Aaron Jones,Minnesota Vikings,MIN @ NE,$10200')).encode()
    binding = ('137123', sha256(contest).hexdigest(), sha256(daily).hexdigest())
    monkeypatch.setitem(VERIFIED_SNAPSHOT_ALIASES, binding, {
        '137123-123': ('aaronjonessr', 'aaronjones', 'MIN', 'MIN@NE', 'RB', 10200),
    })
    strict = audit_nfl_daily(contest, daily, contest_id='137123')
    result = audit_nfl_daily(contest, daily, contest_id='137123', verified_snapshot_aliases=True)
    assert strict['players'][0]['issues'] == ['missing_identity']
    assert strict['players'][0]['projection_fd'] is None and 'verified_snapshot_aliases' not in strict
    assert result['players'][0]['projection_fd'] == 20.8
    assert result['players'][0]['status'] == 'unknown' and not result['certified']
    assert result['verified_snapshot_aliases'][0]['player_id'] == '137123-123'
    with pytest.raises(ValueError, match='exact contest and DAILY bytes'):
        audit_nfl_daily(contest, daily + b'\n', contest_id='137123', verified_snapshot_aliases=True)

class NFLDailyAuditTests(unittest.TestCase):
    def test_full_pool_missing_preserved_and_dst_reads_original_baseline(self):
        result=audit_nfl_daily(sample(),export(OFF,DST),contest_id="136799")
        self.assertEqual(result["contest_players"],3)
        self.assertEqual(result["matched"],2)
        self.assertEqual(result["eligible_header_scores"],1)
        self.assertIsNone(result["players"][1]["projection_fd"])
        self.assertIsNone(result["players"][2]["unlabeled_fd_candidate"])
        self.assertEqual(result["players"][2]["projection_fd"],4.9)
        self.assertEqual(result["players"][2]["daily_row"],3)
        self.assertEqual(result["players"][2]["daily_special_projection_field"],
                         dict(schema="dst_owner_approved",field_index=11,raw="4.9",displayed_value="1"))
        self.assertEqual(result["players"][2]["status"],"out")
        self.assertFalse(result["certified"])

    def test_kicker_layout_and_la_alias(self):
        r=read_daily(export(K))[0]
        self.assertEqual(r["game"],"GB@LAR")
        self.assertEqual(r["layout"],"kicker_owner_approved")
        self.assertEqual(r["layout_issue"],"invalid_daily_special_salary")
        self.assertIsNone(r["projection_fd"])

    def test_wrong_team_not_joined(self):
        wrong=OFF.replace("Dallas Cowboys","New York Giants")
        r=audit_nfl_daily(sample(),export(wrong),contest_id="136799")
        self.assertEqual(r["matched"],0)

    def test_duplicate_source_not_joined(self):
        r=audit_nfl_daily(sample(),export(OFF,OFF),contest_id="136799")
        self.assertIn("ambiguous_identity",r["players"][0]["issues"])
        self.assertIsNone(r["players"][0]["projection_fd"])

    def test_salary_mismatch_preserves_contest(self):
        r=audit_nfl_daily(sample(),export(OFF.replace("$8200","$9000")),contest_id="136799")
        self.assertEqual(r["players"][0]["salary"],8200)
        self.assertIn("daily_salary_mismatch",r["players"][0]["issues"])

    def test_zero_and_missing_are_distinct(self):
        r=audit_nfl_daily(sample(),export(OFF.replace("20.8,,,","0,,,")),contest_id="136799")
        self.assertEqual(r["players"][0]["projection_fd"],0)
        self.assertIsNone(r["players"][1]["projection_fd"])

    def test_header_schema_drift_rejected(self):
        with self.assertRaises(ValueError):
            read_daily(export(OFF).replace("fantasy,","unknown,"))

    def test_known_id_alias(self):
        contest="Id,Nickname,Position,Roster Position,Salary,Team,Game,Injury Indicator\n137123-91626,James Cook III,RB,RB/FLEX,8700,BUF,KC@BUF,"
        daily=OFF.replace("Dak Prescott,Dallas Cowboys,DAL @ NYG,$8200","James Cook,Buffalo Bills,KC @ BUF,$8700")
        self.assertEqual(audit_nfl_daily(contest,export(daily),contest_id="137123")["matched"],1)

    def test_no_kicker_score_on_offensive_position(self):
        c="Id,Nickname,Position,Roster Position,Salary,Team,Game,Injury Indicator\n137104-1,Trey Smack,WR,WR/FLEX,6200,GB,GB@LAR,"
        r=audit_nfl_daily(c,export(K),contest_id="137104")
        self.assertIn("position_layout_mismatch",r["players"][0]["issues"])
        self.assertIsNone(r["players"][0]["unlabeled_fd_candidate"])


def test_single_game_kicker_value_rounding_matches_exact_salary_and_native_mvp():
    header = 'Id,Nickname,Position,Roster Position,Salary,Team,Game,Injury Indicator,MVP 1.5x Salary'
    contest = header+'\n137104-1,Trey Smack,K,MVP - 1.5X Points/AnyFLEX,6400,GB,GB@LAR,,9600'
    valid = K.replace('N/A,N/A','$6400,1.38').replace('7.6,,','8.8,,')
    read = audit_nfl_daily(contest,export(valid),contest_id='137104',single_game=True)
    player, = read['players']
    assert read['eligible_special_scores']==1 and player['projection_fd']==8.8 and player['mvp_salary']==9600
    assert player['daily_special_projection_field']['field_index']==14
    wrong = audit_nfl_daily(contest,export(valid.replace('$6400,1.38','$8000,1.10')),contest_id='137104',single_game=True)
    player, = wrong['players']
    assert player['projection_fd'] is None and 'daily_salary_mismatch' in player['issues']


@pytest.mark.parametrize(('raw_score','value','expected'), [('0','0',0), ('-4.9','-1',-4.9), ('4.9','1.07',None),
                                                          ('NaN','1',None), ('4.9,extra','1',None)])
def test_exact_defense_layout_score_and_value_are_checked(raw_score, value, expected):
    row = DST.replace('Buffalo D/ST','Buffalo Bills').replace('$4900,1,',f'$4900,{value},').replace('4.9,,',f'{raw_score},,')
    defender = audit_nfl_daily(sample(),export(OFF,row),contest_id='136799')['players'][2]
    assert defender['projection_fd']==expected


def test_duplicate_defense_variants_are_held_as_one_conflicting_identity():
    report = audit_nfl_daily(sample(),export(DST,DST.replace('Buffalo D/ST','Buffalo Bills')),contest_id='136799')
    assert report['players'][2]['issues']==['ambiguous_identity']
    assert report['players'][2]['projection_fd'] is None


def test_stable_nfl_alias_uses_current_contest_team_position_and_unique_price():
    contest = sample(['136799-88297,Chig Okonkwo,TE,TE/FLEX,4900,WAS,WAS@TEN,'])
    daily = OFF.replace('Dak Prescott,Dallas Cowboys,DAL @ NYG,$8200', 'Chigoziem Okonkwo,Washington Commanders,WSH @ TEN,$4900')
    accepted = audit_nfl_daily(contest, export(daily), contest_id='136799')
    assert accepted['players'][0]['projection_fd'] == 20.8
    assert accepted['verified_identity_aliases'][0]['player_id'] == '136799-88297'
    assert audit_nfl_daily(contest, export(daily.replace('$4900', '$5000')), contest_id='136799')['players'][0]['projection_fd'] is None
    assert audit_nfl_daily(contest.replace(',TE,TE/FLEX,', ',WR,WR/FLEX,'), export(daily),
                           contest_id='136799')['players'][0]['projection_fd'] is None
    duplicate = export(daily, daily.replace('Chigoziem Okonkwo', 'Chig Okonkwo'))
    assert audit_nfl_daily(contest, duplicate, contest_id='136799')['players'][0]['issues'] == ['ambiguous_identity']


@pytest.mark.parametrize(('stable_id', 'contest_name', 'short_name'), [
    ('129315', 'Anthony Richardson Sr.', 'Anthony Richardson'),
    ('91583', 'Stetson Bennett IV', 'Stetson Bennett'),
])
def test_verified_quarterback_suffixes_match_an_exact_team_game_and_price(stable_id, contest_name, short_name):
    contest = sample([f'136799-{stable_id},{contest_name},QB,QB,8200,DAL,DAL@NYG,'])
    daily = OFF.replace('Dak Prescott', short_name)
    player = audit_nfl_daily(contest, export(daily), contest_id='136799')['players'][0]
    assert player['projection_fd'] == 20.8
    for changed in (daily.replace('DAL @ NYG', 'DAL @ PHI'), daily.replace('$8200', '$8100')):
        assert audit_nfl_daily(contest, export(changed), contest_id='136799')['players'][0]['projection_fd'] is None
