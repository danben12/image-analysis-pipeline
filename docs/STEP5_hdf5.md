# Step 5 — HDF5 Conversion (`step5_hdf5.py`)

This document describes **Step 5** of the microscopy pipeline: converting TIFF images into HDF5 files in a 5D layout (Time, Z, Y, X, Channel) for Ilastik and downstream use. It is written for future maintainers.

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

Ilastik (Step 6) expects data in **HDF5** format with a specific 5D structure. Step 5:

1. **Finds** TIFFs in the chosen folder (e.g. `Best Z` or `tilled image`) for each selected chip and channel.
2. **Reads** each TIFF and **reshapes** it to **5D**: (Time=1, Z=1, Y, X, Channel). Grayscale becomes channel size 1.
3. **Writes two HDF5 files** per TIFF:
   - **Large:** Full image in `<Chip>/<Channel>/HDF5/Large_HDF5/`.
   - **Cropped:** Center square crop (crop_size × crop_size pixels) in `<Chip>/<Channel>/HDF5/Cropped_HDF5/` to reduce file size and memory for training or testing.
4. Uses **gzip compression** (level 1) inside the HDF5 for storage efficiency.

So: **input = TIFFs; output = Large + Cropped HDF5** with dataset `tzyxc_images`.

---

## Glossary for this step

| Term | Meaning |
|------|--------|
| **HDF5** | Hierarchical Data Format 5 — a file format for large arrays; Ilastik reads it natively. |
| **tzyxc** | Axis order: Time, Z, Y, X, Channel. Pipeline standard for Ilastik compatibility. |
| **crop_size** | Side length (pixels) of the center square crop. Full image is still saved in Large_HDF5. |

---

## Inputs

| Parameter | Type | Meaning |
|-----------|------|--------|
| `root_dir` | str | Experiment root. |
| `target_folder_name` | str | Folder under each channel containing TIFFs (e.g. `"Best Z"` or `"tilled image"`). |
| `crop_size` | int | Side length in pixels for the center crop (e.g. 7000). |
| `target_chips` | list | Chip names to process. |
| `target_channels` | list | Channel names to process. |
| `update_ui` / `is_processing` | callable or None | Progress and cancel. |

---

## Outputs

- **Large HDF5:** `<root_dir>/<Chip>/<Channel>/HDF5/Large_HDF5/<basename>.h5` — full image, dataset `tzyxc_images` (5D).
- **Cropped HDF5:** `<root_dir>/<Chip>/<Channel>/HDF5/Cropped_HDF5/<basename>.h5` — center crop, same dataset name.

---

## What the script does (step-by-step)

1. **Gather tasks:** For each (chip, channel), list TIFFs in `<root_dir>/<Chip>/<Channel>/<target_folder_name>/`. Build (file_path, output_dir_large, output_dir_cropped, crop_size) per file.
2. **convert_to_hdf5_task** (per file, optionally in parallel):
   - Read TIFF. If 2D → (1, H, W, 1); if 3D (H, W, C) → (1, H, W, C). Reshape to (1, 1, H, W, C) for 5D.
   - Write full 5D array to Large_HDF5 with gzip level 1.
   - Compute center crop indices (center ± crop_size/2, clamped to image bounds). Crop 5D array.
   - Write cropped 5D array to Cropped_HDF5 with gzip level 1.
3. **Report** processed count and any errors.

---

## Standalone activation

```python
from step5_hdf5 import run_step5_hdf5
run_step5_hdf5(
    root_dir=r"C:\exp",
    target_folder_name="Best Z",
    crop_size=7000,
    target_chips=["C1"],
    target_channels=["Ph", "Alexa"],
    update_ui=None,
    is_processing=lambda: True,
)
```

---

## Important notes and pitfalls

- **Logging:** Each TIFF being converted is logged with `[Step 5]` messages (start and completion for both Large and Cropped HDF5), and the main loop logs a running `Converted i/N` line with ETA; these appear in the GUI log or console.
- **h5py:** Requires the `h5py` package. Dataset name must be `tzyxc_images` for Ilastik.
- **Crop:** Only the center is cropped; if your ROI is off-center, consider a different step or crop logic.
- **Memory:** Large images are read fully into memory; ensure enough RAM or reduce parallelism.

---

## Troubleshooting

| Symptom | What to check |
|---------|----------------|
| “Skipped … Unexpected dimensions” | TIFF must be 2D (H, W) or 3D (H, W, C). Other shapes need code change. |
| Ilastik can’t open HDF5 | Ensure dataset name is `tzyxc_images` and axes order is (T, Z, Y, X, C). |
| Crop too small/large | Adjust `crop_size`; crop is always centered. |
| Out of memory | Reduce number of parallel workers or process fewer channels at a time. |

For code-level detail, see comments in `step5_hdf5.py`.
