# Plan V5-DAR - follow-up to the AI-rescue audit (D-AR)

> **STATUS: CLOSED (2026-11-13). Do not resume this plan.** All steps are done and merged into `paper_epsr/main.tex`: Step 0 (local reproduction), Step 1 (D-AR on OOD and plant B, with the 2026-11-12 01:10 correction), Step 2 (raw-current ablation), D-RAW2 (final raw model, transfer, tuned-87T comparison), Step 3 (paper text), then review rounds 2-6 (Check 2 correction, pseudo-replication fix: every plant-A CV paired test is now first-repetition only, wording, seed / AI-alone-threshold diagnostic). Citations were resolved on 2026-11-13 (see `paper_epsr/REFERENCES_TO_VERIFY.md`).
> **Superseded statements below:** the pooled-over-seeds p-values quoted in this file (and the bullet "CNN / GRU / ANN / RF hybrids rescue significantly more") are pseudo-replicated. After the Round 4 first-repetition correction only the 1D-CNN rescue difference stays significant, and the raw-vs-DWT and raw-vs-tuned-87T differences on plant-A CV are not significant. The dated entries in `IMPLEMENTATION_PLAN.md` (2026-11-12 / 2026-11-13) are authoritative.
> **Open items (each needs its own pre-registered plan, not this one):** a more stable AI-alone threshold selection (fixed protocol value, larger validation split or seed ensembles); a multi-seed check of the plant-B raw-vs-DWT security difference (currently one trained model per front-end).

Written 2026-11-12 00:10 (Asia/Dhaka), after the D-AR entries of 2026-11-11 22:58 (protocol) and 23:18 (result) in `IMPLEMENTATION_PLAN.md`.
Read those two entries first. This file is the work order. `IMPLEMENTATION_PLAN.md` stays the dated progress log.

## What D-AR established (from `runs/20261111_dar_ai_rescue/dar_report.txt`, do not retype these numbers anywhere)
- Two mechanisms inside the hybrid:
  - **Timing rescue:** the LSTM vetoes the 87T inrush vote, then confirms the fault after onset (Stress_FaultInInrush, gate path).
  - **Sensitivity rescue:** the AI-alone path trips internal faults whose Id never reaches the 0.30 pu pickup.
- Against the validation-tuned harmonic 87T (extended grid) the totals are equal. The two relays win on different physics: the learned relay on faults that coincide with inrush, the tuned relay on low-current faults.
- The AI-alone confidence of a rescue and of a false alarm overlaps (persistence AUC < 0.80).
- On the same DWT features, CNN / GRU / ANN / RF hybrids rescue significantly more 87T-missed faults than the deployed LSTM.

## Rules for this session (in addition to CLAUDE.md)
1. **CLAUDE.md says "resume the first open V4 step". For this session, this file overrides that pointer.** The V4 rules still apply.
2. **Pre-register before running.** Every step that produces a new result has its hypotheses and decision rules in this file (written before any of its numbers existed). Copy them into a dated `IMPLEMENTATION_PLAN.md` entry *before* running the step. Never edit a hypothesis after seeing a result. If a fill-in detail is missing, write the fill in the log first, then run.
3. **No hand-typed numbers.** Every number in a .tex file, table or macro comes from a saved result file through a generator script.
4. **Nothing is tuned on test data, OOD or plant B.** Deployed thresholds stay as they are (plant-A final model 0.9950 / 0.9980, dwell 20). The A4 sweep in D-AR is descriptive only. Do not propose a "better" threshold or dwell from it.
5. **Environment.** Use the Python interpreter and `PYTHONPATH` that `run_v5_cv.sh` / `run_n4_nn.sh` use. Only one MATLAB at a time (none is needed here). Keep RAM within the CLAUDE.md limits. Back up any file before changing it.
6. **Git.** Commit locally after each step. Do not push. No trace of Claude: no Claude author, no Co-Authored-By or Claude-Session lines, no mention of Claude in messages.
7. **Stop and ask the author** where this file says STOP. Also stop whenever a reproduction check fails.

---

## Step 0 - Reproduce D-AR on this machine (no new result; ~20 min)
D-AR ran in a cloud copy of the staged files. Its probability cache did not reach the PC.
1. `python tools/dar_ai_rescue_audit.py probs` (writes `runs/20261111_dar_ai_rescue/probs_cache.npz`, ~15 min CPU).
2. Copy the committed `dar_report.txt` to `dar_report_cloud.txt`, then run `python tools/dar_ai_rescue_audit.py analyse`.
3. Diff `dar_report.txt` against `dar_report_cloud.txt`. Pass = identical, or differences only in the last printed digit of a median / AUC caused by float noise. A0 must say 9996 / 9996. Every count (rescues, cells, McNemar discordant pairs, sweep missed / false) must be identical.
   - **Fail = STOP**, log the diff, ask the author.
4. Extend `dar_results.json` (code change only, no new analysis) so the paper generator can read every number the D-AR wording needs:
   - A2 per-group medians (Id_max, margin, binding counts, below-pickup counts);
   - A3 run-length / margin / operate-time statistics;
   - the hypothesis outcomes;
   - the Rf range and median of the 177 "LV solid" faults the 87T never trips;
   - the count of solid-family traces with Rf >= 1.5 ohm and fault_pu < 0.3.

   Re-run `analyse` and confirm `dar_report.txt` is unchanged apart from any new lines.
5. Log entry + commit `tools/dar_ai_rescue_audit.py`, `runs/20261111_dar_ai_rescue/` except `probs_cache.npz` (check `.gitignore`; it is about 54 MB).

## Step 1 - D-AR on the OOD set and on plant B zero-shot (descriptive; no training; ~1 h)
**Why:** the plant-B zero-shot false trips come almost entirely through the AI-alone path (`runs/20261029_v5_plant_b_zeroshot/trip_path_check.json`). D-AR's tools can show whether that is the same "low-current rescue vs. external-fault false alarm" picture or something else. That turns the plant-B transfer weakness into an explained limitation.

**Design (fixed now):**
- Add `--set {cv,ood,plantb}` to `tools/dar_ai_rescue_audit.py`. For `ood` and `plantb`: one model, `runs/20261029_v5_final/transformer_protection_lstm_best.pth`, deployed thresholds from `runs/20261029_v5_final/decision_*.txt`, dwell 20.
- Traces: the same caches / files the earlier scoring used. OOD: `runs/20261029_v5_final/traces_cache_ood.npz` and `datasets/StressDataset_v5OOD_20261028_205712.mat`. Plant B: the zero-shot set of `tools/run_plant_b_generalization_v5.py` / `tools/build_plantb_trace_cache.py`, with `relay87t.analyse(..., plant="B")` for the operating point.
- A0 gate per set: recomputed decisions must equal the saved per-trace decisions of that set on >= 99.9 % of rows (find the saved rows in the run directories; if none are saved per trace, reproduce the saved aggregate dependability / security / false-trip count exactly instead and log which check was used). Fail = STOP.
- R1 = 87T alone (recompute with the same mirror). R2 = tuned harmonic 87T, extended grid, setting frozen as in D-X2 (`tools/dx2_tuned_harmonic_ood_plantb.py`): add a `--dump-rows` option that writes per-trace rows. The setting must not change. Its aggregate must equal `dx2_tuned_harmonic_ood_plantb.txt` exactly, or STOP.
- Analyses A1, A2, A3, A5, A6 as in D-AR. A4 (sweep) and A7 (ablation) are not run on these sets. A4 would be tuning-adjacent; A7 has no saved rows.
- Outputs `runs/20261112_dar_ood/`, `runs/20261112_dar_plantb/`. Report with Wilson intervals; n is small on OOD (~150 faults), so no significance claims there.

**Hypotheses (written now, before any of these numbers exist):**
- **H-AR6:** on both sets, >= 90 % of the sensitivity rescues (87T never trips, hybrid correct via AI-alone) have Id below the pickup on every phase. The mechanism transfers even if the accuracy does not.
- **H-AR7:** on plant B, the AI-alone false trips are external faults with CT saturation or solid external faults (>= 80 % of them), as on plant-A CV. Their median longest run above tau_solo is >= 100 samples (sustained, not spikes).
- **H-AR8:** on both sets, no single quantity separates AI-alone rescues from AI-alone false alarms with AUC >= 0.80 *except* D1 energy (the size-of-event confound seen on the CV).

**Decision rules (fixed now):**
1. If H-AR6 holds on plant B, the paper's transfer limitation is worded as "the AI-alone path keeps its low-current sensitivity on plant B but loses its security against external faults with CT saturation". Otherwise the wording reports the measured mechanism split without that sentence.
2. Whatever A6 shows, no new trip rule or veto is proposed in this paper. A D1-energy-based veto, if it looks good, goes to "future work" with the confound stated.
3. All results are labelled "post-hoc mechanism analysis, final model scored once".

## Step 2 - Raw-current LSTM ablation ("is the DWT front-end needed?") - STOP: run only if the author says go (~2-3 h GPU / longer on CPU)
**Why:** the obvious reviewer question. Table B already covers "DWT features + other classifiers". The missing row is "same LSTM, no DWT".

**Design (fixed now, nothing to choose after seeing results):**
- Input: plant-compensated per-unit differential current, the same signal the DWT features are computed from (`features12.plant_compensated_diff`, 3 channels). No extra normalization.
- Receptive field and decision timing identical to the deployed pipeline. The deployed decision at sample s uses samples s-62 .. s (32 feature rows x 32-sample DWT window: rows start..start+31 use samples start+1..start+63). The raw model therefore sees a sequence of 63 samples x 3 channels ending at the decision sample s. Assert this equality in code against `train_trace_split.decision_sample` before training.
- Same architecture class (`TransformerProtectionLSTM`, input_size 3, hidden 64, 2 layers, the deployed dropout), same training routine and budget as `train_cv_v5.py` (batch 256, lr 1e-3, weight decay 1e-4, 25 epochs max, patience 5, train stride 8, onset+8 labels). Same folds and seeds (`lstm_models/baselines/cv.py` folds, `check_folds_match_reference`). Same plateau threshold rule for the AI and AI-alone thresholds on each fold's validation traces. Same relay logic.
- New file `lstm_models/train_cv_raw.py` (import the existing functions; do not edit `train_trace_split.py`). Build a raw-input cache `runs/20261112_raw_lstm_cv/raw_cache.npz` from the 5 plant-A v5 files, matched to the CV cache order by fingerprint; assert the order and count (3,332) match `runs/20261029_v5_cv5_seeds/traces_cache.npz`.
- Output `runs/20261112_raw_lstm_cv/` in the same row format as `fold*/result.json` (all four variants).
- Statistics: exact McNemar on (seed, fold, trace), raw-LSTM hybrid vs deployed hybrid, three tests (dependability, security, rescue rate on the D-AR sensitivity-missed set), Holm over 3. Also report standalone ("LSTM alone") rows descriptively.

**Hypothesis (written now):**
- **H-AR9:** the raw-current LSTM hybrid is significantly less dependable than the deployed DWT-LSTM hybrid (by >= 2 pt) and not significantly more secure.

**Decision rules (fixed now):**
1. Significantly worse on dependability and not better on security: the paper states "the DWT front-end contributes <measured> pt of dependability at equal security".
2. Not significantly different on either: the paper states "the DWT front-end is not shown to be necessary on this bench". The DWT is then justified only by cost / latency, if at all.
3. Significantly better on >= 1 metric and not worse on the other: report it plainly ("a raw-current LSTM matches or beats the DWT-LSTM"). It goes into the abstract-level discussion, and the author decides the framing. No re-tuning of the raw model in either direction.
4. Training failure (validation AUC < 0.95 on any fold): report as measured, with no extra epochs or learning-rate changes. One rerun is allowed only for a crash, never for a bad score.

## Step 3 - Paper text and figures (no new result)
1. `tools/build_paper_macros_v5.py`: add `\DAR...` macros read from `runs/20261111_dar_ai_rescue/dar_results.json` (and from the Step 1 / Step 2 result files, if those steps ran). No number typed by hand.
2. Figures: copy `fig_dar_operating_point.png` and `fig_dar_tradeoff.png` to the folder the paper already uses for figures (find it in `paper_epsr/main.tex`). Regenerate them from the script if the paper needs PDF/EPS or a different size; do not edit images by hand.
3. Draft one Discussion paragraph (about 150 words) in `paper_epsr/dar_paragraph_draft.tex` using only macros, built on the "Wording supported by these numbers" sentence of the 23:18 log entry. Plus, if Step 1 ran, one sentence for the transfer limitation per its decision rule 1. Plus, if Step 2 ran, one sentence per its decision rule.
4. **STOP: the author approves the paragraph before it goes into `main.tex`.** Do not touch the approved abstract (D-N8b) unless Step 2 rule 3 fires. Then propose the change and wait.
5. Compile check of `main.tex` with the new macros (stand-alone if the full build is slow). Log + commit.

## Not in scope (decided now)
- Changing deployed thresholds or dwell, or adopting a D1-energy veto: would need a new pre-registered, validation-only experiment and re-running every downstream result. Future work.
- Retraining the deployed model or switching it to CNN / GRU: the deployed / closed-loop configuration stays the LSTM (see the 2026-11-03 entries).
- Any new MATLAB simulation.
