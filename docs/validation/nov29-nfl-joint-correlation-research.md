# Nov29 NFL joint correlation research

Previous 0cc209b: all seven workflows passed (46246810287, 46246810246, 46246810215, 46246810333, 46246810231, 46246810286, 46246810226). Executed Python on original archived weekly data, verified input hashes. Fit all component parameters and position method selection on 2025 weeks <=12; residual calibration only weeks13–18 (1153 player-games); 2026 weeks5–11 test 1216 player-games. Prior four completed same-team games, conditional observed positive snaps; offensive subtotal rather than complete scoring. Previously inspected evaluation period, not prospective.

8629 pair observations over 11 relationship categories, 4609 evaluation. Equal-game-weighted calibration covariance; fixed shrinkage rho*n_games/(n_games+30); no test selection. Compare independent, shrunk and raw correlation with identical calibrated marginal mean/variance within each comparison. Gaussian CRPS, 80% interval coverage/score and Brier against 2025 calibration category actual 80th percentile. Same QB-WR calibration rho .296142, shrunk .216104, evaluation unweighted .280517 (369 rows,91 games); QB-TE .201926/.144777/.153928; opposite QB-QB .170093/.097196/.153011; same WR-WR .005610/.004242/.046917; same RB-WR -.003376/-.002539/.032618. Pair estimates do not imply universal constraints. Opp WR-TE correlation reverses sign in test; shrunk model worsens CRPS. 

Trio benchmark uses same calibration player-game residual moments by position and calibrated pair coefficients, PSD check/repair, no unsupported relations after expanding WR-TE categories, no repairs required. 2801 overlapping evaluation trios. Gaussian subtotal distribution evaluated analytically; not a full Monte Carlo lineup simulation. 

| structure | n | 80% coverage independent/correlated | CRPS independent/correlated |
|---|---:|---|---|
| QB+WR+WR same team |354|.7119/.7853|8.30185/8.23580|
| QB+WR+TE same team |508|.7717/.8110|7.05137/7.03947|
| QB stack and WR bringback |955|.7634/.8031|7.23369/7.21887|
| QB stack and bringback involving TE |984|.7846/.8303|6.65614/6.65269|

Coverage closer to .80 in three of four. Correlated CRPS lower in all four; upper event Brier lower in three of four. Game-cluster bootstrap fixed predictions, 2000 draws seed 20261129: CRPS differences and 95% intervals: double WR -.06604 [-.14053,.00271]; double TE -.01190 [-.05851,.03352]; bringback WR -.01482 [-.05834,.02386]; bringback TE -.00345 [-.02994,.02415]. No interval excludes zero. This is descriptive; does not capture calibration uncertainty, repeated players across games or multiplicity. Do not activate or force stacks based on these results.

Exact executed scripts, dependencies, results, pair/trio CSVs and manifest archived permanently /DFS Model 2.0/Historical Research/NFL_Joint_Correlation_Research_Nov29.zip (libfile_849fcdc6ee188191a7aaad4ab149d5a4); archive SHA256 888f088ce89a33c5af7a8a0eadc04592102eee57ed000ab6ca994880c8d29531, private summary e553b41692811df78a75d38497ea34744f709ece. Pair script 712b9ed8e8e1234528c3d84e4d38d01aee14a5db4bf7b5d11b8208a8ca191397; trio script 636d5e66a2a63cf06f7ac2cbe45c63d4de7a0964b315f89070c83fab86fcb5c5; uncertainty script ae0306bf3fef7816a7586fe41de8429bb2f33a82750d5f47080062304d71edef. Repository integration of these exact scripts pending. Next: all-player coherent scenario generation, full eligible pool, point-in-time projections, ownership/duplication evidence and prospective validation. No production scoring, NBA unchanged, MLB deferred.
