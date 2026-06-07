# Step 12 — Intensity Analysis (`step12_intensity.py`)

This document describes **Step 12** of the microscopy pipeline: background-corrected fluorescence intensity measurement per ROI (bacterium or droplet) over time. It is written so a maintainer with less coding experience can understand the purpose, inputs, outputs, and algorithm without reading the code first.

---

## Table of contents

1. [Purpose (in plain language)](#purpose-in-plain-language)
2. [Glossary for this step](#glossary-for-this-step)
3. [Inputs](#inputs)
4. [Outputs](#outputs)
5. [What the script does (step-by-step)](#what-the-script-does-step-by-step)
6. [Background methods (detailed)](#background-methods-detailed)
7. [Matching images to ROI ZIPs](#matching-images-to-roi-zips)
8. [Standalone activation](#standalone-activation)
9. [Important notes and pitfalls](#important-notes-and-pitfalls)
10. [Parameter tuning guide](#parameter-tuning-guide)
11. [Troubleshooting](#troubleshooting)

---

## Purpose (in plain language)

We have:

- **Images** — TIFFs (e.g. one per time point and channel) showing fluorescence.
- **ROIs** — Regions of interest: either **bacteria** (one ZIP per timepoint with many small ROIs) or **droplets** (one ZIP per chip/channel with one ROI per droplet).

Step 12 does the following:

1. For each image, load the right ROIs (bacteria or droplets).
2. For each ROI, take the pixels inside it (“target pixels”).
3. Define a **background** region (depending on the chosen method) and compute a **background value** (e.g. mean of darker pixels in that region).
4. Subtract that background from the target pixels, then compute a **signal value** (e.g. mean of the brighter corrected pixels).
5. Write one row per ROI (with chip, channel, time, droplet ID, background value, corrected intensity) to a CSV.

Optionally, it can also save a **corrected image** (TIFF) per input image, where the background has been subtracted for visual quality control.

So: **input = images + ROI ZIPs; output = CSV of per-ROI intensities + optional corrected TIFFs.**

---

## Glossary for this step

| Term | Meaning |
|------|--------|
| **ROI** | Region of interest — a polygon (from ImageJ/Fiji) defining one bacterium or one droplet. |
| **Target** | What we measure: either each **bacterium** ROI or each **droplet** ROI. Controlled by `target_type` (1 = Bacterium, 2 = Droplet). |
| **Background** | Pixels used to estimate the local or global fluorescence “floor”. We take a percentile of these pixels (e.g. 75th) and use their mean as the background value to subtract. |
| **Background method** | How we choose which pixels count as background: **1** = Local Circle, **2** = Whole Droplet, **3** = Grid Tile. |
| **Local Circle** | A circle of radius `local_radius` around the target, intersected with the parent droplet. Only valid when target = Bacterium. |
| **Whole Droplet** | All pixels inside the droplet that contains the target. Used for both bacterium and droplet targets. |
| **Grid Tile** | The image is split into `grid_n × grid_n` tiles; the background for an ROI is the background of the tile that contains the ROI’s centre. |
| **bg_perc** | Percentile for background: we take pixels **below** this percentile in the background region and use their mean. E.g. 75 = “mean of the darker 75% of background pixels”. |
| **sig_perc** | Percentile for signal: after subtracting background from target pixels, we take pixels **above** this percentile and use their mean. E.g. 75 = “mean of the brighter 25% of corrected target pixels”. |
| **Droplet DB** | In-memory database: spatial index (STRtree) of droplet polygons so we can quickly find “which droplet contains this bacterium?”. |
| **Core key** | A shortened filename stem used to match an image to a bacteria ROI ZIP (e.g. strip suffix after channel name so `C1_control_T=0_GFP_BestZ.tif` matches `C1_control_T=0_GFP_Simple Segmentation.tif.zip`). |

---

## Inputs

| Parameter | Type | Meaning |
|-----------|------|--------|
| `root_dir` | str | Experiment root folder (e.g. `I:\...\split_images`). Under it we expect `<Chip>/<Channel>/...`. |
| `chips` | list of str | Chip IDs to process (e.g. `["C1", "C2"]`). |
| `channels` | list of str | Channel names (e.g. `["GFP", "mCherry"]`). |
| `target_folder` | str | Name of the folder containing TIFF images under each channel (e.g. `"tilled image"` or `"Best Z"`). |
| `bact_zip_name` | str | Subfolder under each channel where **bacteria** ROI ZIPs live (e.g. `"bacteria validation"`). One ZIP per timepoint. |
| `drop_zip_name` | str | Folder name where **droplet** ROI ZIPs live (often under chip or channel, e.g. `"zip"`). One ZIP per chip/channel, reused for all timepoints. |
| `bg_method` | int | **1** = Local Circle, **2** = Whole Droplet, **3** = Grid Tile. |
| `target_type` | int | **1** = measure each bacterium ROI, **2** = measure each droplet ROI. |
| `bg_perc` | float | Background percentile (e.g. 75). Pixels **below** this in the background region define the background level. |
| `sig_perc` | float | Signal percentile in the **corrected** target pixels (e.g. 75). Pixels **above** this define the signal (top (100−sig_perc)% of corrected pixels). |
| `min_area` | float | Minimum ROI area (pixels). ROIs smaller than this are skipped (removes tiny/noisy ROIs). |
| `grid_n` | int | For method 3: image is split into `grid_n × grid_n` tiles. |
| `local_radius` | float | For method 1: search radius in pixels for the local circle around each bacterium. |
| `save_corrected` | bool | If `True`, save a background-corrected TIFF per input image under `intensity analysis/corrected images/` for visual QC. |
| `update_ui` | callable or None | Optional `(progress: float, status: str) -> None` for the GUI progress bar and status text. |
| `is_processing` | callable or None | Optional `() -> bool`. If provided, the step checks this in loops; when it returns `False`, processing stops (user cancel). |

---

## Outputs

- **Folder:** `<root_dir>/<Chip>/<Channel>/intensity analysis/`
- **CSV:** `intensity_<Chip>_<Channel>.csv`

**CSV columns:**

| Column | Description |
|--------|-------------|
| `chip` | Chip ID. |
| `channel` | Channel name. |
| `time` | Time value parsed from the TIFF filename (e.g. `T=24` → 24). |
| `BG_Method` | Background method used (e.g. `Local_Circle`, `Whole_Droplet`, `Grid_100x100`). |
| `Target_Type` | `"Bacterium"` or `"Droplet"`. |
| `Droplet_ID` | ID of the droplet this ROI belongs to. |
| `bacteria_roi_id` or `droplet_roi_id` | ROI identifier (depending on target type). |
| `bacteria_roi_px` or `droplet_roi_px` | ROI area in pixels. |
| `Background_Value` | Mean background value used for correction. |
| `Corrected_Intensity` | Signal after background subtraction (mean of top corrected pixels). |

If `save_corrected=True`:

- **Folder:** `<root_dir>/<Chip>/<Channel>/intensity analysis/corrected images/`
- **Files:** `<original_image_stem>_corrected.tif` — one per input TIFF, showing the applied background subtraction for visual QC.

---

## What the script does (step-by-step)

1. **Validate inputs** — Coerce percentiles, grid_n, local_radius to safe defaults; ensure `root_dir` exists.
2. **Discover all images** — For each (chip, channel), find TIFFs in `<root_dir>/<Chip>/<Channel>/<target_folder>/`. Count total images for progress.
3. **Per (chip, channel):**
   - Locate the **droplet** ROI ZIP (under `drop_zip_name` at channel or chip level, or via recursive search). If missing, skip this chip/channel and log an error.
   - **Build droplet DB** — Read the droplet ZIP, convert each ROI to a Shapely polygon, build an STRtree and prepared geometries for fast “point-in-droplet” queries.
   - **Index bacteria ZIPs** — If the bacteria folder exists, list all ZIPs and build two indices: by full stem and by “core key” (stem truncated after channel name) for robust matching to image filenames.
   - **For each TIFF** in the target folder:
     - Load the image (2D); if multi-page, take first slice.
     - Parse **time** from the filename (pattern `T=X`).
     - **Match bacteria ZIP** (if target = Bacterium): use core key first, then legacy exact/prefix match. If no match and target is Bacterium, skip image and continue.
     - **Create corrected image copy** (float32) only if `save_corrected=True`.
     - Call **analyze_targets_for_image** (see below).
     - Append all returned rows to a combined results list for this (chip, channel).
     - If `save_corrected=True`, clip and save the corrected image to `intensity analysis/corrected images/<stem>_corrected.tif`.
   - If there are any results, write a **DataFrame** to `intensity analysis/intensity_<Chip>_<Channel>.csv`.
4. **Return summary** — processed image count, total rows, output paths, message, and any errors.

**Inside `analyze_targets_for_image` (per image):**

- **Targets:** If target_type = Bacterium, load bacteria ROIs from the matched ZIP into a dict {name → coordinates}. If target_type = Droplet, use droplet polygons as targets (name → exterior coords).
- **Grid pre-pass (method 3 only):** Pad image to divide into `grid_n×grid_n` tiles; for each tile compute background value (percentile-based mean) and store in a cache; if `save_corrected`, subtract each tile’s background from the corresponding region of the corrected image.
- **For each target ROI:**
  - Build polygon, check area ≥ min_area; get centroid.
  - **Find parent droplet** — Query STRtree with centroid, then use prepared geometry to see which droplet contains it. Skip if none.
  - Extract **target pixels** from the image inside the ROI polygon (using bounding-box slice for speed).
  - **Background:**
    - **Method 1:** Local circle = centroid.buffer(local_radius) ∩ droplet polygon; extract pixels in that region.
    - **Method 2:** Whole droplet = all pixels inside droplet; optionally use cached background value if already computed for this droplet on this image.
    - **Method 3:** Get tile (row, col) from centroid and tile size; read background value from precomputed cache.
  - **Signal:** If background was precomputed (method 2 cache or method 3), call `calculate_signal_with_fixed_bg(target_pixels, bg_val, sig_perc)`. Otherwise call `calculate_bg_and_signal(target_pixels, bg_pixels, bg_perc, sig_perc)`.
  - **Corrected image (if save_corrected):** For method 1 or 2, apply slice-based subtraction of bg_val inside the background geometry (method 3 already applied in pre-pass).
  - Append one row (chip, channel, time, BG_Method, Target_Type, Droplet_ID, roi id, roi area, Background_Value, Corrected_Intensity) to results.
- Return the list of rows.

---

## Background methods (detailed)

- **Method 1 — Local Circle:** A circle of radius `local_radius` around the **target’s centroid** is intersected with the **parent droplet**. The pixels in that intersection are the background pixels. This gives a “local” background near each bacterium. **Only valid when target = Bacterium** (droplets don’t have a “parent” droplet in the same sense; the GUI disables Droplet target when Local Circle is selected).
- **Method 2 — Whole Droplet:** The background region is the **entire droplet** that contains the target. The mean of pixels below `bg_perc` in that droplet is computed once per droplet per image and cached, so all bacteria in the same droplet reuse the same background value (faster and consistent).
- **Method 3 — Grid Tile:** The image is divided into `grid_n × grid_n` tiles. Each tile’s background value is computed once (mean of pixels below `bg_perc` in that tile). For each ROI, we take the tile that contains the ROI’s centroid and use that tile’s background value. Good for large images with spatially varying background.

---

## Matching images to ROI ZIPs

- **Droplet ZIP:** One per chip/channel; searched under `drop_zip_name` at channel level, then chip level, then recursively. Same droplet set is used for all timepoints.
- **Bacteria ZIPs:** One per timepoint. The script builds a **core key** from the image stem by truncating after the channel name (e.g. `C1_control_T=0_GFP_BestZ` → `C1_control_T=0_GFP`). It first tries to find a bacteria ZIP whose stem (after the same truncation) equals this core key; then falls back to exact stem match; then to prefix match. This allows filenames like `C1_control_T=0_GFP_BestZ.tif` to match `C1_control_T=0_GFP_Simple Segmentation.tif.zip`.

---

## Standalone activation

Edit the example at the bottom of `step12_intensity.py` or call from Python:

```python
from step12_intensity import run_step12_intensity

summary = run_step12_intensity(
    root_dir=r"I:\08012026_aux 331 and 332 mix\split_images",
    chips=["C1"],
    channels=["GFP"],
    target_folder="tilled image",
    bact_zip_name="bacteria validation",
    drop_zip_name="zip",
    bg_method=3,           # 1=Local Circle, 2=Whole Droplet, 3=Grid Tile
    target_type=2,          # 1=Bacterium, 2=Droplet
    bg_perc=75,
    sig_perc=75,
    min_area=10,
    grid_n=100,
    local_radius=15,
    save_corrected=True,    # set to True to also save corrected TIFFs
    update_ui=None,
    is_processing=lambda: True,
)

print(summary["message"])
for p in summary["output_paths"]:
    print("Saved:", p)
```

---

## Important notes and pitfalls

- **Logging:** The step logs per‑image status (which chip/channel/image is being processed), configuration problems (missing ROIs, invalid method combinations), and CSV writes; in the GUI these detailed messages appear in the log panel and are useful for debugging ROI/filename mismatches.
- **Local Circle (method 1) is only valid for Target_Type = Bacterium.** For Droplet target, the GUI disables or switches away from Local Circle. The script also checks and skips with an error message if this combination is passed.
- **Time** is parsed from the TIFF filename with the pattern `T=X` (integer or float). If the filename doesn’t contain that pattern, `time` in the CSV will be missing/None for that row.
- **Droplet ROIs** are typically one ZIP per chip or channel and reused for all timepoints. **Bacteria ROIs** are timepoint-specific ZIPs; each image is matched to one bacteria ZIP.
- The function is designed for both **GUI** (with `update_ui` and `is_processing`) and **standalone** use (pass `None` and `lambda: True`).

---

## Parameter tuning guide

| Parameter | Effect | Typical values |
|-----------|--------|----------------|
| `bg_perc` | Higher = use darker pixels for background (more conservative). | 70–80 |
| `sig_perc` | Higher = use brighter corrected pixels for signal (more conservative, less noise). | 70–80 |
| `min_area` | Smaller ROIs (e.g. debris) are excluded. | 5–20 pixels |
| `grid_n` | Larger = finer tiles, more local background (slower). | 50–150 |
| `local_radius` | Larger = bigger circle, more pixels for local background (smoother but less local). | 10–25 pixels |

---

## Troubleshooting

| Symptom | What to check |
|---------|----------------|
| “No droplet ROI ZIP found” | Ensure `drop_zip_name` matches the folder that contains the droplet ZIP; check under both `<Chip>/<Channel>/` and `<Chip>/`. |
| “No bacteria ZIP found for …” | Ensure bacteria ZIPs exist in `<Channel>/<bact_zip_name>/` and that the filename stem (or core key) matches the image. Check the core key logic: stem is truncated after the channel name. |
| “Droplet DB not initialized” | The droplet ZIP was not found or contained no valid .roi files. Open the ZIP and confirm it has .roi entries. |
| “No intensity data generated” | All images may have been skipped (e.g. no bacteria ZIP match, or all ROIs below min_area). Run with one chip/channel and one image and check console messages. |
| Corrected images look wrong | Verify `bg_method` and `target_type`; for Local Circle, ensure target is Bacterium. Check that the right folder (`target_folder`) and channel are used. |

For more on the code structure (functions, order of operations), read the comments in `step12_intensity.py`; they mirror this document.
