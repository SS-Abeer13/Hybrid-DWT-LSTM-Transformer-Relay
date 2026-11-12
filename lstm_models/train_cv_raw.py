"""D-AR Step 2: Raw-current LSTM ablation ("is the DWT front-end needed?").

Modes:
  cv:    Grouped 5-fold CV across 3 seeds on Plant A (matching Phase 2).
  final: Train once on Plant A (matching train_cv_v5 cmd_final), score once on
         Plant A OOD and Plant B zero-shot, and run paired McNemar tests against
         the DWT hybrid (Holm over 4) and against the tuned harmonic 87T on the
         Plant A CV common set (Holm over 2). Pre-registered protocol D-RAW2.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
from scipy.stats import binomtest
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import StratifiedKFold, train_test_split

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lstm_models"))
sys.path.insert(0, str(ROOT / "tools"))

import relay87t  # noqa: E402
import stress_dataset  # noqa: E402
import train_trace_split as T  # noqa: E402
from coverage_report_v5 import group_of  # noqa: E402
from features12 import plant_compensated_diff, trace_features  # noqa: E402
from stress_dataset import load_traces  # noqa: E402
from train_cv_v5 import MIN_FAULT_PU, VARIANTS, annotate, summarise, wilson  # noqa: E402
from v3_checks import relaxed_ok_trace  # noqa: E402

DEFAULT_FILES_A = [
    Path("datasets/StressDataset_v5_20261028_162333.mat"),
    Path("datasets/StressDataset_v5Only_20261028_232627.mat"),
    Path("datasets/StressDataset_v5Only_20261028_233305.mat"),
    Path("datasets/StressDataset_v5Only_20261028_234041.mat"),
    Path("datasets/StressDataset_v5Only_20261029_111722.mat"),
]
DEFAULT_FILES_B = [
    Path("datasets/StressDataset_PlantBv5_20261028_212041.mat"),
    Path("datasets/StressDataset_PlantBv5Only_20261029_111005.mat"),
    Path("datasets/StressDataset_PlantBv5Only_20261029_111251.mat"),
]
DEFAULT_OOD = Path("datasets/StressDataset_v5OOD_20261028_205712.mat")

SEEDS = (20261021, 20261022, 20261023)
SEQ_RAW = 63  # Raw window length: samples s-62 .. s (63 samples x 3 channels)


def configure(args) -> None:
    T.DWELL = getattr(args, "dwell", 20)
    T.FEATURE_MODE = "plant"
    T.THRESHOLD_MODE = "plateau"
    T.DEP_TOLERANCE = getattr(args, "dep_tolerance", 0.0)
    T.SEC_TOLERANCE = getattr(args, "sec_tolerance", 1.0)
    T.category = group_of


def build_raw_cache(root: Path, files: list[Path], ref_cache_path: Path, raw_cache_path: Path) -> list[dict]:
    """Build or load raw differential current cache matching ref cache order and count."""
    if raw_cache_path.is_file():
        print(f"Loading cached raw traces from {raw_cache_path}", flush=True)
        return list(np.load(raw_cache_path, allow_pickle=True)["traces"])

    print(f"Loading reference cache from {ref_cache_path}...", flush=True)
    ref_traces = list(np.load(ref_cache_path, allow_pickle=True)["traces"])
    assert len(ref_traces) == 3332, f"Expected 3332 traces in ref cache, found {len(ref_traces)}"

    ref_fps = {t["fingerprint"]: i for i, t in enumerate(ref_traces)}
    raw_map = {}

    for f in files:
        f_path = root / f if not f.is_absolute() else f
        print(f"Loading traces from {f_path.name}...", flush=True)
        file_traces = load_traces(f_path)
        for t in file_traces:
            fp = t["fingerprint"]
            if fp in ref_fps and fp not in raw_map:
                plant = t.get("plant", "A")
                diff = plant_compensated_diff(t["primary"], t["secondary"], plant=plant).astype(np.float32)
                raw_map[fp] = diff

    print(f"Mapped {len(raw_map)} / {len(ref_traces)} raw traces.", flush=True)
    assert len(raw_map) == 3332, f"Failed to match all fingerprints: {len(raw_map)} != 3332"

    raw_traces = []
    for i, ref_t in enumerate(ref_traces):
        fp = ref_t["fingerprint"]
        t_new = {k: v for k, v in ref_t.items() if k != "features"}
        t_new["raw_diff"] = raw_map[fp]
        t_new["undetectable"] = bool(t_new["should_trip"] and np.isfinite(t_new.get("fault_pu", np.nan)) and t_new["fault_pu"] < MIN_FAULT_PU)
        raw_traces.append(t_new)

    assert len(raw_traces) == 3332
    for i in range(3332):
        assert raw_traces[i]["fingerprint"] == ref_traces[i]["fingerprint"], f"Fingerprint mismatch at {i}"
        assert raw_traces[i]["raw_diff"].shape[1] == 3, f"Expected 3 channels at {i}"

    raw_cache_path.parent.mkdir(parents=True, exist_ok=True)
    print(f"Saving raw cache to {raw_cache_path}...", flush=True)
    np.savez_compressed(raw_cache_path, traces=np.array(raw_traces, dtype=object))
    print("Raw cache saved successfully.", flush=True)
    return raw_traces


def assert_timing_and_receptive_field(traces: list[dict]) -> None:
    """Assert receptive field and decision timing equality against train_trace_split.decision_sample."""
    print("Asserting receptive field and decision timing equality against train_trace_split...", flush=True)
    for idx in [0, len(traces) // 2, len(traces) - 1]:
        t = traces[idx]
        diff = t["raw_diff"]
        diff_slice = diff[1:]
        raw_wins = np.lib.stride_tricks.sliding_window_view(diff_slice, SEQ_RAW, axis=0)
        n_wins = len(raw_wins)
        starts = np.arange(n_wins)
        ds = T.decision_sample(starts)
        assert np.array_equal(ds, starts + 63), f"Decision sample mismatch: {ds} vs {starts + 63}"
        dwt_starts = T.window_starts(n_wins + T.SEQ - 1, stride=1)
        assert np.array_equal(starts, dwt_starts), f"Window starts mismatch: {len(starts)} vs {len(dwt_starts)}"
    print("Assertion passed: raw window (63 samples x 3 channels) ends exactly at decision_sample(s).", flush=True)


def make_windows_raw(traces: list[dict], ids: list[int], stride: int) -> tuple[np.ndarray, np.ndarray]:
    xs, ys = [], []
    for i in ids:
        t = traces[i]
        diff_slice = t["raw_diff"][1:]  # (T-1, 3)
        wins = np.lib.stride_tricks.sliding_window_view(diff_slice, SEQ_RAW, axis=0)  # (N, 3, 63)
        s = np.arange(0, len(wins), stride)
        lab = T.window_labels(t, s)
        keep = lab >= 0
        xs.append(wins[s[keep]].transpose(0, 2, 1))  # (K, 63, 3)
        ys.append(lab[keep])
    return np.concatenate(xs).astype(np.float32), np.concatenate(ys).astype(np.float32)


@torch.no_grad()
def window_metrics(model: nn.Module, x: np.ndarray, y: np.ndarray, device: torch.device) -> dict:
    model.eval()
    p = np.concatenate([torch.sigmoid(model(torch.from_numpy(x[b:b + 8192]).to(device))).cpu().numpy() for b in range(0, len(x), 8192)])
    return {"auc": float(roc_auc_score(y, p)), "acc_at_0_5": float(np.mean((p >= 0.5) == (y == 1)))}


def train_raw(traces: list[dict], split: dict[str, list[int]], args, device: torch.device, seed_k: int) -> tuple[nn.Module, dict, list]:
    xtr, ytr = make_windows_raw(traces, split["train"], args.train_stride)
    xva, yva = make_windows_raw(traces, split["val"], args.train_stride)
    print(f"Windows: train {len(ytr)} ({ytr.mean():.1%} trip) | val {len(yva)} ({yva.mean():.1%} trip)", flush=True)
    config = {
        "input_size": 3, "hidden_size": 64, "num_layers": 2, "dropout": 0.22137852035542321, "bidirectional": False,
        "sequence_length": SEQ_RAW, "batch_size": args.batch_size, "learning_rate": args.lr, "weight_decay": 1e-4,
        "seed": seed_k, "feature_mode": "raw_plant_compensated_diff", "split": "by-trace (deduplicated)",
        "labels": f"onset+{T.ONSET_MARGIN} samples"
    }
    model = T.TransformerProtectionLSTM(3, 64, 2, config["dropout"], False).to(device)
    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)
    pos_weight = torch.tensor([(1 - ytr.mean()) / ytr.mean()], device=device)
    loss_fn = nn.BCEWithLogitsLoss(pos_weight=pos_weight)
    xt, yt = torch.from_numpy(xtr), torch.from_numpy(ytr)
    best, stale, history, state = -1.0, 0, [], None
    for epoch in range(1, args.epochs + 1):
        model.train()
        perm = torch.randperm(len(yt))
        losses = []
        t0 = time.time()
        for b in range(0, len(perm), args.batch_size):
            idx = perm[b:b + args.batch_size]
            opt.zero_grad(set_to_none=True)
            loss = loss_fn(model(xt[idx].to(device)), yt[idx].to(device))
            loss.backward()
            nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
            losses.append(loss.item())
        m = window_metrics(model, xva, yva, device)
        history.append({"epoch": epoch, "train_loss": float(np.mean(losses)), **{f"val_{k}": v for k, v in m.items()}})
        print(f"Epoch {epoch:02d} loss {np.mean(losses):.4f} | val AUC {m['auc']:.4f} acc {m['acc_at_0_5']:.4f} | {time.time() - t0:.0f}s", flush=True)
        if m["auc"] > best + 1e-4:
            best, stale = m["auc"], 0
            state = {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
        else:
            stale += 1
            if stale >= args.patience:
                print(f"Early stopping at epoch {epoch} (best val AUC: {best:.4f})", flush=True)
                break
    model.load_state_dict(state)
    config["best_validation_window_auc"] = best
    return model, config, history


@torch.no_grad()
def stream_probs_raw(model: nn.Module, raw_diff: np.ndarray, device: torch.device, batch: int = 4096) -> np.ndarray:
    model.eval()
    diff_slice = raw_diff[1:]
    win = np.lib.stride_tricks.sliding_window_view(diff_slice, SEQ_RAW, axis=0).transpose(0, 2, 1)
    out = []
    for b in range(0, len(win), batch):
        chunk = torch.from_numpy(np.ascontiguousarray(win[b:b + batch])).to(device)
        out.append(torch.sigmoid(model(chunk)).cpu().numpy())
    return np.concatenate(out)


def tune_variant(traces, val_ids, probs, variant: str):
    if variant == "87T alone":
        return 0.5, None
    T.GATE87T = variant != "LSTM alone"
    T.SOLO_THR = None
    thr = T.tune_threshold(traces, val_ids, probs)
    solo = T.tune_solo(traces, val_ids, probs, thr) if variant == "Hybrid + AI-alone path" else None
    T.SOLO_THR = None
    return thr, solo


def rows_for(traces, ids, probs, variant: str, thr: float, solo) -> list[dict]:
    T.GATE87T = variant != "LSTM alone"
    T.SOLO_THR = solo if variant == "Hybrid + AI-alone path" else None
    pr = probs
    if variant == "87T alone":
        pr = {i: np.ones(len(probs[i]), dtype=np.float32) for i in ids}
        thr = 0.5
    rep = T.relay_report(traces, ids, pr, thr)
    for r in rep["rows"]:
        r["variant"] = variant
    return rep["rows"]


def run_single_seed_cv(traces: list[dict], args, run_dir: Path, seed: int, device: torch.device) -> dict:
    names = np.array([t["scenarioName"] for t in traces])
    idx = np.arange(len(traces))
    strat = names.copy()
    for c, n in zip(*np.unique(names, return_counts=True)):
        if n < args.folds:
            strat[names == c] = "_small"
    skf = StratifiedKFold(n_splits=args.folds, shuffle=True, random_state=seed)
    all_rows = {v: [] for v in VARIANTS}
    fold_summ = []
    t_all = time.time()
    for k, (tr_all, te) in enumerate(skf.split(idx, strat), 1):
        fdir = run_dir / f"fold{k}"
        if (fdir / "result.json").is_file():
            res = json.loads((fdir / "result.json").read_text(encoding="utf-8"))
            for v in VARIANTS:
                all_rows[v] += res["rows"][v]
            fold_summ.append(res["summary"])
            print(f"seed {seed} fold {k}: done, skipping", flush=True)
            continue
        fdir.mkdir(parents=True, exist_ok=True)
        trainable = [i for i in tr_all if not traces[i]["undetectable"]]
        st = strat[trainable].copy()
        for c, n_c in zip(*np.unique(st, return_counts=True)):
            if n_c < 4:
                st[st == c] = "_small"
        if (st == "_small").sum() == 1:
            st[st == "_small"] = st[0]
        tr, va = train_test_split(np.array(trainable), test_size=0.15, stratify=st, random_state=seed + k)
        T.set_seed(seed + k)
        t0 = time.time()
        model, cfg, hist = train_raw(traces, {"train": sorted(tr.tolist()), "val": sorted(va.tolist())}, args, device, seed + k)
        torch.save({"model_state_dict": model.cpu().state_dict(), "config": cfg}, fdir / "transformer_protection_lstm_best.pth")
        model.to(device).eval()
        ids_eval = sorted(set(va.tolist()) | set(te.tolist()))
        probs = {i: stream_probs_raw(model, traces[i]["raw_diff"], device) for i in ids_eval}
        va_ids = sorted(va.tolist())
        te_ids = sorted(te.tolist())
        settings, res_rows, summ = {}, {}, {}
        for v in VARIANTS:
            thr, solo = tune_variant(traces, va_ids, probs, v)
            rows = rows_for(traces, te_ids, probs, v, thr, solo)
            for r in rows:
                r["fold"] = k
                r["seed"] = seed
            annotate(rows, traces)
            settings[v] = {"ai_threshold": thr, "solo_threshold": solo}
            res_rows[v] = rows
            summ[v] = summarise(rows)
            all_rows[v] += rows
        fold_summ.append({
            "seed": seed, "fold": k, "n_train": int(len(tr)), "n_val": int(len(va)), "n_test": int(len(te)),
            "settings": settings, "variants": summ, "epochs": len(hist), "train_minutes": (time.time() - t0) / 60,
            "best_val_auc": cfg.get("best_validation_window_auc")
        })
        (fdir / "result.json").write_text(json.dumps({"summary": fold_summ[-1], "rows": res_rows}, default=float), encoding="utf-8")
        h = summ["Hybrid + AI-alone path"]
        print(f"seed {seed} fold {k}: {len(tr)}/{len(va)}/{len(te)} traces, {len(hist)} epochs, {(time.time() - t0) / 60:.1f} min | "
              f"hybrid+solo: dep {h['dependability_pct']:.1f}% sec {h['security_pct']:.1f}% | thresholds {settings['Hybrid + AI-alone path']}", flush=True)

    summary = {
        "seed": seed,
        "folds": fold_summ,
        "pooled": {v: summarise(all_rows[v]) for v in VARIANTS},
        "all_rows": all_rows,
        "minutes": (time.time() - t_all) / 60
    }
    return summary


def holm_bonferroni(raw_p_values: list[float]) -> list[float]:
    """Applies step-down Holm-Bonferroni correction."""
    m = len(raw_p_values)
    order = sorted(range(m), key=lambda i: raw_p_values[i])
    adj_p = [0.0] * m
    running_max = 0.0
    for rank, idx in enumerate(order):
        factor = m - rank
        raw_p = raw_p_values[idx]
        val = min(1.0, factor * raw_p)
        running_max = max(running_max, val)
        adj_p[idx] = running_max
    return adj_p


def mcnemar_paired(ref_correct: list[bool], raw_correct: list[bool], name: str) -> dict:
    assert len(ref_correct) == len(raw_correct)
    n = len(ref_correct)
    a, b, c, d = 0, 0, 0, 0
    for rf, rw in zip(ref_correct, raw_correct):
        if rf and rw:
            a += 1
        elif rf and not rw:
            b += 1
        elif not rf and rw:
            c += 1
        else:
            d += 1
    n_disc = b + c
    pval = 1.0 if n_disc == 0 else float(binomtest(min(b, c), n_disc, 0.5, alternative="two-sided").pvalue)
    ref_pct = 100.0 * (a + b) / n if n else float("nan")
    raw_pct = 100.0 * (a + c) / n if n else float("nan")
    return {
        "name": name, "n": n,
        "ref_correct": a + b, "raw_correct": a + c,
        "ref_pct": ref_pct, "raw_pct": raw_pct,
        "diff_pt": raw_pct - ref_pct,
        "both_correct": a, "ref_only_correct": b, "raw_only_correct": c, "both_incorrect": d,
        "n_discordant": n_disc, "p_raw": pval
    }


def compute_mcnemar_stats(ref_dir: Path, raw_dir: Path, dar_cases_path: Path, out_path: Path) -> dict:
    """Exact McNemar tests on paired (seed, fold, trace) test instances for Step 2."""
    import pandas as pd

    ref_rows = []
    for s in SEEDS:
        for k in range(1, 6):
            p = ref_dir / f"seed_{s}" / f"fold{k}" / "result.json"
            res = json.loads(p.read_text(encoding="utf-8"))
            ref_rows.extend(res["rows"]["Hybrid + AI-alone path"])

    raw_rows = []
    for s in SEEDS:
        for k in range(1, 6):
            p = raw_dir / f"seed_{s}" / f"fold{k}" / "result.json"
            res = json.loads(p.read_text(encoding="utf-8"))
            raw_rows.extend(res["rows"]["Hybrid + AI-alone path"])

    ref_map = {(r["seed"], r["fold"], r["trace"]): r for r in ref_rows}
    raw_map = {(r["seed"], r["fold"], r["trace"]): r for r in raw_rows}
    assert len(ref_map) == len(raw_map), f"Mismatch in row counts: {len(ref_map)} vs {len(raw_map)}"

    keys = sorted(ref_map.keys())
    head_keys = [k for k in keys if not ref_map[k].get("undetectable")]
    fault_keys = [k for k in head_keys if ref_map[k]["should_trip"]]
    healthy_keys = [k for k in head_keys if not ref_map[k]["should_trip"]]

    assert len(fault_keys) == 3753, f"Expected 3753 faults, got {len(fault_keys)}"
    assert len(healthy_keys) == 5961, f"Expected 5961 healthy, got {len(healthy_keys)}"

    df_dar = pd.read_csv(dar_cases_path)
    missed_df = df_dar[df_dar["cell"].isin(["R1 never trips / hybrid right", "R1 never trips / hybrid wrong"])]
    assert len(missed_df) == 405, f"Expected 405 missed faults in D-AR, got {len(missed_df)}"
    missed_keys = set(zip(missed_df["seed"], missed_df["fold"], missed_df["trace"]))
    assert len(missed_keys) == 405

    t1 = mcnemar_paired([ref_map[k]["correct"] for k in fault_keys], [raw_map[k]["correct"] for k in fault_keys], "Dependability")
    t2 = mcnemar_paired([ref_map[k]["correct"] for k in healthy_keys], [raw_map[k]["correct"] for k in healthy_keys], "Security")
    t3 = mcnemar_paired([ref_map[k]["correct"] for k in missed_keys], [raw_map[k]["correct"] for k in missed_keys], "Sensitivity rescue rate")

    tests = [t1, t2, t3]
    adj_p = holm_bonferroni([t["p_raw"] for t in tests])
    for i, t in enumerate(tests):
        t["p_holm"] = adj_p[i]
        t["significant_05"] = bool(adj_p[i] < 0.05)

    raw_less_dep_2pt = (t1["diff_pt"] <= -2.0) and (t1["p_holm"] < 0.05)
    not_more_sec = (t2["p_holm"] >= 0.05) or (t2["diff_pt"] <= 0.0)
    h_ar9_verdict = "CONFIRMED" if (raw_less_dep_2pt and not_more_sec) else ("PARTLY CONFIRMED" if (t1["diff_pt"] < 0 and t1["p_holm"] < 0.05) else "REJECTED")

    if (t1["diff_pt"] < 0 and t1["p_holm"] < 0.05) and (t2["diff_pt"] <= 0 or t2["p_holm"] >= 0.05):
        decision_rule = 1
        decision_text = f"Rule 1 fired: the paper states 'the DWT front-end contributes {abs(t1['diff_pt']):.2f} pt of dependability at equal security'."
    elif (t1["p_holm"] >= 0.05) and (t2["p_holm"] >= 0.05):
        decision_rule = 2
        decision_text = "Rule 2 fired: the paper states 'the DWT front-end is not shown to be necessary on this bench'. The DWT is then justified only by cost / latency, if at all."
    elif ((t1["diff_pt"] > 0 and t1["p_holm"] < 0.05) and (t2["diff_pt"] >= 0 or t2["p_holm"] >= 0.05)) or \
         ((t2["diff_pt"] > 0 and t2["p_holm"] < 0.05) and (t1["diff_pt"] >= 0 or t1["p_holm"] >= 0.05)):
        decision_rule = 3
        decision_text = "Rule 3 fired: report plainly ('a raw-current LSTM matches or beats the DWT-LSTM'). It goes into the abstract-level discussion, and the author decides the framing. No re-tuning of the raw model in either direction."
    else:
        decision_rule = -1
        decision_text = "Mixed outcome."

    res = {
        "tests": {t["name"]: t for t in tests},
        "h_ar9": {
            "hypothesis": "the raw-current LSTM hybrid is significantly less dependable than the deployed DWT-LSTM hybrid (by >= 2 pt) and not significantly more secure",
            "verdict": h_ar9_verdict,
            "dependability_diff_pt": t1["diff_pt"],
            "dependability_p_holm": t1["p_holm"],
            "security_diff_pt": t2["diff_pt"],
            "security_p_holm": t2["p_holm"],
            "rescue_rate_diff_pt": t3["diff_pt"],
            "rescue_rate_p_holm": t3["p_holm"],
        },
        "decision": {
            "rule": decision_rule,
            "text": decision_text,
        }
    }
    out_path.write_text(json.dumps(res, indent=2, default=float), encoding="utf-8")
    return res


def load_raw_ood_traces(ood_file: Path) -> list[dict]:
    """Load OOD traces, compute plant-compensated differential, and assign metadata."""
    raw = load_traces(ood_file)
    kept = [t for t in raw if relaxed_ok_trace(t)]
    for t in kept:
        t["plant"] = "A"
        t["raw_diff"] = plant_compensated_diff(t["primary"], t["secondary"], plant="A").astype(np.float32)
        t["features"] = trace_features(t["raw_diff"])
        a87 = relay87t.analyse(t["primary"], t["secondary"], plant="A")
        t["vote87"], t["highset"] = a87["vote"], a87["highset"]
        if t.get("inceptionTime") is not None and not np.isnan(t["inceptionTime"]):
            t["onset"] = int(round(t["inceptionTime"] * 1600))
        else:
            t["onset"] = -1
        t["fault_pu"] = relay87t.fault_rise_pu(t["primary"], t["secondary"], t["onset"], plant="A") if t["onset"] >= 0 else float("nan")
        t["category"] = T.category(t["scenarioName"])
        t["undetectable"] = bool(t["should_trip"] and np.isfinite(t.get("fault_pu", np.nan)) and t["fault_pu"] < MIN_FAULT_PU)
        del t["primary"], t["secondary"]
    return kept


def load_raw_plantb_traces(files: list[Path]) -> list[dict]:
    """Load Plant B traces matching run_plant_b_generalization_v5 exactly."""
    traces = []
    unique = {}
    for fp in files:
        raw = load_traces(fp)
        for t in raw:
            if t.get("timingOK", 1) == 0 or t.get("duplicate", 0) == 1:
                continue
            fp_hash = t["fingerprint"]
            if fp_hash in unique:
                continue
            plant = "B"
            t["plant"] = plant
            t["raw_diff"] = plant_compensated_diff(t["primary"], t["secondary"], plant="B").astype(np.float32)
            t["features"] = trace_features(t["raw_diff"])
            if t.get("inceptionTime") is not None and not np.isnan(t["inceptionTime"]):
                t["onset"] = int(round(t["inceptionTime"] * 1600))
            else:
                t["onset"] = stress_dataset.detect_fault_onset(t["primary"], t["secondary"])
            a87 = relay87t.analyse(t["primary"], t["secondary"], plant=plant)
            t["vote87"], t["highset"] = a87["vote"], a87["highset"]
            h87 = relay87t.analyse_harmonic(t["primary"], t["secondary"], plant=plant)
            t["vote87_harm"], t["highset_harm"] = h87["vote"], h87["highset"]
            t["fault_pu"] = relay87t.fault_rise_pu(t["primary"], t["secondary"], t["onset"], plant=plant) if t["onset"] >= 0 else float("nan")
            t["category"] = T.category(t["scenarioName"])
            t["undetectable"] = bool(t["should_trip"] and np.isfinite(t.get("fault_pu", np.nan)) and t["fault_pu"] < MIN_FAULT_PU)
            del t["primary"], t["secondary"]
            unique[fp_hash] = t
            traces.append(t)
    return traces


def cmd_cv(args) -> None:
    run = args.run_dir if args.run_dir.is_absolute() else ROOT / args.run_dir
    run.mkdir(parents=True, exist_ok=True)
    configure(args)

    device = torch.device(args.device)
    print(f"Using device: {device}", flush=True)

    raw_cache_path = run / "raw_cache.npz"
    ref_cache_path = args.ref_cache if args.ref_cache.is_absolute() else ROOT / args.ref_cache
    traces = build_raw_cache(args.root, args.files, ref_cache_path, raw_cache_path)

    assert_timing_and_receptive_field(traces)

    from baselines.cv import check_folds_match_reference
    metas = [{k: v for k, v in t.items() if k != "raw_diff"} for t in traces]
    for s in args.seeds:
        check_folds_match_reference(metas, seed=s, run=str(args.ref_dir))
    print("All fold splits match reference perfectly.", flush=True)

    print(f"Running Raw-Current LSTM {args.folds}-Fold CV across {len(args.seeds)} seed(s): {args.seeds}", flush=True)

    all_seed_results = []
    combined_rows = {v: [] for v in VARIANTS}
    all_fold_summ = []

    for s in args.seeds:
        sdir = run / f"seed_{s}"
        res = run_single_seed_cv(traces, args, sdir, s, device)
        all_seed_results.append(res)
        all_fold_summ.extend(res["folds"])
        for v in VARIANTS:
            combined_rows[v].extend(res["all_rows"][v])

    L = [f"Raw-Current LSTM {args.folds}-Fold CV across {len(args.seeds)} seed(s) ({args.seeds}); total {len(all_fold_summ)} fold-models", "=" * 100, ""]
    L.append("Pooled headline metrics over all seeds and folds:")
    L.append(f"{'variant':26s} {'dep %':>7s} {'sec %':>7s} {'missed':>6s} {'false':>5s} {'pre':>4s} {'med ms':>7s} {'p90':>6s} {'max':>6s} {'<=1cyc':>6s} {'<=2cyc':>6s} | undetectable tripped")
    pooled_comb = {v: summarise(combined_rows[v]) for v in VARIANTS}
    for v in VARIANTS:
        s = pooled_comb[v]
        o = s["operate"]
        L.append(f"{v:26s} {s['dependability_pct']:7.2f} {s['security_pct']:7.2f} {s['missed']:6d} {s['false_trips']:5d} {s['pre_fault_trips']:4d} {o['median_ms'] or float('nan'):7.1f} "
                 f"{o['p90_ms'] or float('nan'):6.1f} {o['max_ms'] or float('nan'):6.1f} {o['within_1_cycle_pct'] or float('nan'):6.1f} {o['within_2_cycles_pct'] or float('nan'):6.1f} | "
                 f"{s['undetectable']['tripped_pct'] if s['undetectable']['tripped_pct'] is not None else float('nan'):.0f} % of {s['undetectable']['n']}")

    L += ["", f"Mean +/- SD over the {len(all_fold_summ)} fold-models (Hybrid + AI-alone path):"]
    for key in ("dependability_pct", "security_pct"):
        vals = np.array([f["variants"]["Hybrid + AI-alone path"][key] for f in all_fold_summ])
        L.append(f"  {key:18s} {vals.mean():.2f} +/- {vals.std(ddof=1) if len(vals) > 1 else 0:.2f}   [min {vals.min():.2f}, max {vals.max():.2f}]")

    (run / "summary.txt").write_text("\n".join(L), encoding="utf-8")
    (run / "summary.json").write_text(json.dumps({
        "seeds": args.seeds,
        "n_fold_models": len(all_fold_summ),
        "pooled": pooled_comb,
        "fold_summaries": all_fold_summ
    }, indent=2, default=float), encoding="utf-8")
    print("\n" + "\n".join(L), flush=True)

    dar_cases = args.dar_cases if args.dar_cases.is_absolute() else ROOT / args.dar_cases
    ref_dir = args.ref_dir if args.ref_dir.is_absolute() else ROOT / args.ref_dir
    mcnemar_out = run / "raw_lstm_mcnemar_stats.json"
    stats_res = compute_mcnemar_stats(ref_dir, run, dar_cases, mcnemar_out)

    print("\n" + "=" * 80)
    print("EXACT MCNEMAR TESTS (Raw-LSTM Hybrid vs Deployed DWT-LSTM Hybrid):")
    for name, t in stats_res["tests"].items():
        print(f"  {name:25s}: Deployed={t['ref_pct']:.2f}% ({t['ref_correct']}/{t['n']}), Raw={t['raw_pct']:.2f}% ({t['raw_correct']}/{t['n']}), "
              f"Diff={t['diff_pt']:+.2f} pt | Discordant: {t['ref_only_correct']} vs {t['raw_only_correct']} | p_raw={t['p_raw']:.4e}, p_holm={t['p_holm']:.4e} (sig={t['significant_05']})")
    print(f"\nH-AR9 Verdict: {stats_res['h_ar9']['verdict']}")
    print(f"Decision Text: {stats_res['decision']['text']}")
    print("=" * 80 + "\n")


def cmd_final(args) -> None:
    """Mirrors train_cv_v5.py cmd_final: trains raw model on Plant A once, scores OOD and Plant B, runs McNemar tests."""
    from ood_labels_v5 import ood_block_labels

    run = args.run_dir if args.run_dir.is_absolute() else ROOT / args.run_dir
    run.mkdir(parents=True, exist_ok=True)
    configure(args)

    device = torch.device(args.device)
    print(f"Using device: {device}", flush=True)

    # 1. Load Plant A data from raw cache
    raw_cache_cv = Path("runs/20261112_raw_lstm_cv/raw_cache.npz")
    if raw_cache_cv.is_file():
        traces = list(np.load(raw_cache_cv, allow_pickle=True)["traces"])
    else:
        ref_cache_path = args.ref_cache if args.ref_cache.is_absolute() else ROOT / args.ref_cache
        traces = build_raw_cache(args.root, args.files, ref_cache_path, run / "raw_cache_main.npz")

    trainable = [i for i in range(len(traces)) if not traces[i]["undetectable"]]
    names = np.array([traces[i]["scenarioName"] for i in trainable])
    strat = names.copy()
    for c, n in zip(*np.unique(strat, return_counts=True)):
        if n < 4:
            strat[strat == c] = "_small"
    tr, va = train_test_split(np.array(trainable), test_size=0.15, stratify=strat, random_state=args.seed)
    T.set_seed(args.seed)

    model_path = run / "transformer_protection_lstm_best.pth"
    if model_path.is_file() and (run / "decision_threshold.txt").is_file():
        print(f"Loading trained final model from {model_path}...", flush=True)
        ck = torch.load(model_path, map_location=device, weights_only=False)
        cfg = ck["config"]
        model = T.TransformerProtectionLSTM(3, 64, 2, cfg["dropout"], False).to(device)
        model.load_state_dict(ck["model_state_dict"])
        model.eval()
        ai_thr = float((run / "decision_threshold.txt").read_text().split()[0])
        solo_str = (run / "decision_solo_threshold.txt").read_text().split()[0]
        solo_thr = float(solo_str) if solo_str != "off" else None
        settings = {
            "Hybrid + AI-alone path": {"ai_threshold": ai_thr, "solo_threshold": solo_thr},
            "Proposed": {"ai_threshold": ai_thr, "solo_threshold": solo_thr},
            "Hybrid (87T gate)": {"ai_threshold": ai_thr, "solo_threshold": None},
            "LSTM alone": {"ai_threshold": ai_thr, "solo_threshold": None},
            "87T alone": {"ai_threshold": 0.5, "solo_threshold": None},
        }
        hs = settings["Hybrid + AI-alone path"]
        hist = []
    else:
        print(f"Training Raw Final Model (seed={args.seed}, budget: {args.epochs} ep, patience {args.patience}, stride {args.train_stride})...", flush=True)
        model, cfg, hist = train_raw(traces, {"train": sorted(tr.tolist()), "val": sorted(va.tolist())}, args, device, seed_k=args.seed)
        torch.save({"model_state_dict": model.cpu().state_dict(), "config": cfg}, run / "transformer_protection_lstm_best.pth")
        model.to(device).eval()

        # 2. Tune thresholds on validation split
        probs_va = {i: stream_probs_raw(model, traces[i]["raw_diff"], device) for i in sorted(va.tolist())}
        settings = {}
        for v in VARIANTS:
            thr, solo = tune_variant(traces, sorted(va.tolist()), probs_va, v)
            settings[v] = {"ai_threshold": thr, "solo_threshold": solo}

        hs = settings["Hybrid + AI-alone path"]
        (run / "decision_threshold.txt").write_text(f"{hs['ai_threshold']:.4f}\n", encoding="utf-8")
        (run / "decision_solo_threshold.txt").write_text(f"{hs['solo_threshold']:.4f}\n" if hs["solo_threshold"] is not None else "off\n", encoding="utf-8")
        (run / "decision_dwell.txt").write_text(f"{args.dwell}\n", encoding="utf-8")
        print(f"Final Raw Model trained ({len(tr)} train / {len(va)} val traces, {len(hist)} epochs). Thresholds: {hs}", flush=True)

    # 3. Score OOD set
    print("\nScoring OOD set with raw model...", flush=True)
    ood_traces = load_raw_ood_traces(args.ood if args.ood.is_absolute() else ROOT / args.ood)
    np.savez_compressed(run / "traces_cache_ood.npz", traces=np.array(ood_traces, dtype=object))
    oprobs = {i: stream_probs_raw(model, t["raw_diff"], device) for i, t in enumerate(ood_traces)}

    blocks = ood_block_labels("A")
    out_ood = {"settings": settings, "n_train": len(tr), "n_val": len(va), "epochs": len(hist), "ood": {}}
    ood_raw_rows = {}
    L_ood = [f"FINAL Raw-Current LSTM ({run.name}): trained on {len(tr)} traces, thresholds tuned on {len(va)} val traces; OOD scored ONCE", ""]
    for v in VARIANTS:
        rows = rows_for(ood_traces, list(range(len(ood_traces))), oprobs, v, settings[v]["ai_threshold"], settings[v]["solo_threshold"])
        annotate(rows, ood_traces)
        sm = summarise(rows)
        ood_raw_rows[v] = rows
        out_ood["ood"][v] = {"overall": sm, "blocks": {}}
        L_ood.append(f"[{v}] OOD overall: dep {sm['dependability_pct']:.1f}% ({sm['n_fault']} faults), sec {sm['security_pct']:.1f}% ({sm['n_healthy']} healthy), missed {sm['missed']}, false {sm['false_trips']}")
        for b, label in blocks.items():
            ids = [i for i, t in enumerate(ood_traces) if int(t.get("oodBlock", 0)) == b]
            rb = [r for r in rows if r["trace"] in set(ids)]
            sb = summarise(rb)
            out_ood["ood"][v]["blocks"][b] = sb
            if v == "Hybrid + AI-alone path":
                L_ood.append(f"    block {b} {label:52s} dep {sb['dependability_pct'] or float('nan'):5.1f}% sec {sb['security_pct'] or float('nan'):5.1f}% missed {sb['missed']} false {sb['false_trips']}")

    (run / "report_ood.json").write_text(json.dumps(out_ood, default=float, indent=1), encoding="utf-8")
    (run / "report_ood.txt").write_text("\n".join(L_ood), encoding="utf-8")
    print("\n".join(L_ood), flush=True)

    # 4. Score Plant B Zero-Shot set
    print("\nScoring Plant B Zero-Shot set with raw model...", flush=True)
    plantb_files = [args.root / f if not f.is_absolute() else f for f in args.plant_b_files]
    pb_traces = load_raw_plantb_traces(plantb_files)
    np.savez_compressed(run / "traces_cache_plantb.npz", traces=np.array(pb_traces, dtype=object))
    pb_probs = {i: stream_probs_raw(model, t["raw_diff"], device) for i, t in enumerate(pb_traces)}

    out_pb = {}
    pb_raw_rows = {}
    L_pb = [f"Plant B Zero-Shot with Raw-Current LSTM ({run.name}): thresholds {hs}", ""]
    for v in ("Proposed", "Harmonic 87T", "87T alone", "LSTM alone"):
        if v == "Harmonic 87T":
            rows = []
            for i, t in enumerate(pb_traces):
                trip_at = -1
                if t.get("highset_harm") is not None and t["highset_harm"].any():
                    trip_at = int(np.argmax(t["highset_harm"]))
                if trip_at < 0 and t.get("vote87_harm") is not None and t["vote87_harm"].any():
                    trip_at = int(np.argmax(t["vote87_harm"]))
                tripped = trip_at >= 0
                early = bool(t["should_trip"] and tripped and trip_at < t["onset"])
                rows.append({
                    "trace": i, "scenario": t["scenarioName"], "category": t["category"], "should_trip": int(t["should_trip"]),
                    "tripped": tripped, "trip_sample": trip_at, "onset_sample": int(t["onset"]),
                    "operate_ms": (trip_at - t["onset"]) / 1600.0 * 1e3 if (t["should_trip"] and tripped and not early) else None,
                    "tripped_before_fault": early,
                    "correct": bool((t["should_trip"] and tripped and not early) or (not t["should_trip"] and not tripped)),
                    "variant": v
                })
        else:
            v_equiv = "Hybrid + AI-alone path" if v == "Proposed" else v
            rows = rows_for(pb_traces, list(range(len(pb_traces))), pb_probs, v_equiv, settings[v_equiv]["ai_threshold"], settings[v_equiv]["solo_threshold"])
        annotate(rows, pb_traces)
        sm = summarise(rows)
        pb_raw_rows[v] = rows
        res_summary = {k: val for k, val in sm.items() if k != "rows"}
        res_summary["variant"] = v
        res_summary["missed_trips"] = sm["missed"]
        res_summary["dependability_ci95"] = list(wilson(sm["n_fault"] - sm["missed"], sm["n_fault"]))
        res_summary["security_ci95"] = list(wilson(sm["n_healthy"] - sm["false_trips"], sm["n_healthy"]))
        out_pb[v] = res_summary
        L_pb.append(f"[{v:12s}] Plant B: dep {sm['dependability_pct']:.2f}% [{res_summary['dependability_ci95'][0]:.1f}, {res_summary['dependability_ci95'][1]:.1f}]% | "
                    f"sec {sm['security_pct']:.2f}% [{res_summary['security_ci95'][0]:.1f}, {res_summary['security_ci95'][1]:.1f}]% | "
                    f"missed {sm['missed']} / {sm['n_fault']}, false {sm['false_trips']} / {sm['n_healthy']}")

    (run / "zero_shot_summary.json").write_text(json.dumps(out_pb, default=float, indent=1), encoding="utf-8")
    (run / "zero_shot_summary.txt").write_text("\n".join(L_pb), encoding="utf-8")
    print("\n".join(L_pb), flush=True)

    # 5. DWT reference per-trace decisions for OOD and Plant B
    print("\nComputing DWT reference decisions on identical OOD and Plant B traces...", flush=True)
    dwt_final_dir = args.dwt_final_dir if args.dwt_final_dir.is_absolute() else ROOT / args.dwt_final_dir
    dwt_ck = torch.load(dwt_final_dir / "transformer_protection_lstm_best.pth", map_location=device, weights_only=False)
    dwt_model = T.TransformerProtectionLSTM(12, 64, 2, dwt_ck["config"]["dropout"], False).to(device)
    dwt_model.load_state_dict(dwt_ck["model_state_dict"])
    dwt_model.eval()

    dwt_ai_thr = float((dwt_final_dir / "decision_threshold.txt").read_text().split()[0])
    dwt_solo_thr = float((dwt_final_dir / "decision_solo_threshold.txt").read_text().split()[0])

    dwt_ood_probs = {i: T.stream_probs(dwt_model, t["features"], device) for i, t in enumerate(ood_traces)}
    dwt_ood_rows = rows_for(ood_traces, list(range(len(ood_traces))), dwt_ood_probs, "Hybrid + AI-alone path", dwt_ai_thr, dwt_solo_thr)
    annotate(dwt_ood_rows, ood_traces)

    dwt_pb_probs = {i: T.stream_probs(dwt_model, t["features"], device) for i, t in enumerate(pb_traces)}
    dwt_pb_rows = rows_for(pb_traces, list(range(len(pb_traces))), dwt_pb_probs, "Hybrid + AI-alone path", dwt_ai_thr, dwt_solo_thr)
    annotate(dwt_pb_rows, pb_traces)

    # 6. Paired exact McNemar tests on OOD and Plant B (Holm over 4)
    # Plant B (exclude undetectable)
    pb_det_idx = [i for i, t in enumerate(pb_traces) if not t["undetectable"]]
    pb_fault_idx = [i for i in pb_det_idx if pb_traces[i]["should_trip"]]
    pb_healthy_idx = [i for i in pb_det_idx if not pb_traces[i]["should_trip"]]

    t_pb_dep = mcnemar_paired([dwt_pb_rows[i]["correct"] for i in pb_fault_idx], [pb_raw_rows["Proposed"][i]["correct"] for i in pb_fault_idx], "Plant B Dependability")
    t_pb_sec = mcnemar_paired([dwt_pb_rows[i]["correct"] for i in pb_healthy_idx], [pb_raw_rows["Proposed"][i]["correct"] for i in pb_healthy_idx], "Plant B Security")

    # OOD
    ood_det_idx = [i for i, t in enumerate(ood_traces) if not t["undetectable"]]
    ood_fault_idx = [i for i in ood_det_idx if ood_traces[i]["should_trip"]]
    ood_healthy_idx = [i for i in ood_det_idx if not ood_traces[i]["should_trip"]]

    t_ood_dep = mcnemar_paired([dwt_ood_rows[i]["correct"] for i in ood_fault_idx], [ood_raw_rows["Hybrid + AI-alone path"][i]["correct"] for i in ood_fault_idx], "OOD Dependability")
    t_ood_sec = mcnemar_paired([dwt_ood_rows[i]["correct"] for i in ood_healthy_idx], [ood_raw_rows["Hybrid + AI-alone path"][i]["correct"] for i in ood_healthy_idx], "OOD Security")

    transfer_tests = [t_pb_dep, t_pb_sec, t_ood_dep, t_ood_sec]
    transfer_adj_p = holm_bonferroni([t["p_raw"] for t in transfer_tests])
    for i, t in enumerate(transfer_tests):
        t["p_holm"] = transfer_adj_p[i]
        t["significant_05"] = bool(transfer_adj_p[i] < 0.05)

    # 7. Plant-A CV common set: Raw hybrid vs Tuned Harmonic 87T (extended grid, Holm over 2)
    tuned_ext_path = args.tuned_ext if args.tuned_ext.is_absolute() else ROOT / args.tuned_ext
    tuned_rows = json.loads(tuned_ext_path.read_text(encoding="utf-8"))["tuned"]
    tuned_map = {tuple(r["key"]): r for r in tuned_rows}

    # Load raw CV rows from args.cv_run_dir
    cv_dir = args.cv_run_dir if args.cv_run_dir.is_absolute() else ROOT / args.cv_run_dir
    raw_cv_rows = []
    for s in SEEDS:
        for k in range(1, 6):
            res_cv = json.loads((cv_dir / f"seed_{s}" / f"fold{k}" / "result.json").read_text(encoding="utf-8"))
            raw_cv_rows.extend(res_cv["rows"]["Hybrid + AI-alone path"])

    raw_cv_map = {(r["seed"], r["fold"], r["trace"]): r for r in raw_cv_rows}
    common_keys = sorted(set(raw_cv_map.keys()) & set(tuned_map.keys()))
    head_common = [k for k in common_keys if not raw_cv_map[k].get("undetectable") and not tuned_map[k].get("undetectable")]
    common_faults = [k for k in head_common if raw_cv_map[k]["should_trip"]]
    common_healthy = [k for k in head_common if not raw_cv_map[k]["should_trip"]]

    t_cv_harm_dep = mcnemar_paired([tuned_map[k]["correct"] for k in common_faults], [raw_cv_map[k]["correct"] for k in common_faults], "Plant-A CV Dependability vs Tuned Harmonic 87T")
    t_cv_harm_sec = mcnemar_paired([tuned_map[k]["correct"] for k in common_healthy], [raw_cv_map[k]["correct"] for k in common_healthy], "Plant-A CV Security vs Tuned Harmonic 87T")

    harm_tests = [t_cv_harm_dep, t_cv_harm_sec]
    harm_adj_p = holm_bonferroni([t["p_raw"] for t in harm_tests])
    for i, t in enumerate(harm_tests):
        t["p_holm"] = harm_adj_p[i]
        t["significant_05"] = bool(harm_adj_p[i] < 0.05)

    # 8. Evaluate Hypotheses H-R1, H-R2, H-R3
    h_r1_confirmed = bool(t_cv_harm_dep["diff_pt"] > 0 and t_cv_harm_dep["p_holm"] < 0.05 and (t_cv_harm_sec["diff_pt"] >= 0 or t_cv_harm_sec["p_holm"] >= 0.05))
    h_r1_verdict = "CONFIRMED" if h_r1_confirmed else "REJECTED"

    h_r2_within_3pt = bool(abs(t_pb_dep["diff_pt"]) <= 3.0 and abs(t_pb_sec["diff_pt"]) <= 3.0)
    h_r2_not_sig = bool(t_pb_dep["p_holm"] >= 0.05 and t_pb_sec["p_holm"] >= 0.05)
    h_r2_verdict = "CONFIRMED" if (h_r2_within_3pt and h_r2_not_sig) else ("PARTLY CONFIRMED" if h_r2_not_sig else "REJECTED")

    h_r3_within_3pt = bool(abs(t_ood_dep["diff_pt"]) <= 3.0 and abs(t_ood_sec["diff_pt"]) <= 3.0)
    h_r3_verdict = "CONFIRMED" if h_r3_within_3pt else "REJECTED"

    # 9. Evaluate Decision Rules
    # Rule 1: Raw not significantly worse than DWT on plant B (either metric)
    # Rule 2: Raw significantly worse than DWT on plant B (either metric)
    # Rule 3: Raw significantly better than DWT on plant B (either metric)
    raw_worse_pb = (t_pb_dep["diff_pt"] < 0 and t_pb_dep["p_holm"] < 0.05) or (t_pb_sec["diff_pt"] < 0 and t_pb_sec["p_holm"] < 0.05)
    raw_better_pb = (t_pb_dep["diff_pt"] > 0 and t_pb_dep["p_holm"] < 0.05) or (t_pb_sec["diff_pt"] > 0 and t_pb_sec["p_holm"] < 0.05)

    if raw_better_pb:
        rule_num = 3
        rule_text = "Rule 3: Raw significantly better than DWT on plant B: report plainly; author decides the framing."
    elif raw_worse_pb:
        rule_num = 2
        rule_text = "Rule 2: Raw significantly worse than DWT on plant B: the paper reports 'raw wins in distribution, DWT transfers better', with the measured numbers."
    else:
        rule_num = 1
        rule_text = "Rule 1: Raw not significantly worse than DWT on plant B (either metric): the paper presents the raw-current LSTM as the stronger variant in the ablation, and the abstract states the DWT front-end is not needed on this bench. The closed-loop / ONNX model stays the DWT-LSTM; that is stated as a limitation."

    sentence_h_r1 = "One sentence that the raw hybrid beats the tuned harmonic 87T on plant-A CV is included." if h_r1_confirmed else "No such sentence included."

    d_raw2_summary = {
        "transfer_tests_holm4": {t["name"]: t for t in transfer_tests},
        "harm_tests_holm2": {t["name"]: t for t in harm_tests},
        "hypotheses": {
            "H-R1": {
                "statement": "on the plant-A CV common set, the raw hybrid is significantly more dependable than the tuned harmonic 87T and not significantly less secure",
                "verdict": h_r1_verdict,
                "dep_diff_pt": t_cv_harm_dep["diff_pt"], "dep_p_holm": t_cv_harm_dep["p_holm"],
                "sec_diff_pt": t_cv_harm_sec["diff_pt"], "sec_p_holm": t_cv_harm_sec["p_holm"],
            },
            "H-R2": {
                "statement": "on plant B, the raw hybrid is within 3 pt of the DWT hybrid on both metrics and not significantly different",
                "verdict": h_r2_verdict,
                "within_3pt": h_r2_within_3pt, "not_significant": h_r2_not_sig,
                "dep_diff_pt": t_pb_dep["diff_pt"], "dep_p_holm": t_pb_dep["p_holm"],
                "sec_diff_pt": t_pb_sec["diff_pt"], "sec_p_holm": t_pb_sec["p_holm"],
            },
            "H-R3": {
                "statement": "on OOD, the raw hybrid is within 3 pt of the DWT hybrid on both metrics (descriptive)",
                "verdict": h_r3_verdict,
                "within_3pt": h_r3_within_3pt,
                "dep_diff_pt": t_ood_dep["diff_pt"], "sec_diff_pt": t_ood_sec["diff_pt"],
            }
        },
        "decision": {
            "rule": rule_num,
            "text": rule_text,
            "h_r1_rule": sentence_h_r1
        }
    }

    (run / "d_raw2_stats.json").write_text(json.dumps(d_raw2_summary, indent=2, default=float), encoding="utf-8")

    L_rep = [
        "=" * 80,
        "D-RAW2 PRE-REGISTERED EVALUATION REPORT",
        "=" * 80,
        "",
        "1. TRANSFER PAIRED EXACT MCNEMAR TESTS (Raw Hybrid vs DWT Hybrid, Holm over 4):",
    ]
    for t in transfer_tests:
        L_rep.append(f"  {t['name']:25s}: DWT={t['ref_pct']:.2f}% ({t['ref_correct']}/{t['n']}), Raw={t['raw_pct']:.2f}% ({t['raw_correct']}/{t['n']}), "
                     f"Diff={t['diff_pt']:+.2f} pt | Discordant: {t['ref_only_correct']} vs {t['raw_only_correct']} | p_raw={t['p_raw']:.4e}, p_holm={t['p_holm']:.4e} (sig={t['significant_05']})")

    L_rep += [
        "",
        "2. PLANT-A CV COMMON SET PAIRED EXACT MCNEMAR TESTS (Raw Hybrid vs Tuned Harmonic 87T, Holm over 2):",
    ]
    for t in harm_tests:
        L_rep.append(f"  {t['name']:45s}: Tuned87T={t['ref_pct']:.2f}% ({t['ref_correct']}/{t['n']}), Raw={t['raw_pct']:.2f}% ({t['raw_correct']}/{t['n']}), "
                     f"Diff={t['diff_pt']:+.2f} pt | Discordant: {t['ref_only_correct']} vs {t['raw_only_correct']} | p_raw={t['p_raw']:.4e}, p_holm={t['p_holm']:.4e} (sig={t['significant_05']})")

    L_rep += [
        "",
        "3. HYPOTHESES VERDICTS:",
        f"  H-R1 (Raw vs Tuned Harmonic 87T on CV): {h_r1_verdict}",
        f"  H-R2 (Raw vs DWT on Plant B zero-shot):  {h_r2_verdict}",
        f"  H-R3 (Raw vs DWT on OOD):               {h_r3_verdict}",
        "",
        "4. DECISION RULES:",
        f"  {rule_text}",
        f"  Decision Rule 4: {sentence_h_r1}",
        "=" * 80
    ]
    rep_text = "\n".join(L_rep)
    (run / "d_raw2_stats.txt").write_text(rep_text, encoding="utf-8")
    print("\n" + rep_text + "\n", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("mode", nargs="?", default="cv", choices=["cv", "final"])
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--files", nargs="*", type=Path, default=DEFAULT_FILES_A)
    ap.add_argument("--plant-b-files", nargs="*", type=Path, default=DEFAULT_FILES_B)
    ap.add_argument("--ood", type=Path, default=DEFAULT_OOD)
    ap.add_argument("--ref-cache", type=Path, default=Path("runs/20261029_v5_cv5_seeds/traces_cache.npz"))
    ap.add_argument("--ref-dir", type=Path, default=Path("runs/20261029_v5_cv5_seeds"))
    ap.add_argument("--run-dir", type=Path, default=None)
    ap.add_argument("--cv-run-dir", type=Path, default=Path("runs/20261112_raw_lstm_cv"))
    ap.add_argument("--dwt-final-dir", type=Path, default=Path("runs/20261029_v5_final"))
    ap.add_argument("--tuned-ext", type=Path, default=Path("runs/20261101_v5_benchmark_fair/n6c_tuned_rows_ext.json"))
    ap.add_argument("--dar-cases", type=Path, default=Path("runs/20261111_dar_ai_rescue/dar_cases.csv"))
    ap.add_argument("--seeds", nargs="*", type=int, default=list(SEEDS))
    ap.add_argument("--seed", type=int, default=20261021)
    ap.add_argument("--folds", type=int, default=5)
    ap.add_argument("--epochs", type=int, default=25)
    ap.add_argument("--patience", type=int, default=5)
    ap.add_argument("--batch-size", type=int, default=256)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--train-stride", type=int, default=8)
    ap.add_argument("--dwell", type=int, default=20)
    ap.add_argument("--dep-tolerance", type=float, default=0.0)
    ap.add_argument("--sec-tolerance", type=float, default=1.0)
    ap.add_argument("--device", type=str, default="cuda" if torch.cuda.is_available() else "cpu")
    args = ap.parse_args()

    if args.run_dir is None:
        args.run_dir = Path("runs/20261112_raw_lstm_final") if args.mode == "final" else Path("runs/20261112_raw_lstm_cv")

    if args.mode == "cv":
        cmd_cv(args)
    elif args.mode == "final":
        cmd_final(args)


if __name__ == "__main__":
    main()
