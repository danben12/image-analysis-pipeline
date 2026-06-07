"""
STEP 6: ILASTIK SEGMENTATION MODULE
===================================
This module is the sixth step: run Ilastik in headless mode to produce
segmentation TIFFs from HDF5 images using a pre-trained .ilp project. Maintained
for future students.

WHAT IT DOES: Scans each chip for channels with .ilp and Large_HDF5; pairs each
HDF5 with the project; runs Ilastik subprocess with --headless and
--export_source=Simple Segmentation; writes Segmentations/*.tiff. Environment
variables limit RAM/threads. See docs/STEP6_ilastik.md for full documentation.
"""

import os
import time
from multiprocessing import cpu_count

import glob

from shared_utils import format_seconds


# ------------------------------------------------------------------
# WORKER FUNCTION: ILASTIK SUBPROCESS
# ------------------------------------------------------------------

def run_ilastik_subprocess(args):
    """
    Launch ilastik in headless mode for a single HDF5 input.

    This function wraps the external system call to the Ilastik executable.
    It now streams Ilastik's stdout/stderr line-by-line so that the caller
    can see detailed progress in the GUI log (via the existing print-based
    mechanism wired up in main_gui.py).

    Args:
        args (tuple): (input_file, project_file, output_file, ilastik_exe, env_vars)

    Returns:
        None if successful, or error string if failed.
    """
    import subprocess

    input_file, project_file, output_file, ilastik_exe, env_vars = args
    try:
        # Construct the command line arguments for Ilastik
        # --headless: Run without GUI
        # --export_source: "Simple Segmentation" is the standard output for pixel classification
        command = [
            ilastik_exe,
            "--headless",
            "--project=" + project_file,
            "--export_source=Simple Segmentation",
            "--output_filename_format=" + output_file,
            input_file,
        ]

        # Windows-specific: Hide the command prompt window that would otherwise pop up
        startupinfo = None
        if os.name == "nt":
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW

        # Execute command and stream output so it flows into the GUI log
        process = subprocess.Popen(
            command,
            env=env_vars,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            startupinfo=startupinfo,
        )

        # Stream Ilastik output line-by-line
        prefix = f"[Ilastik:{os.path.basename(input_file)}]"
        for raw_line in process.stdout or []:
            line = raw_line.rstrip()
            if line:
                print(f"{prefix} {line}")

        return_code = process.wait()
        if return_code != 0:
            return f"Ilastik Failed (Exit Code {return_code})"
        return None
    except Exception as e:
        return f"Error: {str(e)}"


# ------------------------------------------------------------------
# MAIN PIPELINE FUNCTION: STEP 6
# ------------------------------------------------------------------

def run_step6_ilastik(
        root_dir: str,
        ilastik_exe: str,
        target_chips,
        batch_size: int,
        update_ui,
        is_processing,
):
    """
    Core logic for Step 6: Ilastik segmentation over HDF5 files.

    Parameters
    ----------
    root_dir : str
        Base experiment folder.
    ilastik_exe : str
        Full path to the ilastik.exe file.
    target_chips : list
        List of chip names to process.
    batch_size : int
        Number of parallel Ilastik instances to run (Careful: High RAM usage).
    update_ui : callable
        Function to update GUI progress.
    is_processing : callable
        Function to check cancellation status.

    Returns
    -------
    dict
        Summary of the run.
    """
    print("--- Starting Step 6: Ilastik Segmentation ---")

    # 1. Configure Environment Variables for Ilastik performance
    env = os.environ.copy()
    n_threads = cpu_count()
    # These settings help constrain Ilastik's resource hunger
    env["LAZYFLOW_THREADS"] = str(n_threads)
    env["LAZYFLOW_TOTAL_RAM_MB"] = "245760"  # 240 GB Cap
    env["LAZYFLOW_DISK_CACHE_SIZE"] = "102400"  # 100 GB Cache
    env["LAZYFLOW_BLOCK_SHAPE"] = "1,1,10000,10000,2"  # Block processing size

    if update_ui:
        update_ui(0, "Scanning all selected chips for HDF5 files...")

    # 2. Discovery & Task Pairing
    all_global_tasks = []
    for chip_folder_name in target_chips:
        if not is_processing():
            break

        chip_folder = os.path.join(root_dir, chip_folder_name)
        if not os.path.exists(chip_folder):
            continue

        print(f"Scanning Chip {chip_folder_name} for channels with .ilp projects...")
        found_channel_task = False

        # Iterate over Channels
        for item in os.listdir(chip_folder):
            channel_path = os.path.join(chip_folder, item)
            if not os.path.isdir(channel_path):
                continue

            # SEARCH 1: Find .ilp Project File in this Channel
            ilp_files = glob.glob(os.path.join(channel_path, "*.ilp"))
            if not ilp_files:
                # Recursive fallback
                ilp_files = glob.glob(
                    os.path.join(channel_path, "**", "*.ilp"), recursive=True
                )
            if not ilp_files:
                # No project found for this channel, skip it.
                continue

            project_file = ilp_files[0]
            print(f"  Found project for channel '{item}': {os.path.basename(project_file)}")

            # SEARCH 2: Find HDF5 Input Files in this Channel
            # We look for "Large_HDF5" specifically
            hdf5_pattern = os.path.join(channel_path, "**", "Large_HDF5", "*.h5")
            input_files = glob.glob(hdf5_pattern, recursive=True)

            if not input_files:
                print(
                    f"  Warning: Project found in '{item}' but no Large_HDF5 files found."
                )
                continue

            found_channel_task = True

            # Create Output Folder
            for f in input_files:
                try:
                    # Path logic to find root of channel from HDF5 file location
                    large_hdf5_dir = os.path.dirname(f)
                    hdf5_root = os.path.dirname(large_hdf5_dir)
                    channel_root = os.path.dirname(hdf5_root)

                    seg_folder = os.path.join(channel_root, "Segmentations")
                    os.makedirs(seg_folder, exist_ok=True)

                    base_name = os.path.splitext(os.path.basename(f))[0]
                    # Output filename convention
                    out_fmt = os.path.join(
                        seg_folder, f"{base_name}_Simple Segmentation.tiff"
                    )

                    all_global_tasks.append((f, project_file, out_fmt, ilastik_exe, env))
                except Exception as e:
                    print(f"Error preparing task for {f}: {e}")

        if not found_channel_task:
            print(f"No valid Channel/Project pairs found in {chip_folder_name}")

    total_tasks = len(all_global_tasks)
    if total_tasks == 0:
        if update_ui:
            update_ui(0, "No files found to process.")
        print("No HDF5 files or ILP projects found in selected chips.")
        return {"segmented": 0, "message": "No tasks found"}

    print(f"Found {total_tasks} segmentation tasks.")
    if update_ui:
        update_ui(0, f"Found {total_tasks} total images. Starting Segmentation...")

    # 3. Execution (sequential with streamed Ilastik logs)
    # Note: We run tasks sequentially here so that Ilastik's stdout/stderr
    # can be streamed directly into the main process and captured by the
    # GUI's existing print-based logging mechanism.
    start_time = time.time()
    segmented = 0

    for idx, task_args in enumerate(all_global_tasks, start=1):
        if not is_processing():
            print("Cancellation requested – stopping remaining Ilastik tasks.")
            break

        input_path = task_args[0]
        print(
            f"Launching Ilastik ({idx}/{total_tasks}) on "
            f"{os.path.basename(input_path)}..."
        )

        result = run_ilastik_subprocess(task_args)

        elapsed_time = time.time() - start_time
        segmented = idx

        # ETA Calculation
        eta_str = "--:--"
        if idx > 0 and elapsed_time > 0:
            rate = idx / elapsed_time
            remaining_items = total_tasks - idx
            eta_seconds = remaining_items / max(rate, 1e-6)
            eta_str = format_seconds(eta_seconds)

        progress = (idx / total_tasks) * 100

        if result:
            print(f"Ilastik Error: {result}")
            if update_ui:
                update_ui(progress, f"Error occurred (ETA: {eta_str})")
        else:
            msg = f"Segmented {idx}/{total_tasks} (ETA: {eta_str})"
            if update_ui:
                update_ui(progress, msg)
            print(msg)

    if update_ui:
        update_ui(100, "Step 6 Complete!")
    print("--- Step 6 Finished Successfully ---")

    return {"segmented": segmented, "message": "Step 6 Complete"}


if __name__ == "__main__":
    # ------------------------------------------------------------------
    # Standalone runner for Step 6 (for IDE Run button)
    # Edit these values before running from PyCharm.
    # ------------------------------------------------------------------
    ROOT_DIR = r"Z:\path\to\experiment_root"
    ILASTIK_EXE = r"C:\Path\To\ilastik.exe"
    TARGET_CHIPS = ["C1", "C2"]
    BATCH_SIZE = 3


    def _cli_update_ui(progress, status):
        print(f"[{progress:5.1f}%] {status}")


    def _cli_is_processing():
        return True


    summary = run_step6_ilastik(
        root_dir=ROOT_DIR,
        ilastik_exe=ILASTIK_EXE,
        target_chips=TARGET_CHIPS,
        batch_size=BATCH_SIZE,
        update_ui=_cli_update_ui,
        is_processing=_cli_is_processing,
    )
    print(summary["message"])