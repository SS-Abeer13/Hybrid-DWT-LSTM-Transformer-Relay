"""Check 1 & Check 2: Plant B trace rescore and descriptive comparison against Tuned Harmonic 87T.
1. Rescores DWT hybrid and Raw hybrid on all 1,257 detectable Plant B traces.
2. Re-runs the 4 transfer McNemar tests against DWT hybrid (Holm over 4).
3. Evaluates the 3 dropped traces specifically.
4. Check 2 (descriptive): Raw hybrid vs Tuned Harmonic 87T (frozen D-X2 setting) on Plant B and OOD.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path
import numpy as np
import torch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lstm_models"))
sys.path.insert(0, str(ROOT / "tools"))

import stress_dataset
import relay87t
import train_trace_split as T
from features12 import plant_compensated_diff, trace_features
from train_cv_v5 import MIN_FAULT_PU, annotate, summarise
import n6c_tuned_harmonic as N6
from baselines import common as C

device = torch.device("cuda" if torch.cuda.is_available() else "cpu")


def stream_probs_raw(model: torch.nn.Module, raw_diff: np.ndarray, dev: torch.device, batch: int = 4096) -> np.ndarray:
    model.eval()
    diff_slice = raw_diff[1:]
    win = np.lib.stride_tricks.sliding_window_view(diff_slice, 63, axis=0).transpose(0, 2, 1)
    out = []
    with torch.no_grad():
        for b in range(0, len(win), batch):
            chunk = torch.from_numpy(np.ascontiguousarray(win[b:b + batch])).to(dev)
            out.append(torch.sigmoid(model(chunk)).cpu().numpy())
    return np.concatenate(out) if out else np.empty(0, dtype=np.float32)


def holm_bonferroni(raw_p_values: list[float]) -> list[float]:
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
    pval = 1.0 if n_disc == 0 else float(math.comb(n_disc, min(b, c)) * (0.5 ** n_disc)) if n_disc > 0 else 1.0
    # Two-sided exact binomial p-value
    if n_disc > 0:
        k = min(b, c)
        pval = min(1.0, 2.0 * sum(math.comb(n_disc, i) * (0.5 ** n_disc) for i in range(k + 1)))
    else:
        pval = 1.0

    ref_pct = 100.0 * (a + b) / n if n > 0 else 0.0
    raw_pct = 100.0 * (a + c) / n if n > 0 else 0.0
    return {
        "name": name, "n": n,
        "ref_correct": a + b, "raw_correct": a + c,
        "ref_pct": ref_pct, "raw_pct": raw_pct,
        "diff_pt": raw_pct - ref_pct,
        "both_correct": a, "ref_only_correct": b, "raw_only_correct": c, "both_incorrect": d,
        "n_discordant": n_disc, "p_raw": pval
    }


def rows_for(traces, ids, probs, variant, ai_thr, solo_thr):
    T.DWELL = 20
    rows = []
    for i in ids:
        t = traces[i]
        p_seq = probs[i]
        vote87 = t["vote87"]
        highset = t["highset"]
        if variant == "87T alone":
            trip_at = -1
            if highset.any():
                trip_at = int(np.argmax(highset))
            if trip_at < 0 and vote87.any():
                trip_at = int(np.argmax(vote87))
        elif variant == "LSTM alone":
            trip_at = T.first_run(p_seq >= ai_thr, 20) if ai_thr is not None else -1
        elif variant == "Hybrid (87T gate)":
            trip_at = T.relay_decision(p_seq, ai_thr, vote87, highset, None)
        elif variant == "Hybrid + AI-alone path":
            trip_at = T.relay_decision(p_seq, ai_thr, vote87, highset, solo_thr)
        else:
            raise ValueError(f"Unknown variant: {variant}")
        tripped = trip_at >= 0
        early = bool(t["should_trip"] and tripped and trip_at < t["onset"])
        operate_ms = (trip_at - t["onset"]) / 1600.0 * 1e3 if (t["should_trip"] and tripped and not early) else None
        correct = bool((t["should_trip"] and tripped and not early) or (not t["should_trip"] and not tripped))
        rows.append({
            "trace": i, "scenario": t["scenarioName"], "category": t["category"], "should_trip": int(t["should_trip"]),
            "tripped": tripped, "trip_sample": trip_at, "onset_sample": int(t["onset"]),
            "operate_ms": operate_ms, "tripped_before_fault": early, "correct": correct, "variant": variant
        })
    return rows


def main():
    print("Loading models...", flush=True)
    dwt_dir = ROOT / "runs" / "20261029_v5_final"
    dwt_ck = torch.load(dwt_dir / "transformer_protection_lstm_best.pth", map_location=device, weights_only=False)
    dwt_model = T.TransformerProtectionLSTM(12, 64, 2, dwt_ck["config"]["dropout"], False).to(device)
    dwt_model.load_state_dict(dwt_ck["model_state_dict"])
    dwt_model.eval()
    dwt_ai_thr = float((dwt_dir / "decision_threshold.txt").read_text().split()[0])
    dwt_solo_thr = float((dwt_dir / "decision_solo_threshold.txt").read_text().split()[0])

    raw_dir = ROOT / "runs" / "20261112_raw_lstm_final"
    raw_ck = torch.load(raw_dir / "transformer_protection_lstm_best.pth", map_location=device, weights_only=False)
    raw_model = T.TransformerProtectionLSTM(3, 64, 2, raw_ck["config"]["dropout"], False).to(device)
    raw_model.load_state_dict(raw_ck["model_state_dict"])
    raw_model.eval()
    raw_ai_thr = float((raw_dir / "decision_threshold.txt").read_text().split()[0])
    raw_solo_thr = float((raw_dir / "decision_solo_threshold.txt").read_text().split()[0])

    print("Loading full Plant B dataset (all 1,289 traces)...", flush=True)
    files_b = [
        ROOT / "datasets" / "StressDataset_PlantBv5_20261028_212041.mat",
        ROOT / "datasets" / "StressDataset_PlantBv5Only_20261029_111005.mat",
        ROOT / "datasets" / "StressDataset_PlantBv5Only_20261029_111251.mat",
    ]
    traces_b = []
    unique_b = {}
    for fp in files_b:
        raw = stress_dataset.load_traces(fp)
        for t in raw:
            if t.get("timingOK", 1) == 0 or t.get("duplicate", 0) == 1:
                continue
            fp_h = t["fingerprint"]
            if fp_h in unique_b:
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
            unique_b[fp_h] = t
            traces_b.append(t)

    print(f"Loaded {len(traces_b)} Plant B traces (undetectable: {sum(t['undetectable'] for t in traces_b)})", flush=True)

    # Detect the 3 traces dropped previously
    fps_dropped = {
        "cf89b149a41399ed3bd9a20bc34cb6bbc2749082",
        "296f6ae632ab2844373c9440f80363e273b71dce",
        "9c0ddd916758a9f7a9a7c319d0abdf937e7778f3"
    }
    dropped_traces = [t for t in traces_b if t["fingerprint"] in fps_dropped]

    # Precompute probabilities for Plant B
    print("Computing Plant B stream probabilities...", flush=True)
    dwt_pb_probs = {i: T.stream_probs(dwt_model, t["features"], device) for i, t in enumerate(traces_b)}
    raw_pb_probs = {i: stream_probs_raw(raw_model, t["raw_diff"], device) for i, t in enumerate(traces_b)}

    dwt_pb_rows = rows_for(traces_b, list(range(len(traces_b))), dwt_pb_probs, "Hybrid + AI-alone path", dwt_ai_thr, dwt_solo_thr)
    raw_pb_rows = rows_for(traces_b, list(range(len(traces_b))), raw_pb_probs, "Hybrid + AI-alone path", raw_ai_thr, raw_solo_thr)
    annotate(dwt_pb_rows, traces_b)
    annotate(raw_pb_rows, traces_b)

    # Print decisions on the 3 dropped traces
    print("\n--- DECISIONS ON THE 3 PREVIOUSLY DROPPED TRACES ---")
    for i, t in enumerate(traces_b):
        if t["fingerprint"] in fps_dropped:
            d_corr = dwt_pb_rows[i]["correct"]
            r_corr = raw_pb_rows[i]["correct"]
            print(f"FP: {t['fingerprint'][:16]} | Scenario: {t['scenarioName']} | should_trip: {t['should_trip']} | DWT correct: {d_corr} (tripped: {dwt_pb_rows[i]['tripped']}) | RAW correct: {r_corr} (tripped: {raw_pb_rows[i]['tripped']})")

    # Load OOD traces
    print("\nLoading OOD traces...", flush=True)
    ood_cache_path = raw_dir / "traces_cache_ood.npz"
    ood_traces = list(np.load(ood_cache_path, allow_pickle=True)["traces"])
    for t in ood_traces:
        if "undetectable" not in t:
            t["undetectable"] = bool(t["should_trip"] and np.isfinite(t.get("fault_pu", np.nan)) and t["fault_pu"] < MIN_FAULT_PU)

    dwt_ood_probs = {i: T.stream_probs(dwt_model, t["features"], device) for i, t in enumerate(ood_traces)}
    raw_ood_probs = {i: stream_probs_raw(raw_model, t["raw_diff"], device) for i, t in enumerate(ood_traces)}

    dwt_ood_rows = rows_for(ood_traces, list(range(len(ood_traces))), dwt_ood_probs, "Hybrid + AI-alone path", dwt_ai_thr, dwt_solo_thr)
    raw_ood_rows = rows_for(ood_traces, list(range(len(ood_traces))), raw_ood_probs, "Hybrid + AI-alone path", raw_ai_thr, raw_solo_thr)
    annotate(dwt_ood_rows, ood_traces)
    annotate(raw_ood_rows, ood_traces)

    # Evaluate summary on full 1,257 Plant B set
    sm_dwt_pb = summarise(dwt_pb_rows)
    sm_raw_pb = summarise(raw_pb_rows)
    sm_dwt_ood = summarise(dwt_ood_rows)
    sm_raw_ood = summarise(raw_ood_rows)

    print("\n================================================================================")
    print("RE-SCORED PLANT B & OOD HEADLINES (FULL 1,257 DETECTABLE PLANT B TRACES)")
    print("================================================================================")
    print(f"Plant B (n_fault={sm_raw_pb['n_fault']}, n_healthy={sm_raw_pb['n_healthy']}):")
    print(f"  DWT Hybrid: Dep {sm_dwt_pb['dependability_pct']:.2f}% ({sm_dwt_pb['n_fault'] - sm_dwt_pb['missed']}/{sm_dwt_pb['n_fault']}), Sec {sm_dwt_pb['security_pct']:.2f}% ({sm_dwt_pb['n_healthy'] - sm_dwt_pb['false_trips']}/{sm_dwt_pb['n_healthy']})")
    print(f"  Raw Hybrid: Dep {sm_raw_pb['dependability_pct']:.2f}% ({sm_raw_pb['n_fault'] - sm_raw_pb['missed']}/{sm_raw_pb['n_fault']}), Sec {sm_raw_pb['security_pct']:.2f}% ({sm_raw_pb['n_healthy'] - sm_raw_pb['false_trips']}/{sm_raw_pb['n_healthy']})")

    # 4 Transfer McNemar tests
    pb_det_idx = [i for i, t in enumerate(traces_b) if not t["undetectable"]]
    pb_fault_idx = [i for i in pb_det_idx if traces_b[i]["should_trip"]]
    pb_healthy_idx = [i for i in pb_det_idx if not traces_b[i]["should_trip"]]

    t_pb_dep = mcnemar_paired([dwt_pb_rows[i]["correct"] for i in pb_fault_idx], [raw_pb_rows[i]["correct"] for i in pb_fault_idx], "Plant B Dependability")
    t_pb_sec = mcnemar_paired([dwt_pb_rows[i]["correct"] for i in pb_healthy_idx], [raw_pb_rows[i]["correct"] for i in pb_healthy_idx], "Plant B Security")

    ood_det_idx = [i for i, t in enumerate(ood_traces) if not t["undetectable"]]
    ood_fault_idx = [i for i in ood_det_idx if ood_traces[i]["should_trip"]]
    ood_healthy_idx = [i for i in ood_det_idx if not ood_traces[i]["should_trip"]]

    t_ood_dep = mcnemar_paired([dwt_ood_rows[i]["correct"] for i in ood_fault_idx], [raw_ood_rows[i]["correct"] for i in ood_fault_idx], "OOD Dependability")
    t_ood_sec = mcnemar_paired([dwt_ood_rows[i]["correct"] for i in ood_healthy_idx], [raw_ood_rows[i]["correct"] for i in ood_healthy_idx], "OOD Security")

    transfer_tests = [t_pb_dep, t_pb_sec, t_ood_dep, t_ood_sec]
    transfer_adj_p = holm_bonferroni([t["p_raw"] for t in transfer_tests])
    for i, t in enumerate(transfer_tests):
        t["p_holm"] = transfer_adj_p[i]
        t["significant_05"] = bool(transfer_adj_p[i] < 0.05)

    print("\nRE-RUN 4 TRANSFER MCNEMAR TESTS (RAW HYBRID vs DWT HYBRID, HOLM OVER 4):")
    for t in transfer_tests:
        print(f"  {t['name']:25s}: DWT={t['ref_pct']:.2f}% ({t['ref_correct']}/{t['n']}), Raw={t['raw_pct']:.2f}% ({t['raw_correct']}/{t['n']}), "
              f"Diff={t['diff_pt']:+.2f} pt | Disc: {t['ref_only_correct']} vs {t['raw_only_correct']} | p_raw={t['p_raw']:.4e}, p_holm={t['p_holm']:.4e} (sig={t['significant_05']})")

    # Check 2: Raw Hybrid vs Tuned Harmonic 87T (frozen D-X2 setting rows)
    print("\n================================================================================")
    print("CHECK 2 (DESCRIPTIVE): RAW HYBRID vs TUNED HARMONIC 87T (FROZEN D-X2 SETTING)")
    print("================================================================================")
    dx2_path = ROOT / "runs" / "20261101_v5_benchmark_fair" / "dx2_tuned_harmonic_ood_plantb_rows.json"
    dx2_data = json.loads(dx2_path.read_text(encoding="utf-8"))
    r2_pb_by_src = {tuple(x["src"]): x for x in dx2_data["plantB_main"]}
    r2_ood_by_src = {tuple(x["src"]): x for x in dx2_data["plantA_OOD"]}

    # Assert Plant B D-X2 aggregates
    pb_f_all = [r for r in dx2_data["plantB_main"] if r["should_trip"] and not r["undetectable"]]
    pb_h_all = [r for r in dx2_data["plantB_main"] if not r["should_trip"] and not r["undetectable"]]
    pb_dx2_dep_agg = 100.0 * sum(r["correct"] for r in pb_f_all) / len(pb_f_all)
    pb_dx2_sec_agg = 100.0 * sum(r["correct"] for r in pb_h_all) / len(pb_h_all)
    print(f"Asserting Plant B D-X2 aggregates: Dep {pb_dx2_dep_agg:.2f}% (477/493), Sec {pb_dx2_sec_agg:.2f}% (757/764)...")
    assert abs(pb_dx2_dep_agg - 96.75456) < 1e-3, f"Plant B Dep mismatch: {pb_dx2_dep_agg}"
    assert abs(pb_dx2_sec_agg - 99.08377) < 1e-3, f"Plant B Sec mismatch: {pb_dx2_sec_agg}"

    # Assert OOD D-X2 aggregates
    ood_f_all = [r for r in dx2_data["plantA_OOD"] if r["should_trip"] and not r["undetectable"]]
    ood_h_all = [r for r in dx2_data["plantA_OOD"] if not r["should_trip"] and not r["undetectable"]]
    ood_dx2_dep_agg = 100.0 * sum(r["correct"] for r in ood_f_all) / len(ood_f_all)
    ood_dx2_sec_agg = 100.0 * sum(r["correct"] for r in ood_h_all) / len(ood_h_all)
    print(f"Asserting OOD D-X2 aggregates: Dep {ood_dx2_dep_agg:.2f}% (146/150), Sec {ood_dx2_sec_agg:.2f}% (146/150)...")
    assert abs(ood_dx2_dep_agg - 97.33333) < 1e-3, f"OOD Dep mismatch: {ood_dx2_dep_agg}"
    assert abs(ood_dx2_sec_agg - 97.33333) < 1e-3, f"OOD Sec mismatch: {ood_dx2_sec_agg}"
    print("Aggregate assertions passed successfully!", flush=True)

    # Match Plant B traces
    tuned_pb_correct = []
    for t in traces_b:
        key = (t["source_file"], int(t["source_index"]))
        tuned_pb_correct.append(bool(r2_pb_by_src[key]["correct"]))

    t_pb_dx2_dep = mcnemar_paired([tuned_pb_correct[i] for i in pb_fault_idx], [raw_pb_rows[i]["correct"] for i in pb_fault_idx], "Plant B Dep: Tuned 87T vs Raw Hybrid")
    t_pb_dx2_sec = mcnemar_paired([tuned_pb_correct[i] for i in pb_healthy_idx], [raw_pb_rows[i]["correct"] for i in pb_healthy_idx], "Plant B Sec: Tuned 87T vs Raw Hybrid")

    print(f"Plant B Dependability: Tuned 87T={t_pb_dx2_dep['ref_pct']:.2f}% ({t_pb_dx2_dep['ref_correct']}/{t_pb_dx2_dep['n']}), Raw Hybrid={t_pb_dx2_dep['raw_pct']:.2f}% ({t_pb_dx2_dep['raw_correct']}/{t_pb_dx2_dep['n']}), Diff={t_pb_dx2_dep['diff_pt']:+.2f} pt | Disc: {t_pb_dx2_dep['ref_only_correct']} vs {t_pb_dx2_dep['raw_only_correct']} | p={t_pb_dx2_dep['p_raw']:.4e}")
    print(f"Plant B Security     : Tuned 87T={t_pb_dx2_sec['ref_pct']:.2f}% ({t_pb_dx2_sec['ref_correct']}/{t_pb_dx2_sec['n']}), Raw Hybrid={t_pb_dx2_sec['raw_pct']:.2f}% ({t_pb_dx2_sec['raw_correct']}/{t_pb_dx2_sec['n']}), Diff={t_pb_dx2_sec['diff_pt']:+.2f} pt | Disc: {t_pb_dx2_sec['ref_only_correct']} vs {t_pb_dx2_sec['raw_only_correct']} | p={t_pb_dx2_sec['p_raw']:.4e}")

    # Match OOD traces
    tuned_ood_correct = []
    for t in ood_traces:
        key = (t["source_file"], int(t["source_index"]))
        tuned_ood_correct.append(bool(r2_ood_by_src[key]["correct"]))

    t_ood_dx2_dep = mcnemar_paired([tuned_ood_correct[i] for i in ood_fault_idx], [raw_ood_rows[i]["correct"] for i in ood_fault_idx], "OOD Dep: Tuned 87T vs Raw Hybrid")
    t_ood_dx2_sec = mcnemar_paired([tuned_ood_correct[i] for i in ood_healthy_idx], [raw_ood_rows[i]["correct"] for i in ood_healthy_idx], "OOD Sec: Tuned 87T vs Raw Hybrid")

    print(f"OOD Dependability    : Tuned 87T={t_ood_dx2_dep['ref_pct']:.2f}% ({t_ood_dx2_dep['ref_correct']}/{t_ood_dx2_dep['n']}), Raw Hybrid={t_ood_dx2_dep['raw_pct']:.2f}% ({t_ood_dx2_dep['raw_correct']}/{t_ood_dx2_dep['n']}), Diff={t_ood_dx2_dep['diff_pt']:+.2f} pt | Disc: {t_ood_dx2_dep['ref_only_correct']} vs {t_ood_dx2_dep['raw_only_correct']} | p={t_ood_dx2_dep['p_raw']:.4e}")
    print(f"OOD Security         : Tuned 87T={t_ood_dx2_sec['ref_pct']:.2f}% ({t_ood_dx2_sec['ref_correct']}/{t_ood_dx2_sec['n']}), Raw Hybrid={t_ood_dx2_sec['raw_pct']:.2f}% ({t_ood_dx2_sec['raw_correct']}/{t_ood_dx2_sec['n']}), Diff={t_ood_dx2_sec['diff_pt']:+.2f} pt | Disc: {t_ood_dx2_sec['ref_only_correct']} vs {t_ood_dx2_sec['raw_only_correct']} | p={t_ood_dx2_sec['p_raw']:.4e}")

    # Output full json
    res_all = {
        "check1_transfer_rescore": {
            "Plant B Dependability": t_pb_dep,
            "Plant B Security": t_pb_sec,
            "OOD Dependability": t_ood_dep,
            "OOD Security": t_ood_sec,
        },
        "check2_tuned_harmonic_dx2": {
            "Plant B Dependability": t_pb_dx2_dep,
            "Plant B Security": t_pb_dx2_sec,
            "OOD Dependability": t_ood_dx2_dep,
            "OOD Security": t_ood_dx2_sec,
        }
    }
    (ROOT / "runs" / "20261112_raw_lstm_final" / "rescore_checks_stats.json").write_text(json.dumps(res_all, indent=2, default=float))
    print("\nSaved runs/20261112_raw_lstm_final/rescore_checks_stats.json")


if __name__ == "__main__":
    main()
