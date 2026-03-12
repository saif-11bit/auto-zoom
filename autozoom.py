#!/usr/bin/env python3
"""
autozoom - Free, open-source auto-zoom screen recorder for macOS.

Records your screen and cursor events, then renders a polished video
with automatic zoom-ins on clicks and typing, similar to Screen Studio.

Usage:
    # Record (press Ctrl+C to stop)
    python autozoom.py record -o my_demo

    # Process: compute camera path + render final video
    python autozoom.py process my_demo

    # Or do both: record, then auto-process
    python autozoom.py run -o my_demo

    # Adjust zoom settings
    python autozoom.py process my_demo --click-zoom 2.5 --type-zoom 2.0
"""

import argparse
import json
import os
import sys


def _get_region(args):
    """Get region selection if --select flag is used."""
    if getattr(args, "select", False):
        from selector import select_region
        try:
            region = select_region()
        except KeyboardInterrupt:
            print("\nSkipping selection, recording fullscreen.")
            return None
        if region is None:
            print("Selection cancelled.")
            sys.exit(0)
        return region
    return None


def cmd_record(args):
    from recorder import record
    region = _get_region(args)
    record(args.output, fps=args.fps, duration=args.duration, region=region)


def cmd_process(args):
    from camera import load_events, compute_camera_path, save_camera_path
    from render import render

    recording_dir = args.recording_dir
    meta_path = os.path.join(recording_dir, "meta.json")
    events_path = os.path.join(recording_dir, "events.json")
    camera_path = os.path.join(recording_dir, "camera.json")

    if not os.path.exists(meta_path):
        print(f"Error: {meta_path} not found. Did you record first?", file=sys.stderr)
        sys.exit(1)

    with open(meta_path) as f:
        meta = json.load(f)

    # Step 1: Compute camera path
    print("=== Computing camera path ===")
    events = load_events(events_path)
    config = {
        "click_zoom": args.click_zoom,
        "type_zoom": args.type_zoom,
        "zoom_out_delay": args.zoom_out_delay,
    }
    frames = compute_camera_path(events, meta["screen"], fps=meta["fps"], config=config)
    save_camera_path(frames, camera_path)

    # Step 2: Render
    print("\n=== Rendering final video ===")
    output_path = args.render_output or os.path.join(recording_dir, "output.mp4")
    render(recording_dir, output_path, args.width, args.height)


def cmd_run(args):
    """Record then process."""
    from recorder import record
    region = _get_region(args)
    print("=== Recording ===")
    print("Press Ctrl+C to stop recording.\n")
    record(args.output, fps=args.fps, duration=args.duration, region=region)

    print("\n=== Processing ===")
    # Re-parse for process
    args.recording_dir = args.output
    args.render_output = None
    if not hasattr(args, "click_zoom"):
        args.click_zoom = 2.0
    if not hasattr(args, "type_zoom"):
        args.type_zoom = 1.8
    if not hasattr(args, "zoom_out_delay"):
        args.zoom_out_delay = 1.5
    cmd_process(args)


def main():
    parser = argparse.ArgumentParser(
        description="autozoom - Auto-zoom screen recorder for product demos",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # record
    p_record = subparsers.add_parser("record", help="Record screen + cursor events")
    p_record.add_argument("-o", "--output", default="recording", help="Output directory (default: recording)")
    p_record.add_argument("--fps", type=int, default=60, help="Frame rate (default: 60)")
    p_record.add_argument("--duration", type=float, default=None, help="Duration in seconds (default: until Ctrl+C)")
    p_record.add_argument("-s", "--select", action="store_true", help="Select a screen region to record")
    p_record.set_defaults(func=cmd_record)

    # process
    p_process = subparsers.add_parser("process", help="Process recording: compute camera path + render")
    p_process.add_argument("recording_dir", help="Recording directory")
    p_process.add_argument("-o", "--render-output", default=None, help="Output video path")
    p_process.add_argument("--width", type=int, default=1920, help="Output width (default: 1920)")
    p_process.add_argument("--height", type=int, default=1080, help="Output height (default: 1080)")
    p_process.add_argument("--click-zoom", type=float, default=2.0, help="Zoom level on click (default: 2.0)")
    p_process.add_argument("--type-zoom", type=float, default=1.8, help="Zoom level while typing (default: 1.8)")
    p_process.add_argument("--zoom-out-delay", type=float, default=1.5, help="Seconds before zooming back out (default: 1.5)")
    p_process.set_defaults(func=cmd_process)

    # run (record + process)
    p_run = subparsers.add_parser("run", help="Record then process (all-in-one)")
    p_run.add_argument("-o", "--output", default="recording", help="Output directory (default: recording)")
    p_run.add_argument("--fps", type=int, default=60, help="Frame rate (default: 60)")
    p_run.add_argument("--duration", type=float, default=None, help="Duration in seconds")
    p_run.add_argument("-s", "--select", action="store_true", help="Select a screen region to record")
    p_run.add_argument("--width", type=int, default=1920, help="Output width (default: 1920)")
    p_run.add_argument("--height", type=int, default=1080, help="Output height (default: 1080)")
    p_run.add_argument("--click-zoom", type=float, default=2.0, help="Zoom level on click")
    p_run.add_argument("--type-zoom", type=float, default=1.8, help="Zoom level while typing")
    p_run.add_argument("--zoom-out-delay", type=float, default=1.5, help="Seconds before zooming out")
    p_run.set_defaults(func=cmd_run)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
