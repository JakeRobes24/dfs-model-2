"""Capture documented public SportsDataverse shot charts with verified source digests."""
import argparse
import json
from pathlib import Path

import pyarrow.parquet as pq

from nba_hoopr_history import ASSETS, CURRENT_SEASON, download, release_manifest

ESPN_SHOTS = {
    'shots_2026.parquet': ('espn_nba_shots',4035104,'a3bd6328f99b0e23137e223895e3b3088f8e1f871d49c754e86868893a2bcf9d'),
    'shots_2027.parquet': ('espn_nba_shots',None,None),
}
NBA_SHOTS = {
    'shots_2026.parquet': ('nba_stats_shots',4261369,'d27617bb872c2c94aa8e96ce1edcfc51e11bda5d48155fbeea2c50d2aa764064'),
    'shots_2027.parquet': ('nba_stats_shots',None,None),
}


def capture(output):
    output.mkdir(parents=True,exist_ok=True)
    report = {'research_only':True,'provenance':{},'schemas':{},'errors':{}}
    for source,specs,rolling in (
        ('espn_shots',ESPN_SHOTS,{'shots_2027.parquet'}),
        ('nba_shots',NBA_SHOTS,{'shots_2027.parquet'}),
        ('espn_boxes',ASSETS,CURRENT_SEASON),
    ):
        folder = output/source
        folder.mkdir(exist_ok=True)
        try:
            resolved = release_manifest(specs,current_season=rolling)
            for name, meta in resolved.items():
                key = f'{source}/{name}'
                report['provenance'][key] = download(name,folder,resolved=meta) | meta
                if name.endswith('.parquet'):
                    parquet = pq.ParquetFile(folder/name)
                    report['schemas'][key] = {'columns':parquet.schema_arrow.names,
                                               'rows':parquet.metadata.num_rows}
        except (OSError,ValueError,KeyError) as exc:
            report['errors'][source] = f'{type(exc).__name__}: {exc}'
    (output/'capture-receipt.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))
    if report['errors']:
        raise SystemExit(1)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    capture(parser.parse_args().output)
