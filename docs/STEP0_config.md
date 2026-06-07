# Step 0 — Chip Configuration (`step0_config.py` + GUI Config Tab)

This document describes the **Step 0** helper: creating and saving the *chip configuration table* that is used later by Steps 2, 4, and 10. It is implemented as:

- A **Config** tab in `main_gui.py` with a spreadsheet‑like grid of cells.
- A small backend module `step0_config.py` that turns the grid data into a pandas `DataFrame` and writes it to `.csv` or `.xlsx`.

Step 0 does **not** run any image analysis; it only helps you define and persist the experimental layout and timing.

---

## Purpose (in plain language)

The pipeline needs a configuration table where each **row is one chip** and columns describe how that chip was imaged. This table is consumed by:

- **Step 2** (Distribute) for chip names, treatments, first time point, and time interval.
- **Step 4** (Tiling) for positions per chip and frames per position.
- **Step 10** (Merge) for chip–treatment labels (used in the Slice column).

The Config tab provides a simple GUI table so users don’t have to build this file manually in Excel.

---

## Where the GUI lives

- The tab is created in `main_gui.py` as `self.tab_config` (“Config: Chip Setup”).
- The UI is built by the method `IntegratedPipelineApp.setup_tab_config(...)`.
- The GUI draws a grid of `tk.Entry` widgets (one per cell) with:
  - Header row labels:  
    - `chip`  
    - `treatment`  
    - `positions per chip`  
    - `frames per position`  
    - `time interval (min)`  
    - `first time point`
  - A dark‑background frame with 1‑pixel gaps to give crisp grid lines (spreadsheet look).
  - Keyboard navigation with **arrow keys** and **Enter** to add new rows.

You can type directly into the grid, use the arrow keys to move between cells, and press **Enter** to create a new row and jump to its first cell.

---

## Backend module: `step0_config.py`

The backend exposes a single function:

```python
from step0_config import generate_config_file

generate_config_file(rows, file_path)
```

### `generate_config_file(data, file_path)`

- **data**: iterable of dictionaries, one per row, where keys are the human‑readable column names shown in the GUI header:
  - `"chip"`
  - `"treatment"`
  - `"positions per chip"`
  - `"frames per position"`
  - `"time interval (min)"`
  - `"first time point"`
- **file_path**: absolute or relative path chosen via the GUI file dialog. The **file extension determines the format**:
  - `.csv` → `DataFrame.to_csv(...)`
  - `.xlsx` / `.xls` → `DataFrame.to_excel(...)`

The function:

1. Normalizes `data` into a list.
2. Builds a pandas `DataFrame` from the list of dicts.
3. Examines `file_path` extension and calls the appropriate writer.
4. Returns the absolute output path.

If `data` is empty or `file_path` is missing/unsupported, it raises a `ValueError` (the GUI catches this and shows an error dialog).

---

## Columns and how later steps use them

| Column name (lowercase) | Used by | Meaning |
|-------------------------|--------|---------|
| `chip` | Steps 2, 4, 10 | Chip identifier (e.g. `C1`, `C2`, `C3`). One row per chip. |
| `treatment` | Steps 2, 10 | Short treatment label (e.g. “control”, “drugA”). Used in filenames and Slice labels. |
| `positions per chip` | Step 4 | How many physical positions were imaged per chip. Controls how many spatial clusters the tiling code expects. |
| `frames per position` | Step 4 | How many frames/timepoints per position for the tiling logic. |
| `time interval (min)` | Step 2 | Time between successive loops (in minutes). Used to turn loop index into T_Idx. |
| `first time point` | Step 2 | Starting time offset (often 0). Combined with loop index and interval to compute actual time index. |

Internally, most steps **lowercase** the headers when loading the config (e.g. with `shared_utils.load_config`), so the exact case in the saved file does not matter, but the spelling does.

---

## How the GUI saves the configuration

1. You fill in rows in the Config tab’s grid.
2. Click **“Save Configuration”**.
3. A standard file‑save dialog appears; you choose:
   - Folder for the config file (often the experiment root).
   - File name and extension (`.csv` or `.xlsx`).
4. The GUI:
   - Reads all rows from the entry grid.
   - Skips any fully empty row.
   - Builds a list of dictionaries using the column labels above.
   - Calls `generate_config_file(rows, file_path)` from `step0_config.py`.
5. On success, a message box confirms where the configuration file was written.

The GUI itself does **not** implement any saving logic beyond collecting data and delegating to the backend.

---

## Standalone usage (without GUI)

You can also use `step0_config.py` directly from a script or notebook:

```python
from step0_config import generate_config_file

rows = [
    {
        "chip": "C1",
        "treatment": "control",
        "positions per chip": 4,
        "frames per position": 10,
        "time interval (min)": 5,
        "first time point": 0,
    },
    {
        "chip": "C2",
        "treatment": "drugA",
        "positions per chip": 4,
        "frames per position": 10,
        "time interval (min)": 5,
        "first time point": 0,
    },
]

out_path = generate_config_file(rows, r"C:\exp\config.xlsx")
print("Saved config to:", out_path)
```

This produces a config file equivalent to what the GUI would save.

---

## Important notes and pitfalls

- **Headers must match expectations:** Later steps assume the exact column names shown above (case‑insensitive but spelling‑sensitive). If you edit the file in Excel, keep the header text unchanged.
- **Blank rows are ignored:** The GUI skips rows where all cells are empty; partially filled rows are included.
- **Types are not enforced in the GUI:** All values are collected as strings and left for downstream steps to coerce (e.g. to `int` or `float`). If a step fails to parse a value, check the config file for typos.
- **Versioning:** If you change the meaning of a column in the future, update this document, `docs/STEP2_distribute.md`, `docs/STEP4_tiling.md`, and any other step docs that reference the config.

For pipeline context and how this configuration is consumed, see:

- `docs/STEP2_distribute.md`
- `docs/STEP4_tiling.md`
- `docs/STEP10_merge.md`

