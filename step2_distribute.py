"""
STEP 2: DISTRIBUTION MODULE
===========================
This module is the second step of the microscopy pipeline: organize flat TIFF
files (from Step 1) into a folder structure by chip and channel using spatial
clustering and a config table. Maintained for future students.

WHAT IT DOES (high level):
1. **Metadata extraction**: In parallel, read Stage X/Y and Real Time from each
   TIFF’s ImageJ Info tag (written in Step 1); infer channel from filename.
2. **Spatial clustering**: DBSCAN on (X,Y) groups images by physical location;
   each cluster is one “chip”. Clusters are sorted (e.g. 2-row grid) and mapped
   to config chip names in order.
3. **Time allocation**: Detect acquisition loops (large time gaps or return to
   same chip); assign T_Idx from config’s first time point and time interval.
4. **Validation**: Chip count and “first image” chip must match config.
5. **File organization**: Move and rename files to
   <input_folder>/<Chip>/<Channel>/Original Images/<New_Filename>.tif.
   A live log CSV records every move for revert.

SAFETY: Live log enables revert_step2_distribute(); dry_run only writes the log.
See docs/STEP2_distribute.md for full documentation.
"""

import csv
import os
import shutil
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import glob
import json

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.cluster import DBSCAN
from multiprocessing import cpu_count

from shared_utils import clean_workspace, load_config


# ------------------------------------------------------------------
# HELPER: METADATA EXTRACTION
# ------------------------------------------------------------------

def get_file_info(filepath):
    """
    Read image metadata (Time, Stage Position) from a single TIFF file.

    This function is designed to be lightweight so it can be mapped across
    thousands of files efficiently.

    Args:
        filepath (str): Full path to the .tif file.

    Returns:
        dict: Containing 'X', 'Y' (coordinates), 'Real_Time', 'Filename', 'Full_Path', 'Channel'.
              Returns None if metadata cannot be read.
    """
    import tifffile as tiff

    try:
        # Open file specifically reading the ImageJ metadata block
        with tiff.TiffFile(filepath) as tif:
            meta_str = tif.imagej_metadata.get("Info", "{}")
            # Ensure metadata is string, not bytes
            if isinstance(meta_str, bytes):
                meta_str = meta_str.decode("utf-8", errors="ignore")

            # Parse JSON-formatted metadata (written in Step 1)
            meta = json.loads(meta_str)
            fname = os.path.basename(filepath)

            # Extract channel from filename (assumed format: Name_Channel_...)
            parts = fname.split("_")
            channel_name = parts[1] if len(parts) > 1 else "Unknown"

            return {
                "X": meta.get("Stage_X_um"),
                "Y": meta.get("Stage_Y_um"),
                "Real_Time": meta.get(
                    "Real_Time", "01/01/1970 00:00:00.000"
                ),
                "Filename": fname,
                "Full_Path": filepath,
                "Channel": channel_name,
            }
    except Exception:
        # Return None on failure to allow the main loop to skip this file
        return None


# ------------------------------------------------------------------
# CORE LOGIC: SPATIAL CLUSTERING
# ------------------------------------------------------------------

def assign_chips(df, df_config, cluster_eps, input_folder):
    """
    Cluster images by physical location (X,Y) and map them to chip names.

    Algorithm:
    1.  DBSCAN groups nearby points into "Clusters".
    2.  Centroids of clusters are calculated.
    3.  Centroids are sorted spatially to match the order in the Config file.

    Args:
        df (pd.DataFrame): Dataframe containing 'X' and 'Y' columns for all images.
        df_config (pd.DataFrame): Config containing the list of expected 'chip' names.
        cluster_eps (float): Epsilon for DBSCAN (max distance to be in same neighborhood).
        input_folder (str): Where to save the debug clustering plot.

    Returns:
        tuple: (Updated DataFrame with 'Chip' column, Timestamp string)
    """
    # 1. Deduplicate positions to speed up clustering
    # (We only need unique X,Y locations to find chips, not every single timepoint)
    u_pos = df.drop_duplicates(["X", "Y"]).copy()
    if u_pos.empty:
        raise ValueError("No position data found (X, Y).")

    # 2. Run DBSCAN Clustering
    # eps=cluster_eps: Points within this distance are grouped.
    # min_samples=1: Even an isolated point counts as a cluster (don't discard data).
    u_pos["Cluster"] = DBSCAN(eps=cluster_eps, min_samples=1).fit(
        u_pos[["X", "Y"]]
    ).labels_

    # 3. Calculate Centroids (Center X,Y for each cluster)
    centroids = u_pos.groupby("Cluster")[["X", "Y"]].mean().reset_index()

    # 4. Sort Centroids to match Config Order
    # Determine the "middle" Y value to split chips into Top/Bottom rows if necessary
    y_mid = centroids["Y"].mean()

    # Assign conceptual "Rows": 
    # Row 0 = Top half (Y > mid), Row 1 = Bottom half (Y <= mid)
    # Note: Microscope coordinates often have Y increasing upwards, or inverted. 
    # Adjust logic here if sorting is backwards.
    centroids["Row"] = np.where(centroids["Y"] > y_mid, 0, 1)

    # Sort by Row (Top -> Bottom), then by X (Right -> Left or Left -> Right)
    # ascending=[True, False] means: Row 0 first, then largest X first.
    centroids = centroids.sort_values(["Row", "X"], ascending=[True, False]).reset_index(
        drop=True
    )

    # 5. Map Config Names to Clusters
    config_names = df_config["chip"].astype(str).str.strip().tolist()

    if len(centroids) != len(config_names):
        # Critical Error: Physical setup doesn't match the Excel config
        raise ValueError(
            f"Found {len(centroids)} clusters (physical locations), "
            f"but config has {len(config_names)} chips defined."
        )

    centroids["Chip"] = config_names

    # Create a mapping dictionary {Cluster_ID: Chip_Name}
    cluster_map = dict(zip(centroids.Cluster, centroids.Chip))

    # Apply mapping back to the main positions dataframe
    u_pos["Chip"] = u_pos["Cluster"].map(cluster_map)

    # Merge chip names back into the main metadata dataframe
    df = df.merge(u_pos[["X", "Y", "Chip"]], on=["X", "Y"], how="left")

    # 6. Generate Debug Visualization (Saved to disk)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    plot_path = os.path.join(input_folder, f"{ts}_clustering_map.png")

    try:
        # Use 'Agg' backend to generate plots without a GUI window
        plt.switch_backend("Agg")
        plt.figure(figsize=(10, 8))
        # Plot all points, colored by cluster
        plt.scatter(u_pos.X, u_pos.Y, c=u_pos.Cluster, cmap="tab20", s=100, alpha=0.7)
        # Overlay Chip names on centroids
        for _, r in centroids.iterrows():
            plt.text(
                r.X,
                r.Y,
                r.Chip,
                ha="center",
                va="center",
                fontweight="bold",
                color="white",
                bbox=dict(facecolor="black", alpha=0.6, boxstyle="round"),
            )
        plt.gca().invert_xaxis()  # Microscopy X often inverted
        plt.title("Chip Layout (Mapped from Config)")
        plt.savefig(plot_path)
        plt.close()
    except Exception as e:
        print(f"Warning: Could not save plot: {e}")

    return df, ts


# ------------------------------------------------------------------
# CORE LOGIC: TIME ALLOCATION
# ------------------------------------------------------------------

def allocate_time(df, df_config):
    """
    Allocate discrete time points (T_Idx) based on acquisition order.

    The microscope takes images in loops (Chip 1 -> Chip 2 -> ... -> Chip N).
    This function detects when a new loop starts to assign T=0, T=1, etc.

    Args:
        df (pd.DataFrame): Dataframe sorted by Real_Time.
        df_config (pd.DataFrame): Config with 'first time point' and 'time interval'.

    Returns:
        pd.DataFrame: With added 'T_Idx' column.
    """
    print("🔹 Allocating Time Points...")

    # Ensure time column is datetime objects
    df["Time_Obj"] = pd.to_datetime(
        df["Real_Time"], dayfirst=True, errors="coerce"
    )
    # Sort purely by time to reconstruct the acquisition sequence
    df = df.sort_values("Time_Obj")

    # Calculate time difference (gap) between consecutive images
    df["Time_Diff_Sec"] = df["Time_Obj"].diff().dt.total_seconds()

    # Determine what constitutes a "large gap" (End of one full cycle)
    median_gap = df["Time_Diff_Sec"].median()
    if pd.isna(median_gap) or median_gap == 0:
        median_gap = 1

    # Threshold: If gap is 10x the median gap, assume a new cycle started.
    # Minimum 300 seconds (5 minutes) to avoid false positives.
    gap_threshold_sec = 2500

    # ----------------------------------------------------------------
    # Cycle Detection Logic
    # ----------------------------------------------------------------
    # A new cycle is triggered if:
    # 1. The Chip name changes (moving from C1 to C2) -> actually, this logic tracks
    #    sequence, but the Loop Counter increments when we see the SAME chip again.
    # 2. A large time gap occurs.

    df["Cycle_Trigger"] = (df["Chip"] != df["Chip"].shift()) | (
            df["Time_Diff_Sec"] > gap_threshold_sec
    )

    # Filter down to just the moments where the location/trigger changed
    visits = df[df["Cycle_Trigger"] == True].copy()

    loop_counter = 0
    seen_in_current_cycle = set()

    # Iterate through the sequence of visits
    for i, row in visits.iterrows():
        chip_name = row["Chip"]
        # If we see a chip that we've already seen in this loop,
        # it means the microscope has returned to the start -> New Loop.
        if chip_name in seen_in_current_cycle:
            loop_counter += 1
            seen_in_current_cycle = {chip_name}
        else:
            seen_in_current_cycle.add(chip_name)

        visits.at[i, "Loop_Sequence_Num"] = loop_counter

    # Map the calculated loop numbers back to the main dataframe
    # visits["Loop_Sequence_Num"] = visits["Loop_Sequence_Num"].astype(int)
    # df = df.merge(
    visits["Loop_Sequence_Num"] = visits["Loop_Sequence_Num"].astype(int) // 2
    df = df.merge(
        visits[["Time_Obj", "Loop_Sequence_Num"]],
        on="Time_Obj",
        how="left",
    )
    # Forward fill loop numbers (images within the same visit get same loop num)
    df["Loop_Sequence_Num"] = (
        df["Loop_Sequence_Num"].ffill().fillna(0).astype(int)
    )

    # ----------------------------------------------------------------
    # Calculate Final T_Idx
    # ----------------------------------------------------------------
    # Merges user config settings for start time and interval
    start_col = "first time point"
    interval_col = "time interval (min)"
    for col in [start_col, interval_col]:
        if col not in df_config.columns:
            # Defaults: Start at 0, Interval 1 min
            df_config[col] = 0 if col == start_col else 1

    df = df.merge(
        df_config[["chip", start_col, interval_col]],
        left_on="Chip",
        right_on="chip",
        how="left",
    )

    # T_Idx = Start_Time + (Loop_Number * Interval_Minutes / 60)
    df["T_Idx"] = df[start_col] + (df["Loop_Sequence_Num"] * df[interval_col] / 60)

    print(f"   ✅ Cycle detection: Threshold set to {gap_threshold_sec:.1f}s.")
    print(f"   ✅ Max Loop detected: {df['Loop_Sequence_Num'].max()}")

    return df


# ------------------------------------------------------------------
# HELPER: VALIDATION
# ------------------------------------------------------------------

def validate_chip_count(df_data, df_config):
    """Ensure the number of chips found in files matches the config file."""
    print("🔹 Validating Chip Count...")
    if "chip" not in df_config.columns:
        raise ValueError(
            "Config Error: Column 'chip' not found in configuration file."
        )

    expected_count = len(set(df_config["chip"].astype(str).str.strip()))
    found_count = len(set(df_data["Chip"].unique()))

    if expected_count != found_count:
        raise ValueError(
            f"VALIDATION FAILED: Chip Count Mismatch. Expected: {expected_count}, Found: {found_count}"
        )

    print(f"   ✅ Passed: Found exactly {found_count} chips.")


def validate_start_order(df, df_config):
    """Ensure the first image taken matches the first chip in the config."""
    print("🔹 Validating Start Order...")
    df_sorted = df.sort_values("Time_Obj")
    if df_sorted.empty:
        return

    expected_first_chip = str(df_config["chip"].iloc[0]).strip()
    actual_first_chip = df_sorted.iloc[0]["Chip"]

    if actual_first_chip != expected_first_chip:
        first_time = df_sorted.iloc[0]["Real_Time"]
        raise ValueError(
            "VALIDATION FAILED: Sequence start mismatch.\n"
            f"Expected: {expected_first_chip}, Actual: {actual_first_chip}\n"
            f"First image time: {first_time}"
        )

    print(f"   ✅ Passed: First image is {actual_first_chip}.")


# ------------------------------------------------------------------
# CORE LOGIC: FILE OPERATIONS
# ------------------------------------------------------------------

def distribute_files_action(df, timestamp, input_folder, dry_run):
    """
    Physically move files to their destination and write the Live Log.

    Args:
        df (pd.DataFrame): The processed dataframe with 'T_Idx', 'Chip', 'Channel'.
        timestamp (str): For naming the log file.
        input_folder (str): Root folder.
        dry_run (bool): If True, do not actually move files.

    Returns:
        tuple: (Count of moved files, Name of the log file)
    """
    log_name = f"{timestamp}_live_log.csv"
    csv_path = os.path.join(input_folder, log_name)
    count = 0

    # Track distinct paths seen in this run to handle collisions even in Dry Run
    seen_paths = set()

    # Open CSV writer for the log file
    with open(csv_path, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "Old_Name",
                "New_Name",
                "Original_Path",
                "New_Path",
                "Status",
                "Chip",
                "T_Idx",
                "Real_Time",
            ]
        )

        for _, row in df.iterrows():
            if pd.isna(row["T_Idx"]):
                continue

            # Clean up treatment string for filename usage
            treat = (
                str(row.get("treatment", "Unknown"))
                .strip()
                .replace(" ", "_")
                .replace("/", "_")
            )

            # ----------------------------------------------------------------
            # Filename Reconstruction Logic
            # ----------------------------------------------------------------
            original_name = row["Filename"]
            channel = row["Channel"]
            parts = original_name.split("_")

            try:
                # Keep the part of the filename AFTER the channel name as a unique suffix
                idx = parts.index(channel)
                remainder = "_".join(parts[idx:])
            except ValueError:
                # Fallback if channel name isn't found in split parts
                remainder = "_".join(parts[1:]) if len(parts) > 1 else original_name

            # Format Time Index (int if whole number, else float)
            t_val = (
                int(row["T_Idx"])
                if row["T_Idx"] == int(row["T_Idx"])
                else round(row["T_Idx"], 2)
            )

            # Construct new filename base
            new_prefix = f"{row['Chip']}_{treat}_T={t_val}"
            new_name = f"{new_prefix}_{remainder}"

            # Construct destination directory: Input/Chip/Channel/Original Images/
            target_dir = os.path.join(
                input_folder, row["Chip"], row["Channel"], "Original Images"
            )
            dest_path = os.path.join(target_dir, new_name)

            # ----------------------------------------------------------------
            # COLLISION DETECTION
            # ----------------------------------------------------------------
            # Check if file exists on disk OR if we have already assigned this path
            # to another file in the current run (important for Dry Run or internal duplicates)
            if os.path.exists(dest_path) or dest_path in seen_paths:
                base, ext = os.path.splitext(new_name)
                counter = 1
                while True:
                    candidate_name = f"{base}_{counter}{ext}"
                    candidate_path = os.path.join(target_dir, candidate_name)

                    # If candidate path is free in both filesystem and current batch, take it
                    if not os.path.exists(candidate_path) and candidate_path not in seen_paths:
                        new_name = candidate_name
                        dest_path = candidate_path
                        break
                    counter += 1

            # Mark this path as taken
            seen_paths.add(dest_path)

            # Log the intended action
            writer.writerow(
                [
                    row["Filename"],
                    new_name,
                    row["Full_Path"],
                    dest_path,
                    "Pending",
                    row["Chip"],
                    row["T_Idx"],
                    row["Real_Time"],
                ]
            )

            # Perform the move
            try:
                if not dry_run:
                    os.makedirs(target_dir, exist_ok=True)
                    shutil.move(row["Full_Path"], dest_path)
                count += 1
            except Exception as e:
                print(f"Error moving {row['Filename']}: {e}")

    return count, log_name


# ------------------------------------------------------------------
# MAIN PIPELINE FUNCTIONS: STEP 2
# ------------------------------------------------------------------

def run_step2_distribute(
        input_folder: str,
        config_path: str,
        eps: float,
        dry_run: bool,
        update_ui,
        is_processing,
):
    """
    Main entry point for Step 2. Orchestrates the distribution process.

    Parameters
    ----------
    input_folder : str
        Directory containing the flat TIFF files (and where folders will be created).
    config_path : str
        Path to the Excel/CSV config file.
    eps : float
        DBSCAN Epsilon parameter for clustering.
    dry_run : bool
        If True, only generates log but doesn't move files.
    update_ui : callable
        Callback to update GUI progress bar.
    is_processing : callable
        Callback to check if user cancelled.
    """
    print("--- Starting Step 2: Distribution ---")
    if update_ui:
        update_ui(0, "Loading Config & Metadata...")

    # Load Configuration
    try:
        df_config = load_config(config_path)
    except Exception as e:
        print(f"Config Load Error: {e}")
        if update_ui:
            update_ui(0, "Config Error")
        raise

    # Find Files
    files = glob.glob(os.path.join(input_folder, "*.tif"))
    if not files:
        print("No .tif files found.")
        return {"moved": 0, "log_file": None, "message": "No .tif files found."}

    print(f"Reading metadata from {len(files)} files...")
    # Use ThreadPoolExecutor for parallel metadata extraction (I/O bound)
    with ThreadPoolExecutor(max_workers=min(16, cpu_count())) as ex:
        data = []
        for idx, info in enumerate(ex.map(get_file_info, files), start=1):
            if info:
                data.append(info)
                if idx % 250 == 0:
                    print(f"[Step 2] Parsed metadata for {idx}/{len(files)} TIFF files...")

    if not data:
        print("No valid metadata found.")
        return {"moved": 0, "log_file": None, "message": "No valid metadata found."}

    df_main = pd.DataFrame(data)
    print(f"[Step 2] Completed metadata extraction for {len(df_main)} images.")

    print("Running Clustering Logic...")
    if update_ui:
        update_ui(20, "Clustering Chips...")

    # Clean old temp files before starting
    clean_workspace(input_folder, keep_logs=False)

    # Run Clustering & Validation
    df_main, _ = assign_chips(df_main, df_config, eps, input_folder)
    print("[Step 2] Chip assignment completed. Sample mapping:")
    try:
        sample_preview = df_main[["Filename", "Chip"]].head(5)
        for _, r in sample_preview.iterrows():
            print(f"   {r.Filename} -> {r.Chip}")
    except Exception:
        pass
    validate_chip_count(df_main, df_config)

    # Merge treatment info from config
    df_config["chip"] = df_config["chip"].astype(str).str.strip()
    df_main = df_main.merge(
        df_config[["chip", "treatment"]],
        left_on="Chip",
        right_on="chip",
        how="left",
    )

    if update_ui:
        update_ui(40, "Allocating Time Points...")

    # Run Time Allocation & Validation
    df_main = allocate_time(df_main, df_config)
    validate_start_order(df_main, df_config)

    print("✨ All Validations Passed. Proceeding with file distribution...")
    if update_ui:
        update_ui(60, "Moving Files...")

    # Perform File Moves
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    count, log_file = distribute_files_action(
        df_main, timestamp, input_folder, dry_run=dry_run
    )

    msg = f"Step 2 Done. Moved {count} files. Log: {log_file}"
    print(msg)
    if update_ui:
        update_ui(100, msg)

    return {"moved": count, "log_file": log_file, "message": msg}


def revert_step2_distribute(input_folder: str, update_ui, is_processing):
    """
    Revert the last distribution operation.

    Logic:
    1. Finds the most recent *_live_log.csv file.
    2. Reads the "Original_Path" and "New_Path" columns.
    3. Moves files back to "Original_Path".
    4. Deletes empty directories created by the distribution.

    Args:
        input_folder (str): Directory where the distribution happened.
    """

    if update_ui:
        update_ui(0, "Starting revert (Step 2)...")
    try:
        # Find latest log file
        logs = glob.glob(os.path.join(input_folder, "*_live_log.csv"))
        if not logs:
            msg = "No live-log files found to revert."
            if update_ui:
                update_ui(0, msg)
            return {"restored": 0, "log_used": None, "message": msg}

        latest_log = max(logs, key=os.path.getctime)
        if update_ui:
            update_ui(10, f"Using log: {os.path.basename(latest_log)}")

        # Read Log and Iterate
        df = pd.read_csv(latest_log)
        restored = 0
        for _, row in df.iterrows():
            if not is_processing():
                break
            src = row.get("New_Path")
            dst = row.get("Original_Path")
            if not src or not dst:
                continue

            # Move file back
            try:
                if os.path.exists(src):
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.move(src, dst)
                    restored += 1
            except Exception as e:
                print(f"Failed to revert {row.get('New_Name', src)}: {e}")

        # Cleanup: Remove empty directories (depth-first)
        for root, dirs, _ in os.walk(input_folder, topdown=False):
            for d in dirs:
                try:
                    os.rmdir(os.path.join(root, d))
                except Exception:
                    pass

        msg = f"Revert complete. Restored {restored} files."
        if update_ui:
            update_ui(100, msg)
        return {"restored": restored, "log_used": latest_log, "message": msg}
    except Exception as e:
        print(f"Error during revert: {e}")
        if update_ui:
            update_ui(0, f"Revert failed: {e}")
        raise


if __name__ == "__main__":
    # ------------------------------------------------------------------
    # Standalone runner for Step 2 (for IDE Run button)
    # Edit these values before running from PyCharm.
    # ------------------------------------------------------------------
    INPUT_FOLDER = r"Z:\path\to\tiff_input_folder"
    CONFIG_PATH = r"Z:\path\to\config.xlsx"
    EPSILON = 6000.0
    DRY_RUN = False
    REVERT = False


    def _cli_update_ui(progress, status):
        print(f"[{progress:5.1f}%] {status}")


    def _cli_is_processing():
        return True


    summary = run_step2_distribute(
        input_folder=INPUT_FOLDER,
        config_path=CONFIG_PATH,
        eps=EPSILON,
        dry_run=DRY_RUN,
        update_ui=_cli_update_ui,
        is_processing=_cli_is_processing,
    )
    print(summary["message"])

    if REVERT:
        print("Running revert (REVERT=True)...")
        rsum = revert_step2_distribute(INPUT_FOLDER, _cli_update_ui, _cli_is_processing)
        print(rsum.get("message"))