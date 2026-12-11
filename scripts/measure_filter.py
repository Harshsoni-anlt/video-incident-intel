#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Print the frame counts quoted in the README. No API key, no network.

For every clip in data/sample/ (or the folder given as the first argument) it
runs the same decode, sampling and motion filter the app runs, and prints how
many frames were decoded, sampled and sent. It ends with the generated test
pattern the app uses when no clip is downloaded.

When data/sample/ holds exactly the four pinned clips (scripts/fetch_sample.py
checks their SHA-256), it also writes docs/filter-results.txt, the committed
record behind the README's table. Clips of your own are measured but never
written there.

    python scripts/fetch_sample.py --all     # once, downloads the four clips
    python scripts/measure_filter.py
    python scripts/measure_filter.py path/to/your/clips
"""

from __future__ import annotations

import datetime
import hashlib
import math
import platform
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend import config, pipeline  # noqa: E402

sys.path.insert(0, str(ROOT / "scripts"))
from fetch_sample import REPO as REPO_NAME, REVISION, SCENARIOS  # noqa: E402

RESULTS = ROOT / "docs" / "filter-results.txt"
# SAMPLE_FPS, MOTION_THRESHOLD, MAX_FRAMES, frames per request: the defaults the README's table uses.
DEFAULTS = (1.0, 0.02, 400, 12)
ROW = "{:<22} {:>8} {:>8} {:>5} {:>10} {:>13}"


def _requests(n: int) -> int:
    return math.ceil(n / config.frames_per_request())


def measure(path: Path, label: str) -> tuple[int, int, int]:
    p = pipeline.probe(path)
    _, s = pipeline.extract(path)
    decoded, sampled, sent = s["frames_total"], s["frames_sampled"], s["frames_kept"]
    out(ROW.format(
        f"{label} ({p.fps:.0f} fps)", decoded, sampled, sent,
        f"{_requests(sent)} -> {_requests(sampled)}",
        f"{100 * (1 - sent / sampled):.0f}%",
    ))
    return decoded, sampled, sent


LINES: list[str] = []


def out(line: str = "") -> None:
    print(line)
    LINES.append(line)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def main() -> None:
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data" / "sample"
    clips = sorted(folder.glob("*.mp4")) if folder.is_dir() else []
    pinned = {name: sha for name, (_, sha, _) in SCENARIOS.items()}
    hashes = {c.stem: _sha256(c) for c in clips}
    settings = (config.SAMPLE_FPS, config.MOTION_THRESHOLD, config.MAX_FRAMES, config.frames_per_request())
    record = len(sys.argv) == 1 and hashes == pinned and settings == DEFAULTS

    out(f"sample rate {config.SAMPLE_FPS:g} fps, motion threshold {config.MOTION_THRESHOLD:g}, "
          f"{config.frames_per_request()} frames per request")
    out(ROW.format("clip", "decoded", "sampled", "sent", "requests", "filter saved"))

    if clips:
        rows = [measure(c, c.stem) for c in clips]
        decoded, sampled, sent = (sum(col) for col in zip(*rows))
        out(ROW.format("total", decoded, sampled, sent, "", f"{100 * (1 - sent / sampled):.0f}%"))
        out(f"sampling kept {sampled} of {decoded} decoded frames "
            f"({100 * (1 - sampled / decoded):.1f}% dropped)")
    else:
        out("no .mp4 clips found; run: python scripts/fetch_sample.py --all")

    out("\ngenerated test pattern, 30 seconds (the app's sample when no clip is downloaded):")
    with tempfile.TemporaryDirectory() as tmp:
        measure(pipeline.make_test_clip(Path(tmp) / "test-pattern.mp4", 30, 15), "test-pattern")

    if not record:
        print(f"\nnot written to {RESULTS.relative_to(ROOT)}: that needs exactly the four pinned "
              "clips in data/sample/ (python scripts/fetch_sample.py --all) and the default "
              "SAMPLE_FPS, MOTION_THRESHOLD, MAX_FRAMES and FRAMES_PER_CALL, on Gemini")
        return
    import cv2
    import numpy
    head = [
        f"python scripts/measure_filter.py, run {datetime.date.today().isoformat()}",
        f"python {platform.python_version()}, opencv {cv2.__version__}, numpy {numpy.__version__}",
        f"clips: {REPO_NAME} at revision {REVISION}, SHA-256 checked",
        *(f"  {name}: {sha}" for name, sha in sorted(hashes.items())),
        "",
    ]
    RESULTS.write_text("\n".join(head + LINES) + "\n", encoding="utf-8")
    print(f"\nwritten to {RESULTS.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
