"""Extract a few review frames from a video so Claude can inspect them.

Usage:  python -m agent.visual <media> [frame_count]
Prints the frame paths. Claude then opens each PNG/JPG with its Read tool.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
FRACTIONS = (0.2, 0.5, 0.8)
DEFAULT_DURATION = 5.0
DEFAULT_OUT_DIR = "tmp_frames"


def timestamps(duration: float, count: int) -> List[float]:
    n = max(1, min(int(count), len(FRACTIONS)))
    base = max(0.5, float(duration))
    return [round(base * fraction, 2) for fraction in FRACTIONS[:n]]


def ffmpeg_command(src: Path, ts: float, target: Path) -> List[str]:
    return [
        "ffmpeg", "-y", "-loglevel", "error",
        "-ss", str(ts), "-i", str(src),
        "-frames:v", "1", "-q:v", "3", str(target),
    ]


def probe_duration(src: Path) -> float:
    try:
        proc = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(src),
            ],
            capture_output=True, text=True, timeout=20, check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return max(0.5, float(proc.stdout.strip()))
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return DEFAULT_DURATION


def extract_frames(media: str, out_dir: str = DEFAULT_OUT_DIR, count: int = 3) -> List[Path]:
    src = Path(media)
    if not src.is_file():
        raise FileNotFoundError(f"Media not found: {media}")
    if src.suffix.lower() in IMAGE_EXTS:
        return [src]

    out = Path(out_dir)
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True, exist_ok=True)

    frames: List[Path] = []
    for index, ts in enumerate(timestamps(probe_duration(src), count), start=1):
        target = out / f"{src.stem}_frame_{index}.jpg"
        proc = subprocess.run(
            ffmpeg_command(src, ts, target),
            capture_output=True, text=True, timeout=60, check=False,
        )
        if proc.returncode == 0 and target.exists():
            frames.append(target)
    if not frames:
        raise RuntimeError("No frames could be extracted. Check that FFmpeg is installed.")
    return frames


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Extract review frames for visual QA.")
    parser.add_argument("media")
    parser.add_argument("frame_count", nargs="?", type=int, default=3)
    args = parser.parse_args(argv)
    try:
        for frame in extract_frames(args.media, count=args.frame_count):
            print(frame)
    except (OSError, RuntimeError) as exc:
        print(f"visual check failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
