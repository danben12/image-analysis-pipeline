# Maintainer Guide

This document is for the **next person maintaining the microscopy pipeline** (e.g. a student taking over the project). It explains where to start, how to run and test things, and what to avoid. The code and markdown files are commented and documented so you can work through them step by step.

---

## Before you change anything

1. **Read the README** (`../README.md`) for project overview, how to run the GUI, and where files live.
2. **Read the docs index** (`INDEX.md` in this folder) for the pipeline workflow and the list of step documents.
3. **Skim the step you need to change** — open the corresponding `STEP*.md` file and the `stepN_*.py` script. The script’s comments and docstrings are meant to match the markdown.

---

## Project structure (quick map)

- **`main_gui.py`** — Tkinter GUI; one tab per step. It only collects user input and calls the step function in a background thread. All real logic lives in the step modules.
- **`step1_split.py` … `step12_intensity.py`** — One file per pipeline step. Each has a main function like `run_step12_intensity(...)` used by the GUI and a `if __name__ == "__main__":` block at the bottom for standalone runs.
- **`shared_utils.py`** — Shared helpers (e.g. config loading, channel scanning). Used by several steps and the GUI.
- **`docs/`** — Markdown documentation. When you change a step’s behaviour or parameters, update the matching `STEP*.md` and any relevant comments in the script.

---

## How to run and test

### Run the full GUI

From the project root:

```powershell
python main_gui.py
```

Use the tabs to set paths and parameters, then run the step. The log window shows `print()` output from the step.

### Run a single step without the GUI (recommended for debugging)

1. Open the step file (e.g. `step12_intensity.py`) in your IDE.
2. Scroll to the very bottom. You’ll see a block like:

   ```python
   if __name__ == "__main__":
       example_root = r"I:\..."
       ...
       summary = run_step12_intensity(...)
   ```

3. Change the example paths and parameters to point to **real data** on your machine (a small test set is best).
4. Run the file (e.g. Run button or right-click → Run).

The step will run with simple console output and no GUI. This is the fastest way to see if your changes work.

### Run a step from Python (e.g. in a notebook or script)

```python
from step12_intensity import run_step12_intensity
result = run_step12_intensity(root_dir=r"C:\...", chips=["C1"], ...)
print(result["message"])
# result["output_paths"], result["errors"], etc.
```

---

## Making changes safely

1. **One step at a time** — Prefer changing a single step module and testing it standalone before running through the GUI.
2. **Keep docs in sync** — If you add a parameter, change the meaning of an option, tweak logging behaviour, or create a new output file, update:
   - The step’s `STEP*.md` (inputs, outputs, step-by-step description),
   - The docstring of the main function in the step script,
   - Any new or changed constants (e.g. in the “Standalone activation” section of the doc).
3. **Don’t remove GUI callbacks** — The GUI passes `update_ui` and `is_processing` into each step. The step should call `update_ui(progress, status)` periodically and check `is_processing()` in long loops so the user can cancel. All human‑readable progress messages should use plain `print(...)` so they appear in the GUI log via the existing redirect. If you add a new step, follow the same pattern (see an existing step for the signature).
4. **Paths and folder names** — Folder names like `"tilled image"`, `"bacteria validation"`, `"zip"`, `"intensity analysis"` are used in several places. If you rename them, search the whole project (including `main_gui.py`) so you don’t break path construction.

---

## Common tasks

- **“Step X says ‘file not found’”** — Check the step’s doc (STEPX_*.md) for expected folder layout and file names. Ensure the previous steps have been run so that layout exists. Paths are usually `<root>/<Chip>/<Channel>/<folder_name>/...`.
- **“I want to add an option to Step 12”** — Add the parameter to `run_step12_intensity(...)`, use it inside the function, then add the same option to the Step 12 tab in `main_gui.py` and document it in `docs/STEP12_intensity.md`.
- **“Where is the config format defined?”** — Config is loaded in the steps that need it (e.g. Step 2). Column names are often normalized to lowercase. Check the step script and its STEP*.md for the expected columns; there may be an `example_config.xlsx` or a note in INDEX.md.
- **“I need to understand the intensity logic”** — Open `docs/STEP12_intensity.md` for the algorithm and parameter explanations, then read `step12_intensity.py` from top to bottom; section headers and comments are aligned with that doc.

---

## If something breaks

1. Run the failing step **standalone** (bottom of the step file) with a small dataset and see the full traceback.
2. Check that input paths and folder names match what the step expects (see the step’s Inputs section in the STEP*.md).
3. Ensure dependencies are installed: `pip install -r requirements.txt`. For Ilastik/Fiji, ensure they’re installed and (if required) paths set in the GUI.
4. If the GUI freezes, the step might be running in the main thread by mistake — steps should always be started in a background thread (see how other tabs do it in `main_gui.py`).

---

## Suggestions for future refactoring (from README)

The README lists ideas to simplify the code later (e.g. a config object, path constants, enums for method codes). You don’t have to do these immediately; use them when you’re comfortable and plan a small refactor. Don’t change behaviour when refactoring — only structure and readability.

---

When in doubt, the **STEP*.md** files and the **comments inside each step script** are the main source of truth for what each step does and what it expects.
