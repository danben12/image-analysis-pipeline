"""
STEP 7: FIJI BACTERIAL VALIDATION MODULE
========================================
This module is the seventh step: launch Fiji with a user-defined .ijm macro for
bacterial validation/segmentation. It does not run analysis itself; it starts
Fiji and returns immediately (non-blocking). Maintained for future students.

WHAT IT DOES: Builds the command [fiji_exe_path, "--run", macro_path] and calls
subprocess.Popen so Fiji opens and runs the macro. Outputs (e.g. ROI ZIPs in
bacteria validation) are produced by the macro. See docs/STEP7_fiji_bact.md.
"""

import os
import subprocess


# ------------------------------------------------------------------
# MAIN PIPELINE FUNCTION: STEP 7
# ------------------------------------------------------------------

def run_step7_fiji_bact(fiji_exe_path: str, macro_path: str, update_ui, is_processing):
    """
    Core logic for Step 7: Launch Fiji for bacterial validation macro.

    This function uses `subprocess.Popen` instead of `run` or `call` because
    we want to launch the GUI and immediately return control to the Python pipeline,
    rather than freezing the Python UI until Fiji closes.

    Args:
        fiji_exe_path (str): Full path to ImageJ-win64.exe (or similar).
        macro_path (str): Full path to the .ijm macro file.
        update_ui (callable): Function to update GUI progress.
        is_processing (callable): Unused here (since operation is instantaneous),
                                  but kept for signature consistency.

    Returns:
        dict: Status message.
    """
    print("--- Starting Step 7: Fiji Macro ---")
    print(f"Launching: {fiji_exe_path}")
    print(f"With Macro: {macro_path}")

    # Construct command: Fiji.exe --run "Path/To/Macro.ijm"
    # The '--run' flag tells ImageJ to execute the macro immediately on startup.
    cmd = [fiji_exe_path, "--run", macro_path]

    try:
        # Non-blocking launch
        subprocess.Popen(cmd)
        msg = "Fiji launched successfully. Please check the Fiji window."
    except Exception as e:
        msg = f"Failed to launch Fiji: {e}"
        print(msg)
        raise

    print(msg)
    if update_ui:
        # Immediately set progress to 100% since our job (launching) is done
        update_ui(100, msg)

    # Return success message (Caller handles UI feedback)
    return {"message": msg}


if __name__ == "__main__":
    # ------------------------------------------------------------------
    # Standalone runner for Step 7 (for IDE Run button)
    # Edit these values before running from PyCharm.
    # ------------------------------------------------------------------
    FIJI_EXE = r"C:\Fiji.app\ImageJ-win64.exe"
    MACRO_PATH = r"C:\path\to\bacterial_macro.ijm"


    def _cli_update_ui(progress, status):
        print(f"[{progress:5.1f}%] {status}")


    def _cli_is_processing():
        return True


    summary = run_step7_fiji_bact(
        fiji_exe_path=FIJI_EXE,
        macro_path=MACRO_PATH,
        update_ui=_cli_update_ui,
        is_processing=_cli_is_processing,
    )
    print(summary["message"])