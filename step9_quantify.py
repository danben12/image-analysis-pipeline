"""
STEP 9: QUANTIFICATION MODULE
=============================
This module is the ninth step: match bacteria ROIs to droplets and compute
per-droplet Count or Biomass over time, with optional per-chip circular
include-region. Maintained for future students.

WHAT IT DOES: Loads droplet ROI ZIPs and builds STRtree; for each timepoint
loads bacteria ROI ZIP, finds containing droplet per bacterium, optionally
filters by circle_defs, aggregates Count or Biomass per droplet; writes
bacteria_counts_<Chip>_<Channel>.csv in Counts/. See docs/STEP9_quantify.md.
"""

import glob
import os
import time

import numpy as np
import pandas as pd
from shapely.geometry import Polygon, Point
from shapely.prepared import prep
from shapely.strtree import STRtree

from shared_utils import extract_chip_and_time


# ------------------------------------------------------------------
# HELPER: GEOMETRY
# ------------------------------------------------------------------

def calculate_polygon_area(coords):
    """
    Calculate the area of a polygon using the Shoelace Formula.
    Used to verify ROI areas if not explicitly provided in metadata.
    """
    x, y = zip(*coords)
    return 0.5 * abs(
        sum(
            x[i] * y[(i + 1) % len(coords)]
            - y[i] * x[(i + 1) % len(coords)]
            for i in range(len(coords))
        )
    )


def read_roi_metadata_from_zip(zip_file_path, min_area_threshold=0):
    """
    Read ROI metadata (coordinates, area) from a Fiji-generated .zip of .roi files.

    Args:
        zip_file_path (str): Path to the .zip file containing .roi files.
        min_area_threshold (float): Filter out ROIs smaller than this (noise reduction).

    Returns:
        list of dict: [{'name': str, 'coordinates': [(x,y)...], 'area': float}, ...]
    """
    import zipfile
    import roifile

    roi_metadata = []
    try:
        with zipfile.ZipFile(zip_file_path, "r") as zip_ref:
            for file_name in zip_ref.namelist():
                # Process only ROI files
                if not file_name.endswith(".roi"):
                    continue

                with zip_ref.open(file_name) as roi_file:
                    # Parse binary ImageJ ROI format
                    roi = roifile.ImagejRoi.frombytes(roi_file.read())
                    coords = roi.coordinates()

                    # Skip invalid shapes
                    if len(coords) < 3:
                        continue

                    area = calculate_polygon_area(coords)

                    # Apply size filter
                    if area <= min_area_threshold:
                        continue

                    roi_metadata.append(
                        {
                            "name": os.path.splitext(file_name)[0],
                            "coordinates": coords,
                            "area": area,
                        }
                    )
    except Exception as e:
        print(f"Error reading ROIs from {zip_file_path}: {e}")
    return roi_metadata


# ------------------------------------------------------------------
# MAIN PIPELINE FUNCTION: STEP 9
# ------------------------------------------------------------------

def run_step9_quantify(
        root_dir: str,
        target_chips,
        bacteria_folder_name: str,
        droplet_folder_name: str,
        threshold: float,
        metric: str,
        update_ui,
        is_processing,
        use_circle_filter: bool = False,
        circle_defs: dict | None = None,
):
    """
    Core logic for Step 9: Quantification of bacteria vs droplets.

    Algorithm:
    1. Load all DROPLET polygons for a chip.
    2. Build a Spatial Index (STRtree) for droplets to enable fast lookup.
    3. Iterate through BACTERIA files (timepoints).
    4. For each bacterium:
       - Find its centroid.
       - Query the spatial index to find which droplet contains it.
    5. Sum up the metric (Count or Area) per droplet.
    6. Optionally apply a circular include-region per chip/channel to bacteria ROIs.
    7. Save CSV.

    Parameters
    ----------
    threshold : float
        Minimum area for a bacteria ROI to be counted (noise filter).
    metric : str
        "Biomass" (sum of areas) or "Count" (number of ROIs).
    use_circle_filter : bool, optional
        If True, apply an in-memory circular include-region to bacteria ROIs
        per chip/channel. Only ROIs whose centroids fall inside the circle
        contribute to the counts.
    circle_defs : dict, optional
        Mapping from a key \"{chip_name}|{channel_name}\" to a dict with
        \"center_x\", \"center_y\", and \"radius\" (all in pixel units).
    """
    print("--- Starting Step 9: Quantification ---")
    if update_ui:
        update_ui(0, "Scanning all chips...")

    global_results = []

    for chip_name in target_chips:
        if not is_processing():
            break

        chip_path = os.path.join(root_dir, chip_name)
        print(f"Processing Chip {chip_name}...")

        # 1. Discovery: Find all bacteria and droplet folders
        bact_folders = []
        for r, d, f in os.walk(chip_path):
            if os.path.basename(r) == bacteria_folder_name:
                bact_folders.append(r)

        if not bact_folders:
            print(f"  No bacteria folders found in {chip_name}")
            continue

        found_drop_folders = []
        for r, d, f in os.walk(chip_path):
            if os.path.basename(r) == droplet_folder_name:
                found_drop_folders.append(r)

        # 2. Load Droplets & Build Spatial Index
        droplets_rois = []
        droplets_ready = False
        prepared_droplets = []
        droplet_names = []
        tree = None

        if found_drop_folders:
            # Assuming droplets are static per chip (one zip file for the whole chip/pos)
            # Or usually 1 zip per position. Here logic assumes one master zip or processes first found.
            # *Note*: Adapt if droplets move over time (tracking). Currently assumes static.
            drop_zips = glob.glob(os.path.join(found_drop_folders[0], "*.zip"))
            if drop_zips:
                try:
                    print(f"  Loading droplet ROIs from {os.path.basename(drop_zips[0])}...")
                    droplets_rois = read_roi_metadata_from_zip(drop_zips[0], 0)
                    if droplets_rois:
                        print(f"  Loaded {len(droplets_rois)} droplet ROIs.")
                        # Create Shapely Polygons
                        droplet_polygons = [Polygon(d["coordinates"]) for d in droplets_rois]
                        droplet_names = [d["name"] for d in droplets_rois]

                        # Prepare geometry for faster "contains" checks
                        prepared_droplets = [prep(p) for p in droplet_polygons]

                        # Build R-tree for fast spatial indexing
                        tree = STRtree(droplet_polygons)
                        droplets_ready = True
                except Exception as e:
                    print(f"  Error loading droplets: {e}")

        if not droplets_ready:
            print(f"  Skipping {chip_name}: No valid droplets found.")
            continue

        # 3. Iterate through CHANNELS (defined by existence of bacteria folders)
        for b_folder in bact_folders:
            if not is_processing():
                break

            channel_dir = os.path.dirname(b_folder)
            channel_name = os.path.basename(channel_dir)

            print(f"  > Processing Channel: {channel_name}")

            # Determine optional circular include-region for this chip (applies to all channels)
            circle = None
            if use_circle_filter and circle_defs:
                key = str(chip_name)
                circle = circle_defs.get(key)

            # Get all timepoint zip files
            bact_files = glob.glob(os.path.join(b_folder, "*.zip"))
            # Sort by time to keep CSV ordered
            bact_files = sorted(bact_files, key=extract_chip_and_time)

            all_time_results = []

            for bacteria_zip in bact_files:
                if not is_processing():
                    break

                _, time_point = extract_chip_and_time(bacteria_zip)
                msg = f"    Processing {channel_name} T={time_point}"
                if update_ui:
                    update_ui(0, msg)

                try:
                    # Load Bacteria ROIs
                    bacteria_rois = read_roi_metadata_from_zip(bacteria_zip, threshold)
                    print(
                        f"    Loaded {len(bacteria_rois)} bacteria ROIs "
                        f"from {os.path.basename(bacteria_zip)} (threshold={threshold})"
                    )
                    current_matches = []

                    if bacteria_rois:
                        # Precompute circle parameters (if defined) to avoid dict lookups in the inner loop
                        if circle:
                            cx0 = float(circle.get("center_x", 0.0))
                            cy0 = float(circle.get("center_y", 0.0))
                            r = float(circle.get("radius", 0.0))
                            r2 = r * r
                        else:
                            cx0 = cy0 = r2 = None

                        for bact in bacteria_rois:
                            # 4. Spatial Matching
                            coords = np.array(bact["coordinates"])
                            cx, cy = coords.mean(axis=0)

                            # Optional circular include-region filter based on centroid
                            if cx0 is not None and cy0 is not None and r2 is not None:
                                dx = cx - cx0
                                dy = cy - cy0
                                if dx * dx + dy * dy > r2:
                                    # Skip this ROI entirely if its centroid is outside the circle
                                    continue

                            center = Point(cx, cy)

                            # Query Tree: Returns indices of potential bounding-box collisions
                            # This filters 1000s of droplets down to ~1-4 candidates instantly.
                            candidate_idxs = tree.query(center)

                            match_name = None
                            for idx in candidate_idxs:
                                # Precise check: Is the center point actually inside the polygon?
                                if prepared_droplets[idx].contains(center):
                                    match_name = droplet_names[idx]
                                    break

                            if match_name:
                                current_matches.append((match_name, bact["area"]))

                    # 5. Aggregation
                    # Initialize all droplets with 0 count/biomass
                    droplet_sum = {d: 0 for d in droplet_names}

                    for d_name, area in current_matches:
                        if d_name in droplet_sum:
                            if metric == "Biomass":
                                droplet_sum[d_name] += area
                            else:
                                droplet_sum[d_name] += 1

                    # 6. Format Data for CSV
                    for d_name, val in droplet_sum.items():
                        all_time_results.append(
                            {
                                "Chip": chip_name,
                                "Time": time_point,
                                "Droplet_ID": d_name,
                                f"{metric}": val,
                                "Channel": channel_name,
                            }
                        )

                except Exception as e:
                    print(f"    Error {os.path.basename(bacteria_zip)}: {e}")

            # 7. Save Channel CSV
            if all_time_results:
                out_df = pd.DataFrame(all_time_results)
                output_dir = os.path.join(channel_dir, "Counts")
                os.makedirs(output_dir, exist_ok=True)

                # Add a suffix to the output CSV name depending on what is counted
                # Biomass -> "_Biomass", Count -> "_single_cells"
                metric_suffix = "Biomass" if metric == "Biomass" else "single_cells"
                save_name = f"bacteria_counts_{chip_name}_{channel_name}_{metric_suffix}.csv"
                out_path = os.path.join(output_dir, save_name)

                out_df.sort_values(by=["Time", "Droplet_ID"], inplace=True)
                out_df.to_csv(out_path, index=False)
                print(f"    Saved: {save_name}")
                global_results.extend(all_time_results)

    if update_ui:
        update_ui(100, "Step 9 Complete!")
    print("--- Step 9 Finished Successfully ---")

    return {"results": global_results, "message": "Step 9 Complete"}


if __name__ == "__main__":
    # ------------------------------------------------------------------
    # Standalone runner for Step 9 (for IDE Run button)
    # Edit these values before running from PyCharm.
    # ------------------------------------------------------------------
    ROOT_DIR = r"Z:\path\to\experiment_root"
    TARGET_CHIPS = ["C1", "C2"]
    BACTERIA_FOLDER_NAME = "bacteria validation"
    DROPLET_FOLDER_NAME = "zip"
    THRESHOLD = 4.0
    METRIC = "Biomass"  # or "Count"


    def _cli_update_ui(progress, status):
        print(f"[{progress:5.1f}%] {status}")


    def _cli_is_processing():
        return True


    summary = run_step9_quantify(
        root_dir=ROOT_DIR,
        target_chips=TARGET_CHIPS,
        bacteria_folder_name=BACTERIA_FOLDER_NAME,
        droplet_folder_name=DROPLET_FOLDER_NAME,
        threshold=THRESHOLD,
        metric=METRIC,
        update_ui=_cli_update_ui,
        is_processing=_cli_is_processing,
        use_circle_filter=False,
        circle_defs=None,
    )
    print(summary["message"])