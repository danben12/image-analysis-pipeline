# Step 8 — Fiji Droplets Macro (`step8_fiji_drops.py`)

This document describes **Step 8** of the microscopy pipeline: launching Fiji (ImageJ) with a user-defined macro for droplet segmentation. It is written for future maintainers.

---

## Table of contents

1. [Purpose (in plain language)](#purpose-in-plain-language)
2. [Inputs](#inputs)
3. [Outputs](#outputs)
4. [What the script does](#what-the-script-does)
5. [Standalone activation](#standalone-activation)
6. [Important notes](#important-notes-and-pitfalls)
7. [Troubleshooting](#troubleshooting)

---

## Purpose (in plain language)

Step 8 **does not perform analysis itself**. It **launches Fiji** with a **macro file** (.ijm) that you provide for **droplet** detection/segmentation. The macro typically:

- Opens images (e.g. stitched or Best Z).
- Segments droplets (thresholding, watershed, etc.) and creates ROIs.
- Saves **one ROI ZIP per chip or channel** (e.g. under a folder named `zip`) for use in Step 9 (quantification) and Step 12 (intensity).

As in Step 7, the script uses **subprocess.Popen** and **returns immediately**; the user can interact with Fiji if needed. The pipeline does not wait for Fiji to close.

So: **input = paths to Fiji and macro; output = whatever the macro writes** (typically droplet ROI ZIPs).

---

## Inputs

| Parameter | Type | Meaning |
|-----------|------|--------|
| `fiji_exe_path` | str | Full path to Fiji executable (e.g. `C:\Fiji.app\ImageJ-win64.exe`). |
| `macro_path` | str | Full path to the .ijm macro for droplet segmentation. |
| `update_ui` / `is_processing` | callable or None | For GUI; is_processing unused. |

---

## Outputs

- **Determined by the macro.** Typically: one or more ROI ZIP files (e.g. under `<Chip>/zip/` or `<Chip>/<Channel>/zip/`) containing one .roi per droplet. Step 9 and Step 12 look for these in a folder named by `drop_zip_name` (e.g. `zip`).

---

## What the script does

1. Build command: `[fiji_exe_path, "--run", macro_path]`.
2. Call `subprocess.Popen(cmd)` (non-blocking).
3. Optionally call `update_ui(100, msg)`.
4. Return `{"message": msg}`.

---

## Standalone activation

```python
from step8_fiji_drops import run_step8_fiji_drops
run_step8_fiji_drops(
    fiji_exe_path=r"C:\Fiji.app\ImageJ-win64.exe",
    macro_path=r"C:\macros\droplets.ijm",
    update_ui=None,
    is_processing=lambda: True,
)
```

---

## Important notes and pitfalls

- **Launcher only:** Processing is in Fiji. The macro must write ROI ZIPs where Step 9 and Step 12 expect them (folder name e.g. `zip`).
- **Non-blocking:** Pipeline does not wait for Fiji to finish. Run Step 9 only after the macro has completed and saved outputs.
- **Absolute paths:** Use full paths for executable and macro.

---

## Troubleshooting

| Symptom | What to check |
|---------|----------------|
| “Failed to launch Fiji” | Verify fiji_exe_path; test Fiji from command line. |
| Macro doesn’t run | Check macro_path and test with Fiji “Run” on the macro. |
| Step 9/12 “No droplet ZIP” | Macro must save ZIP(s) in the folder name used by the pipeline (e.g. `zip` under chip or channel). |

For code-level detail, see comments in `step8_fiji_drops.py`.
