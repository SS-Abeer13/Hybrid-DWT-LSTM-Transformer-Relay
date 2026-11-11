"""D-AR: AI-rescue mechanism audit of the deployed hybrid (protocol and hypotheses: IMPLEMENTATION_PLAN.md, entry 2026-11-11 22:58, written before running).

Supports:
  --set cv       Plant-A CV (3 seeds x 5 folds, runs/20261029_v5_cv5_seeds; A0-A7)
  --set ood      Plant-A OOD (runs/20261029_v5_final; A0-A3, A5, A6)
  --set plantb   Plant-B zero-shot (runs/20261029_v5_final on Plant B; A0-A3, A5, A6)

Usage:
  python tools/dar_ai_rescue_audit.py probs [--set {cv,ood,plantb}]
  python tools/dar_ai_rescue_audit.py analyse [--set {cv,ood,plantb}]
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from scipy.stats import binomtest, mannwhitneyu

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lstm_models"))
sys.path.insert(0, str(ROOT / "tools"))

CVD = ROOT / "runs" / "20261029_v5_cv5_seeds"
FAIR = ROOT / "runs" / "20261101_v5_benchmark_fair"
FINAL_DIR = ROOT / "runs" / "20261029_v5_final"
PLANTB_FILES = [
    ROOT / "datasets" / "StressDataset_PlantBv5_20261028_212041.mat",
    ROOT / "datasets" / "StressDataset_PlantBv5Only_20261029_111005.mat",
    ROOT / "datasets" / "StressDataset_PlantBv5Only_20261029_111251.mat",
]
OOD_FILE = ROOT / "datasets" / "StressDataset_v5OOD_20261028_205712.mat"

SEEDS = (20261021, 20261022, 20261023)
DEP = "Hybrid + AI-alone path"
SEQ, DWT_W, DWELL = 32, 32, 20
SOLO_GRID = [0.99, 0.993, 0.995, 0.997, 0.998, 0.999, 0.9995, 0.9999, 0.99995, None]
DWELL_GRID = [10, 20, 30, 40]
A5_ATTRS = ("category", "hizBin", "faultType", "angleBin", "loadBin", "ctBurden_t", "noisePct_t")
C_BLUE, C_ORANGE, C_GREY, C_INK = "#2a78d6", "#eb6834", "#9a9893", "#52514e"


def logit(x):
    x = np.clip(np.asarray(x, dtype=float), 1e-9, 1 - 1e-9)
    return np.log(x / (1 - x))


def wilson(k, n, z=1.96):
    if n == 0:
        return (float("nan"), float("nan"))
    p = k / n; d = 1 + z * z / n; c = (p + z * z / (2 * n)) / d
    h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (100 * max(0.0, c - h), 100 * min(1.0, c + h))


def mcnemar(a, b):
    """a, b: bool arrays (reference, other). Returns (n_ref_only, n_other_only, exact p)."""
    n10, n01 = int(np.sum(a & ~b)), int(np.sum(~a & b))
    return n10, n01, (binomtest(n10, n10 + n01, 0.5).pvalue if n10 + n01 else 1.0)


def holm(ps):
    ps = np.asarray(ps, dtype=float); o = np.argsort(ps); m = len(ps); out = np.empty(m); run = 0.0
    for r, i in enumerate(o):
        run = max(run, min(1.0, (m - r) * ps[i])); out[i] = run
    return out


def load_cache():
    return list(np.load(CVD / "traces_cache.npz", allow_pickle=True)["traces"])


def load_results():
    """(seed, fold) -> {'settings', 'rows': {variant: {trace: row}}}"""
    out = {}
    for s in SEEDS:
        for k in range(1, 6):
            r = json.loads((CVD / f"seed_{s}" / f"fold{k}" / "result.json").read_text(encoding="utf-8"))
            out[(s, k)] = {"settings": r["summary"]["settings"], "rows": {v: {x["trace"]: x for x in rows} for v, rows in r["rows"].items()}}
    return out


# ----------------------------------------------------------------------------- relay logic
def first_run(p, thr, dwell):
    """Boolean per window index s: p[s-dwell+1 .. s] >= thr (the 'run >= DWELL' condition)."""
    b = (p >= thr).astype(np.int32)
    c = np.concatenate([[0], np.cumsum(b)])
    ok = np.zeros(len(p), dtype=bool)
    if len(p) >= dwell:
        ok[dwell - 1:] = (c[dwell:] - c[:-dwell]) == dwell
    return ok


def decide(p, thr, solo, vote, highset, dwell=DWELL):
    """Returns (trip_sample or -1, first path: 'gate' | 'solo' | 'highset' | None). Identical decisions to relay_decision."""
    ds = np.arange(len(p)) + SEQ - 1 + DWT_W
    gate = first_run(p, thr, dwell) & vote[ds]
    cand = []
    if gate.any():
        cand.append((int(ds[np.argmax(gate)]), "gate"))
    if solo is not None:
        so = first_run(p, solo, dwell)
        if so.any():
            cand.append((int(ds[np.argmax(so)]), "solo"))
    trip, path = (-1, None)
    if cand:
        trip, path = min(cand)
    if highset.any():
        hs = int(np.argmax(highset))
        if trip < 0 or hs <= trip:
            trip, path = hs, "highset"
    return trip, path


# ----------------------------------------------------------------------------- data loaders
def load_data(set_name: str):
    if set_name == "cv":
        return load_cache(), load_results(), "A"
    elif set_name == "ood":
        import train_cv_v5
        d = np.load(FINAL_DIR / "traces_cache_ood.npz", allow_pickle=True)["traces"]
        kept = [t for t in d if train_cv_v5.relaxed_ok_trace(t)]
        ai_thr = float((FINAL_DIR / "decision_threshold.txt").read_text().split()[0])
        solo_thr = float((FINAL_DIR / "decision_solo_threshold.txt").read_text().split()[0])
        dwell = int((FINAL_DIR / "decision_dwell.txt").read_text().split()[0])
        res = {(0, 0): {"settings": {DEP: {"ai_threshold": ai_thr, "solo_threshold": solo_thr, "dwell": dwell}},
                        "rows": {DEP: {i: {} for i in range(len(kept))}}}}
        return kept, res, "A"
    elif set_name == "plantb":
        import run_plant_b_generalization_v5 as G
        traces = G.load_dataset_traces(PLANTB_FILES)
        ai_thr = float((FINAL_DIR / "decision_threshold.txt").read_text().split()[0])
        solo_thr = float((FINAL_DIR / "decision_solo_threshold.txt").read_text().split()[0])
        dwell = int((FINAL_DIR / "decision_dwell.txt").read_text().split()[0])
        res = {(0, 0): {"settings": {DEP: {"ai_threshold": ai_thr, "solo_threshold": solo_thr, "dwell": dwell}},
                        "rows": {DEP: {i: {} for i in range(len(traces))}}}}
        return traces, res, "B"
    else:
        raise ValueError(f"Unknown set_name: {set_name}")


def raw_currents(traces, set_name: str):
    from stress_dataset import load_traces
    want = {t["fingerprint"] for t in traces if t["should_trip"]}
    out = {}
    if set_name == "cv":
        files = sorted({t["source_file"] for t in traces})
        for f in files:
            for t in load_traces(ROOT / "datasets" / f):
                if t["fingerprint"] in want and t["fingerprint"] not in out:
                    out[t["fingerprint"]] = (t["primary"], t["secondary"])
    elif set_name == "ood":
        for t in load_traces(OOD_FILE):
            if t["fingerprint"] in want and t["fingerprint"] not in out:
                out[t["fingerprint"]] = (t["primary"], t["secondary"])
    elif set_name == "plantb":
        for fp in PLANTB_FILES:
            for t in load_traces(fp):
                if t["fingerprint"] in want and t["fingerprint"] not in out:
                    out[t["fingerprint"]] = (t["primary"], t["secondary"])
    return out


def operating_point(prim, sec, onset, plant="A"):
    import relay87t as R
    a = R.analyse(prim, sec, plant=plant)
    idr, irr = a["idiff_rms"], a["irest_rms"]
    dyn = np.where(irr <= R.BREAKPOINT, R.SLOPE_1 * irr, R.SLOPE_2 * (irr - R.BREAKPOINT) + R.SLOPE_1 * R.BREAKPOINT)
    lim = np.maximum(R.I_PICKUP, dyn)
    post = slice(onset + R.W, None)
    m = (idr - lim)[post]
    if not np.isfinite(m).any():
        return None, a["vote"]
    t_, ph = np.unravel_index(np.nanargmax(m), m.shape)
    return {"margin_pu": float(m[t_, ph]), "id_pu": float(idr[post][t_, ph]), "ir_pu": float(irr[post][t_, ph]),
            "binding": "pickup" if R.I_PICKUP >= dyn[post][t_, ph] else "slope",
            "id_max_pu": float(np.nanmax(idr[post])), "below_pickup_all_phases": bool(np.nanmax(idr[post]) <= R.I_PICKUP)}, a["vote"]


def scenario_family(scen: str, cat: str = "") -> str:
    s = str(scen).lower()
    c = str(cat).lower()
    if "extctsat" in s or "ct-sat" in c or "ctsat" in c:
        return "ExtCTSat"
    if "ininrush" in s or "in inrush" in c:
        return "ExtInInrush"
    if s.startswith("external") or "external solid" in c or c == "external":
        return "External solid"
    if "hiz" in s or "hiz" in c:
        return "Internal HiZ"
    if "faultininrush" in s or "fault in inrush" in c:
        return "Fault in inrush"
    if "solid" in s or "solid" in c:
        return "Internal solid"
    return cat or scen


def tertile_labels(vals):
    v = np.asarray(vals, dtype=float); q = np.nanpercentile(v, [100 / 3, 200 / 3])
    return [("T1" if x <= q[0] else "T2" if x <= q[1] else "T3") if np.isfinite(x) else "nan" for x in v], q


# ----------------------------------------------------------------------------- stage 1: probabilities
def cmd_probs(args):
    import torch
    import train_trace_split as T
    torch.set_num_threads(args.threads)
    args.out.mkdir(parents=True, exist_ok=True)
    if args.set == "cv":
        traces = load_cache()
        res = load_results()
        out, done = {}, 0
        for (s, k), r in res.items():
            ck = torch.load(CVD / f"seed_{s}" / f"fold{k}" / "transformer_protection_lstm_best.pth", map_location="cpu", weights_only=False)
            c = ck["config"]
            m = T.TransformerProtectionLSTM(c["input_size"], c["hidden_size"], c["num_layers"], c["dropout"], c["bidirectional"])
            m.load_state_dict(ck["model_state_dict"]); m.eval()
            for i in sorted(r["rows"][DEP]):
                out[f"{s}_{k}_{i}"] = T.stream_probs(m, traces[i]["features"], "cpu").astype(np.float32)
            done += 1
            print(f"seed {s} fold {k}: {len(r['rows'][DEP])} traces ({done}/15)", flush=True)
        np.savez_compressed(args.out / "probs_cache.npz", **out)
        print(f"CV: {len(out)} probability sequences saved to {args.out / 'probs_cache.npz'}")
    elif args.set == "ood":
        import train_cv_v5
        d = np.load(FINAL_DIR / "traces_cache_ood.npz", allow_pickle=True)["traces"]
        kept = [t for t in d if train_cv_v5.relaxed_ok_trace(t)]
        ck = torch.load(FINAL_DIR / "transformer_protection_lstm_best.pth", map_location="cpu", weights_only=False)
        c = ck["config"]
        m = T.TransformerProtectionLSTM(c["input_size"], c["hidden_size"], c["num_layers"], c["dropout"], c["bidirectional"])
        m.load_state_dict(ck["model_state_dict"]); m.eval()
        out = {}
        for i, t in enumerate(kept):
            out[f"0_0_{i}"] = T.stream_probs(m, t["features"], "cpu").astype(np.float32)
        np.savez_compressed(args.out / "probs_cache.npz", **out)
        print(f"OOD: {len(kept)} probability sequences saved to {args.out / 'probs_cache.npz'}")
    elif args.set == "plantb":
        import run_plant_b_generalization_v5 as G
        traces = G.load_dataset_traces(PLANTB_FILES)
        ck = torch.load(FINAL_DIR / "transformer_protection_lstm_best.pth", map_location="cpu", weights_only=False)
        c = ck["config"]
        m = T.TransformerProtectionLSTM(c["input_size"], c["hidden_size"], c["num_layers"], c["dropout"], c["bidirectional"])
        m.load_state_dict(ck["model_state_dict"]); m.eval()
        out = {}
        for i, t in enumerate(traces):
            out[f"0_0_{i}"] = T.stream_probs(m, t["features"], "cpu").astype(np.float32)
        np.savez_compressed(args.out / "probs_cache.npz", **out)
        print(f"Plant B: {len(traces)} probability sequences saved to {args.out / 'probs_cache.npz'}")


# ----------------------------------------------------------------------------- stage 2: analysis
def cmd_analyse(args):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from sklearn.metrics import roc_auc_score
    plt.rcParams.update({"font.size": 9, "axes.edgecolor": C_GREY, "axes.labelcolor": C_INK, "xtick.color": C_INK, "ytick.color": C_INK,
                         "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "grid.color": "#e6e5e1", "grid.linewidth": 0.6})
    out = args.out; out.mkdir(parents=True, exist_ok=True)
    traces, res, plant = load_data(args.set)
    P = np.load(out / "probs_cache.npz")
    L, J = [], {}
    say = lambda s="": (L.append(s), print(s, flush=True))  # noqa: E731
    say("D-AR: AI-rescue mechanism audit (protocol and hypotheses written before running: IMPLEMENTATION_PLAN.md, 2026-11-11 22:58)")
    if args.set == "cv":
        say("Plant-A CV, 3 seeds x 5 folds, deployed 'Hybrid + AI-alone path'; undetectable faults (< 0.05 pu) excluded; no retraining, no tuning.")
    elif args.set == "ood":
        say("Plant-A OOD (single final model, scored once, thresholds frozen: ai_thr=0.9950, solo_thr=0.9980, dwell=20).")
    elif args.set == "plantb":
        say("Plant-B zero-shot (single final model, scored once, thresholds frozen: ai_thr=0.9950, solo_thr=0.9980, dwell=20; undetectable excluded).")
    say()

    # ---------------- A0 reproduction gate
    rec = {}
    if args.set == "cv":
        n_ok, n_all = 0, 0
        for (s, k), r in res.items():
            st = r["settings"][DEP]
            for i, row in r["rows"][DEP].items():
                t = traces[i]; p = P[f"{s}_{k}_{i}"]
                trip, path = decide(p, st["ai_threshold"], st["solo_threshold"], t["vote87"], t["highset"])
                same = (trip >= 0) == bool(row["tripped"]) and (trip == row["trip_sample"] or trip < 0)
                n_ok += same; n_all += 1
                rec[(s, k, i)] = {"trip": trip, "path": path, "thr": st["ai_threshold"], "solo": st["solo_threshold"]}
        frac = 100 * n_ok / n_all
        say(f"A0 reproduction: recomputed decisions equal the saved rows on {n_ok} / {n_all} rows ({frac:.3f} %); gate >= 99.9 %: {'PASS' if frac >= 99.9 else 'FAIL'}")
        J["A0"] = {"rows": n_all, "identical": n_ok, "pct": frac, "check": "per_trace"}
        if frac < 99.9:
            (out / "dar_report.txt").write_text("\n".join(L), encoding="utf-8"); sys.exit("A0 failed: stop (protocol)")
    elif args.set == "ood":
        st = res[(0, 0)]["settings"][DEP]
        for i, t in enumerate(traces):
            p = P[f"0_0_{i}"]
            trip, path = decide(p, st["ai_threshold"], st["solo_threshold"], t["vote87"], t["highset"], dwell=st.get("dwell", DWELL))
            rec[(0, 0, i)] = {"trip": trip, "path": path, "thr": st["ai_threshold"], "solo": st["solo_threshold"]}
        ref = json.loads((FINAL_DIR / "report_ood.json").read_text())["ood"]["Hybrid + AI-alone path"]["overall"]
        f_ok = sum(1 for i, t in enumerate(traces) if t["should_trip"] and rec[(0, 0, i)]["trip"] >= t["onset"])
        h_ok = sum(1 for i, t in enumerate(traces) if not t["should_trip"] and rec[(0, 0, i)]["trip"] < 0)
        nf = sum(1 for t in traces if t["should_trip"]); nh = sum(1 for t in traces if not t["should_trip"])
        passed = (f_ok == (nf - ref["missed"]) and h_ok == (nh - ref["false_trips"]))
        say(f"A0 reproduction: aggregate verification against report_ood.json: {f_ok}/{nf} fault correct, {h_ok}/{nh} healthy correct; gate: {'PASS' if passed else 'FAIL'}")
        J["A0"] = {"check": "aggregate_exact", "ref_file": "report_ood.json", "n_fault": nf, "n_healthy": nh, "f_correct": f_ok, "h_correct": h_ok, "passed": passed}
        if not passed:
            (out / "dar_report.txt").write_text("\n".join(L), encoding="utf-8"); sys.exit("A0 failed: stop (protocol)")
    elif args.set == "plantb":
        st = res[(0, 0)]["settings"][DEP]
        for i, t in enumerate(traces):
            p = P[f"0_0_{i}"]
            trip, path = decide(p, st["ai_threshold"], st["solo_threshold"], t["vote87"], t["highset"], dwell=st.get("dwell", DWELL))
            rec[(0, 0, i)] = {"trip": trip, "path": path, "thr": st["ai_threshold"], "solo": st["solo_threshold"]}
        ref = json.loads((ROOT / "runs" / "20261029_v5_plant_b_zeroshot" / "zero_shot_summary.json").read_text())["Proposed"]
        det_idx = [i for i, t in enumerate(traces) if not t.get("undetectable")]
        f_ok = sum(1 for i in det_idx if traces[i]["should_trip"] and rec[(0, 0, i)]["trip"] >= traces[i]["onset"])
        h_ok = sum(1 for i in det_idx if not traces[i]["should_trip"] and rec[(0, 0, i)]["trip"] < 0)
        nf = sum(1 for i in det_idx if traces[i]["should_trip"]); nh = sum(1 for i in det_idx if not traces[i]["should_trip"])
        passed = (f_ok == (nf - ref["missed_trips"]) and h_ok == (nh - ref["false_trips"]))
        say(f"A0 reproduction: aggregate verification against zero_shot_summary.json: {f_ok}/{nf} fault correct, {h_ok}/{nh} healthy correct; gate: {'PASS' if passed else 'FAIL'}")
        J["A0"] = {"check": "aggregate_exact", "ref_file": "zero_shot_summary.json", "n_fault": nf, "n_healthy": nh, "f_correct": f_ok, "h_correct": h_ok, "passed": passed}
        if not passed:
            (out / "dar_report.txt").write_text("\n".join(L), encoding="utf-8"); sys.exit("A0 failed: stop (protocol)")

    # ---------------- per-row table
    rows = []
    for (s, k), r in res.items():
        for i in r["rows"][DEP]:
            t = traces[i]
            if t.get("undetectable"):
                continue
            if args.set == "cv":
                d = r["rows"][DEP][i]
                r1 = r["rows"]["87T alone"][i]
                r1_correct, r1_tripped, r1_early = bool(r1["correct"]), bool(r1["tripped"]), bool(r1["tripped_before_fault"])
                hyb_correct, hyb_tripped, trip_sample = bool(d["correct"]), bool(d["tripped"]), d["trip_sample"]
            else:
                tr = -1
                if t["highset"].any():
                    tr = int(np.argmax(t["highset"]))
                if tr < 0 and t["vote87"].any():
                    tr = int(np.argmax(t["vote87"]))
                r1_tripped = tr >= 0
                r1_early = bool(t["should_trip"] and r1_tripped and tr < t["onset"])
                r1_correct = bool((t["should_trip"] and r1_tripped and not r1_early) or (not t["should_trip"] and not r1_tripped))
                trip = rec[(s, k, i)]["trip"]
                hyb_tripped = trip >= 0
                early = bool(t["should_trip"] and hyb_tripped and trip < t["onset"])
                hyb_correct = bool((t["should_trip"] and hyb_tripped and not early) or (not t["should_trip"] and not hyb_tripped))
                trip_sample = trip

            rows.append({"seed": s, "fold": k, "trace": i, "scenario": t["scenarioName"], "category": t["category"], "should_trip": int(t["should_trip"]),
                         "hyb_correct": hyb_correct, "hyb_tripped": hyb_tripped, "hyb_path": rec[(s, k, i)]["path"], "trip_sample": trip_sample,
                         "onset": int(t["onset"]), "r1_correct": r1_correct, "r1_tripped": r1_tripped, "r1_early": r1_early,
                         "faultType": t.get("faultType", ""), "faultResistance": t.get("faultResistance", np.nan), "hizBin": t.get("hizBin", np.nan),
                         "inceptionAngle": t.get("inceptionAngle", np.nan), "angleBin": t.get("angleBin", np.nan), "loadBin": t.get("loadBin", np.nan),
                         "loadPu": t.get("loadPu", np.nan), "ctBurden": t.get("ctBurden", np.nan), "noisePct": t.get("noisePct", np.nan),
                         "fault_pu": t.get("fault_pu", np.nan), "thr": rec[(s, k, i)]["thr"], "solo": rec[(s, k, i)]["solo"]})

    for key, lab in (("ctBurden", "ctBurden_t"), ("noisePct", "noisePct_t")):
        f_ids = [j for j, r in enumerate(rows) if r["should_trip"]]
        labs, q = tertile_labels([rows[j][key] for j in f_ids])
        for j, l in zip(f_ids, labs):
            rows[j][lab] = l
        J.setdefault("tertile_edges", {})[key] = q.tolist()
    F = [r for r in rows if r["should_trip"]]; H = [r for r in rows if not r["should_trip"]]
    dep = lambda v: 100 * np.mean([x["hyb_correct"] for x in v])  # noqa: E731
    say(f"Rows: {len(F)} fault, {len(H)} healthy. Hybrid {dep(F):.2f} / {dep(H):.2f}; R1 (87T alone) {100*np.mean([x['r1_correct'] for x in F]):.2f} / {100*np.mean([x['r1_correct'] for x in H]):.2f}")
    say()

    # ---------------- A1 overlap matrices
    say("A1 overlap matrix vs R1 = 87T alone (all detectable rows)")
    def cls_fault(r):
        if r["r1_correct"]:
            return "R1 right"
        return "R1 early (pre-fault trip)" if r["r1_early"] else "R1 never trips"
    cells = defaultdict(list)
    for r in F:
        cells[(cls_fault(r), "hybrid right" if r["hyb_correct"] else "hybrid wrong")].append(r)
    for (a, b), v in sorted(cells.items()):
        say(f"  fault  | {a:26s} | {b:12s} | n = {len(v):5d} | hybrid first path: {dict(Counter(x['hyb_path'] for x in v))}")
    hc = defaultdict(list)
    for r in H:
        hc[("R1 quiet" if r["r1_correct"] else "R1 false trip", "hybrid quiet" if r["hyb_correct"] else "hybrid false trip")].append(r)
    for (a, b), v in sorted(hc.items()):
        say(f"  health | {a:26s} | {b:17s} | n = {len(v):5d} | hybrid first path: {dict(Counter(x['hyb_path'] for x in v))}")
    timing = cells[("R1 early (pre-fault trip)", "hybrid right")]
    sens = cells[("R1 never trips", "hybrid right")]
    sens_missed_all = cells[("R1 never trips", "hybrid right")] + cells[("R1 never trips", "hybrid wrong")]
    solo_fa = [r for r in H if not r["hyb_correct"] and r["hyb_path"] == "solo"]
    say(f"  timing rescues {len(timing)} (categories {dict(Counter(x['category'] for x in timing).most_common(6))})")
    say(f"  sensitivity rescues {len(sens)} (categories {dict(Counter(x['category'] for x in sens).most_common(6))})")
    say(f"  AI false alarms (healthy, R1 quiet, hybrid trips): {len(hc[('R1 quiet', 'hybrid false trip')])}; solo-first false trips overall: {len(solo_fa)}")
    J["A1_R1"] = {f"fault|{a}|{b}": len(v) for (a, b), v in cells.items()} | {f"healthy|{a}|{b}": len(v) for (a, b), v in hc.items()}

    # R2: tuned harmonic 87T (extended grid)
    say(); say("A1 overlap matrix vs R2 = validation-tuned harmonic 87T, extended grid (frozen setting)")
    J["A1_R2"] = {}
    if args.set == "cv":
        excl = set()
        for l in (ROOT / "documents" / "baselines" / "hr_missing_traces.txt").read_text().splitlines()[2:]:
            f_, i_, *_ = [x.strip() for x in l.split(",")]; excl.add((f_, int(i_)))
        bad = {i for i, t in enumerate(traces) if (t["source_file"], int(t["source_index"])) in excl}
        r2 = {(x["seed"], x["fold"], x["trace"]): x for x in json.loads((FAIR / "n6c_tuned_rows_ext.json").read_text())["tuned"]}
        for flag, name in ((1, "fault"), (0, "healthy")):
            ks = [r for r in rows if r["should_trip"] == flag and r["trace"] not in bad and (r["seed"], r["fold"], r["trace"]) in r2 and not r2[(r["seed"], r["fold"], r["trace"])].get("undetectable")]
            a = np.array([r2[(r["seed"], r["fold"], r["trace"])]["correct"] for r in ks]); b = np.array([r["hyb_correct"] for r in ks])
            n10, n01, p = mcnemar(a, b)
            only_h = [r for r, x, y in zip(ks, a, b) if y and not x]
            say(f"  {name:7s} n = {len(ks)}: R2 {100*a.mean():.2f} %, hybrid {100*b.mean():.2f} %; R2-only correct {n10}, hybrid-only correct {n01}, exact McNemar p = {p:.3g}")
            say(f"           hybrid-only correct by category: {dict(Counter(x['category'] for x in only_h).most_common(8))}")
            say(f"           R2-only correct by category:     {dict(Counter(r['category'] for r, x, y in zip(ks, a, b) if x and not y).most_common(8))}")
            J["A1_R2"][name] = {"n": len(ks), "R2_pct": 100 * a.mean(), "hybrid_pct": 100 * b.mean(), "R2_only": n10, "hybrid_only": n01, "p": p}
            if flag == 1:
                for r, x in zip(ks, a):
                    r["r2_correct"] = bool(x)
    else:
        label_key = "plantA_OOD" if args.set == "ood" else "plantB_main"
        r2_rows = json.loads((FAIR / "dx2_tuned_harmonic_ood_plantb_rows.json").read_text())[label_key]
        r2_by_src = {tuple(x["src"]): x for x in r2_rows}
        for flag, name in ((1, "fault"), (0, "healthy")):
            ks = [r for r in rows if r["should_trip"] == flag and not r.get("undetectable")]
            a = np.array([r2_by_src[(traces[r["trace"]]["source_file"], int(traces[r["trace"]]["source_index"]))]["correct"] for r in ks])
            b = np.array([r["hyb_correct"] for r in ks])
            n10, n01, p = mcnemar(a, b)
            only_h = [r for r, x, y in zip(ks, a, b) if y and not x]
            say(f"  {name:7s} n = {len(ks)}: R2 {100*a.mean():.2f} %, hybrid {100*b.mean():.2f} %; R2-only correct {n10}, hybrid-only correct {n01}, exact McNemar p = {p:.3g}")
            say(f"           hybrid-only correct by category: {dict(Counter(x['category'] for x in only_h).most_common(8))}")
            say(f"           R2-only correct by category:     {dict(Counter(r['category'] for r, x, y in zip(ks, a, b) if x and not y).most_common(8))}")
            J["A1_R2"][name] = {"n": len(ks), "R2_pct": 100 * a.mean(), "hybrid_pct": 100 * b.mean(), "R2_only": n10, "hybrid_only": n01, "p": p}
            if flag == 1:
                for r, x in zip(ks, a):
                    r["r2_correct"] = bool(x)
    say()

    # ---------------- A2 87T operating point (raw currents)
    say("A2 87T operating point (relay87t.analyse on raw CT currents; margin = Id - max(pickup, slope(Ir)), max from one cycle after onset)")
    raw = raw_currents(traces, args.set)
    op, vote_mismatch = {}, 0
    for i in sorted({r["trace"] for r in F}):
        t = traces[i]
        if t["fingerprint"] not in raw:
            continue
        o, v = operating_point(*raw[t["fingerprint"]], int(t["onset"]), plant=plant)
        vote_mismatch += int(not np.array_equal(v, t["vote87"]))
        op[i] = o
    say(f"  consistency: recomputed 87T vote differs from cached vote on {vote_mismatch} of {len(op)} fault traces")
    for r in F:
        o = op.get(r["trace"])
        r.update({"margin_pu": o["margin_pu"] if o else np.nan, "id_pu": o["id_pu"] if o else np.nan, "ir_pu": o["ir_pu"] if o else np.nan,
                  "binding": o["binding"] if o else "", "id_max_pu": o["id_max_pu"] if o else np.nan,
                  "below_pickup": o["below_pickup_all_phases"] if o else None})
    for name, grp in (("sensitivity rescues", sens), ("R1-never-trips, hybrid also wrong", cells[("R1 never trips", "hybrid wrong")]), ("timing rescues", timing)):
        if not grp:
            continue
        bp = [x["below_pickup"] for x in grp if x["below_pickup"] is not None]
        say(f"  {name:36s} n = {len(grp):4d}: binding {dict(Counter(x['binding'] for x in grp))}; Id below pickup on all phases {sum(bp)} ({100*np.mean(bp):.1f} %); "
            f"median Id_max {np.nanmedian([x['id_max_pu'] for x in grp]):.3f} pu, median margin {np.nanmedian([x['margin_pu'] for x in grp]):+.3f} pu")
    
    J["A2"] = {"vote_mismatch": vote_mismatch, "n": len(op), "groups": {}}
    for name, grp in (("sensitivity_rescues", sens), ("joint_misses", cells[("R1 never trips", "hybrid wrong")]), ("timing_rescues", timing)):
        if not grp:
            continue
        bp = [x["below_pickup"] for x in grp if x["below_pickup"] is not None]
        J["A2"]["groups"][name] = {
            "n": len(grp),
            "binding": dict(Counter(x["binding"] for x in grp)),
            "below_pickup_count": int(sum(bp)),
            "below_pickup_pct": float(100 * np.mean(bp)) if bp else 0.0,
            "median_id_max_pu": float(np.nanmedian([x["id_max_pu"] for x in grp])),
            "median_margin_pu": float(np.nanmedian([x["margin_pu"] for x in grp])),
        }

    # Solid-family analysis
    r1_never = [r for r in F if not r["r1_correct"] and not r["r1_early"]]
    solid_r1_never = [r for r in r1_never if r["scenario"].startswith("Internal_LVSolid") or r["category"] == "Internal LV solid"]
    solid_rfs = [r["faultResistance"] for r in solid_r1_never if np.isfinite(r.get("faultResistance", np.nan))]
    all_solid = [r for r in F if r["scenario"].startswith("Internal_LVSolid") or r["category"] == "Internal LV solid"]
    unique_solid_tids = sorted({r["trace"] for r in all_solid})
    rf_ge_1p5 = [tid for tid in unique_solid_tids if traces[tid].get("faultResistance", 0) >= 1.5]
    rf_ge_1p5_low_pu = [tid for tid in rf_ge_1p5 if traces[tid].get("fault_pu", 1.0) < 0.3]
    J["A2"]["solid_family_audit"] = {
        "r1_never_solid_count": len(solid_r1_never),
        "r1_never_solid_rescued_count": sum(1 for r in solid_r1_never if r["hyb_correct"]),
        "rf_min": float(np.min(solid_rfs)) if solid_rfs else None,
        "rf_max": float(np.max(solid_rfs)) if solid_rfs else None,
        "rf_median": float(np.median(solid_rfs)) if solid_rfs else None,
        "unique_solid_traces": len(unique_solid_tids),
        "unique_solid_rf_ge_1p5_count": len(rf_ge_1p5),
        "unique_solid_rf_ge_1p5_low_pu_count": len(rf_ge_1p5_low_pu),
    }

    import relay87t as R
    fig, ax = plt.subplots(figsize=(6.4, 4.4), dpi=150)
    irg = np.linspace(0, 2, 400); dyn = np.where(irg <= R.BREAKPOINT, R.SLOPE_1 * irg, R.SLOPE_2 * (irg - R.BREAKPOINT) + R.SLOPE_1 * R.BREAKPOINT)
    ax.plot(irg, np.maximum(R.I_PICKUP, dyn), color=C_INK, lw=2, label="87T operate boundary (pickup 0.30 pu, slopes 25 / 60 %)")
    hit = [x for x in F if x["r1_correct"] and np.isfinite(x["ir_pu"])]
    if hit:
        rs = np.random.RandomState(0); hit_sub = [hit[j] for j in rs.choice(len(hit), min(600, len(hit)), replace=False)]
        ax.scatter([x["ir_pu"] for x in hit_sub], [x["id_pu"] for x in hit_sub], s=8, color=C_GREY, alpha=0.35, lw=0, label=f"faults 87T trips (sample {len(hit_sub)})")
    miss = [x for x in cells[("R1 never trips", "hybrid wrong")] if np.isfinite(x["ir_pu"])]
    if miss:
        ax.scatter([x["ir_pu"] for x in miss], [x["id_pu"] for x in miss], s=22, facecolor="none", edgecolor=C_ORANGE, lw=1.2, label=f"both miss (n = {len(miss)})")
    sv = [x for x in sens if np.isfinite(x["ir_pu"])]
    if sv:
        ax.scatter([x["ir_pu"] for x in sv], [x["id_pu"] for x in sv], s=22, color=C_BLUE, edgecolor="#fcfcfb", lw=0.6, label=f"AI sensitivity rescue (n = {len(sv)})")
    ax.set_xlim(0, 2); ax.set_ylim(0, 1.2); ax.set_xlabel("restraint current Ir (pu, 1-cycle RMS)"); ax.set_ylabel("differential current Id (pu)")
    ax.set_title(f"Where 87T-missed faults sit on the operating characteristic\n(set = {args.set})", fontsize=9, color=C_INK)
    ax.legend(fontsize=7, frameon=True, facecolor="#fcfcfb", edgecolor="none", loc="upper right"); fig.tight_layout(); fig.savefig(out / "fig_dar_operating_point.png"); plt.close(fig)
    say()

    # ---------------- A3 score audit of solo-path trips
    say("A3 score audit of every solo-first trip (confirmed score c = min of last 20 outputs)")
    def audit(r):
        p = P[f"{r['seed']}_{r['fold']}_{r['trace']}"]; solo = r["solo"]
        b = p >= solo
        runs, cur = [], 0
        for x in b:
            cur = cur + 1 if x else 0; runs.append(cur)
        conf = np.lib.stride_tricks.sliding_window_view(p, DWELL).min(1)
        row_at = int(r["trip_sample"]) - DWT_W
        f = traces[r["trace"]]["features"][min(max(row_at, 0), len(traces[r["trace"]]["features"]) - 1)]
        return {"longest_run": int(max(runs)) if runs else 0, "peak_logit_margin": float(logit(conf.max()) - logit(solo)),
                "t_cross_ms": (r["trip_sample"] - r["onset"]) / 1.6 if r["should_trip"] else None,
                "h2_ratio_max": float(f[9:12].max()), "d1_energy_max": float(f[[0, 3, 6]].max())}
    solo_rescue = [r for r in F if r["hyb_correct"] and r["hyb_path"] == "solo"]
    for r in solo_rescue + solo_fa:
        r.update(audit(r))
    J["A3"] = {}
    for name, grp, key in (("solo-path fault trips (rescues)", solo_rescue, "solo_rescues"), ("solo-path false trips", solo_fa, "solo_false_alarms")):
        if grp:
            lr = np.array([x["longest_run"] for x in grp]); pm = np.array([x["peak_logit_margin"] for x in grp])
            say(f"  {name:32s} n = {len(grp):4d}: longest run above tau_solo median {np.median(lr):.0f} samples [IQR {np.percentile(lr,25):.0f}-{np.percentile(lr,75):.0f}], "
                f"peak logit margin median {np.median(pm):.2f}")
            J["A3"][key] = {
                "n": len(grp),
                "longest_run_median": float(np.median(lr)),
                "longest_run_iqr": [float(np.percentile(lr, 25)), float(np.percentile(lr, 75))],
                "peak_logit_margin_median": float(np.median(pm)),
                "peak_logit_margin_iqr": [float(np.percentile(pm, 25)), float(np.percentile(pm, 75))],
            }
    if solo_rescue:
        tc = np.array([x["t_cross_ms"] for x in solo_rescue])
        say(f"  solo rescues: operate time after onset median {np.median(tc):.1f} ms, p90 {np.percentile(tc,90):.1f} ms, max {tc.max():.1f} ms")
        J["A3"]["operate_time_ms"] = {
            "median": float(np.median(tc)),
            "p90": float(np.percentile(tc, 90)),
            "max": float(tc.max()),
        }
    sens_solo = [x for x in sens if x["hyb_path"] == "solo"]
    say(f"  sensitivity rescues by first path: {dict(Counter(x['hyb_path'] for x in sens))}; timing rescues by first path: {dict(Counter(x['hyb_path'] for x in timing))}")
    J["A3"]["first_paths"] = {
        "sensitivity_rescues": dict(Counter(x["hyb_path"] for x in sens)),
        "timing_rescues": dict(Counter(x["hyb_path"] for x in timing)),
    }
    # p(t) galleries
    for name, grp, fn in (("AI sensitivity rescues (internal faults the 87T never trips)", sens_solo, "fig_dar_pt_rescues.png"),
                          ("AI-alone false trips (healthy traces)", solo_fa, "fig_dar_pt_false_alarms.png")):
        by = defaultdict(list)
        for x in sorted(grp, key=lambda x: (x["trace"], x["seed"])):
            by[x["category"]].append(x)
        g = [x for c in sorted(by) for x in by[c][:max(40 // max(1, len(by)), 40 - sum(min(len(v), 40 // max(1, len(by))) for c2, v in by.items() if c2 != c))]][:40]
        if not g:
            continue
        nc = min(5, len(g)); nr = int(np.ceil(len(g) / nc))
        fig, axs = plt.subplots(nr, nc, figsize=(2.4 * nc, 1.7 * nr), dpi=120, sharey=True, squeeze=False)
        for a, r in zip(axs.flat, g):
            p = P[f"{r['seed']}_{r['fold']}_{r['trace']}"]; tms = (np.arange(len(p)) + SEQ - 1 + DWT_W) / 1.6
            conf = np.concatenate([np.full(DWELL - 1, np.nan), np.lib.stride_tricks.sliding_window_view(p, DWELL).min(1)])
            a.plot(tms, logit(p), color=C_GREY, lw=0.8); a.plot(tms, logit(conf), color=C_BLUE, lw=1.6)
            a.axhline(logit(r["solo"]), color=C_ORANGE, lw=1, ls="--")
            if r["onset"] >= 0:
                a.axvline(r["onset"] / 1.6, color=C_INK, lw=0.8, ls=":")
            a.axvline(r["trip_sample"] / 1.6, color=C_ORANGE, lw=1)
            a.set_title(f"{r['scenario'][:14]} #{r['trace']}", fontsize=6.5, color=C_INK); a.tick_params(labelsize=6); a.set_ylim(-12, 14)
        for a in list(axs.flat)[len(g):]:
            a.axis("off")
        fig.suptitle(f"{name}: logit p(t) (grey), confirmed score (blue), AI-alone threshold (dashed), onset (dotted), trip (orange); x = ms", fontsize=8, color=C_INK)
        fig.tight_layout(); fig.savefig(out / fn); plt.close(fig)
    say()

    # ---------------- A6 rescue vs false alarm
    say("A6 solo rescues vs solo false alarms: can one quantity tell them apart? (AUC, direction-free = max(AUC, 1-AUC))")
    J["A6"] = {}
    if solo_rescue and solo_fa:
        y = np.array([1] * len(solo_rescue) + [0] * len(solo_fa))
        for q in ("longest_run", "peak_logit_margin", "h2_ratio_max", "d1_energy_max"):
            x = np.array([r[q] for r in solo_rescue + solo_fa]); auc = roc_auc_score(y, x)
            p = mannwhitneyu(x[y == 1], x[y == 0]).pvalue
            say(f"  {q:18s} rescue median {np.median(x[y==1]):9.3f} | false-alarm median {np.median(x[y==0]):9.3f} | AUC {max(auc,1-auc):.3f} ({'rescue higher' if auc >= 0.5 else 'rescue lower'}) | Mann-Whitney p = {p:.2g}")
            J["A6"][q] = {"auc": float(max(auc, 1 - auc)), "rescue_higher": bool(auc >= 0.5), "p": float(p)}
        best = max(J["A6"].values(), key=lambda d: d["auc"])["auc"]
        say(f"  rule 1: best AUC {best:.3f} -> " + ("a quantity separates them (>= 0.80): report as POST-HOC observation, not a trip rule" if best >= 0.80
                                                    else "no quantity reaches 0.80: the score alone cannot tell a rescue from a false alarm; no persistence claim"))
        fa_cats = Counter(scenario_family(r["scenario"], r["category"]) for r in solo_fa)
        say(f"  solo false alarms by scenario family: {dict(fa_cats.most_common(8))}")
        J["A6"]["solo_false_alarms_by_family"] = dict(fa_cats.most_common(8))
    say()

    # ---------------- A4 sweep (CV only)
    if args.set == "cv":
        say("A4 trade-off (DESCRIPTIVE, test rows, not used to choose anything): AI-alone threshold sweep at each fold's gated threshold and dwell 20")
        keys = [(r["seed"], r["fold"], r["trace"], r["should_trip"], r["onset"], r["thr"]) for r in rows]
        def score_sweep(solo_fn, dwell):
            ok_f = ok_h = nf = nh = solo_first_f = solo_first_h = 0
            for s, k, i, st, on, thr in keys:
                t = traces[i]; p = P[f"{s}_{k}_{i}"]
                trip, path = decide(p, thr, solo_fn(s, k), t["vote87"], t["highset"], dwell)
                if st:
                    nf += 1; c = trip >= 0 and trip >= on; ok_f += c; solo_first_f += c and path == "solo"
                else:
                    nh += 1; ok_h += trip < 0; solo_first_h += trip >= 0 and path == "solo"
            return {"dependability_pct": 100 * ok_f / nf, "security_pct": 100 * ok_h / nh, "missed": nf - ok_f, "false_trips": nh - ok_h,
                    "solo_first_fault_trips": solo_first_f, "solo_first_false_trips": solo_first_h}
        sweep = []
        for g in SOLO_GRID:
            d = score_sweep(lambda s, k, g=g: g if g is None else max(g, 0.0), DWELL) | {"tau_solo": g}
            sweep.append(d)
            say(f"  tau_solo {('off' if g is None else g):>8}: dep {d['dependability_pct']:6.2f} sec {d['security_pct']:6.2f} | missed {d['missed']:4d} false {d['false_trips']:4d} | solo-first: faults {d['solo_first_fault_trips']:4d}, false {d['solo_first_false_trips']:4d}")
        deployed = score_sweep(lambda s, k: res[(s, k)]["settings"][DEP]["solo_threshold"], DWELL) | {"tau_solo": "deployed (per fold)"}
        say(f"  deployed per-fold thresholds   : dep {deployed['dependability_pct']:6.2f} sec {deployed['security_pct']:6.2f} (must equal the headline)")
        say("  dwell sweep at the deployed per-fold thresholds:")
        dw = []
        for d_ in DWELL_GRID:
            d = score_sweep(lambda s, k: res[(s, k)]["settings"][DEP]["solo_threshold"], d_) | {"dwell": d_}
            dw.append(d)
            say(f"    dwell {d_:3d} ({d_/1.6:5.1f} ms): dep {d['dependability_pct']:6.2f} sec {d['security_pct']:6.2f} | missed {d['missed']:4d} false {d['false_trips']:4d}")
        J["A4"] = {"solo_sweep": sweep, "deployed": deployed, "dwell_sweep": dw}
        fig, ax = plt.subplots(figsize=(5.6, 4.2), dpi=150)
        pts = [d for d in sweep if d["tau_solo"] is not None]
        ax.plot([d["security_pct"] for d in pts], [d["dependability_pct"] for d in pts], color=C_BLUE, lw=2, marker="o", ms=5, label="AI-alone threshold sweep")
        for d in pts:
            ax.annotate(f"{d['tau_solo']}", (d["security_pct"], d["dependability_pct"]), fontsize=6.5, color=C_INK, xytext=(4, -3), textcoords="offset points")
        off = sweep[-1]
        ax.scatter([off["security_pct"]], [off["dependability_pct"]], marker="s", s=40, color=C_INK, zorder=3, label="AI-alone path off (gated only)")
        ax.scatter([deployed["security_pct"]], [deployed["dependability_pct"]], marker="D", s=46, color=C_ORANGE, edgecolor="#fcfcfb", zorder=4, label="deployed (per-fold tuned)")
        ax.set_xlabel("security (%)"); ax.set_ylabel("dependability (%)")
        ax.set_title("Dependability vs security as the AI-alone threshold moves\n(plant-A CV test rows, descriptive only)", fontsize=9, color=C_INK)
        ax.legend(fontsize=7, frameon=False, loc="lower left"); fig.tight_layout(); fig.savefig(out / "fig_dar_tradeoff.png"); plt.close(fig)
        say()

    # ---------------- A5 physical conditions
    say("A5 hybrid success among faults the 87T never trips (sensitivity-missed set), by physical condition; Wilson 95 %")
    J["A5"] = {}
    for attr in A5_ATTRS:
        g = defaultdict(list)
        for r in sens_missed_all:
            val = str(r.get(attr))
            if val != "nan" and val != "None":
                g[val].append(r["hyb_correct"])
        allg = defaultdict(int)
        for r in F:
            val = str(r.get(attr))
            if val != "nan" and val != "None":
                allg[val] += 1
        if not g:
            continue
        say(f"  {attr}:")
        J["A5"][attr] = {}
        for v in sorted(g):
            k, n = sum(g[v]), len(g[v]); lo, hi = wilson(k, n)
            say(f"     {v:22s} 87T-missed {n:4d} of {allg[v]:5d} faults | hybrid rescues {k:4d} = {100*k/n:5.1f} % [{lo:5.1f}, {hi:5.1f}]")
            J["A5"][attr][v] = {"missed_by_87T": n, "faults": allg[v], "rescued": k, "pct": 100 * k / n, "ci95": [lo, hi]}
    hz = J["A5"].get("hizBin", {})
    if "2.0" in hz and "3.0" in hz:
        fig, ax = plt.subplots(figsize=(5.2, 3.4), dpi=150)
        labels = {"1.0": "bin 1\n(Id 1 pu..pickup)", "2.0": "bin 2\n(pickup..limit)", "3.0": "bin 3\n(limit..lower)"}
        bins = [b for b in ("1.0", "2.0", "3.0") if b in hz]
        vals = [hz[b]["pct"] for b in bins]; err = np.array([[hz[b]["pct"] - hz[b]["ci95"][0], hz[b]["ci95"][1] - hz[b]["pct"]] for b in bins]).T
        ax.bar(range(len(bins)), vals, width=0.55, color=C_BLUE, yerr=err, ecolor=C_INK, capsize=3)
        for j, b in enumerate(bins):
            ax.text(j, hz[b]["ci95"][1] + 2, f"{hz[b]['rescued']} / {hz[b]['missed_by_87T']}", ha="center", va="bottom", fontsize=7, color=C_INK)
        ax.set_xticks(range(len(bins))); ax.set_xticklabels([labels[b] for b in bins], fontsize=7); ax.set_ylim(0, 100); ax.set_ylabel("rescued by the hybrid (%)")
        ax.set_title("Internal high-impedance faults the 87T never trips:\nshare the hybrid still trips, by HiZ bin (95 % Wilson)", fontsize=9, color=C_INK)
        ax.grid(axis="x", visible=False); fig.tight_layout(); fig.savefig(out / "fig_dar_hiz_bins.png"); plt.close(fig)
    say()

    # ---------------- A7 classifier ablation (CV only)
    if args.set == "cv":
        say("A7 classifier ablation on the sensitivity-missed set (B2 tuned same-feature models in hybrid mode, common set); exact McNemar vs the deployed LSTM, Holm over 6")
        b2 = defaultdict(dict)
        for s in SEEDS:
            for k in range(1, 6):
                d = json.loads((FAIR / "b2_equal_search" / f"final_seed{s}_fold{k}.json").read_text())
                for name, v in d.items():
                    for x in v["hybrid"]:
                        b2[name][(x["seed"], x["fold"], x["trace"])] = x
        sm = [r for r in sens_missed_all if r["trace"] not in bad]
        names = list(b2); ps, lines = [], []
        J["A7"] = {}
        for name in names:
            ks = [r for r in sm if (r["seed"], r["fold"], r["trace"]) in b2[name]]
            a = np.array([r["hyb_correct"] for r in ks]); b = np.array([b2[name][(r["seed"], r["fold"], r["trace"])]["correct"] for r in ks])
            n10, n01, p = mcnemar(a, b); ps.append(p)
            lines.append((name, len(ks), 100 * a.mean(), 100 * b.mean(), n10, n01, p))
        ph = holm(ps)
        for (name, n, pa, pb, n10, n01, p), q in zip(lines, ph):
            say(f"  {name:14s} n = {n:4d}: deployed LSTM {pa:5.1f} %, {name} hybrid {pb:5.1f} % | deployed-only {n10:3d}, {name}-only {n01:3d} | p = {p:.3g}, p_Holm6 = {q:.3g}")
            J["A7"][name] = {"n": n, "deployed_pct": pa, "model_pct": pb, "deployed_only": n10, "model_only": n01, "p": p, "p_holm6": float(q)}
        dep_rate = lines[0][2] if lines else float("nan")
        others = [x for x in lines if x[0] != "Proposed LSTM"]
        n_close = sum(1 for x in others if x[3] >= dep_rate - 5)
        say(f"  H-AR5 count: {n_close} of {len(others)} non-LSTM same-feature models reach >= deployed rate - 5 pt ({dep_rate - 5:.1f} %)")
        say()

    # ---------------- hypotheses
    say("Hypotheses (as pre-registered)")
    J["hypotheses"] = {}
    if args.set == "cv":
        hz_share = np.mean([x["scenario"].startswith("Internal_HiZ") for x in sens]) if sens else float("nan")
        bp = [x["below_pickup"] for x in sens if x["below_pickup"] is not None]
        h1 = (hz_share >= 0.70, (np.mean(bp) if bp else 0) >= 0.80)
        say(f"  H-AR1: HiZ share of sensitivity rescues {100*hz_share:.1f} % (>= 70 %: {h1[0]}); Id below pickup on all phases {100*np.mean(bp):.1f} % (>= 80 %: {h1[1]})"
            f" -> {'CONFIRMED' if all(h1) else 'PARTLY REJECTED' if any(h1) else 'REJECTED'}")
        J["hypotheses"]["H-AR1"] = {
            "verdict": "CONFIRMED" if all(h1) else "PARTLY REJECTED" if any(h1) else "REJECTED",
            "hiz_share_pct": float(100 * hz_share),
            "below_pickup_pct": float(100 * np.mean(bp)) if bp else 0.0,
        }
        fii = np.mean([x["scenario"] == "Stress_FaultInInrush" for x in timing]) if timing else float("nan")
        gate_share = np.mean([x["hyb_path"] == "gate" for x in timing]) if timing else float("nan")
        h2 = (fii >= 0.70, gate_share > 0.5)
        say(f"  H-AR2: Stress_FaultInInrush share of timing rescues {100*fii:.1f} % (>= 70 %: {h2[0]}); first path gate {100*gate_share:.1f} % (majority: {h2[1]})"
            f" -> {'CONFIRMED' if all(h2) else 'PARTLY REJECTED' if any(h2) else 'REJECTED'}")
        J["hypotheses"]["H-AR2"] = {
            "verdict": "CONFIRMED" if all(h2) else "PARTLY REJECTED" if any(h2) else "REJECTED",
            "fault_in_inrush_share_pct": float(100 * fii),
            "first_path_gate_pct": float(100 * gate_share),
        }
        if solo_rescue and solo_fa:
            m1 = np.median([x["longest_run"] for x in solo_rescue]); m0 = np.median([x["longest_run"] for x in solo_fa]); h3 = (m1 >= 60, m0 < 40)
            say(f"  H-AR3: median longest run, rescues {m1:.0f} (>= 60: {h3[0]}), false alarms {m0:.0f} (< 40: {h3[1]}) -> {'CONFIRMED' if all(h3) else 'PARTLY REJECTED' if any(h3) else 'REJECTED'}")
            J["hypotheses"]["H-AR3"] = {
                "verdict": "CONFIRMED" if all(h3) else "PARTLY REJECTED" if any(h3) else "REJECTED",
                "longest_run_rescues": float(m1),
                "longest_run_false_alarms": float(m0),
            }
        if "2.0" in hz and "3.0" in hz:
            say(f"  H-AR4: HiZ bin 2 {hz['2.0']['pct']:.1f} % vs bin 3 {hz['3.0']['pct']:.1f} % (bin 2 > bin 3: {hz['2.0']['pct'] > hz['3.0']['pct']}) -> "
                f"{'CONFIRMED' if hz['2.0']['pct'] > hz['3.0']['pct'] else 'REJECTED'}")
            J["hypotheses"]["H-AR4"] = {
                "verdict": "CONFIRMED" if hz['2.0']['pct'] > hz['3.0']['pct'] else "REJECTED",
                "hiz_bin_2_pct": float(hz['2.0']['pct']),
                "hiz_bin_3_pct": float(hz['3.0']['pct']),
            }
        say(f"  H-AR5: {n_close} of {len(others)} (>= 3 needed) -> {'CONFIRMED' if n_close >= 3 else 'REJECTED'}")
        J["hypotheses"]["H-AR5"] = {
            "verdict": "CONFIRMED" if n_close >= 3 else "REJECTED",
            "n_close": int(n_close),
            "n_total": len(others),
        }
    elif args.set in ("ood", "plantb"):
        bp = [x["below_pickup"] for x in sens if x["below_pickup"] is not None]
        bp_pct = float(100 * np.mean(bp)) if bp else 0.0
        h6 = bp_pct >= 90.0
        say(f"  H-AR6: Id below pickup on all phases {bp_pct:.1f} % (>= 90 %: {h6}) -> {'CONFIRMED' if h6 else 'REJECTED'}")
        J["hypotheses"]["H-AR6"] = {"verdict": "CONFIRMED" if h6 else "REJECTED", "below_pickup_pct": bp_pct, "n_rescues": len(sens)}

        if args.set == "plantb":
            ext_ct_solid = [x for x in solo_fa if scenario_family(x["scenario"], x["category"]) in ("ExtCTSat", "External solid")]
            ext_pct = float(100 * len(ext_ct_solid) / len(solo_fa)) if solo_fa else 0.0
            med_run = float(np.median([x["longest_run"] for x in solo_fa])) if solo_fa else 0.0
            h7_1, h7_2 = (ext_pct >= 80.0, med_run >= 100.0)
            h7_verdict = "CONFIRMED" if (h7_1 and h7_2) else "PARTLY REJECTED" if (h7_1 or h7_2) else "REJECTED"
            say(f"  H-AR7: external CT-sat / solid share {ext_pct:.1f} % (>= 80 %: {h7_1}); median longest run {med_run:.0f} (>= 100: {h7_2}) -> {h7_verdict}")
            J["hypotheses"]["H-AR7"] = {"verdict": h7_verdict,
                                        "external_share_pct": ext_pct, "median_longest_run": med_run,
                                        "ext_ct_solid_count": len(ext_ct_solid), "total_solo_fa": len(solo_fa)}

        if solo_rescue and solo_fa:
            non_d1_all_below = all(J["A6"][q]["auc"] < 0.80 for q in ("longest_run", "peak_logit_margin", "h2_ratio_max"))
            d1_above = J["A6"].get("d1_energy_max", {}).get("auc", 0.0) >= 0.80
            h8 = non_d1_all_below and d1_above
            h8_verdict = "CONFIRMED" if h8 else "REJECTED"
            say(f"  H-AR8: non-D1 AUCs < 0.80 ({non_d1_all_below}), D1 AUC >= 0.80 ({d1_above}) -> {h8_verdict}")
            J["hypotheses"]["H-AR8"] = {"verdict": h8_verdict,
                                        "non_d1_all_below_0p80": bool(non_d1_all_below), "d1_energy_auc": float(J["A6"].get("d1_energy_max", {}).get("auc", 0.0))}

        if args.set == "plantb":
            h6_holds = J["hypotheses"]["H-AR6"]["verdict"] == "CONFIRMED"
            say()
            say(f"Decision Rule 1 check: H-AR6 on Plant B is {J['hypotheses']['H-AR6']['verdict']} -> "
                + ("Paper wording: 'the AI-alone path keeps its low-current sensitivity on plant B but loses its security against external faults with CT saturation'"
                   if h6_holds else "Paper wording: report the measured mechanism split without that sentence"))
            J["decision_rules"] = {
                "rule_1_wording": "the AI-alone path keeps its low-current sensitivity on plant B but loses its security against external faults with CT saturation"
                                  if h6_holds else "report measured split without transfer sentence",
                "rule_2": "no new trip rule or veto proposed; D1-energy confound noted for future work",
                "rule_3_label": "post-hoc mechanism analysis, final model scored once",
            }

    # ---------------- files
    cols = ["seed", "fold", "trace", "scenario", "category", "should_trip", "cell", "hyb_correct", "hyb_path", "trip_sample", "onset", "r1_correct", "r1_early", "r2_correct",
            "faultType", "faultResistance", "hizBin", "inceptionAngle", "angleBin", "loadBin", "loadPu", "ctBurden", "noisePct", "fault_pu",
            "id_pu", "ir_pu", "margin_pu", "binding", "id_max_pu", "below_pickup", "thr", "solo", "longest_run", "peak_logit_margin", "t_cross_ms", "h2_ratio_max", "d1_energy_max"]
    for r in F:
        r["cell"] = f"{cls_fault(r)} / {'hybrid right' if r['hyb_correct'] else 'hybrid wrong'}"
    for r in H:
        r["cell"] = f"{'R1 quiet' if r['r1_correct'] else 'R1 false trip'} / {'hybrid quiet' if r['hyb_correct'] else 'hybrid false trip'}"
    audit_rows = [r for r in rows if not (r["should_trip"] and r["r1_correct"] and r["hyb_correct"]) and not (not r["should_trip"] and r["hyb_correct"] and r["r1_correct"])]
    with open(out / "dar_cases.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore"); w.writeheader()
        for r in sorted(audit_rows, key=lambda x: (x["cell"], x["category"], x["trace"], x["seed"])):
            w.writerow({c: r.get(c, "") for c in cols})
    say(); say(f"Files: dar_cases.csv ({len(audit_rows)} rows = every off-diagonal / disagreement row with its parameters), dar_results.json, fig_dar_*.png")
    (out / "dar_report.txt").write_text("\n".join(L), encoding="utf-8")
    (out / "dar_results.json").write_text(json.dumps(J, indent=1, default=float), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["probs", "analyse"])
    ap.add_argument("--set", choices=["cv", "ood", "plantb"], default="cv")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--threads", type=int, default=2)
    a = ap.parse_args()
    if a.out is None:
        if a.set == "cv":
            a.out = ROOT / "runs" / "20261111_dar_ai_rescue"
        elif a.set == "ood":
            a.out = ROOT / "runs" / "20261112_dar_ood"
        elif a.set == "plantb":
            a.out = ROOT / "runs" / "20261112_dar_plantb"
    {"probs": cmd_probs, "analyse": cmd_analyse}[a.mode](a)


if __name__ == "__main__":
    main()
