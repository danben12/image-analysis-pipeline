"""
STEP 5: HDF5 CONVERSION MODULE
==============================
This module is the fifth step: convert TIFF images to HDF5 in 5D layout
(Time, Z, Y, X, Channel) for Ilastik. Maintained for future students.

WHAT IT DOES: Finds TIFFs in target_folder per chip/channel; reshapes each to
5D (1,1,H,W,C); writes full image to HDF5/Large_HDF5 and center crop to
HDF5/Cropped_HDF5 (dataset name tzyxc_images, gzip). See docs/STEP5_hdf5.md
for full documentation.
"""

import os
import time
from multiprocessing import Pool, cpu_count

import glob

import h5py
import tifffile as tiff

from shared_utils import extract_chip_and_time, format_seconds


# ------------------------------------------------------------------
# WORKER FUNCTION: CONVERSION & CROPPING
# ------------------------------------------------------------------

def convert_to_hdf5_task(args):
    """
    Worker function for converting a single TIFF into two HDF5 datasets
    (large and cropped).

    Operations:
    1. Reads TIFF file.
    2. Reshapes data into 5D tensor (T, Z, Y, X, C) required by Ilastik.
    3. Saves full-size HDF5.
    4. Calculates center crop coordinates.
    5. Saves cropped HDF5.

    Args:
        args (tuple): (file_path, output_dir_large, output_dir_cropped, crop_size)

    Returns:
        None if successful, or error string if failed.
    """
    file_path, output_dir_large, output_dir_cropped, crop_size = args
    filename = os.path.basename(file_path)
    base_name = os.path.splitext(filename)[0]

    try:
        print(f"[Step 5] Converting '{filename}' to HDF5...")
        img = tiff.imread(file_path)

        # Normalize dimensions to (Height, Width, Channels)
        if img.ndim == 2:
            # Grayscale 2D
            height, width = img.shape
            channel_count = 1
            images_np = img.reshape(1, height, width, 1)
        elif img.ndim == 3:
            # RGB or Multi-channel 2D
            height, width, channel_count = img.shape
            images_np = img.reshape(1, height, width, channel_count)
        else:
            return f"Skipped {filename}: Unexpected dimensions {img.shape}"

        # Reshape to 5D standard: (Time, Z, Y, X, Channel) -> (1, 1, H, W, C)
        # This specific layout is often expected by Ilastik pixel classification.
        images_5d = images_np.reshape((1, 1, height, width, channel_count))

        # 1. Save Full (Large) HDF5
        out_path_large = os.path.join(output_dir_large, f"{base_name}.h5")
        with h5py.File(out_path_large, "w") as f:
            f.create_dataset(
                "tzyxc_images",
                data=images_5d,
                compression="gzip",
                compression_opts=1,
                dtype=img.dtype,
            )

        # 2. Calculate Center Crop
        center_y, center_x = height // 2, width // 2
        half_crop = crop_size // 2

        # Ensure bounds don't exceed image dimensions
        start_y = max(0, center_y - half_crop)
        start_x = max(0, center_x - half_crop)
        end_y = min(height, center_y + half_crop)
        end_x = min(width, center_x + half_crop)

        cropped = images_5d[:, :, start_y:end_y, start_x:end_x, :]

        # 3. Save Cropped HDF5
        out_path_cropped = os.path.join(output_dir_cropped, f"{base_name}.h5")
        with h5py.File(out_path_cropped, "w") as f:
            f.create_dataset(
                "tzyxc_images",
                data=cropped,
                compression="gzip",
                compression_opts=1,
                dtype=img.dtype,
            )

        print(f"[Step 5] Wrote Large and Cropped HDF5 for '{filename}'")
        return None
    except Exception as e:
        return f"Error converting {filename}: {e}"


# ------------------------------------------------------------------
# MAIN PIPELINE FUNCTION: STEP 5
# ------------------------------------------------------------------

def run_step5_hdf5(
        root_dir: str,
        target_folder_name: str,
        crop_size: int,
        target_chips,
        target_channels,
        update_ui,
        is_processing,
):
    """
    Core logic for Step 5: HDF5 conversion.

    Parameters
    ----------
    root_dir : str
        Base experiment folder.
    target_folder_name : str
        Name of the folder to look for inside Channel folders (e.g., "Best Z").
    crop_size : int
        Pixel dimension for the center crop (Square).
    target_chips : list
        List of chip names to process.
    target_channels : list
        List of channel names to process.
    update_ui : callable
        Function to update GUI progress.
    is_processing : callable
        Function to check cancellation status.

    Returns
    -------
    dict
        Summary of the run.
    """
    print("--- Starting Step 5: HDF5 Conversion ---")
    print(f"   Target Folder: {target_folder_name}")
    print(f"   Selected Channels: {target_channels}")

    files_to_process = []
    extensions = ["*.tif", "*.tiff"]

    # 1. File Discovery
    # Iterate through selected chips and channels to find the target folder
    for chip_folder_name in target_chips:
        for channel in target_channels:
            # Expected path: Root/Chip/Channel/TargetFolder (e.g., .../C1/Ph/Best Z)
            search_dir = os.path.join(
                root_dir, chip_folder_name, channel, target_folder_name
            )

            # Fallback: Recursive search if folder structure is slightly different
            if not os.path.exists(search_dir):
                channel_root = os.path.join(root_dir, chip_folder_name, channel)
                if os.path.exists(channel_root):
                    for r, d, f in os.walk(channel_root):
                        if os.path.basename(r) == target_folder_name:
                            search_dir = r
                            break

            # Gather all TIFFs in the found directory
            if os.path.exists(search_dir):
                for ext in extensions:
                    found = glob.glob(os.path.join(search_dir, ext))
                    files_to_process.extend(found)

    # Deduplicate and Sort
    files_to_process = list(set(files_to_process))
    # Sort by Chip/Time for consistent processing order
    files_to_process.sort(key=extract_chip_and_time)

    total_files = len(files_to_process)
    if total_files == 0:
        msg = "No matching TIFF files found in selected Chips/Channels."
        print(msg)
        return {"converted": 0, "message": msg}

    print(f"Found {total_files} TIFF files.")
    if update_ui:
        update_ui(0, f"Found {total_files} files. Starting HDF5 conversion...")

    # 2. Prepare Tasks
    tasks = []
    for file_path in files_to_process:
        # Determine output location relative to the file
        parent_dir = os.path.dirname(file_path)
        channel_dir = os.path.dirname(parent_dir)  # Go up one level to Channel folder

        # Output goes to Channel/HDF5/Large_HDF5 and .../Cropped_HDF5
        hdf5_base = os.path.join(channel_dir, "HDF5")
        out_large = os.path.join(hdf5_base, "Large_HDF5")
        out_crop = os.path.join(hdf5_base, "Cropped_HDF5")

        os.makedirs(out_large, exist_ok=True)
        os.makedirs(out_crop, exist_ok=True)

        tasks.append((file_path, out_large, out_crop, crop_size))

    # 3. Execution (Multiprocessing)
    start_time = time.time()
    # Limit to 4 processes to avoid huge memory spikes (HDF5 writing can be heavy)
    pool = Pool(processes=min(4, cpu_count()))

    converted = 0
    try:
        for i, result in enumerate(pool.imap(convert_to_hdf5_task, tasks)):
            if not is_processing():
                break

            progress = ((i + 1) / total_files) * 100
            filename = os.path.basename(tasks[i][0])

            elapsed_time = time.time() - start_time
            completed_items = i + 1

            # ETA Calculation
            eta_str = "--:--"
            if completed_items > 0:
                rate = completed_items / elapsed_time
                remaining_items = total_files - completed_items
                eta_seconds = remaining_items / rate
                eta_str = format_seconds(eta_seconds)

            if result:
                print(f"ERROR: {result}")
                if update_ui:
                    update_ui(progress, f"Error: {filename}")
            else:
                converted += 1
                msg = f"[Step 5] Converted {i + 1}/{total_files}: {filename} (ETA: {eta_str})"
                print(msg)
                if update_ui:
                    update_ui(progress, msg)

        pool.close()
        pool.join()
    except Exception:
        pool.terminate()
        raise

    if update_ui:
        update_ui(100, "Step 5 Complete!")
    print(f"--- Step 5 Finished Successfully ({converted}/{total_files}) ---")

    return {"converted": converted, "message": "Step 5 Complete"}


if __name__ == "__main__":
    # ------------------------------------------------------------------
    # Standalone runner for Step 5 (for IDE Run button)
    # Edit these values before running from PyCharm.
    # ------------------------------------------------------------------
    ROOT_DIR = r"Z:\path\to\experiment_root"
    TARGET_FOLDER_NAME = "Best Z"  # or "tilled image"
    CROP_SIZE = 7000
    TARGET_CHIPS = ["C1", "C2"]
    TARGET_CHANNELS = ["Ph", "Alexa"]  # example channel folder names


    def _cli_update_ui(progress, status):
        print(f"[{progress:5.1f}%] {status}")


    def _cli_is_processing():
        return True


    summary = run_step5_hdf5(
        root_dir=ROOT_DIR,
        target_folder_name=TARGET_FOLDER_NAME,
        crop_size=CROP_SIZE,
        target_chips=TARGET_CHIPS,
        target_channels=TARGET_CHANNELS,
        update_ui=_cli_update_ui,
        is_processing=_cli_is_processing,
    )
    print(summary["message"])