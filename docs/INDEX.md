# Documentation Index

This folder contains **per-step documentation** for the 12-step microscopy image analysis pipeline. The goal is to give a future maintainer a clear map of the project and a detailed description of each step.

---

## Project-level documentation

| Document | Description |
|----------|-------------|
| **../README.md** | Project overview, how to run the GUI and standalone steps, configuration (including the chip config tab), project layout, maintainer notes, and suggestions for future simplification. |
| **MAINTAINER.md** (this folder) | Practical guide for the next maintainer: where to start, how to test, what to avoid. |

---

## Pipeline workflow (high level)

Data flows **sequentially** through the steps. Later steps expect the folder structure and file names produced by earlier steps.

```
  ND2 files
       │
       ▼
  Step 1: Split ND2 → TIFFs + summary CSV
       │
       ▼
  Step 2: Distribute & rename TIFFs into Chip/Channel/... layout (using config)
       │
       ▼
  Step 3: Best Z selection (one 2D image per Z-stack)
       │
       ▼
  Step 4: Tiling & stitching → large tiled images
       │
       ▼
  Step 5: Convert to HDF5 (for Ilastik)
       │
       ▼
  Step 6: Ilastik headless segmentation → segmentation TIFFs
       │
       ▼
  Step 7: Fiji bacteria macro (validates/refines bacteria ROIs)
  Step 8: Fiji droplets macro (produces droplet ROIs)
       │
       ▼
  Step 9: Quantify — match bacteria to droplets, count per droplet per time
       │
       ▼
  Step 10: Merge — droplet metadata + counts → chip CSVs + MASTER CSV
       │
       ▼
  Step 11: LOWESS smoothing (optional post-processing of counts)
       │
       ▼
  Step 12: Intensity analysis — background-corrected fluorescence per ROI
```

- **Steps 1–6:** Raw data → images → segmentation.
- **Steps 7–8:** External tools (Fiji) produce ROI ZIPs (ImageJ format).
- **Steps 9–12:** Quantification and intensity using those ROIs and the images.

All steps use the same **print + update_ui** mechanism for logging so that:

- When run from the GUI, detailed per-file/per-chip status messages appear in the bottom log panel.
- When run standalone, the exact same messages go to the console.

---

## Per-step documentation (12 files)

Each step has its own markdown file. They follow a common structure:

- **Purpose** — What the step does in one or two sentences.
- **Inputs** — Expected paths, folder names, and parameters (with types and examples where helpful).
- **Outputs** — Files and folders created, including column names for CSVs.
- **What the script does (step-by-step)** — Short algorithm description so a maintainer can follow the logic without reading the code first.
- **Standalone activation** — How to run the step from Python or an IDE (example code).
- **Important notes** — Assumptions, dependencies, tuning parameters, and known pitfalls.

### Step files

| # | File | One-line summary |
|---|------|------------------|
| 0 | **STEP0_config.md** | Define and save the chip configuration table used by later steps. |
| 1 | **STEP1_split.md** | Split ND2 files into flattened TIFFs and metadata CSV. |
| 2 | **STEP2_distribute.md** | Cluster and organize TIFFs by chip/channel using config. |
| 3 | **STEP3_z_projection.md** | Best-Z (focus) 2D projections from Z-stacks. |
| 4 | **STEP4_tiling.md** | Stitch/cluster and tile images from stage positions. |
| 5 | **STEP5_hdf5.md** | Convert images to HDF5 (full and cropped) for Ilastik. |
| 6 | **STEP6_ilastik.md** | Run Ilastik segmentation headlessly on HDF5. |
| 7 | **STEP7_fiji_bact.md** | Launch Fiji with bacteria-detection macro. |
| 8 | **STEP8_fiji_drops.md** | Launch Fiji with droplet-segmentation macro. |
| 9 | **STEP9_quantify.md** | Per-droplet quantifications from ROI segmentations. |
| 10 | **STEP10_merge.md** | Merge droplet metadata with counts; master CSV. |
| 11 | **STEP11_focus_lowess.md** | Post-process: drop rules, zero-handling, LOWESS. |
| 12 | **STEP12_intensity.md** | Background-corrected intensity per bacterium or droplet. |

---

## Quick reference: Running steps

### GUI (recommended for interactive use)

```powershell
python main_gui.py
```

Then select the step tab, set paths and parameters, and run.

### Standalone (Python)

Each step module exposes a single main function. Example:

```python
from step1_split import run_step1_split
result = run_step1_split(
    input_folder=r"C:\path\to\nd2",
    output_folder=r"C:\out",
    max_workers=2,
    overwrite=False,
    update_ui=None,
    is_processing=lambda: True,
)
```

For Step 12:

```python
from step12_intensity import run_step12_intensity
summary = run_step12_intensity(
    root_dir=r"I:\...\split_images",
    chips=["C1"],
    channels=["GFP"],
    target_folder="tilled image",
    bact_zip_name="bacteria validation",
    drop_zip_name="zip",
    bg_method=3,   # 1=Local Circle, 2=Whole Droplet, 3=Grid Tile
    target_type=2, # 1=Bacterium, 2=Droplet
    bg_perc=75,
    sig_perc=75,
    min_area=10,
    grid_n=100,
    local_radius=15,
    save_corrected=False,
    update_ui=None,
    is_processing=lambda: True,
)
print(summary["message"])
```

Exact parameters are documented in each **STEP*.md** file.

---

## Glossary (terms used across steps)

| Term | Meaning |
|------|--------|
| **Chip** | One physical chip or sample (e.g. C1, C2). The config table has one row per chip; folder layout is `<root>/<Chip>/<Channel>/...`. |
| **Channel** | Fluorescence channel (e.g. GFP, mCherry). Each channel has its own images and often its own ROIs. |
| **ROI** | Region of interest. A polygon or shape (e.g. from ImageJ/Fiji) defining a bacterium or droplet. Stored as `.roi` files inside `.zip` archives. |
| **Droplet** | A microfluidic droplet; often segmented in Fiji and stored as one ROI per droplet in a single ZIP per chip or channel. |
| **Bacteria ROIs** | One ZIP per timepoint (and usually per channel), containing one ROI per detected bacterium. Produced by the Fiji bacteria macro (Step 7). |
| **Best Z** | The in-focus slice chosen from a Z-stack (Step 3); often used as the 2D image for later analysis. |
| **Tiled image** | Large image stitched from multiple fields of view (Step 4). Folder name is often `"tilled image"` (note spelling in the codebase). |
| **Background correction** | In Step 12: subtracting a local or global background value from pixel intensities before reporting signal. Methods: Local Circle, Whole Droplet, Grid Tile. |
| **LOWESS** | Locally weighted scatterplot smoothing; used in Step 11 to smooth count-vs-time series per droplet. |
| **Config table** | Excel or CSV with columns such as chip, treatment, positions per chip, frames per position, time interval. Used by Step 2 (and possibly others). |

---

## Configuration

- **Example config:** An example configuration file (e.g. `example_config.xlsx`) may exist in the project root or be referenced in step docs. It should contain the columns the code expects (chip, timing, etc.).
- **Config schema:** If present, `config_files.md` (or the relevant STEP*.md) describes the expected columns and units. When in doubt, check the step script for the exact column names (often normalized to lowercase in code).

---

## Requirements

Install Python dependencies from the project root:

```powershell
pip install -r requirements.txt
```

External tools (not installed via pip):

- **Ilastik** — Used in Step 6; must be installed and on the PATH or configured in the GUI.
- **Fiji** — Used in Steps 7 and 8; path is typically set in the GUI or in the step parameters.

---

For detailed behaviour of a specific step, open the corresponding **STEP*.md** file in this folder.
