# Step 6 — Ilastik Segmentation (`step6_ilastik.py`)

This document describes **Step 6** of the microscopy pipeline: running Ilastik in headless mode to produce segmentation masks from HDF5 images using a pre-trained project (.ilp). It is written for future maintainers.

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

Ilastik is an external application for **pixel classification** (e.g. bacteria vs background). Step 6:

1. **Scans** each target chip for **channel folders** that contain both:
   - An **Ilastik project** file (`.ilp`) — trained or configured in the Ilastik GUI.
   - **HDF5** files in the `Large_HDF5` subfolder (from Step 5).
2. **Pairs** each HDF5 file with the project (same channel can have one .ilp for all HDF5s).
3. **Runs Ilastik** from the command line in **headless** mode: no GUI, with `--project=...`, `--export_source=Simple Segmentation`, and output path.
4. **Writes** segmentation TIFFs (e.g. `*_Simple Segmentation.tiff`) into a **Segmentations** subfolder.
5. Can run **multiple Ilastik processes in parallel** (batch_size), with environment variables set to limit RAM and threads.

So: **input = HDF5 + .ilp; output = segmentation TIFFs** in `<Chip>/<Channel>/Segmentations/`.

---

## Glossary for this step

| Term | Meaning |
|------|--------|
| **Ilastik** | External program for interactive/image learning segmentation; must be installed separately. |
| **.ilp** | Ilastik project file — contains classifier and settings; created/edited in the Ilastik GUI. |
| **Headless** | Run Ilastik without opening the GUI; command-line only. |
| **Simple Segmentation** | Ilastik export type: single label image (e.g. class indices per pixel). |
| **batch_size** | How many Ilastik instances run in parallel; each uses significant RAM. |

---

## Inputs

| Parameter | Type | Meaning |
|-----------|------|--------|
| `root_dir` | str | Experiment root. |
| `ilastik_exe` | str | Full path to Ilastik executable (e.g. `C:\Program Files\ilastik\ilastik.exe`). |
| `target_chips` | list | Chip names to process. |
| `batch_size` | int | Number of parallel Ilastik subprocesses (watch RAM). |
| `update_ui` / `is_processing` | callable or None | Progress and cancel. |

---

## Outputs

- **Folder:** `<root_dir>/<Chip>/<Channel>/Segmentations/`
- **Files:** One segmentation TIFF per input HDF5, with a name pattern like `<basename>_Simple Segmentation.tiff` (exact name depends on Ilastik output format setting).

---

## What the script does (step-by-step)

1. **Set environment variables** for Ilastik: LAZYFLOW_THREADS, LAZYFLOW_TOTAL_RAM_MB, LAZYFLOW_DISK_CACHE_SIZE, LAZYFLOW_BLOCK_SHAPE to control memory and threading.
2. **Discovery:** For each target chip, list subdirectories (channels). For each channel, look for `.ilp` files and for `Large_HDF5` folder. Build tasks (input HDF5 path, project path, output TIFF path, ilastik_exe, env).
3. **Run tasks sequentially:** for each task:
   - Launch Ilastik via `subprocess.Popen` with `--headless`, `--project=...`, `--export_source=Simple Segmentation`, `--output_filename_format=...`, and the input HDF5.
   - Read Ilastik’s **stdout/stderr line‑by‑line** and forward each line to Python’s `print(...)`. In the GUI, these lines appear live in the log panel, so you can watch Ilastik’s own progress messages.
   - Check the exit code; on non‑zero, record an error string for that task.
4. **Report** success/failure per file and overall message (including ETA and per‑file progress) via `print` and `update_ui`.

---

## Standalone activation

```python
from step6_ilastik import run_step6_ilastik
run_step6_ilastik(
    root_dir=r"C:\exp",
    ilastik_exe=r"C:\Program Files\ilastik\ilastik.exe",
    target_chips=["C1"],
    batch_size=2,
    update_ui=None,
    is_processing=lambda: True,
)
```

---

## Important notes and pitfalls

- **Ilastik not in pip:** Ilastik must be installed on the system; `ilastik_exe` must point to the real executable.
- **.ilp placement:** The script expects .ilp in the channel folder (or similar); see code for exact discovery logic. Different channels can use different .ilp files.
- **RAM:** Each Ilastik process is memory-heavy. Keep `batch_size` low (e.g. 1–3) unless you have lots of RAM. Environment variables cap total RAM and cache.
- **Headless:** No GUI; ensure the project was trained and exports “Simple Segmentation” correctly in the GUI first.
 - **Logging:** All Ilastik console output is streamed into the Python log via `print(...)`. When run from the GUI, you should see Ilastik’s own progress and warnings in the log widget; when run standalone, the same lines go to the terminal.

---

## Troubleshooting

| Symptom | What to check |
|---------|----------------|
| “Ilastik Failed (Exit Code …)” | Run the same command manually in a terminal; check Ilastik version and project compatibility. |
| No .ilp / HDF5 found | Ensure channel folder contains both an .ilp and a Large_HDF5 subfolder with .h5 files. |
| Out of memory | Reduce batch_size; lower LAZYFLOW_TOTAL_RAM_MB or LAZYFLOW_DISK_CACHE_SIZE. |
| Wrong output path | Script builds output path from input HDF5 name; check Segmentations folder and Ilastik output filename format. |

For code-level detail, see comments in `step6_ilastik.py`.
