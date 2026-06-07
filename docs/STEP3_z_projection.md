# Step 3 — Best Z Selection (`step3_z_projection.py`)

This document describes **Step 3** of the microscopy pipeline: converting 3D Z-stacks into single 2D “Best Z” images by selecting the sharpest slice per tile. It is written for future maintainers.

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

The microscope often saves **Z-stacks** (many 2D slices at different focus heights). For downstream analysis we want a single 2D image per timepoint. Step 3:

1. **Finds** 3D TIFFs in `<Chip>/<Channel>/Original Images/` (or equivalent).
2. **Splits** each Z-stack into a **grid of tiles** (e.g. 10×10). This handles samples that are not flat: different regions can have “best focus” at different Z heights.
3. **For each tile**, computes a **focus score** (Laplacian variance) at every Z slice and **selects the sharpest** slice for that tile.
4. **Stitches** the best tiles back together into one 2D image and **crops** to the original size (removing padding).
5. **Writes** the result as `*_BestZ.tif` with ImageJ metadata (stage position, calibration) copied from the input.

So: **input = 3D TIFFs (Z-stacks); output = 2D Best Z TIFFs** in `<Chip>/<Channel>/Best Z/`.

---

## Glossary for this step

| Term | Meaning |
|------|--------|
| **Best Z** | The Z slice (focus plane) that is sharpest for a given image region; we pick it per tile and stitch. |
| **Laplacian variance** | A measure of sharpness: higher variance = sharper edges. Computed with OpenCV after a light Gaussian blur. |
| **grid_size** | Number of tiles per row and column (e.g. 10 → 10×10 grid). Larger grid = more local focus choice, more computation. |

---

## Inputs

| Parameter | Type | Meaning |
|-----------|------|--------|
| `root_dir` | str | Experiment root; under it we expect `<Chip>/<Channel>/Original Images/`. |
| `grid_size` | int | Tiles per row/column (e.g. 10 for 10×10). |
| `target_chips` | list | Chip names to process (e.g. `["C1", "C2"]`). |
| `update_ui` | callable or None | Progress/status callback. |
| `is_processing` | callable or None | Cancel check. |

---

## Outputs

- **Folder:** `<root_dir>/<Chip>/<Channel>/Best Z/`
- **Files:** One `*_BestZ.tif` per input 3D TIFF (same base name with `_BestZ` before extension). 2D only (YX); metadata (Real_Time, Stage_X_um, Stage_Y_um, Calibration_X_um, Index_*) preserved from input.

---

## What the script does (step-by-step)

1. **Build task list:** For each target chip, find `Original Images` folder under each channel; collect all `.tif`/`.tiff` paths. Each task = (filepath, output_folder, grid_size).
2. **Optional:** Skip files that already have a corresponding `_BestZ.tif` (resume).
3. **process_z_task** (per file, can run in multiprocessing pool):
   - Load 3D stack; get metadata from input TIFF.
   - If 2D, copy as-is. If 3D: split into grid tiles → for each tile stack (same tile at all Z), compute focus score per Z → take best Z per tile → stitch tiles → crop to original size.
   - Write output TIFF with ImageJ metadata (Info JSON, resolution from Calibration_X_um).
4. **Collect** results; report processed count and message.

---

## Standalone activation

```python
from step3_z_projection import run_step3_z_projection
run_step3_z_projection(
    root_dir=r"C:\exp",
    grid_size=10,
    target_chips=["C1", "C2"],
    update_ui=None,
    is_processing=lambda: True,
)
```

---

## Important notes and pitfalls

- **Logging:** For each Z‑stack, the step prints when Best‑Z processing starts and when the output file is written; in the GUI these lines appear in the log panel.
- **OpenCV:** Requires `opencv-python` for Laplacian focus scoring.
- **Grid size:** Larger grid (e.g. 100) gives more local best focus but is slower. Typical range 10–20.
- **Multiprocessing:** Uses a process pool; ensure `root_dir` and paths are accessible from worker processes.

---

## Troubleshooting

| Symptom | What to check |
|---------|----------------|
| “Skipped … Unexpected dims” | Input must be 2D or 3D (Y, X) or (Z, Y, X). Check TIFF dimensions. |
| Blurry regions in output | Increase `grid_size` so focus is chosen more locally. |
| Slow run | Reduce pool size or grid_size; Z-stacks and many tiles are costly. |
| Missing metadata in output | Input TIFF should have ImageJ Info tag (e.g. from Step 1). |

For code-level detail, see comments in `step3_z_projection.py`.
