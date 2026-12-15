# November 30 NBA season-scale acquisition and role transfer

Predecessor 604af8f25020f77358376b0c4bcabe6d6975de5e passed all eight workflows including SportsDataverse capture run 46465932368, artifact 15400033930. Downloaded ZIP SHA256 f55b6febeefac3ca880d0dc88b06f2a9511dee849ee40eb6d411a1ec6b27ec89; integrity and all four pinned source digests independently checked locally. Permanently preserved in Library /DFS Model 2.0/Historical Research/NBA_SportsDataverse_History_Nov30.zip (libfile_6d9f7fbd8d8c8191b16b0567c4a503f2). ESPN identities remain distinct from official NBA IDs.

| Season ending | Final games | Reconciled games | Played rows | Explicit DNP | Six-game matched replay |
|---|---:|---:|---:|---:|---:|
| 2026 |1235|1185|25698|5347|10394|
| 2027 through Nov29 |296|293|6518|1224|2462|

53 final games fail reconciliation; 320 prior team windows blocked. No incomplete box imputation. Earlier season fit selects 25% latest-two minutes and 75% six-game minutes, zero extra latest-two rate. 2,462 held-out observations over 28 dates: equal-date minutes MAE 4.4110→4.3724, FD MAE 8.0619→8.0472; fixed adaptive minutes 4.3934 and FD 8.0567. Modest, conditional on playing; not live reviewed policy, no production changes.

## Additional executed role comparison

Require six consecutive earlier verified same-team games with at least two starts and two bench appearances. 1,358 prior season fit, 290 later observations across 154 games and 28 dates. Control uses fitted minutes recency and six-game FD/min. Earlier season selects 25% role weight for last-game role persistence and 75% for perfect-role diagnostic. Last role persists in 77.24% of held-out cases.

| Equal-date MAE | Control | Last-role persistence | Perfect target role diagnostic |
|---|---:|---:|---:|
| All minutes |4.5331|4.4777|4.3585|
| All FD |7.3605|7.3071|7.0833|
| Role changes (66) minutes |5.0584|5.3080|4.7140|
| Role changes FD |7.4974|7.6570|6.7923|

Target role is the postgame recorded outcome, used ONLY for the explicitly labeled perfect-information diagnostic, not a valid historical pre-lock forecast. Role-change subgroup is hindsight-defined. Historical persistence worsens actual role changes; preserve for research, collect independently timed official roles before any live conditional forecast. Same holdout as immediately preceding recency study and partly overlaps previously examined current dates, so not fresh prospective evidence.

Three local tests passed. Exact executed Python script, tests, matched rows and summary saved in Library /DFS Model 2.0/Historical Research/NBA_SportsDataverse_Role_Transfer_Nov30.zip (libfile_dee80b2bb1048191b9f47c960ce496e3, SHA256 54beb616fc3e64e0f94423ad99b2e09312d965a35e8b56cfcc53864d99fb1568). Run python nba_hoopr_role_transfer.py ORIGINAL.zip --output summary.json. [Private numerical and acquisition evidence](https://github.com/JakeRobes24/dfs-model-2-history/blob/1dc64e3bae9f21566bb718848c2750e4155169ac/research-evidence/2026-11-30/nba-hoopr-acquisition-and-role-transfer.json). Registry 55 unchanged. New CI pending. No production deployment or MLB.
