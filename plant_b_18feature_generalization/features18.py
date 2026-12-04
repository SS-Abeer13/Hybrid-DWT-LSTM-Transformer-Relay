"""
18-feature LSTM input = the deployed 12 DWT/harmonic features + 6 physical Id/Ir restraint-plane features.

This module is a self-contained record of the feature extension used in the plant-to-plant
generalization experiment (see README.md). It adds nothing to, and changes nothing in, the
existing pipeline: it imports the repository's own `features12` and `relay87t` modules and
layers the 6 extra features on top.

The 6 extra features are the per-phase differential RMS (Id) and restraint RMS (Ir) in per-unit,
exactly as the conventional 87T mirror computes them (relay87t.analyse -> one-cycle sliding true
RMS). They give the network the current MAGNITUDE / restraint context that the 12 texture-only
features discard. Because per-unit magnitude is plant-invariant, these features transfer across
plants where the pure wavelet/harmonic texture does not (see the results in README.md).

To integrate this into the main training/evaluation pipeline, the same two functions were added to
`lstm_models/features12.py` and selected via a `plant18` feature-mode in the train/eval scripts;
the exact edits are listed in README.md ("Integrating into the pipeline"). This file lets the
feature vector be reproduced standalone.

Usage (from the repository root, with lstm_models importable):
    from plant_b_18feature_generalization.features18 import trace_features18
    X = trace_features18(primary_ct_amps, secondary_ct_amps, plant="B")   # [T-WINDOW, 18]
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

# Make the repository's lstm_models package importable when this file is run from the repo root.
_LSTM_DIR = Path(__file__).resolve().parent.parent / "lstm_models"
if _LSTM_DIR.is_dir() and str(_LSTM_DIR) not in sys.path:
    sys.path.insert(0, str(_LSTM_DIR))

import relay87t  # noqa: E402  the 87T mirror the pipeline already uses, for Id/Ir in per-unit
from features12 import WINDOW, trace_features, plant_compensated_diff  # noqa: E402


def magnitude_features(primary: np.ndarray, secondary: np.ndarray, i_nom: float | None = None,
                       plant: str = "A") -> np.ndarray:
    """[T x 3] HV / LV CT-secondary amps -> [T-WINDOW x 6] float32: [Id_A Id_B Id_C Ir_A Ir_B Ir_C] (pu).

    Alignment: trace_features() row k uses samples (k+1 .. k+WINDOW); relay87t's sliding RMS at
    index (WINDOW+k) uses the same samples, so taking rows [WINDOW:] lines up 1:1 with the 12 DWT
    feature rows. NaN (window not yet full) -> 0.
    """
    a = relay87t.analyse(primary, secondary, i_nom=i_nom, plant=plant)
    idr = np.nan_to_num(a["idiff_rms"], nan=0.0)   # [T x 3] per-unit differential RMS
    irr = np.nan_to_num(a["irest_rms"], nan=0.0)   # [T x 3] per-unit restraint RMS
    m = np.concatenate([idr, irr], axis=1)          # [T x 6]
    return m[WINDOW:].astype(np.float32)            # aligned to the 12 DWT feature rows


def trace_features18(primary: np.ndarray, secondary: np.ndarray, i_nom: float | None = None,
                     plant: str = "A") -> np.ndarray:
    """[T x 3] HV / LV CT-secondary amps -> [T-WINDOW x 18]: the 12 DWT/harmonic features + 6 Id/Ir features."""
    base = trace_features(plant_compensated_diff(primary, secondary, plant=plant))  # [n x 12]
    mag = magnitude_features(primary, secondary, i_nom=i_nom, plant=plant)          # [n x 6]
    return np.concatenate([base, mag], axis=1).astype(np.float32)                   # [n x 18]
