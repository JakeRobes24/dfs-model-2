"""Optional, bounded NBA alternative roster review in the ordinary slate workflow."""
from hashlib import sha256
import json
from datetime import timedelta
import pandas as pd
import streamlit as st

from model import optimizer_pool_report
from nba_candidate_breadth import compare_candidate_structures
from slate_execution import POLICY
from slate_execution_ui import save_stage


ARTIFACTS = ('nba_breadth_candidates.csv', 'nba_breadth_audit.csv', 'nba_breadth_receipt.json')


def review_budget(now, first_tip, historical_replay=False):
    """Leave the final late-news window untouched. Historical replays are explicit."""
    if historical_replay:
        return 30.0
    if first_tip is None:
        return 0.0
    try:
        now, tip = pd.Timestamp(now), pd.Timestamp(first_tip)
        if pd.isna(now) or pd.isna(tip) or now.tzinfo is None or tip.tzinfo is None:
            return 0.0
        reserve = timedelta(minutes=POLICY['minutes_before_first_lock']['late_news_only'], seconds=5)
        remaining = (tip - now - reserve).total_seconds()
        return min(30.0, max(0.0, remaining))
    except (TypeError, ValueError, OverflowError):
        return 0.0


def render_candidate_breadth(pool, lineups, *, candidate_key, exclude_uncertain, historical_replay,
                             first_tip, clock):
    """Keep ordinary entries unchanged; retain only the exact bound review in the checkpoint."""
    with st.expander('Challenge roster constructions'):
        st.caption('Compare required-player, repeated-core exclusion and premium-salary alternatives using the same reviewed points and legal pool. This research does not replace the four entries.')
        eligible = optimizer_pool_report(pool, exclude_uncertain=exclude_uncertain)
        eligible = eligible.loc[eligible.solver_decision.eq('selectable')]
        labels = {r.fanduel_id: f'{r.fanduel_name} · {r.team} · ${int(r.salary):,}'
                  for r in eligible.itertuples()}
        ids = sorted(labels, key=lambda pid: labels[pid])
        counts = lineups.groupby('fanduel_id').lineup.nunique()
        repeated = sorted(set(counts[counts.eq(4)].index) & set(ids), key=lambda pid: labels[pid])
        portfolio_hash = sha256(lineups.to_csv(index=False).encode()).hexdigest()
        binding = sha256((candidate_key + ':' + portfolio_hash).encode()).hexdigest()
        if historical_replay:
            st.caption('Historical replay; not a pre-lock evidence or entry receipt.')
        budget = review_budget(clock(), first_tip, historical_replay)
        if budget < 1:
            st.info('New construction tests require verified league tip times and time before the final late-news window.')
            return
        nominees = st.multiselect('Optional players supported by pre-lock upside research', ids,
                                  format_func=labels.get, max_selections=4, key='breadth_nominations_'+binding)
        evidence = st.text_input('Source and publication time for nominated players (required if selected)',
                                 key='breadth_evidence_'+binding)
        core = st.multiselect('Challenge players repeated in all four entries', repeated,
                              default=repeated, format_func=labels.get, key='breadth_core_'+binding)
        premium = st.multiselect('Minimum number of players costing $9,000+', [1, 2, 3],
                                 default=[1, 2], key='breadth_premium_'+binding)
        settings = dict(version=1, input_binding=binding, candidate_key=candidate_key,
                        portfolio_sha256=portfolio_hash, nominated_ids=nominees,
                        nomination_evidence=evidence.strip(), core_ids=core,
                        premium_counts=premium, premium_salary=9000, max_solves=12,
                        exclude_uncertain=bool(exclude_uncertain), historical_replay=historical_replay)
        if st.button('Compare alternative constructions', key='breadth_run_'+binding):
            try:
                if nominees and not evidence.strip():
                    raise ValueError('Record the supporting pre-lock research before nominating players.')
                now = clock()
                budget = review_budget(now, first_tip, historical_replay)
                if budget < 1:
                    raise ValueError('Too close to the late-news window. Keep the existing candidates.')
                rosters, audit = compare_candidate_structures(
                    pool, nominated_ids=nominees, core_ids=core, premium_counts=premium,
                    exclude_uncertain=exclude_uncertain, max_solves=12, time_budget_seconds=budget)
                if not historical_replay and review_budget(clock(), first_tip) <= 0:
                    raise ValueError('The review crossed its pre-tip cutoff; results were not saved.')
                raw_rosters = rosters.to_csv(index=False).encode() or b'\n'
                raw_audit = audit.to_csv(index=False).encode()
                receipt = {**settings, 'observed_at':now.isoformat(), 'time_budget_seconds':budget,
                           'rosters_sha256':sha256(raw_rosters).hexdigest(),
                           'audit_sha256':sha256(raw_audit).hexdigest(),
                           'nomination_evidence_status':'operator supplied; not independently verified',
                           'objective':'adjusted_fd_points'}
                ledger, _ = st.session_state['nba_execution']
                stage = ledger['stages'].get('challengers', {})
                save_stage('NBA','challengers','partial',
                           dict(zip(ARTIFACTS, (raw_rosters, raw_audit, json.dumps(receipt, sort_keys=True).encode()))),
                           'Whole-lineup and alternative construction diagnostics retained; not certified entry recommendations.',
                           retain=tuple(n for n in stage.get('evidence', {}) if n not in ARTIFACTS))
            except (ValueError, TypeError, KeyError) as exc:
                st.warning(str(exc))
        _, files = st.session_state['nba_execution']
        if not all(name in files for name in ARTIFACTS):
            return
        try:
            receipt = json.loads(files[ARTIFACTS[2]])
            if not all(receipt.get(k) == v for k,v in settings.items()):
                st.info('Saved comparison belongs to an earlier setting or portfolio. Re-run before relying on it.')
                return
            if (sha256(files[ARTIFACTS[0]]).hexdigest() != receipt['rosters_sha256']
                    or sha256(files[ARTIFACTS[1]]).hexdigest() != receipt['audit_sha256']):
                raise ValueError('Candidate comparison receipt does not match its artifacts.')
            from io import BytesIO
            audit = pd.read_csv(BytesIO(files[ARTIFACTS[1]]))
            st.dataframe(audit.round(3), hide_index=True)
            st.caption('Mean cost is relative to the unrestricted solve in this review. Time-limited or skipped scenarios do not establish optimality or infeasibility.')
            st.download_button('Download alternative construction rosters', files[ARTIFACTS[0]],
                               'nba_breadth_candidates.csv', mime='text/csv', key='breadth_rosters_'+binding)
            st.download_button('Download alternative construction audit', files[ARTIFACTS[1]],
                               'nba_breadth_audit.csv', mime='text/csv', key='breadth_audit_'+binding)
        except (ValueError, TypeError, KeyError) as exc:
            st.warning(f'Saved construction comparison unavailable: {exc}')
