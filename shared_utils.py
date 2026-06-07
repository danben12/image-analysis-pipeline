"""
SHARED UTILITIES MODULE
=======================
This module contains helper functions used across multiple pipeline steps.
These utilities provide common functionality for:
- Time formatting for progress displays
- Workspace cleanup (removing old temporary files)
- Configuration file loading from CSV/Excel
- Filename parsing to extract metadata (chip IDs, time points)

All functions are designed to maintain compatibility with the original
monolithic pipeline, ensuring consistent behavior across all steps.
"""

import os
import glob
import json
import re
from datetime import datetime

# Third-party imports
import pandas as pd


# ------------------------------------------------------------------
# UTILITY: TIME FORMATTING
# ------------------------------------------------------------------
# Purpose: Helpers for displaying elapsed time and ETA in the UI.

def format_seconds(seconds):
    """
    Convert seconds to a readable string (MM:SS or HH:MM:SS).

    This is copied from the original monolithic pipeline file to keep
    behavior identical, so that existing progress / ETA displays remain
    unchanged when reused from the step modules.

    Args:
        seconds: Integer or float representing total seconds, or None

    Returns:
        String formatted as:
        - "--:--" if seconds is None or negative
        - "MM:SSs" for times less than 1 hour (e.g., "05m 30s")
        - "Xh MM:SSs" for times >= 1 hour (e.g., "2h 05m 30s")

    Example:
        format_seconds(125) returns "02m 05s"
        format_seconds(3661) returns "1h 01m 01s"
    """
    if seconds is None or seconds < 0:
        return "--:--"
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    if h > 0:
        return f"{h}h {m:02d}m {s:02d}s"
    return f"{m:02d}m {s:02d}s"


# ------------------------------------------------------------------
# UTILITY: WORKSPACE CLEANUP
# ------------------------------------------------------------------
# Purpose: Manage temporary files and ensure clean state for pipeline steps.

def clean_workspace(input_folder, keep_logs: bool = False):
    """
    Delete old clustering plots and (optionally) old live-log CSVs from
    the distribution step.

    Logic is preserved exactly from the original script.
    This function helps keep the workspace clean by removing temporary files
    from previous runs. It's typically called at the start of Step 2 (distribute).

    Args:
        input_folder: Path to the folder containing temporary files
        keep_logs: Boolean flag
            - If False (default): Also delete live-log CSV files
            - If True: Keep live-log files (useful for debugging/auditing)

    Removed Files:
        - All files matching pattern: *_clustering_map.png
        - All files matching pattern: *_live_log.csv (if keep_logs=False)

    Note:
        Silently ignores any deletion errors (e.g., file locked by another process)
    """
    # Remove clustering visualization plots from previous runs
    for f in glob.glob(os.path.join(input_folder, "*_clustering_map.png")):
        try:
            os.remove(f)
        except Exception:
            pass

    # Remove live-log CSV files if requested (these track file movements)
    if not keep_logs:
        for f in glob.glob(os.path.join(input_folder, "*_live_log.csv")):
            try:
                os.remove(f)
            except Exception:
                pass


# ------------------------------------------------------------------
# UTILITY: CONFIGURATION MANAGEMENT
# ------------------------------------------------------------------
# Purpose: Load and normalize experimental parameter files.

def load_config(path: str) -> pd.DataFrame:
    """
    Load a configuration table from CSV or Excel and normalize column names.

    This matches the behavior of the original `load_config` helper.
    Configuration files define experimental setup, chip metadata, channel info, etc.

    Args:
        path: File path to configuration file (.csv or .xlsx/.xls)

    Returns:
        pandas DataFrame with:
        - All column names converted to lowercase
        - All column names stripped of leading/trailing whitespace
        - Data from the first sheet (for Excel files)

    Raises:
        FileNotFoundError: If the config file doesn't exist
        pd.errors.ParserError: If file format is invalid

    Example:
        config_df = load_config("experiment_config.xlsx")
        # Columns become: 'chip_id', 'channel_name', 'well_id', etc.
    """
    # Determine file format and read accordingly
    if path.endswith(".csv"):
        # Read from comma-separated values file
        df = pd.read_csv(path)
    else:
        # Read from Excel file (supports .xls and .xlsx)
        df = pd.read_excel(path)

    # Normalize column names: lowercase and strip whitespace
    # This ensures consistent access regardless of how the user formatted the header
    df.columns = [c.strip().lower() for c in df.columns]
    return df


# ------------------------------------------------------------------
# UTILITY: METADATA PARSING
# ------------------------------------------------------------------
# Purpose: Extract experimental metadata (Chip ID, Time Point) from filenames.

def extract_chip_and_time(filepath):
    """
    Extract (chip_id, time_point) from a filename / path.

    This function parses metadata from file paths and names to identify:
    - Which chip an image belongs to (e.g., C1, C12)
    - What time point the image was acquired (e.g., T=0, T=5)

    - Chip ID is parsed from patterns like 'C12' in the filename or folders.
    - Time point is parsed from 'T=<int>' in the filename.

    This is lifted unchanged from the original script so that
    sorting / grouping semantics stay the same.

    Args:
        filepath: Full path or filename string to parse

    Returns:
        Tuple of (chip_id, time_point) where:
        - chip_id: Integer extracted from 'C' prefix (e.g., 12 from 'C12')
                   Defaults to 99999 if not found
        - time_point: Integer extracted from 'T=<int>' pattern
                      Defaults to 99999 if not found

    Parsing Rules:
        1. For chip ID:
           - First tries filename for pattern like 'C12' or '_C12_'
           - Then searches path folders from right to left for '^C\d+$' pattern
           - Example: "/root/C3/image.tif" → chip_id = 3
        2. For time point:
           - Searches filename for 'T=<digits>' pattern
           - Example: "image_T=5_data.tif" → time_point = 5

    Example:
        extract_chip_and_time("/experiment/C7/T=2_Ph_001.tif")
        # Returns: (7, 2)

        extract_chip_and_time("unknown_file.tif")
        # Returns: (99999, 99999)
    """
    # Extract filename from full path for pattern matching
    filename = os.path.basename(filepath)

    # Initialize with default values (high numbers so they sort to end if unmatched)
    chip_id = 99999
    time_point = 99999

    # Try to extract chip ID from filename pattern like 'C12' or '_C12_'
    match_file = re.search(r"(?:^|_)C(\d+)(?:_|\.)", filename)
    if match_file:
        chip_id = int(match_file.group(1))
    else:
        # Fallback: search path folders from right to left for pattern like 'C12'
        path_parts = os.path.normpath(filepath).split(os.sep)
        for part in reversed(path_parts):
            if re.match(r"^C\d+$", part):
                chip_id = int(part[1:])
                break

    # Extract time point from filename pattern 'T=<integer>'
    match_time = re.search(r"T=(\d+)", filename)
    if match_time:
        time_point = int(match_time.group(1))

    return chip_id, time_point


# ------------------------------------------------------------------
# UTILITY: CHANNEL SCANNING
# ------------------------------------------------------------------

def scan_channels(root_dir: str):
    """
    Scan an experiment root directory and return a sorted list of channel
    names (subdirectories found under chip folders).

    This helper is shared across multiple steps (e.g., Steps 5, 9, 12) to
    keep channel discovery logic consistent.
    """
    if not root_dir or not os.path.exists(root_dir):
        return []

    found_channels = set()
    try:
        chip_dirs = [f.path for f in os.scandir(root_dir) if f.is_dir()]
        for chip_path in chip_dirs:
            if os.path.basename(chip_path) in ["$RECYCLE.BIN", "System Volume Information"]:
                continue
            subdirs = [
                d
                for d in os.listdir(chip_path)
                if os.path.isdir(os.path.join(chip_path, d))
            ]
            for d in subdirs:
                if d not in ["HDF5", "Analysis", "Counts", "System Volume Information"]:
                    found_channels.add(d)
    except Exception:
        return []

    return sorted(found_channels)