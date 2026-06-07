"""
STEP 8: FIJI DROPLETS SEGMENTATION MODULE
=========================================
This module is the eighth step: launch Fiji with a user-defined .ijm macro for
droplet segmentation. It does not run analysis itself; it starts Fiji and
returns immediately (non-blocking). Maintained for future students.

WHAT IT DOES: Builds [fiji_exe_path, "--run", macro_path] and calls
subprocess.Popen. The macro typically saves droplet ROI ZIPs (e.g. in folder
zip) for Step 9 and Step 12. See docs/STEP8_fiji_drops.md.
"""

import os
import subprocess


# ------------------------------------------------------------------
# MAIN PIPELINE FUNCTION: STEP 8
# ------------------------------------------------------------------

def run_step8_fiji_drops(fiji_exe_path: str, macro_path: str, update_ui, is_processing):
    """
    Core logic for Step 8: Launch Fiji for droplets segmentation macro.

    Similar to Step 7, this uses `subprocess.Popen` for a non-blocking launch.
    The pipeline does not wait for this step to finish, as it often involves
    GUI interaction within Fiji.

    Args:
        fiji_exe_path (str): Full path to ImageJ-win64.exe (or similar).
        macro_path (str): Full path to the droplet segmentation .ijm macro.
        update_ui (callable): Function to update GUI progress.
        is_processing (callable): Unused (instantaneous launch), kept for consistency.

    Returns:
        dict: Status message indicating launch success.
    """
    print("--- Starting Step 8: Droplets Segmentation (Fiji) ---")
    print(f"Launching: {fiji_exe_path}")
    print(f"With Macro: {macro_path}")

    # Construct command: Fiji.exe --run "Path/To/Droplets_Macro.ijm"
    # The '--run' flag ensures the macro starts immediately upon opening.
    cmd = [fiji_exe_path, "--run", macro_path]

    try:
        # Non-blocking launch: Spawns the process and moves on.
        # This prevents the Python GUI from freezing while Fiji is open.
        subprocess.Popen(cmd)
        msg = "Fiji (Droplets) launched successfully. Please check the Fiji window."
    except Exception as e:
        msg = f"Failed to launch Fiji: {e}"
        print(msg)
        raise

    print(msg)
    if update_ui:
        # Update UI immediately to 100% since the launch command is complete
        update_ui(100, msg)

    return {"message": msg}


if __name__ == "__main__":
    # ------------------------------------------------------------------
    # Standalone runner for Step 8 (for IDE Run button)
    # Edit these values before running from PyCharm.
    # ------------------------------------------------------------------
    FIJI_EXE = r"C:\Fiji.app\ImageJ-win64.exe"
    MACRO_PATH = r"C:\path\to\droplets_macro.ijm"

    def _cli_update_ui(progress, status):
        print(f"[{progress:5.1f}%] {status}")

    def _cli_is_processing():
        return True

    summary = run_step8_fiji_drops(
        fiji_exe_path=FIJI_EXE,
        macro_path=MACRO_PATH,
        update_ui=_cli_update_ui,
        is_processing=_cli_is_processing,
    )
    print(summary["message"])