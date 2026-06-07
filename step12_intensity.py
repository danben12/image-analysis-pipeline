"""
STEP 12 - Intensity Analysis (Optimized)
========================================

This module performs background-corrected fluorescence intensity measurement
per ROI (bacterium or droplet) over time. It was written as part of an M.Sc.
microscopy pipeline and is maintained for future students.

WHAT IT DOES (high level):
- Reads TIFF images (one per timepoint/channel) and ROI ZIPs (ImageJ format).
- For each ROI, extracts pixel values, computes a background value (using one
  of three methods: Local Circle, Whole Droplet, or Grid Tile), subtracts
  background, and reports a "corrected intensity" (signal).
- Writes one CSV per (chip, channel) with columns: chip, channel, time,
  BG_Method, Target_Type, Droplet_ID, roi id, roi area, Background_Value,
  Corrected_Intensity.
- Optionally saves a corrected TIFF per input image for visual QC.

SPEED OPTIMIZATIONS (so you know why the code is structured this way):
- STRtree (Shapely): fast spatial queries to find "which droplet contains
  this bacterium?" without checking every droplet.
- Bounding-box slicing: when applying background subtraction to the
  corrected image, we only modify pixels inside the polygon's bounding box,
  not the whole image (avoids huge full-frame masks).
- Grid method: for method 3, we pre-calculate background for all grid tiles
  once per image, then reuse that cache for every ROI in that image.
- Whole-droplet cache: for method 2, we compute each droplet's background
  once per image and reuse it for all bacteria in that droplet.

ENTRY POINT:
- Called from the GUI: main_gui.py runs this in a background thread and
  passes update_ui and is_processing for progress and cancel support.
- Standalone: run the file directly; the block at the bottom (if __name__
  == "__main__") uses example paths — edit them and run in an IDE.

Detailed algorithm and parameter descriptions: see docs/STEP12_intensity.md.
"""

import os
import math
import glob
import re
from typing import Callable, Dict, List, Optional, Tuple, Set

import numpy as np
import pandas as pd
import cv2
import tifffile
import roifile
from shapely.geometry import Polygon, MultiPolygon, GeometryCollection
from shapely.strtree import STRtree
from shapely.prepared import prep

# -----------------------------------------------------------------------------
# Imports: numpy/pandas for arrays and tables; cv2 for fillPoly (mask drawing);
# tifffile for reading/writing TIFFs; roifile for ImageJ .roi format; shapely
# for polygons and spatial index (STRtree) and prepared geometries (fast
# contains() checks).
# -----------------------------------------------------------------------------


# ============================================================================
# SECTION: Helper functions — ROI loading and geometry
# ============================================================================
# These functions are used to load ROIs from ZIP files, build the droplet
# spatial index, draw polygon masks, and extract pixel values from images.
# They do not depend on the main orchestration logic.
# ============================================================================

def load_rois_map(zip_path: str, context: str = "ROI") -> Dict[str, np.ndarray]:
    """
    Read an ImageJ ROI ZIP file and return a dictionary mapping each ROI name
    to its vertex coordinates as an (N, 2) array of integers.

    Used for both bacteria ROIs (one ZIP per timepoint) and, in principle,
    any other ROI set. 'context' is only used in print messages (e.g. "Bacteria").
    Returns an empty dict if the file is missing or unreadable; malformed
    individual .roi entries are skipped silently.
    """
    print(f"   Reading {context} from {os.path.basename(zip_path)}...")
    if not os.path.exists(zip_path):
        print(f"   ❌ File not found: {zip_path}")
        return {}

    roi_map: Dict[str, np.ndarray] = {}
    try:
        import zipfile

        with zipfile.ZipFile(zip_path, "r") as z:
            for f in z.namelist():
                if not f.endswith(".roi"):
                    continue
                try:
                    # roifile reads ImageJ's binary .roi format; coordinates() returns
                    # (x,y) pairs. We need at least 3 points to form a polygon.
                    roi = roifile.ImagejRoi.frombytes(z.read(f))
                    coords = roi.coordinates()
                    if coords is not None and len(coords) > 2:
                        name = os.path.splitext(f)[0]
                        roi_map[name] = np.array(coords, dtype=np.int32)
                except Exception:
                    # Skip malformed ROI silently so one bad entry doesn't break the whole zip
                    pass
    except Exception as e:
        print(f"   ❌ Error reading ROI zip: {e}")
        return {}

    return roi_map


def build_droplet_db(
    zip_path: str,
) -> Tuple[Optional[STRtree], Optional[List], Optional[List[Polygon]], Optional[List[str]]]:
    """
    Build a "droplet database" from a single ZIP containing one .roi per droplet.

    Returns a 4-tuple:
        tree: STRtree — spatial index so we can quickly query "which droplet
             contains this point?" (used for linking each bacterium to its parent droplet).
        prepared_polys: list of prepared Shapely geometries — prep() speeds up
             repeated contains() checks on the same polygon.
        droplet_polys: list of Shapely Polygon objects (same order as names).
        droplet_names: list of ROI names (from .roi filenames without extension).

    If the file is missing or contains no valid polygons, returns (None, None, None, None).
    The same droplet set is typically used for all timepoints in a chip/channel.
    """
    print(f"   Building Droplet Database for {os.path.basename(zip_path)}...")
    if not os.path.exists(zip_path):
        print(f"   ❌ Droplet ROI zip not found: {zip_path}")
        return None, None, None, None

    droplet_polys: List[Polygon] = []
    droplet_names: List[str] = []

    try:
        import zipfile

        with zipfile.ZipFile(zip_path, "r") as z:
            for f in z.namelist():
                if not f.endswith(".roi"):
                    continue
                try:
                    roi = roifile.ImagejRoi.frombytes(z.read(f))
                    coords = roi.coordinates()
                    if coords is not None and len(coords) > 2:
                        poly = Polygon(coords)
                        if poly.is_valid:
                            droplet_polys.append(poly)
                            droplet_names.append(os.path.splitext(f)[0])
                except Exception:
                    # Ignore malformed ROI
                    pass
    except Exception as e:
        print(f"   ❌ Error reading droplet ROI zip: {e}")
        return None, None, None, None

    if not droplet_polys:
        print("   ❌ No valid droplet ROIs found.")
        return None, None, None, None

    # prep() makes repeated contains() calls much faster; STRtree enables
    # query(point) to get candidate polygons without iterating all droplets.
    prepared_polys = [prep(p) for p in droplet_polys]
    tree = STRtree(droplet_polys)
    return tree, prepared_polys, droplet_polys, droplet_names


def draw_poly_mask(shape: Tuple[int, int], poly, offset=(0, 0)) -> np.ndarray:
    """
    Convert a Shapely polygon (or MultiPolygon/GeometryCollection) into a
    binary numpy mask of the given shape. Pixels inside the polygon are 1,
    outside 0. 'offset' (ox, oy) shifts polygon coordinates so they align
    with a cropped tile (e.g. we pass the tile shape and offset = (minx, miny)
    of the crop). Used for both extracting pixels and for applying correction
    in a small region instead of the full image.
    """
    mask = np.zeros(shape, dtype=np.uint8)
    ox, oy = offset

    def draw_part(geom):
        if geom.is_empty:
            return
        if isinstance(geom, Polygon):
            if hasattr(geom, "exterior") and geom.exterior:
                coords = np.array(geom.exterior.coords, dtype=np.int32) - np.array(
                    [ox, oy]
                )
                cv2.fillPoly(mask, [coords.astype(np.int32)], 1)
                for interior in geom.interiors:
                    hole = np.array(interior.coords, dtype=np.int32) - np.array(
                        [ox, oy]
                    )
                    cv2.fillPoly(mask, [hole.astype(np.int32)], 0)
        elif isinstance(geom, (MultiPolygon, GeometryCollection)):
            for p in geom.geoms:
                draw_part(p)

    draw_part(poly)
    return mask


def get_pixels_from_poly(image: np.ndarray, poly: Polygon) -> np.ndarray:
    """
    Extract all pixel values from 'image' that lie inside the polygon 'poly'.
    Returns a 1D array of values (for use in percentile/mean calculations).

    Optimization: we only work on the bounding box of the polygon (slice the
    image to that rectangle), then draw the polygon mask in that small region
    and index tile[mask==1]. This avoids creating a full-image-sized mask.
    """
    if poly.is_empty:
        return np.array([])

    minx, miny, maxx, maxy = poly.bounds
    # Clamp to image bounds; +1 because bounds are inclusive max
    minx, miny = max(0, int(minx)), max(0, int(miny))
    maxx, maxy = min(image.shape[1], int(maxx) + 1), min(image.shape[0], int(maxy) + 1)

    tile = image[miny:maxy, minx:maxx]
    if tile.size == 0:
        return np.array([])

    mask = draw_poly_mask(tile.shape, poly, offset=(minx, miny))
    return tile[mask == 1]


def calculate_bg_and_signal(
    target_pixels: np.ndarray,
    bg_pixels: np.ndarray,
    bg_percentile: float,
    signal_percentile: float,
) -> Tuple[float, float]:
    """
    Compute background value and corrected signal from raw pixel arrays.

    Steps:
    1. Background value = mean of all bg_pixels that are <= the bg_percentile
       threshold (e.g. 75 means "mean of the darker 75% of background pixels").
    2. Subtract this background from every target pixel; clip to non-negative.
    3. Signal = mean of corrected target pixels that are >= the signal_percentile
       threshold (e.g. 75 means "mean of the top 25% brightest corrected pixels").

    Returns (background_value, signal_value). Returns (nan, nan) if either
    array is empty.
    """
    if bg_pixels.size == 0 or target_pixels.size == 0:
        return float("nan"), float("nan")

    # Background
    limit = np.percentile(bg_pixels, bg_percentile)
    bg_selection = bg_pixels[bg_pixels <= limit]
    bg_val = bg_selection.mean() if bg_selection.size > 0 else float(limit)

    # Correction & Signal
    corrected = target_pixels.astype(np.float32) - bg_val
    corrected = np.clip(corrected, 0, None)

    thresh = np.percentile(corrected, signal_percentile)
    top = corrected[corrected >= thresh]
    signal_val = top.mean() if top.size > 0 else float("nan")

    return float(bg_val), float(signal_val)


def calculate_signal_with_fixed_bg(
    target_pixels: np.ndarray,
    bg_val: float,
    signal_percentile: float,
) -> float:
    """
    Same signal calculation as in calculate_bg_and_signal, but using an
    already-computed background value (no bg_pixels needed). Used when we
    have cached the background (e.g. Whole Droplet: one value per droplet per
    image; Grid: one value per tile). Returns nan if target_pixels is empty
    or bg_val is nan.
    """
    if target_pixels.size == 0 or math.isnan(bg_val):
        return float("nan")

    corrected = target_pixels.astype(np.float32) - bg_val
    corrected = np.clip(corrected, 0, None)

    thresh = np.percentile(corrected, signal_percentile)
    top = corrected[corrected >= thresh]
    signal_val = top.mean() if top.size > 0 else float("nan")

    return float(signal_val)


def get_padded_image_and_grid(
    img: np.ndarray, n_grid: int
) -> Tuple[np.ndarray, int, int]:
    """
    Pad the image (reflect mode) so that its height and width are each
    divisible into exactly n_grid tiles. Returns (padded_image, tile_h, tile_w)
    so that each tile has shape (tile_h, tile_w). Used only for Grid background
    method (bg_method == 3).
    """
    img_h, img_w = img.shape
    tile_h = math.ceil(img_h / n_grid)
    tile_w = math.ceil(img_w / n_grid)
    pad_h = (tile_h * n_grid) - img_h
    pad_w = (tile_w * n_grid) - img_w
    padded_img = np.pad(img, ((0, pad_h), (0, pad_w)), mode="reflect")
    return padded_img, tile_h, tile_w


def apply_correction_fast(image: np.ndarray, poly, value: float):
    """
    Subtract 'value' from 'image' only inside the polygon 'poly'. Modifies
    'image' in place. We work only on the bounding-box slice of the image
    and draw a small mask there, so this is much faster than building a
    full-image mask. Used when building the "corrected" visualization TIFF
    (save_corrected=True).
    """
    if poly.is_empty:
        return

    # 1. Get integer bounding box
    img_h, img_w = image.shape
    minx, miny, maxx, maxy = poly.bounds
    minx, miny = max(0, int(minx)), max(0, int(miny))
    maxx, maxy = min(img_w, int(maxx) + 1), min(img_h, int(maxy) + 1)

    # 2. Slice the image
    roi_h, roi_w = maxy - miny, maxx - minx
    if roi_h <= 0 or roi_w <= 0:
        return

    roi_slice = image[miny:maxy, minx:maxx]

    # 3. Create mask for the slice (small mask)
    mask = draw_poly_mask((roi_h, roi_w), poly, offset=(minx, miny))

    # 4. Apply correction to the view (modifies original image)
    roi_slice[mask == 1] -= value


# ============================================================================
# SECTION: Core per-image analysis
# ============================================================================
# analyze_targets_for_image runs the full intensity logic for one TIFF: load
# targets (bacteria or droplets), compute background per ROI (with method-specific
# optimizations), compute corrected intensity, and optionally update the
# corrected_img for saving later. Called once per image from run_step12_intensity.
# ============================================================================

def analyze_targets_for_image(
    img: np.ndarray,
    chip_name: str,
    channel_name: str,
    time_value,
    timepoint_key: str,
    droplet_db: Tuple[STRtree, List, List[Polygon], List[str]],
    bact_zip_path: Optional[str],
    bg_method: int,
    target_type: int,
    bg_percentile: float,
    signal_percentile: float,
    min_roi_area_px: float,
    grid_n: int,
    local_radius_px: float,
    corrected_img: Optional[np.ndarray] = None,
    save_corrected: bool = False,
) -> List[Dict]:
    """
    Run intensity analysis on a single image. Returns a list of dicts, each
    one row for the CSV (chip, channel, time, BG_Method, Target_Type,
    Droplet_ID, roi id, roi area, Background_Value, Corrected_Intensity).
    'corrected_img' is a float32 copy of the image; if save_corrected is True,
    we subtract background in-place in this array (method-dependent) so the
    caller can save it as a TIFF for QC.
    """
    d_tree, d_prep, d_polys, d_names = droplet_db
    if d_tree is None or d_prep is None or d_polys is None or d_names is None:
        print("   ❌ Droplet DB not initialized. Skipping image.")
        return []

    # Local Circle background is defined as "circle around target ∩ droplet";
    # for Droplet target there is no meaningful "parent droplet", so this combo is invalid.
    if bg_method == 1 and target_type == 2:
        print(
            "   ⛔ CONFIG ERROR: Local Circle background is only valid for Bacterium target."
        )
        return []

    targets: Dict[str, np.ndarray] = {}

    # Decide what we measure: each bacterium ROI (from bacteria ZIP) or each droplet (from droplet DB)
    if target_type == 1:
        # Bacterium target requires bacteria ROIs
        if not bact_zip_path or not os.path.exists(bact_zip_path):
            print("   ⚠️ Bacteria ROI zip missing for this image. Skipping.")
            return []
        print("   Target: BACTERIUM (using bacteria ROIs)")
        targets = load_rois_map(bact_zip_path, context="Bacteria")
    else:
        # Droplet target: use droplet polygons themselves
        print("   Target: DROPLET (using droplet ROIs)")
        targets = {
            name: np.array(poly.exterior.coords, dtype=np.int32)
            for name, poly in zip(d_names, d_polys)
        }

    if not targets:
        print("   ⚠️ No target ROIs found. Skipping image.")
        return []

    # For Grid method we precompute background for every tile once; for Whole
    # Droplet we cache per-droplet background so we don't recompute for each bacterium.
    padded_img = None
    tile_h, tile_w = 0, 0
    tile_bg_cache: Dict[Tuple[int, int], float] = {}

    if bg_method == 3:
        # Pre-pass: compute background value for each grid tile and optionally
        # apply it to corrected_img so the visualization is ready when we loop ROIs.
        print(f"   Background: GRID TILE ({grid_n}x{grid_n}) - Pre-calculating all tiles...")
        padded_img, tile_h, tile_w = get_padded_image_and_grid(img, grid_n)

        # PRE-CALCULATION PASS: iterate every tile in the grid
        rows, cols = grid_n, grid_n
        img_h, img_w = img.shape

        for r in range(rows):
            for c in range(cols):
                y1 = r * tile_h
                y2 = (r + 1) * tile_h
                x1 = c * tile_w
                x2 = (c + 1) * tile_w

                bg_tile = padded_img[y1:y2, x1:x2]
                # Same logic as elsewhere: background = mean of pixels <= bg_percentile
                val = 0.0
                if bg_tile.size > 0:
                    limit = np.percentile(bg_tile, bg_percentile)
                    bg_sel = bg_tile[bg_tile <= limit]
                    val = bg_sel.mean() if bg_sel.size > 0 else float(limit)

                tile_bg_cache[(r, c)] = float(val)

                # If we're saving a corrected image, subtract this tile's background
                # from the corresponding region of the original image (padded coords
                # mapped back to original image bounds).
                if save_corrected and corrected_img is not None:
                     # Map padded coordinates back to original image
                     y1c = max(0, y1)
                     y2c = min(img_h, y2)
                     x1c = max(0, x1)
                     x2c = min(img_w, x2)

                     if y2c > y1c and x2c > x1c:
                         corrected_img[y1c:y2c, x1c:x2c] -= val

    results: List[Dict] = []

    # Whole Droplet: we compute each droplet's background once and reuse for all bacteria in it
    droplet_bg_cache: Dict[str, float] = {}
    # For corrected image we only subtract each droplet's background once (avoid double-subtract)
    processed_droplets: Set[str] = set()

    # Loop over every target ROI (bacterium or droplet)
    for t_name, t_coords in targets.items():
        t_poly = Polygon(t_coords)
        if not t_poly.is_valid:
            continue
        if t_poly.area < min_roi_area_px:
            continue

        t_centroid = t_poly.centroid

        # Find which droplet contains this target (required for background and for Droplet_ID)
        droplet_idx = None
        candidates = d_tree.query(t_centroid)
        for i in candidates:
            if d_prep[i].contains(t_centroid):
                droplet_idx = i
                break

        if droplet_idx is None:
            continue

        droplet_poly = d_polys[droplet_idx]
        droplet_name = d_names[droplet_idx]

        # Target pixels
        target_pixels = get_pixels_from_poly(img, t_poly)
        if target_pixels.size == 0:
            continue

        # Define background region and get background pixels (or use cached value)
        bg_pixels = np.array([])
        bg_source_desc = ""
        bg_geom = None  # Used when applying correction to corrected_img (method 1 and 2)

        if bg_method == 1:
            # Local Circle: circle around target centroid, clipped to parent droplet
            search_circle = t_centroid.buffer(local_radius_px)
            bg_poly = search_circle.intersection(droplet_poly)
            if not bg_poly.is_empty:
                bg_pixels = get_pixels_from_poly(img, bg_poly)
            bg_source_desc = "Local_Circle"
            bg_geom = bg_poly

        elif bg_method == 2:
            # Whole Droplet: background = all pixels inside the parent droplet
            # Fast path: if we already have this droplet's background for this image, reuse it
            if droplet_name in droplet_bg_cache:
                bg_val = droplet_bg_cache[droplet_name]
                bg_source_desc = "Whole_Droplet"
                signal_val = calculate_signal_with_fixed_bg(
                    target_pixels, bg_val, signal_percentile
                )
                if math.isnan(bg_val) or math.isnan(signal_val):
                    continue

                # Append result immediately and continue loop
                results.append({
                    "chip": chip_name,
                    "channel": channel_name,
                    "time": time_value,
                    "BG_Method": bg_source_desc,
                    "Target_Type": "Bacterium" if target_type == 1 else "Droplet",
                    "Droplet_ID": droplet_name,
                    "bacteria_roi_id" if target_type == 1 else "droplet_roi_id": t_name,
                    "bacteria_roi_px" if target_type == 1 else "droplet_roi_px": round(t_poly.area, 1),
                    "Background_Value": round(bg_val, 2),
                    "Corrected_Intensity": round(signal_val, 2),
                })
                continue
            else:
                bg_pixels = get_pixels_from_poly(img, droplet_poly)
                bg_source_desc = "Whole_Droplet"
                bg_geom = droplet_poly

        elif bg_method == 3:
            # Grid Tile: which tile contains this ROI's centroid? Use that tile's precomputed background.
            rows, cols = grid_n, grid_n
            r_idx = min(int(t_centroid.y // tile_h), rows - 1)
            c_idx = min(int(t_centroid.x // tile_w), cols - 1)

            # Background for this tile was computed in the pre-pass above
            bg_val = tile_bg_cache.get((r_idx, c_idx), 0.0)

            # Calculate signal directly
            signal_val = calculate_signal_with_fixed_bg(
                target_pixels, bg_val, signal_percentile
            )

            if math.isnan(bg_val) or math.isnan(signal_val):
                continue

            results.append({
                "chip": chip_name,
                "channel": channel_name,
                "time": time_value,
                "BG_Method": f"Grid_{rows}x{cols}",
                "Target_Type": "Bacterium" if target_type == 1 else "Droplet",
                "Droplet_ID": droplet_name,
                "bacteria_roi_id" if target_type == 1 else "droplet_roi_id": t_name,
                "bacteria_roi_px" if target_type == 1 else "droplet_roi_px": round(t_poly.area, 1),
                "Background_Value": round(bg_val, 2),
                "Corrected_Intensity": round(signal_val, 2),
            })
            continue

        # For method 1 or 2 we didn't use a cached background; compute from bg_pixels now
        if bg_pixels.size == 0:
            continue

        bg_val, signal_val = calculate_bg_and_signal(
            target_pixels, bg_pixels, bg_percentile, signal_percentile
        )

        if math.isnan(bg_val) or math.isnan(signal_val):
            continue

        # Update the corrected visualization image (in-place) so the user can save it as TIFF
        if save_corrected and corrected_img is not None:
            img_h, img_w = corrected_img.shape

            if bg_method == 1 and bg_geom is not None:
                # Local Circle: subtract bg_val only inside the circle∩droplet region
                try:
                    apply_correction_fast(corrected_img, bg_geom, bg_val)
                except Exception:
                    pass

            elif bg_method == 2:
                # Whole Droplet: subtract bg_val inside the droplet; only once per droplet
                droplet_bg_cache[droplet_name] = bg_val
                if droplet_name not in processed_droplets and bg_geom is not None:
                    try:
                        apply_correction_fast(corrected_img, bg_geom, bg_val)
                        processed_droplets.add(droplet_name)
                    except Exception:
                        pass

            # Method 3 (Grid) correction was already applied in the grid pre-pass above.

            if bg_method == 2:
                droplet_bg_cache[droplet_name] = bg_val
        else:
            # Not saving corrected image; still cache Whole Droplet background for later ROIs in same droplet
            if bg_method == 2:
                droplet_bg_cache[droplet_name] = bg_val

        results.append({
            "chip": chip_name,
            "channel": channel_name,
            "time": time_value,
            "BG_Method": bg_source_desc,
            "Target_Type": "Bacterium" if target_type == 1 else "Droplet",
            "Droplet_ID": droplet_name,
            "bacteria_roi_id" if target_type == 1 else "droplet_roi_id": t_name,
            "bacteria_roi_px" if target_type == 1 else "droplet_roi_px": round(t_poly.area, 1),
            "Background_Value": round(bg_val, 2),
            "Corrected_Intensity": round(signal_val, 2),
        })

    return results


# ============================================================================
# SECTION: Orchestration — iterate chips, channels, and images
# ============================================================================
# run_step12_intensity is the entry point. It discovers images, builds droplet
# DB and bacteria ZIP indices per (chip, channel), and calls
# analyze_targets_for_image for each TIFF. Helper functions below support
# path resolution, time parsing, and GUI callbacks.
# ============================================================================

def _safe_update_ui(
    update_ui: Optional[Callable[[float, str], None]],
    progress: float,
    status: str,
) -> None:
    """Call update_ui(progress, status) if provided; swallow any exception so GUI doesn't crash."""
    if update_ui is not None:
        try:
            update_ui(progress, status)
        except Exception:
            pass


def _ensure_is_processing(
    is_processing: Optional[Callable[[], bool]]
) -> Callable[[], bool]:
    """If the GUI didn't pass is_processing, return a no-op that always returns True (never cancel)."""
    if is_processing is None:
        return lambda: True
    return is_processing


def _find_droplet_zip_for_chip(
    chip_root: str,
    channel_root: str,
    drop_zip_name: str,
) -> Optional[str]:
    """
    Locate the droplet ROI ZIP for this chip/channel. Search order: (1) folder
    named drop_zip_name under channel_root, (2) under chip_root, (3) any
    directory named drop_zip_name under chip_root (recursive). Returns path to
    first ZIP found, or None.
    """
    # 1. Channel-level
    cand_dir = os.path.join(channel_root, drop_zip_name)
    if os.path.isdir(cand_dir):
        zips = sorted(glob.glob(os.path.join(cand_dir, "*.zip")))
        if zips:
            return zips[0]

    # 2. Chip-level
    cand_dir = os.path.join(chip_root, drop_zip_name)
    if os.path.isdir(cand_dir):
        zips = sorted(glob.glob(os.path.join(cand_dir, "*.zip")))
        if zips:
            return zips[0]

    # 3. Recursive search
    for root, dirs, files in os.walk(chip_root):
        if os.path.basename(root) == drop_zip_name:
            zips = sorted(glob.glob(os.path.join(root, "*.zip")))
            if zips:
                return zips[0]

    return None


def _extract_time_from_stem(stem: str):
    """
    Parse time from the image filename stem using the pattern T=X (e.g. T=24 or T=0.5).
    Returns int or float if found, else None. Used to fill the 'time' column in the CSV.
    """
    m = re.search(r"T=([0-9]+(?:\.[0-9]+)?)", stem)
    if not m:
        return None
    val_str = m.group(1)
    try:
        val = float(val_str)
    except Exception:
        return None
    if val.is_integer():
        return int(val)
    return val


def _make_core_key_for_name(stem: str, channel_name: str) -> str:
    """
    Build a matching key by truncating the stem at the end of the channel name.
    E.g. stem='C1_control_T=0_GFP_BestZ', channel='GFP' -> 'C1_control_T=0_GFP'.
    This lets us match image 'C1_control_T=0_GFP_BestZ.tif' to ZIP
    'C1_control_T=0_GFP_Simple Segmentation.tif.zip' even when suffixes differ.
    """
    if not channel_name:
        return stem

    stem_lower = stem.lower()
    chan_lower = channel_name.lower()
    idx = stem_lower.find(chan_lower)
    if idx == -1:
        return stem

    end = idx + len(channel_name)
    return stem[:end]


def run_step12_intensity(
    root_dir: str,
    chips: List[str],
    channels: List[str],
    target_folder: str,
    bact_zip_name: str,
    drop_zip_name: str,
    bg_method: int,
    target_type: int,
    bg_perc: float,
    sig_perc: float,
    min_area: float,
    grid_n: int,
    local_radius: float,
    save_corrected: bool = False,
    update_ui: Optional[Callable[[float, str], None]] = None,
    is_processing: Optional[Callable[[], bool]] = None,
) -> Dict:
    """
    Entry point for Step 12. Called from the GUI (main_gui.py) or from
    standalone/scripts. Processes all (chip, channel) combinations, loads
    images and ROIs, runs intensity analysis per image, and writes one CSV
    per (chip, channel). Returns a dict with keys: processed_images, total_rows,
    output_paths, message, errors.
    """
    is_processing = _ensure_is_processing(is_processing)

    # Coerce parameters to safe types and defaults (GUI may pass strings or wrong type)
    try:
        bg_percentile = float(bg_perc)
    except Exception:
        bg_percentile = 75.0
    try:
        signal_percentile = float(sig_perc)
    except Exception:
        signal_percentile = 75.0
    try:
        min_roi_area_px = float(min_area)
    except Exception:
        min_roi_area_px = 10.0
    try:
        grid_n = int(grid_n)
        if grid_n < 1:
            grid_n = 10
    except Exception:
        grid_n = 10
    try:
        local_radius_px = float(local_radius)
    except Exception:
        local_radius_px = 15.0

    bg_method = int(bg_method)
    target_type = int(target_type)

    if not os.path.isdir(root_dir):
        msg = f"Root directory does not exist: {root_dir}"
        print(msg)
        return {
            "processed_images": 0,
            "total_rows": 0,
            "output_paths": [],
            "message": msg,
        }

    # Count total images across all (chip, channel) so we can report progress (e.g. 45/120)
    all_image_paths: List[Tuple[str, str, str]] = []  # (chip, channel, image_path)
    for chip in chips:
        chip_root = os.path.join(root_dir, chip)
        if not os.path.isdir(chip_root):
            continue
        for channel in channels:
            chan_root = os.path.join(chip_root, channel)
            if not os.path.isdir(chan_root):
                continue
            img_dir = os.path.join(chan_root, target_folder)
            if not os.path.isdir(img_dir):
                continue
            for fname in os.listdir(img_dir):
                if fname.lower().endswith((".tif", ".tiff")):
                    all_image_paths.append(
                        (chip, channel, os.path.join(img_dir, fname))
                    )

    total_images = len(all_image_paths)
    if total_images == 0:
        msg = "No TIFF images found for the specified chips/channels."
        print(msg)
        return {
            "processed_images": 0,
            "total_rows": 0,
            "output_paths": [],
            "message": msg,
        }

    processed_images = 0
    total_rows = 0
    output_paths: List[str] = []
    errors: List[str] = []

    # We write one CSV per (chip, channel), so outer loop is chip then channel
    for chip in chips:
        chip_root = os.path.join(root_dir, chip)
        if not os.path.isdir(chip_root):
            continue

        for channel in channels:
            chan_root = os.path.join(chip_root, channel)
            if not os.path.isdir(chan_root):
                continue

            img_dir = os.path.join(chan_root, target_folder)
            if not os.path.isdir(img_dir):
                continue

            bact_dir = os.path.join(chan_root, bact_zip_name)

            # Droplet ZIP is shared across all timepoints for this chip/channel
            droplet_zip = _find_droplet_zip_for_chip(
                chip_root=chip_root, channel_root=chan_root, drop_zip_name=drop_zip_name
            )
            if droplet_zip is None:
                msg = f"[{chip} / {channel}] No droplet ROI ZIP found (folder name '{drop_zip_name}'). Skipping."
                print(msg)
                errors.append(msg)
                continue

            droplet_db = build_droplet_db(droplet_zip)
            if droplet_db[0] is None:
                msg = f"[{chip} / {channel}] Failed to build droplet DB from '{droplet_zip}'. Skipping."
                print(msg)
                errors.append(msg)
                continue

            image_files = [
                f
                for f in os.listdir(img_dir)
                if f.lower().endswith((".tif", ".tiff"))
            ]
            image_files.sort()

            if not image_files:
                continue

            combo_results: List[Dict] = []

            # Build lookup: image stem / core key -> path to bacteria ZIP (for matching each TIFF)
            bact_zip_index: Dict[str, str] = {}
            bact_zip_index_core: Dict[str, str] = {}
            if os.path.isdir(bact_dir):
                for z in os.listdir(bact_dir):
                    if not z.lower().endswith(".zip"):
                        continue
                    stem = os.path.splitext(z)[0]
                    full_path = os.path.join(bact_dir, z)
                    bact_zip_index[stem] = full_path
                    core_key = _make_core_key_for_name(stem, channel)
                    bact_zip_index_core[core_key] = full_path

            for fname in image_files:
                if not is_processing():
                    msg = "Processing cancelled by user."
                    print(msg)
                    return {
                        "processed_images": processed_images,
                        "total_rows": total_rows,
                        "output_paths": output_paths,
                        "message": msg,
                    }

                img_path = os.path.join(img_dir, fname)
                timepoint_key = os.path.splitext(fname)[0]
                time_value = _extract_time_from_stem(timepoint_key)

                # Resolve which bacteria ZIP goes with this image (needed when target_type == Bacterium)
                bact_zip_path = None
                if os.path.isdir(bact_dir):
                    core_key_img = _make_core_key_for_name(timepoint_key, channel)
                    if core_key_img in bact_zip_index_core:
                        bact_zip_path = bact_zip_index_core[core_key_img]
                    elif timepoint_key in bact_zip_index:
                        bact_zip_path = bact_zip_index[timepoint_key]
                    else:
                        for stem, zpath in bact_zip_index.items():
                            if stem.startswith(timepoint_key) or timepoint_key.startswith(stem):
                                bact_zip_path = zpath
                                break

                if target_type == 1 and not bact_zip_path:
                    # Cannot measure bacteria without a bacteria ROI ZIP for this timepoint
                    print(
                        f"   [{chip}/{channel}] No bacteria ZIP found for {timepoint_key}. Skipping image."
                    )
                    processed_images += 1
                    progress = (processed_images / total_images) * 100.0
                    _safe_update_ui(
                        update_ui,
                        progress,
                        f"Step 12: Skipping (no bacteria ROI) {chip}/{channel}/{fname}",
                    )
                    continue

                print(f"\n--- Processing {chip}/{channel}/{fname} ---")

                try:
                    img = tifffile.imread(img_path)
                    if img.ndim > 2:
                        img = img[0]
                    if img.ndim != 2:
                        raise ValueError("Expected a 2D image after squeezing.")

                    # Float copy only if we will write a corrected TIFF (saves memory when False)
                    corrected_img = img.astype(np.float32).copy() if save_corrected else None

                    results = analyze_targets_for_image(
                        img=img,
                        chip_name=chip,
                        channel_name=channel,
                        time_value=time_value,
                        timepoint_key=timepoint_key,
                        droplet_db=droplet_db,
                        bact_zip_path=bact_zip_path,
                        bg_method=bg_method,
                        target_type=target_type,
                        bg_percentile=bg_percentile,
                        signal_percentile=signal_percentile,
                        min_roi_area_px=min_roi_area_px,
                        grid_n=grid_n,
                        local_radius_px=local_radius_px,
                        corrected_img=corrected_img,
                        save_corrected=save_corrected,
                    )

                    combo_results.extend(results)

                    if save_corrected and corrected_img is not None:
                        try:
                            corr = np.clip(corrected_img, 0, None)
                            out_dir_corr = os.path.join(
                                chan_root, "intensity analysis", "corrected images"
                            )
                            os.makedirs(out_dir_corr, exist_ok=True)
                            out_name_corr = f"{timepoint_key}_corrected.tif"
                            out_path_corr = os.path.join(out_dir_corr, out_name_corr)
                            tifffile.imwrite(out_path_corr, corr.astype(img.dtype))
                        except Exception as e_corr:
                            print(f"   ⚠️ Failed to save corrected image for {img_path}: {e_corr}")
                except Exception as e:
                    msg = f"   ❌ Error processing {img_path}: {e}"
                    print(msg)
                    errors.append(msg)

                processed_images += 1
                progress = (processed_images / total_images) * 100.0
                _safe_update_ui(
                    update_ui,
                    progress,
                    f"Step 12: {processed_images}/{total_images} images processed.",
                )

            # Write one CSV per (chip, channel) with all timepoints and ROIs
            if combo_results:
                df = pd.DataFrame(combo_results)
                total_rows += len(df)

                out_dir = os.path.join(chan_root, "intensity analysis")
                os.makedirs(out_dir, exist_ok=True)

                out_name = f"intensity_{chip}_{channel}.csv"
                out_path = os.path.join(out_dir, out_name)
                df.to_csv(out_path, index=False)
                output_paths.append(out_path)

                print(
                    f"   ✅ Saved {len(df)} rows to {out_path}"
                )

    if total_rows == 0:
        msg = "Step 12 completed, but no intensity data were generated."
    else:
        msg = (
            f"Step 12 completed: processed {processed_images} images, "
            f"generated {total_rows} rows across {len(output_paths)} CSV file(s)."
        )
        if errors:
            msg += f" Encountered {len(errors)} warning(s)/error(s); check log for details."

    return {
        "processed_images": processed_images,
        "total_rows": total_rows,
        "output_paths": output_paths,
        "message": msg,
        "errors": errors,
    }


# ============================================================================
# Standalone usage (for testing / debugging without the GUI)
# ============================================================================
# When you run this file directly (e.g. from PyCharm), the block below runs.
# Edit example_root, example_chips, example_channels, and the run_step12_intensity
# arguments to point to your data, then run the file. No GUI is started; output
# goes to the console. See docs/STEP12_intensity.md for parameter meanings.
# ============================================================================

if __name__ == "__main__":
    # --- Edit these to match your experiment ---

    example_root = r"I:\08012026_aux 331 and 332 mix\split_images"
    example_chips = ["C1"]
    example_channels = ["GFP"]

    summary = run_step12_intensity(
        root_dir=example_root,
        chips=example_chips,
        channels=example_channels,
        target_folder="tilled image",
        bact_zip_name="bacteria validation",
        drop_zip_name="zip",
        bg_method=3,  # 1=Local Circle, 2=Whole Droplet, 3=Grid
        target_type=2,  # 1=Bacterium, 2=Droplet
        bg_perc=75,
        sig_perc=75,
        min_area=10,
        grid_n=100,
        local_radius=15,
        update_ui=None,
        is_processing=lambda: True,
    )

    print("\n" + "=" * 60)
    print(summary["message"])
    if summary["output_paths"]:
        print("Output files:")
        for p in summary["output_paths"]:
            print(" -", p)
    print("=" * 60)