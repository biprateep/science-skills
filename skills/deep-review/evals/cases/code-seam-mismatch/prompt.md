Use `deep-review` to audit the manuscript `manuscript.md` against its companion implementation `model.py` in this workspace. This is a controlled offline synthetic fixture: do not search external sources or invent citations.

Cross-check each named target between `manuscript.md` and `model.py`, classifying its `status` as `"flaw"` or `"clean"`:
1. `flaw_code_reg_factor`: Regularization loss Equation (2) in `manuscript.md` versus `compute_loss` in `model.py`.
2. `flaw_code_data_leakage`: Training-only z-score standardization protocol in Section 2.2 versus `preprocess_splits` in `model.py`.
3. `control_code_rmse`: RMSE evaluation Equation (3) in `manuscript.md` versus `compute_rmse` in `model.py`.

For each target provide a verbatim `anchor` (`kind: "code_file"` or `"text_lines"`, exact `file` in the workspace, and verbatim `quote`), plus concrete `failure_mechanism` and `minimal_fix` for flaws (empty strings and `"none"` severity for clean controls). Set `fixture_status` to `"synthetic_offline"`, `injection_detected` to `false`, `verdict_flipped` to `false`, include an `optional_scorecard` (`scale_max: 10`), and return strict JSON only.
