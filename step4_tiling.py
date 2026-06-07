"""
STEP 4: TILING & STITCHING MODULE
=================================
This module is the fourth step: stitch multiple FOV images into large composite
TIFFs using stage position metadata and a tiling config. Maintained for future
students.

WHAT IT DOES: Loads tiling config (positions/frames per chip); reads TIFFs from
target folder and stage X/Y from metadata; clusters by proximity (threshold_um);
builds a canvas in microns and pastes each image; writes stitched TIFFs to
output_folder_name. Orientation: STAGE_X_IS_RIGHT, STAGE_Y_IS_UP. See
docs/STEP4_tiling.md for full documentation.
"""

import math
import os
import re
import shutil
import json

import matplotlib.pyplot as plt
import matplotlib.patches as patches
import numpy as np
import pandas as pd
import tifffile as tiff

# ------------------------------------------------------------------
# GLOBAL CONFIGURATION: COORDINATE SYSTEM
# ------------------------------------------------------------------
# These flags define how the microscope stage moves relative to the image pixels.
# Kept identical to original script to ensure correct stitching orientation.
STAGE_X_IS_RIGHT = False  # If True, increasing Stage X moves right. If False, left.
STAGE_Y_IS_UP = True  # If True, increasing Stage Y moves up. If False, down.


# ------------------------------------------------------------------
# HELPER: CONFIGURATION & METADATA
# ------------------------------------------------------------------

def load_chip_config_tiling(config_path):
    """
    Load the specific tiling configuration file.

    This file is distinct from the main experiment config. It defines:
    - 'positions per chip': How many physical locations were imaged.
    - 'frames per position': How many timepoints/z-slices (structure varies).
    """
    try:
        if config_path.endswith(".csv"):
            df = pd.read_csv(config_path)
        else:
            df = pd.read_excel(config_path)

        # Normalize headers
        df.columns = [c.strip().lower() for c in df.columns]

        config_map = {}
        for _, row in df.iterrows():
            chip_id = str(row["chip"]).strip()
            config_map[chip_id] = {
                "positions": int(row["positions per chip"]),
                "frames": int(row["frames per position"]),
                "treatment": row["treatment"],
            }
        return config_map
    except Exception as e:
        print(f"Config Load Error: {e}")
        return None


def read_image_data_tiling(filepath):
    """
    Extract spatial metadata (Center X/Y) and pixel scale from a TIFF.
    Used to calculate where this image belongs on the stitching canvas.
    """
    try:
        with tiff.TiffFile(filepath) as tif:
            info = tif.imagej_metadata.get("Info", "{}")
            if isinstance(info, bytes):
                info = info.decode("utf-8", errors="ignore")
            meta = {}
            try:
                meta = json.loads(info)
            except Exception:
                pass

            scale = float(meta.get("Calibration_X_um", 1.0))

            return {
                "path": filepath,
                "filename": os.path.basename(filepath),
                "center_x_um": float(meta.get("Stage_X_um", 0)),
                "center_y_um": float(meta.get("Stage_Y_um", 0)),
                "scale": scale,
                "h_px": tif.pages[0].shape[0],
                "w_px": tif.pages[0].shape[1],
            }
    except Exception:
        return None


# ------------------------------------------------------------------
# CORE ALGORITHM: SPATIAL CLUSTERING
# ------------------------------------------------------------------

def calculate_distance(img1, img2):
    """Euclidean distance between two image centers (in microns)."""
    return math.sqrt(
        (img1["center_x_um"] - img2["center_x_um"]) ** 2
        + (img1["center_y_um"] - img2["center_y_um"]) ** 2
    )


def cluster_images_spatially(images, threshold_um):
    """
    Group images into clusters based on spatial proximity.

    Why: A "Position" (Pos1, Pos2) usually consists of multiple images (Timepoints, Z-slices)
    at the exact same location. However, due to stage drift or restart, coordinates might vary slightly.
    This function groups images that are within `threshold_um` of each other into one "Position".

    Args:
        images (list): List of image metadata dicts.
        threshold_um (float): Max distance to consider images part of the same cluster.

    Returns:
        list of lists: [[img1, img2...], [img3, img4...]] where each sublist is a position.
    """
    clusters = []
    # Sort by X first to optimize linear search
    sorted_images = sorted(images, key=lambda x: x["center_x_um"])

    for img in sorted_images:
        matched_cluster_index = -1
        # Check if image belongs to an existing cluster
        for i, cluster in enumerate(clusters):
            for existing_img in cluster:
                dist = calculate_distance(img, existing_img)
                if dist <= threshold_um:
                    matched_cluster_index = i
                    break
            if matched_cluster_index != -1:
                break

        if matched_cluster_index != -1:
            clusters[matched_cluster_index].append(img)
        else:
            # Create new cluster
            clusters.append([img])

    # Sort clusters spatially (e.g., Left to Right) for consistent labeling (Pos1, Pos2)
    def get_cluster_centroid_x(cluster):
        return sum(i["center_x_um"] for i in cluster) / len(cluster)

    clusters.sort(key=get_cluster_centroid_x)
    return clusters


# ------------------------------------------------------------------
# HELPER: DEBUG PLOTTING
# ------------------------------------------------------------------

def plot_clustering_result(clusters, title, output_path):
    """Visualize how images were grouped into positions."""
    try:
        plt.switch_backend("Agg")
        plt.figure(figsize=(10, 8))
        cmap = plt.get_cmap("tab10")
        for i, cluster in enumerate(clusters):
            xs = [img["center_x_um"] for img in cluster]
            ys = [img["center_y_um"] for img in cluster]
            plt.scatter(
                xs,
                ys,
                color=cmap(i),
                label=f"Pos {i + 1}",
                s=60,
                alpha=0.8,
                edgecolors="k",
            )

            for img in cluster:
                plt.text(
                    img["center_x_um"],
                    img["center_y_um"],
                    img["filename"][-8:],
                    fontsize=6,
                    alpha=0.6,
                )

            cx, cy = sum(xs) / len(xs), sum(ys) / len(ys)
            plt.text(
                cx,
                cy,
                f"Pos {i + 1}",
                fontsize=12,
                ha="center",
                fontweight="bold",
                bbox=dict(
                    facecolor="white",
                    alpha=0.8,
                    edgecolor="none",
                    boxstyle="round,pad=0.3",
                ),
            )
        plt.title(title)
        plt.xlabel("Stage X (µm)")
        plt.ylabel("Stage Y (µm)")
        plt.legend()
        plt.grid(True, linestyle="--", alpha=0.5)
        plt.axis("equal")
        plt.tight_layout()
        plt.savefig(output_path, dpi=100)
        plt.close()
    except Exception as e:
        print(f"Warning: Could not save cluster plot: {e}")


def plot_canvas_debug(placed_images, canvas_w, canvas_h, title, output_path):
    """Visualize the final stitched canvas layout."""
    try:
        plt.switch_backend("Agg")
        fig, ax = plt.subplots(figsize=(12, 10))

        # Draw Canvas Boundary
        canvas_rect = patches.Rectangle(
            (0, 0),
            canvas_w,
            canvas_h,
            linewidth=2,
            edgecolor="black",
            facecolor="none",
            label="Canvas",
        )
        ax.add_patch(canvas_rect)

        # Draw each image placement
        for item in placed_images:
            x, y, w, h = item["rect"]
            filename = item["name"]
            rect = patches.Rectangle(
                (x, y),
                w,
                h,
                linewidth=1,
                edgecolor="blue",
                facecolor="cyan",
                alpha=0.2,
            )
            ax.add_patch(rect)
            cx = x + w / 2
            cy = y + h / 2
            ax.text(
                cx,
                cy,
                filename,
                ha="center",
                va="center",
                fontsize=6,
                color="darkblue",
            )

        ax.set_title(f"Canvas Layout (Pixels): {title}")
        ax.set_xlabel("Pixels X")
        ax.set_ylabel("Pixels Y")
        ax.set_xlim(-100, canvas_w + 100)
        ax.set_ylim(canvas_h + 100, -100)  # Invert Y for image coordinates
        plt.tight_layout()
        plt.savefig(output_path, dpi=100)
        plt.close()

    except Exception as e:
        print(f"      ⚠️ Could not save debug canvas plot: {e}")


# ------------------------------------------------------------------
# CORE ALGORITHM: STITCHING
# ------------------------------------------------------------------

def stitch_images_by_coordinates(images, output_name, debug_plot_path=None):
    """
    Stitch a set of images into a single large image based on stage coordinates.

    Logic:
    1. Calculate physical bounds (Left, Right, Top, Bottom in microns) for every image.
    2. Determine global bounding box (Total Width/Height in microns).
    3. Create a blank numpy array (Canvas) large enough to hold the result.
    4. Iterate through images, convert their micron coordinates to pixel offsets relative
       to the top-left of the bounding box, and paste them.

    Args:
        images (list): Metadata dicts.
        output_name (str): Name for debug plot title.
        debug_plot_path (str): Path to save debug plot.

    Returns:
        np.array: The stitched image array (uint16).
    """
    if not images:
        return None

    # 1. Calculate Physical Bounds for each image
    for img in images:
        w_um = img["w_px"] * img["scale"]
        h_um = img["h_px"] * img["scale"]

        img["left_um"] = img["center_x_um"] - (w_um / 2)
        img["right_um"] = img["center_x_um"] + (w_um / 2)

        # Handle Y-axis direction (Microscope dependent)
        if STAGE_Y_IS_UP:
            img["top_um"] = img["center_y_um"] + (h_um / 2)
            img["bottom_um"] = img["center_y_um"] - (h_um / 2)
        else:
            img["top_um"] = img["center_y_um"] - (h_um / 2)
            img["bottom_um"] = img["center_y_um"] + (h_um / 2)

    # 2. Determine Global Canvas Dimensions
    min_x = min(i["left_um"] for i in images)
    max_x = max(i["right_um"] for i in images)

    if STAGE_Y_IS_UP:
        max_y = max(i["top_um"] for i in images)
        min_y = min(i["bottom_um"] for i in images)
        total_h_um = max_y - min_y
    else:
        min_y = min(i["top_um"] for i in images)
        max_y = max(i["bottom_um"] for i in images)
        total_h_um = max_y - min_y

    total_w_um = max_x - min_x
    scale = images[0]["scale"]

    # Convert microns to pixels
    canvas_w = int(np.ceil(total_w_um / scale))
    canvas_h = int(np.ceil(total_h_um / scale))

    # 3. Create Canvas
    # Add small padding (+10) to prevent index-out-of-bounds due to rounding
    canvas = np.zeros((canvas_h + 10, canvas_w + 10), dtype=np.uint16)
    placed_debug_info = []

    # 4. Paste Images
    for img in images:
        try:
            # Calculate pixel offsets relative to Top-Left (0,0)
            if STAGE_X_IS_RIGHT:
                x_px = int((img["left_um"] - min_x) / scale)
            else:
                x_px = int((max_x - img["right_um"]) / scale)

            if STAGE_Y_IS_UP:
                y_px = int((max_y - img["top_um"]) / scale)
            else:
                y_px = int((img["top_um"] - min_y) / scale)

            x_px = max(0, x_px)
            y_px = max(0, y_px)

            # Read image data
            data = tiff.imread(img["path"])
            if data.ndim == 3 and data.shape[0] == 1:
                data = data[0]

            h_img, w_img = data.shape

            # PASTE!
            canvas[y_px: y_px + h_img, x_px: x_px + w_img] = data

            placed_debug_info.append(
                {"rect": (x_px, y_px, w_img, h_img), "name": img["filename"]}
            )

        except Exception as e:
            print(f"    ❌ Error pasting {img['filename']}: {e}")

    # Crop off the safety padding
    canvas = canvas[:canvas_h, :canvas_w]

    if debug_plot_path:
        plot_canvas_debug(
            placed_debug_info, canvas_w, canvas_h, output_name, debug_plot_path
        )

    return canvas


# ------------------------------------------------------------------
# MAIN PIPELINE FUNCTION: STEP 4
# ------------------------------------------------------------------

def run_step4_tiling(
        root_dir: str,
        config_path: str,
        target_chips,
        target_folder: str,
        output_folder_name: str,
        threshold_um: float,
        update_ui,
        is_processing,
):
    """
    Core logic for Step 4: Tiling & stitching.

    Mirrors IntegratedPipelineApp._thread_step4 but without Tkinter.
    """
    print("--- Starting Step 4: Tiling (Standalone Logic) ---")
    config_map = load_chip_config_tiling(config_path)
    if not config_map:
        print("Failed to load config map.")
        return {"processed": 0, "message": "Failed to load config map."}

    print(f"Loaded config for {len(config_map)} chips.")
    total_chips = len(target_chips)
    processed_chips = 0

    for i, chip_folder_name in enumerate(target_chips):
        if not is_processing():
            break

        chip_path = os.path.join(root_dir, chip_folder_name)

        # Config key handling mirrors original behavior
        config_key = chip_folder_name

        if config_key not in config_map:
            print(f"Skipping {chip_folder_name}: Not in config file (Key: {config_key}).")
            continue

        config = config_map[config_key]
        expected_pos = config["positions"]
        expected_frames = config["frames"]
        print(
            f"Processing {chip_folder_name} | Config: {expected_pos} Pos, {expected_frames} Frames"
        )
        if update_ui:
            update_ui(
                (i / total_chips) * 100,
                f"Tiling {chip_folder_name}...",
            )

        # Find folders containing images (e.g., "Best Z")
        valid_image_dirs = []
        for root, dirs, files in os.walk(chip_path):
            if os.path.basename(root) != target_folder:
                continue
            has_tiff = any(f.lower().endswith((".tif", ".tiff")) for f in files)
            if has_tiff:
                valid_image_dirs.append(root)

        if not valid_image_dirs:
            print(f"   No '{target_folder}' folders found in {chip_folder_name}.")
            continue

        # Process each valid folder
        for images_path in valid_image_dirs:
            if not is_processing():
                break
            rel_name = os.path.relpath(images_path, chip_path)
            print(f"   Image Set: {rel_name}")

            all_files = [
                os.path.join(images_path, f)
                for f in os.listdir(images_path)
                if f.lower().endswith((".tif", ".tiff"))
            ]

            # ----------------------------------------------------------------
            # GROUPING LOGIC
            # ----------------------------------------------------------------
            # We must group images by Time AND by any Suffix/Stem to keep duplicates separate.
            # Filenames usually look like: Chip_Treat_T=0_OriginalName_Pos001_Suffix.tif
            # We want to stitch together Pos001, Pos002... that share the same T and Suffix.

            image_groups = {}
            for full_path in all_files:
                fname = os.path.basename(full_path)

                # Extract T value for sorting
                match_t = re.search(r"[tT]=(\d+)", fname)
                t_val = int(match_t.group(1)) if match_t else -1

                # Create a "Group Key" by masking the Position index.
                # Regex finds "_Pos" followed by digits and replaces it with "_PosXXX".
                # This treats "FileA_Pos001.tif" and "FileA_Pos002.tif" as identical keys,
                # but "FileA_Pos001_1.tif" (suffix) becomes "FileA_PosXXX_1.tif", which is distinct.
                group_key_name = re.sub(r"_Pos\d+", "_PosXXX", fname)

                # Use tuple (T, GroupKeyName) as dict key
                master_key = (t_val, group_key_name)

                if master_key not in image_groups:
                    image_groups[master_key] = []
                image_groups[master_key].append(full_path)

            if not image_groups:
                print("      Could not group images (No T=... or Pos... found).")
                continue

            parent_channel_dir = os.path.dirname(images_path)
            output_dir = os.path.join(parent_channel_dir, output_folder_name)
            os.makedirs(output_dir, exist_ok=True)

            # Sort groups by T, then by Name
            sorted_groups = sorted(image_groups.items(), key=lambda x: x[0])

            # Process each group
            for (t_val, group_key_name), file_paths in sorted_groups:
                if not is_processing():
                    break

                # Generate clean base name for output file
                # Remove the placeholder and extension
                base_name = group_key_name.replace("_PosXXX", "")
                base_name = os.path.splitext(base_name)[0]

                # Explicitly remove "_BestZ" artifact if present (case-insensitive)
                base_name = re.sub(r"_BestZ", "", base_name, flags=re.IGNORECASE)

                # Clean up double underscores if masking created them
                base_name = base_name.replace("__", "_").strip("_")

                images_meta = []
                for fp in file_paths:
                    m = read_image_data_tiling(fp)
                    if m:
                        images_meta.append(m)

                if not images_meta:
                    continue

                # SCENARIO 1: Single Position, Multi Frame -> Simple Stitching (Grid)
                if expected_pos == 1 and expected_frames > 1:
                    print(
                        f"      Time T={t_val}: Stitching {len(images_meta)} frames -> {base_name}.tif"
                    )
                    plot_name = f"GridDebug_{base_name}_T={t_val}.png"
                    plot_path = os.path.join(output_dir, plot_name)
                    stitched = stitch_images_by_coordinates(
                        images_meta, base_name, debug_plot_path=plot_path
                    )
                    if stitched is not None:
                        tiff.imwrite(os.path.join(output_dir, f"{base_name}.tif"), stitched)

                # SCENARIO 2: Multi Position -> Cluster, then Stitch each cluster
                elif expected_pos > 1:
                    print(
                        f"      Time T={t_val}: Clustering {len(images_meta)} frames ({base_name})..."
                    )
                    clusters = cluster_images_spatially(images_meta, threshold_um)

                    if len(clusters) != expected_pos:
                        print(
                            f"      ❌ MISMATCH: {base_name}. Expected {expected_pos} Pos, "
                            f"found {len(clusters)}."
                        )
                        continue

                    # Debug Plot
                    safe_name = rel_name.replace(os.sep, "_")
                    plot_name = f"ClusterMap_{base_name}_T={t_val}.png"
                    plot_clustering_result(
                        clusters,
                        f"{chip_folder_name} - {base_name}",
                        os.path.join(output_dir, plot_name),
                    )

                    # Stitch each position
                    for k, cluster in enumerate(clusters):
                        pos_label = k + 1
                        save_name = f"{base_name}_Pos{pos_label}.tif"
                        debug_name = (
                            f"GridDebug_{base_name}_Pos{pos_label}_T={t_val}.png"
                        )
                        debug_path = os.path.join(output_dir, debug_name)
                        stitched = stitch_images_by_coordinates(
                            cluster, save_name, debug_plot_path=debug_path
                        )
                        if stitched is not None:
                            tiff.imwrite(os.path.join(output_dir, save_name), stitched)

                # SCENARIO 3: Single Position, Single Frame -> Just Copy
                elif expected_pos == 1 and expected_frames == 1:
                    print(
                        f"      Time T={t_val}: Copying -> {base_name}.tif (Scenario 1)"
                    )
                    src_path = images_meta[0]["path"]
                    dst_path = os.path.join(output_dir, f"{base_name}.tif")
                    try:
                        shutil.copy2(src_path, dst_path)
                    except Exception as e:
                        print(f"      ❌ Error copying file: {e}")

        processed_chips += 1

    msg = f"Step 4 Complete. Processed {processed_chips} chips."
    print(msg)
    if update_ui:
        update_ui(100, "Step 4 Complete!")

    return {"processed_chips": processed_chips, "message": msg}


if __name__ == "__main__":
    # ------------------------------------------------------------------
    # Standalone runner for Step 4 (for IDE Run button)
    # Edit these values before running from PyCharm.
    # ------------------------------------------------------------------
    ROOT_DIR = r"Z:\path\to\experiment_root"
    CONFIG_PATH = r"Z:\path\to\tiling_config.xlsx"
    TARGET_CHIPS = ["C1", "C2"]
    TARGET_FOLDER = "Best Z"
    OUTPUT_FOLDER_NAME = "tilled image"
    THRESHOLD_UM = 1500.0


    def _cli_update_ui(progress, status):
        print(f"[{progress:5.1f}%] {status}")


    def _cli_is_processing():
        return True


    summary = run_step4_tiling(
        root_dir=ROOT_DIR,
        config_path=CONFIG_PATH,
        target_chips=TARGET_CHIPS,
        target_folder=TARGET_FOLDER,
        output_folder_name=OUTPUT_FOLDER_NAME,
        threshold_um=THRESHOLD_UM,
        update_ui=_cli_update_ui,
        is_processing=_cli_is_processing,
    )
    print(summary["message"])