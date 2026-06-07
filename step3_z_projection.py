"""
STEP 3: Z-PROJECTION MODULE (BEST FOCUS)
========================================
This module is the third step of the pipeline: convert 3D Z-stacks into single
2D "Best Z" images by selecting the sharpest Z-slice per grid tile. Maintained
for future students.

WHAT IT DOES: Scans for 3D TIFFs in Original Images; splits each stack into a
grid (e.g. 10x10); for each tile computes Laplacian variance (focus score) at
every Z and keeps the sharpest slice; stitches tiles back and writes *_BestZ.tif
with preserved metadata. See docs/STEP3_z_projection.md for full documentation.
"""

import os
import time
from multiprocessing import Pool, cpu_count

import json

import numpy as np
import tifffile as tiff

from shared_utils import format_seconds


# ------------------------------------------------------------------
# HELPER: METADATA EXTRACTION
# ------------------------------------------------------------------
# Purpose: Preserve critical experimental data (Stage Position, Time) when creating new images.

def get_clean_metadata(filename, output_name, input_tif):
    """
    Extract or synthesize metadata from an input TIFF for Best-Z output.

    Copied from the original script to maintain identical behavior.

    Args:
        filename (str): Name of the original input file.
        output_name (str): Name of the new 2D output file.
        input_tif (TiffFile): Opened tifffile object to read tags from.

    Returns:
        dict: Standardized metadata dictionary (Real_Time, Stage coords, Calibration).
    """
    meta_row = {
        "Original_File": filename,
        "Output_Filename": output_name,
        "Real_Time": "N/A",
        "Stage_X_um": 0.0,
        "Stage_Y_um": 0.0,
        "Stage_Z_Start_um": 0.0,
        "Calibration_X_um": 1.0,
        "Index_T": 0,
        "Index_P": 0,
        "Index_C": 0,
    }

    try:
        # Attempt to read ImageJ-specific metadata block ("Info" tag)
        ij_meta = input_tif.imagej_metadata
        mm_data = {}
        if ij_meta and "Info" in ij_meta:
            try:
                info_content = ij_meta["Info"]
                if isinstance(info_content, bytes):
                    info_content = info_content.decode("utf-8", errors="ignore")
                mm_data = json.loads(info_content)
            except Exception:
                pass

        # Helper to search multiple potential keys for a value
        def find_val(keys, default_val):
            for key in keys:
                if key in mm_data:
                    return mm_data[key]
                if ij_meta and key in ij_meta:
                    return ij_meta[key]
            return default_val

        # Extract values using common variations of key names
        meta_row["Real_Time"] = find_val(
            ["Time", "Acquisition-Time-Local", "Real_Time"], "N/A"
        )
        meta_row["Stage_X_um"] = float(
            find_val(["XPositionUm", "Stage_X_um"], 0.0)
        )
        meta_row["Stage_Y_um"] = float(
            find_val(["YPositionUm", "Stage_Y_um"], 0.0)
        )
        meta_row["Stage_Z_Start_um"] = float(
            find_val(["ZPositionUm", "Stage_Z_Start_um"], 0.0)
        )

        # Handle Pixel Calibration (Microns per Pixel)
        px_size = find_val(["PixelSizeUm", "Calibration_X_um"], None)
        if px_size:
            meta_row["Calibration_X_um"] = float(px_size)
        else:
            # Fallback: Calculate from XResolution tag if available
            try:
                x_res = input_tif.pages[0].tags["XResolution"].value
                if x_res and x_res[0] > 0:
                    meta_row["Calibration_X_um"] = 1.0 / (x_res[0] / x_res[1])
            except Exception:
                pass

        # Extract Indices
        meta_row["Index_T"] = int(
            find_val(["Index_T", "FrameIndex"], 0)
        )
        meta_row["Index_P"] = int(
            find_val(["Index_P", "PositionIndex"], 0)
        )
        meta_row["Index_C"] = int(
            find_val(["Index_C", "ChannelIndex"], 0)
        )

    except Exception:
        pass

    return meta_row


# ------------------------------------------------------------------
# CORE ALGORITHM: BEST FOCUS CALCULATION
# ------------------------------------------------------------------
# Purpose: Logic to split images, calculate sharpness, and select best tiles.

def split_image_z(image, rows, cols):
    """
    Divide a 2D image slice into a grid of smaller tiles.
    Handles padding if image dimensions are not divisible by rows/cols.
    """
    height, width = image.shape[1:3]

    # Calculate padding required to fit the grid perfectly
    padded_height = (height + rows - 1) // rows * rows
    padded_width = (width + cols - 1) // cols * cols

    # Create padded buffer
    padded_image = np.zeros(
        (image.shape[0], padded_height, padded_width), dtype=image.dtype
    )
    padded_image[:, :height, :width] = image

    row_height = padded_height // rows
    col_width = padded_width // cols
    split_images = []

    # Extract tiles
    for i in range(rows):
        for j in range(cols):
            tile = padded_image[
                :, i * row_height: (i + 1) * row_height, j * col_width: (j + 1) * col_width
            ]
            split_images.append(tile)
    return split_images


def focus_score_z(image):
    """
    Calculate the "sharpness" of an image using Variance of Laplacian.
    Higher score = Sharper edges = Better focus.

    Requires OpenCV (cv2).
    """
    import cv2

    if image.size == 0:
        return 0
    # Gaussian blur to reduce noise before edge detection
    blurred = cv2.GaussianBlur(image, (5, 5), 0)
    # Calculate variance of the Laplacian (standard focus measure)
    return cv2.Laplacian(blurred, cv2.CV_64F).var()


def get_best_tile_z(z_tower):
    """
    Given a stack of the same tile at different Z-heights ('z_tower'),
    return the single 2D tile that has the highest focus score.
    """
    scores = [focus_score_z(slice_2d) for slice_2d in z_tower]
    max_idx = scores.index(max(scores))
    return z_tower[max_idx]


# ------------------------------------------------------------------
# WORKER FUNCTION: MULTIPROCESSING
# ------------------------------------------------------------------

def process_z_task(args):
    """
    Worker used by multiprocessing.Pool to create Best-Z projections.

    Steps:
    1. Reads the 3D stack.
    2. Splits it into a grid (e.g., 10x10).
    3. Finds the best Z-plane for each grid section.
    4. Stitches the best sections into a final 2D image.
    5. Saves output with metadata.
    """
    filepath, output_folder, grid_size = args
    filename = os.path.basename(filepath)
    print(f"[Step 3] Starting Best-Z projection for {filename}")

    # Construct output filename
    save_name = filename.replace(".tif", "_BestZ.tif")
    if not save_name.endswith(".tif"):
        save_name += ".tif"

    save_path = os.path.join(output_folder, save_name)

    # Skip if already exists (resume capability)
    if os.path.exists(save_path):
        return None

    try:
        # Open Input File
        with tiff.TiffFile(filepath) as input_tif:
            images = input_tif.asarray()
            clean_meta = get_clean_metadata(filename, save_name, input_tif)

        # Handle different dimensions
        if images.ndim == 2:
            # Already 2D, just copy it
            final_image = images
        elif images.ndim == 3:
            # 3D Stack -> Perform Best-Z projection
            original_height, original_width = images.shape[1:3]

            # 1. Split entire stack into tile stacks
            tiles = split_image_z(images, grid_size, grid_size)

            # 2. Find best Z for each tile stack
            best_focus_tiles = [get_best_tile_z(tile) for tile in tiles]

            # 3. Reconstruct the large image
            tile_h, tile_w = best_focus_tiles[0].shape
            big_image = np.zeros(
                (grid_size * tile_h, grid_size * tile_w),
                dtype=best_focus_tiles[0].dtype,
            )

            for idx, tile in enumerate(best_focus_tiles):
                row = idx // grid_size
                col = idx % grid_size
                big_image[
                    row * tile_h: (row + 1) * tile_h,
                    col * tile_w: (col + 1) * tile_w,
                ] = tile

            # Crop back to original size (remove padding)
            final_image = big_image[:original_height, :original_width]
        else:
            return f"Skipped {filename}: Unexpected dims {images.shape}"

        # Prepare Metadata for Output
        scale_x = clean_meta["Calibration_X_um"]
        res_tuple = (
            (1.0 / scale_x, 1.0 / scale_x)
            if (scale_x is not None and scale_x > 0)
            else None
        )

        # Write Output
        tiff.imwrite(
            save_path,
            final_image,
            photometric="minisblack",
            imagej=True,
            resolution=res_tuple,
            metadata={
                "unit": "um",
                "axes": "YX",
                "Info": json.dumps(clean_meta),
            },
        )
        print(f"[Step 3] Wrote Best-Z image: {os.path.basename(save_path)}")
        return None

    except Exception as e:
        return f"Error {filename}: {e}"


# ------------------------------------------------------------------
# MAIN PIPELINE FUNCTION: STEP 3
# ------------------------------------------------------------------

def run_step3_z_projection(
        root_dir: str,
        grid_size: int,
        target_chips,
        update_ui,
        is_processing,
        target_channels=None,
):
    """
    Core logic for Step 3: Best Z projection per tile, per timepoint.

    Parameters mirror IntegratedPipelineApp._thread_step3 but without GUI.

    Returns
    -------
    dict
        Summary: {"processed": int, "message": str}
    """
    print("--- Starting Step 3: Best Z Projection ---")

    # 1. Build Task List
    tasks = []
    print("Scanning for Original Images folders...")

    # Normalize channels parameter: None or empty list means "all channels"
    use_channels = target_channels if target_channels else None

    for chip_name in target_chips:
        chip_path = os.path.join(root_dir, chip_name)
        if not os.path.exists(chip_path):
            continue

        # If specific channels are requested, restrict search to those subfolders.
        search_roots = []
        if use_channels:
            for ch in use_channels:
                ch_path = os.path.join(chip_path, ch)
                if os.path.exists(ch_path):
                    search_roots.append(ch_path)
        else:
            search_roots.append(chip_path)

        # Recursive walk to find 'Original Images' folders deeper in the structure
        for base_root in search_roots:
            for root, dirs, files in os.walk(base_root):
                if os.path.basename(root) == "Original Images":
                    # Output goes to sibling folder 'Best Z'
                    parent_dir = os.path.dirname(root)
                    output_dir = os.path.join(parent_dir, "Best Z")

                    if not os.path.exists(output_dir):
                        os.makedirs(output_dir, exist_ok=True)

                    tif_files = [
                        f for f in files if f.lower().endswith((".tif", ".tiff"))
                    ]
                    for f in tif_files:
                        tasks.append((os.path.join(root, f), output_dir, grid_size))

    total_tasks = len(tasks)
    if total_tasks == 0:
        msg = "No files found to process."
        print(msg)
        if update_ui:
            update_ui(0, msg)
        return {"processed": 0, "message": msg}

    print(f"Found {total_tasks} Z-stacks to process.")
    if update_ui:
        update_ui(0, f"Processing {total_tasks} files...")

    # 2. Run Multiprocessing
    start_time = time.time()
    pool = Pool(processes=cpu_count())
    processed = 0

    try:
        # Use imap_unordered for better responsiveness (results come in as they finish)
        for i, result in enumerate(pool.imap_unordered(process_z_task, tasks)):
            if not is_processing():
                break

            elapsed_time = time.time() - start_time
            completed_items = i + 1
            processed = completed_items

            # Calculate ETA
            eta_str = "--:--"
            if completed_items > 0:
                rate = completed_items / elapsed_time
                remaining_items = total_tasks - completed_items
                eta_seconds = remaining_items / rate
                eta_str = format_seconds(eta_seconds)

            progress = (completed_items / total_tasks) * 100

            if result:
                print(f"Error: {result}")

            if i % 5 == 0 and update_ui:
                update_ui(
                    progress,
                    f"Z-Projecting {completed_items}/{total_tasks} (ETA: {eta_str})",
                )
        pool.close()
        pool.join()
    except Exception:
        pool.terminate()
        raise

    msg = f"Step 3 Complete. Processed {processed} images."
    print(msg)
    if update_ui:
        update_ui(100, "Step 3 Complete!")

    return {"processed": processed, "message": msg}


if __name__ == "__main__":
    # ------------------------------------------------------------------
    # Standalone runner for Step 3 (for IDE Run button)
    # Edit these values before running from PyCharm.
    # ------------------------------------------------------------------
    ROOT_DIR = r"Z:\path\to\experiment_root"
    GRID_SIZE = 100
    TARGET_CHIPS = ["C1", "C2"]  # folder names under ROOT_DIR
    TARGET_CHANNELS = None  # e.g. ["Ph", "Alexa"]; None means all channels


    def _cli_update_ui(progress, status):
        print(f"[{progress:5.1f}%] {status}")


    def _cli_is_processing():
        return True


    summary = run_step3_z_projection(
        root_dir=ROOT_DIR,
        grid_size=GRID_SIZE,
        target_chips=TARGET_CHIPS,
        update_ui=_cli_update_ui,
        is_processing=_cli_is_processing,
        target_channels=TARGET_CHANNELS,
    )
    print(summary["message"])