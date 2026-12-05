# Nov29 NFL offensive points and interval review

Previous 2df745f: seven workflows passed (46244712980, 46244712983, 46244712961, 46244712958, 46244712969, 46244712971, 46244712988). Corrected injury job 141289123041 verified errors={}, 1342/712 retrospective-only Out designations, prelock_verified=false both seasons.

Executed local Python against exact eight previously archived source files (SHA256 checks). 435 schedule games, 870 team totals, 9208 valid positive offensive snap records, 3746 paired player-game observations (2530 training,1216 test). Four strictly prior completed team games plus opponent histories; require same team and position, explicit observed target participation; prior QB role >=65% snap percentage and >=10 attempts each game. Exclusions: 2697 insufficient team history, 2740 missing focal player prior game, 25 unstable QB role. No missing history zero imputation. Offense subtotal includes pass yards .04, pass TD 4, INT -1, rush/rec yards .1, rush/rec TD 6, receptions .5, reported total fumbles lost -2, two-point conversions 2; excludes return TDs and misc scoring. Reported total fumbles may include nonoffensive events. Not complete contest scoring, no DST/K.

Compare direct four-game mean, recent two-game blend, workload only, prior positional efficiency smoothing only, combined. All tuning only 2025; previous fixed RB/WR/TE opportunity factors used (carry .25 recent share/.5 opponent volume; target 0/.25), QB factors separately fit using volume MAE; shrink component rates toward prior-only position pool excluding focal player. Extras use prior mean. QB passing attempts fit opponent .5, passing rate shrinkage 40 yards,160 TD/INT. QB passing attempts MAE 7.013793->6.296106, yards 61.675862->57.518037, TD 1.048276->.996200, INT .698276->.647624, rushing yards 11.429310->11.257302. Evaluation subtotal:

|Position|Train|Test|Baseline|Efficiency|Both|2025-selected|
|---|---:|---:|---:|---:|---:|---|
|QB|281|145|6.725207|6.476010|6.564348|Both|
|RB|776|307|5.402459|5.306106|5.277526|Efficiency|
|WR|989|498|4.661687|4.584427|4.591528|Both|
|TE|484|266|4.150188|4.060477|4.042883|Both|

Overall baseline 4.982878, efficiency 4.877572, combined 4.879949, 2025-selected 4.887165. Training-selected method improves all four positions, not necessarily lowest 2026 MAE. Direct recent point blend fit zero for all. Same repeatedly inspected 2026 weeks5–11; not prospective validation.

Marginal uncertainty: fit empirical residual quantiles vs normal residual mean/SD from 2025 training sample (also fit weights; NOT out-of-fold). Actual 80% interval coverage empirical/normal QB .7931/.7862, RB .8013/.8502, WR .7952/.8273, TE .7820/.8271. 90% empirical/normal QB .9172/.9172, RB .9088/.9251, WR .9016/.9016, TE .8872/.9060. Empirical 90% interval score lower across all positions, but upper-event Brier (threshold fixed at 2025 actual position 80th percentile) empirical improves QB/TE, normal wins RB/WR; TE upper event overforecasted in both. Coverage alone does not prove accurate ceiling calibration or lineup-level correlations. No simulation engine promotion.

Exact executed scripts, dependency, full result JSONs and 1216 eval pair CSV permanently archived in Library /DFS Model 2.0/Historical Research/NFL_Offensive_Points_Intervals_Nov29.zip (libfile_172d61d42e40819193cc42e9196681f0), archive SHA256 17ab5ab315ad8daf36f684f19d25c74d0929949890e930eb519284ebef900bf8. Private summary 1dde28aaf762a752398d0cc897ebee4a7feb68e4. Exact code archive remains in Library; repository integration pending. Next: out-of-fold calibration, same-game residual dependence/stack covariance, actual joint scenario scoring, eligibility and projection snapshots; no live activation. NBA unchanged, MLB deferred.
