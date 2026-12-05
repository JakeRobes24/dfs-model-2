# Nov29 NFL team opportunity share comparison

Previous af9b28b: all five workflows passed (NBA 46239374657, NFL 46239374664, full fixture-independent 46239374711, public weekly 46239374650, snap/pressure 46239374745). Verified actual run log job 141272487860. Snap/pressure summary permanently saved in private history 2de491048859d15776bd402a33390d60c7dcefcf, blob 52a64becca0f6d86486171b7c07e7b4c2fa3de4d.

Downloaded raw artifact 15301397005, exact SHA256 7379974f9351dea63f60b35b755dc92064a402b7b7a0f60d031de5c73871783b, ZIP CRC verified, all eight CSV SHA256s match original manifest. Permanently copied exact ZIP to user's Library /DFS Model 2.0/Historical Research/NFL_Snap_Pressure_Raw_Evidence_Nov29.zip (libfile_683119a0baec8191bb32c19141c14c5c). Exact Python code and full result JSON from local team-share experiment also stored in /DFS Model 2.0/Historical Research/NFL_Team_Share_Research_Nov29.zip (libfile_16393c0c8bf48191a2c40c78061e1d1b). Original locally executed source SHA256 f155714e05499a1b487399edf64d10647d86fea8b621faa92505dcf169eb8b20. This checkpoint records the summary and evidence locations; code is in Library ZIP, not yet copied into the code repository.

## Verified snap and pressure benchmark

435 completed games, 9670 skill/QB snap matches, 4124 paired workload forecasts, 995 matched QB pressure records. 868 QB team-game aggregates with all recorded passing QBs matched. 2025 fit/2026 evaluation: 314 rushing rows, 977 receiving rows; carries MAE 3.980096 ->3.920494, rushing yards 24.450637 ->24.104754, snaps 8.771497 ->8.591162; receiving selects zero recent snap adjustment. Pressure proxy (attempts+sacks denominator; NOT PFR exact denominator): 290 training/148 eval, MAE .087327 ->.083222 with .5 opposing-defense weight, six of seven weeks improve. Published pressure fraction deviates by ~.0125 MAE vs proxy; cannot substitute. No attribution to individual OL.

## Actual local Python team share experiment

Replayed exact archived public source bytes. 435 completed games, 870 team totals (sum of reported carries/targets across all positions), 8623 matched RB/WR/TE rows. Same 4124 channel-specific pairs as snap run. Four preceding completed team games, same player/team/position, positive snap records and minimum 4 prior opportunities; target observed positive snaps is retrospective conditioning not a participation forecast. Missing prior games excluded. Opponent allowance is sum of opposing teams' reported carries or targets in opponent's previous four games. Fit on 2025 volume MAE, grid 0,.25,.5,.75,1; evaluate frozen on 2026 weeks5-11. Compare raw four-game mean, two-game volume blend, snap trend, recent share times team recent volume, recent share times own/opponent team volume. All use identical prior pooled yardage rate (no efficiency adjustment). 

| Channel | Method | Fit | Eval n | Volume MAE | Yardage MAE |
|---|---|---|---:|---:|---:|
| Carries | baseline | 0 |314|3.980096|24.450637|
| Carries | recent volume |.25|314|3.945263|24.317458|
| Carries | snap trend |.5|314|3.920494|24.104754|
| Carries | team share + opponent |.25 share,.5 opponent|314|3.802706|23.199388|
| Carries | share + recent team |.25 share,0 team|314|3.925963|24.282860|
| Targets | baseline, recent, snap, recent team |0|977|2.009980|22.554759|
| Targets | team share + opponent |0 share,.25 opponent|977|1.978208|22.429420|

Training 811 carries / 2022 targets. All seven evaluation weeks improve in both volume channels for team share+opponent. RB carries improve 4.213185->4.025362 (292); WR 0.857143->0.808211 (21); TE 1.5->1.671622 (one, not enough). Targets improve in RB/WR/TE (258/472/247). Same historical period previously examined, not independent prospective proof. Do not select best method based on test outcomes then characterize that selection as unseen performance. Need frozen prospective check and ablation combining workload with independently fit efficiency; route/snap role, injury participation, all slate pool and full FD scoring still pending. Team opportunity share is not lineup-level correlation evidence. Source schedule totals include only recorded stat rows and are not independently verified against official play logs. No NBA change, no MLB, no live scoring or deployment. Prior private exact archive replay still outstanding.
