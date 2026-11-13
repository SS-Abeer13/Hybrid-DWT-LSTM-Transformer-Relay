import json
from pathlib import Path
import pandas as pd
import numpy as np

ROOT = Path("F:/Transformer Thesis")
SEEDS = [20261021, 20261022, 20261023]
ref_dir = ROOT / "runs" / "20261029_v5_cv5_seeds"
raw_dir = ROOT / "runs" / "20261112_raw_lstm_cv"

df_dar = pd.read_csv(ROOT / "runs" / "20261111_dar_ai_rescue" / "dar_cases.csv")
missed_df = df_dar[df_dar["cell"].isin(["R1 never trips / hybrid right", "R1 never trips / hybrid wrong"])]
missed_keys = set(zip(missed_df["seed"], missed_df["fold"], missed_df["trace"]))

data = []
for model_name, base_dir in [("DWT", ref_dir), ("Raw", raw_dir)]:
    for s_idx, s in enumerate(SEEDS, 1):
        for k in range(1, 6):
            res_path = base_dir / f"seed_{s}" / f"fold{k}" / "result.json"
            res = json.loads(res_path.read_text(encoding="utf-8"))
            summary = res["summary"]
            settings = summary["settings"]["Hybrid + AI-alone path"]
            ai_th = settings["ai_threshold"]
            solo_th = settings["solo_threshold"]
            
            rows = res["rows"]["Hybrid + AI-alone path"]
            f_rows = [r for r in rows if r["should_trip"] and not r.get("undetectable")]
            h_rows = [r for r in rows if not r["should_trip"] and not r.get("undetectable")]
            m_rows = [r for r in rows if (s, k, r["trace"]) in missed_keys]
            
            dep = sum(r["correct"] for r in f_rows) / len(f_rows) * 100.0 if f_rows else 0.0
            sec = sum(r["correct"] for r in h_rows) / len(h_rows) * 100.0 if h_rows else 0.0
            resc = sum(r["correct"] for r in m_rows) / len(m_rows) * 100.0 if m_rows else 0.0
            
            data.append({
                "model": model_name,
                "seed_val": s,
                "seed_idx": s_idx,
                "fold": k,
                "ai_threshold": ai_th,
                "solo_threshold": solo_th,
                "path_off": (solo_th is None),
                "n_fault": len(f_rows),
                "n_correct_fault": sum(r["correct"] for r in f_rows),
                "n_healthy": len(h_rows),
                "n_correct_healthy": sum(r["correct"] for r in h_rows),
                "n_missed": len(m_rows),
                "n_correct_missed": sum(r["correct"] for r in m_rows),
                "dependability": dep,
                "security": sec,
                "rescue_rate": resc
            })

df = pd.DataFrame(data)

print("="*80)
print("PER-FOLD RESULTS (DWT and RAW)")
print("="*80)
for m in ["DWT", "Raw"]:
    print(f"\n--- Model: {m} ---")
    sub = df[df["model"] == m]
    for _, r in sub.iterrows():
        solo_str = "None (OFF)" if r["path_off"] else f"{r['solo_threshold']:.4f}"
        ai_str = f"{r['ai_threshold']:.4f}" if r["ai_threshold"] is not None else "None"
        print(f"Seed {r['seed_idx']} ({r['seed_val']}) Fold {r['fold']}: ai_th={ai_str}, solo_th={solo_str:>10s} | Dep={r['dependability']:6.2f}% ({r['n_correct_fault']}/{r['n_fault']}), Sec={r['security']:6.2f}% ({r['n_correct_healthy']}/{r['n_healthy']}), Rescue={r['rescue_rate']:6.2f}% ({r['n_correct_missed']}/{r['n_missed']})")

print("\n" + "="*80)
print("FOLDS WITH PATH OFF PER MODEL AND SEED")
print("="*80)
for m in ["DWT", "Raw"]:
    sub = df[df["model"] == m]
    off_sub = sub[sub["path_off"]]
    print(f"\n{m}: Total path-off folds = {len(off_sub)} of {len(sub)}")
    for s_idx, s in enumerate(SEEDS, 1):
        s_off = off_sub[off_sub["seed_idx"] == s_idx]
        folds_off = s_off["fold"].tolist()
        print(f"  Seed {s_idx} ({s}): {len(folds_off)} folds off -> Folds {folds_off}")

print("\n" + "="*80)
print("MEAN DEPENDABILITY AND RESCUE RATE OF PATH-OFF VS PATH-ON FOLDS")
print("="*80)
for m in ["DWT", "Raw"]:
    sub = df[df["model"] == m]
    on = sub[~sub["path_off"]]
    off = sub[sub["path_off"]]
    print(f"\n{m}:")
    print(f"  Path-ON  (n={len(on):2d}): Mean Dep = {on['dependability'].mean():6.2f}% (pooled: {on['n_correct_fault'].sum()}/{on['n_fault'].sum()} = {on['n_correct_fault'].sum()/on['n_fault'].sum()*100:.2f}%), Mean Rescue = {on['rescue_rate'].mean():6.2f}% (pooled: {on['n_correct_missed'].sum()}/{on['n_missed'].sum()} = {on['n_correct_missed'].sum()/on['n_missed'].sum()*100:.2f}%), Mean Sec = {on['security'].mean():6.2f}%")
    if len(off) > 0:
        print(f"  Path-OFF (n={len(off):2d}): Mean Dep = {off['dependability'].mean():6.2f}% (pooled: {off['n_correct_fault'].sum()}/{off['n_fault'].sum()} = {off['n_correct_fault'].sum()/off['n_fault'].sum()*100:.2f}%), Mean Rescue = {off['rescue_rate'].mean():6.2f}% (pooled: {off['n_correct_missed'].sum()}/{off['n_missed'].sum()} = {off['n_correct_missed'].sum()/off['n_missed'].sum()*100:.2f}%), Mean Sec = {off['security'].mean():6.2f}%")
    else:
        print("  Path-OFF (n= 0): None")

print("\n" + "="*80)
print("SEED 3 DWT-VS-RAW GAP BREAKDOWN: PATH-OFF VS PATH-ON FOLDS")
print("="*80)
s3_dwt = df[(df["model"] == "DWT") & (df["seed_idx"] == 3)]
s3_raw = df[(df["model"] == "Raw") & (df["seed_idx"] == 3)]

merged_s3 = pd.merge(s3_dwt, s3_raw, on="fold", suffixes=("_dwt", "_raw"))
for _, r in merged_s3.iterrows():
    dwt_off = "OFF" if r["path_off_dwt"] else "ON "
    raw_off = "OFF" if r["path_off_raw"] else "ON "
    diff_faults = r["n_correct_fault_raw"] - r["n_correct_fault_dwt"]
    diff_rescues = r["n_correct_missed_raw"] - r["n_correct_missed_dwt"]
    print(f"Fold {r['fold']}: DWT path={dwt_off} (Dep={r['dependability_dwt']:6.2f}%, Resc={r['rescue_rate_dwt']:6.2f}%), Raw path={raw_off} (Dep={r['dependability_raw']:6.2f}%, Resc={r['rescue_rate_raw']:6.2f}%) | Raw-DWT correct faults = +{diff_faults} (+{r['dependability_raw']-r['dependability_dwt']:.2f} pt), rescues = +{diff_rescues} (+{r['rescue_rate_raw']-r['rescue_rate_dwt']:.2f} pt)")

total_diff_faults = merged_s3["n_correct_fault_raw"].sum() - merged_s3["n_correct_fault_dwt"].sum()
total_diff_rescues = merged_s3["n_correct_missed_raw"].sum() - merged_s3["n_correct_missed_dwt"].sum()
print(f"\nSeed 3 Total difference in correct faults (Raw - DWT): +{total_diff_faults} (out of {merged_s3['n_fault_dwt'].sum()}) -> +{total_diff_faults/merged_s3['n_fault_dwt'].sum()*100:.2f} pt")
print(f"Seed 3 Total difference in rescues (Raw - DWT): +{total_diff_rescues} (out of {merged_s3['n_missed_dwt'].sum()}) -> +{total_diff_rescues/merged_s3['n_missed_dwt'].sum()*100:.2f} pt")

# How much sits in path-off folds?
# In DWT seed 3, which folds are path-off?
dwt_off_folds = merged_s3[merged_s3["path_off_dwt"]]["fold"].tolist()
s3_off = merged_s3[merged_s3["fold"].isin(dwt_off_folds)]
s3_on = merged_s3[~merged_s3["fold"].isin(dwt_off_folds)]

off_diff_faults = s3_off["n_correct_fault_raw"].sum() - s3_off["n_correct_fault_dwt"].sum()
off_diff_rescues = s3_off["n_correct_missed_raw"].sum() - s3_off["n_correct_missed_dwt"].sum()

on_diff_faults = s3_on["n_correct_fault_raw"].sum() - s3_on["n_correct_fault_dwt"].sum()
on_diff_rescues = s3_on["n_correct_missed_raw"].sum() - s3_on["n_correct_missed_dwt"].sum()

print(f"\nFolds where DWT AI-alone path was OFF: Folds {dwt_off_folds}")
print(f"  Raw - DWT correct faults in these folds: +{off_diff_faults} / +{total_diff_faults} ({off_diff_faults/total_diff_faults*100:.1f}%)")
print(f"  Raw - DWT rescues in these folds:        +{off_diff_rescues} / +{total_diff_rescues} ({off_diff_rescues/total_diff_rescues*100:.1f}%)")

print(f"\nFolds where DWT AI-alone path was ON: Folds {[f for f in range(1,6) if f not in dwt_off_folds]}")
print(f"  Raw - DWT correct faults in these folds: +{on_diff_faults} / +{total_diff_faults} ({on_diff_faults/total_diff_faults*100:.1f}%)")
print(f"  Raw - DWT rescues in these folds:        +{on_diff_rescues} / +{total_diff_rescues} ({on_diff_rescues/total_diff_rescues*100:.1f}%)")
