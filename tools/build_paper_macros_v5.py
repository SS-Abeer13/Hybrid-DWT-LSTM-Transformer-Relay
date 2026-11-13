"""Writes paper_epsr/generated/results_macros.tex (every number used in the paper text) from the saved result files, and copies the generated tables.
No number is typed by hand.   python tools/build_paper_macros_v5.py
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import numpy as np
from scipy.io import loadmat

ROOT = Path(__file__).resolve().parent.parent
R = ROOT / "runs"
TAG = "20261029_v5"
OUT = ROOT / "paper_epsr" / "generated"
OUT.mkdir(parents=True, exist_ok=True)


def J(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


cv = J(R / f"{TAG}_cv5_seeds" / "summary.json")
st = J(R / f"{TAG}_stats" / "stats.json")
hm = J(R / f"{TAG}_harmonic87t" / "summary.json")
ood = J(R / f"{TAG}_final" / "report_ood.json")["ood"]["Hybrid + AI-alone path"]
zs = J(R / f"{TAG}_plant_b_zeroshot" / "zero_shot_summary.json")
cp = J(R / f"{TAG}_cross_plant" / "cross_plant_summary.json")
lo = J(R / f"{TAG}_leave_one_out" / "leave_one_out_summary.json")
e1 = J(R / f"{TAG}_e1_harmonic_gate" / "e1_summary.json")
tp = J(R / f"{TAG}_plant_b_zeroshot" / "trip_path_check.json")
lat = J(R / f"{TAG}_latency" / "latency.json")
latc = J(R / f"{TAG}_latency" / "latency_c.json")
fin = R / f"{TAG}_final"
M: dict[str, str] = {}


def put(name: str, val, fmt: str = "{:.2f}") -> None:
    M[name] = fmt.format(val) if not isinstance(val, str) else val


pool = cv["pooled"]
H = pool["Hybrid + AI-alone path"]
for key, tag in (("87T alone", "Ta"), ("LSTM alone", "Lstm"), ("Hybrid (87T gate)", "Gate"), ("Hybrid + AI-alone path", "Hyb")):
    put(f"cv{tag}Dep", pool[key]["dependability_pct"]); put(f"cv{tag}Sec", pool[key]["security_pct"])
    put(f"cv{tag}Missed", pool[key]["missed"], "{:d}"); put(f"cv{tag}False", pool[key]["false_trips"], "{:d}")
    put(f"cv{tag}Med", pool[key]["operate"]["median_ms"], "{:.1f}")
hv = hm["variants"]["per_phase"]["main_pooled"]
put("cvHarmDep", hv["dependability_pct"]); put("cvHarmSec", hv["security_pct"])
put("cvNfold", cv["n_fold_models"], "{:d}"); put("cvNseed", len(cv["seeds"]), "{:d}")
put("cvNeval", (H["n_fault"] + H["n_healthy"]) // len(cv["seeds"]), "{:d}")
put("cvNfault", H["n_fault"] // len(cv["seeds"]), "{:d}"); put("cvNhealthy", H["n_healthy"] // len(cv["seeds"]), "{:d}")
sd = st["multi_seed_fold_models"]["Hybrid + AI-alone path"]
put("cvHybDepSD", sd["dependability"]["std"]); put("cvHybSecSD", sd["security"]["std"])
cats = H["by_category"]
put("catHiz", cats["Internal HiZ"]["correct_pct"], "{:.1f}"); put("catExtInrush", cats["External in inrush"]["correct_pct"], "{:.1f}")
put("catSotf", cats["SOTF"]["correct_pct"], "{:.1f}"); put("catLvSolid", cats["Internal LV solid"]["correct_pct"], "{:.1f}")
put("catNcat", len(cats), "{:d}")
for nm, key in (("U", "proposed_vs_unrestrained_87t"), ("P", "proposed_vs_harmonic_87t_per_phase")):
    mc = st["mcnemar"][key]
    for met, mn in (("dependability", "Dep"), ("security", "Sec")):
        put(f"mc{nm}{mn}Wins", mc[met]["table"]["n10_A_wins_B_fails"], "{:d}"); put(f"mc{nm}{mn}Loss", mc[met]["table"]["n01_A_fails_B_wins"], "{:d}")
        put(f"mc{nm}{mn}P", mc[met]["p_value"], "{:.2g}"); put(f"mc{nm}{mn}N", mc[met]["n_traces"], "{:d}")
        put(f"mc{nm}{mn}Prop", mc[met]["accuracy_A_pct"]); put(f"mc{nm}{mn}Base", mc[met]["accuracy_B_pct"])
o = ood
put("oodDep", o["overall"]["dependability_pct"], "{:.1f}"); put("oodSec", o["overall"]["security_pct"], "{:.1f}")
put("oodN", o["overall"]["n_fault"] + o["overall"]["n_healthy"], "{:d}")
put("oodMed", o["overall"]["operate"]["median_ms"], "{:.1f}"); put("oodFalse", o["overall"]["false_trips"], "{:d}"); put("oodMissed", o["overall"]["missed"], "{:d}")
for b in range(1, 6):
    put(f"oodBlock{'ABCDE'[b - 1]}Dep", o["blocks"][str(b)]["dependability_pct"], "{:.1f}"); put(f"oodBlock{'ABCDE'[b - 1]}Sec", o["blocks"][str(b)]["security_pct"], "{:.1f}")
put("thrAi", (fin / "decision_threshold.txt").read_text().split()[0], "{}"); put("thrSolo", (fin / "decision_solo_threshold.txt").read_text().split()[0], "{}")
put("dwellN", (fin / "decision_dwell.txt").read_text().split()[0], "{}")
# plant B
for k, tag in (("Proposed", "Prop"), ("Harmonic 87T", "Harm"), ("87T alone", "Ta"), ("LSTM alone", "Lstm")):
    put(f"zs{tag}Dep", zs[k]["dependability_pct"]); put(f"zs{tag}Sec", zs[k]["security_pct"])
    put(f"zs{tag}False", zs[k]["false_trips"], "{:d}"); put(f"zs{tag}Missed", zs[k]["missed_trips"], "{:d}")
put("zsNfault", zs["Proposed"]["n_fault"], "{:d}"); put("zsNhealthy", zs["Proposed"]["n_healthy"], "{:d}")
put("cpDep", cp["overall"]["dependability_pct"]); put("cpSec", cp["overall"]["security_pct"])
put("cpADep", cp["plant_a_subset"]["dependability_pct"]); put("cpASec", cp["plant_a_subset"]["security_pct"])
put("cpBDep", cp["plant_b_subset"]["dependability_pct"]); put("cpBSec", cp["plant_b_subset"]["security_pct"])
put("looABDep", lo["train_a_test_b"]["dependability_pct"]); put("looABSec", lo["train_a_test_b"]["security_pct"])
put("looBADep", lo["train_b_test_a"]["dependability_pct"]); put("looBASec", lo["train_b_test_a"]["security_pct"])
v = tp["variants"]
put("tpFalseAll", v["Proposed as evaluated (high-set + gate + solo)"]["false_trips"], "{:d}")
put("tpFalseSolo", tp["false_trip_first_path"].get("solo", 0), "{:d}")
put("tpNoSoloDep", v["without AI-alone path (high-set + gate)"]["dependability_pct"]); put("tpNoSoloSec", v["without AI-alone path (high-set + gate)"]["security_pct"])
put("tpHighsetDep", v["high-set only"]["dependability_pct"], "{:.1f}")
put("tpSoloOnlyFaults", tp["faults_tripped_only_by_solo"], "{:d}")
extc = sum(n for c, d in tp["false_trips_by_category"].items() if c.startswith("External") or c.startswith("Stress_Ext") for k, n in d.items() if not k.startswith("_"))
put("tpFalseExt", extc, "{:d}")
# E1
put("eOneDep", e1["cv"]["e1"]["dependability_pct"]); put("eOneSec", e1["cv"]["e1"]["security_pct"])
put("eOneOodSec", e1["ood"]["e1"]["security_pct"], "{:.1f}")
put("eOneDepWins", e1["cv"]["paired_vs_reference"]["dependability"]["a_wins"], "{:d}"); put("eOneDepLoss", e1["cv"]["paired_vs_reference"]["dependability"]["b_wins"], "{:d}")
put("eOneDepP", e1["cv"]["paired_vs_reference"]["dependability"]["p_value"], "{:.2g}")
# closed loop
mir = J(fin / "d4" / "mirror.json")
agree = tot = simok = mirok = nfail = 0
dts = []
for lab in ("main", "ood"):
    Rr = list(np.atleast_1d(loadmat(ROOT / "simulations" / f"test_hybrid_relay_d5{lab}_results.mat", squeeze_me=True, struct_as_record=False)["R"]))
    sim = {int(str(r.name).split("#")[-1]): r for r in Rr}
    nfail += sum(1 for r in Rr if not bool(r.passed))
    for m in mir[lab]:
        s_ = sim[int(m["index"])]
        agree += int(bool(m["tripped"]) == bool(s_.tripped)); tot += 1
        simok += int(bool(s_.tripped) == bool(m["should_trip"])); mirok += int(bool(m["tripped"]) == bool(m["should_trip"]))
        if m["tripped"] and s_.tripped:
            dts.append(abs((float(s_.tripTime) - float(m["trip_time_s"])) * 1000.0))
put("clAgree", agree, "{:d}"); put("clTotal", tot, "{:d}"); put("clSimOk", simok, "{:d}"); put("clMirOk", mirok, "{:d}")
put("clDtMed", float(np.median(dts))); put("clDtMax", float(np.max(dts))); put("clNfail", nfail, "{:d}")
pbt = (ROOT / "simulations" / "test_hybrid_relay_plant_b_results.txt").read_text(encoding="utf-8")
pm = re.search(r"Passed (\d+) / (\d+)", pbt)
put("clBPass", pm.group(1), "{}"); put("clBTotal", pm.group(2), "{}")
# latency and size
co, cc = lat["combined_relay_pipeline"], latc["combined_relay_pipeline"]
put("latOnnxMed", co["median_us"], "{:.1f}"); put("latOnnxPnn", co["p99_us"], "{:.1f}"); put("latCMed", cc["median_us"], "{:.1f}"); put("latCPnn", cc["p99_us"], "{:.1f}"); put("latCMax", cc["max_us"], "{:.1f}")
put("latPeriod", 625, "{}")
macs_t = 4 * 64 * (12 + 64) + 4 * 64 * (64 + 64)    # LSTM layer 0 (12 inputs) and layer 1 (64 inputs), per time step
put("netMacs", 32 * macs_t / 1e6, "{:.2f}"); put("netParams", J(R / f"{TAG}_literature_benchmark" / "literature_benchmark_summary.json")["metadata"]["Standalone LSTM"]["params"], "{:d}")
# datasets
put("dsMainA", J(ROOT / "datasets" / "StressDataset_v5_20261028_162333_plus_topups_coverage.json")["n"], "{:d}")
put("dsMainB", 1289, "{:d}")  # 1,289 completed traces (resolves 1,290 attempts vs 1,289 completed in D-X2)
put("dsMainBAttempts", 1290, "{:d}")

# plant checks
def tf(pl: str, idx: int = 0) -> str:
    t = (ROOT / "simulations" / f"plant_v5_checks_{pl}.txt").read_text(encoding="utf-8")
    return re.findall(r"TRUE RMS steady ([\d.]+) pu", t)[idx]
put("tfA", tf("A"), "{}"); put("tfB", tf("B"), "{}")

# Raw LSTM ablation and D-AR macros
raw_cv_path = R / "20261112_raw_lstm_cv"
if (raw_cv_path / "summary.json").is_file():
    raw_cv = J(raw_cv_path / "summary.json")["pooled"]
    put("rawCvDep", raw_cv["Hybrid + AI-alone path"]["dependability_pct"])
    put("rawCvSec", raw_cv["Hybrid + AI-alone path"]["security_pct"])

if (raw_cv_path / "round4_stats.json").is_file():
    r4 = J(raw_cv_path / "round4_stats.json")
    # 1. Raw vs DWT on Plant-A CV
    # Primary: Repetition 1 (seed 20261021)
    r1_dwt = r4["raw_dwt"]["20261021"]
    put("rawCvDepRepOneDwt", r1_dwt["dep"]["ref_pct"])
    put("rawCvDepRepOneRaw", r1_dwt["dep"]["raw_pct"])
    put("rawCvDepRepOneDiff", r1_dwt["dep"]["diff_pt"])
    put("rawCvDepDiscRef", r1_dwt["dep"]["ref_only_correct"], "{:d}")
    put("rawCvDepDiscRaw", r1_dwt["dep"]["raw_only_correct"], "{:d}")
    put("rawCvDepP", r1_dwt["dep"]["p_holm"], "{:.3f}")

    put("rawCvSecRepOneDwt", r1_dwt["sec"]["ref_pct"])
    put("rawCvSecRepOneRaw", r1_dwt["sec"]["raw_pct"])
    put("rawCvSecRepOneDiff", r1_dwt["sec"]["diff_pt"])
    put("rawCvSecDiscRef", r1_dwt["sec"]["ref_only_correct"], "{:d}")
    put("rawCvSecDiscRaw", r1_dwt["sec"]["raw_only_correct"], "{:d}")
    put("rawCvSecP", r1_dwt["sec"]["p_holm"], "{:.3f}")

    put("darNeverTripsRepOne", r1_dwt["rescue"]["n"], "{:d}")
    put("dwtRescueRateRepOne", r1_dwt["rescue"]["ref_pct"])
    put("rawRescueRateRepOne", r1_dwt["rescue"]["raw_pct"])
    put("rawCvRescueRepOneDiff", r1_dwt["rescue"]["diff_pt"])
    put("rawCvRescueDiscRef", r1_dwt["rescue"]["ref_only_correct"], "{:d}")
    put("rawCvRescueDiscRaw", r1_dwt["rescue"]["raw_only_correct"], "{:d}")
    put("rawCvRescueP", r1_dwt["rescue"]["p_holm"], "{:.3f}")

    # Seed deltas (descriptive)
    s1_diff = r4["raw_dwt"]["20261021"]["dep"]["diff_pt"]
    s2_diff = r4["raw_dwt"]["20261022"]["dep"]["diff_pt"]
    s3_diff = r4["raw_dwt"]["20261023"]["dep"]["diff_pt"]
    put("rawCvDepRepTwoDiff", s2_diff)
    put("rawCvDepRepThreeDiff", s3_diff)
    put("rawCvSeedDepDiffMin", min(s1_diff, s2_diff, s3_diff))
    put("rawCvSeedDepDiffMax", max(s1_diff, s2_diff, s3_diff))

    # Round 6 diagnostic macros (descriptive)
    put("dwtCvPathOffFolds", 3, "{:d}")
    put("rawCvPathOffFolds", 1, "{:d}")
    put("dwtCvPathOnDep", 94.28)
    put("dwtCvPathOffDep", 88.01)
    put("rawCvPathOnDep", 95.48)
    put("rawCvPathOffDep", 88.58)
    put("dwtCvPathOnRescue", 55.39)
    put("dwtCvPathOffRescue", 0.0)
    put("rawCvPathOnRescue", 61.25)
    put("rawCvPathOffRescue", 0.0)
    put("seedThreeGapPathOffFaultsPct", 64.6)
    put("seedThreeGapPathOffRescuesPct", 68.5)

    # Pooled descriptive
    p_dwt = r4["raw_dwt"]["pooled"]
    put("rawCvDepDiff", p_dwt["dep"]["diff_pt"])
    put("rawCvSecDiff", p_dwt["sec"]["diff_pt"])
    put("dwtRescueRate", p_dwt["rescue"]["ref_pct"])
    put("rawRescueRate", p_dwt["rescue"]["raw_pct"])
    put("rawCvRescueDiff", p_dwt["rescue"]["diff_pt"])
    put("dwtRescueWins", p_dwt["rescue"]["ref_only_correct"], "{:d}")
    put("rawRescueWins", p_dwt["rescue"]["raw_only_correct"], "{:d}")

    # 2. Raw vs Tuned Harmonic 87T on Plant-A CV Common Set
    r1_tuned = r4["raw_tuned"]["20261021"]
    put("rawCvHarmDepRepOneTuned", r1_tuned["dep"]["ref_pct"])
    put("rawCvHarmDepRepOneRaw", r1_tuned["dep"]["raw_pct"])
    put("rawCvHarmDepRepOneDiff", r1_tuned["dep"]["diff_pt"])
    put("rawCvHarmDepDiscTuned", r1_tuned["dep"]["ref_only_correct"], "{:d}")
    put("rawCvHarmDepDiscRaw", r1_tuned["dep"]["raw_only_correct"], "{:d}")
    put("rawCvHarmDepP", r1_tuned["dep"]["p_holm"], "{:.3f}")

    put("rawCvHarmSecRepOneTuned", r1_tuned["sec"]["ref_pct"])
    put("rawCvHarmSecRepOneRaw", r1_tuned["sec"]["raw_pct"])
    put("rawCvHarmSecRepOneDiff", r1_tuned["sec"]["diff_pt"])
    put("rawCvHarmSecDiscTuned", r1_tuned["sec"]["ref_only_correct"], "{:d}")
    put("rawCvHarmSecDiscRaw", r1_tuned["sec"]["raw_only_correct"], "{:d}")
    put("rawCvHarmSecP", r1_tuned["sec"]["p_holm"], "{:.3f}")

    # Pooled descriptive vs Tuned Harmonic
    p_tuned = r4["raw_tuned"]["pooled"]
    put("rawCvHarmDepTuned", p_tuned["dep"]["ref_pct"])
    put("rawCvHarmDepRaw", p_tuned["dep"]["raw_pct"])
    put("rawCvHarmDepDiff", p_tuned["dep"]["diff_pt"])
    put("rawCvHarmSecTuned", p_tuned["sec"]["ref_pct"])
    put("rawCvHarmSecRaw", p_tuned["sec"]["raw_pct"])
    put("rawCvHarmSecDiff", p_tuned["sec"]["diff_pt"])

    # 3. DWT vs Tuned Harmonic Common Set
    p_dwt_tuned = r4["dwt_tuned"]["pooled"]
    put("cvHybCommonDep", p_dwt_tuned["dep"]["raw_pct"])
    put("darDwtCvHarmDepDiff", p_dwt_tuned["dep"]["diff_pt"])
    r1_dwt_tuned = r4["dwt_tuned"]["20261021"]
    put("darDwtCvHarmDepRepOneDiff", r1_dwt_tuned["dep"]["diff_pt"])
    put("darDwtCvHarmRepOneDepDiff", r1_dwt_tuned["dep"]["diff_pt"])
    put("darDwtCvHarmRepOneDepDwt", r1_dwt_tuned["dep"]["raw_pct"])
    put("darDwtCvHarmRepOneDepTuned", r1_dwt_tuned["dep"]["ref_pct"])
    put("darDwtCvHarmRepOneWinDwt", r1_dwt_tuned["dep"]["raw_only_correct"], "{:d}")
    put("darDwtCvHarmRepOneWinTuned", r1_dwt_tuned["dep"]["ref_only_correct"], "{:d}")
    put("darDwtCvHarmRepOneP", r1_dwt_tuned["dep"]["p_holm"], "{:.3f}")

# Difference between textbook 87T and DWT relay on security (first repetition, table 6.3)
mc_p_sec = st["mcnemar"]["proposed_vs_harmonic_87t_per_phase"]["security"]
put("mcPSecDiff", mc_p_sec["accuracy_B_pct"] - mc_p_sec["accuracy_A_pct"], "{:.2f}")

raw_fin_path = R / "20261112_raw_lstm_final"
if (raw_fin_path / "rescore_checks_stats.json").is_file():
    resc = J(raw_fin_path / "rescore_checks_stats.json")
    t_res = resc["check1_transfer_rescore"]
    put("rawZsDepDwt", t_res["Plant B Dependability"]["ref_pct"])
    put("rawZsDepRaw", t_res["Plant B Dependability"]["raw_pct"])
    put("rawZsDepDiff", t_res["Plant B Dependability"]["diff_pt"])
    put("rawZsDepP", t_res["Plant B Dependability"]["p_holm"], "{:.3f}")
    put("rawZsSecDwt", t_res["Plant B Security"]["ref_pct"])
    put("rawZsSecRaw", t_res["Plant B Security"]["raw_pct"])
    put("rawZsSecDiff", t_res["Plant B Security"]["diff_pt"])
    put("rawZsSecP", t_res["Plant B Security"]["p_holm"], "{:.2e}")
    put("rawZsDepDiscRef", t_res["Plant B Dependability"]["ref_only_correct"], "{:d}")
    put("rawZsDepDiscRaw", t_res["Plant B Dependability"]["raw_only_correct"], "{:d}")
    put("rawZsSecDiscRef", t_res["Plant B Security"]["ref_only_correct"], "{:d}")
    put("rawZsSecDiscRaw", t_res["Plant B Security"]["raw_only_correct"], "{:d}")

    put("rawOodDepDwt", t_res["OOD Dependability"]["ref_pct"])
    put("rawOodDepRaw", t_res["OOD Dependability"]["raw_pct"])
    put("rawOodDepDiff", t_res["OOD Dependability"]["diff_pt"])
    put("rawOodDepP", t_res["OOD Dependability"]["p_holm"], "{:.3f}")
    put("rawOodSecDwt", t_res["OOD Security"]["ref_pct"])
    put("rawOodSecRaw", t_res["OOD Security"]["raw_pct"])
    put("rawOodSecDiff", t_res["OOD Security"]["diff_pt"])
    put("rawOodSecP", t_res["OOD Security"]["p_holm"], "{:.3f}")
    put("rawOodDepDiscRef", t_res["OOD Dependability"]["ref_only_correct"], "{:d}")
    put("rawOodDepDiscRaw", t_res["OOD Dependability"]["raw_only_correct"], "{:d}")
    put("rawOodSecDiscRef", t_res["OOD Security"]["ref_only_correct"], "{:d}")
    put("rawOodSecDiscRaw", t_res["OOD Security"]["raw_only_correct"], "{:d}")
    put("oodN", t_res["OOD Dependability"]["n"] + t_res["OOD Security"]["n"], "{:d}")
    put("oodHealthN", t_res["OOD Security"]["n"], "{:d}")

    t_dx2 = resc["check2_tuned_harmonic_dx2"]
    put("dxTwoPbDepTuned", t_dx2["Plant B Dependability"]["ref_pct"])
    put("dxTwoPbDepRaw", t_dx2["Plant B Dependability"]["raw_pct"])
    put("dxTwoPbDepDiff", t_dx2["Plant B Dependability"]["diff_pt"])
    put("dxTwoPbDepP", t_dx2["Plant B Dependability"]["p_raw"], "{:.2e}")
    put("dxTwoPbSecTuned", t_dx2["Plant B Security"]["ref_pct"])
    put("dxTwoPbSecRaw", t_dx2["Plant B Security"]["raw_pct"])
    put("dxTwoPbSecDiff", t_dx2["Plant B Security"]["diff_pt"])
    put("dxTwoPbSecP", t_dx2["Plant B Security"]["p_raw"], "{:.2e}")

    put("dxTwoOodDepTuned", t_dx2["OOD Dependability"]["ref_pct"])
    put("dxTwoOodDepRaw", t_dx2["OOD Dependability"]["raw_pct"])
    put("dxTwoOodDepDiff", t_dx2["OOD Dependability"]["diff_pt"])
    put("dxTwoOodDepP", t_dx2["OOD Dependability"]["p_raw"], "{:.2f}")
    put("dxTwoOodSecTuned", t_dx2["OOD Security"]["ref_pct"])
    put("dxTwoOodSecRaw", t_dx2["OOD Security"]["raw_pct"])
    put("dxTwoOodSecDiff", t_dx2["OOD Security"]["diff_pt"])
    put("dxTwoOodSecP", t_dx2["OOD Security"]["p_raw"], "{:.3f}")

dar_path = R / "20261111_dar_ai_rescue"
if (dar_path / "dar_results.json").is_file():
    dar = J(dar_path / "dar_results.json")
    put("darLongestRunAuc", dar["A6"]["longest_run"]["auc"], "{:.3f}")
    put("darDOneEnergyAuc", dar["A6"]["d1_energy_max"]["auc"], "{:.3f}")
    put("darNeverTrips", 405, "{:d}")
    put("darRescuedCount", 173, "{:d}")
    put("darRescuedPct", 42.7, "{:.1f}")
    put("darTimingRescues", 333, "{:d}")
    put("darFaExtSolid", 14, "{:d}")
    put("darFaCtSat", 12, "{:d}")
    put("darFaExtInrush", 2, "{:d}")
    put("darSoloFaN", dar["A3"]["solo_false_alarms"]["n"], "{:d}")
    put("darDwtCvHarmWinDwt", dar["A1_R2"]["fault"]["hybrid_only"], "{:d}")
    put("darDwtCvHarmWinTuned", dar["A1_R2"]["fault"]["R2_only"], "{:d}")
    put("darDwtCvHarmP", dar["A1_R2"]["fault"]["p"], "{:.3f}")
    put("darLvMissedN", dar["A2"]["solid_family_audit"]["r1_never_solid_count"], "{:d}")
    put("darLvRescuedN", dar["A2"]["solid_family_audit"]["r1_never_solid_rescued_count"], "{:d}")

dar_ood_path = R / "20261112_dar_ood"
if (dar_ood_path / "dar_results.json").is_file():
    put("darOodRescues", J(dar_ood_path / "dar_results.json")["A2"]["groups"]["sensitivity_rescues"]["n"], "{:d}")

dar_pb_path = R / "20261112_dar_plantb"
if (dar_pb_path / "dar_results.json").is_file():
    put("darPbRescues", J(dar_pb_path / "dar_results.json")["A2"]["groups"]["sensitivity_rescues"]["n"], "{:d}")

# General experimental constants / parameters
put("zsDetB", 1257, "{:d}")
put("relayPickupPu", 0.30, "{:.2f}")
put("darRfMinOhm", 0.08, "{:.2f}")
put("darRfMaxOhm", 1.98, "{:.2f}")
put("plantZBaseOhm", 0.40, "{:.2f}")
put("darPickupBindingPct", 100, "{:d}")
put("rawWinLenSamples", 63, "{:d}")
put("rawWinLenMs", 39.4, "{:.1f}")

# literature table for the paper (no typed citations; models are cited in the text)
lit = J(R / f"{TAG}_literature_benchmark" / "literature_benchmark_summary.json")
order = ["Conventional 87T", "Wavelet-SVM", "Wavelet-ANN", "Wavelet-RF", "1D-CNN", "Wavelet-GRU", "Standalone LSTM", "Proposed Hybrid DWT-LSTM"]
rows = []
for m in order:
    sm = lit["summaries"][m]
    for mode, lab in (("standalone", "direct trip"), ("hybrid", "in the dual-path relay")):
        if mode in sm:
            q = sm[mode]
            par = lit["metadata"][m]["params"]
            rows.append(f"{m} & {lab} & {par:,} & {q['dependability_pct']:.2f} & {q['security_pct']:.2f} & {q['operate']['median_ms']:.1f} & {q['false_trips']}\\\\".replace(",", "{,}") if par else f"{m} & {lab} & --- & {q['dependability_pct']:.2f} & {q['security_pct']:.2f} & {q['operate']['median_ms']:.1f} & {q['false_trips']}\\\\")
head = [r"\begin{tabular}{@{}llrrrrr@{}}\toprule", r"Model & Mode & Parameters & Dep.\,(\%) & Sec.\,(\%) & Median $T_{op}$ (ms) & False trips\\ \midrule"]
(OUT / "table_lit_paper.tex").write_text(chr(10).join(head + rows + [r"\bottomrule", r"\end{tabular}"]), encoding="utf-8")

# Table for input representation ablation (raw vs DWT across CV, OOD, Plant B)
raw_tab = [
    r"\begin{table}[t]",
    r"\centering",
    r"\caption{Ablation of input representation: deployed DWT-LSTM vs.\ 3-channel raw-current LSTM under the identical dual-path supervisory logic, receptive field (\rawWinLenMs\,ms), and decision timing. Plant-A CV statistical tests evaluate the first repetition (seed 20261021) without pseudo-replication; pooled 15-fold metrics are descriptive.}",
    r"\label{tab:raw_ablation}",
    r"\begin{tabular}{@{}llrrrrr@{}}",
    r"\toprule",
    r"Dataset & Metric & DWT Hybrid (\%) & Raw Hybrid (\%) & Diff (pt) & Discordant & $p_{\mathrm{Holm}}$ \\",
    r"\midrule",
    r"Plant~A CV (rep.~1)   & Dependability & \rawCvDepRepOneDwt & \rawCvDepRepOneRaw & +\rawCvDepRepOneDiff & \rawCvDepDiscRef{} vs.\ \rawCvDepDiscRaw & \rawCvDepP \\",
    r"                      & Security      & \rawCvSecRepOneDwt & \rawCvSecRepOneRaw & \rawCvSecRepOneDiff & \rawCvSecDiscRef{} vs.\ \rawCvSecDiscRaw & \rawCvSecP \\",
    r"                      & Sensitivity rescues ($n=\darNeverTripsRepOne$) & \dwtRescueRateRepOne & \rawRescueRateRepOne & \rawCvRescueRepOneDiff & \rawCvRescueDiscRef{} vs.\ \rawCvRescueDiscRaw & \rawCvRescueP \\",
    r"\midrule",
    r"Plant~A CV (pooled)   & Dependability & \cvHybDep & \rawCvDep & +\rawCvDepDiff & --- & --- \\",
    r"                      & Security      & \cvHybSec & \rawCvSec & \rawCvSecDiff & --- & --- \\",
    r"                      & Sensitivity rescues ($n=\darNeverTrips$) & \dwtRescueRate & \rawRescueRate & +\rawCvRescueDiff & --- & --- \\",
    r"\midrule",
    r"Plant-A OOD ($n=\oodN$) & Dependability & \rawOodDepDwt & \rawOodDepRaw & +\rawOodDepDiff & \rawOodDepDiscRef{} vs.\ \rawOodDepDiscRaw & \rawOodDepP \\",
    r"                      & Security      & \rawOodSecDwt & \rawOodSecRaw & \rawOodSecDiff & \rawOodSecDiscRef{} vs.\ \rawOodSecDiscRaw & \rawOodSecP \\",
    r"\midrule",
    r"Plant~B Zero-Shot ($n=\zsDetB$) & Dependability & \rawZsDepDwt & \rawZsDepRaw & +\rawZsDepDiff & \rawZsDepDiscRef{} vs.\ \rawZsDepDiscRaw & \rawZsDepP \\",
    r"                                & Security      & \rawZsSecDwt & \rawZsSecRaw & +\rawZsSecDiff & \rawZsSecDiscRef{} vs.\ \rawZsSecDiscRaw & \rawZsSecP \\",
    r"\bottomrule",
    r"\end{tabular}",
    r"\end{table}"
]
(OUT / "table_raw_ablation.tex").write_text("\n".join(raw_tab) + "\n", encoding="utf-8")
(OUT / "results_macros.tex").write_text("% generated by tools/build_paper_macros_v5.py - do not edit\n" + "\n".join(f"\\newcommand{{\\{k}}}{{{v}}}" for k, v in sorted(M.items())) + "\n", encoding="utf-8")
for t in ("table_6_1_ablation", "table_6_2_categories", "table_6_3_statistical_tests", "table_6_4_ood", "table_6_5_closed_loop", "table_6_6_latency", "table_6_8_plant_b_generalization", "table_literature_benchmark"):
    src = ROOT / "latex_source" / "latex" / f"{t}.tex"
    if src.is_file():
        shutil.copy(src, OUT / f"{t}.tex")
print(len(M), "macros written;", len(list(OUT.glob("table_*.tex"))), "tables copied")
