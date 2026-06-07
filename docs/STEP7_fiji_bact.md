# Step 7 — Fiji Bacteria Macro (`step7_fiji_bact.py`)

This document describes **Step 7** of the microscopy pipeline: launching Fiji (ImageJ) with a user-defined macro for bacterial validation or segmentation. It is written for future maintainers.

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

Step 7 **does not perform analysis itself**. It launches the **Fiji** (ImageJ) application with a **macro file** (.ijm) that you provide. The macro typically:

- Opens images (e.g. from Segmentations or Best Z).
- Runs bacteria detection/validation (thresholding, filtering, ROI creation).
- Saves outputs (usually **ROI ZIPs** in a folder such as `bacteria validation` under each channel) for use in Step 9 and Step 12.

The Python script uses **subprocess.Popen** so that Fiji starts and the pipeline **returns immediately** (non-blocking). The user can then interact with Fiji if the macro requires manual steps. The pipeline does not wait for Fiji to close.

So: **input = paths to Fiji executable and macro; output = whatever the macro writes** (typically ROI ZIPs).

---

## Inputs

| Parameter | Type | Meaning |
|-----------|------|--------|
| `fiji_exe_path` | str | Full path to the Fiji executable (e.g. `C:\Fiji.app\ImageJ-win64.exe`). |
| `macro_path` | str | Full path to the .ijm macro file (bacteria validation/segmentation logic). |
| `update_ui` / `is_processing` | callable or None | For GUI progress; is_processing is unused (launch is instantaneous). |

---

## Outputs

- **Determined by the macro.** Typically: ROI ZIP files saved under each chip/channel (e.g. `<Chip>/<Channel>/bacteria validation/`) with one ZIP per timepoint. Step 9 and Step 12 expect these paths and naming conventions.

---

## What the script does

1. Build command: `[fiji_exe_path, "--run", macro_path]`.
2. Call `subprocess.Popen(cmd)` so Fiji starts and the function returns immediately.
3. Optionally call `update_ui(100, msg)`.
4. Return `{"message": msg}`. No automatic wait for Fiji to finish.

---

## Standalone activation

```python
from step7_fiji_bact import run_step7_fiji_bact
run_step7_fiji_bact(
    fiji_exe_path=r"C:\Fiji.app\ImageJ-win64.exe",
    macro_path=r"C:\macros\bacteria.ijm",
    update_ui=None,
    is_processing=lambda: True,
)
```

---

## Important notes and pitfalls

- **Launcher only:** All processing happens inside Fiji; this step only starts the process. Ensure the macro is correct and that it reads/writes paths expected by Step 9 and Step 12.
- **Non-blocking:** The pipeline does not wait for Fiji to close. If you need to run Step 9 only after the macro finishes, you must run the macro to completion (or add your own waiting logic) before starting Step 9.
- **Paths:** Use **absolute** paths for the executable and macro so Fiji finds them regardless of working directory.

---

## Troubleshooting

| Symptom | What to check |
|---------|----------------|
| “Failed to launch Fiji” | Verify fiji_exe_path exists and is the correct executable (ImageJ-win64.exe or similar). |
| Macro doesn’t run | Check macro_path; ensure the macro runs when opened with “File > Open” in Fiji. Use --run from command line to test. |
| Outputs not found by Step 9/12 | Macro must save ROI ZIPs in the folder names and structure the pipeline expects (e.g. bacteria validation, zip). |

For code-level detail, see comments in `step7_fiji_bact.py`.
