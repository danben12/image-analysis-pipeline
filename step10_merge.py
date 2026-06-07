"""
STEP 10: DATA MERGE & CONCATENATION MODULE
==========================================
This module is the tenth step: merge droplet metadata CSVs with bacteria count
CSVs from Step 9, apply unit conversion (pixels to microns by mag), compute
Volume and bins, and write merged CSVs plus MASTER_merged_bacteria_count.csv.
Maintained for future students.

WHAT IT DOES: Finds droplet metadata and count CSVs per chip/channel; merges on
Droplet ID; converts units; computes Volume (spherical cap), log_Volume,
bins; writes merged_*.csv and MASTER CSV. See docs/STEP10_merge.md.
"""

import glob
import math
import os

import numpy as np
import pandas as pd

from shared_utils import load_config


# ------------------------------------------------------------------
# MAIN PIPELINE FUNCTION: STEP 10
# ------------------------------------------------------------------

def run_step10_merge(
        root_dir: str,
        target_chips,
        drop_folder_name: str,
        counts_folder_name: str,
        input_unit: str,
        mag: str,
        config_path: str,
        update_ui,
        is_processing,
):
    """
    Core logic for Step 10: Merge droplet metadata and bacteria counts.

    Parameters
    ----------
    input_unit : str
        "Pixels" or "Microns". Defines the units of the input CSVs from Fiji.
    mag : str
        "10x", "20x", or "40x". Determines the pixel-to-micron scaling factor.
    """
    print("--- Starting Step 10: Data Merge ---")

    # Pixel-to-Micron scaling factors
    # (e.g., at 10x, 1 pixel = 0.65 microns)
    scale_map = {"10x": 0.65, "20x": 0.33, "40x": 0.16}
    scale = scale_map.get(mag, 0.16)

    # Optional: load configuration for slice/treatment labels
    slice_label_map = {}
    if config_path:
        try:
            df_config = load_config(config_path)
            # Expect at least 'chip' and 'treatment' columns (lowercased by load_config)
            if "chip" in df_config.columns and "treatment" in df_config.columns:
                df_config["chip"] = df_config["chip"].astype(str).str.strip()
                df_config["treatment"] = df_config["treatment"].astype(str).str.strip()
                for _, row in df_config.iterrows():
                    chip_id = row["chip"]
                    treatment = row["treatment"]
                    # Build slice label as "{chip} {treatment}"
                    slice_label_map[chip_id] = f"{chip_id} {treatment}".strip()
            else:
                print(
                    "Warning (Step 10): Config file missing required columns "
                    "'chip' and/or 'treatment'. Falling back to chip name only for Slice."
                )
        except Exception as e:
            print(f"Config Load Error in Step 10: {e}")

    processed_files = []

    total = len(target_chips)
    for i, chip_name in enumerate(target_chips):
        if not is_processing():
            break

        if update_ui:
            update_ui((i / total) * 100, f"Merging Data for {chip_name}...")
        print(f"[Step 10] Merging chip {chip_name}...")

        chip_path = os.path.join(root_dir, chip_name)

        # 1. File Discovery
        d_files = []
        c_files = []

        # Find Droplet CSVs (Morphology data)
        for r, d, f in os.walk(chip_path):
            if os.path.basename(r) == drop_folder_name:
                d_files.extend(glob.glob(os.path.join(r, "*.csv")))

        # Find Bacteria Count CSVs (Biological data)
        for r, d, f in os.walk(chip_path):
            if os.path.basename(r) == counts_folder_name:
                c_files.extend(glob.glob(os.path.join(r, "*.csv")))

        if not d_files:
            print(f"Skipping {chip_name}: Missing Droplet CSV.")
            continue

        # Load Droplet Data (Assumes 1 master droplet file per chip/position)
        droplet_csv = d_files[0]
        print(f"[Step 10] Using droplet CSV: {os.path.basename(droplet_csv)}")
        droplets_data = pd.read_csv(droplet_csv)

        # Iterate through Bacteria Channels (e.g., Ph, GFP)
        for counts_csv in c_files:
            try:
                print(
                    f"[Step 10] Merging counts from {os.path.basename(counts_csv)} "
                    f"with droplet CSV for chip {chip_name}..."
                )
                counts_data = pd.read_csv(counts_csv)

                # --------------------------------------------------------
                # Channel Name Inference
                # --------------------------------------------------------
                try:
                    counts_dir = os.path.dirname(counts_csv)
                    parent_dir = os.path.dirname(counts_dir)
                    channel_name = os.path.basename(parent_dir)
                    # If folder structure is flat, fallback to parsing filename
                    if channel_name == chip_name:
                        channel_name = "Unknown"
                except Exception:
                    channel_name = "Unknown"

                if channel_name == "Unknown":
                    base_f = os.path.basename(counts_csv)
                    parts = base_f.replace(".csv", "").split("_")
                    if len(parts) >= 4:
                        channel_name = parts[-1]

                counts_data["Channel"] = channel_name

                # Standardize column names for merge
                if "Droplet_ID" in counts_data.columns:
                    counts_data.rename(columns={"Droplet_ID": "Droplet"}, inplace=True)

                # --------------------------------------------------------
                # Merging Logic (Left Join)
                # --------------------------------------------------------
                # Left Join ensures we keep all bacteria count records, attaching
                # droplet metadata where IDs match.
                merged = pd.merge(
                    counts_data, droplets_data, left_on="Droplet", right_on="Label", how="left"
                )

                # --------------------------------------------------------
                # Unit Conversions (Pixels -> Microns)
                # --------------------------------------------------------
                if input_unit == "Pixels":
                    # Input is in pixels, convert to physical units
                    merged["pixel_Area"] = merged["Area"]
                    merged["Area"] = merged["pixel_Area"] * (scale * scale)  # Area = scale^2
                    if "X" in merged.columns:
                        merged["X"] = merged["X"] * scale
                    if "Y" in merged.columns:
                        merged["Y"] = merged["Y"] * scale
                else:
                    # Input is already in Microns, calculate pixel area for reference
                    merged["pixel_Area"] = (merged["Area"] / (scale * scale)).astype(int)

                # Rename columns to standard output format
                rename_map = {"Chip": "Slice", "Biomass": "Count", "Time": "time"}
                if "Bacteria_Area" in merged.columns:
                    rename_map["Bacteria_Area"] = "Count"
                merged.rename(columns=rename_map, inplace=True)

                # Fill missing time with 0
                if "time" not in merged.columns:
                    merged["time"] = 0

                # Select and Reorder columns
                desired_order = [
                    "Slice",
                    "Channel",
                    "Count",
                    "Droplet",
                    "pixel_Area",
                    "Area",
                    "X",
                    "Y",
                    "time",
                ]
                available_cols = [c for c in desired_order if c in merged.columns]
                merged = merged[available_cols]

                # --------------------------------------------------------
                # Advanced Calculations (Volume, Bins, Filtering)
                # --------------------------------------------------------

                # 1. Metadata Enrichment
                merged["Droplet"] = pd.factorize(merged["Droplet"])[0] + 1
                merged["Well"] = chip_name
                merged["initialOD"] = 0.05
                merged["DW"] = merged["Droplet"].astype(str) + "_" + merged["Well"].astype(str)
                # Slice label from config: "{chip} {treatment}" if available,
                # otherwise just fall back to the chip name.
                slice_label = slice_label_map.get(str(chip_name).strip(), str(chip_name).strip())
                merged["Slice"] = slice_label

                # 2. Volume Estimation
                # Assumes droplets are flattened spherical caps.
                # theta = Contact angle in radians (32 degrees approximation)
                theta = math.radians(32)
                # D = Diameter derived from Area
                D = 2 * np.sqrt(merged["Area"] / np.pi)
                # Volume calculation for spherical cap
                merged["Volume"] = (
                        (np.pi * D ** 3) / 24
                        * (
                                (2 - 3 * np.cos(theta) + np.cos(theta) ** 3)
                                / (np.sin(theta) ** 3)
                        )
                )

                # 3. Log-Scale Binning
                merged["log_Volume"] = np.log10(merged["Volume"])
                vol_labels = ["0 - 1", "1 - 2", "2 - 3", "3 - 4", "4 - 5", "5 - 6", "6 - 7", "7 - 8"]
                cut_bins_vol = [0, 1, 2, 3, 4, 5, 6, 7, 8]
                merged["Bins_vol"] = pd.cut(merged["log_Volume"], bins=cut_bins_vol)
                merged["Bins_vol_txt"] = pd.cut(
                    merged["log_Volume"], bins=cut_bins_vol, labels=vol_labels
                )

                # 4. Spatial Filtering (Circle boundary check)
                circle_radius = 13200 / 2
                circle_center_x = 13200 / 2
                circle_center_y = 13200 / 2
                merged['distance_to_center'] = np.sqrt(
                    (merged['X'] - circle_center_x) ** 2 + (merged['Y'] - circle_center_y) ** 2)
                merged['is_inside_circle'] = merged['distance_to_center'] <= circle_radius

                # Placeholder for collaborative features
                merged["Google Drive Link"] = ""

                # Save Individual Merged File
                counts_dir = os.path.dirname(counts_csv)
                base_name = os.path.basename(counts_csv)
                save_path = os.path.join(counts_dir, f"merged_{base_name}")
                merged.to_csv(save_path, index=False)
                processed_files.append(save_path)
                print(f"[Step 10] Wrote merged CSV: {os.path.basename(save_path)}")

            except Exception as e:
                print(f"Error merging specific file {counts_csv}: {e}")

    # ------------------------------------------------------------------
    # FINAL CONCATENATION
    # ------------------------------------------------------------------

    master_path = None
    if processed_files:
        if update_ui:
            update_ui(95, "Concatenating all chips...")

        print("Concatenating master file...")
        master_df = pd.DataFrame()

        # Combine all individual merged files into one massive dataframe
        for p in processed_files:
            df = pd.read_csv(p)
            master_df = pd.concat([master_df, df], ignore_index=True)

        master_path = os.path.join(root_dir, "MASTER_merged_bacteria_count.csv")
        master_df.to_csv(master_path, index=False)
        print("--- Step 10 Finished Successfully ---")
    else:
        print("No files were merged.")

    if update_ui:
        update_ui(0, "Ready")

    return {"master_path": master_path, "merged_files": processed_files}


if __name__ == "__main__":
    # ------------------------------------------------------------------
    # Standalone runner for Step 10 (for IDE Run button)
    # Edit these values before running from PyCharm.
    # ------------------------------------------------------------------
    ROOT_DIR = r"Z:\path\to\experiment_root"
    TARGET_CHIPS = ["C1", "C2"]
    DROP_FOLDER_NAME = "csv"
    COUNTS_FOLDER_NAME = "Counts"
    CONFIG_PATH = r"Z:\path\to\config.xlsx"
    INPUT_UNIT = "Pixels"  # or "Microns"
    MAG = "10x"


    def _cli_update_ui(progress, status):
        print(f"[{progress:5.1f}%] {status}")


    def _cli_is_processing():
        return True


    summary = run_step10_merge(
        root_dir=ROOT_DIR,
        target_chips=TARGET_CHIPS,
        drop_folder_name=DROP_FOLDER_NAME,
        counts_folder_name=COUNTS_FOLDER_NAME,
        config_path=CONFIG_PATH,
        input_unit=INPUT_UNIT,
        mag=MAG,
        update_ui=_cli_update_ui,
        is_processing=_cli_is_processing,
    )
    if summary["master_path"]:
        print(f"Master CSV saved at: {summary['master_path']}")
    else:
        print("No files were merged.")