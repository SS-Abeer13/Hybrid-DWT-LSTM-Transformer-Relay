import json
from pathlib import Path
from scipy.stats import binomtest
import numpy as np
import pandas as pd

ROOT = Path("F:/Transformer Thesis")
SEEDS = [20261021, 20261022, 20261023]

def mcnemar_paired(ref_correct, raw_correct, name=""):
    assert len(ref_correct) == len(raw_correct)
    n = len(ref_correct)
    a, b, c, d = 0, 0, 0, 0
    for rf, rw in zip(ref_correct, raw_correct):
        if rf and rw: a += 1
        elif rf and not rw: b += 1
        elif not rf and rw: c += 1
        else: d += 1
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

def holm_bonferroni(pvals):
    m = len(pvals)
    order = np.argsort(pvals)
    adj_p = np.empty(m, dtype=float)
    running_max = 0.0
    for rank, idx in enumerate(order):
        factor = m - rank
        val = min(1.0, factor * pvals[idx])
        running_max = max(running_max, val)
        adj_p[idx] = running_max
    return adj_p.tolist()

# Load DWT rows
ref_dir = ROOT / "runs" / "20261029_v5_cv5_seeds"
ref_rows = []
for s in SEEDS:
    for k in range(1, 6):
        res = json.loads((ref_dir / f"seed_{s}" / f"fold{k}" / "result.json").read_text(encoding="utf-8"))
        ref_rows.extend(res["rows"]["Hybrid + AI-alone path"])
ref_map = {(r["seed"], r["fold"], r["trace"]): r for r in ref_rows}

# Load Raw rows
raw_dir = ROOT / "runs" / "20261112_raw_lstm_cv"
raw_rows = []
for s in SEEDS:
    for k in range(1, 6):
        res = json.loads((raw_dir / f"seed_{s}" / f"fold{k}" / "result.json").read_text(encoding="utf-8"))
        raw_rows.extend(res["rows"]["Hybrid + AI-alone path"])
raw_map = {(r["seed"], r["fold"], r["trace"]): r for r in raw_rows}

# Load Tuned rows
tuned_rows = json.loads((ROOT / "runs" / "20261101_v5_benchmark_fair" / "n6c_tuned_rows_ext.json").read_text(encoding="utf-8"))["tuned"]
tuned_map = {tuple(r["key"]): r for r in tuned_rows}

# Load DAR missed faults
df_dar = pd.read_csv(ROOT / "runs" / "20261111_dar_ai_rescue" / "dar_cases.csv")
missed_df = df_dar[df_dar["cell"].isin(["R1 never trips / hybrid right", "R1 never trips / hybrid wrong"])]
missed_keys = set(zip(missed_df["seed"], missed_df["fold"], missed_df["trace"]))

print("=== 1. RAW vs DWT HYBRID (Holm 3) ===")
raw_dwt_results = {}
for s in [20261021, 20261022, 20261023, "pooled"]:
    if s == "pooled":
        f_keys = [k for k in ref_map if not ref_map[k].get("undetectable") and ref_map[k]["should_trip"]]
        h_keys = [k for k in ref_map if not ref_map[k].get("undetectable") and not ref_map[k]["should_trip"]]
        m_keys = [k for k in missed_keys if k in ref_map]
    else:
        f_keys = [k for k in ref_map if k[0] == s and not ref_map[k].get("undetectable") and ref_map[k]["should_trip"]]
        h_keys = [k for k in ref_map if k[0] == s and not ref_map[k].get("undetectable") and not ref_map[k]["should_trip"]]
        m_keys = [k for k in missed_keys if k[0] == s and k in ref_map]

    t1 = mcnemar_paired([ref_map[k]["correct"] for k in f_keys], [raw_map[k]["correct"] for k in f_keys], "Dependability")
    t2 = mcnemar_paired([ref_map[k]["correct"] for k in h_keys], [raw_map[k]["correct"] for k in h_keys], "Security")
    t3 = mcnemar_paired([ref_map[k]["correct"] for k in m_keys], [raw_map[k]["correct"] for k in m_keys], "Sensitivity rescue rate")
    
    ps = [t1["p_raw"], t2["p_raw"], t3["p_raw"]]
    h_p = holm_bonferroni(ps)
    for t, q in zip([t1, t2, t3], h_p):
        t["p_holm"] = q
        print(f"[{s}] {t['name']:24s}: DWT={t['ref_pct']:6.2f}% ({t['ref_correct']:4d}/{t['n']:4d}), Raw={t['raw_pct']:6.2f}% ({t['raw_correct']:4d}/{t['n']:4d}), Diff={t['diff_pt']:+.2f} pt | Disc: {t['ref_only_correct']:3d} vs {t['raw_only_correct']:3d} | p_raw={t['p_raw']:.4e}, p_holm={t['p_holm']:.4e}")
    raw_dwt_results[s] = {"dep": t1, "sec": t2, "rescue": t3}

print("\n=== 2. RAW vs TUNED HARMONIC 87T (Holm 2) ===")
raw_tuned_results = {}
for s in [20261021, 20261022, 20261023, "pooled"]:
    common_keys = sorted(set(raw_map.keys()) & set(tuned_map.keys()))
    head_common = [k for k in common_keys if not raw_map[k].get("undetectable") and not tuned_map[k].get("undetectable")]
    if s != "pooled":
        head_common = [k for k in head_common if k[0] == s]
    f_keys = [k for k in head_common if raw_map[k]["should_trip"]]
    h_keys = [k for k in head_common if not raw_map[k]["should_trip"]]

    t1 = mcnemar_paired([tuned_map[k]["correct"] for k in f_keys], [raw_map[k]["correct"] for k in f_keys], "Dependability")
    t2 = mcnemar_paired([tuned_map[k]["correct"] for k in h_keys], [raw_map[k]["correct"] for k in h_keys], "Security")
    
    ps = [t1["p_raw"], t2["p_raw"]]
    h_p = holm_bonferroni(ps)
    for t, q in zip([t1, t2], h_p):
        t["p_holm"] = q
        print(f"[{s}] {t['name']:24s}: Tuned={t['ref_pct']:6.2f}% ({t['ref_correct']:4d}/{t['n']:4d}), Raw={t['raw_pct']:6.2f}% ({t['raw_correct']:4d}/{t['n']:4d}), Diff={t['diff_pt']:+.2f} pt | Disc: {t['ref_only_correct']:3d} vs {t['raw_only_correct']:3d} | p_raw={t['p_raw']:.4e}, p_holm={t['p_holm']:.4e}")
    raw_tuned_results[s] = {"dep": t1, "sec": t2}

print("\n=== 3. DWT HYBRID vs TUNED HARMONIC 87T ===")
dwt_tuned_results = {}
for s in [20261021, 20261022, 20261023, "pooled"]:
    common_keys = sorted(set(ref_map.keys()) & set(tuned_map.keys()))
    head_common = [k for k in common_keys if not ref_map[k].get("undetectable") and not tuned_map[k].get("undetectable")]
    if s != "pooled":
        head_common = [k for k in head_common if k[0] == s]
    f_keys = [k for k in head_common if ref_map[k]["should_trip"]]
    h_keys = [k for k in head_common if not ref_map[k]["should_trip"]]

    t1 = mcnemar_paired([tuned_map[k]["correct"] for k in f_keys], [ref_map[k]["correct"] for k in f_keys], "Dependability")
    t2 = mcnemar_paired([tuned_map[k]["correct"] for k in h_keys], [ref_map[k]["correct"] for k in h_keys], "Security")
    
    ps = [t1["p_raw"], t2["p_raw"]]
    h_p = holm_bonferroni(ps)
    for t, q in zip([t1, t2], h_p):
        t["p_holm"] = q
        print(f"[{s}] {t['name']:24s}: Tuned={t['ref_pct']:6.2f}% ({t['ref_correct']:4d}/{t['n']:4d}), DWT={t['raw_pct']:6.2f}% ({t['raw_correct']:4d}/{t['n']:4d}), Diff={t['diff_pt']:+.2f} pt | Disc: {t['ref_only_correct']:3d} vs {t['raw_only_correct']:3d} | p_raw={t['p_raw']:.4e}, p_holm={t['p_holm']:.4e}")
    dwt_tuned_results[s] = {"dep": t1, "sec": t2}

# 4. DAR A7 classifier ablation on sensitivity-missed set
print("\n=== 4. DAR A7 CLASSIFIER ABLATION (Sensitivity-missed set, Holm 6) ===")
FAIR = ROOT / "runs" / "20261101_v5_benchmark_fair"
b2 = {}
for s in SEEDS:
    for k in range(1, 6):
        d = json.loads((FAIR / "b2_equal_search" / f"final_seed{s}_fold{k}.json").read_text())
        for name, v in d.items():
            if name not in b2: b2[name] = {}
            for x in v["hybrid"]:
                b2[name][(x["seed"], x["fold"], x["trace"])] = x

a7_results = {}
for s in [20261021, 20261022, 20261023, "pooled"]:
    print(f"\n--- Seed {s} ---")
    if s == "pooled":
        sm_keys = [k for k in missed_keys if k in ref_map]
    else:
        sm_keys = [k for k in missed_keys if k[0] == s and k in ref_map]
    
    names = list(b2.keys())
    tests_a7 = []
    for name in names:
        ks = [k for k in sm_keys if k in b2[name]]
        t = mcnemar_paired([ref_map[k]["correct"] for k in ks], [b2[name][k]["correct"] for k in ks], name)
        tests_a7.append(t)
    
    adj_a7 = holm_bonferroni([t["p_raw"] for t in tests_a7])
    for t, q in zip(tests_a7, adj_a7):
        t["p_holm"] = q
        print(f"  {t['name']:14s} n={t['n']:3d}: deployed LSTM {t['ref_pct']:5.1f}%, {t['name']} {t['raw_pct']:5.1f}% | Disc: {t['ref_only_correct']:3d} vs {t['raw_only_correct']:3d} | p={t['p_raw']:.3e}, p_holm6={t['p_holm']:.3e} (sig={t['p_holm'] < 0.05})")
    a7_results[s] = {t["name"]: t for t in tests_a7}

out_data = {
    "raw_dwt": raw_dwt_results,
    "raw_tuned": raw_tuned_results,
    "dwt_tuned": dwt_tuned_results,
    "a7": a7_results
}
(ROOT / "runs" / "20261112_raw_lstm_cv" / "round4_stats.json").write_text(json.dumps(out_data, indent=2))
print("\nWrote round4_stats.json successfully!")
