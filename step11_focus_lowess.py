"""
STEP 11: LOWESS SMOOTHING & DATA CLEANUP MODULE
===============================================
This module post-processes the MASTER CSV from Step 10: optional drop rules,
suspicious zero replacement, log-mean fill for internal zeros, and LOWESS
smoothing of Count per droplet. Maintained for future students.

WHAT IT DOES: Loads MASTER CSV; applies drop_rules (set Count=NaN); optionally
replaces T=0 zero when T=1..5 are positive; optionally fills internal zeros
with geometric mean; optionally runs LOWESS per droplet; writes output_csv.
Requires statsmodels for LOWESS. See docs/STEP11_focus_lowess.md.
"""

import concurrent.futures
import os

import numpy as np
import pandas as pd
import statsmodels.api as sm


# ------------------------------------------------------------------
# HELPER: PARALLELIZATION UTILS
# ------------------------------------------------------------------

def split_data_to_chips(df: pd.DataFrame) -> dict:
    """
    Split the master dataframe into per-chip dataframes, keyed by 'Well'.

    This allows us to parallelize processing by assigning each chip to a 
    separate CPU core.
    """
    chips = {}
    for chip in df["Well"].unique():
        chips[chip] = df[df["Well"] == chip].copy()
    return chips


# ------------------------------------------------------------------
# ALGORITHM 1: SUSPICIOUS ZERO REPLACEMENT
# ------------------------------------------------------------------

def process_chip_replace_zero_with_nan(chip_df: pd.DataFrame) -> pd.DataFrame:
    """
    Worker function: Handle "Suspicious Zeros" for a single chip.

    Logic:
    If a droplet starts with Count=0 at T=0, but immediately jumps to a 
    positive number in T=1..5, it's likely the focus was off at T=0 
    (false negative) rather than the bacteria spontaneously appearing.
    We replace these zeros with NaN to prevent them from skewing growth curves.
    """
    for droplet in chip_df["Droplet"].unique():
        # print(f"Processing chip {chip_df['Well'].iloc[0]}, droplet {droplet}") # Verbose logging
        series = chip_df[chip_df["Droplet"] == droplet]["Count"]
        if len(series) < 2:
            continue

        # Check: T=0 is zero, but any of T=1 to T=5 are non-zero
        if series.iloc[0] == 0 and (series.iloc[1:6] != 0).any():
            idx0 = series.index[0]
            chip_df.loc[idx0, "Count"] = np.nan
    return chip_df


def replace_zero_with_nan(df: pd.DataFrame) -> pd.DataFrame:
    """
    Apply process_chip_replace_zero_with_nan in parallel over chips.
    """
    chips = split_data_to_chips(df)
    with concurrent.futures.ProcessPoolExecutor() as executor:
        results = list(executor.map(process_chip_replace_zero_with_nan, chips.values()))
    return pd.concat(results)


# ------------------------------------------------------------------
# ALGORITHM 2: LOG-MEAN INTERPOLATION
# ------------------------------------------------------------------

def process_chip_log_mean_fill(chip_df: pd.DataFrame) -> pd.DataFrame:
    """
    Worker function: Fill internal zeros using geometric mean interpolation.

    Why: Bacterial growth is exponential. If we have a sequence [100, 0, 1000],
    arithmetic mean gives 550. Geometric mean gives ~316, which fits the 
    log-linear growth curve better.
    """
    epsilon = 1e-6  # Small value to avoid log(0) errors

    for droplet in chip_df["Droplet"].unique():
        # print(f"Processing chip {chip_df['Well'].iloc[0]}, droplet {droplet}")
        series = chip_df[chip_df["Droplet"] == droplet]["Count"]
        if series.empty:
            continue
        result = series.copy()

        # 1. Forward Fill Start: If T=0 is NaN, fill with first valid value
        if pd.isna(result.iloc[0]):
            for idx in range(1, len(result)):
                if pd.notna(result.iloc[idx]):
                    result.iloc[0] = result.iloc[idx]
                    break

        # 2. Backward Fill End: If T=End is NaN, fill with last valid value
        if pd.isna(result.iloc[-1]):
            for idx in range(len(result) - 2, -1, -1):
                if pd.notna(result.iloc[idx]):
                    result.iloc[-1] = result.iloc[idx]
                    break

        # 3. Fill Internal Zeros
        for idx in range(1, len(series) - 1):
            if series.iloc[idx] == 0:
                # Look at immediate neighbors
                before = series.iloc[idx - 1] if idx - 1 >= 0 else np.nan
                after = series.iloc[idx + 1] if idx + 1 < len(series) else np.nan

                before = before if before > 0 else epsilon
                after = after if after > 0 else epsilon

                # Geometric Mean Calculation: 10^((log(a) + log(b)) / 2)
                if pd.notna(before) and pd.notna(after):
                    result.iloc[idx] = 10 ** ((np.log10(before) + np.log10(after)) / 2)
                else:
                    # Fallback: search backwards for nearest positive value
                    for j in range(1, idx + 1):
                        prev_value = series.iloc[idx - j] if idx - j >= 0 else np.nan
                        if pd.notna(prev_value) and prev_value > 0:
                            result.iloc[idx] = prev_value
                            break

        result = result.round().astype(int)
        chip_df.loc[chip_df["Droplet"] == droplet, "Count"] = result.values
    return chip_df


def log_mean_fill(df: pd.DataFrame) -> pd.DataFrame:
    """
    Apply process_chip_log_mean_fill in parallel over chips.
    """
    chips = split_data_to_chips(df)
    with concurrent.futures.ProcessPoolExecutor() as executor:
        results = list(executor.map(process_chip_log_mean_fill, chips.values()))
    return pd.concat(results)


# ------------------------------------------------------------------
# ALGORITHM 3: LOWESS SMOOTHING
# ------------------------------------------------------------------

def process_chip_lowess(args) -> pd.DataFrame:
    """
    Worker function: Apply LOWESS smoothing to a single chip's data.

    Args:
        args (tuple): (chip_df, frac)
            - frac: The fraction of the data used when estimating each y-value.
    """
    chip_df, frac = args
    for droplet in chip_df["Droplet"].unique():
        # print(f"Processing chip {chip_df['Well'].iloc[0]}, droplet {droplet}")
        series = chip_df[chip_df["Droplet"] == droplet]["Count"]
        if series.empty:
            continue

        result = series.copy()
        x = np.arange(len(result))

        # Log-transform before smoothing to stabilize variance (bacteria grow exponentially)
        log_counts = np.log10(result + 1)

        # Apply LOWESS (Locally Weighted Scatterplot Smoothing)
        lowess = sm.nonparametric.lowess(log_counts, x, frac=frac)

        # Transform back to linear space
        smoothed_values = np.round(10 ** lowess[:, 1] - 1).astype(int)

        chip_df.loc[chip_df["Droplet"] == droplet, "Count"] = smoothed_values
    return chip_df


def apply_lowess(df: pd.DataFrame, frac: float) -> pd.DataFrame:
    """
    Apply LOWESS smoothing in parallel over chips.
    """
    chips = split_data_to_chips(df)
    with concurrent.futures.ProcessPoolExecutor() as executor:
        results = list(
            executor.map(
                process_chip_lowess,
                [(chip_df, frac) for chip_df in chips.values()],
            )
        )
    return pd.concat(results)


# ------------------------------------------------------------------
# MAIN PIPELINE FUNCTION: STEP 11
# ------------------------------------------------------------------

def run_step11_focus_lowess(
        input_csv: str,
        output_csv: str,
        do_replace_zero: bool,
        do_log_mean_fill: bool,
        do_lowess: bool,
        lowess_frac: float,
        drop_rules: list,
        update_ui,
        is_processing,
) -> dict:
    """
    Core logic for Step 11: Post-processing on MASTER merged CSV.

    Parameters
    ----------
    do_replace_zero : bool
        If True, replaces initial zeros with NaN if growth is detected later.
    do_log_mean_fill : bool
        If True, fills gaps using log-space geometric mean.
    do_lowess : bool
        If True, applies smoothing.
    lowess_frac : float
        Smoothing factor (0.0 to 1.0). Higher = smoother but less responsive.
    drop_rules : list of tuples
        Specific points to drop: [(Well, Channel, Time), ...]

    Returns
    -------
    dict
        Summary statistics and output path.
    """
    print("--- Starting Step 11: LOWESS smoothing ---")
    if update_ui:
        update_ui(0, "Loading master CSV...")

    # Load Data
    df = pd.read_csv(input_csv)

    # Validate Schema
    required_cols = {"Well", "Droplet", "Channel", "time", "Count"}
    missing = required_cols - set(df.columns)
    if missing:
        raise ValueError(f"Input CSV is missing required columns: {missing}")

    # 1) Apply Drop Rules (Manual Filtering)
    # Allows user to manually exclude bad timepoints identified during inspection
    drop_rules = drop_rules or []
    dropped_points = 0
    for chip, channel, t in drop_rules:
        mask = (
                (df["Well"] == chip)
                & (df["Channel"] == channel)
                & (df["time"] == t)
        )
        affected = mask.sum()
        if affected:
            print(f"Dropping {affected} points at Well={chip}, Channel={channel}, time={t}")
            df.loc[mask, "Count"] = np.nan
            dropped_points += int(affected)

    if update_ui:
        update_ui(10, f"Applied drop rules (modified {dropped_points} rows).")

    # 2) Replace Suspicious Zeros
    if do_replace_zero and is_processing():
        if update_ui:
            update_ui(30, "Replacing suspicious zeros with NaN...")
        df = replace_zero_with_nan(df)

    # 3) Log-Mean Fill (Interpolation)
    if do_log_mean_fill and is_processing():
        if update_ui:
            update_ui(60, "Filling zeros using log-mean...")
        df = log_mean_fill(df)

    # 4) LOWESS Smoothing
    if do_lowess and is_processing():
        if update_ui:
            update_ui(80, "Applying LOWESS smoothing...")
        df = apply_lowess(df, frac=lowess_frac)

    # 5) Save Final Result
    os.makedirs(os.path.dirname(output_csv) or ".", exist_ok=True)
    df.to_csv(output_csv, index=False)

    if update_ui:
        update_ui(100, f"Step 11 complete. Saved: {output_csv}")

    print(f"--- Step 11 Finished Successfully. Saved: {output_csv} ---")
    return {
        "rows": len(df),
        "out_path": output_csv,
        "dropped_points": dropped_points,
    }


if __name__ == "__main__":
    # ------------------------------------------------------------------
    # Standalone runner for Step 11 (for IDE Run button)
    # Edit these values before running from PyCharm.
    # ------------------------------------------------------------------
    INPUT_CSV = r"Z:\path\to\MASTER_merged_bacteria_count.csv"
    OUTPUT_CSV = r"Z:\path\to\MASTER_merged_bacteria_count_lowess.csv"
    DO_REPLACE_ZERO = True
    DO_LOG_MEAN_FILL = True
    DO_LOWESS = True
    LOWESS_FRAC = 0.2
    DROP_RULES = []  # e.g. [("C1", "Ph", 0), ("C1", "Ph", 1)]


    def _cli_update_ui(progress, status):
        print(f"[{progress:5.1f}%] {status}")


    def _cli_is_processing():
        return True


    summary = run_step11_focus_lowess(
        input_csv=INPUT_CSV,
        output_csv=OUTPUT_CSV,
        do_replace_zero=DO_REPLACE_ZERO,
        do_log_mean_fill=DO_LOG_MEAN_FILL,
        do_lowess=DO_LOWESS,
        lowess_frac=LOWESS_FRAC,
        drop_rules=DROP_RULES,
        update_ui=_cli_update_ui,
        is_processing=_cli_is_processing,
    )
    print(summary)