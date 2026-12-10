#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fetch one synthetic warehouse clip from NVIDIA's PhysicalAI SDG-Warehouse dataset.

The footage is fully synthetic (rendered in Isaac Sim): no real people, no
privacy question. Licensed OpenMDW 1.1 — see NOTICE.

Each scenario is pinned to one shard at one dataset revision, and the clip it
yields to a SHA-256, so everyone gets the clips the README's numbers were
measured on. The shards are 1-4 GB WebDataset tars, but each one starts with
its clip, so the script streams only that far: about 173 MB for the near-miss
clip and 16-25 MB for each of the others, 237 MB for all four.

    python scripts/fetch_sample.py                    # near-miss (default)
    python scripts/fetch_sample.py --scenario fire
    python scripts/fetch_sample.py --all
    python scripts/fetch_sample.py --list
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import tarfile
import urllib.error
import urllib.request
from pathlib import Path

REPO = "nvidia/PhysicalAI-WorldModel-Synthetic-Warehouse-Operations-Scenes"
# The dataset's commit as of 29 May 2026; the clips were first fetched from it on 1 Aug 2026.
REVISION = "d5b88d3abcf659f304a107f4336b71b4e2159133"
BASE = f"https://huggingface.co/datasets/{REPO}/resolve/{REVISION}"
OUT = Path(__file__).resolve().parent.parent / "data" / "sample"

# Scenario -> (shard, SHA-256 of the first clip in it, description). 1920x1080,
# 30 fps, fixed CCTV-style cameras, 9-15 seconds each.
SCENARIOS = {
    "nearmiss": ("rgb/forklift_human_nearmiss/nearmiss-rgb-00112.tar",
                 "21e053dc180f49c67bc207de621c578c27a9fff713942c8f01728b1fc6425cf8",
                 "Forklift passes close to a worker"),
    "fire": ("rgb/warehouse_fire/fire-rgb-00124.tar",
             "0dc0c8bae8958c9c9391285ba434b5ce429bb143a895506a28f1476c1ab1504b",
             "Ignition followed by worker evacuation"),
    "collision": ("rgb/forklift_shelf_collision/forklift_collision-rgb-00113.tar",
                  "415111cd22235b9b0ce167df18127eef49d49ea3af4906eb4357ef1c21cec591",
                  "Forklift drives into a shelf"),
    "pickup": ("rgb/warehouse_box_pickup/box_pickup-rgb-00106.tar",
               "64da3681c04c1e3503420c4f63c13c5de2cf9492d8eebd4d2ab0678b4eaf541e",
               "Routine box pickup — the negative case"),
}


def fetch(scenario: str) -> Path:
    shard, sha256, blurb = SCENARIOS[scenario]
    print(f"{scenario}: {blurb}")
    print(f"  streaming {Path(shard).name} until its clip…")

    OUT.mkdir(parents=True, exist_ok=True)
    dest = OUT / f"{scenario}.mp4"
    req = urllib.request.Request(f"{BASE}/{shard}", headers={"User-Agent": "fetch_sample/1.0"})
    with urllib.request.urlopen(req, timeout=180) as r, tarfile.open(fileobj=r, mode="r|") as tf:
        for member in tf:
            if not member.isfile():
                continue
            if member.name.lower().endswith(".mp4"):
                data = tf.extractfile(member).read()
                got = hashlib.sha256(data).hexdigest()
                if got != sha256:
                    raise SystemExit(f"  {member.name} has SHA-256 {got}, expected {sha256}. "
                                     "Not saved: it is not the clip the README was measured on.")
                dest.write_bytes(data)
                print(f"  saved {dest} ({len(data) / 1e6:.0f} MB, SHA-256 matches)")
                return dest
            # Guard against streaming a whole shard if the layout ever changes.
            if member.size > 400e6:
                break
    raise SystemExit("Streamed past the start of the shard without finding an MP4.")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenario", choices=sorted(SCENARIOS), default="nearmiss")
    ap.add_argument("--all", action="store_true", help="fetch one clip per scenario")
    ap.add_argument("--list", action="store_true", help="show the scenarios and exit")
    a = ap.parse_args()

    if a.list:
        for k, (_, _, blurb) in sorted(SCENARIOS.items()):
            print(f"  {k:10s} {blurb}")
        return

    try:
        for s in sorted(SCENARIOS) if a.all else [a.scenario]:
            fetch(s)
    except urllib.error.URLError as e:
        raise SystemExit(f"Could not reach Hugging Face: {e}. Check your connection and retry.")

    print("\nDone. Start the app with ./run.sh, then upload the clip from data/sample/.")


if __name__ == "__main__":
    sys.exit(main())
