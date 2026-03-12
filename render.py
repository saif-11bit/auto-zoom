"""
Render the final zoomed video by applying the camera path to the raw recording.
Decodes frames via ffmpeg pipe, applies per-frame crop+scale in Python, encodes back.
"""

import json
import math
import os
import struct
import subprocess
import sys

import numpy as np
from PIL import Image


def render(recording_dir, output_path=None, output_width=1920, output_height=1080):
    """
    Render zoomed video by piping raw frames through Python for per-frame crop.
    """
    meta_path = os.path.join(recording_dir, "meta.json")
    camera_path = os.path.join(recording_dir, "camera.json")
    video_path = os.path.join(recording_dir, "raw.mp4")

    with open(meta_path) as f:
        meta = json.load(f)
    with open(camera_path) as f:
        camera_frames = json.load(f)

    if not output_path:
        output_path = os.path.join(recording_dir, "output.mp4")

    screen = meta["screen"]
    fps = meta["fps"]
    scale = screen["scale"]
    vid_w = screen["pixel_width"]
    vid_h = screen["pixel_height"]

    # Probe actual video dimensions (may differ from display if scaled)
    probe_cmd = [
        "ffprobe", "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height",
        "-of", "csv=p=0",
        video_path,
    ]
    probe = subprocess.run(probe_cmd, capture_output=True, text=True)
    if probe.returncode == 0 and probe.stdout.strip():
        parts = probe.stdout.strip().split(",")
        vid_w = int(parts[0])
        vid_h = int(parts[1])

    print(f"Source video: {vid_w}x{vid_h}")
    print(f"Output: {output_width}x{output_height}")
    print(f"Camera frames: {len(camera_frames)}")
    print(f"Rendering...")

    # Ensure output dimensions are even
    output_width = output_width // 2 * 2
    output_height = output_height // 2 * 2

    # Decoder: ffmpeg -> raw RGB frames
    decode_cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "warning",
        "-i", video_path,
        "-f", "rawvideo",
        "-pix_fmt", "rgb24",
        "-v", "quiet",
        "pipe:1",
    ]

    # Encoder: raw RGB frames -> output video
    encode_cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "warning",
        "-y",
        "-f", "rawvideo",
        "-pix_fmt", "rgb24",
        "-s", f"{output_width}x{output_height}",
        "-r", str(fps),
        "-i", "pipe:0",
        "-c:v", "libx264",
        "-preset", "medium",
        "-crf", "20",
        "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
        output_path,
    ]

    decoder = subprocess.Popen(decode_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    encoder = subprocess.Popen(encode_cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    frame_size = vid_w * vid_h * 3  # RGB24
    frame_idx = 0
    total_frames = len(camera_frames)

    # Recompute scale factor from actual video vs logical screen
    actual_scale = vid_w / screen["logical_width"]

    try:
        while True:
            raw = decoder.stdout.read(frame_size)
            if len(raw) < frame_size:
                break

            # Get camera parameters for this frame
            if frame_idx < total_frames:
                cf = camera_frames[frame_idx]
            elif camera_frames:
                cf = camera_frames[-1]
            else:
                cf = {"cx": screen["logical_width"] / 2, "cy": screen["logical_height"] / 2, "zoom": 1.0}

            zoom = cf["zoom"]
            cx_px = cf["cx"] * actual_scale
            cy_px = cf["cy"] * actual_scale

            # Compute crop region in pixel coordinates
            crop_w = vid_w / zoom
            crop_h = vid_h / zoom

            # Crop top-left
            x1 = cx_px - crop_w / 2
            y1 = cy_px - crop_h / 2

            # Clamp to bounds
            x1 = max(0, min(vid_w - crop_w, x1))
            y1 = max(0, min(vid_h - crop_h, y1))

            x1 = int(round(x1))
            y1 = int(round(y1))
            x2 = int(round(x1 + crop_w))
            y2 = int(round(y1 + crop_h))

            # Clamp again
            x2 = min(x2, vid_w)
            y2 = min(y2, vid_h)

            # Parse frame
            frame = np.frombuffer(raw, dtype=np.uint8).reshape(vid_h, vid_w, 3)

            # Crop
            cropped = frame[y1:y2, x1:x2]

            # Resize to output dimensions using Pillow LANCZOS (high quality)
            ch, cw = cropped.shape[:2]
            if cw != output_width or ch != output_height:
                img = Image.fromarray(cropped)
                img = img.resize((output_width, output_height), Image.LANCZOS)
                resized = np.asarray(img)
            else:
                resized = cropped

            encoder.stdin.write(resized.tobytes())

            frame_idx += 1
            if frame_idx % (fps * 2) == 0:
                elapsed = frame_idx / fps
                pct = (frame_idx / total_frames * 100) if total_frames else 0
                print(f"  {elapsed:.0f}s rendered ({pct:.0f}%)")

    except BrokenPipeError:
        pass
    finally:
        decoder.stdout.close()
        decoder.wait()
        if encoder.stdin:
            encoder.stdin.close()
        encoder.wait()

    if encoder.returncode != 0:
        stderr = encoder.stderr.read().decode() if encoder.stderr else ""
        print(f"Encoder error: {stderr[-500:]}", file=sys.stderr)
        sys.exit(1)

    print(f"\nDone! {frame_idx} frames rendered.")
    print(f"Output: {output_path}")
    return output_path



if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Render zoomed video")
    parser.add_argument("recording_dir", help="Recording directory")
    parser.add_argument("-o", "--output", default=None, help="Output video path")
    parser.add_argument("--width", type=int, default=1920, help="Output width")
    parser.add_argument("--height", type=int, default=1080, help="Output height")
    args = parser.parse_args()

    render(args.recording_dir, args.output, args.width, args.height)
