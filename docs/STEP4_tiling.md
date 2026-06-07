# Step 4 — Tiling & Stitching (`step4_tiling.py`)

This document describes **Step 4** of the microscopy pipeline: stitching multiple field-of-view (FOV) images into large composite images using stage position metadata. It is written for future maintainers.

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

After Step 2 and 3 we have images per chip/channel (and possibly per position). Step 4 reads a tiling config, loads TIFFs from a target folder (e.g. `Best Z`), reads stage X/Y from metadata, clusters images by spatial proximity when a chip has multiple positions, builds a canvas in micron space, and pastes each image onto the canvas. Orientation is controlled by `STAGE_X_IS_RIGHT` and `STAGE_Y_IS_UP`. Output: stitched TIFFs in `<Chip>/<Channel>/<output_folder_name>/` (e.g. `tilled image`).

---

## Glossary for this step

| Term | Meaning |
|------|--------|
| **FOV** | Field of view — one microscope acquisition at one stage position. |
| **Stitching** | Placing multiple FOV images on a single large canvas using stage coordinates. |
| **threshold_um** | Distance (microns) to cluster images into the same position. |
| **STAGE_X_IS_RIGHT / STAGE_Y_IS_UP** | Module-level flags for how stage coordinates map to image axes. |

---

## Inputs

| Parameter | Type | Meaning |
|-----------|------|--------|
| `root_dir` | str | Experiment root. |
| `config_path` | str | Tiling config (.xlsx or .csv): `chip`, `positions per chip`, `frames per position`, often `treatment`. |
| `target_chips` | list | Chip names to process. |
| `target_folder` | str | Folder under each channel with source TIFFs (e.g. `"Best Z"`). |
| `output_folder_name` | str | Folder for stitched TIFFs (e.g. `"tilled image"`). |
| `threshold_um` | float | Clustering distance in microns. |
| `update_ui` / `is_processing` | callable or None | Progress and cancel. |

---

## Outputs

- **Folder:** `<root_dir>/<Chip>/<Channel>/<output_folder_name>/`
- **Files:** Stitched TIFFs; optional debug plots (cluster layout, canvas).

---

## What the script does (step-by-step)

1. Load tiling config: chip to positions per chip, frames per position, treatment.
2. For each (chip, channel): list TIFFs in target_folder, group by time (e.g. T=X in filename).
3. Read metadata: Stage_X_um, Stage_Y_um, Calibration_X_um, image size from each TIFF.
4. Cluster by position (threshold_um); validate cluster count vs config.
5. Build canvas in microns; map stage to pixels; paste images (respecting STAGE_X_IS_RIGHT, STAGE_Y_IS_UP).
6. Write stitched TIFF and optional debug plots.

---

## Standalone activation

```python
from step4_tiling import run_step4_tiling
run_step4_tiling(root_dir=r"C:\exp", config_path=r"C:\config.xlsx", target_chips=["C1"],
                 target_folder="Best Z", output_folder_name="tilled image",
                 threshold_um=1500.0, update_ui=None, is_processing=lambda: True)
```

---

## Important notes and pitfalls

- **Logging:** The step prints which chip is being processed, which image sets/timepoints are being stitched, and which tiling scenario is used (single‑position, multi‑position, copy); watch the GUI log to follow progress tile‑by‑tile.
- **Coordinate flags:** `STAGE_X_IS_RIGHT` and `STAGE_Y_IS_UP` are hard-coded; adjust if stitching is mirrored.
- **threshold_um:** Tune per experiment so FOVs from the same position cluster together.
- **Config columns:** Normalized to lowercase: `positions per chip`, `frames per position`.

---

## Troubleshooting

| Symptom | What to check |
|---------|----------------|
| Wrong orientation / mirrored | Flip STAGE_X_IS_RIGHT or STAGE_Y_IS_UP in step4_tiling.py. |
| Cluster count mismatch | Adjust threshold_um or config. |
| Missing Stage_X_um | TIFFs need ImageJ Info from Step 1/2/3. |

For code-level detail, see comments in `step4_tiling.py`.
