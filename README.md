# MicroscopyPipeline — Overview

This project implements a **multi-step microscopy image analysis pipeline** with a Tkinter GUI front-end. It was developed from standalone scripts written during an M.Sc. project and unified into a single application. The pipeline processes ND2 microscope data through splitting, tiling, segmentation, quantification, and intensity analysis.

**Target audience:** Future maintainers may have less coding experience; this README and the files in `docs/` are written to explain the workflow and make changes easier.

---

## Table of contents

1. [What this project does](#what-this-project-does)
2. [Pipeline steps (summary)](#pipeline-steps-summary)
3. [Running the GUI](#running-the-gui)
4. [Running steps individually (IDE / standalone)](#running-steps-individually-ide--standalone)
5. [Configuration files](#configuration-files)
6. [Project layout (where to find things)](#project-layout-where-to-find-things)
7. [Maintainer notes](#maintainer-notes)
8. [Suggestions for future simplification (no code changes yet)](#suggestions-for-future-simplification-no-code-changes-yet)

---

## What this project does

- **Input:** Raw microscopy data in ND2 format (Nikon NIS-Elements), often with multiple channels (e.g. GFP, mCherry), Z-stacks, and time points.
- **Output:** Structured tables (CSV) with per-droplet and per-bacterium counts, intensities, and optionally smoothed time series; plus intermediate images (TIFF, HDF5) and ROI segmentations for quality control.

The pipeline is **linear in concept**: Step 1 → Step 2 → … → Step 12. Some steps (e.g. Ilastik, Fiji macros) use external tools; the Python scripts prepare inputs and/or parse outputs.

---

## Pipeline steps (summary)

| Step | Script | Brief description |
|------|--------|-------------------|
| **1** | `step1_split.py` | Convert ND2 files into individual TIFF frames and a summary CSV. |
| **2** | `step2_distribute.py` | Read TIFF metadata, cluster positions into chips, assign time indices, move/rename files into a structured folder layout. |
| **3** | `step3_z_projection.py` | For each Z-stack, choose the best-focus slice per tile and build a 2D “Best Z” image. |
| **4** | `step4_tiling.py` | Use chip configuration to cluster fields of view and stitch them into large tiled images. |
| **5** | `step5_hdf5.py` | Convert large TIFFs into 5D HDF5 datasets (full and cropped) for Ilastik. |
| **6** | `step6_ilastik.py` | Run Ilastik headless on HDF5 files to produce segmentation TIFFs. |
| **7** | `step7_fiji_bact.py` | Launch Fiji with a bacteria-validation macro. |
| **8** | `step8_fiji_drops.py` | Launch Fiji with a droplet-segmentation macro. |
| **9** | `step9_quantify.py` | Match bacteria ROIs to droplets, optionally apply a per-chip circular include-region, compute counts/areas per droplet over time. |
| **10** | `step10_merge.py` | Merge droplet metadata and bacteria counts into chip-level CSVs and a master long-format CSV. |
| **11** | `step11_focus_lowess.py` | Post-process the master CSV: optional zero handling and LOWESS smoothing of counts per droplet. |
| **12** | `step12_intensity.py` | Background-corrected fluorescence intensity per bacterium or droplet over time (Local Circle, Whole Droplet, or Grid Tile background). |

**Detailed per-step documentation** (inputs, outputs, algorithm, standalone usage) is in the `docs/` directory. Start with `docs/INDEX.md` for a full list and workflow overview.

---

## Running the GUI

The main entry point is **`main_gui.py`**.

```powershell
python main_gui.py
```

This launches a Tkinter window with one tab per pipeline step. Each tab lets you set paths and parameters, then run that step in a **background thread**.

- The **config tab** at the far left lets you build and save the chip configuration table (chip, treatment, positions per chip, frames per position, time interval, first time point) as CSV/XLSX before running Step 2 and Step 4.
- A shared **progress bar** and **log window** show progress and any printed output from the step functions. All steps emit **granular logs** (per-file/per-chip updates), and Step 6 streams Ilastik’s own console output line‑by‑line into this log so you can follow its internal progress.

---

## Running steps individually (IDE / standalone)

Every `stepN_*.py` module provides:

- A top-level function used by the GUI (e.g. `run_step12_intensity`).
- A block at the bottom guarded by `if __name__ == "__main__":` for running the step **without** the GUI.

To run a single step from an IDE (e.g. PyCharm):

1. Open the script (e.g. `step3_z_projection.py`).
2. Scroll to the bottom where example constants are defined (`INPUT_FOLDER`, `ROOT_DIR`, `TARGET_CHIPS`, etc.).
3. Edit those constants to point to your data and desired options.
4. Run the file (e.g. Run button or right-click → Run).

The standalone block uses a simple console progress callback and does **not** load the GUI or Tkinter. This is useful for debugging or batch runs.

---

## Configuration files

Several steps depend on external configuration (e.g. chip layout, timing). The expected columns and format are described in `docs/` (e.g. per-step docs and any `config_files.md`). An example spreadsheet is referenced in `docs/INDEX.md` (e.g. `example_config.xlsx`). Ensure your config files match the column names and units the code expects.

---

## Project layout (where to find things)

| Item | Location |
|------|----------|
| **GUI and entry point** | `main_gui.py` |
| **Step logic** | `step1_split.py` … `step12_intensity.py` |
| **Shared helpers** | `shared_utils.py` (e.g. channel scanning, common UI helpers) |
| **Step documentation** | `docs/STEP1_split.md` … `docs/STEP12_intensity.md` |
| **Documentation index** | `docs/INDEX.md` |
| **Maintainer guide** | `docs/MAINTAINER.md` |
| **Dependencies** | `requirements.txt` |

Install dependencies with:

```powershell
pip install -r requirements.txt
```

---

## Maintainer notes

- **One step per file:** Each step is in its own module. When fixing or extending a step, work mainly in that file; use `shared_utils.py` for code needed by multiple steps.
- **GUI vs. logic:** The GUI in `main_gui.py` only collects parameters and calls the step function. All real work is in the step modules, so you can test steps from the command line or IDE without touching the GUI.
- **Comments and docs:** In-code comments and the markdown files in `docs/` are intended to make the workflow and parameters clear. When you change behavior or add options, update the relevant `docs/STEP*.md` and any comments so the next maintainer can follow.

For more practical tips (where to start, how to test, what to avoid), see **`docs/MAINTAINER.md`**.

---

## Suggestions for future simplification (no code changes yet)

These are ideas to make the codebase easier to maintain **without** changing behavior in this pass. You can consider them when planning refactors.

1. **Config object:** Many steps take a long list of parameters (`root_dir`, `chips`, `channels`, `target_folder`, …). Introducing a small config dataclass or namespace per step (or per “phase”) would reduce the number of arguments and make it clearer what each run needs. The GUI would build this config from the tab inputs and pass one object into the step function.

2. **Path conventions in one place:** Folder names like `"tilled image"`, `"bacteria validation"`, `"zip"`, `"intensity analysis"` are repeated in the GUI and step code. Defining them once (e.g. in `shared_utils` or a small `paths_config.py`) and reusing constants would avoid typos and make renames easier.

3. **Numeric method codes to enums:** Background method and target type are integers (e.g. 1 = Local Circle, 2 = Whole Droplet). Using an `IntEnum` or string constants would make the code and logs more readable and reduce magic numbers.

4. **Docstrings for GUI callbacks:** Parameters like `update_ui` and `is_processing` could be documented in a single place (e.g. in `shared_utils` or a “contracts” section in the docs) so every step doesn’t repeat the same explanation. The step docstrings could then just reference that contract.

5. **Optional type hints everywhere:** The codebase already uses some type hints. Completing them for all step functions (parameters and return types) would help IDEs and future readers understand inputs and outputs without running the code.

None of the above requires changing the current script logic; they are incremental improvements you can schedule when the new maintainer is ready.

---

For per-step details, see **`docs/INDEX.md`** and the individual **`docs/STEP*.md`** files.
