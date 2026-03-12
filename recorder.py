"""
Record screen + cursor events simultaneously.
Uses ffmpeg for screen capture and Quartz event taps for cursor tracking.
"""

import json
import subprocess
import sys
import threading
import time
import signal
import os

from Quartz import (
    CGEventGetLocation,
    CGEventGetType,
    kCGEventLeftMouseDown,
    kCGEventLeftMouseUp,
    kCGEventMouseMoved,
    kCGEventLeftMouseDragged,
    kCGEventKeyDown,
    kCGEventKeyUp,
    CGEventTapCreate,
    CGEventTapEnable,
    kCGSessionEventTap,
    kCGHeadInsertEventTap,
    kCGEventTapOptionListenOnly,
    CFMachPortCreateRunLoopSource,
    CFRunLoopGetCurrent,
    CFRunLoopAddSource,
    CFRunLoopRun,
    CFRunLoopStop,
    kCFRunLoopDefaultMode,
    CGMainDisplayID,
    CGDisplayBounds,
)
from Quartz import NSEvent
import objc


class CursorRecorder:
    """Records cursor positions and click events."""

    def __init__(self):
        self.events = []
        self.start_time = None
        self.running = False
        self._runloop = None
        self._thread = None

    def _event_callback(self, proxy, event_type, event, refcon):
        if not self.running:
            return event

        t = time.time() - self.start_time
        loc = CGEventGetLocation(event)
        x, y = loc.x, loc.y

        entry = {"t": round(t, 4), "x": round(x, 1), "y": round(y, 1)}

        if event_type == kCGEventLeftMouseDown:
            entry["type"] = "click_down"
        elif event_type == kCGEventLeftMouseUp:
            entry["type"] = "click_up"
        elif event_type in (kCGEventMouseMoved, kCGEventLeftMouseDragged):
            entry["type"] = "move"
        elif event_type == kCGEventKeyDown:
            entry["type"] = "key_down"
        elif event_type == kCGEventKeyUp:
            entry["type"] = "key_up"
        else:
            entry["type"] = "other"

        self.events.append(entry)
        return event

    def _run_tap(self):
        mask = (
            (1 << kCGEventLeftMouseDown)
            | (1 << kCGEventLeftMouseUp)
            | (1 << kCGEventMouseMoved)
            | (1 << kCGEventLeftMouseDragged)
            | (1 << kCGEventKeyDown)
            | (1 << kCGEventKeyUp)
        )

        tap = CGEventTapCreate(
            kCGSessionEventTap,
            kCGHeadInsertEventTap,
            kCGEventTapOptionListenOnly,
            mask,
            self._event_callback,
            None,
        )

        if tap is None:
            print(
                "ERROR: Could not create event tap. "
                "Grant Accessibility permissions in System Settings > Privacy & Security > Accessibility.",
                file=sys.stderr,
            )
            return

        source = CFMachPortCreateRunLoopSource(None, tap, 0)
        self._runloop = CFRunLoopGetCurrent()
        CFRunLoopAddSource(self._runloop, source, kCFRunLoopDefaultMode)
        CGEventTapEnable(tap, True)
        CFRunLoopRun()

    def start(self):
        self.events = []
        self.start_time = time.time()
        self.running = True
        self._thread = threading.Thread(target=self._run_tap, daemon=True)
        self._thread.start()

    def stop(self):
        self.running = False
        if self._runloop:
            CFRunLoopStop(self._runloop)
        if self._thread:
            self._thread.join(timeout=2)

    def save(self, path, region=None):
        """Save events. If region is set, offset coordinates to be relative to it."""
        events = self.events
        if region:
            rx, ry, rw, rh = region
            offset_events = []
            for e in events:
                ex, ey = e["x"], e["y"]
                # Only keep events within the region
                if rx <= ex <= rx + rw and ry <= ey <= ry + rh:
                    ev = dict(e)
                    ev["x"] = round(ex - rx, 1)
                    ev["y"] = round(ey - ry, 1)
                    offset_events.append(ev)
            events = offset_events
        with open(path, "w") as f:
            json.dump(events, f)
        print(f"Saved {len(events)} cursor events to {path}")


def get_screen_info():
    """Get main display resolution."""
    from AppKit import NSScreen

    display_id = CGMainDisplayID()
    bounds = CGDisplayBounds(display_id)
    # Use NSScreen.backingScaleFactor for correct Retina scale
    # (CGDisplayPixelsWide returns logical pixels on modern macOS)
    scale = NSScreen.mainScreen().backingScaleFactor()
    logical_w = int(bounds.size.width)
    logical_h = int(bounds.size.height)
    return {
        "pixel_width": int(logical_w * scale),
        "pixel_height": int(logical_h * scale),
        "logical_width": logical_w,
        "logical_height": logical_h,
        "scale": scale,
    }


def record(output_dir, fps=60, duration=None, region=None):
    """Record screen and cursor events.

    Args:
        region: Optional (x, y, w, h) in logical coordinates to record a subregion.
    """
    os.makedirs(output_dir, exist_ok=True)

    screen = get_screen_info()
    video_path = os.path.join(output_dir, "raw.mp4")
    events_path = os.path.join(output_dir, "events.json")
    meta_path = os.path.join(output_dir, "meta.json")

    if region:
        rx, ry, rw, rh = region
        print(f"Region: {rw}x{rh} at ({rx}, {ry})")
        # Override screen info to reflect the region
        screen["region"] = {"x": rx, "y": ry, "w": rw, "h": rh}
        # The "logical" size for camera computation is now the region size
        screen["region_logical_width"] = rw
        screen["region_logical_height"] = rh

    print(f"Screen: {screen['logical_width']}x{screen['logical_height']} (scale {screen['scale']}x)")
    print(f"Recording at {fps} fps...")
    print("Press Ctrl+C to stop recording.\n")

    # Start cursor recording
    cursor_rec = CursorRecorder()
    cursor_rec.start()

    # Build ffmpeg command
    scale = screen["scale"]
    ffmpeg_cmd = [
        "ffmpeg",
        "-y",
        "-f", "avfoundation",
        "-framerate", str(fps),
        "-capture_cursor", "1",
        "-capture_mouse_clicks", "1",
        "-i", "1:none",  # screen:audio (1 = first screen, none = no audio)
    ]

    if region:
        # Crop to the selected region (pixel coordinates)
        crop_x = int(rx * scale)
        crop_y = int(ry * scale)
        crop_w = int(rw * scale)
        crop_h = int(rh * scale)
        # Ensure even dimensions for H.264
        crop_w = crop_w // 2 * 2
        crop_h = crop_h // 2 * 2
        ffmpeg_cmd += ["-vf", f"crop={crop_w}:{crop_h}:{crop_x}:{crop_y}"]

    ffmpeg_cmd += [
        "-c:v", "libx264",
        "-preset", "ultrafast",
        "-crf", "18",
        "-pix_fmt", "yuv420p",
        video_path,
    ]

    ffmpeg_proc = subprocess.Popen(
        ffmpeg_cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )

    start_time = time.time()

    def stop_all():
        print("\nStopping recording...")
        # Ignore further SIGINTs during shutdown
        signal.signal(signal.SIGINT, signal.SIG_IGN)

        cursor_rec.stop()

        # Stop ffmpeg gracefully so it writes the moov atom (MP4 index).
        # SIGKILL would corrupt the file.
        # Send 'q' to stdin first, then SIGTERM, then SIGKILL as last resort.
        try:
            ffmpeg_proc.stdin.write(b"q\n")
            ffmpeg_proc.stdin.flush()
            ffmpeg_proc.stdin.close()
        except (BrokenPipeError, OSError):
            pass
        try:
            ffmpeg_proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            ffmpeg_proc.terminate()
            try:
                ffmpeg_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                ffmpeg_proc.kill()
                ffmpeg_proc.wait()

        elapsed = time.time() - start_time

        # Save events (offset to region if applicable)
        cursor_rec.save(events_path, region=region)

        # Save metadata — if region was used, adjust screen dimensions
        # so camera/render treat the region as the full "screen"
        save_screen = dict(screen)
        if region:
            rx, ry, rw, rh = region
            save_screen["logical_width"] = rw
            save_screen["logical_height"] = rh
            save_screen["pixel_width"] = int(rw * save_screen["scale"])
            save_screen["pixel_height"] = int(rh * save_screen["scale"])
        meta = {
            "fps": fps,
            "duration": round(elapsed, 2),
            "screen": save_screen,
            "video_file": "raw.mp4",
            "events_file": "events.json",
        }
        with open(meta_path, "w") as f:
            json.dump(meta, f, indent=2)
        print(f"Recording saved to {output_dir}/ ({elapsed:.1f}s)")

    if duration:
        time.sleep(duration)
        stop_all()
    else:
        try:
            ffmpeg_proc.wait()
        except KeyboardInterrupt:
            stop_all()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Record screen + cursor events")
    parser.add_argument("-o", "--output", default="recording", help="Output directory")
    parser.add_argument("--fps", type=int, default=60, help="Frame rate")
    parser.add_argument("--duration", type=float, default=None, help="Duration in seconds (default: until Ctrl+C)")
    args = parser.parse_args()

    record(args.output, fps=args.fps, duration=args.duration)
