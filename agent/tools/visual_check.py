import base64
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List

import requests

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}


def _get_duration(video_path: Path) -> float:
    try:
        proc = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(video_path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return max(0.5, float(proc.stdout.strip()))
    except Exception:
        pass
    return 5.0


def extract_frames(
    media_path: str,
    frame_count: int = 3,
    out_dir: str = "tmp_frames",
) -> List[Path]:
    src = Path(media_path)
    if not src.exists():
        raise FileNotFoundError(f"Media not found: {media_path}")

    if src.suffix.lower() in IMAGE_EXTS:
        return [src]

    out = Path(out_dir)
    if out.exists():
        shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True, exist_ok=True)

    count = max(1, min(frame_count, 3))
    duration = _get_duration(src)
    fractions = [0.2, 0.5, 0.8][:count]

    frames: List[Path] = []
    for idx, frac in enumerate(fractions, start=1):
        ts = round(duration * frac, 2)
        frame_file = out / f"{src.stem}_frame_{idx}.jpg"
        proc = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-ss",
                str(ts),
                "-i",
                str(src),
                "-frames:v",
                "1",
                "-q:v",
                "3",
                str(frame_file),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if proc.returncode == 0 and frame_file.exists():
            frames.append(frame_file)
    return frames


def verify_visual(
    media_path: str,
    prompt: str = "Inspect these frames for visual bugs, clipping, layout overlap, blur, or missing elements.",
    frame_count: int = 3,
) -> Dict[str, Any]:
    try:
        frames = extract_frames(media_path, frame_count=frame_count)
    except Exception as exc:
        return {"ok": False, "error": f"Frame extraction failed: {exc}"}

    if not frames:
        return {"ok": False, "error": "No frames extracted by FFmpeg."}

    api_key = (re.split(r"[,\s;]+", os.environ.get("GEMINI_API_KEY", "").strip()) or [""])[0]
    model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash").strip()
    frame_paths = [str(f) for f in frames]

    if not api_key:
        return {
            "ok": True,
            "passed": None,
            "frames": frame_paths,
            "verdict": "Frames extracted (GEMINI_API_KEY missing; skipped Gemini Vision call).",
        }

    parts: List[Dict[str, Any]] = [
        {
            "text": (
                f"{prompt}\n"
                "Reply concisely in plain text with: STATUS: PASS or FAIL, then up to 4 short bullet findings."
            )
        }
    ]
    for f in frames:
        b64 = base64.b64encode(f.read_bytes()).decode("ascii")
        mime = "image/png" if f.suffix.lower() == ".png" else "image/jpeg"
        parts.append({"inline_data": {"mime_type": mime, "data": b64}})

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:generateContent"
    )
    try:
        resp = requests.post(
            url,
            headers={"x-goog-api-key": api_key},
            json={"contents": [{"parts": parts}], "generationConfig": {"temperature": 0.1, "thinkingConfig": {"thinkingBudget": 0}}},
            timeout=45,
        )
        if not resp.ok:
            return {
                "ok": False,
                "frames": frame_paths,
                "error": f"Gemini Vision HTTP {resp.status_code}: {resp.text[:240]}",
            }
        verdict = resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
        passed = "STATUS: FAIL" not in verdict.upper()
        return {"ok": True, "passed": passed, "frames": frame_paths, "verdict": verdict}
    except Exception as exc:
        return {"ok": False, "frames": frame_paths, "error": f"Gemini Vision error: {exc}"}
