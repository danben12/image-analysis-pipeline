"""
MICROSCOPY PIPELINE MANAGER - Main GUI Application
=================================================
This is the central hub for an 12-step microscopy image analysis pipeline.
The GUI orchestrates execution of each step, manages user inputs, and captures
real-time output for feedback. Each step is implemented in a separate module (step1_split.py, etc.)
and called from background threads to keep the UI responsive.

Architecture:
- TextRedirector: Captures stdout/stderr from background threads and displays in the log widget
- IntegratedPipelineApp: Main Tkinter GUI class containing 12 tabs (one per step)
- Each tab collects user parameters, spawns a thread to run the step function, and updates UI
"""

import os
import sys
import threading
import multiprocessing
from multiprocessing import freeze_support

import tkinter as tk
from tkinter import filedialog, ttk, messagebox

# Import the actual computation modules for each pipeline step
from step0_config import generate_config_file
from step1_split import run_step1_split
from step2_distribute import run_step2_distribute, revert_step2_distribute
from step3_z_projection import run_step3_z_projection
from step4_tiling import run_step4_tiling
from step5_hdf5 import run_step5_hdf5
from step6_ilastik import run_step6_ilastik
from step7_fiji_bact import run_step7_fiji_bact
from step8_fiji_drops import run_step8_fiji_drops
from step9_quantify import run_step9_quantify
from step10_merge import run_step10_merge
from step11_focus_lowess import run_step11_focus_lowess
from step12_intensity import run_step12_intensity
from shared_utils import scan_channels

try:
    from PIL import Image, ImageTk
    # Disable Pillow's decompression bomb limit for large scientific images.
    # These images are trusted and very large by design.
    Image.MAX_IMAGE_PIXELS = None
except ImportError:
    Image = None
    ImageTk = None


class TextRedirector:
    """
    Redirects stdout/stderr to a Tkinter Text widget.
    Uses root.after() to ensure thread safety when writing from background threads.

    WHY THIS IS NEEDED:
    Background threads (spawned for heavy computation) cannot directly update GUI widgets.
    This class intercepts print() calls and schedules them on the main GUI thread via root.after().
    This keeps the log widget responsive without freezing the GUI.
    """

    def __init__(self, widget, tag="stdout"):
        # 'widget' is the Tkinter Text widget where output will appear
        self.widget = widget
        # 'tag' is a text style tag (e.g., "stdout" for normal output, "stderr" for errors)
        self.tag = tag

    def write(self, str_val):
        # When a background thread prints, this method is called.
        # Instead of updating the widget directly (which would crash), schedule it on the main thread
        if self.widget:
            self.widget.after(0, self._write_internal, str_val)

    def _write_internal(self, str_val):
        # This actually updates the Text widget, guaranteed to run on the main GUI thread
        try:
            self.widget.configure(state="normal")
            self.widget.insert("end", str_val, (self.tag,))
            self.widget.see("end")  # Auto-scroll to bottom so user sees latest output
            self.widget.configure(state="disabled")
        except Exception:
            pass

    def flush(self):
        # Required by file-like objects but not needed for Tkinter
        pass


class IntegratedPipelineApp:
    """
    Tkinter GUI shell for the 12-step microscopy pipeline.
    All heavy computation lives in the stepX_* modules; this class just
    gathers parameters, starts background threads, and updates the UI.
    """

    def __init__(self, root):
        # ===== WINDOW SETUP =====
        # Store reference to the root Tkinter window
        self.root = root
        self.root.title("Microscopy Pipeline Manager (12 Steps)")
        self.root.geometry("2600x1400")

        # ===== STATE MANAGEMENT =====
        # Multiprocessing pool (optional, initialized later if needed)
        self.pool = None
        # Flag to track if a process is currently running
        self.is_processing = False

        # Set up the window close handler to gracefully shut down any running processes
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)

        # ===== STYLE CONFIGURATION =====
        # Configure Tkinter style for larger checkboxes and radio buttons (easier to click)
        self.style = ttk.Style()
        try:
            self.style.configure("Big.TCheckbutton", indicatorsize=20)
            self.style.configure("Big.TRadiobutton", indicatorsize=20)
        except Exception:
            pass

        # ===== CREATE MAIN NOTEBOOK (TABBED INTERFACE) =====
        # Notebook is a container that holds multiple tabs, one for each pipeline step
        self.notebook = ttk.Notebook(root)
        self.notebook.pack(pady=5, padx=5, expand=True, fill="both")

        # Create tab frames (configuration + one for each pipeline step)
        self.tab_config = tk.Frame(self.notebook)  # Microscopy chip configuration
        self.tab1 = tk.Frame(self.notebook)
        self.tab2 = tk.Frame(self.notebook)
        self.tab3 = tk.Frame(self.notebook)
        self.tab4 = tk.Frame(self.notebook)
        self.tab5 = tk.Frame(self.notebook)
        self.tab6 = tk.Frame(self.notebook)
        self.tab7 = tk.Frame(self.notebook)  # Fiji for bacteria validation
        self.tab8 = tk.Frame(self.notebook)  # Fiji for droplets segmentation
        self.tab9 = tk.Frame(self.notebook)  # Quantification
        self.tab10 = tk.Frame(self.notebook)  # Merge & Concatenate
        self.tab11 = tk.Frame(self.notebook)  # Focus & LOWESS smoothing
        self.tab12 = tk.Frame(self.notebook)  # Intensity Analysis

        # Add tabs to the notebook with descriptive labels
        self.notebook.add(self.tab_config, text="Config: Chip Setup")
        self.notebook.add(self.tab1, text="Step 1: ND2 Split")
        self.notebook.add(self.tab2, text="Step 2: Distribute")
        self.notebook.add(self.tab3, text="Step 3: Z Selection")
        self.notebook.add(self.tab4, text="Step 4: Tiling")
        self.notebook.add(self.tab5, text="Step 5: HDF5")
        self.notebook.add(self.tab6, text="Step 6: Ilastik")
        self.notebook.add(self.tab7, text="Step 7: Bacterial Val")
        self.notebook.add(self.tab8, text="Step 8: Droplets Seg")
        self.notebook.add(self.tab9, text="Step 9: Count")
        self.notebook.add(self.tab10, text="Step 10: Merge")
        self.notebook.add(self.tab11, text="Step 11: LOWESS")
        self.notebook.add(self.tab12, text="Step 12: Intensity")

        # ===== INITIALIZE TAB LAYOUTS =====
        # Each setup_tabX_* method builds the UI controls for that step
        self.setup_tab_config()
        self.setup_tab1_splitter()
        self.setup_tab2_distribute()
        self.setup_tab3_best_z()
        self.setup_tab4_tiling()

        # Initialize storage dictionaries for chip selections (used in tabs 3,4,5,6,9,10)
        self.t3_chip_vars = {}
        self.t4_chip_vars = {}
        self.t5_chip_vars = {}
        self.t6_chip_vars = {}
        self.t9_chip_vars = {}
        self.t10_chip_vars = {}
        self.t12_chip_vars = {}

        self.setup_tab5_hdf5()
        self.setup_tab6_ilastik()
        self.setup_tab7_fiji()
        self.setup_tab8_droplets()
        self.setup_tab9_quantification()
        self.setup_tab10_merge()
        self.setup_tab11_focus_lowess()

        # New: Step 12 Intensity Analysis UI
        self.setup_tab12_intensity()

        # ===== LOG WIDGET (LIVE OUTPUT DISPLAY) =====
        # Create a frame at the bottom to hold the process log
        log_frame = tk.LabelFrame(root, text="Process Log (Live Output)", padx=5, pady=5)
        log_frame.pack(side=tk.BOTTOM, fill="both", expand=False, padx=10, pady=5)

        # Create a Text widget to display real-time output from background threads
        self.log_widget = tk.Text(
            log_frame,
            height=10,
            state="disabled",
            wrap="word",
            bg="#1e1e1e",  # Dark background (VS Code style)
            fg="#d4d4d4",  # Light gray text
            font=("Consolas", 9),
        )
        self.log_widget.pack(fill="both", expand=True, side="left")

        # Add a scrollbar to the log widget
        log_scrollbar = tk.Scrollbar(log_frame, command=self.log_widget.yview)
        log_scrollbar.pack(side="right", fill="y")
        self.log_widget["yscrollcommand"] = log_scrollbar.set

        # Configure text tags for styling stdout (normal) and stderr (error) output
        self.log_widget.tag_config("stdout", foreground="#d4d4d4")
        self.log_widget.tag_config("stderr", foreground="#ff6b6b")  # Red for errors

        # Redirect sys.stdout and sys.stderr to our Text widget
        sys.stdout = TextRedirector(self.log_widget, "stdout")
        sys.stderr = TextRedirector(self.log_widget, "stderr")

        # ===== STATUS BAR (PROGRESS & MESSAGE) =====
        # Create variables to track progress and status messages
        self.status_var = tk.StringVar(value="Ready")
        self.progress_var = tk.DoubleVar(value=0)

        # Create a frame at the bottom to hold progress bar and status text
        status_frame = tk.Frame(root, padx=10, pady=5, relief=tk.SUNKEN, bd=1)
        status_frame.pack(side=tk.BOTTOM, fill=tk.X)

        # Create a progress bar (horizontal bar that fills left to right)
        self.progress_bar = ttk.Progressbar(
            status_frame,
            orient="horizontal",
            mode="determinate",
            variable=self.progress_var,
        )
        self.progress_bar.pack(fill=tk.X)

        # Create a label for status messages (updated during processing)
        tk.Label(status_frame, textvariable=self.status_var, anchor="w").pack(fill=tk.X)

    # ------------------------------------------------------------------
    # GENERIC UTILITIES & HELPER METHODS
    # ------------------------------------------------------------------
    # These methods are used across multiple tabs for common tasks like
    # browsing directories, managing selections, and updating UI elements.

    def on_closing(self):
        """
        Handle window close event gracefully.
        If a process is running, ask user for confirmation.
        Then terminate all background processes and cleanup resources.
        """
        # Check if any processing is currently active
        if self.is_processing:
            # Ask user if they really want to quit (they might lose work)
            if not messagebox.askokcancel(
                "Quit",
                "A process is currently running!\nClosing now will forcefully terminate it.\nAre you sure?",
            ):
                return

        # Stop accepting new processing requests
        self.is_processing = False
        self.status_var.set("Terminating processes, please wait...")
        self.root.update()

        # Terminate any multiprocessing pool
        if self.pool is not None:
            try:
                self.pool.terminate()
                self.pool.join()
            except Exception as e:
                print(f"Error terminating pool: {e}")

        # Terminate any remaining child processes
        active = multiprocessing.active_children()
        for p in active:
            try:
                p.terminate()
                p.join(timeout=0.5)
            except Exception:
                pass

        # On Windows, try to forcefully kill ilastik if it's still running
        # (ilastik is a heavy application that may not shut down cleanly)
        if os.name == "nt":
            try:
                import subprocess as sp

                sp.call(
                    ["taskkill", "/F", "/IM", "ilastik.exe", "/T"],
                    stdout=sp.DEVNULL,
                    stderr=sp.DEVNULL,
                )
            except Exception:
                pass

        # Restore original stdout/stderr (undo the redirection to Tkinter)
        sys.stdout = sys.__stdout__
        sys.stderr = sys.__stderr__
        # Destroy the window (exit the application)
        self.root.destroy()

    def update_ui(self, progress, status):
        """
        Update the progress bar and status message.
        This is called periodically by background threads to show progress.

        Args:
            progress: Float from 0.0 to 100.0 representing completion percentage
            status: String message to display (e.g., "Processing image 42/100")
        """
        # Update the progress bar with the percentage
        self.progress_var.set(progress)
        # Update the status label with the message
        self.status_var.set(status)
        # Force the GUI to redraw immediately (don't wait for next event loop)
        self.root.update_idletasks()

    def cancel_processing(self):
        """
        Request cancellation of the currently running pipeline step
        without closing the main GUI window.
        """
        if not self.is_processing:
            return
        # Flip the shared flag; background workers check this via the
        # is_processing callback passed to each step module.
        self.is_processing = False
        # Give immediate visual feedback in the status bar
        try:
            self.update_ui(self.progress_var.get(), "Cancelling current step...")
        except Exception:
            # If UI update fails for any reason, just ignore and rely on workers stopping
            pass

    def browse(self, var):
        """
        Open a directory browser dialog.
        User selects a folder, and the path is stored in 'var'.
        Used for selecting input/output directories.
        """
        # Open the file browser dialog (filedialog.askdirectory returns a path string)
        path = filedialog.askdirectory()
        # If user selected a path (didn't cancel), store it in the provided StringVar
        if path:
            var.set(path)

    def browse_file(self, var):
        """
        Open a file browser dialog for executable files (.exe).
        Used for selecting paths to programs like Ilastik, Fiji, etc.
        """
        # Open file dialog filtered to .exe files
        f = filedialog.askopenfilename(
            filetypes=[("Executables", "*.exe"), ("All Files", "*.*")]
        )
        if f:
            var.set(f)

    def browse_macro_file(self, var):
        """
        Open a file browser dialog for Fiji macro files (.ijm).
        Used for selecting macro files to be executed by Fiji.
        """
        # Open file dialog filtered to .ijm (ImageJ macro) files
        f = filedialog.askopenfilename(
            filetypes=[("Fiji Macro", "*.ijm"), ("All Files", "*.*")]
        )
        if f:
            var.set(f)

    def browse_file_config(self, var):
        """
        Open a file browser dialog for configuration files (Excel/CSV).
        Configuration files define chip parameters, channel mappings, etc.
        """
        # Open file dialog filtered to common config file formats
        f = filedialog.askopenfilename(
            filetypes=[
                ("Excel/CSV", "*.xlsx;*.xls;*.csv"),
                ("All Files", "*.*"),
            ]
        )
        if f:
            var.set(f)

    def populate_chips(self, root_dir_var, container_frame, storage_dict):
        """
        Scan a directory for chip folders and populate checkboxes.
        This is called when user selects a root experiment folder.
        Each subdirectory (except system folders) becomes a selectable chip.

        Args:
            root_dir_var: StringVar containing the path to scan
            container_frame: Tkinter frame to populate with checkboxes
            storage_dict: Dictionary to store {chip_name: BooleanVar} pairs
        """
        # Get the path from the StringVar
        path = root_dir_var.get()
        # Validate that the path exists
        if not path or not os.path.exists(path):
            return

        # List all directories in the root folder
        found_chips = []
        try:
            for entry in os.listdir(path):
                full_path = os.path.join(path, entry)
                # Only consider actual directories (not files)
                if os.path.isdir(full_path):
                    # Skip hidden folders and Windows system folders
                    if entry.startswith(".") or entry in [
                        "$RECYCLE.BIN",
                        "System Volume Information",
                    ]:
                        continue
                    found_chips.append(entry)
        except Exception as e:
            print(f"Error scanning directory: {e}")
            return

        # Sort chips with natural/numeric sorting (Chip1, Chip2, ..., Chip10 instead of Chip1, Chip10, Chip2)
        def natural_keys(text):
            import re
            return [int(c) if c.isdigit() else c.lower() for c in re.split(r"(\d+)", text)]

        found_chips.sort(key=natural_keys)

        # Clear the container frame and storage dict (remove any previous selections)
        for widget in container_frame.winfo_children():
            widget.destroy()
        storage_dict.clear()

        # Create a "Select All" checkbox at the top
        all_var = tk.BooleanVar(value=True)

        def toggle_all():
            # When "Select All" is clicked, toggle all individual checkboxes
            state = all_var.get()
            for k in storage_dict:
                storage_dict[k].set(state)

        def check_individual(*_):
            # When an individual checkbox is clicked, update "Select All" checkbox
            # "Select All" should only be checked if ALL individual items are checked
            if all(storage_dict[k].get() for k in storage_dict):
                all_var.set(True)
            else:
                all_var.set(False)

        # Add "Select All" checkbox
        cb_all = ttk.Checkbutton(
            container_frame,
            text="Select All",
            variable=all_var,
            command=toggle_all,
            style="Big.TCheckbutton",
        )
        cb_all.pack(anchor="w", pady=(0, 5))
        ttk.Separator(container_frame, orient="horizontal").pack(fill="x", pady=2)

        # Create a grid frame to hold individual chip checkboxes
        grid_frame = tk.Frame(container_frame)
        grid_frame.pack(fill="both", expand=True)

        # Create a checkbox for each discovered chip
        for i, chip_name in enumerate(found_chips):
            var = tk.BooleanVar(value=True)
            storage_dict[chip_name] = var
            # Hook up the checkbox to update "Select All" status when clicked
            var.trace_add("write", check_individual)
            cb = ttk.Checkbutton(
                grid_frame,
                text=chip_name,
                variable=var,
                style="Big.TCheckbutton",
            )
            # Arrange checkboxes in a 4-column grid
            cb.grid(row=i // 4, column=i % 4, sticky="w", padx=10, pady=5)

    def populate_chips_ui_init(self, frame, storage):
        """
        Create checkboxes for fixed chip identifiers (C1 through C8).
        Unlike populate_chips(), this doesn't scan the filesystem.
        Used in tabs that don't need dynamic chip detection.

        Args:
            frame: Tkinter frame to populate with checkboxes
            storage: Dictionary to store {chip_id: BooleanVar} pairs
        """
        # Create a "Select All" checkbox at the top
        all_var = tk.BooleanVar(value=True)

        def toggle_all():
            state = all_var.get()
            for k in storage:
                storage[k].set(state)

        def check_individual(*_):
            if all(storage[k].get() for k in storage):
                all_var.set(True)
            else:
                all_var.set(False)

        # Add "Select All" checkbox
        ttk.Checkbutton(
            frame,
            text="Select All",
            variable=all_var,
            command=toggle_all,
            style="Big.TCheckbutton",
        ).pack(anchor="w", pady=(0, 5))
        ttk.Separator(frame, orient="horizontal").pack(fill="x", pady=2)

        # Create a grid frame
        grid_frame = tk.Frame(frame)
        grid_frame.pack(fill="both", expand=True)

        # Create checkboxes for C1 through C8
        for i in range(1, 9):
            c = f"C{i}"
            storage[c] = tk.BooleanVar(value=True)
            storage[c].trace_add("write", check_individual)
            ttk.Checkbutton(
                grid_frame,
                text=c,
                variable=storage[c],
                style="Big.TCheckbutton",
            ).grid(row=(i - 1) // 4, column=(i - 1) % 4, sticky="w", padx=10, pady=5)

    def get_selected_chips(self, storage_dict):
        """
        Extract list of chip names that are currently checked.

        Args:
            storage_dict: Dictionary of {chip_name: BooleanVar} pairs

        Returns:
            List of chip names that are selected (var.get() == True)
        """
        selected = []
        for name, var in storage_dict.items():
            if var.get():
                selected.append(name)
        return selected

    # ------------------------------------------------------------------
    # CONFIG TAB: Microscope chip configuration table (Step 0 helper)
    # ------------------------------------------------------------------

    def setup_tab_config(self):
        """
        Build the UI for microscope chip configuration.
        Provides an editable table for multiple rows of configuration data
        and a button to save the configuration via the step0_config backend.
        """
        frame = self.tab_config

        # Column identifiers (Treeview internal keys)
        self.config_columns = (
            "chip",
            "treatment",
            "positions_per_chip",
            "frames_per_position",
            "time_interval_min",
            "first_time_point",
        )

        # Human-friendly column labels matching the specification
        self.config_column_labels = {
            "chip": "chip",
            "treatment": "treatment",
            "positions_per_chip": "positions per chip",
            "frames_per_position": "frames per position",
            "time_interval_min": "time interval (min)",
            "first_time_point": "first time point",
        }

        # Parent frame for the spreadsheet-like grid
        table_frame = tk.Frame(frame, bd=1, relief="solid")
        table_frame.pack(fill="both", expand=True, padx=10, pady=10)

        # Grid frame with dark background so 1px gaps form visible grid lines
        self.config_grid = tk.Frame(table_frame, bg="gray")
        self.config_grid.pack(fill="both", expand=True)

        # Header row
        header_font = ("Segoe UI", 11, "bold")
        for col_index, col_key in enumerate(self.config_columns):
            header_text = self.config_column_labels[col_key].title()
            lbl = tk.Label(
                self.config_grid,
                text=header_text,
                bg="white",
                fg="black",
                font=header_font,
                padx=6,
                pady=6,
            )
            lbl.grid(row=0, column=col_index, padx=1, pady=1, sticky="nsew")
            self.config_grid.columnconfigure(col_index, weight=1)

        # Storage for Entry widgets: list of rows, each a list of entries
        self.config_entries = []

        # Controls below the table
        controls_frame = tk.Frame(frame)
        controls_frame.pack(fill="x", padx=10, pady=(0, 10))

        tk.Button(
            controls_frame,
            text="Save Configuration",
            command=self.save_config_clicked,
            bg="#d9ead3",
            width=18,
        ).pack(side="right")

        # Start with one empty row
        self.add_config_row()

    def add_config_row(self):
        """Append a new empty row to the configuration grid."""
        if not hasattr(self, "config_grid"):
            return

        row_index = len(self.config_entries)
        grid_row = row_index + 1  # row 0 is header
        row_widgets = []

        for col_index in range(len(self.config_columns)):
            entry = tk.Entry(self.config_grid, font=("Segoe UI", 11), width=18)
            entry.grid(row=grid_row, column=col_index, padx=1, pady=1, sticky="nsew")
            self._bind_config_entry(entry, row_index, col_index)
            row_widgets.append(entry)

        self.config_entries.append(row_widgets)

    def _bind_config_entry(self, entry, row_index, col_index):
        """Attach keyboard navigation and row-creation bindings to a cell."""

        def on_up(event, r=row_index, c=col_index):
            self._move_config_focus_up(r, c)
            return "break"

        def on_down(event, r=row_index, c=col_index):
            self._move_config_focus_down(r, c)
            return "break"

        def on_left(event, r=row_index, c=col_index):
            self._move_config_focus_left(r, c)
            return "break"

        def on_right(event, r=row_index, c=col_index):
            self._move_config_focus_right(r, c)
            return "break"

        def on_return(event, r=row_index, c=col_index):
            # Always create a new row and jump to its first cell
            self.add_config_row()
            new_row = len(self.config_entries) - 1
            if new_row >= 0 and self.config_entries[new_row]:
                self.config_entries[new_row][0].focus_set()
            return "break"

        entry.bind("<Up>", on_up)
        entry.bind("<Down>", on_down)
        entry.bind("<Left>", on_left)
        entry.bind("<Right>", on_right)
        entry.bind("<Return>", on_return)

    def _focus_config_cell(self, row_index, col_index):
        """Safely focus a cell if it exists."""
        if (
            0 <= row_index < len(self.config_entries)
            and 0 <= col_index < len(self.config_columns)
        ):
            widget = self.config_entries[row_index][col_index]
            if widget is not None:
                widget.focus_set()

    def _move_config_focus_up(self, row_index, col_index):
        if row_index <= 0:
            return
        self._focus_config_cell(row_index - 1, col_index)

    def _move_config_focus_down(self, row_index, col_index):
        if row_index + 1 >= len(self.config_entries):
            return
        self._focus_config_cell(row_index + 1, col_index)

    def _move_config_focus_left(self, row_index, col_index):
        if col_index > 0:
            self._focus_config_cell(row_index, col_index - 1)
        elif row_index > 0:
            # Wrap to last column of previous row
            self._focus_config_cell(row_index - 1, len(self.config_columns) - 1)

    def _move_config_focus_right(self, row_index, col_index):
        if col_index + 1 < len(self.config_columns):
            self._focus_config_cell(row_index, col_index + 1)
        elif row_index + 1 < len(self.config_entries):
            # Wrap to first column of next row
            self._focus_config_cell(row_index + 1, 0)

    def save_config_clicked(self):
        """
        Collect table data and delegate saving to the backend generate_config_file function.
        """
        if not hasattr(self, "config_entries"):
            return

        # Ask user where to save the configuration
        file_path = filedialog.asksaveasfilename(
            title="Save Configuration",
            defaultextension=".csv",
            filetypes=(
                ("CSV files", "*.csv"),
                ("Excel files", "*.xlsx"),
                ("All files", "*.*"),
            ),
        )
        if not file_path:
            return  # User cancelled

        # Collect rows from the grid, skipping fully empty rows
        rows = []
        for row_widgets in self.config_entries:
            values = [w.get() if w is not None else "" for w in row_widgets]
            if not any(str(v).strip() for v in values):
                continue  # Skip empty row

            row_dict = {}
            for idx, col_key in enumerate(self.config_columns):
                label = self.config_column_labels[col_key]
                value = values[idx] if idx < len(values) else ""
                row_dict[label] = value
            rows.append(row_dict)

        if not rows:
            messagebox.showerror(
                "No Data",
                "The configuration table is empty.\nPlease enter at least one row before saving.",
            )
            return

        try:
            # Delegate all saving logic to the dedicated backend function
            generate_config_file(rows, file_path)
        except Exception as exc:
            messagebox.showerror("Error Saving Configuration", str(exc))
            return

        messagebox.showinfo(
            "Configuration Saved",
            f"Configuration saved successfully to:\n{file_path}",
        )

    # ------------------------------------------------------------------
    # TAB 1: ND2 SPLIT - Convert microscopy ND2 files to individual TIFF images
    # ------------------------------------------------------------------
    # Purpose: Read Nikon ND2 microscopy files and extract each image slice as a separate TIFF file.
    # ND2 files contain multiple channels, z-depths, and time points; this step separates them.
    # Output: Flat folder of TIFF files (no subfolder structure).

    def setup_tab1_splitter(self):
        """
        Build the UI for Step 1: ND2 to TIFF conversion.
        User specifies source folder (containing ND2 files) and output folder (for TIFF files).
        """
        frame = self.tab1
        # Variables to store user inputs
        self.t1_input = tk.StringVar()  # Path to folder containing ND2 files
        self.t1_output = tk.StringVar()  # Path where TIFF files will be saved
        self.t1_threads = tk.StringVar(value="2")  # Number of parallel worker threads
        self.t1_overwrite = tk.BooleanVar(value=False)  # Whether to overwrite existing files

        # Create UI section for source and destination paths
        lf1 = tk.LabelFrame(frame, text="Source & Destination", padx=10, pady=5)
        lf1.pack(fill="x", padx=10, pady=5)
        tk.Label(lf1, text="ND2 Source Folder:").grid(row=0, column=0, sticky="e")
        tk.Entry(lf1, textvariable=self.t1_input, width=50).grid(
            row=0, column=1, sticky="ew", padx=5
        )
        tk.Button(
            lf1, text="Browse", command=lambda: self.browse(self.t1_input)
        ).grid(row=0, column=2)
        tk.Label(lf1, text="Output Folder:").grid(row=1, column=0, sticky="e")
        tk.Entry(lf1, textvariable=self.t1_output, width=50).grid(
            row=1, column=1, sticky="ew", padx=5
        )
        tk.Button(
            lf1, text="Browse", command=lambda: self.browse(self.t1_output)
        ).grid(row=1, column=2)

        # Create UI section for performance settings
        lf2 = tk.LabelFrame(frame, text="Performance & Settings", padx=10, pady=5)
        lf2.pack(fill="x", padx=10, pady=5)
        tk.Label(lf2, text="Worker Threads:").pack(side="left")
        tk.Spinbox(lf2, from_=1, to=16, textvariable=self.t1_threads, width=5).pack(
            side="left", padx=5
        )
        tk.Label(lf2, text="(Rec: 2 for HDD, 4+ for SSD)").pack(
            side="left", padx=(0, 20)
        )
        ttk.Checkbutton(
            lf2,
            text="Overwrite Existing Files",
            variable=self.t1_overwrite,
            style="Big.TCheckbutton",
        ).pack(side="left")

        # Create the RUN button
        self.btn_run1 = tk.Button(
            frame,
            text="RUN STEP 1: SPLIT ND2 TO TIFF",
            bg="#ffcccc",
            height=2,
            command=self.run_step1,
        )
        self.btn_run1.pack(fill="x", padx=20, pady=10)

        # Create the CANCEL button for Step 1
        self.btn_cancel1 = tk.Button(
            frame,
            text="CANCEL STEP 1",
            bg="#ffdddd",
            height=1,
            state="disabled",
            command=self.cancel_processing,
        )
        self.btn_cancel1.pack(fill="x", padx=20, pady=(0, 10))

        # Add informational label
        lbl_info = tk.Label(
            frame,
            text=(
                "Note: Files will be saved flat in the Output Folder.\n"
                "(No sub-folders created)"
            ),
            fg="gray",
        )
        lbl_info.pack(pady=5)

    def run_step1(self):
        """
        Validate inputs and spawn a background thread to execute Step 1.
        The thread calls the actual ND2 splitting logic in step1_split.py.
        """
        # Get user-specified paths
        src = self.t1_input.get()
        dst = self.t1_output.get()

        # Validate that source folder exists
        if not src or not os.path.exists(src):
            messagebox.showerror("Error", "Source folder does not exist.")
            return

        # Try to parse number of threads (default to 2 if invalid)
        try:
            threads = int(self.t1_threads.get())
        except Exception:
            threads = 2

        # Mark that we're now processing
        self.is_processing = True
        # Enable the cancel button for this step
        if hasattr(self, "btn_cancel1"):
            self.btn_cancel1.config(state="normal")
        # Spawn a background thread to do the heavy work
        # daemon=True means the thread will be killed if the main app closes
        threading.Thread(
            target=self._thread_step1, args=(src, dst, threads), daemon=True
        ).start()

    def _thread_step1(self, input_folder, output_folder, max_workers):
        """
        Background thread worker that actually executes Step 1.
        Disables the button, runs the process, and displays results.
        """
        # Disable the button to prevent multiple concurrent runs
        self.btn_run1.config(state="disabled")

        try:
            # Call the actual Step 1 function from step1_split.py
            # It returns a summary dict with results (processed count, error messages, etc.)
            summary = run_step1_split(
                input_folder=input_folder,
                output_folder=output_folder,
                max_workers=max_workers,
                overwrite=self.t1_overwrite.get(),
                update_ui=self.update_ui,  # Callback to update progress
                is_processing=lambda: self.is_processing,  # Callback to check if we should keep running
            )
            # Show results to user
            if summary["processed"] > 0:
                messagebox.showinfo("Success", summary["message"])
            else:
                messagebox.showwarning("Done", summary["message"])
        except Exception as e:
            # If something went wrong and we're still processing, show the error
            if self.is_processing:
                print(f"Error in Step 1: {e}")
                messagebox.showerror("Error", str(e))
        finally:
            # Always re-enable the button and mark processing as done
            self.is_processing = False
            self.btn_run1.config(state="normal")
            if hasattr(self, "btn_cancel1"):
                self.btn_cancel1.config(state="disabled")

    # ------------------------------------------------------------------
    # TAB 2: DISTRIBUTE - Organize TIFF files into chip-specific folders based on metadata
    # ------------------------------------------------------------------
    # Purpose: Read a config file to map TIFF files to chip+channel+well identifiers,
    # then create folder structure and move/copy files accordingly.
    # Includes a "Revert" feature to undo the last distribution run.

    def setup_tab2_distribute(self):
        """
        Build the UI for Step 2: File distribution and organization.
        User provides input folder of TIFFs and a config file (Excel/CSV) that maps filenames.
        """
        frame = self.tab2
        # Variables to store user inputs
        self.t2_input_folder = tk.StringVar()  # Folder containing flat TIFF files
        self.t2_config_file = tk.StringVar()  # Excel/CSV config file with mapping info
        self.t2_epsilon = tk.StringVar(value="6000")  # Cluster epsilon for spatial grouping
        self.t2_dry_run = tk.BooleanVar(value=False)  # If True, simulate only (don't move files)

        # Create UI section for input files
        lf1 = tk.LabelFrame(frame, text="Inputs", padx=10, pady=5)
        lf1.pack(fill="x", padx=10, pady=5)
        tk.Label(lf1, text="Input Folder (TIFFs):").grid(row=0, column=0, sticky="e")
        tk.Entry(lf1, textvariable=self.t2_input_folder, width=50).grid(
            row=0, column=1, sticky="ew", padx=5
        )
        tk.Button(
            lf1, text="Browse", command=lambda: self.browse(self.t2_input_folder)
        ).grid(row=0, column=2)
        tk.Label(lf1, text="Config File (.xlsx/.csv):").grid(
            row=1, column=0, sticky="e"
        )
        tk.Entry(lf1, textvariable=self.t2_config_file, width=50).grid(
            row=1, column=1, sticky="ew", padx=5
        )
        tk.Button(
            lf1,
            text="Browse",
            command=lambda: self.browse_file_config(self.t2_config_file),
        ).grid(row=1, column=2)

        # Create UI section for distribution settings
        lf2 = tk.LabelFrame(frame, text="Settings", padx=10, pady=5)
        lf2.pack(fill="x", padx=10, pady=5)
        tk.Label(lf2, text="Cluster Epsilon:").pack(side="left")
        tk.Entry(lf2, textvariable=self.t2_epsilon, width=10).pack(
            side="left", padx=5
        )
        ttk.Checkbutton(
            lf2,
            text="Dry Run (Simulate only)",
            variable=self.t2_dry_run,
            style="Big.TCheckbutton",
        ).pack(side="left", padx=20)

        # Create the RUN button
        self.btn_run2 = tk.Button(
            frame,
            text="RUN STEP 2: DISTRIBUTE & ORGANIZE",
            bg="#ccffcc",
            height=2,
            command=self.run_step2,
        )
        self.btn_run2.pack(fill="x", padx=20, pady=10)

        # Create the CANCEL button for Step 2
        self.btn_cancel2 = tk.Button(
            frame,
            text="CANCEL STEP 2",
            bg="#ffdddd",
            height=1,
            state="disabled",
            command=self.cancel_processing,
        )
        self.btn_cancel2.pack(fill="x", padx=20, pady=(0, 10))

        # Create the REVERT button to undo the last distribution
        self.btn_revert2 = tk.Button(
            frame, text="UNDO / REVERT LAST RUN", bg="#ff9999", command=self.revert_step2
        )
        self.btn_revert2.pack(fill="x", padx=20, pady=5)

    def run_step2(self):
        """
        Validate inputs and spawn a background thread to execute Step 2.
        """
        # Get user-specified paths
        folder = self.t2_input_folder.get()
        cfg = self.t2_config_file.get()

        # Validate paths exist
        if not folder or not os.path.exists(folder):
            messagebox.showerror("Error", "Invalid Input Folder")
            return
        if not cfg or not os.path.exists(cfg):
            messagebox.showerror("Error", "Invalid Config File")
            return

        # Parse epsilon value (default to 6000 if invalid)
        try:
            eps = float(self.t2_epsilon.get())
        except Exception:
            eps = 6000

        # Mark that we're processing and spawn background thread
        self.is_processing = True
        if hasattr(self, "btn_cancel2"):
            self.btn_cancel2.config(state="normal")
        threading.Thread(
            target=self._thread_step2, args=(folder, cfg, eps), daemon=True
        ).start()

    def _thread_step2(self, input_folder, config_path, eps):
        """
        Background thread worker that executes Step 2: file distribution.
        """
        # Disable the button to prevent concurrent runs
        self.btn_run2.config(state="disabled")
        try:
            # Call the actual Step 2 function from step2_distribute.py
            summary = run_step2_distribute(
                input_folder=input_folder,
                config_path=config_path,
                eps=eps,
                dry_run=self.t2_dry_run.get(),
                update_ui=self.update_ui,
                is_processing=lambda: self.is_processing,
            )
            # Show results
            messagebox.showinfo("Success", summary["message"])
        except Exception as e:
            if self.is_processing:
                print(f"Error in Step 2: {e}")
                import traceback
                traceback.print_exc()
                messagebox.showerror("Error", str(e))
        finally:
            self.is_processing = False
            self.btn_run2.config(state="normal")
            if hasattr(self, "btn_cancel2"):
                self.btn_cancel2.config(state="disabled")

    def revert_step2(self):
        """
        Handler for the Revert button.
        Asks user for confirmation, then spawns a background thread to undo Step 2.
        """
        # Get the input folder (needed to find the log of what was moved)
        folder = self.t2_input_folder.get()

        # Validate the path exists
        if not folder or not os.path.exists(folder):
            messagebox.showerror("Error", "Please select a valid Input Folder to revert.")
            return

        # Ask user for confirmation (reverting is irreversible)
        if not messagebox.askyesno(
            "Confirm Revert",
            "This will move files back to their original locations using the latest live-log. Continue?",
        ):
            return

        # Mark as processing and spawn background thread
        self.is_processing = True
        threading.Thread(target=self._thread_revert2, args=(folder,), daemon=True).start()

    def _thread_revert2(self, input_folder):
        """
        Background thread worker that reverts Step 2.
        """
        # Disable the button
        self.btn_revert2.config(state="disabled")
        try:
            # Call the revert function from step2_distribute.py
            summary = revert_step2_distribute(
                input_folder=input_folder,
                update_ui=self.update_ui,
                is_processing=lambda: self.is_processing,
            )
            # Show results
            messagebox.showinfo("Revert Complete", summary.get("message", "Revert finished."))
        except Exception as e:
            if self.is_processing:
                print(f"Error reverting Step 2: {e}")
                messagebox.showerror("Error", str(e))
        finally:
            self.is_processing = False
            self.btn_revert2.config(state="normal")

    # ------------------------------------------------------------------
    # TAB 3: Z SELECTION / Z PROJECTION - Select best z-depth from multi-slice images
    # ------------------------------------------------------------------
    # Purpose: For each image stack (multiple z-depths), compute metrics to find the
    # "best" z-plane and save it. Optionally split images into a grid for analysis.
    # Output: "Best Z" folder with single-plane projections of each image.

    def setup_tab3_best_z(self):
        """
        Build the UI for Step 3: Z selection and projection.
        User selects experiment root folder, grid size, and which chips to process.
        Automatically scans for chip folders when root is selected.
        """
        frame = self.tab3
        # Variables to store user inputs
        self.t3_root_dir = tk.StringVar()  # Root experiment folder
        self.t3_grid_size = tk.StringVar(value="100")  # Size of grid cells for analysis

        # Create UI section for root folder selection
        lf1 = tk.LabelFrame(frame, text="Experiment Root Folder", padx=10, pady=5)
        lf1.pack(fill="x", padx=10, pady=5)
        tk.Entry(lf1, textvariable=self.t3_root_dir).pack(
            side="left", fill="x", expand=True
        )

        def browse_and_scan_t3():
            # When user clicks Browse, open dialog then scan for chips and channels
            self.browse(self.t3_root_dir)
            self.populate_chips(self.t3_root_dir, self.t3_chip_frame, self.t3_chip_vars)
            self.scan_channels_t3()

        tk.Button(lf1, text="Browse", command=browse_and_scan_t3).pack(side="right")

        # Create UI section for settings
        lf2 = tk.LabelFrame(frame, text="Settings", padx=10, pady=5)
        lf2.pack(fill="x", padx=10, pady=5)
        tk.Label(lf2, text="Split Grid Size:").pack(side="left")
        tk.Entry(lf2, textvariable=self.t3_grid_size, width=5).pack(
            side="left", padx=5
        )

        # Create UI section for channel selection (mirrors Step 5)
        lf_channels = tk.LabelFrame(frame, text="Channel Selection", padx=10, pady=5)
        lf_channels.pack(fill="x", padx=10, pady=5)

        btn_scan = tk.Button(
            lf_channels,
            text="Refresh/Scan Channels",
            command=self.scan_channels_t3,
            bg="#f0f0f0",
        )
        btn_scan.pack(anchor="w", pady=(0, 5))

        self.t3_channel_frame = tk.Frame(lf_channels)
        self.t3_channel_frame.pack(fill="both", expand=True)
        self.t3_channel_vars = {}

        # Create UI section for chip selection (pre-populated with C1-C8)
        lf3 = tk.LabelFrame(frame, text="Chip Selection", padx=10, pady=5)
        lf3.pack(fill="both", expand=True, padx=10, pady=5)
        self.t3_chip_frame = tk.Frame(lf3, pady=5)
        self.t3_chip_frame.pack(fill="both", expand=True)
        self.t3_chip_vars = {}
        self.populate_chips_ui_init(self.t3_chip_frame, self.t3_chip_vars)

        # Create the RUN button
        self.btn_run3 = tk.Button(
            frame,
            text="RUN STEP 3: Z PROJECTION",
            bg="#ccffcc",
            height=2,
            command=self.run_step3,
        )
        self.btn_run3.pack(fill="x", padx=20, pady=20)

        # Create the CANCEL button for Step 3
        self.btn_cancel3 = tk.Button(
            frame,
            text="CANCEL STEP 3",
            bg="#ffdddd",
            height=1,
            state="disabled",
            command=self.cancel_processing,
        )
        self.btn_cancel3.pack(fill="x", padx=20, pady=(0, 10))

    def scan_channels_t3(self):
        """
        Scan the experiment folder to discover available channels for Step 3.
        Uses the shared scan_channels utility (same logic as Step 5).
        """
        root_dir = self.t3_root_dir.get()
        if not root_dir or not os.path.exists(root_dir):
            return

        found_channels = set(scan_channels(root_dir))

        # Clear and rebuild the channel selection frame
        for widget in self.t3_channel_frame.winfo_children():
            widget.destroy()
        self.t3_channel_vars.clear()

        if not found_channels:
            tk.Label(
                self.t3_channel_frame,
                text="No channels found. (Check folder structure)",
                fg="red",
            ).pack(anchor="w")
            return

        sorted_channels = sorted(list(found_channels))
        all_var = tk.BooleanVar(value=True)

        def toggle_all_channels():
            for v in self.t3_channel_vars.values():
                v.set(all_var.get())

        # "Select All" checkbox
        cb_all = ttk.Checkbutton(
            self.t3_channel_frame,
            text="Select All",
            variable=all_var,
            command=toggle_all_channels,
            style="Big.TCheckbutton",
        )
        cb_all.grid(row=0, column=0, sticky="w", padx=5, pady=2)

        # A checkbox per channel
        for i, channel in enumerate(sorted_channels):
            var = tk.BooleanVar(value=True)
            self.t3_channel_vars[channel] = var
            ttk.Checkbutton(
                self.t3_channel_frame,
                text=channel,
                variable=var,
                style="Big.TCheckbutton",
            ).grid(row=(i // 6) + 1, column=i % 6, sticky="w", padx=5)

    def run_step3(self):
        """
        Validate inputs and spawn a background thread to execute Step 3.
        """
        # Validate that root directory is set
        if not self.t3_root_dir.get():
            messagebox.showwarning("Missing Path", "Please select Experiment Root.")
            return

        # Parse grid size (must be a positive number)
        try:
            grid_n = int(self.t3_grid_size.get())
            if grid_n < 1:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid Input", "Grid Size must be a number.")
            return

        # Get list of selected chips
        target_chips = self.get_selected_chips(self.t3_chip_vars)
        if not target_chips:
            messagebox.showwarning("No Chips", "Please select at least one chip.")
            return

        # Get selected channels (if none checked, warn user)
        target_channels = [
            ch for ch, var in getattr(self, "t3_channel_vars", {}).items() if var.get()
        ]
        if not target_channels:
            messagebox.showwarning(
                "No Channels", "Please select at least one channel (or rescan)."
            )
            return

        # Mark as processing and spawn background thread
        self.is_processing = True
        if hasattr(self, "btn_cancel3"):
            self.btn_cancel3.config(state="normal")
        threading.Thread(
            target=self._thread_step3,
            args=(self.t3_root_dir.get(), grid_n, target_chips, target_channels),
            daemon=True,
        ).start()

    def _thread_step3(self, root_dir, grid_size, target_chips, target_channels):
        """
        Background thread worker that executes Step 3: z-projection.
        """
        # Disable the button
        self.btn_run3.config(state="disabled")
        try:
            # Call the actual Step 3 function from step3_z_projection.py
            summary = run_step3_z_projection(
                root_dir=root_dir,
                grid_size=grid_size,
                target_chips=target_chips,
                update_ui=self.update_ui,
                is_processing=lambda: self.is_processing,
                target_channels=target_channels,
            )
            # Show results
            if summary["processed"] > 0:
                messagebox.showinfo(
                    "Success", f"Processed {summary['processed']} images."
                )
            else:
                messagebox.showwarning("Done", summary["message"])
        except Exception as e:
            if self.is_processing:
                print(f"Error in Step 3: {e}")
                messagebox.showerror("Error", str(e))
        finally:
            self.is_processing = False
            self.btn_run3.config(state="normal")
            if hasattr(self, "btn_cancel3"):
                self.btn_cancel3.config(state="disabled")

    # ------------------------------------------------------------------
    # TAB 4: TILING & STITCHING - Stitch overlapping tiles into larger images
    # ------------------------------------------------------------------
    # Purpose: Read individual tiled images (from microscope multi-position scans),
    # detect overlaps, and stitch them together into a single large composite image.
    # Output: Large stitched image(s) per chip/channel.

    def setup_tab4_tiling(self):
        """
        Build the UI for Step 4: Tiling and stitching.
        User selects source folder with tiles, config file, and stitching parameters.
        """
        frame = self.tab4
        # Variables to store user inputs
        self.t4_root_dir = tk.StringVar()  # Root experiment folder
        self.t4_config_file = tk.StringVar()  # Config file for tile metadata
        self.t4_target_name = tk.StringVar(value="Best Z")  # Which folder to stitch (e.g., "Best Z")
        self.t4_output_name = tk.StringVar(value="tilled image")  # Name for output folder
        self.t4_threshold = tk.DoubleVar(value=1500.0)  # Threshold distance for clustering tiles

        # Create UI section for inputs
        lf1 = tk.LabelFrame(frame, text="Inputs", padx=10, pady=5)
        lf1.pack(fill="x", padx=10, pady=5)
        tk.Label(lf1, text="Exp Root:").grid(row=0, column=0, sticky="e")
        tk.Entry(lf1, textvariable=self.t4_root_dir, width=50).grid(
            row=0, column=1, sticky="ew", padx=5
        )

        def browse_and_scan_t4():
            # When user clicks Browse, open dialog then scan for chips
            self.browse(self.t4_root_dir)
            self.populate_chips(self.t4_root_dir, self.t4_chip_frame, self.t4_chip_vars)

        tk.Button(lf1, text="Browse", command=browse_and_scan_t4).grid(row=0, column=2)
        tk.Label(lf1, text="Config File:").grid(row=1, column=0, sticky="e")
        tk.Entry(lf1, textvariable=self.t4_config_file, width=50).grid(
            row=1, column=1, sticky="ew", padx=5
        )
        tk.Button(
            lf1,
            text="Browse",
            command=lambda: self.browse_file_config(self.t4_config_file),
        ).grid(row=1, column=2)

        # Create UI section for stitching settings
        lf2 = tk.LabelFrame(frame, text="Settings", padx=10, pady=5)
        lf2.pack(fill="x", padx=10, pady=5)
        tk.Label(lf2, text="Input Folder Name:").grid(row=0, column=0, sticky="e")
        tk.Entry(lf2, textvariable=self.t4_target_name).grid(
            row=0, column=1, padx=5, sticky="w"
        )
        tk.Label(lf2, text="Output Folder Name:").grid(row=0, column=2, sticky="e")
        tk.Entry(lf2, textvariable=self.t4_output_name).grid(
            row=0, column=3, padx=5, sticky="w"
        )
        tk.Label(lf2, text="Cluster Dist (um):").grid(row=1, column=0, sticky="e")
        tk.Entry(lf2, textvariable=self.t4_threshold, width=10).grid(
            row=1, column=1, padx=5, sticky="w"
        )

        # Create UI section for chip selection
        lf3 = tk.LabelFrame(frame, text="Chip Selection", padx=10, pady=5)
        lf3.pack(fill="both", expand=True, padx=10, pady=5)
        self.t4_chip_frame = tk.Frame(lf3, pady=5)
        self.t4_chip_frame.pack(fill="both", expand=True)
        self.t4_chip_vars = {}
        self.populate_chips_ui_init(self.t4_chip_frame, self.t4_chip_vars)

        # Create the RUN button
        self.btn_run4 = tk.Button(
            frame,
            text="RUN STEP 4: TILING & STITCHING",
            bg="#d9ffcc",
            height=2,
            command=self.run_step4,
        )
        self.btn_run4.pack(fill="x", padx=20, pady=20)

        # Create the CANCEL button for Step 4
        self.btn_cancel4 = tk.Button(
            frame,
            text="CANCEL STEP 4",
            bg="#ffdddd",
            height=1,
            state="disabled",
            command=self.cancel_processing,
        )
        self.btn_cancel4.pack(fill="x", padx=20, pady=(0, 10))

    def run_step4(self):
        """
        Validate inputs and spawn a background thread to execute Step 4.
        """
        # Get user-specified paths
        root = self.t4_root_dir.get()
        cfg = self.t4_config_file.get()

        # Validate paths exist
        if not root or not os.path.exists(root):
            messagebox.showerror("Error", "Invalid Root Directory")
            return
        if not cfg or not os.path.exists(cfg):
            messagebox.showerror("Error", "Invalid Config File")
            return

        # Get list of selected chips
        target_chips = self.get_selected_chips(self.t4_chip_vars)
        if not target_chips:
            messagebox.showwarning("Warning", "No chips selected")
            return

        # Mark as processing and spawn background thread
        self.is_processing = True
        if hasattr(self, "btn_cancel4"):
            self.btn_cancel4.config(state="normal")
        threading.Thread(
            target=self._thread_step4, args=(root, cfg, target_chips), daemon=True
        ).start()

    def _thread_step4(self, root_dir, config_path, target_chips):
        """
        Background thread worker that executes Step 4: tiling and stitching.
        """
        # Disable the button
        self.btn_run4.config(state="disabled")
        try:
            # Call the actual Step 4 function from step4_tiling.py
            summary = run_step4_tiling(
                root_dir=root_dir,
                config_path=config_path,
                target_chips=target_chips,
                target_folder=self.t4_target_name.get(),
                output_folder_name=self.t4_output_name.get(),
                threshold_um=self.t4_threshold.get(),
                update_ui=self.update_ui,
                is_processing=lambda: self.is_processing,
            )
            # Show results
            messagebox.showinfo("Done", summary["message"])
        except Exception as e:
            if self.is_processing:
                print(f"Error in Step 4: {e}")
                import traceback

                traceback.print_exc()
                messagebox.showerror("Error", str(e))
        finally:
            self.is_processing = False
            self.btn_run4.config(state="normal")
            if hasattr(self, "btn_cancel4"):
                self.btn_cancel4.config(state="disabled")

    # ------------------------------------------------------------------
    # TAB 5: HDF5 - Convert TIFF images to HDF5 format for efficient storage
    # ------------------------------------------------------------------
    # Purpose: Read TIFF images from selected channels and convert them to HDF5 format.
    # HDF5 is a compact, efficient binary format ideal for machine learning / batch processing.
    # Also crops images to specified size.
    # Output: HDF5 files with metadata in "HDF5" subfolder.

    def setup_tab5_hdf5(self):
        """
        Build the UI for Step 5: HDF5 conversion.
        User selects root folder, target (Best Z or tilled image), channels, and crop size.
        Automatically scans for channels when root folder is selected.
        """
        frame = self.tab5
        # Variables to store user inputs
        self.t5_root_dir = tk.StringVar()  # Root experiment folder
        self.t5_target_folder = tk.StringVar(value="Best Z")  # Which folder to read from
        self.t5_crop_size = tk.StringVar(value="7000")  # Crop size in pixels

        # Create UI section for root folder selection
        lf1 = tk.LabelFrame(frame, text="Experiment Root Folder", padx=10, pady=5)
        lf1.pack(fill="x", padx=10, pady=5)
        tk.Entry(lf1, textvariable=self.t5_root_dir).pack(
            side="left", fill="x", expand=True
        )

        def browse_and_scan_t5():
            # When user clicks Browse, open dialog then scan for chips and channels
            self.browse(self.t5_root_dir)
            self.populate_chips(self.t5_root_dir, self.t5_chip_frame, self.t5_chip_vars)
            self.scan_channels_t5()

        tk.Button(lf1, text="Browse", command=browse_and_scan_t5).pack(side="right")

        # Create UI section for configuration options
        lf2 = tk.LabelFrame(frame, text="Configuration", padx=10, pady=5)
        lf2.pack(fill="x", padx=10, pady=5)
        tk.Label(lf2, text="Target:").grid(row=0, column=0, sticky="w", pady=5)
        radio_frame = tk.Frame(lf2)
        radio_frame.grid(row=0, column=1, sticky="w")
        ttk.Radiobutton(
            radio_frame,
            text="Best Z",
            variable=self.t5_target_folder,
            value="Best Z",
            style="Big.TRadiobutton",
        ).pack(side="left", padx=5)
        ttk.Radiobutton(
            radio_frame,
            text="tilled image",
            variable=self.t5_target_folder,
            value="tilled image",
            style="Big.TRadiobutton",
        ).pack(side="left", padx=5)

        tk.Label(lf2, text="Crop Size (px):").grid(row=1, column=0, sticky="w", pady=5)
        tk.Entry(lf2, textvariable=self.t5_crop_size, width=8).grid(
            row=1, column=1, sticky="w", padx=5
        )

        # Create UI section for channel selection
        lf_channels = tk.LabelFrame(frame, text="Channel Selection", padx=10, pady=5)
        lf_channels.pack(fill="x", padx=10, pady=5)

        btn_scan = tk.Button(
            lf_channels,
            text="Refresh/Scan Channels",
            command=self.scan_channels_t5,
            bg="#f0f0f0",
        )
        btn_scan.pack(anchor="w", pady=(0, 5))

        self.t5_channel_frame = tk.Frame(lf_channels)
        self.t5_channel_frame.pack(fill="both", expand=True)
        self.t5_channel_vars = {}

        # Create UI section for chip selection
        lf3 = tk.LabelFrame(frame, text="Chip Selection", padx=10, pady=5)
        lf3.pack(fill="both", expand=True, padx=10, pady=5)
        self.t5_chip_frame = tk.Frame(lf3, pady=5)
        self.t5_chip_frame.pack(fill="both", expand=True)
        self.t5_chip_vars = {}
        self.populate_chips_ui_init(self.t5_chip_frame, self.t5_chip_vars)

        # Create the RUN button
        self.btn_run5 = tk.Button(
            frame,
            text="RUN STEP 5: CONVERT TO HDF5",
            bg="#ccccff",
            height=2,
            command=self.run_step5,
        )
        self.btn_run5.pack(fill="x", padx=20, pady=20)

        # Create the CANCEL button for Step 5
        self.btn_cancel5 = tk.Button(
            frame,
            text="CANCEL STEP 5",
            bg="#ffdddd",
            height=1,
            state="disabled",
            command=self.cancel_processing,
        )
        self.btn_cancel5.pack(fill="x", padx=20, pady=(0, 10))

    def scan_channels_t5(self):
        """
        Scan the experiment folder to discover available channels.
        Channels correspond to subdirectories (e.g., "Ph", "GFP", "mCherry").
        Automatically called when user selects a new root folder.
        """
        # Get the root directory path
        root_dir = self.t5_root_dir.get()
        if not root_dir or not os.path.exists(root_dir):
            return

        # Scan channels using shared helper (same logic as Steps 12 and 9 circle tool)
        found_channels = set(scan_channels(root_dir))

        # Clear and rebuild the channel selection frame
        for widget in self.t5_channel_frame.winfo_children():
            widget.destroy()
        self.t5_channel_vars.clear()

        # If no channels found, show a message
        if not found_channels:
            tk.Label(
                self.t5_channel_frame,
                text="No channels found. (Check folder structure)",
                fg="red",
            ).pack(anchor="w")
            return

        # Sort channels alphabetically for consistent display
        sorted_channels = sorted(list(found_channels))
        all_var = tk.BooleanVar(value=True)

        def toggle_all_channels():
            # Toggle all channel checkboxes at once
            for v in self.t5_channel_vars.values():
                v.set(all_var.get())

        # Add "Select All" checkbox
        cb_all = ttk.Checkbutton(
            self.t5_channel_frame,
            text="Select All",
            variable=all_var,
            command=toggle_all_channels,
            style="Big.TCheckbutton",
        )
        cb_all.grid(row=0, column=0, sticky="w", padx=5, pady=2)

        # Create a checkbox for each discovered channel
        for i, channel in enumerate(sorted_channels):
            var = tk.BooleanVar(value=True)
            self.t5_channel_vars[channel] = var
            ttk.Checkbutton(
                self.t5_channel_frame,
                text=channel,
                variable=var,
                style="Big.TCheckbutton",
            ).grid(row=(i // 6) + 1, column=i % 6, sticky="w", padx=5)

    def run_step5(self):
        """
        Validate inputs and spawn a background thread to execute Step 5.
        """
        # Validate that root directory is set
        if not self.t5_root_dir.get():
            messagebox.showwarning("Missing Path", "Please select Experiment Root.")
            return

        # Parse crop size (must be an integer)
        try:
            crop_size = int(self.t5_crop_size.get())
        except ValueError:
            messagebox.showerror("Invalid Input", "Crop size must be an integer.")
            return

        # Get user selections
        target_folder_name = self.t5_target_folder.get()
        target_chips = self.get_selected_chips(self.t5_chip_vars)
        target_channels = [
            ch for ch, var in self.t5_channel_vars.items() if var.get()
        ]

        # Validate that at least one chip and one channel are selected
        if not target_chips:
            messagebox.showwarning("No Chips", "Please select at least one chip.")
            return
        if not target_channels:
            messagebox.showwarning("No Channels", "Please select at least one channel.")
            return

        # Mark as processing and spawn background thread
        self.is_processing = True
        if hasattr(self, "btn_cancel5"):
            self.btn_cancel5.config(state="normal")
        threading.Thread(
            target=self._thread_step5,
            args=(target_folder_name, crop_size, target_chips, target_channels),
            daemon=True,
        ).start()

    def _thread_step5(self, target_folder_name, crop_size, target_chips, target_channels):
        """
        Background thread worker that executes Step 5: HDF5 conversion.
        """
        # Disable the button
        self.btn_run5.config(state="disabled")
        try:
            # Call the actual Step 5 function from step5_hdf5.py
            summary = run_step5_hdf5(
                root_dir=self.t5_root_dir.get(),
                target_folder_name=target_folder_name,
                crop_size=crop_size,
                target_chips=target_chips,
                target_channels=target_channels,
                update_ui=self.update_ui,
                is_processing=lambda: self.is_processing,
            )
            # Show results
            messagebox.showinfo(
                "Success",
                f"Converted {summary['converted']} images to HDF5.",
            )
        except Exception as e:
            if self.is_processing:
                print(f"Error in Step 5: {e}")
                messagebox.showerror("Error", str(e))
        finally:
            self.is_processing = False
            self.btn_run5.config(state="normal")
            if hasattr(self, "btn_cancel5"):
                self.btn_cancel5.config(state="disabled")

    # ------------------------------------------------------------------
    # TAB 6: ILASTIK - Machine learning based image segmentation
    # ------------------------------------------------------------------
    # Purpose: Use Ilastik (machine learning software) to segment images into foreground/background
    # or multi-class segmentation. Requires a pre-trained .ilp (Ilastik project) file.
    # Output: Segmented label images for each input image.

    def setup_tab6_ilastik(self):
        """
        Build the UI for Step 6: Ilastik segmentation.
        User specifies Ilastik executable path and selects which chips to process.
        """
        frame = self.tab6
        # Variables to store user inputs
        self.t6_root_dir = tk.StringVar()  # Root experiment folder
        self.t6_ilastik_path = tk.StringVar(value=r"C:\ilastik\ilastik.exe")  # Path to ilastik.exe
        self.t6_batch_size = tk.StringVar(value="3")  # Number of images to process in parallel

        # Create UI section for paths
        lf1 = tk.LabelFrame(frame, text="Paths", padx=10, pady=5)
        lf1.pack(fill="x", padx=10, pady=5)
        tk.Label(lf1, text="Exp Root:").grid(row=0, column=0, sticky="w")
        tk.Entry(lf1, textvariable=self.t6_root_dir, width=60).grid(
            row=0, column=1, padx=5, sticky="ew"
        )

        def browse_and_scan_t6():
            # When user clicks Browse, open dialog then scan for chips
            self.browse(self.t6_root_dir)
            self.populate_chips(self.t6_root_dir, self.t6_chip_frame, self.t6_chip_vars)

        tk.Button(lf1, text="Browse", command=browse_and_scan_t6).grid(row=0, column=2)
        tk.Label(lf1, text="Ilastik.exe:").grid(row=1, column=0, sticky="w")
        tk.Entry(lf1, textvariable=self.t6_ilastik_path, width=60).grid(
            row=1, column=1, padx=5, sticky="ew"
        )
        tk.Button(
            lf1, text="Browse", command=lambda: self.browse_file(self.t6_ilastik_path)
        ).grid(row=1, column=2)

        # Create UI section for performance settings
        lf2 = tk.LabelFrame(frame, text="Performance Settings", padx=10, pady=5)
        lf2.pack(fill="x", padx=10, pady=5)
        tk.Label(lf2, text="Parallel Images (Batch Size):").pack(side="left")
        tk.Entry(lf2, textvariable=self.t6_batch_size, width=5).pack(
            side="left", padx=5
        )

        # Create UI section for chip selection
        lf3 = tk.LabelFrame(
            frame, text="Chip Selection (Must contain .ilp file)", padx=10, pady=5
        )
        lf3.pack(fill="both", expand=True, padx=10, pady=5)
        self.t6_chip_frame = tk.Frame(lf3, pady=5)
        self.t6_chip_frame.pack(fill="both", expand=True)
        self.t6_chip_vars = {}
        self.populate_chips_ui_init(self.t6_chip_frame, self.t6_chip_vars)

        # Create the RUN button
        self.btn_run6 = tk.Button(
            frame,
            text="RUN STEP 6: SEGMENTATION",
            bg="#ffffcc",
            height=2,
            command=self.run_step6,
        )
        self.btn_run6.pack(fill="x", padx=20, pady=20)

        # Create the CANCEL button for Step 6
        self.btn_cancel6 = tk.Button(
            frame,
            text="CANCEL STEP 6",
            bg="#ffdddd",
            height=1,
            state="disabled",
            command=self.cancel_processing,
        )
        self.btn_cancel6.pack(fill="x", padx=20, pady=(0, 10))

    def run_step6(self):
        """
        Validate inputs and spawn a background thread to execute Step 6.
        """
        # Get user-specified paths
        root = self.t6_root_dir.get()
        exe = self.t6_ilastik_path.get()

        # Validate paths exist
        if not root or not os.path.exists(root):
            messagebox.showerror("Error", "Invalid Root Directory")
            return
        if not os.path.exists(exe):
            messagebox.showerror("Error", "Ilastik executable not found")
            return

        # Get list of selected chips (each must contain a .ilp file)
        target_chips = self.get_selected_chips(self.t6_chip_vars)
        if not target_chips:
            messagebox.showwarning("Warning", "No chips selected")
            return

        # Parse batch size (default to 3 if invalid)
        try:
            batch_size = int(self.t6_batch_size.get())
        except Exception:
            batch_size = 3

        # Mark as processing and spawn background thread
        self.is_processing = True
        if hasattr(self, "btn_cancel6"):
            self.btn_cancel6.config(state="normal")
        threading.Thread(
            target=self._thread_step6,
            args=(root, exe, target_chips, batch_size),
            daemon=True,
        ).start()

    def _thread_step6(self, root_dir, ilastik_exe, target_chips, batch_size):
        """
        Background thread worker that executes Step 6: Ilastik segmentation.
        """
        # Disable the button
        self.btn_run6.config(state="disabled")
        try:
            # Call the actual Step 6 function from step6_ilastik.py
            summary = run_step6_ilastik(
                root_dir=root_dir,
                ilastik_exe=ilastik_exe,
                target_chips=target_chips,
                batch_size=batch_size,
                update_ui=self.update_ui,
                is_processing=lambda: self.is_processing,
            )
            # Show results
            messagebox.showinfo("Done", summary["message"])
        except Exception as e:
            if self.is_processing:
                print(f"Error in Step 6: {e}")
                messagebox.showerror("Error", str(e))
        finally:
            self.is_processing = False
            self.btn_run6.config(state="normal")
            if hasattr(self, "btn_cancel6"):
                self.btn_cancel6.config(state="disabled")

    # ------------------------------------------------------------------
    # TAB 7: FIJI (BACTERIA) - Validate and measure bacterial cells using Fiji macro
    # ------------------------------------------------------------------
    # Purpose: Launch Fiji (ImageJ) with a user-provided macro script to process
    # and measure bacterial cell properties (area, morphology, etc.).
    # Output: Depends on the macro; typically measurements CSV and/or annotated images.

    def setup_tab7_fiji(self):
        """
        Build the UI for Step 7: Fiji macro execution for bacteria analysis.
        User specifies Fiji executable and macro file to run.
        """
        frame = self.tab7
        # Variables to store user inputs
        self.t7_fiji_path = tk.StringVar(value=r"C:\Fiji.app\ImageJ-win64.exe")  # Path to Fiji executable
        self.t7_macro_path = tk.StringVar(value="")  # Path to bacteria macro (.ijm file)

        # Create UI section for Fiji configuration
        lf = tk.LabelFrame(frame, text="Fiji Configuration (Bacteria)", padx=10, pady=5)
        lf.pack(fill="x", padx=10, pady=5)

        tk.Label(lf, text="Fiji Executable (.exe):").grid(row=0, column=0, sticky="e")
        tk.Entry(lf, textvariable=self.t7_fiji_path, width=60).grid(
            row=0, column=1, padx=5
        )
        tk.Button(
            lf, text="Browse", command=lambda: self.browse_file(self.t7_fiji_path)
        ).grid(row=0, column=2)

        tk.Label(lf, text="Bacteria Macro File (.ijm):").grid(
            row=1, column=0, sticky="e"
        )
        tk.Entry(lf, textvariable=self.t7_macro_path, width=60).grid(
            row=1, column=1, padx=5
        )
        tk.Button(
            lf,
            text="Browse",
            command=lambda: self.browse_macro_file(self.t7_macro_path),
        ).grid(row=1, column=2)

        # Create the RUN button
        self.btn_run7 = tk.Button(
            frame,
            text="RUN STEP 7: BACTERIAL VALIDATION",
            bg="#ffff99",
            height=2,
            command=self.run_step7,
        )
        self.btn_run7.pack(fill="x", padx=20, pady=20)

        # Create the CANCEL button for Step 7
        self.btn_cancel7 = tk.Button(
            frame,
            text="CANCEL STEP 7",
            bg="#ffdddd",
            height=1,
            state="disabled",
            command=self.cancel_processing,
        )
        self.btn_cancel7.pack(fill="x", padx=20, pady=(0, 10))

    def run_step7(self):
        """
        Validate inputs and spawn a background thread to execute Step 7.
        """
        # Get user-specified paths
        fiji = self.t7_fiji_path.get()
        macro = self.t7_macro_path.get()

        # Validate paths exist
        if not os.path.exists(fiji):
            messagebox.showerror("Error", "Fiji executable not found.")
            return
        if not os.path.exists(macro):
            messagebox.showerror("Error", "Macro file not found.")
            return

        # Mark as processing and spawn background thread
        self.is_processing = True
        if hasattr(self, "btn_cancel7"):
            self.btn_cancel7.config(state="normal")
        threading.Thread(
            target=self._thread_step7, args=(fiji, macro), daemon=True
        ).start()

    def _thread_step7(self, fiji_exe_path, macro_path):
        """
        Background thread worker that executes Step 7: launch Fiji with bacteria macro.
        """
        # Disable the button
        self.btn_run7.config(state="disabled")
        try:
            # Call the actual Step 7 function from step7_fiji_bact.py
            summary = run_step7_fiji_bact(
                fiji_exe_path=fiji_exe_path,
                macro_path=macro_path,
                update_ui=self.update_ui,
                is_processing=lambda: self.is_processing,
            )
            # Show results
            messagebox.showinfo("Launched", summary["message"])
        except Exception as e:
            print(f"Error launching Fiji: {e}")
            messagebox.showerror("Error", str(e))
        finally:
            self.is_processing = False
            self.btn_run7.config(state="normal")
            if hasattr(self, "btn_cancel7"):
                self.btn_cancel7.config(state="disabled")

    # ------------------------------------------------------------------
    # TAB 8: FIJI (DROPLETS) - Segment and measure oil droplets using Fiji macro
    # ------------------------------------------------------------------
    # Purpose: Launch Fiji with a droplet-specific macro script to identify and
    # measure oil droplet properties (size, location, intensity, etc.).
    # Output: Droplet measurements and segmented images.

    def setup_tab8_droplets(self):
        """
        Build the UI for Step 8: Fiji macro execution for droplet segmentation.
        Similar to Step 7 but with a different macro for droplet analysis.
        """
        frame = self.tab8
        # Variables to store user inputs
        self.t8_fiji_path = tk.StringVar(value=r"C:\Fiji.app\ImageJ-win64.exe")  # Path to Fiji executable
        self.t8_macro_path = tk.StringVar(value="")  # Path to droplets macro (.ijm file)

        # Create UI section for Fiji configuration
        lf = tk.LabelFrame(frame, text="Fiji Configuration (Droplets)", padx=10, pady=5)
        lf.pack(fill="x", padx=10, pady=5)

        tk.Label(lf, text="Fiji Executable (.exe):").grid(row=0, column=0, sticky="e")
        tk.Entry(lf, textvariable=self.t8_fiji_path, width=60).grid(
            row=0, column=1, padx=5
        )
        tk.Button(
            lf, text="Browse", command=lambda: self.browse_file(self.t8_fiji_path)
        ).grid(row=0, column=2)

        tk.Label(lf, text="Droplets Macro File (.ijm):").grid(
            row=1, column=0, sticky="e"
        )
        tk.Entry(lf, textvariable=self.t8_macro_path, width=60).grid(
            row=1, column=1, padx=5
        )
        tk.Button(
            lf,
            text="Browse",
            command=lambda: self.browse_macro_file(self.t8_macro_path),
        ).grid(row=1, column=2)

        # Create the RUN button
        self.btn_run8 = tk.Button(
            frame,
            text="RUN STEP 8: LAUNCH DROPLETS SEGMENTATION",
            bg="#ffff99",
            height=2,
            command=self.run_step8,
        )
        self.btn_run8.pack(fill="x", padx=20, pady=20)

        # Create the CANCEL button for Step 8
        self.btn_cancel8 = tk.Button(
            frame,
            text="CANCEL STEP 8",
            bg="#ffdddd",
            height=1,
            state="disabled",
            command=self.cancel_processing,
        )
        self.btn_cancel8.pack(fill="x", padx=20, pady=(0, 10))

    def run_step8(self):
        """
        Validate inputs and spawn a background thread to execute Step 8.
        """
        # Get user-specified paths
        fiji = self.t8_fiji_path.get()
        macro = self.t8_macro_path.get()

        # Validate paths exist
        if not os.path.exists(fiji):
            messagebox.showerror("Error", "Fiji executable not found.")
            return
        if not os.path.exists(macro):
            messagebox.showerror("Error", "Macro file not found.")
            return

        # Mark as processing and spawn background thread
        self.is_processing = True
        if hasattr(self, "btn_cancel8"):
            self.btn_cancel8.config(state="normal")
        threading.Thread(
            target=self._thread_step8, args=(fiji, macro), daemon=True
        ).start()

    def _thread_step8(self, fiji_exe_path, macro_path):
        """
        Background thread worker that executes Step 8: launch Fiji with droplets macro.
        """
        # Disable the button
        self.btn_run8.config(state="disabled")
        try:
            # Call the actual Step 8 function from step8_fiji_drops.py
            summary = run_step8_fiji_drops(
                fiji_exe_path=fiji_exe_path,
                macro_path=macro_path,
                update_ui=self.update_ui,
                is_processing=lambda: self.is_processing,
            )
            # Show results
            messagebox.showinfo("Launched", summary["message"])
        except Exception as e:
            print(f"Error launching Fiji: {e}")
            messagebox.showerror("Error", str(e))
        finally:
            self.is_processing = False
            self.btn_run8.config(state="normal")
            if hasattr(self, "btn_cancel8"):
                self.btn_cancel8.config(state="disabled")

    # ------------------------------------------------------------------
    # TAB 9: QUANTIFICATION - Extract measurements from segmented images and generate CSV
    # ------------------------------------------------------------------
    # Purpose: Process segmentation results to extract quantitative measurements:
    # - Bacterial biomass (total area of bacteria in droplet)
    # - Single cell counts (number of individual bacterial cells per droplet)
    # Output: CSV file with measurements per droplet/image.

    def setup_tab9_quantification(self):
        """
        Build the UI for Step 9: Quantification and measurement extraction.
        User specifies where to find segmentation results and measurement parameters.
        """
        frame = self.tab9
        # Variables to store user inputs
        self.t9_root_dir = tk.StringVar()  # Root experiment folder
        self.t9_bacteria_folder = tk.StringVar(value="bacteria validation")  # Folder name for bacteria segmentation
        self.t9_droplet_folder = tk.StringVar(value="zip")  # Folder name for droplet segmentation
        self.t9_threshold = tk.StringVar(value="4")  # Minimum area threshold for object detection
        self.t9_metric = tk.StringVar(value="Biomass")  # Measurement type: Biomass or Count
        # Optional circular include-region for bacteria ROIs (per chip, applied to all channels)
        self.t9_use_circle_filter = tk.BooleanVar(value=False)
        # Per-chip circle definitions: {chip_name: {"center_x", "center_y", "radius"}}
        self.t9_circle_defs = {}
        # Source channel and image folder used to display images for circle selection
        self.t9_circle_channel = tk.StringVar()
        self.t9_circle_image_folder = tk.StringVar(value="tilled image")

        # Create UI section for root folder selection
        lf1 = tk.LabelFrame(frame, text="Experiment Root Folder", padx=10, pady=5)
        lf1.pack(fill="x", padx=10, pady=5)
        tk.Entry(lf1, textvariable=self.t9_root_dir).pack(
            side="left", fill="x", expand=True
        )

        def browse_and_scan_t9():
            # When user clicks Browse, open dialog then scan for chips
            self.browse(self.t9_root_dir)
            self.populate_chips(self.t9_root_dir, self.t9_chip_frame, self.t9_chip_vars)
            # Also refresh available channels for the circular include-region tool
            if hasattr(self, "scan_channels_t9_circle"):
                try:
                    self.scan_channels_t9_circle()
                except Exception:
                    pass

        tk.Button(lf1, text="Browse", command=browse_and_scan_t9).pack(side="right")

        # Create UI section for search/folder settings
        lf2 = tk.LabelFrame(frame, text="Search Settings", padx=10, pady=5)
        lf2.pack(fill="x", padx=10, pady=5)
        tk.Label(lf2, text="Bacteria Zip Folder Name:").grid(
            row=0, column=0, sticky="e", padx=5, pady=2
        )
        tk.Entry(lf2, textvariable=self.t9_bacteria_folder, width=30).grid(
            row=0, column=1, sticky="w", pady=2
        )
        tk.Label(
            lf2, text="(Searches inside Chip folder for this name)"
        ).grid(row=0, column=2, sticky="w", padx=5)
        tk.Label(lf2, text="Droplet Zip Folder Name:").grid(
            row=1, column=0, sticky="e", padx=5, pady=2
        )
        tk.Entry(lf2, textvariable=self.t9_droplet_folder, width=30).grid(
            row=1, column=1, sticky="w", pady=2
        )
        tk.Label(lf2, text="Min Area Threshold:").grid(
            row=2, column=0, sticky="e", padx=5, pady=2
        )
        tk.Entry(lf2, textvariable=self.t9_threshold, width=10).grid(
            row=2, column=1, sticky="w", pady=2
        )
        tk.Label(lf2, text="Quantification Mode:").grid(
            row=3, column=0, sticky="e", padx=5, pady=2
        )
        mode_frame = tk.Frame(lf2)
        mode_frame.grid(row=3, column=1, sticky="w")
        ttk.Radiobutton(
            mode_frame,
            text="Biomass (Total Area)",
            variable=self.t9_metric,
            value="Biomass",
            style="Big.TRadiobutton",
        ).pack(side="left", padx=5)

        # Optional circular include-region controls
        lf_circle = tk.LabelFrame(frame, text="Circular Include Region (Optional)", padx=10, pady=5)
        lf_circle.pack(fill="x", padx=10, pady=5)
        ttk.Checkbutton(
            lf_circle,
            text="Apply Circular Include Region (per Chip)",
            variable=self.t9_use_circle_filter,
            style="Big.TCheckbutton",
            command=self._t9_toggle_circle_controls,
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=5, pady=2)

        tk.Label(lf_circle, text="Source Channel:").grid(row=1, column=0, sticky="e", padx=5, pady=2)
        self.t9_circle_channel_cb = ttk.Combobox(
            lf_circle,
            textvariable=self.t9_circle_channel,
            state="readonly",
            width=15,
        )
        self.t9_circle_channel_cb.grid(row=1, column=1, sticky="w", padx=5, pady=2)

        self.t9_btn_scan_channels = tk.Button(
            lf_circle,
            text="Scan Channels",
            command=self.scan_channels_t9_circle,
        )
        self.t9_btn_scan_channels.grid(row=1, column=2, sticky="w", padx=10, pady=2)

        tk.Label(lf_circle, text="Image Folder (within channel):").grid(
            row=2, column=0, sticky="e", padx=5, pady=2
        )
        self.t9_circle_image_folder_entry = tk.Entry(
            lf_circle, textvariable=self.t9_circle_image_folder, width=20
        )
        self.t9_circle_image_folder_entry.grid(row=2, column=1, sticky="w", padx=5, pady=2)
        tk.Label(lf_circle, text="(e.g. 'tilled image' or 'Best Z')").grid(
            row=2, column=2, sticky="w", padx=5, pady=2
        )

        self.t9_btn_define_circles = tk.Button(
            lf_circle,
            text="Define Circle(s)...",
            command=self.open_circle_dialog_step9,
        )
        self.t9_btn_define_circles.grid(row=0, column=3, sticky="e", padx=10, pady=2)

        # Set initial state: disabled until checkbox is checked
        self._t9_toggle_circle_controls()
        ttk.Radiobutton(
            mode_frame,
            text="Single Cells (Count)",
            variable=self.t9_metric,
            value="Count",
            style="Big.TRadiobutton",
        ).pack(side="left", padx=5)

        # Create UI section for chip selection
        lf3 = tk.LabelFrame(frame, text="Chip Selection", padx=10, pady=5)
        lf3.pack(fill="both", expand=True, padx=10, pady=5)
        self.t9_chip_frame = tk.Frame(lf3, pady=5)
        self.t9_chip_frame.pack(fill="both", expand=True)
        self.t9_chip_vars = {}
        self.populate_chips_ui_init(self.t9_chip_frame, self.t9_chip_vars)

        # Create the RUN button
        self.btn_run9 = tk.Button(
            frame,
            text="RUN STEP 9: QUANTIFY & EXPORT CSV",
            bg="#ffe6cc",
            height=2,
            command=self.run_step9,
        )
        self.btn_run9.pack(fill="x", padx=20, pady=20)

        # Create the CANCEL button for Step 9
        self.btn_cancel9 = tk.Button(
            frame,
            text="CANCEL STEP 9",
            bg="#ffdddd",
            height=1,
            state="disabled",
            command=self.cancel_processing,
        )
        self.btn_cancel9.pack(fill="x", padx=20, pady=(0, 10))

    def run_step9(self):
        """
        Validate inputs and spawn a background thread to execute Step 9.
        """
        # Get user-specified root directory
        root_dir = self.t9_root_dir.get()
        if not root_dir or not os.path.exists(root_dir):
            messagebox.showerror("Error", "Invalid Root Directory")
            return

        # Parse threshold (must be a number)
        try:
            threshold = float(self.t9_threshold.get())
        except ValueError:
            messagebox.showerror("Error", "Threshold must be a number.")
            return

        # Get list of selected chips
        target_chips = self.get_selected_chips(self.t9_chip_vars)
        if not target_chips:
            messagebox.showwarning("Warning", "No chips selected")
            return

        # Mark as processing and spawn background thread
        self.is_processing = True
        if hasattr(self, "btn_cancel9"):
            self.btn_cancel9.config(state="normal")
        threading.Thread(
            target=self._thread_step9,
            args=(root_dir, target_chips, threshold),
            daemon=True,
        ).start()

    def scan_channels_t9_circle(self):
        """
        Scan the experiment root (Step 9) to discover channels and populate
        the Source Channel combobox used for the circular include-region tool.
        """
        root_dir = self.t9_root_dir.get()
        if not root_dir or not os.path.exists(root_dir):
            messagebox.showerror("Error", "Please select a valid Experiment Root Folder first.")
            return

        channels = scan_channels(root_dir)
        # Reset combobox values
        self.t9_circle_channel_cb["values"] = channels
        if channels:
            # Default to first channel if none selected yet
            if not self.t9_circle_channel.get():
                self.t9_circle_channel.set(channels[0])
        else:
            self.t9_circle_channel.set("")

    def _t9_toggle_circle_controls(self):
        """
        Enable or disable the circular include-region fields based on the
        "Apply Circular Include Region" checkbox state.
        """
        active = self.t9_use_circle_filter.get()
        state_cb = "readonly" if active else "disabled"
        state_btn = "normal" if active else "disabled"
        state_entry = "normal" if active else "disabled"
        self.t9_circle_channel_cb.config(state=state_cb)
        self.t9_btn_scan_channels.config(state=state_btn)
        self.t9_circle_image_folder_entry.config(state=state_entry)
        self.t9_btn_define_circles.config(state=state_btn)

    def _thread_step9(self, root_dir, target_chips, threshold):
        """
        Background thread worker that executes Step 9: quantification.
        """
        # Disable the button
        self.btn_run9.config(state="disabled")
        try:
            # Snapshot circle definitions for this run to avoid concurrent modification
            circle_defs = dict(self.t9_circle_defs) if getattr(self, "t9_circle_defs", None) else None

            # Call the actual Step 9 function from step9_quantify.py
            summary = run_step9_quantify(
                root_dir=root_dir,
                target_chips=target_chips,
                bacteria_folder_name=self.t9_bacteria_folder.get(),
                droplet_folder_name=self.t9_droplet_folder.get(),
                threshold=threshold,
                metric=self.t9_metric.get(),
                update_ui=self.update_ui,
                is_processing=lambda: self.is_processing,
                use_circle_filter=self.t9_use_circle_filter.get(),
                circle_defs=circle_defs,
            )
            # Show results
            messagebox.showinfo("Done", summary["message"])
        except Exception as e:
            if self.is_processing:
                print(f"Error in Step 9: {e}")
                import traceback
                traceback.print_exc()
                messagebox.showerror("Error", str(e))
        finally:
            self.is_processing = False
            self.btn_run9.config(state="normal")
            if hasattr(self, "btn_cancel9"):
                self.btn_cancel9.config(state="disabled")

    def open_circle_dialog_step9(self):
        """
        Open a dialog that lets the user define a circular include-region
        per chip/channel for Step 9. The user selects a chip, a channel,
        an image folder, and then interactively adjusts a circle overlay
        on the first image in that folder.
        """
        if Image is None or ImageTk is None:
            messagebox.showerror(
                "Missing Dependency",
                "The Pillow library (PIL) is required for the circle dialog.\n"
                "Please install it with:\n\npip install pillow",
            )
            return

        root_dir = self.t9_root_dir.get()
        if not root_dir or not os.path.exists(root_dir):
            messagebox.showerror("Error", "Please select a valid Experiment Root Folder first.")
            return

        # Ensure a source channel and image folder have been configured
        source_channel = self.t9_circle_channel.get().strip()
        image_folder = self.t9_circle_image_folder.get().strip()
        if not source_channel:
            messagebox.showerror(
                "Missing Channel",
                "Please scan channels and select a Source Channel in the Step 9 tab first.",
            )
            return
        if not image_folder:
            messagebox.showerror(
                "Missing Image Folder",
                "Please specify the Image Folder (within each channel) in the Step 9 tab first.",
            )
            return

        # Collect available chips from the Step 9 chip selection
        chip_names = sorted(self.t9_chip_vars.keys())
        if not chip_names:
            messagebox.showwarning(
                "No Chips",
                "No chips are available yet. Please scan chips in Step 9 first.",
            )
            return

        dlg = tk.Toplevel(self.root)
        dlg.title("Define Circular Include Region(s) for Step 9")
        dlg.transient(self.root)
        dlg.grab_set()

        # State attached to the dialog
        dlg.selected_chip = tk.StringVar(value=chip_names[0])
        dlg.selected_channel = tk.StringVar(value=source_channel)
        dlg.image_folder = tk.StringVar(value=image_folder)
        dlg.center_x_var = tk.StringVar(value="0")
        dlg.center_y_var = tk.StringVar(value="0")
        dlg.radius_var = tk.StringVar(value="0")
        dlg.circle_params = None  # (cx, cy, r) in original image pixels
        dlg.canvas = None
        dlg.canvas_image = None
        dlg.canvas_circle = None
        dlg.photo = None
        dlg.base_image = None
        dlg.display_scale = 1.0
        dlg.img_width = None
        dlg.img_height = None
        dlg.mode = None
        dlg.last_x = None
        dlg.last_y = None

        # Top controls: chip, channel, folder
        top_frame = tk.Frame(dlg)
        top_frame.pack(fill="x", padx=10, pady=5)

        tk.Label(top_frame, text="Chip:").grid(row=0, column=0, sticky="e")
        chip_cb = ttk.Combobox(
            top_frame, textvariable=dlg.selected_chip, values=chip_names, state="readonly", width=10
        )
        chip_cb.grid(row=0, column=1, sticky="w", padx=5)

        tk.Label(top_frame, text="Channel:").grid(row=0, column=2, sticky="e", padx=(10, 0))
        # Show the selected source channel as read-only
        tk.Entry(top_frame, textvariable=dlg.selected_channel, width=12, state="readonly").grid(
            row=0, column=3, sticky="w", padx=5
        )

        tk.Label(top_frame, text="Image Folder:").grid(row=1, column=0, sticky="e", pady=5)
        tk.Entry(top_frame, textvariable=dlg.image_folder, width=40, state="readonly").grid(
            row=1, column=1, columnspan=2, sticky="w", padx=5
        )

        def browse_image_folder():
            # Image folder is derived from Root/Chip/Channel/ImageFolder; reload preview instead.
            load_first_image()

        tk.Button(top_frame, text="Browse...", command=browse_image_folder).grid(
            row=1, column=3, sticky="w", padx=5
        )

        # Canvas frame with scrollbars
        canvas_frame = tk.Frame(dlg, bd=1, relief="sunken")
        canvas_frame.pack(fill="both", expand=True, padx=10, pady=5)

        x_scroll = tk.Scrollbar(canvas_frame, orient="horizontal")
        y_scroll = tk.Scrollbar(canvas_frame, orient="vertical")
        dlg.canvas = tk.Canvas(
            canvas_frame,
            background="black",
            xscrollcommand=x_scroll.set,
            yscrollcommand=y_scroll.set,
        )
        x_scroll.config(command=dlg.canvas.xview)
        y_scroll.config(command=dlg.canvas.yview)

        dlg.canvas.grid(row=0, column=0, sticky="nsew")
        x_scroll.grid(row=1, column=0, sticky="ew")
        y_scroll.grid(row=0, column=1, sticky="ns")

        canvas_frame.rowconfigure(0, weight=1)
        canvas_frame.columnconfigure(0, weight=1)

        # Numeric controls for circle parameters
        param_frame = tk.Frame(dlg)
        param_frame.pack(fill="x", padx=10, pady=5)

        tk.Label(param_frame, text="Center X:").grid(row=0, column=0, sticky="e")
        tk.Entry(param_frame, textvariable=dlg.center_x_var, width=8).grid(
            row=0, column=1, sticky="w", padx=3
        )
        tk.Label(param_frame, text="Center Y:").grid(row=0, column=2, sticky="e")
        tk.Entry(param_frame, textvariable=dlg.center_y_var, width=8).grid(
            row=0, column=3, sticky="w", padx=3
        )
        tk.Label(param_frame, text="Radius:").grid(row=0, column=4, sticky="e")
        tk.Entry(param_frame, textvariable=dlg.radius_var, width=8).grid(
            row=0, column=5, sticky="w", padx=3
        )

        def update_circle_from_fields():
            try:
                cx = float(dlg.center_x_var.get())
                cy = float(dlg.center_y_var.get())
                r = float(dlg.radius_var.get())
                if r <= 0:
                    raise ValueError
            except Exception:
                messagebox.showerror("Error", "Center and radius must be positive numbers.")
                return
            dlg.circle_params = (cx, cy, r)
            redraw_circle()

        tk.Button(param_frame, text="Update Circle", command=update_circle_from_fields).grid(
            row=0, column=6, sticky="w", padx=10
        )

        # Zoom controls and bottom buttons
        bottom_frame = tk.Frame(dlg)
        bottom_frame.pack(fill="x", padx=10, pady=10)

        zoom_frame = tk.Frame(bottom_frame)
        zoom_frame.pack(side="left")

        def apply_zoom(factor):
            if dlg.base_image is None:
                return
            new_scale = max(0.1, min(8.0, dlg.display_scale * factor))
            if abs(new_scale - dlg.display_scale) < 1e-6:
                return
            dlg.display_scale = new_scale
            redraw_image()

        tk.Button(zoom_frame, text="Zoom -", command=lambda: apply_zoom(0.8)).pack(
            side="left", padx=2
        )
        tk.Button(zoom_frame, text="Zoom +", command=lambda: apply_zoom(1.25)).pack(
            side="left", padx=2
        )

        def apply_to_channel():
            chip = dlg.selected_chip.get().strip()
            if not chip:
                messagebox.showerror("Error", "Please select a Chip.")
                return
            if not dlg.circle_params:
                messagebox.showerror("Error", "Please define a circle before applying.")
                return
            cx, cy, r = dlg.circle_params
            # Save per-chip circle (applied to all channels for that chip)
            self.t9_circle_defs[chip] = {
                "center_x": float(cx),
                "center_y": float(cy),
                "radius": float(r),
            }
            messagebox.showinfo(
                "Saved",
                f"Circular include-region saved for Chip '{chip}'.",
            )

        def close_dialog():
            dlg.destroy()

        tk.Button(bottom_frame, text="Apply to This Channel", command=apply_to_channel).pack(
            side="left", padx=10
        )
        tk.Button(bottom_frame, text="Close", command=close_dialog).pack(side="right")

        # Canvas interaction helpers
        def redraw_image():
            """
            Redraw the image and circle at the current display scale.
            """
            if dlg.base_image is None:
                return
            w, h = dlg.img_width, dlg.img_height
            scale = dlg.display_scale
            disp_w = int(w * scale)
            disp_h = int(h * scale)
            resized = dlg.base_image.resize((disp_w, disp_h), Image.BILINEAR)
            dlg.photo = ImageTk.PhotoImage(resized)
            dlg.canvas.delete("all")
            dlg.canvas_image = dlg.canvas.create_image(0, 0, anchor="nw", image=dlg.photo)
            dlg.canvas.config(scrollregion=(0, 0, disp_w, disp_h))
            # After clearing, redraw circle if defined
            if dlg.circle_params:
                redraw_circle()

        def redraw_circle():
            if not dlg.circle_params or not dlg.canvas or dlg.base_image is None:
                return
            cx, cy, r = dlg.circle_params  # in original pixels
            scale = dlg.display_scale
            sx = cx * scale
            sy = cy * scale
            sr = r * scale
            # Clear old circle
            if dlg.canvas_circle is not None:
                dlg.canvas.delete(dlg.canvas_circle)
            x0 = sx - sr
            y0 = sy - sr
            x1 = sx + sr
            y1 = sy + sr
            dlg.canvas_circle = dlg.canvas.create_oval(
                x0, y0, x1, y1, outline="red", width=2
            )
            dlg.center_x_var.set(f"{cx:.1f}")
            dlg.center_y_var.set(f"{cy:.1f}")
            dlg.radius_var.set(f"{r:.1f}")

        def load_first_image():
            chip = dlg.selected_chip.get().strip()
            channel = dlg.selected_channel.get().strip()
            folder_name = dlg.image_folder.get().strip()
            if not chip or not channel or not folder_name:
                return

            image_dir = os.path.join(root_dir, chip, channel, folder_name)
            if not os.path.isdir(image_dir):
                messagebox.showerror(
                    "Error",
                    f"Image folder not found for chip '{chip}':\n{image_dir}",
                )
                return

            # Find first image file
            exts = (".tif", ".tiff", ".png", ".jpg", ".jpeg")
            files = sorted(
                f for f in os.listdir(image_dir) if f.lower().endswith(exts)
            )
            if not files:
                messagebox.showerror("Error", "No image files (.tif, .tiff, .png, .jpg) found in folder.")
                return
            path = os.path.join(image_dir, files[0])
            try:
                img = Image.open(path)
            except Exception as e:
                messagebox.showerror("Error", f"Failed to open image:\n{e}")
                return

            # Store base image and dimensions
            dlg.base_image = img
            w, h = img.size
            dlg.img_width = w
            dlg.img_height = h

            # Choose an initial scale to fit into a reasonable window (e.g., 900x700)
            max_w, max_h = 900, 700
            scale = min(max_w / w, max_h / h, 1.0)
            dlg.display_scale = scale if scale > 0 else 1.0

            # Initialize default circle in original coordinates
            cx = w / 2.0
            cy = h / 2.0
            r = 0.4 * min(w, h)
            dlg.circle_params = (cx, cy, r)

            redraw_image()

        # Mouse interaction for moving/resizing the circle
        def on_mouse_down(event):
            if not dlg.circle_params or dlg.base_image is None:
                return
            cx, cy, r = dlg.circle_params
            scale = dlg.display_scale
            # Convert event coords (display) to original image coords
            ix = event.x / scale
            iy = event.y / scale
            dx = ix - cx
            dy = iy - cy
            dist2 = dx * dx + dy * dy
            # Decide mode: move if near center, resize if near edge
            if dist2 <= (0.3 * r) ** 2:
                dlg.mode = "move"
            elif abs((dist2 ** 0.5) - r) <= 10:
                dlg.mode = "resize"
            else:
                dlg.mode = None
            dlg.last_x = ix
            dlg.last_y = iy

        def on_mouse_move(event):
            if not dlg.circle_params or not dlg.mode or dlg.base_image is None:
                return
            cx, cy, r = dlg.circle_params
            scale = dlg.display_scale
            if dlg.mode == "move":
                ix = event.x / scale
                iy = event.y / scale
                dx = ix - dlg.last_x
                dy = iy - dlg.last_y
                cx += dx
                cy += dy
                dlg.circle_params = (cx, cy, r)
                dlg.last_x = ix
                dlg.last_y = iy
                redraw_circle()
            elif dlg.mode == "resize":
                ix = event.x / scale
                iy = event.y / scale
                dx = ix - cx
                dy = iy - cy
                new_r = max(1.0, (dx * dx + dy * dy) ** 0.5)
                dlg.circle_params = (cx, cy, new_r)
                redraw_circle()

        def on_mouse_up(event):
            dlg.mode = None
            dlg.last_x = None
            dlg.last_y = None

        dlg.canvas.bind("<Button-1>", on_mouse_down)
        dlg.canvas.bind("<B1-Motion>", on_mouse_move)
        dlg.canvas.bind("<ButtonRelease-1>", on_mouse_up)

        # Middle-button drag to pan
        def on_pan_start(event):
            dlg.canvas.scan_mark(event.x, event.y)

        def on_pan_move(event):
            dlg.canvas.scan_dragto(event.x, event.y, gain=1)

        dlg.canvas.bind("<Button-2>", on_pan_start)
        dlg.canvas.bind("<B2-Motion>", on_pan_move)

        # When the user changes chip, reload the corresponding image
        def on_chip_change(event):
            load_first_image()

        chip_cb.bind("<<ComboboxSelected>>", on_chip_change)

        # Initial load for default chip/channel/folder
        load_first_image()

    # ------------------------------------------------------------------
    # TAB 10: MERGE & CONCATENATE - Combine all measurements into a single master CSV
    # ------------------------------------------------------------------
    # Purpose: Read CSV files from all chips (droplet measurements and bacterial counts),
    # perform unit conversions (pixels to microns), and merge into one master CSV.
    # Output: Single CSV file with all data combined.

    def setup_tab10_merge(self):
        """
        Build the UI for Step 10: Data merging and concatenation.
        User specifies folders where CSV files are located and unit conversion parameters.
        """
        frame = self.tab10
        # Variables to store user inputs
        self.t10_root_dir = tk.StringVar()  # Root experiment folder
        self.t10_config_file = tk.StringVar()  # Config file for slice/treatment labels
        self.t10_droplet_folder = tk.StringVar(value="csv")  # Folder name for droplet CSVs
        self.t10_counts_folder = tk.StringVar(value="Counts")  # Folder name for bacteria count CSVs
        self.t10_input_unit = tk.StringVar(value="Pixels")  # Units of input data
        self.t10_magnification = tk.StringVar(value="10x")  # Microscope magnification

        # Create UI section for root folder & config selection
        lf1 = tk.LabelFrame(frame, text="Experiment Root & Config", padx=10, pady=5)
        lf1.pack(fill="x", padx=10, pady=5)
        tk.Entry(lf1, textvariable=self.t10_root_dir).pack(
            side="left", fill="x", expand=True
        )

        def browse_and_scan_t10():
            # When user clicks Browse, open dialog then scan for chips
            self.browse(self.t10_root_dir)
            self.populate_chips(self.t10_root_dir, self.t10_chip_frame, self.t10_chip_vars)

        tk.Button(lf1, text="Browse Root", command=browse_and_scan_t10).pack(side="right")

        # Second row: config file selection (aligned with Steps 2 and 4 behavior)
        lf1b = tk.Frame(frame)
        lf1b.pack(fill="x", padx=10, pady=(0, 5))
        tk.Label(lf1b, text="Config File (.xlsx/.csv):").grid(row=0, column=0, sticky="e")
        tk.Entry(lf1b, textvariable=self.t10_config_file, width=60).grid(
            row=0, column=1, sticky="ew", padx=5
        )
        tk.Button(
            lf1b,
            text="Browse Config",
            command=lambda: self.browse_file_config(self.t10_config_file),
        ).grid(row=0, column=2)

        # Create UI section for unit conversion settings
        lf_units = tk.LabelFrame(
            frame, text="Unit Conversion Settings (For Droplet Data Only)", padx=10, pady=5
        )
        lf_units.pack(fill="x", padx=10, pady=5)
        tk.Label(lf_units, text="Droplet CSV Source Units:").grid(
            row=0, column=0, sticky="e", padx=5
        )
        unit_frame = tk.Frame(lf_units)
        unit_frame.grid(row=0, column=1, sticky="w")
        ttk.Radiobutton(
            unit_frame,
            text="Pixels",
            variable=self.t10_input_unit,
            value="Pixels",
            style="Big.TRadiobutton",
        ).pack(side="left", padx=5)
        ttk.Radiobutton(
            unit_frame,
            text="Microns (µm)",
            variable=self.t10_input_unit,
            value="Microns",
            style="Big.TRadiobutton",
        ).pack(side="left", padx=5)
        tk.Label(lf_units, text="Magnification:").grid(
            row=0, column=2, sticky="e", padx=10
        )
        mag_cb = ttk.Combobox(
            lf_units,
            textvariable=self.t10_magnification,
            values=["10x", "20x", "40x"],
            state="readonly",
            width=5,
        )
        mag_cb.grid(row=0, column=3, sticky="w")

        # Create UI section for folder search settings
        lf2 = tk.LabelFrame(
            frame,
            text="Folder Search Settings (Recursively searches inside Chip Folder)",
            padx=10,
            pady=5,
        )
        lf2.pack(fill="x", padx=10, pady=5)
        tk.Label(lf2, text="Droplet Metadata Folder Name:").grid(
            row=0, column=0, sticky="e"
        )
        tk.Entry(lf2, textvariable=self.t10_droplet_folder, width=30).grid(
            row=0, column=1, sticky="w", padx=5
        )
        tk.Label(lf2, text="Bacteria Counts Folder Name:").grid(
            row=1, column=0, sticky="e"
        )
        tk.Entry(lf2, textvariable=self.t10_counts_folder, width=30).grid(
            row=1, column=1, sticky="w", padx=5
        )

        # Create UI section for chip selection
        lf3 = tk.LabelFrame(frame, text="Chip Selection", padx=10, pady=5)
        lf3.pack(fill="both", expand=True, padx=10, pady=5)
        self.t10_chip_frame = tk.Frame(lf3, pady=5)
        self.t10_chip_frame.pack(fill="both", expand=True)
        self.t10_chip_vars = {}
        self.populate_chips_ui_init(self.t10_chip_frame, self.t10_chip_vars)

        # Create the RUN button
        self.btn_run10 = tk.Button(
            frame,
            text="RUN STEP 10: MERGE & CONCATENATE",
            bg="#e6e6ff",
            height=2,
            command=self.run_step10,
        )
        self.btn_run10.pack(fill="x", padx=20, pady=20)

        # Create the CANCEL button for Step 10
        self.btn_cancel10 = tk.Button(
            frame,
            text="CANCEL STEP 10",
            bg="#ffdddd",
            height=1,
            state="disabled",
            command=self.cancel_processing,
        )
        self.btn_cancel10.pack(fill="x", padx=20, pady=(0, 10))

    def run_step10(self):
        """
        Validate inputs and spawn a background thread to execute Step 10.
        """
        # Get user-specified root directory and config
        root = self.t10_root_dir.get()
        cfg = self.t10_config_file.get()
        if not root or not os.path.exists(root):
            messagebox.showerror("Error", "Invalid Root Directory")
            return
        if not cfg or not os.path.exists(cfg):
            messagebox.showerror("Error", "Invalid Config File")
            return

        # Get list of selected chips
        target_chips = self.get_selected_chips(self.t10_chip_vars)
        if not target_chips:
            messagebox.showwarning("Warning", "No chips selected")
            return

        # Mark as processing and spawn background thread
        self.is_processing = True
        if hasattr(self, "btn_cancel10"):
            self.btn_cancel10.config(state="normal")
        threading.Thread(
            target=self._thread_step10, args=(root, target_chips, cfg), daemon=True
        ).start()

    def _thread_step10(self, root_dir, target_chips, config_path):
        """
        Background thread worker that executes Step 10: merge and concatenate.
        """
        # Disable the button
        self.btn_run10.config(state="disabled")
        try:
            # Call the actual Step 10 function from step10_merge.py
            summary = run_step10_merge(
                root_dir=root_dir,
                target_chips=target_chips,
                drop_folder_name=self.t10_droplet_folder.get(),
                counts_folder_name=self.t10_counts_folder.get(),
                input_unit=self.t10_input_unit.get(),
                mag=self.t10_magnification.get(),
                config_path=config_path,
                update_ui=self.update_ui,
                is_processing=lambda: self.is_processing,
            )
            # Show results with path to master CSV
            if summary["master_path"]:
                messagebox.showinfo(
                    "Success",
                    f"Process Complete!\nMaster CSV saved at:\n{summary['master_path']}",
                )
            else:
                messagebox.showwarning("Done", "No files were merged.")
        except Exception as e:
            if self.is_processing:
                print(f"Error in Step 10: {e}")
                messagebox.showerror("Error", str(e))
        finally:
            self.is_processing = False
            self.btn_run10.config(state="normal")
            if hasattr(self, "btn_cancel10"):
                self.btn_cancel10.config(state="disabled")
    # ------------------------------------------------------------------
    # TAB 11: LOWESS - Smooth time-series data and handle missing values
    # ------------------------------------------------------------------
    # Purpose: Post-process the master CSV to:
    # 1. Replace suspicious initial zeros with NaN
    # 2. Fill internal zeros using log-mean interpolation
    # 3. Apply LOWESS (locally weighted scatterplot smoothing) to count data
    # 4. Optionally drop specific time points for specific wells/channels
    # Output: Processed CSV with smoothed values.

    def setup_tab11_focus_lowess(self):
        """
        Build the UI for Step 11: LOWESS smoothing and data cleanup.
        User selects master CSV, specifies processing options, and can define rules
        for dropping specific time points.
        """
        frame = self.tab11
        # Variables to store user inputs
        self.t11_master_csv = tk.StringVar()  # Path to master CSV from Step 10
        self.t11_suffix = tk.StringVar(value="_lowess")  # Suffix for output filename
        self.t11_do_replace_zero = tk.BooleanVar(value=True)  # Replace initial zeros with NaN
        self.t11_do_log_mean = tk.BooleanVar(value=True)  # Fill internal zeros via log-mean
        self.t11_do_lowess = tk.BooleanVar(value=True)  # Apply LOWESS smoothing
        self.t11_lowess_frac = tk.StringVar(value="0.2")  # Fraction of data to use for smoothing

        # Create UI section for master CSV selection
        lf1 = tk.LabelFrame(frame, text="Master CSV", padx=10, pady=5)
        lf1.pack(fill="x", padx=10, pady=5)

        tk.Label(lf1, text="Master CSV:").grid(row=0, column=0, sticky="e")
        tk.Entry(lf1, textvariable=self.t11_master_csv, width=60).grid(
            row=0, column=1, sticky="ew", padx=5
        )

        def browse_csv_11():
            # Open file dialog to select a CSV file
            f = filedialog.askopenfilename(
                filetypes=[("CSV Files", "*.csv"), ("All Files", "*.*")]
            )
            if f:
                self.t11_master_csv.set(f)

        tk.Button(lf1, text="Browse CSV", command=browse_csv_11).grid(
            row=0, column=2, padx=5
        )

        # Create UI section for processing options
        lf2 = tk.LabelFrame(frame, text="Output & Options", padx=10, pady=5)
        lf2.pack(fill="x", padx=10, pady=5)

        tk.Label(lf2, text="Output Suffix:").grid(row=0, column=0, sticky="e")
        tk.Entry(lf2, textvariable=self.t11_suffix, width=20).grid(
            row=0, column=1, sticky="w", padx=5
        )
        tk.Label(lf2, text="(appended before .csv)").grid(row=0, column=2, sticky="w")

        ttk.Checkbutton(
            lf2,
            text="Replace suspicious initial zeros (→ NaN)",
            variable=self.t11_do_replace_zero,
            style="Big.TCheckbutton",
        ).grid(row=1, column=0, columnspan=3, sticky="w", pady=2)

        ttk.Checkbutton(
            lf2,
            text="Fill internal zeros via log-mean",
            variable=self.t11_do_log_mean,
            style="Big.TCheckbutton",
        ).grid(row=2, column=0, columnspan=3, sticky="w", pady=2)

        ttk.Checkbutton(
            lf2,
            text="Apply LOWESS smoothing to Count",
            variable=self.t11_do_lowess,
            style="Big.TCheckbutton",
        ).grid(row=3, column=0, columnspan=3, sticky="w", pady=2)

        tk.Label(lf2, text="LOWESS frac:").grid(
            row=4, column=0, sticky="e", pady=2
        )
        tk.Entry(lf2, textvariable=self.t11_lowess_frac, width=6).grid(
            row=4, column=1, sticky="w", padx=5
        )

        # Create UI section for drop rules (optional time point filtering)
        lf3 = tk.LabelFrame(frame, text="Drop Time Points", padx=10, pady=5)
        lf3.pack(fill="both", expand=True, padx=10, pady=5)

        tk.Label(
            lf3,
            text=(
                "One rule per line: Well,Channel,Time\n"
                "Example: C1,Ph,0"
            ),
            justify="left",
        ).pack(anchor="w")

        self.t11_drop_rules_text = tk.Text(lf3, height=6, width=80)
        self.t11_drop_rules_text.pack(fill="both", expand=True, pady=5)

        # Create the RUN button
        self.btn_run11 = tk.Button(
            frame,
            text="RUN STEP 11: LOWESS",
            bg="#ddeeff",
            height=2,
            command=self.run_step11,
        )
        self.btn_run11.pack(fill="x", padx=20, pady=10)

        # Create the CANCEL button for Step 11
        self.btn_cancel11 = tk.Button(
            frame,
            text="CANCEL STEP 11",
            bg="#ffdddd",
            height=1,
            state="disabled",
            command=self.cancel_processing,
        )
        self.btn_cancel11.pack(fill="x", padx=20, pady=(0, 10))

    def run_step11(self):
        """
        Validate inputs and spawn a background thread to execute Step 11.
        """
        # Get user-specified CSV file
        input_csv = self.t11_master_csv.get()
        if not input_csv or not os.path.exists(input_csv):
            messagebox.showerror("Error", "Please select a valid master CSV file.")
            return

        # Build output CSV path by inserting suffix before .csv extension
        base, ext = os.path.splitext(input_csv)
        suffix = self.t11_suffix.get() or "_focus_lowess"
        output_csv = base + suffix + (ext or ".csv")

        # Parse LOWESS frac parameter (must be a float between 0 and 1)
        try:
            frac = float(self.t11_lowess_frac.get())
        except Exception:
            frac = 0.2

        # Parse drop rules from the text widget
        # Each line should be: WellID,ChannelName,TimePoint (comma-separated)
        raw = self.t11_drop_rules_text.get("1.0", "end").strip()
        drop_rules = []
        for line in raw.splitlines():
            line = line.strip()
            # Skip empty lines
            if not line:
                continue
            # Split by comma
            parts = [p.strip() for p in line.split(",")]
            # Each rule must have exactly 3 parts
            if len(parts) != 3:
                continue
            well, channel, t_str = parts
            try:
                # Convert time to float (might be 0, 1, 2, etc. or 0.5, 1.5, etc.)
                t_val = float(t_str)
            except ValueError:
                continue
            # Add valid rule to list
            drop_rules.append((well, channel, t_val))

        # Mark as processing and spawn background thread
        self.is_processing = True
        if hasattr(self, "btn_cancel11"):
            self.btn_cancel11.config(state="normal")
        threading.Thread(
            target=self._thread_step11,
            args=(input_csv, output_csv, frac, drop_rules),
            daemon=True,
        ).start()

    def _thread_step11(self, input_csv, output_csv, frac, drop_rules):
        """
        Background thread worker that executes Step 11: LOWESS smoothing.
        """
        # Disable the button
        self.btn_run11.config(state="disabled")
        try:
            # Call the actual Step 11 function from step11_focus_lowess.py
            summary = run_step11_focus_lowess(
                input_csv=input_csv,
                output_csv=output_csv,
                do_replace_zero=self.t11_do_replace_zero.get(),
                do_log_mean_fill=self.t11_do_log_mean.get(),
                do_lowess=self.t11_do_lowess.get(),
                lowess_frac=frac,
                drop_rules=drop_rules,
                update_ui=self.update_ui,
                is_processing=lambda: self.is_processing,
            )
            # Show results with path to output file
            messagebox.showinfo(
                "Success",
                f"Step 11 complete.\nSaved: {summary['out_path']}",
            )
        except Exception as e:
            # Show full traceback for debugging
            import traceback
            traceback.print_exc()
            messagebox.showerror("Error", str(e))
        finally:
            self.is_processing = False
            self.btn_run11.config(state="normal")
            if hasattr(self, "btn_cancel11"):
                self.btn_cancel11.config(state="disabled")

    # ------------------------------------------------------------------
    # TAB 12: INTENSITY ANALYSIS
    # ------------------------------------------------------------------

    def setup_tab12_intensity(self):
        """
        Build the UI for Step 12: Intensity analysis.
        This focuses on UI wiring; core logic will be connected later.
        """
        frame = self.tab12

        # Variables
        self.t12_root_dir = tk.StringVar()
        self.t12_target_folder = tk.StringVar(value="tilled image")
        self.t12_bact_zip_folder = tk.StringVar(value="bacteria validation")
        self.t12_drop_zip_folder = tk.StringVar(value="zip")

        # Defaults: Bacterium + Local Circle
        self.t12_bg_method = tk.IntVar(value=1)  # 1=Local, 2=Whole, 3=Grid
        self.t12_target_type = tk.IntVar(value=1)  # 1=Bact, 2=Drop

        self.t12_bg_perc = tk.StringVar(value="75")
        # UI: Signal percentile expressed as "top X% of pixels".
        # Default 25 -> internally converted to 75th percentile (top 25%),
        # matching the existing calculation semantics.
        self.t12_sig_perc = tk.StringVar(value="25")
        self.t12_min_area = tk.StringVar(value="10")

        self.t12_grid_n = tk.StringVar(value="100")
        self.t12_local_radius = tk.StringVar(value="15")
        self.t12_save_corrected = tk.BooleanVar(value=False)

        # UI Section: Paths
        lf1 = tk.LabelFrame(frame, text="Experiment & Folders", padx=10, pady=5)
        lf1.pack(fill="x", padx=10, pady=5)

        tk.Label(lf1, text="Exp Root:").grid(row=0, column=0, sticky="e")
        tk.Entry(lf1, textvariable=self.t12_root_dir, width=50).grid(
            row=0, column=1, padx=5, sticky="ew"
        )

        def browse_and_scan_t12():
            self.browse(self.t12_root_dir)
            self.populate_chips(self.t12_root_dir, self.t12_chip_frame, self.t12_chip_vars)
            self.scan_channels_t12()

        tk.Button(lf1, text="Browse", command=browse_and_scan_t12).grid(row=0, column=2)

        tk.Label(lf1, text="Image Folder:").grid(row=1, column=0, sticky="e")
        tk.Entry(lf1, textvariable=self.t12_target_folder).grid(
            row=1, column=1, sticky="w", padx=5
        )
        tk.Label(lf1, text="(e.g. 'tilled image' or 'Best Z')").grid(
            row=1, column=2, sticky="w"
        )

        tk.Label(lf1, text="Bacteria Zip:").grid(row=2, column=0, sticky="e")
        tk.Entry(lf1, textvariable=self.t12_bact_zip_folder).grid(
            row=2, column=1, sticky="w", padx=5
        )

        tk.Label(lf1, text="Droplet Zip:").grid(row=2, column=2, sticky="e")
        tk.Entry(lf1, textvariable=self.t12_drop_zip_folder, width=15).grid(
            row=2, column=3, sticky="w", padx=5
        )

        # UI Section: Analysis Configuration
        lf2 = tk.LabelFrame(frame, text="Analysis Logic", padx=10, pady=5)
        lf2.pack(fill="x", padx=10, pady=5)

        tk.Label(lf2, text="Measurement Target:").grid(row=0, column=0, sticky="e")
        target_f = tk.Frame(lf2)
        target_f.grid(row=0, column=1, sticky="w")
        # Keep references so we can enable/disable based on background method
        self.t12_target_bact_rb = ttk.Radiobutton(
            target_f, text="Bacterium", variable=self.t12_target_type, value=1
        )
        self.t12_target_bact_rb.pack(side="left", padx=5)
        self.t12_target_drop_rb = ttk.Radiobutton(
            target_f, text="Droplet", variable=self.t12_target_type, value=2
        )
        self.t12_target_drop_rb.pack(side="left", padx=5)

        tk.Label(lf2, text="Background Method:").grid(row=1, column=0, sticky="e")
        bg_f = tk.Frame(lf2)
        bg_f.grid(row=1, column=1, sticky="w")

        # Keep references to background-method radio buttons
        self.t12_bg_local_rb = ttk.Radiobutton(
            bg_f, text="Local Circle", variable=self.t12_bg_method, value=1
        )
        self.t12_bg_local_rb.pack(side="left", padx=5)
        self.t12_bg_whole_rb = ttk.Radiobutton(
            bg_f, text="Whole Droplet", variable=self.t12_bg_method, value=2
        )
        self.t12_bg_whole_rb.pack(side="left", padx=5)
        self.t12_bg_grid_rb = ttk.Radiobutton(
            bg_f, text="Grid Tile (NxN)", variable=self.t12_bg_method, value=3
        )
        self.t12_bg_grid_rb.pack(side="left", padx=5)

        # Add observers to enable/disable fields based on selection
        def on_bg_method_change(*_):
            method = self.t12_bg_method.get()
            if method == 3:  # Grid
                self.ent_grid_n.config(state="normal")
            else:
                self.ent_grid_n.config(state="disabled")

            if method == 1:  # Local
                self.ent_local_radius.config(state="normal")
                # Local Circle is only valid for Bacterium target:
                # force-select Bacterium and disable Droplet option
                self.t12_target_type.set(1)
                self.t12_target_drop_rb.config(state="disabled")
            else:
                self.ent_local_radius.config(state="disabled")
                # Re-enable Droplet option for non-local methods
                self.t12_target_drop_rb.config(state="normal")

        self.t12_bg_method.trace_add("write", on_bg_method_change)

        def on_target_type_change(*_):
            """
            Keep configuration consistent:
            - If user selects Droplet, disable Local Circle and switch to Whole Droplet.
            - If user selects Bacterium, re-enable Local Circle option.
            """
            target = self.t12_target_type.get()
            if target == 2:  # Droplet
                # Disable Local Circle and ensure a valid method is selected
                self.t12_bg_local_rb.config(state="disabled")
                if self.t12_bg_method.get() == 1:
                    # Switch to Whole Droplet by default
                    self.t12_bg_method.set(2)
            else:
                # Bacterium target: Local Circle is allowed again
                self.t12_bg_local_rb.config(state="normal")

        self.t12_target_type.trace_add("write", on_target_type_change)

        # UI Section: Settings
        lf3 = tk.LabelFrame(frame, text="Parameters & Percentiles", padx=10, pady=5)
        lf3.pack(fill="x", padx=10, pady=5)

        tk.Label(lf3, text="BG Percentile:").grid(row=0, column=0, sticky="e")
        tk.Entry(lf3, textvariable=self.t12_bg_perc, width=5).grid(
            row=0, column=1, sticky="w", padx=5
        )

        tk.Label(lf3, text="Signal Percentile:").grid(row=0, column=2, sticky="e")
        tk.Entry(lf3, textvariable=self.t12_sig_perc, width=5).grid(
            row=0, column=3, sticky="w", padx=5
        )

        tk.Label(lf3, text="Min ROI Area (px):").grid(row=0, column=4, sticky="e")
        tk.Entry(lf3, textvariable=self.t12_min_area, width=5).grid(
            row=0, column=5, sticky="w", padx=5
        )

        tk.Label(lf3, text="Grid Size (N):").grid(row=1, column=0, sticky="e")
        self.ent_grid_n = tk.Entry(lf3, textvariable=self.t12_grid_n, width=5)
        self.ent_grid_n.grid(row=1, column=1, sticky="w", padx=5)

        tk.Label(lf3, text="Local Radius (px):").grid(row=1, column=2, sticky="e")
        self.ent_local_radius = tk.Entry(lf3, textvariable=self.t12_local_radius, width=5)
        self.ent_local_radius.grid(row=1, column=3, sticky="w", padx=5)

        # Option: save background-corrected images for visual validation
        ttk.Checkbutton(
            lf3,
            text="Save corrected images (for visual QC)",
            variable=self.t12_save_corrected,
            style="Big.TCheckbutton",
        ).grid(row=2, column=0, columnspan=6, sticky="w", pady=4)

        # Initial trigger to set correct states
        on_bg_method_change()

        # UI Section: Channel Filtering (logic similar to Step 5)
        lf_ch = tk.LabelFrame(frame, text="Channel Selection", padx=10, pady=5)
        lf_ch.pack(fill="x", padx=10, pady=5)

        btn_scan = tk.Button(
            lf_ch,
            text="Refresh/Scan Channels",
            command=self.scan_channels_t12,
            bg="#f0f0f0",
        )
        btn_scan.pack(anchor="w", pady=(0, 5))

        self.t12_channel_frame = tk.Frame(lf_ch)
        self.t12_channel_frame.pack(fill="both", expand=True)
        self.t12_channel_vars = {}

        # UI Section: Chip Selection
        lf4 = tk.LabelFrame(frame, text="Chip Selection", padx=10, pady=5)
        lf4.pack(fill="both", expand=True, padx=10, pady=5)
        self.t12_chip_frame = tk.Frame(lf4, pady=5)
        self.t12_chip_frame.pack(fill="both", expand=True)
        self.populate_chips_ui_init(self.t12_chip_frame, self.t12_chip_vars)

        # Run Button
        self.btn_run12 = tk.Button(
            frame,
            text="RUN STEP 12: INTENSITY ANALYSIS",
            bg="#b3e6ff",
            height=2,
            command=self.run_step12,
        )
        self.btn_run12.pack(fill="x", padx=20, pady=10)

        # Create the CANCEL button for Step 12
        self.btn_cancel12 = tk.Button(
            frame,
            text="CANCEL STEP 12",
            bg="#ffdddd",
            height=1,
            state="disabled",
            command=self.cancel_processing,
        )
        self.btn_cancel12.pack(fill="x", padx=20, pady=(0, 10))

    def scan_channels_t12(self):
        """
        Scan experiment folder to discover available channels, using same logic as Step 5.
        """
        root_dir = self.t12_root_dir.get()
        if not root_dir or not os.path.exists(root_dir):
            return

        # Scan channels using shared helper
        found_channels = set(scan_channels(root_dir))

        # Clear and rebuild UI
        for widget in self.t12_channel_frame.winfo_children():
            widget.destroy()
        self.t12_channel_vars.clear()

        if not found_channels:
            tk.Label(self.t12_channel_frame, text="No channels found.", fg="red").pack(
                anchor="w"
            )
            return

        sorted_channels = sorted(list(found_channels))
        all_var = tk.BooleanVar(value=True)

        def toggle_all_channels():
            for v in self.t12_channel_vars.values():
                v.set(all_var.get())

        ttk.Checkbutton(
            self.t12_channel_frame,
            text="Select All",
            variable=all_var,
            command=toggle_all_channels,
            style="Big.TCheckbutton",
        ).grid(row=0, column=0, sticky="w", padx=5, pady=2)

        for i, channel in enumerate(sorted_channels):
            var = tk.BooleanVar(value=True)
            self.t12_channel_vars[channel] = var
            ttk.Checkbutton(
                self.t12_channel_frame,
                text=channel,
                variable=var,
                style="Big.TCheckbutton",
            ).grid(row=(i // 6) + 1, column=i % 6, sticky="w", padx=5)

    def run_step12(self):
        """
        Validate inputs and start a background thread for Step 12.
        Currently uses placeholder logic; computation will be wired later.
        """
        root = self.t12_root_dir.get()
        if not root or not os.path.exists(root):
            messagebox.showerror("Error", "Invalid Root Directory")
            return

        # Validation: Local Circle requires Bacterium Target
        if self.t12_bg_method.get() == 1 and self.t12_target_type.get() == 2:
            messagebox.showerror(
                "Config Error",
                "Local Circle background is only valid for Bacterium target.",
            )
            return

        chips = self.get_selected_chips(self.t12_chip_vars)
        channels = [ch for ch, v in self.t12_channel_vars.items() if v.get()]

        if not chips or not channels:
            messagebox.showwarning(
                "Warning", "Select at least one chip and one channel."
            )
            return

        self.is_processing = True
        if hasattr(self, "btn_cancel12"):
            self.btn_cancel12.config(state="normal")
        threading.Thread(
            target=self._thread_step12, args=(root, chips, channels), daemon=True
        ).start()

    def _thread_step12(self, root, chips, channels):
        """
        Background worker for Step 12.
        Calls the production intensity-analysis backend in step12_intensity.py.
        """
        self.btn_run12.config(state="disabled")
        try:
            print(
                f"Starting Step 12 on {len(chips)} chips, {len(channels)} channels..."
            )

            # Interpret GUI "Signal Percentile" as "top X%% of pixels".
            # Convert to the internal percentile used by the backend (100 - X),
            # so that a UI value of 25 still yields the 75th percentile internally.
            try:
                ui_sig_top = float(self.t12_sig_perc.get())
                internal_sig_perc = 100.0 - ui_sig_top
            except Exception:
                internal_sig_perc = 75.0

            summary = run_step12_intensity(
                root_dir=root,
                chips=chips,
                channels=channels,
                target_folder=self.t12_target_folder.get(),
                bact_zip_name=self.t12_bact_zip_folder.get(),
                drop_zip_name=self.t12_drop_zip_folder.get(),
                bg_method=self.t12_bg_method.get(),
                target_type=self.t12_target_type.get(),
                bg_perc=self.t12_bg_perc.get(),
                sig_perc=internal_sig_perc,
                min_area=self.t12_min_area.get(),
                grid_n=self.t12_grid_n.get(),
                local_radius=self.t12_local_radius.get(),
                save_corrected=self.t12_save_corrected.get(),
                update_ui=self.update_ui,
                is_processing=lambda: self.is_processing,
            )

            # Show concise summary to the user
            msg_lines = [summary.get("message", "Step 12 completed.")]
            out_paths = summary.get("output_paths") or []
            if out_paths:
                # Only show first path to keep dialog short; user can inspect folder for more
                msg_lines.append(f"Example output:\n{out_paths[0]}")

            messagebox.showinfo("Step 12: Intensity Analysis", "\n\n".join(msg_lines))
        except Exception as e:
            print(f"Error in Step 12: {e}")
            messagebox.showerror("Error", str(e))
        finally:
            self.is_processing = False
            self.btn_run12.config(state="normal")
            self.update_ui(0, "Ready")
            if hasattr(self, "btn_cancel12"):
                self.btn_cancel12.config(state="disabled")

# ============================================================================
# MAIN ENTRY POINT - Application Initialization
# ============================================================================

if __name__ == "__main__":
    # Enable multiprocessing support on Windows
    # (required when using multiprocessing in a frozen/packaged application)
    freeze_support()

    # DPI awareness on Windows (prevents blurry text on high-DPI displays)
    try:
        if os.name == "nt":
            from ctypes import windll
            windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

    # Create the root Tkinter window
    root = tk.Tk()

    # Initialize the application (creates GUI and sets up all event handlers)
    app = IntegratedPipelineApp(root)

    # Start the Tkinter event loop (keeps the GUI responsive until window is closed)
    root.mainloop()