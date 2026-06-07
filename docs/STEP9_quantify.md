# Step 9 — Quantification (`step9_quantify.py`)

This document describes **Step 9** of the microscopy pipeline: matching bacteria ROIs to droplets and computing per-droplet counts (or biomass) over time, with an optional circular include-region per chip. It is written for future maintainers.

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

We have **bacteria ROIs** (one ZIP per timepoint, from Step 7) and **droplet ROIs** (one ZIP per chip/channel, from Step 8). Step 9:

1. **Loads** droplet polygons and builds a **spatial index** (STRtree) so we can quickly find “which droplet contains this point?”
2. **For each timepoint**, loads the corresponding bacteria ROI ZIP and, for each bacterium, finds the droplet that contains its centroid.
3. **Optionally** applies a **per-chip circular include-region**: only bacteria whose centroid falls inside the circle contribute (used to exclude edge artefacts).
4. **Aggregates** per droplet: either **Count** (number of bacteria) or **Biomass** (sum of ROI areas in pixels).
5. **Writes** one CSV per (chip, channel) with columns Chip, Time, Droplet_ID, metric, Channel.

So: **input = bacteria + droplet ROI ZIPs; output = per-droplet counts/biomass CSVs** in `<Chip>/<Channel>/Counts/`.

---

## Glossary for this step

| Term | Meaning |
|------|--------|
| **Bacteria ROI** | One polygon per detected bacterium; stored in a ZIP per timepoint (e.g. `bacteria validation`). |
| **Droplet ROI** | One polygon per droplet; one ZIP per chip/channel (e.g. `zip`). |
| **STRtree** | Shapely spatial index: given a point, quickly returns candidate polygons that might contain it. |
| **Circle filter** | Optional: only bacteria whose centroid is inside a user-defined circle (per chip) are counted; used to ignore edge artefacts. |
| **metric** | Either **Count** (number of bacteria per droplet) or **Biomass** (sum of bacterium ROI areas in pixels). |

---

## Inputs

| Parameter | Type | Meaning |
|-----------|------|--------|
| `root_dir` | str | Experiment root; under it Chip/Channel/... |
| `target_chips` | list | Chip names to process. |
| `bacteria_folder_name` | str | Folder name for bacteria ROI ZIPs (e.g. `"bacteria validation"`). |
| `droplet_folder_name` | str | Folder name for droplet ROI ZIPs (e.g. `"zip"`). |
| `threshold` | float | Minimum bacterium ROI area (pixels); smaller ROIs are excluded. |
| `metric` | str | `"Count"` or `"Biomass"`. |
| `use_circle_filter` | bool | If True, apply per-chip circle; only bacteria inside the circle count. |
| `circle_defs` | dict or None | Map chip name to `{"center_x", "center_y", "radius"}` in image pixels. |
| `update_ui` / `is_processing` | callable or None | Progress and cancel. |

---

## Outputs

- **Folder:** `<root_dir>/<Chip>/<Channel>/Counts/`
- **File:** `bacteria_counts_<Chip>_<Channel>.csv`
- **Columns:** Chip, Time, Droplet_ID, &lt;metric&gt;, Channel (metric column name is the value of `metric`).

---

## What the script does (step-by-step)

1. For each target chip, find channel subfolders; locate bacteria folder and droplet folder (by name).
2. Load droplet ROI ZIP; build list of Shapely polygons and STRtree; get droplet names.
3. For each timepoint (from bacteria ZIP filenames or image list): load bacteria ROI ZIP for that timepoint; for each bacterium polygon compute centroid; query STRtree and determine containing droplet; optionally test centroid against circle_defs for that chip; if inside (or no filter), add to that droplet’s count or biomass.
4. Build DataFrame: one row per (Chip, Time, Droplet_ID, metric, Channel).
5. Write CSV per (chip, channel). Report progress and return summary.

---

## Standalone activation

```python
from step9_quantify import run_step9_quantify
run_step9_quantify(
    root_dir=r"C:\exp",
    target_chips=["C1"],
    bacteria_folder_name="bacteria validation",
    droplet_folder_name="zip",
    threshold=4.0,
    metric="Biomass",
    use_circle_filter=False,
    circle_defs=None,
    update_ui=None,
    is_processing=lambda: True,
)
```

---

## Important notes and pitfalls

- **Logging:** The step logs how many droplet ROIs are loaded from the droplet ZIP and, for each timepoint, how many bacteria ROIs were loaded from the bacteria ZIP; these `[Step 9]`‑style messages appear in the GUI log so you can monitor progress.
- **ROI ZIPs:** Bacteria and droplet segmentations must exist from Step 7 and Step 8. Folder names must match (e.g. `bacteria validation`, `zip`).
- **roifile + shapely:** Used to read .roi and build polygons/spatial index.
- **Circle filter:** Applied in memory only; no ROIs are modified on disk. The GUI can provide a tool to draw the circle and pass pixel coords as `circle_defs`.
- **Metric column:** Output column name equals the `metric` value (e.g. `Biomass` or `Count`); Step 10 may expect a specific name.

---

## Troubleshooting

| Symptom | What to check |
|---------|----------------|
| No bacteria/droplet folder found | Ensure folder names match (`bacteria_folder_name`, `droplet_folder_name`) and Step 7/8 have been run. |
| Empty or missing rows | Check that bacteria ROI ZIPs exist per timepoint and that droplet ZIP contains valid .roi files. Threshold may be excluding all small ROIs. |
| Wrong counts | Verify circle_defs (center and radius in pixels) if using circle filter; check that droplet and bacteria images share the same coordinate system. |

For code-level detail, see comments in `step9_quantify.py`.
