"""
STEP 1: ND2 SPLIT MODULE
========================
This module is the first step of the microscopy pipeline: convert Nikon ND2
acquisition files into individual TIFF frames and a summary CSV. It was written
for an M.Sc. project and is maintained for future students.

WHAT IT DOES (high level):
- Scans input_folder for all .nd2 files.
- For each ND2, reads its dimensions (Time, Position, Channel, Z, etc.) and uses
  the nd2 library (with Dask) to lazy-load one frame at a time.
- Writes each frame as a TIFF with ImageJ-compatible metadata (pixel size,
  spacing, acquisition time, stage X/Y) so Step 2 and ImageJ/Fiji can use it.
- Builds processed_summary.csv with one row per written TIFF (Original_File,
  Output_Filename, Real_Time, Stage_X_um, Stage_Y_um, Calibration_X_um, indices).

THREADING:
- ThreadPoolExecutor runs multiple write_worker tasks in parallel so disk I/O
  doesn’t block the main loop. max_workers may be capped (e.g. 4) to limit RAM.

ENTRY POINT: run_step1_split(...) — called from main_gui.py or run standalone
via the block at the bottom. See docs/STEP1_split.md for full documentation.
"""

import gc
import itertools
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import json

# Third-party imports for image handling
import nd2
import numpy as np
import pandas as pd
import tifffile as tiff


# ------------------------------------------------------------------
# HELPER: DATE PARSING
# ------------------------------------------------------------------
# Purpose: Handle variations in date string formats from different microscope software versions.

def get_start_time(date_str: str) -> datetime:
    """
    Parse the ND2 acquisition start time.

    Logic copied from the original monolithic script to preserve behavior.
    """
    try:
        return datetime.strptime(date_str, "%d/%m/%Y %H:%M:%S")
    except ValueError:
        try:
            return datetime.strptime(date_str, "%m/%d/%Y %H:%M:%S")
        except ValueError:
            return datetime.now()


# ------------------------------------------------------------------
# HELPER: DISK I/O
# ------------------------------------------------------------------
# Purpose: Handle file writing in a separate worker to avoid blocking the main processing loop.

def write_worker(out_path, image_vol, meta_row, scale_z):
    """
    Handles the disk write operation independently of the read operation.
    Auto-detects if image is 2D (YX) or 3D (ZYX).

    This is a direct copy of the original helper, kept here so that
    Step 1 can run without any GUI imports.
    """
    try:
        scale_x = meta_row["Calibration_X_um"]

        # Dynamic Axes Detection (unchanged)
        if image_vol.ndim == 2:
            axes_str = "YX"
        elif image_vol.ndim == 3:
            axes_str = "ZYX"
        else:
            # Fallback for unexpected shapes
            axes_str = "ZYX"

        # Write TIFF with ImageJ metadata tags for correct physical scaling
        tiff.imwrite(
            out_path,
            image_vol,
            photometric="minisblack",
            imagej=True,
            resolution=(1.0 / scale_x, 1.0 / scale_x),
            metadata={
                "spacing": scale_z,
                "unit": "um",
                "axes": axes_str,
                "Info": json.dumps(meta_row),
            },
        )
        return meta_row
    except Exception as e:
        return f"Error writing {os.path.basename(out_path)}: {e}"


# ------------------------------------------------------------------
# MAIN PIPELINE FUNCTION: STEP 1
# ------------------------------------------------------------------
# Purpose: Orchestrate the reading of ND2 files and distribution of writing tasks.

def run_step1_split(
        input_folder: str,
        output_folder: str,
        max_workers: int,
        overwrite: bool,
        update_ui,
        is_processing,
):
    """
    Core logic for Step 1: ND2 → TIFF splitting.

    Parameters
    ----------
    input_folder : str
        Folder containing ND2 files.
    output_folder : str
        Destination for flattened TIFF frames.
    max_workers : int
        Maximum number of worker threads to use.
    overwrite : bool
        Whether to overwrite existing TIFFs.
    update_ui : callable(progress: float, status: str)
        Callback for reporting progress (0–100) and status text.
    is_processing : callable() -> bool
        Callback returning a boolean flag used to support cancellation.

    Returns
    -------
    dict
        Summary: {"processed": int, "elapsed": float, "message": str}
    """

    # Ensure output directory exists
    if not os.path.exists(output_folder):
        os.makedirs(output_folder, exist_ok=True)

    print("--- Starting Step 1: Splitting Frames ---")

    # Identify all ND2 files in the input directory
    nd2_files = [
        os.path.join(input_folder, f)
        for f in os.listdir(input_folder)
        if f.lower().endswith(".nd2")
    ]

    # Handle case where no files are found
    if not nd2_files:
        print("No ND2 files found.")
        if update_ui:
            update_ui(0, "No ND2 files found.")
        return {"processed": 0, "elapsed": 0.0, "message": "No ND2 files found."}

    total_files = len(nd2_files)
    print(f"Found {total_files} ND2 files. Using {max_workers} threads.")
    if update_ui:
        update_ui(0, f"Processing {total_files} files...")

    csv_futures = []
    start_timer = time.time()

    # Use ThreadPoolExecutor to manage concurrency
    # We use threads (not processes) because the bottleneck is often I/O, and nd2/dask releases the GIL
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        for i, filepath in enumerate(nd2_files):
            # Check for cancellation signal from GUI
            if not is_processing():
                break

            filename = os.path.basename(filepath)
            print(f"[Step 1] Opening ND2 file {i + 1}/{total_files}: {filename}")
            if update_ui:
                update_ui((i / total_files) * 100, f"Reading {filename}...")

            try:
                # Open ND2 file context
                with nd2.ND2File(filepath) as f:
                    sizes = f.sizes
                    spatial_dims = ["Z", "Y", "X"]
                    # Identify loopable dimensions (e.g., Time 'T', Position 'P', Channel 'C')
                    loop_dims = [d for d in sizes.keys() if d not in spatial_dims]

                    # Extract global metadata (start time, voxel size)
                    start_time_meta = get_start_time(f.text_info.get("date", ""))
                    try:
                        v = f.voxel_size()
                        voxel_scale = (v.x, v.y, v.z)
                    except Exception:
                        voxel_scale = (1.0, 1.0, 1.0)

                    # Lazy loading: Create Dask array representation without reading full data into RAM
                    dask_data = f.to_dask()
                    loop_ranges = [range(sizes[d]) for d in loop_dims]

                    # Iterate over every combination of non-spatial dimensions
                    for combination in itertools.product(*loop_ranges):
                        if not is_processing():
                            break

                        # Map current combination indices back to dimension names (e.g., {'T': 0, 'C': 1})
                        coords = {dim: val for dim, val in zip(loop_dims, combination)}

                        # Prepare slicer for Dask array
                        slicer = [coords.get(dim, slice(None)) for dim in sizes.keys()]

                        try:
                            # Actually read the specific frame data from disk into memory
                            image_vol = dask_data[tuple(slicer)].compute()
                        except Exception as e:
                            print(f"Read Error {filename} {coords}: {e}")
                            continue

                        # Extract indices for metadata lookup
                        t_idx = coords.get("T", 0)
                        p_idx = coords.get("P", 0)
                        c_idx = coords.get("C", 0)

                        # Default metadata values
                        chan_name = f"Ch{c_idx}"
                        x_um, y_um, z_start_um = (0.0, 0.0, 0.0)
                        final_time_str = "Unknown"

                        # Compute linear index to access frame-specific metadata
                        stride = 1
                        linear_idx = 0
                        if "Z" in sizes:
                            stride *= sizes["Z"]
                        if "P" in sizes:
                            linear_idx += p_idx * stride
                            stride *= sizes["P"]
                        if "T" in sizes:
                            linear_idx += t_idx * stride

                        # Attempt to retrieve frame-specific metadata (Stage position, exact time)
                        try:
                            frame_meta = f.frame_metadata(linear_idx)
                            if c_idx < len(frame_meta.channels):
                                c_meta = frame_meta.channels[c_idx]
                                raw_name = c_meta.channel.name if c_meta.channel else f"Ch{c_idx}"
                                chan_name = "Alexa" if "647" in raw_name else raw_name
                                if c_meta.position and c_meta.position.stagePositionUm:
                                    x_um, y_um, z_start_um = c_meta.position.stagePositionUm[:3]
                                t_meta = getattr(c_meta, "time", None)
                                rel_ms = getattr(
                                    t_meta,
                                    "relativeTimeMs",
                                    getattr(t_meta, "relativeTime", None),
                                )
                                if rel_ms is not None:
                                    curr_time = start_time_meta + timedelta(
                                        milliseconds=rel_ms
                                    )
                                    final_time_str = curr_time.strftime(
                                        "%d/%m/%Y %H:%M:%S.%f"
                                    )[:-3]
                        except Exception:
                            pass

                        # Construct output filename
                        original_name = os.path.splitext(filename)[0]
                        safe_chan_name = "".join(
                            [c for c in chan_name if c.isalnum() or c in (" ", "_")]
                        ).strip()

                        filename_parts = [original_name]

                        # Ensure 'C' is included in the naming sequence to maintain consistent order
                        # (e.g., C comes before P and T alphabetically: Name_Channel_Pos_Time)
                        naming_dims = set(coords.keys())
                        naming_dims.add("C")

                        for dim in sorted(naming_dims):
                            if dim == "C":
                                filename_parts.append(safe_chan_name)
                            elif dim in coords:
                                val = coords[dim]
                                part = (
                                    f"Pos{val:03d}"
                                    if dim == "P"
                                    else (
                                        f"Time{val:04d}"
                                        if dim == "T"
                                        else f"{dim}{val:03d}"
                                    )
                                )
                                filename_parts.append(part)

                        output_filename = "_".join(filename_parts) + ".tif"
                        out_path = os.path.join(output_folder, output_filename)

                        # Skip if file exists and overwrite is disabled
                        if os.path.exists(out_path) and not overwrite:
                            del image_vol
                            continue

                        # Prepare metadata row for summary CSV
                        meta_row = {
                            "Original_File": original_name,
                            "Output_Filename": output_filename,
                            "Real_Time": final_time_str,
                            "Stage_X_um": x_um,
                            "Stage_Y_um": y_um,
                            "Stage_Z_Start_um": z_start_um,
                            "Calibration_X_um": voxel_scale[0],
                        }
                        for dim, val in coords.items():
                            meta_row[f"Index_{dim}"] = val

                        # Low-level log so the GUI shows exactly which frame
                        # is being scheduled for writing.
                        print(
                            f"[Step 1] Scheduling write for {output_filename} "
                            f"(T={t_idx}, P={p_idx}, C={c_idx})"
                        )

                        # Submit write task to the thread pool
                        future = executor.submit(
                            write_worker, out_path, image_vol, meta_row, voxel_scale[2]
                        )
                        csv_futures.append(future)

                        # Force cleanup to manage memory usage
                        del image_vol

            except Exception as e:
                print(f"Error processing file {filename}: {e}")

            # Explicit garbage collection between files to prevent memory creep
            gc.collect()

    print("Finalizing writes and generating summary CSV...")

    # Collect results from all write futures
    final_meta_data = []
    for future in csv_futures:
        res = future.result()
        if isinstance(res, dict):
            final_meta_data.append(res)
        else:
            print(f"Write Error: {res}")

    elapsed = time.time() - start_timer

    # Handle case where nothing was processed
    if not final_meta_data:
        msg = "No images processed."
        if update_ui:
            update_ui(0, msg)
        return {"processed": 0, "elapsed": elapsed, "message": msg}

    # Generate and save summary CSV
    csv_path = os.path.join(output_folder, "processed_summary.csv")
    df = pd.DataFrame(final_meta_data)

    base_cols = [
        "Original_File",
        "Output_Filename",
        "Real_Time",
        "Stage_X_um",
        "Stage_Y_um",
        "Stage_Z_Start_um",
    ]
    dynamic_cols = sorted([c for c in df.columns if c.startswith("Index_")])
    final_cols = base_cols + dynamic_cols + ["Calibration_X_um"]

    for c in final_cols:
        if c not in df.columns:
            df[c] = None

    df[final_cols].to_csv(csv_path, index=False)

    msg = f"Step 1 Done. Processed {len(final_meta_data)} images in {elapsed:.2f}s."
    print(msg)
    if update_ui:
        update_ui(100, msg)

    return {"processed": len(final_meta_data), "elapsed": elapsed, "message": msg}


if __name__ == "__main__":
    # ------------------------------------------------------------------
    # Standalone runner for Step 1 (for IDE Run button)
    # Edit these paths/values before running from PyCharm.
    # ------------------------------------------------------------------
    INPUT_FOLDER = r"Z:\path\to\nd2_folder"
    OUTPUT_FOLDER = r"Z:\path\to\output_tiff_folder"
    MAX_WORKERS = 2
    OVERWRITE = False


    def _cli_update_ui(progress, status):
        print(f"[{progress:5.1f}%] {status}")


    def _cli_is_processing():
        return True  # no cancellation in standalone mode


    result = run_step1_split(
        input_folder=INPUT_FOLDER,
        output_folder=OUTPUT_FOLDER,
        max_workers=MAX_WORKERS,
        overwrite=OVERWRITE,
        update_ui=_cli_update_ui,
        is_processing=_cli_is_processing,
    )
    print(result["message"])