# Step 11 — LOWESS Smoothing & Data Cleanup (`step11_focus_lowess.py`)

This document describes **Step 11** of the microscopy pipeline: post-processing the master merged CSV from Step 10 by optional drop rules, zero handling, and LOWESS smoothing of per-droplet count time series. It is written for future maintainers.

---

## Table of contents

1. [Purpose (in plain language)](#purpose-in-plain-language)
2. [Glossary](#glossary-for-this-step)
3. [Inputs](#inputs)
4. [Outputs](#outputs)
5. [What the script does (step-by-step)](#what-the-script-does-step-by-step)
6. [Standalone activation](#standalone-activation)
7. [Important notes](#important-notes-and-pitfalls)
8. [Troubleshooting](#troubleshooting)

---

## Purpose (in plain language)

The **MASTER** CSV from Step 10 has one row per (Well, Channel, Droplet, time) with a **Count** (and other columns). Step 11:

1. **Drop rules:** For user-specified (Well, Channel, time) tuples, set Count to NaN (e.g. to exclude a bad timepoint).
2. **Suspicious zero replacement:** If a droplet has Count=0 at T=0 but non-zero at T=1..5, we replace the initial 0 with NaN (likely tracking/focus artefact).
3. **Log-mean fill:** For internal zeros (0 between two non-zero values), fill with the geometric mean of the two neighbors in log space (fits exponential growth better).
4. **LOWESS smoothing:** For each droplet’s time series, apply LOWESS (locally weighted regression) to the Count (often in log space then back to linear) to reduce noise while keeping trends. Result is written to a new **Count** column (or overwritten as configured).
5. **Writes** the processed DataFrame to **output_csv**.

So: **input = MASTER CSV; output = cleaned/smoothed CSV** for plotting or further analysis.

---

## Glossary for this step

| Term | Meaning |
|------|--------|
| **Drop rules** | List of (Well, Channel, time) tuples; Count is set to NaN for those rows. |
| **Suspicious zero** | T=0 is 0 but T=1..5 have positive counts → treat as artefact, set T=0 to NaN. |
| **Log-mean fill** | Fill internal zeros with geometric mean of neighbors (in log space). |
| **LOWESS** | Locally weighted scatterplot smoothing; smooths each droplet’s Count vs time. |
| **lowess_frac** | Fraction of data used for each local fit (e.g. 0.2); larger = smoother. |

---

## Inputs

| Parameter | Type | Meaning |
|-----------|------|--------|
| `input_csv` | str | Path to MASTER merged CSV from Step 10. |
| `output_csv` | str | Path for the processed output CSV. |
| `do_replace_zero` | bool | If True, replace suspicious initial zeros with NaN. |
| `do_log_mean_fill` | bool | If True, fill internal zeros with log-mean interpolation. |
| `do_lowess` | bool | If True, apply LOWESS smoothing to Count per droplet. |
| `lowess_frac` | float | LOWESS span (e.g. 0.2). |
| `drop_rules` | list | List of (Well, Channel, time) to set Count=NaN. |
| `update_ui` / `is_processing` | callable or None | Progress and cancel. |

---

## Outputs

- **File:** `output_csv` — same structure as input with Count (and possibly other columns) modified by drop rules, zero handling, and LOWESS. Required columns: Well, Droplet, Channel, time, Count.

---

## What the script does (step-by-step)

1. Load input CSV; validate required columns (Well, Droplet, Channel, time, Count).
2. Apply drop_rules: for each (Well, Channel, time), set Count to NaN.
3. If do_replace_zero: per chip (Well), per droplet, if Count at T=0 is 0 and any of T=1..5 is non-zero, set T=0 to NaN.
4. If do_log_mean_fill: per droplet, fill internal zeros using geometric mean of neighboring values (log space); handle leading/trailing NaNs with forward/backward fill.
5. If do_lowess: per droplet time series, optionally work in log10(Count); run LOWESS (statsmodels); write smoothed values back to Count.
6. Save DataFrame to output_csv. Return summary.

---

## Standalone activation

```python
from step11_focus_lowess import run_step11_focus_lowess
run_step11_focus_lowess(
    input_csv=r"C:\MASTER.csv",
    output_csv=r"C:\MASTER_lowess.csv",
    do_replace_zero=True,
    do_log_mean_fill=True,
    do_lowess=True,
    lowess_frac=0.2,
    drop_rules=[("C1", "Ph", 0)],
    update_ui=None,
    is_processing=lambda: True,
)
```

---

## Important notes and pitfalls

- **Logging:** The step prints which phases are running (drop rules, zero replacement, log‑mean fill, LOWESS) and a final summary including output path; in the GUI these status lines are visible in the log widget.
- **statsmodels:** LOWESS requires `statsmodels`. Install with pip if missing.
- **Column names:** Script expects Well, Droplet, Channel, time, Count (exact names may vary; check code).
- **Order of operations:** Drop rules → zero replacement → log-mean fill → LOWESS. Each step is optional.
- **Parallelism:** Some steps use ProcessPoolExecutor over chips; ensure input/output paths are accessible from workers.

---

## Troubleshooting

| Symptom | What to check |
|---------|----------------|
| Missing columns | Ensure MASTER CSV has Well, Droplet, Channel, time, Count (or names used in code). |
| LOWESS error | Install statsmodels; check for NaN/Inf in Count before smoothing; consider filtering rows. |
| Too smooth / not smooth | Adjust lowess_frac (larger = smoother). |
| Drop rules not applied | Verify drop_rules format: (Well, Channel, time) with types matching the CSV. |

For code-level detail, see comments in `step11_focus_lowess.py`.
