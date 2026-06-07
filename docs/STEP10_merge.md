# Step 10 — Merge & Master Table (`step10_merge.py`)

This document describes **Step 10** of the microscopy pipeline: merging droplet metadata (area, position) with per-droplet bacteria counts from Step 9, applying unit conversion, and writing per-chip CSVs plus a master long-format CSV. It is written for future maintainers.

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

Step 9 produced **per-droplet counts** (or biomass) per time and channel. We also have **droplet metadata** (area, position, etc.) from Fiji or another source. Step 10:

1. **Finds** droplet metadata CSVs (e.g. in a folder named `csv`) and bacteria count CSVs (e.g. in `Counts`) for each chip/channel.
2. **Merges** them on **Droplet ID** (and possibly Time, Channel).
3. **Converts** units if needed: e.g. pixel areas to microns using a magnification scale (10x, 20x, 40x).
4. **Computes** derived fields: **Volume** (spherical cap formula), **log_Volume**, and optionally **bins** by log10(Volume).
5. **Writes** merged CSVs per chip/channel and **concatenates** everything into a **MASTER** CSV for downstream analysis (e.g. Step 11, Step 12, or external tools).

So: **input = count CSVs + droplet metadata CSVs; output = merged CSVs + MASTER_merged_bacteria_count.csv**.

---

## Glossary for this step

| Term | Meaning |
|------|--------|
| **Droplet metadata** | CSV with Droplet_ID and measurements (area, position, etc.); often from Fiji or a previous analysis. |
| **Counts** | Output of Step 9: Chip, Time, Droplet_ID, Count (or Biomass), Channel. |
| **mag** | Magnification (10x, 20x, 40x) used to convert pixels to microns (µm/pixel scale). |
| **Volume** | Derived from droplet size using a spherical cap formula (fixed contact angle ~32°). |
| **MASTER** | Single long-format CSV combining all chips/channels for the whole experiment. |

---

## Inputs

| Parameter | Type | Meaning |
|-----------|------|--------|
| `root_dir` | str | Experiment root. |
| `target_chips` | list | Chip names to process. |
| `drop_folder_name` | str | Folder name for droplet metadata CSVs (e.g. `"csv"`). |
| `counts_folder_name` | str | Folder name for count CSVs (e.g. `"Counts"`). |
| `input_unit` | str | `"Pixels"` or `"Microns"` for droplet measurements. |
| `mag` | str | `"10x"`, `"20x"`, or `"40x"` for pixel-to-micron conversion. |
| `update_ui` / `is_processing` | callable or None | Progress and cancel. |

---

## Outputs

- **Per-chip/channel:** `<root_dir>/<Chip>/<Channel>/Counts/merged_<...>.csv` (exact name may depend on input filenames).
- **Master:** `<root_dir>/MASTER_merged_bacteria_count.csv` — concatenation of all merged tables (long format: Well/Chip, Channel, Time, Droplet, Count, Volume, etc.).

---

## What the script does (step-by-step)

1. For each target chip and channel, locate droplet metadata CSV(s) in `drop_folder_name` and count CSV(s) in `counts_folder_name`.
2. Merge on Droplet_ID (and Time/Channel as needed). If input_unit is Pixels, convert using mag (10x=0.65, 20x=0.33, 40x=0.16 µm/pixel typically).
3. Compute Volume (spherical cap formula, fixed angle), log_Volume, and optional Bins_vol / Bins_vol_txt (log10(Volume) bins).
4. Write merged CSV per chip/channel.
5. Concatenate all merged DataFrames; write MASTER_merged_bacteria_count.csv. Return paths and message.

---

## Standalone activation

```python
from step10_merge import run_step10_merge
run_step10_merge(
    root_dir=r"C:\exp",
    target_chips=["C1"],
    drop_folder_name="csv",
    counts_folder_name="Counts",
    input_unit="Pixels",
    mag="10x",
    update_ui=None,
    is_processing=lambda: True,
)
```

---

## Important notes and pitfalls

- **Logging:** For each chip the step logs which droplet CSV is used and, for each count CSV, which file is being merged and where the merged CSV is written; these `[Step 10]` messages appear in the GUI log.
- **Magnification scale:** 10x=0.65, 20x=0.33, 40x=0.16 µm/pixel (or as in code); adjust if your optics differ.
- **Volume formula:** Spherical cap with fixed theta (e.g. 32°); change in code if droplet geometry differs.
- **Column names:** Merge keys (Droplet_ID, Time, Channel) must match between metadata and count CSVs.

---

## Troubleshooting

| Symptom | What to check |
|---------|----------------|
| No droplet/count CSVs found | Check folder names and that Step 9 has been run; ensure metadata CSVs exist where the script looks. |
| Merge produces empty or wrong rows | Verify Droplet_ID (and Time, Channel) match between count and metadata files. |
| Wrong Volume values | Check input_unit and mag; confirm pixel scale and volume formula (theta) in code. |

For code-level detail, see comments in `step10_merge.py`.
