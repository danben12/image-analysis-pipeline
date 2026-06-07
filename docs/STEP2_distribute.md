# Step 2 — Distribute & Rename (`step2_distribute.py`)

This document describes **Step 2** of the microscopy pipeline: organizing flat TIFF files (from Step 1) into a structured folder hierarchy by chip and channel, using spatial clustering and a configuration table. It is written so a future maintainer can understand the purpose, inputs, outputs, and algorithm without reading the code first.

---

## Table of contents

1. [Purpose (in plain language)](#purpose-in-plain-language)
2. [Glossary for this step](#glossary-for-this-step)
3. [Inputs](#inputs)
4. [Outputs](#outputs)
5. [What the script does (step-by-step)](#what-the-script-does-step-by-step)
6. [Revert / Undo](#revert--undo)
7. [Standalone activation](#standalone-activation)
8. [Important notes and pitfalls](#important-notes-and-pitfalls)
9. [Troubleshooting](#troubleshooting)

---

## Purpose (in plain language)

After Step 1, all TIFFs sit in one flat folder. Step 2:

1. **Reads metadata** from every TIFF (Stage X/Y, Real Time, channel from filename) using the ImageJ `Info` tag written in Step 1.
2. **Clusters** images by physical location: points that are close in X,Y (within distance `eps`) are grouped into one “chip”. The number of clusters must match the number of chip names in the config.
3. **Sorts** clusters in a consistent order (e.g. top row left-to-right, then bottom row) and **maps** them to the chip names from the config (first cluster → first config chip, etc.).
4. **Allocates time indices** (T_Idx): the microscope typically acquires in loops (Chip1, Chip2, … ChipN, then repeat). The script detects when a new loop starts (large time gap or return to a chip already seen in the loop) and assigns T_Idx based on config’s “first time point” and “time interval (min)”.
5. **Validates** that chip count and “first image” chip match the config.
6. **Moves and renames** each file into `<input_folder>/<Chip>/<Channel>/Original Images/<New_Filename>.tif`. New filenames include chip, treatment, T=value, and channel. A **live log** CSV records every move so the operation can be **reverted**.

So: **input = flat TIFFs + config; output = reorganized folder + live log.** Dry run mode simulates moves without touching files.

---

## Glossary for this step

| Term | Meaning |
|------|--------|
| **Chip** | One physical chip or well. The config lists chip names (e.g. C1, C2) in the order they appear in the acquisition. Clusters are mapped to these names. |
| **DBSCAN** | Clustering algorithm: points within distance `eps` belong to the same cluster. Used on (X, Y) stage positions to find distinct physical locations. |
| **eps** | DBSCAN epsilon in **microns**. Two images with stage positions within this distance are considered the same “position” (same chip). Tune based on your stage calibration. |
| **T_Idx** | Time index assigned to each image (can be float). Derived from loop number and config’s “first time point” and “time interval (min)”. |
| **Live log** | CSV file (`<timestamp>_live_log.csv`) listing every move: Original_Path, New_Path, Chip, T_Idx, etc. Used by revert to move files back. |
| **Dry run** | When True, no files are moved; only the log is written. Use to verify chip mapping and filenames before a real run. |

---

## Inputs

| Parameter | Type | Meaning |
|-----------|------|--------|
| `input_folder` | str | Directory containing the flat TIFF files. This same folder will hold the new structure: `<Chip>/<Channel>/Original Images/`. |
| `config_path` | str | Path to Excel (.xlsx) or CSV config. Must include column `chip` (chip names in order). Often also `treatment`, `first time point`, `time interval (min)`. |
| `eps` | float | DBSCAN epsilon in microns. Larger = fewer, bigger clusters. Typical values depend on stage step size (e.g. 5000–8000). |
| `dry_run` | bool | If True, only generate the live log and do not move files. |
| `update_ui` | callable or None | Optional progress/status callback for the GUI. |
| `is_processing` | callable or None | Optional cancel check; when it returns False, processing stops. |

---

## Outputs

- **Folder structure:** `<input_folder>/<Chip>/<Channel>/Original Images/` with moved and renamed TIFFs.
- **Filenames:** Include chip, treatment, and time, e.g. `C1_control_T=24_GFP_Pos000_Time0000.tif`.
- **Live log:** `<input_folder>/<timestamp>_live_log.csv` with columns: Old_Name, New_Name, Original_Path, New_Path, Status, Chip, T_Idx, Real_Time.
- **Clustering map (debug):** `<input_folder>/<timestamp>_clustering_map.png` — scatter plot of positions colored by cluster, with chip labels.

Older logs and previous clustering maps may be removed by `clean_workspace()` at the start of a run (see Important notes).

---

## What the script does (step-by-step)

1. **Load config** via `shared_utils.load_config()` (normalizes column names to lowercase). Require `chip` column.
2. **Find all `.tif` files** in `input_folder`. If none, return early.
3. **Extract metadata in parallel** (ThreadPoolExecutor): for each TIFF, read ImageJ `Info` JSON, get Stage_X_um, Stage_Y_um, Real_Time, and channel from filename (second underscore-separated part). Build a DataFrame.
4. **Clean workspace** (optional): remove old clustering maps and sometimes old logs via `clean_workspace(input_folder, keep_logs=...)`.
5. **assign_chips:**  
   - Take unique (X, Y) positions.  
   - Run DBSCAN(eps=eps, min_samples=1) on (X, Y).  
   - Compute centroid per cluster; sort by row (Y) then X to match a 2-row grid.  
   - Map clusters to config chip names in order; raise if cluster count ≠ config count.  
   - Merge chip names back into main DataFrame.  
   - Save clustering map PNG.
6. **validate_chip_count:** Number of distinct chips in data must equal number of chips in config.
7. **Merge treatment** from config into main DataFrame (on chip).
8. **allocate_time:** Sort by Real_Time, compute time gaps, detect “cycle” triggers (large gap or chip reappearance). Assign Loop_Sequence_Num, then T_Idx from config’s first time point and time interval. Merge back to main DataFrame.
9. **validate_start_order:** First image (by time) must belong to the first chip in config.
10. **distribute_files_action:** For each row, build new filename and target path; handle collisions (append _1, _2, …); write row to live log; if not dry_run, create target dir and move file.
11. Return summary: moved count, log file name, message.

---

## Revert / Undo

The module provides **revert_step2_distribute(input_folder, update_ui, is_processing)**:

1. Find the most recent `*_live_log.csv` in `input_folder`.
2. For each row, move the file from `New_Path` back to `Original_Path`.
3. Remove empty directories left behind.

The GUI has an “UNDO / REVERT LAST RUN” button that calls this. When running standalone, set `REVERT = True` in the `__main__` block to run distribution and then revert in one go (useful for testing).

---

## Standalone activation

Edit the constants at the bottom of `step2_distribute.py`, or call from Python:

```python
from step2_distribute import run_step2_distribute

summary = run_step2_distribute(
    input_folder=r"Z:\path\to\tiff_input_folder",
    config_path=r"Z:\path\to\config.xlsx",
    eps=6000.0,
    dry_run=True,  # set False to actually move files
    update_ui=None,
    is_processing=lambda: True,
)
print(summary["message"])
```

To revert the last run:

```python
from step2_distribute import revert_step2_distribute
r = revert_step2_distribute(input_folder, update_ui=None, is_processing=lambda: True)
print(r["message"])
```

---

## Important notes and pitfalls

- **Logging:** The step prints progress while reading TIFF metadata, sample filename→chip mappings after clustering, and a final summary; these messages flow into the GUI log (or console in standalone mode) so you can see which files are being interpreted and moved.
- **Config columns:** Config must have `chip`. Column names are normalized to lowercase; typical names: `chip`, `treatment`, `first time point`, `time interval (min)`. See shared_utils.load_config and the step code for exact names.
- **Cluster count:** If the number of spatial clusters (physical positions) does not match the number of chips in the config, the script raises. Adjust `eps` or fix the config.
- **Clean workspace:** `clean_workspace()` may delete previous clustering maps and optionally old logs. Preserve logs if you need to revert an earlier run.
- **Filename channel:** Channel is taken from the filename (second part when split by `_`). Must match the naming convention from Step 1.

---

## Troubleshooting

| Symptom | What to check |
|---------|----------------|
| “No .tif files found” | Ensure TIFFs are in `input_folder` (not in subfolders); Step 2 expects flat layout. |
| “No valid metadata found” | TIFFs must have ImageJ `Info` tag (written by Step 1). Re-run Step 1 or check that TIFFs are from this pipeline. |
| “Found N clusters but config has M chips” | Adjust `eps`: larger eps merges more positions into fewer clusters; smaller eps creates more clusters. Or add/remove chip rows in config to match physical setup. |
| “VALIDATION FAILED: Sequence start mismatch” | The first image (by time) is not from the first chip in the config. Check config chip order and acquisition order. |
| “Config Error: Column 'chip' not found” | Config must have a column named `chip` (after normalizing to lowercase). |
| Revert doesn’t find log | Live log is written in `input_folder`. Ensure you’re reverting in the same folder where distribution was run. |

For more on the code structure, read the comments in `step2_distribute.py`; they align with this document.
