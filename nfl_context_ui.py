"""Optional, read-only NFL staging market and weather evidence upload."""
import json

import pandas as pd
import streamlit as st

from nfl_game_environment import review_game_environment
from nfl_player_market_review import review_player_markets
from nfl_kickoff_weather_review import review_kickoff_weather


def render_nfl_context(audit, expected_date=None):
    evidence = {}
    with st.expander('Manual game-environment evidence (advisory)'):
        st.caption('Optional contest-bound research packets. Keep dated article context separate from timed quotes and kickoff forecasts separate from game-long weather.')
        slate = st.date_input('Context slate date (ET)', value=None, key='nfl_context_date')
        cutoff = st.text_input('Context decision cutoff (ISO 8601 with timezone)',
                               key='nfl_context_cutoff').strip()
        for name, reviewer in (('Market', review_game_environment),
                               ('Kickoff weather', review_kickoff_weather)):
            key = name.lower().replace(' ', '_')
            upload = st.file_uploader(f'{name} evidence JSON', type=['json'], key=f'nfl_context_{key}')
            if upload is None:
                continue
            if not slate or not cutoff:
                st.info('Set the exact slate date and decision cutoff.')
                continue
            if expected_date is not None and slate != expected_date:
                st.error('Context date does not match the reconciled contest.')
                continue
            try:
                packet = json.loads(upload.getvalue())
                result = reviewer(audit, packet, slate_date=slate.isoformat(), cutoff_utc=cutoff)
                raw = json.dumps(result, sort_keys=True, allow_nan=False).encode()
            except (ValueError, TypeError, KeyError, AttributeError, UnicodeError) as exc:
                st.error(str(exc))
                continue
            evidence['nfl_' + key + '_review.json'] = raw
            st.warning(result['warning'])
            rows = [{k:v for k,v in row.items() if k!='references'} for row in result['games']]
            st.dataframe(pd.DataFrame(rows), hide_index=True)
            if result['rejected']:
                st.dataframe(pd.DataFrame(result['rejected']), hide_index=True)
            st.download_button(f'Download {name.lower()} review', json.dumps(result,indent=2),
                               file_name=f"{audit['contest_id']}-{key}-review.json",
                               mime='application/json', key=f'nfl_context_{key}_download')

        st.caption('Player markets: paired two-way statistical lines from the same bookmaker, observed before the exact cutoff. No automatic scoring or implied mean conversion.')
        props = st.file_uploader('Player prop evidence JSON',type=['json'],key='nfl_context_player_props')
        if props is not None:
            if not slate or not cutoff:
                st.info('Set the exact slate date and decision cutoff.')
            elif expected_date is not None and slate != expected_date:
                st.error('Player market date does not match the reconciled contest.')
            else:
                try:
                    packet=json.loads(props.getvalue())
                    result=review_player_markets(audit,packet,slate_date=slate.isoformat(),cutoff_utc=cutoff)
                    raw=json.dumps(result,sort_keys=True,allow_nan=False).encode()
                except (ValueError,TypeError,KeyError,AttributeError,UnicodeError) as exc:
                    st.error(str(exc))
                else:
                    evidence['nfl_player_market_review.json']=raw
                    st.caption(result['warning'])
                    st.write(result['coverage'])
                    rows=[dict(player_id=r['player_id'],player=r['player'],**s)
                          for r in result['players'] for s in r['summaries']]
                    if rows:
                        st.dataframe(pd.DataFrame(rows),hide_index=True)
                    if result['rejected']:
                        st.dataframe(pd.DataFrame(result['rejected']),hide_index=True)
                    st.download_button('Download player market review',raw,
                        file_name=f"{audit['contest_id']}-player-market-review.json",mime='application/json')

        export=st.file_uploader('Original NFL market event export JSON (decimal prices)',type=['json'],
                                key='nfl_context_market_export')
        export_observed=st.text_input('Original export observation time (ISO 8601 with timezone)',
                                      key='nfl_market_export_observed').strip()
        if export is not None:
            if props is not None:
                st.info('Use one player market input format at a time.')
            elif not slate or not cutoff or not export_observed:
                st.info('Set slate date, decision cutoff and original observation time.')
            elif expected_date is not None and slate != expected_date:
                st.error('Player market date does not match the reconciled contest.')
            else:
                try:
                    from nfl_market_export import import_player_markets
                    if export.size>1024*1024:
                        raise ValueError('Use a market event export below 1 MiB.')
                    original=json.loads(export.getvalue())
                    result=import_player_markets(audit,original,slate_date=slate.isoformat(),
                                                cutoff_utc=cutoff,observed_at=export_observed)
                    raw=json.dumps(result,sort_keys=True,allow_nan=False).encode()
                except (ValueError,TypeError,KeyError,AttributeError,UnicodeError) as exc:
                    st.error(str(exc))
                else:
                    evidence['nfl_player_market_review.json']=raw
                    evidence['nfl_original_market_export.json']=export.getvalue()
                    st.caption('DAILY component minus market threshold is a discrepancy for review, not a probability or scoring adjustment.')
                    st.write(result['coverage'])
                    rows=[dict(player_id=r['player_id'],player=r['player'],**s)
                          for r in result['players'] for s in r['summaries']]
                    if rows:
                        st.dataframe(pd.DataFrame(rows),hide_index=True)
                    if result['import_skipped'] or result['rejected']:
                        st.dataframe(pd.DataFrame(result['import_skipped']+result['rejected']),hide_index=True)
                    st.download_button('Download imported player market review',raw,
                        file_name=f"{audit['contest_id']}-imported-market-review.json",mime='application/json')

    return evidence
