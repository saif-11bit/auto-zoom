"""
Camera path computation: turns raw cursor/click events into a smooth
virtual camera path (center_x, center_y, zoom_level) over time.
"""

import json
import math


def load_events(path):
    with open(path) as f:
        return json.load(f)


def compute_camera_path(events, screen, fps=60, config=None):
    """
    Given cursor events and screen info, compute a smooth camera path.

    Returns a list of frames, each with:
        {"t": float, "cx": float, "cy": float, "zoom": float}

    cx, cy are in logical screen coordinates (the center of the virtual camera).
    zoom is 1.0 = full screen, 2.0 = 2x zoom, etc.
    """
    cfg = {
        "click_zoom": 2.0,          # zoom level on click
        "type_zoom": 1.8,           # zoom level while typing
        "idle_zoom": 1.0,           # zoom level when idle
        "zoom_in_speed": 0.08,      # how fast to zoom in (0-1, higher = faster)
        "zoom_out_speed": 0.03,     # how fast to zoom out
        "pan_speed": 0.06,          # how fast camera pans to new position
        "zoom_out_delay": 1.5,      # seconds of inactivity before zooming out
        "click_hold_duration": 1.0, # how long to hold zoom after a click
        "type_hold_duration": 0.8,  # how long to hold zoom after typing stops
        "min_type_burst": 3,        # minimum keystrokes within type_burst_window to trigger zoom
        "type_burst_window": 1.0,   # seconds to look back for typing burst
        "click_cooldown": 1.5,      # ignore rapid clicks within this window
    }
    if config:
        cfg.update(config)

    if not events:
        return []

    duration = events[-1]["t"] + 0.5  # add a little padding
    num_frames = int(duration * fps)

    sw = screen["logical_width"]
    sh = screen["logical_height"]

    # Pre-process events into smart activity windows.
    # Only trigger zoom on:
    # 1. Typing bursts (multiple keystrokes in quick succession)
    # 2. Deliberate clicks (not rapid navigation clicks)
    activities = []

    # --- Typing: merge keystrokes into bursts ---
    key_events = [e for e in events if e["type"] == "key_down"]
    if key_events:
        # Group keystrokes into bursts separated by gaps > type_burst_window
        bursts = []
        current_burst = [key_events[0]]
        for ke in key_events[1:]:
            if ke["t"] - current_burst[-1]["t"] <= cfg["type_burst_window"]:
                current_burst.append(ke)
            else:
                bursts.append(current_burst)
                current_burst = [ke]
        bursts.append(current_burst)

        for burst in bursts:
            if len(burst) >= cfg["min_type_burst"]:
                activities.append({
                    "start": burst[0]["t"],
                    "end": burst[-1]["t"] + cfg["type_hold_duration"],
                    "kind": "type",
                    "x": burst[len(burst) // 2]["x"],  # middle of burst position
                    "y": burst[len(burst) // 2]["y"],
                    "zoom": cfg["type_zoom"],
                })

    # --- Clicks: filter out rapid navigation clicks ---
    click_events = [e for e in events if e["type"] == "click_down"]
    last_click_t = -999
    for ce in click_events:
        # Skip clicks that are too close together (rapid navigation)
        if ce["t"] - last_click_t < cfg["click_cooldown"]:
            last_click_t = ce["t"]
            continue
        # Skip clicks that happen during a typing burst (clicking into a field)
        in_typing = any(
            a["kind"] == "type" and a["start"] - 0.5 <= ce["t"] <= a["end"] + 0.5
            for a in activities
        )
        if not in_typing:
            activities.append({
                "start": ce["t"],
                "end": ce["t"] + cfg["click_hold_duration"],
                "kind": "click",
                "x": ce["x"],
                "y": ce["y"],
                "zoom": cfg["click_zoom"],
            })
        last_click_t = ce["t"]

    # Merge overlapping activities of the same kind
    # and compute target zoom/position for each frame
    frames = []

    # Camera state (smooth)
    cam_x = sw / 2.0
    cam_y = sh / 2.0
    cam_zoom = 1.0

    # Cursor position tracker (from move events)
    cursor_x = sw / 2.0
    cursor_y = sh / 2.0

    # Build a quick lookup: cursor position at any time
    # We'll interpolate between move events
    move_events = [e for e in events if e["type"] == "move"]

    def get_cursor_at(t):
        """Get interpolated cursor position at time t."""
        if not move_events:
            return sw / 2.0, sh / 2.0
        if t <= move_events[0]["t"]:
            return move_events[0]["x"], move_events[0]["y"]
        if t >= move_events[-1]["t"]:
            return move_events[-1]["x"], move_events[-1]["y"]

        # Binary search
        lo, hi = 0, len(move_events) - 1
        while lo < hi - 1:
            mid = (lo + hi) // 2
            if move_events[mid]["t"] <= t:
                lo = mid
            else:
                hi = mid

        e0 = move_events[lo]
        e1 = move_events[hi]
        dt = e1["t"] - e0["t"]
        if dt < 0.0001:
            return e1["x"], e1["y"]
        frac = (t - e0["t"]) / dt
        x = e0["x"] + (e1["x"] - e0["x"]) * frac
        y = e0["y"] + (e1["y"] - e0["y"]) * frac
        return x, y

    for i in range(num_frames):
        t = i / fps

        # Find target zoom and position based on active activities
        target_zoom = cfg["idle_zoom"]
        target_x, target_y = get_cursor_at(t)

        # Check active activities at this time
        active = [a for a in activities if a["start"] <= t <= a["end"]]
        if active:
            # Use the most recent activity
            best = max(active, key=lambda a: a["start"])
            target_zoom = best["zoom"]
            # For click events, target the click position
            # For typing, target current cursor position
            if best["kind"] == "click":
                target_x = best["x"]
                target_y = best["y"]

        # Smooth camera movement
        zoom_speed = cfg["zoom_in_speed"] if target_zoom > cam_zoom else cfg["zoom_out_speed"]

        # Check if we should delay zoom-out
        if target_zoom < cam_zoom:
            # Only zoom out if enough idle time has passed
            last_activity_end = 0
            for a in activities:
                if a["end"] > last_activity_end and a["start"] <= t:
                    last_activity_end = a["end"]
            if t - last_activity_end < cfg["zoom_out_delay"]:
                target_zoom = cam_zoom  # hold current zoom

        cam_zoom += (target_zoom - cam_zoom) * zoom_speed
        cam_x += (target_x - cam_x) * cfg["pan_speed"]
        cam_y += (target_y - cam_y) * cfg["pan_speed"]

        # Clamp camera so the zoomed view stays within screen bounds
        if cam_zoom > 1.0:
            half_w = (sw / cam_zoom) / 2
            half_h = (sh / cam_zoom) / 2
            cam_x = max(half_w, min(sw - half_w, cam_x))
            cam_y = max(half_h, min(sh - half_h, cam_y))

        frames.append({
            "t": round(t, 4),
            "cx": round(cam_x, 1),
            "cy": round(cam_y, 1),
            "zoom": round(cam_zoom, 4),
        })

    return frames


def save_camera_path(frames, path):
    with open(path, "w") as f:
        json.dump(frames, f)
    print(f"Saved {len(frames)} camera frames to {path}")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Compute camera path from cursor events")
    parser.add_argument("recording_dir", help="Recording directory")
    parser.add_argument("--click-zoom", type=float, default=2.0)
    parser.add_argument("--type-zoom", type=float, default=1.8)
    parser.add_argument("--zoom-out-delay", type=float, default=1.5)
    args = parser.parse_args()

    import os

    meta_path = os.path.join(args.recording_dir, "meta.json")
    events_path = os.path.join(args.recording_dir, "events.json")
    camera_path = os.path.join(args.recording_dir, "camera.json")

    with open(meta_path) as f:
        meta = json.load(f)

    events = load_events(events_path)
    config = {
        "click_zoom": args.click_zoom,
        "type_zoom": args.type_zoom,
        "zoom_out_delay": args.zoom_out_delay,
    }
    frames = compute_camera_path(events, meta["screen"], fps=meta["fps"], config=config)
    save_camera_path(frames, camera_path)
