# Step 1 — ND2 Split (`step1_split.py`)

This document describes **Step 1** of the microscopy pipeline: converting Nikon ND2 acquisition files into individual TIFF frames and a summary CSV. It is written so a future maintainer can understand the purpose, inputs, outputs, and algorithm without reading the code first.

---

## Table of contents

1. [Purpose (in plain language)](#purpose-in-plain-language)
2. [Glossary for this step](#glossary-for-this-step)
3. [Inputs](#inputs)
4. [Outputs](#outputs)
5. [What the script does (step-by-step)](#what-the-script-does-step-by-step)
6. [Standalone activation](#standalone-activation)
7. [Important notes and pitfalls](#important-notes-and-pitfalls)
8. [Troubleshooting](#troubleshooting)

---

## Purpose (in plain language)

The microscope saves data in **ND2** format (Nikon NIS-Elements): one file per acquisition, often containing many frames (multiple time points, positions, channels, Z-slices). Step 1:

1. **Scans** a folder for all `.nd2` files.
2. **Opens** each ND2 and reads its structure (which dimensions exist: Time, Position, Channel, Z).
3. **Iterates** over every combination of those dimensions (e.g. each time × position × channel × Z).
4. **Extracts** the corresponding 2D or 3D image (one “frame”).
5. **Writes** each frame as a separate TIFF with ImageJ-compatible metadata (pixel size, spacing, acquisition time, stage position) so downstream steps and ImageJ/Fiji can use them.
6. **Builds** a summary CSV (`processed_summary.csv`) that links original ND2 filenames to output TIFF filenames and metadata (stage X/Y, time, channel, etc.).

So: **input = folder of ND2 files; output = folder of TIFFs + one CSV.** Later steps (especially Step 2) rely on the metadata inside those TIFFs and the CSV to organize and cluster images.

---

## Glossary for this step

| Term | Meaning |
|------|--------|
| **ND2** | Nikon’s proprietary format for multi-dimensional microscopy data (Z-stacks, time series, multiple positions/channels). |
| **Frame** | One 2D or 3D image corresponding to a single combination of Time, Position, Channel, and (if present) Z. |
| **Dask** | Library used by `nd2` to lazy-load data: we only read the slice we need into memory, not the whole file. |
| **ImageJ metadata** | TIFF tags (e.g. `Info` as JSON, `spacing`, `unit`, `resolution`) so ImageJ/Fiji and our pipeline can read pixel size and acquisition info. |
| **ThreadPoolExecutor** | Python’s way to run several “write” tasks in parallel so that while one thread is writing a TIFF to disk, another can be preparing the next frame. |

---

## Inputs

| Parameter | Type | Meaning |
|-----------|------|--------|
| `input_folder` | str | Directory containing `.nd2` files. Only `.nd2` is considered; other files are ignored. |
| `output_folder` | str | Directory where TIFF files and `processed_summary.csv` will be written. Created if it does not exist. |
| `max_workers` | int | Maximum number of worker threads for parallel processing. The script may cap this internally (e.g. 4) to avoid RAM pressure. |
| `overwrite` | bool | If `True`, overwrite existing TIFFs with the same name. If `False`, skip writing when the output file already exists. |
| `update_ui` | callable or None | Optional `(progress: float, status: str) -> None` for GUI progress and status text. |
| `is_processing` | callable or None | Optional `() -> bool`. When it returns `False`, the step stops (user cancel). |

---

## Outputs

- **Location:** `output_folder` (same as input parameter).

- **TIFF files:** One file per frame. Filename encodes original ND2 name, channel, position, and time (e.g. `MyExperiment_GFP_Pos000_Time0000.tif`). Each TIFF includes ImageJ metadata: pixel calibration, Z spacing, and an `Info` JSON with stage position, real time, and indices.

- **CSV:** `processed_summary.csv` in `output_folder`. Columns include:
  - `Original_File` — ND2 filename without extension.
  - `Output_Filename` — TIFF filename written.
  - `Real_Time` — Acquisition timestamp when available.
  - `Stage_X_um`, `Stage_Y_um`, `Stage_Z_Start_um` — Stage position in microns.
  - `Calibration_X_um` — Pixel size (µm per pixel).
  - `Index_T`, `Index_P`, `Index_C`, etc. — Dimension indices for that frame.

---

## What the script does (step-by-step)

1. **Create output folder** if it does not exist.
2. **List all `.nd2` files** in `input_folder`. If none, return early with a message.
3. **For each ND2 file:**
   - Open with `nd2.ND2File` and get `sizes` (dimensions: T, P, C, Z, Y, X, etc.).
   - Separate “spatial” dimensions (Z, Y, X) from “loop” dimensions (T, P, C, etc.).
   - Read global metadata: acquisition start time (with date parsing fallbacks), voxel size.
   - Build a **Dask** lazy array for the full ND2 so we can request individual slices without loading the whole file.
   - **For every combination** of loop indices (e.g. each T, P, C):
     - Build a slicer and **compute** that slice (load it into memory).
     - Get frame-specific metadata (stage position, channel name, relative time) when available.
     - Build output filename from original name + channel + position + time.
     - If file exists and `overwrite` is False, skip and continue.
     - Prepare a metadata row (Original_File, Output_Filename, Real_Time, Stage_X_um, Stage_Y_um, etc.).
     - **Submit** a write task to the thread pool: `write_worker(out_path, image_vol, meta_row, scale_z)`.
     - Append the future to a list and delete the in-memory array to free RAM.
   - Run garbage collection between files.
4. **Wait for all write futures** to complete; collect successful metadata rows (skip write errors).
5. **Build a DataFrame** from the metadata rows, ensure columns exist, and save `processed_summary.csv`.
6. **Return** a summary dict: `processed` (number of images), `elapsed` (seconds), `message`.

**Inside `write_worker`:** Receives one frame (2D or 3D), detects axes (YX or ZYX), and writes the TIFF with `tifffile` using ImageJ mode, resolution, and metadata (spacing, unit, Info JSON).

---

## Standalone activation

Edit the constants at the bottom of `step1_split.py` and run the file in an IDE, or call from Python:

```python
from step1_split import run_step1_split

result = run_step1_split(
    input_folder=r"Z:\path\to\nd2_folder",
    output_folder=r"Z:\path\to\output_tiff_folder",
    max_workers=2,
    overwrite=False,
    update_ui=None,
    is_processing=lambda: True,
)
print(result["message"])
```

For console progress, use a simple callback:

```python
def _cli_update_ui(progress, status):
    print(f"[{progress:5.1f}%] {status}")

result = run_step1_split(..., update_ui=_cli_update_ui, is_processing=lambda: True)
```

---

## Important notes and pitfalls

- **Logging:** The step prints which ND2 file is being opened and which frames are being scheduled for writing; in the GUI these messages appear live in the log panel, and in standalone runs they appear in the console.
- **Worker count:** The script may cap `max_workers` (e.g. to 4) internally to avoid using too much RAM when many frames are loaded and written in parallel.
- **Date format:** Acquisition start time is parsed from ND2 text info; the code tries `"%d/%m/%Y %H:%M:%S"` then `"%m/%d/%Y %H:%M:%S"`. If parsing fails, it falls back to `datetime.now()`.
- **Dependency:** The `nd2` package (e.g. `nd2-python` or `nd2`) must be installed. Install with `pip install -r requirements.txt`.
- **Channel name:** Channel names come from ND2 metadata when available; “Alexa” is used when the raw name contains “647”. Otherwise defaults like `Ch0`, `Ch1` are used.

---

## Troubleshooting

| Symptom | What to check |
|---------|----------------|
| “No ND2 files found” | Ensure `input_folder` points to a directory that contains `.nd2` files (extension is case-insensitive). |
| “Error processing file …” | Open the ND2 in Nikon software or check that the file isn’t corrupted. Ensure `nd2` library version matches your ND2 format. |
| “Read Error …” | A specific frame (T/P/C/Z) failed to load; check that the ND2 isn’t truncated and that dimensions match. |
| “Write Error …” | Disk full, permission denied, or path too long. Check `output_folder` and available space. |
| Out of memory | Reduce `max_workers`; the script may already cap it. Close other applications; ND2 files can be large when many dimensions exist. |
| Missing metadata in CSV | Some ND2 versions may not expose frame metadata; Stage_X_um, Real_Time, etc. may be 0 or “Unknown”. Step 2 can still cluster on X/Y if written. |

For more on the code structure, read the comments in `step1_split.py`; they align with this document.
