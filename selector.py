"""
Region selector for macOS.
Uses the native screencapture tool for selection (crosshair cursor, no overlay).
"""

import subprocess
import tempfile
import os
import time
import threading

from Quartz import (
    CGImageSourceCreateWithURL,
    CGImageSourceCopyPropertiesAtIndex,
    CGDisplayBounds,
    CGMainDisplayID,
)
from AppKit import NSEvent, NSScreen
from Foundation import NSURL


def select_region():
    """
    Use macOS native screencapture for area selection (shows crosshair cursor).
    Tracks mouse position in parallel to determine the region origin.
    Returns (x, y, width, height) in logical screen coordinates, or None if cancelled.
    """
    screen = NSScreen.mainScreen()
    scale = screen.backingScaleFactor()
    bounds = CGDisplayBounds(CGMainDisplayID())
    screen_h = bounds.size.height

    # Track mouse positions in a background thread while screencapture runs
    positions = []
    tracking = True

    def track():
        while tracking:
            loc = NSEvent.mouseLocation()
            # Convert from bottom-left to top-left origin
            positions.append((loc.x, screen_h - loc.y))
            time.sleep(0.008)  # ~120hz

    tracker = threading.Thread(target=track, daemon=True)
    tracker.start()

    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f:
        tmp_path = f.name

    try:
        print("Drag to select recording area (ESC to cancel)...")

        # Native macOS selection — shows crosshair cursor
        result = subprocess.run(["screencapture", "-i", "-x", tmp_path])

        tracking = False
        tracker.join(timeout=1)

        if result.returncode != 0 or not os.path.exists(tmp_path) or os.path.getsize(tmp_path) == 0:
            return None

        # Get screenshot pixel dimensions
        url = NSURL.fileURLWithPath_(tmp_path)
        source = CGImageSourceCreateWithURL(url, None)
        if source is None:
            return None
        props = CGImageSourceCopyPropertiesAtIndex(source, 0, None)
        if props is None:
            return None

        img_px_w = int(props.get("PixelWidth", 0))
        img_px_h = int(props.get("PixelHeight", 0))
        if img_px_w == 0 or img_px_h == 0:
            return None

        # Convert pixel dimensions to logical coordinates
        w = round(img_px_w / scale)
        h = round(img_px_h / scale)

        if len(positions) < 2:
            return None

        # The last tracked position is where the mouse was when screencapture ended
        # (approximately the drag release point). The drag start is approximately
        # w,h away from the end point.
        end_x, end_y = positions[-1]

        # Search backwards for the position that's closest to being w,h away
        # from the end — that's likely the drag start
        best_start = positions[0]
        best_err = float("inf")
        for px, py in positions:
            dx = abs(abs(px - end_x) - w)
            dy = abs(abs(py - end_y) - h)
            err = dx + dy
            if err < best_err:
                best_err = err
                best_start = (px, py)

        start_x, start_y = best_start

        # Top-left of region
        x = int(min(start_x, end_x))
        y = int(min(start_y, end_y))

        # Clamp to screen bounds
        x = max(0, min(x, int(bounds.size.width) - w))
        y = max(0, min(y, int(bounds.size.height) - h))

        print(f"Selected: {w}x{h} at ({x}, {y})")
        return (x, y, w, h)

    finally:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)


if __name__ == "__main__":
    region = select_region()
    if region:
        print(f"Region: x={region[0]}, y={region[1]}, w={region[2]}, h={region[3]}")
    else:
        print("Cancelled.")
