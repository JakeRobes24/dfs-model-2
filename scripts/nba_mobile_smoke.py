"""Run the NBA staging site in mobile Chromium with synthetic data and a local server.

Install Playwright in the project's Python environment, then run
`python scripts/nba_mobile_smoke.py --chromium /usr/bin/chromium`.
Omit --chromium to use Playwright's installed browser.
"""
import argparse
from collections import Counter
from csv import reader
from datetime import datetime, timedelta
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import re
import runpy
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.error import URLError
from urllib.request import urlopen

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from model import SLOTS, allowed_slots
from nba_entry_delivery import ENTRY_STATUS_ARTIFACT
from nba_swap_execution import LABELS
from slate_execution import unpack
from slate_import import reconcile_exports
from slate_research import ET
from test_nba_entry_delivery import KEYONTE, KYSHAWN, george_exports

TIP = datetime(2026, 11, 30, 19, tzinfo=ET)
PRETIP = TIP - timedelta(hours=1)
POSTTIP = TIP + timedelta(minutes=10)
SCRATCH = '99999-1002'


def fixture_app(clock):
    import site_ui
    import slate_execution_ui
    import slate_research

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            current = datetime.fromisoformat(clock.read_text())
            return current.astimezone(tz) if tz else current.replace(tzinfo=None)

    schedule = [dict(awayTeam={'teamTricode': away}, homeTeam={'teamTricode': home}, gameStatus=1,
                     gameTimeUtc=(TIP + timedelta(hours=hour)).isoformat())
                for hour, (away, home) in enumerate((('ATL', 'BOS'), ('NYK', 'CHI')))]
    reported = (TIP + timedelta(minutes=5)).isoformat()
    scratch = dict(player='Fixture Player 2', team='NYK', game='NYK@CHI', status='out',
                   observed_at=reported, retrieved_at=reported, official=True, independent_group='nba',
                   source='https://ak-static.cms.nba.com/referee/injury/Injury-Report_fixture.pdf',
                   starter='', role='', minutes=None)

    def public_research(slate, _as_of):
        notes = [scratch] if slate == TIP.date() and Clock.now(ET) >= POSTTIP else []
        return notes, [], [('Synthetic fixture', 'No live services')]

    site_ui.datetime = Clock
    site_ui.public_slate_schedule = lambda _slate: schedule
    site_ui.public_research = public_research
    site_ui.public_rotations = lambda *_args: ([], 'Synthetic fixture')
    slate_research.get_reference_research = lambda *_args: ({}, {})
    slate_execution_ui._model_revision = lambda: 'a' * 40
    runpy.run_path(str(ROOT / 'app_staging.py'), run_name='__main__')


def check_roster(roster, pool, slots):
    assert Counter(roster.slot) == Counter(slots) and roster.fanduel_id.nunique() == 9
    players = pool.loc[roster.fanduel_id]
    assert roster.salary.tolist() == players.salary.tolist() and roster.salary.sum() <= 60000
    assert players.team.nunique() >= 3 and players.team.value_counts().max() <= 4
    assert all(slot.split()[0] in allowed_slots(positions)
               for slot, positions in zip(roster.slot, players.roster_eligibility))


def smoke(browser, url, clock):
    from playwright.sync_api import expect

    def csv(raw):
        return pd.read_csv(BytesIO(raw), dtype={'fanduel_id': str})

    def mobile():
        context = browser.new_context(viewport={'width': 390, 'height': 844}, is_mobile=True,
                                      has_touch=True, accept_downloads=True)
        page = context.new_page()
        page.set_default_timeout(15000)
        page.goto(url)
        return context, page

    def idle():
        # Wait through Streamlit's download or widget-triggered rerun before interacting.
        page.wait_for_timeout(400)
        page.locator('[data-test-script-state=notRunning]').wait_for(state='attached')

    def expand(label):
        idle()
        summary = page.locator('summary').filter(has_text=label)
        if not summary.evaluate('(node) => node.parentElement.open'):
            summary.click()

    def button(label):
        return page.get_by_role('button', name=label, exact=True)

    def upload(label, name, mime, raw, *, accordion=None):
        uploader = page.get_by_test_id('stFileUploader').filter(has_text=label)
        uploader.locator('input[type=file]').set_input_files(dict(name=name, mimeType=mime, buffer=raw))
        if accordion:
            expand(accordion)
        expect(uploader.get_by_role('button', name=f'Remove {name}')).to_be_visible()

    def download(label, *, accordion=None):
        idle()
        if accordion:
            expand(accordion)
        with page.expect_download() as received:
            button(label).click()
        result = received.value.path().read_bytes()
        idle()
        return result

    contest, daily = george_exports()
    reconciled, _, _ = reconcile_exports(contest, daily)
    pool = reconciled.set_index('fanduel_id')

    context, page = mobile()
    upload('FanDuel contest CSV', 'contest.csv', 'text/csv', contest)
    upload('DAILY projection CSV', 'daily.csv', 'text/csv', daily)
    button('Generate four lineups').click()
    candidates = download('Download provisional candidates')
    rosters = [group for _, group in csv(candidates).groupby('lineup')]
    assert len(rosters) == 4
    for group in rosters:
        check_roster(group, pool, SLOTS)
        assert group.entry_slot.tolist() == list(LABELS)
        assert group.team.tolist() == pool.loc[group.fanduel_id, 'team'].tolist()
    expect(page.get_by_text(re.compile(f'Keyonte George.+NYK.+{KEYONTE}')).first).to_be_visible()
    expect(page.get_by_text(re.compile(f'Kyshawn George.+BOS.+{KYSHAWN}')).first).to_be_visible()
    native = download('Download provisional FanDuel CSV')
    header, *entries = reader(StringIO(native.decode()))
    assert header == SLOTS and len(entries) == len(rosters)
    for entries_row, group in zip(entries, rosters, strict=True):
        assert entries_row == [f'{r.fanduel_id}:{r.player}' for r in group.itertuples()]

    expand('FanDuel capacity and entry confirmation')
    page.get_by_test_id('stRadio').filter(has_text='Spots in FanDuel').get_by_text('Full', exact=True).click()
    count = page.get_by_test_id('stNumberInput').filter(has_text='Model entries confirmed in FanDuel').locator('input')
    count.fill('0')
    count.press('Enter')
    button('Save my FanDuel observation').click()
    full = page.get_by_text('Operator reported this FanDuel contest is full.', exact=False)
    expect(full).to_be_visible()
    expect(button('Download provisional FanDuel CSV')).to_have_count(0)
    checkpoint = download('Download active slate checkpoint', accordion='Execution status and recoverable checkpoint')
    _, evidence = unpack(checkpoint)
    assert (evidence['contest.csv'], evidence['daily.csv'], evidence['nba_candidates.csv']) == (contest, daily, candidates)
    assert evidence['nba_fanduel_upload.csv'] == native
    availability = json.loads(evidence[ENTRY_STATUS_ARTIFACT])
    assert availability['contest_id'] == '99999' and availability['capacity'] == 'Full'
    assert availability['model_entries'] == 0
    context.close()

    clock.write_text((PRETIP + timedelta(days=1)).isoformat())
    context, page = mobile()
    upload('FanDuel contest CSV', 'other-contest.csv', 'text/csv', contest)
    upload('DAILY projection CSV', 'other-daily.csv', 'text/csv', daily + b'\n')
    expand('Recover a saved slate')
    upload('Verified slate checkpoint ZIP', 'checkpoint.zip', 'application/zip', checkpoint)
    button('Recover slate').click()
    button('Continue from verified original files').click()
    expect(page.get_by_text('FanDuel contest 99999 · Nov 30 · 2 games · 36 players')).to_be_visible()
    expect(page.get_by_text('Operator reported this FanDuel contest is full.', exact=False)).to_be_visible()
    expect(page.get_by_role('button', name='Remove other-daily.csv')).to_have_count(0)
    assert download('Download recovered candidate CSV', accordion='Recovered candidates · read-only') == candidates

    clock.write_text((TIP - timedelta(minutes=8)).isoformat())
    button('Refresh all research').click()
    entered = next(group for group in rosters if SCRATCH in set(group.fanduel_id))
    entered = entered.sort_values('slot', key=lambda slots: slots.map(SLOTS.index), kind='stable').reset_index(drop=True)
    entered['slot'] = LABELS
    late_swap = 'Find a late swap'
    expand(late_swap)
    page.get_by_text('Upload CSV', exact=True).click()
    expand(late_swap)
    expect(page.get_by_role('radio', name='Upload CSV', exact=True)).to_be_checked()
    upload('Entered lineup CSV', 'entered.csv', 'text/csv', entered[['slot', 'fanduel_id']].to_csv(index=False).encode(),
           accordion=late_swap)
    target = entered.loc[entered.fanduel_id.eq(SCRATCH), 'slot'].item()
    page.get_by_test_id('stSelectbox').filter(has_text='Entered slot to replace').get_by_role('combobox').click()
    page.get_by_role('option', name=target, exact=True).click()
    button('Compare direct replacements').click()
    expand(late_swap)
    expect(page.get_by_text('Salary and reviewed points as of', exact=False)).to_be_visible()
    expect(button('Find strongest legal lineup')).to_have_count(0)
    direct_packet = download('Download active slate checkpoint', accordion='Execution status and recoverable checkpoint')
    _, reviewed = unpack(direct_packet)
    receipt = json.loads(reviewed['nba_direct_swap_receipt.json'])
    options = csv(reviewed['nba_direct_swap_options.csv'])
    assert receipt['entered_lineup'] == entered[['slot', 'fanduel_id']].to_dict('records')
    assert receipt['started_games'] == [] and receipt['slot'] == target
    assert len(options) == receipt['options'] > 0 and options.out_id.eq(SCRATCH).all()
    for option in options.itertuples():
        replacement = entered.copy()
        replacement.loc[replacement.slot.eq(target), ['fanduel_id', 'salary']] = [option.in_id, option.in_salary]
        assert 60000 - replacement.salary.sum() == option.remaining_salary
        check_roster(replacement, pool, LABELS)

    clock.write_text(POSTTIP.isoformat())
    button('Refresh all research').click()
    expect(button('Generate four lineups')).to_be_disabled()
    expand(late_swap)
    button('Find strongest legal lineup').click()
    swapped = csv(download('Download late-swap candidate', accordion=late_swap))
    steps = csv(download('Download ordered swap instructions', accordion=late_swap))
    locked = set(pool.loc[pool.game.eq('ATL@BOS')].index)
    locked_slots = entered.fanduel_id.isin(locked)
    assert locked_slots.any() and swapped.locked.eq(locked_slots).all()
    assert swapped.loc[locked_slots, 'fanduel_id'].equals(entered.loc[locked_slots, 'fanduel_id'])
    assert SCRATCH not in set(swapped.fanduel_id)
    rebuilt = entered.assign(slot=LABELS).set_index('slot')
    for step in steps.itertuples():
        assert rebuilt.at[step.slot, 'fanduel_id'] == step.out_id
        assert step.out_id not in locked and step.in_id not in locked
        rebuilt.loc[step.slot, ['fanduel_id', 'salary']] = [step.in_id, step.in_salary]
        assert step.remaining_salary == 60000 - rebuilt.salary.sum()
        check_roster(rebuilt.reset_index(), pool, LABELS)
    assert rebuilt.fanduel_id.tolist() == swapped.fanduel_id.tolist()
    expect(page.get_by_test_id('stException')).to_have_count(0)
    context.close()
    print('PASS: mobile exact-name candidates, native CSV, capacity recovery, pre-tip direct replacements and legal ordered late swap')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--chromium', help='Path to a system Chromium executable.')
    parser.add_argument('--fixture-clock', type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.fixture_clock:
        fixture_app(args.fixture_clock)
        return

    from playwright.sync_api import sync_playwright

    with TemporaryDirectory(prefix='dfs-nba-mobile-') as directory, socket.socket() as probe:
        clock = Path(directory) / 'clock.txt'
        clock.write_text(PRETIP.isoformat())
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
        probe.close()
        url = f'http://127.0.0.1:{port}'
        env = {key: value for key, value in os.environ.items() if not key.startswith('DFS_')}
        command = [sys.executable, '-m', 'streamlit', 'run', __file__, '--server.address=127.0.0.1',
                   f'--server.port={port}', '--server.headless=true', '--browser.gatherUsageStats=false',
                   '--', '--fixture-clock', str(clock)]
        with subprocess.Popen(command, cwd=ROOT, env=env) as server:
            try:
                deadline = monotonic() + 20
                while monotonic() < deadline and server.poll() is None:
                    try:
                        with urlopen(f'{url}/_stcore/health', timeout=1) as response:
                            if response.read() == b'ok':
                                break
                    except (URLError, TimeoutError):
                        sleep(.1)
                else:
                    raise RuntimeError('The local Streamlit fixture did not start.')
                with sync_playwright() as playwright:
                    browser = playwright.chromium.launch(executable_path=args.chromium)
                    smoke(browser, url, clock)
            finally:
                server.terminate()


if __name__ == '__main__':
    main()
