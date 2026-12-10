#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Print the frame counts quoted in the README. No API key, no network.

For every clip in data/sample/ (or the folder given as the first argument) it
runs the same decode, sampling and motion filter the app runs, and prints how
many frames were decoded, sampled and sent. It ends with the generated test
pattern the app analyses on first start.

    python scripts/fetch_sample.py --all     # once, downloads the four clips
    python scripts/measure_filter.py
    python scripts/measure_filter.py path/to/your/clips
"""

from __future__ import annotations

import math
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend import config, pipeline  # noqa: E402

ROW = "{:<22} {:>8} {:>8} {:>5} {:>10} {:>13}"


def _requests(n: int) -> int:
    return math.ceil(n / config.frames_per_request())


def measure(path: Path, label: str) -> tuple[int, int, int]:
    p = pipeline.probe(path)
    _, s = pipeline.extract(path)
    decoded, sampled, sent = s["frames_total"], s["frames_sampled"], s["frames_kept"]
    print(ROW.format(
        f"{label} ({p.fps:.0f} fps)", decoded, sampled, sent,
        f"{_requests(sent)} -> {_requests(sampled)}",
        f"{100 * (1 - sent / sampled):.0f}%",
    ))
    return decoded, sampled, sent


def main() -> None:
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data" / "sample"
    clips = sorted(folder.glob("*.mp4")) if folder.is_dir() else []

    print(f"sample rate {config.SAMPLE_FPS:g} fps, motion threshold {config.MOTION_THRESHOLD:g}, "
          f"{config.frames_per_request()} frames per request")
    print(ROW.format("clip", "decoded", "sampled", "sent", "requests", "filter saved"))

    if clips:
        rows = [measure(c, c.stem) for c in clips]
        decoded, sampled, sent = (sum(col) for col in zip(*rows))
        print(ROW.format("total", decoded, sampled, sent, "", f"{100 * (1 - sent / sampled):.0f}%"))
        print(f"sampling kept {sampled} of {decoded} decoded frames "
              f"({100 * (1 - sampled / decoded):.1f}% dropped)")
    else:
        print("no .mp4 clips found; run: python scripts/fetch_sample.py --all")

    print("\ngenerated test pattern, 30 seconds (what the app analyses on first start):")
    with tempfile.TemporaryDirectory() as tmp:
        measure(pipeline.make_test_clip(Path(tmp) / "test-pattern.mp4", 30, 15), "test-pattern")


if __name__ == "__main__":
    main()
