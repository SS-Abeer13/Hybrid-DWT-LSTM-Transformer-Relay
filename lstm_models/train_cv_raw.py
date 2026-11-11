"""D-AR Step 2: Raw-current LSTM ablation ("is the DWT front-end needed?").

Trains a 3-channel raw differential current LSTM across 3 seeds x 5 folds
matching the exact architecture class, receptive field, decision timing,
folds, seeds, and training routine of the deployed DWT-LSTM.
Evaluates all four variants and performs exact McNemar significance testing
against the deployed hybrid model with Holm-Bonferroni correction.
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

import train_trace_split as T  # noqa: E402
from coverage_report_v5 import group_of  # noqa: E402
from features12 import plant_compensated_diff  # noqa: E402
from stress_dataset import load_traces  # noqa: E402
from train_cv_v5 import MIN_FAULT_PU, VARIANTS, annotate, summarise, wilson  # noqa: E402
from v3_checks import relaxed_ok_trace  # noqa: E402

DEFAULT_FILES = [
    Path("datasets/StressDataset_v5_20261028_162333.mat"),
    Path("datasets/StressDataset_v5Only_20261028_232627.mat"),
    Path("datasets/StressDataset_v5Only_20261028_233305.mat"),
    Path("datasets/StressDataset_v5Only_20261028_234041.mat"),
    Path("datasets/StressDataset_v5Only_20261029_111722.mat"),
]
SEEDS = (20261021, 20261022, 20261023)
SEQ_RAW = 63  # Raw window length: samples s-62 .. s (63 samples x 3 channels)


def configure(args) -> None:
    T.DWELL = args.dwell
    T.FEATURE_MODE = "plant"
    T.THRESHOLD_MODE = "plateau"
    T.DEP_TOLERANCE = args.dep_tolerance
    T.SEC_TOLERANCE = args.sec_tolerance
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
        # Raw window end sample for start s: index in diff is (s + 1) + 63 - 1 = s + 63
        assert np.array_equal(ds, starts + 63), f"Decision sample mismatch: {ds} vs {starts + 63}"
        # Assert against DWT feature window count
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


def compute_mcnemar_stats(ref_dir: Path, raw_dir: Path, dar_cases_path: Path, out_path: Path) -> dict:
    """Exact McNemar tests on paired (seed, fold, trace) test instances."""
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

    def mcnemar_test(keys_subset, name):
        a, b, c, d = 0, 0, 0, 0
        for k in keys_subset:
            rf = ref_map[k]["correct"]
            rw = raw_map[k]["correct"]
            if rf and rw:
                a += 1
            elif rf and not rw:
                b += 1
            elif not rf and rw:
                c += 1
            else:
                d += 1
        n_discordant = b + c
        if n_discordant == 0:
            pval = 1.0
        else:
            pval = float(binomtest(min(b, c), n_discordant, 0.5, alternative="two-sided").pvalue)
        ref_acc = 100.0 * (a + b) / len(keys_subset)
        raw_acc = 100.0 * (a + c) / len(keys_subset)
        diff = raw_acc - ref_acc
        return {
            "name": name,
            "n": len(keys_subset),
            "ref_correct": a + b,
            "raw_correct": a + c,
            "ref_pct": ref_acc,
            "raw_pct": raw_acc,
            "diff_pt": diff,
            "both_correct": a,
            "ref_only_correct": b,
            "raw_only_correct": c,
            "both_incorrect": d,
            "n_discordant": n_discordant,
            "p_raw": pval,
        }

    t1 = mcnemar_test(fault_keys, "Dependability")
    t2 = mcnemar_test(healthy_keys, "Security")
    t3 = mcnemar_test(missed_keys, "Sensitivity rescue rate")

    tests = [t1, t2, t3]
    order = sorted(range(len(tests)), key=lambda i: tests[i]["p_raw"])
    m = len(tests)
    adj_p = [0.0] * m
    running_max = 0.0
    for rank, idx in enumerate(order):
        factor = m - rank
        raw_p = tests[idx]["p_raw"]
        val = min(1.0, factor * raw_p)
        running_max = max(running_max, val)
        adj_p[idx] = running_max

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


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--files", nargs="*", type=Path, default=DEFAULT_FILES)
    ap.add_argument("--ref-cache", type=Path, default=Path("runs/20261029_v5_cv5_seeds/traces_cache.npz"))
    ap.add_argument("--ref-dir", type=Path, default=Path("runs/20261029_v5_cv5_seeds"))
    ap.add_argument("--run-dir", type=Path, default=Path("runs/20261112_raw_lstm_cv"))
    ap.add_argument("--dar-cases", type=Path, default=Path("runs/20261111_dar_ai_rescue/dar_cases.csv"))
    ap.add_argument("--seeds", nargs="*", type=int, default=list(SEEDS))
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

    # Summary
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

    # Statistical significance testing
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


if __name__ == "__main__":
    main()
