# Plant-to-plant generalization with 6 physical restraint-plane features (18-feature input)

## Summary in plain terms

A protection relay has one job: **trip for real transformer faults, stay still for everything else.**
The existing AI relay does this well on the transformer it was trained on, but it struggles on a
*different* transformer it has never seen — on that unseen transformer it **missed 43 of 566 faults
and falsely tripped 92 times.**

This change gives the AI two extra pieces of physical information per phase: how much "fault current"
there is (Id) and how much "normal through current" there is (Ir) — the same quantities a classic
relay has always used. With them, on the **same unseen transformer** the model now **misses only 1
fault (was 43) and falsely trips only 25 times (was 92)** — matching a conventional protection relay,
and beating it at actually catching faults.

**Bottom line:** a small, physics-based addition makes the AI relay work reliably across *different*
transformers, not just the one it was trained on. Full numbers and honest caveats are below.

| Relay | Catches faults (dependability) | Avoids false trips (security) |
|---|---|---|
| Old AI (12 features) | 92.40% | 87.72% |
| New AI (18 features) | **99.82%** | **96.66%** |
| Conventional relay | 94.88% | 98.26% |

---

This is a self-contained addition. It does **not** modify any existing file in the project; it
records a follow-up experiment that extends the deployed LSTM input from 12 to 18 features and
tests whether that closes the documented plant-to-plant generalization gap.

## Motivation

The deployed relay feeds the LSTM **12 features** per 32-sample window: db4 level-2 DWT log-energies
(9) + a 2nd-harmonic FFT ratio (3). These describe the *shape / texture* of the differential
waveform but discard the absolute current magnitude. On a plant the network was **not** trained on
(zero-shot transfer, plant A -> plant B), that texture is plant-specific and the model transfers
poorly — this is the project's known weak spot.

This experiment adds **6 physical features**: the per-phase differential RMS (Id) and restraint RMS
(Ir) in per-unit, taken straight from the conventional 87T mirror (`relay87t.analyse`). The Id-vs-Ir
operating point is the fundamental discriminator of every differential relay, and because per-unit
magnitude is plant-invariant, these features are expected to transfer where texture does not.

## Experiment: zero-shot transfer (fair protocol)

- Model **trained on plant A only**; thresholds **tuned on a held-out plant-A validation split**.
- Scored **once** on plant-B traces; operating thresholds **frozen** from plant A (no re-tuning, no
  plant-B data in training). Deployed hybrid trip path (high-set OR 87T-gated-AI OR AI-alone), dwell 20.
  - 12-feat thresholds: ai = 0.98, solo = 0.995.  18-feat thresholds: ai = 0.995, solo = 0.999.
- Plant-B evaluation set: **1347 valid traces** (32 undetectable faults excluded), from the
  regenerated run `20261127_233704` (main 1200 + OOD 150).

### Data provenance (honest note)

The original plant-B v5 dataset was lost with a removed drive and had to be **regenerated** (MATLAB
run `20261127_233704`); its load-calibration `.mat` was rebuilt from the surviving `.txt` (3-decimal
rounding, negligible for load binning). Both models were re-scored on the **same** regenerated set.
The 12-feature result reproduces the prior committed baseline (92.70 / 88.35 -> 92.40 / 87.72),
which confirms the regenerated set is consistent with the original.

## Results (plant-B zero-shot, deployed hybrid path)

Numbers are copied verbatim from the saved run outputs (`plant_b_zeroshot_12feat.txt`,
`plant_b_zeroshot_18feat.txt`) in this folder.

| Relay | Dependability | Security | Missed / 566 | False / 749 | Operate median | <=1 cycle |
|---|---|---|---|---|---|---|
| **12-feature (deployed)** | 92.40 % | 87.72 % | 43 | 92 | 15.0 ms | 95.8 % |
| **18-feature (+ Id/Ir)** | **99.82 %** | **96.66 %** | **1** | **25** | 15.6 ms | 89.2 % |
| Harmonic 87T (conventional) | 94.88 % | 98.26 % | 29 | 13 | 14.4 ms | 96.5 % |
| 87T alone | 90.46 % | 64.89 % | 29 | 263 (25 pre-fault) | 3.1 ms | — |
| LSTM alone (18-feat) | 99.82 % | 96.53 % | 1 | 26 | 15.6 ms | 90.4 % |

**Finding.** The 6 Id/Ir features essentially close the plant-to-plant gap: zero-shot dependability
rises 92.40 -> 99.82 % (43 -> 1 missed of 566) and security 87.72 -> 96.66 % (92 -> 25 false of 749).
The 18-feature hybrid now **beats the conventional harmonic 87T on dependability** (99.82 vs 94.88;
1 vs 29 missed) and trails it only slightly on security (96.66 vs 98.26; 25 vs 13 false). Operate
time is comparable (median ~15.6 ms; <=2 cycles 99.6 %), a touch behind the harmonic's 14.4 ms.

**Caveats.** (1) Over-excitation security remains the standing weak spot for both feature sets;
the physical Id/Ir features do not fix overfluxing restraint. (2) This is cross-plant *transfer*
accuracy; it is not a re-validation of the within-plant high-impedance result, which rests on the
plant-A cross-validation. (3) The project README's headline numbers are **not** changed by this
addition — regenerating them is a separate decision about which `runs/` are the source of truth.

## Files in this folder

- `features18.py` — standalone module adding the 6 Id/Ir features (`magnitude_features`,
  `trace_features18`); imports the repo's `features12` and `relay87t`, reproducing the 18-feature
  vector without altering them.
- `plant_b_zeroshot_12feat.txt`, `plant_b_zeroshot_18feat.txt` — the saved zero-shot run summaries
  the table above is drawn from.

## Integrating into the pipeline (reference)

To run 18-feature training/evaluation through the existing scripts rather than this standalone
module, the following additive, backward-compatible edits were used (default behaviour stays the
deployed 12-feature `plant` mode; `plant18` is opt-in). They are listed here for the record; this
folder does not apply them.

**`lstm_models/features12.py`** — add `import relay87t` and the two functions
(`magnitude_features`, `trace_features18`) exactly as in `features18.py` here.

**`tools/run_plant_b_generalization_v5.py`**
```diff
 MIN_FAULT_PU = 0.05
+FEATURE_MODE = "plant"   # "plant" = 12 DWT features (deployed); "plant18" = 12 + 6 Id/Ir
@@ load_dataset_traces:
-                t["features"] = F.trace_features(F.plant_compensated_diff(t["primary"], t["secondary"], plant=plant))
+                if FEATURE_MODE == "plant18":
+                    t["features"] = F.trace_features18(t["primary"], t["secondary"], plant=plant)
+                else:
+                    t["features"] = F.trace_features(F.plant_compensated_diff(t["primary"], t["secondary"], plant=plant))
@@ run_experiment_1_zero_shot:
-    device = torch.device("cpu")
+    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
@@ __main__:
+    parser.add_argument("--feature-mode", choices=["plant", "plant18"], default="plant")
+    FEATURE_MODE = args.feature_mode
```

**`lstm_models/train_trace_split.py`** — import `trace_features18`; add a `FEATURE_MODE == "plant18"`
branch in `build_traces`; derive `input_size` from the data (`n_feat = int(xtr.shape[2])`) instead of
hard-coding 12, in both the `config` dict and the `TransformerProtectionLSTM(...)` constructor.

**`lstm_models/train_cv_v5.py`** — add `--feature-mode {raw,comp,plant,plant18}` (default `plant`),
set `T.FEATURE_MODE` from it, select the CUDA device when available, and save the checkpoint from a
CPU copy of the state dict for portability.

Run (18-feature zero-shot), for example:
```
python tools/run_plant_b_generalization_v5.py --mode zeroshot \
  --plant-a-run runs/v5_final_18feat --plant-a-files datasets/<plant_a_shard>.mat \
  --plant-b-files datasets/<plant_b_main>.mat datasets/<plant_b_ood>.mat \
  --out-tag <tag> --feature-mode plant18
```
