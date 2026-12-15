"""Compare global and grouped bounds on lossless, synthetic screenshot pairs.

No browser, display, websites, test accounts, downloads or user screenshots.
"""

import argparse
import json
from pathlib import Path
import statistics
import tempfile
import time

from agent_extensions import perception


def _area(bounds):
    x0, y0, x1, y1 = bounds
    return (x1 - x0) * (y1 - y0)


def _pair(root, width, height, edits):
    before, after = root / "before.png", root / "after.png"
    data = bytearray(b"\x18\x20\x39\xff") * (width * height)
    before.write_bytes(perception._png(width, height, data))
    for x0, y0, x1, y1 in edits:
        replacement = b"\xe5\xd9\x7f\xff" * (x1 - x0)
        for y in range(y0, y1):
            data[(width*y + x0)*4:(width*y + x1)*4] = replacement
    after.write_bytes(perception._png(width, height, data))
    return before, after


def _measure(case, width, height, edits, rounds):
    # All edits are disjoint. This is a known geometry check, not a detector
    # of semantic defects. Summed group areas need not be a union in general.
    expected = sum(map(_area, edits))
    variants = {"global": None, "fine": 32, "coarse": 256, "fine_mask": 32}
    if width > 1920:
        variants = {"global": None, "fine_mask": 32}
    times = {key: [] for key in variants}
    evidence = {}
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        before, after = _pair(root, width, height, edits)
        keys = list(variants)
        for run in range(rounds):
            for name in keys:
                destination = root / f"mask-{run}" if name == "fine_mask" else None
                start = time.perf_counter()
                result = perception.inspect_media(
                    before, mode="compare", other=after, regions=variants[name],
                    mask_output=destination,
                )["comparison"]
                times[name].append((time.perf_counter() - start) * 1000)
                if result["changed_pixels"] != expected:
                    raise RuntimeError("Comparison lost a known change")
                report = result.get("region_map")
                if report is None:
                    areas = _area(result["bounds_xyxy_exclusive"])
                    groups = 1
                else:
                    if report["omitted_regions"]:
                        raise RuntimeError("Fixture exceeded the complete reporting budget")
                    if sum(r["changed_pixels"] for r in report["regions"]) != expected:
                        raise RuntimeError("Grouped count differs from known changes")
                    areas = sum(_area(r["bounds_xyxy_exclusive"]) for r in report["regions"])
                    groups = report["region_count"]
                evidence[name] = {"reported_boxes": groups, "sum_box_areas_px": areas}
            keys.append(keys.pop(0))
    for name in variants:
        evidence[name]["median_ms"] = round(statistics.median(times[name]), 2)
    return {"case": case, "dimensions": [width, height], "known_changed_pixels": expected,
            "rounds": rounds, "methods": evidence}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rounds", type=int, choices=range(1, 8), default=3)
    parser.add_argument("--stress", action="store_true",
                        help="Instead compare two 8192×2048 images. Allow ample RAM.")
    args = parser.parse_args()
    if args.stress:
        cases = [("max-repaint", 8192, 2048, [(0, 0, 8192, 2048)])]
    else:
        cases = [
            ("separated", 1920, 1080, [(8, 8, 32, 32), (1556, 24, 1756, 88),
                                      (1840, 1036, 1912, 1072)]),
            ("shared-coarse-cell", 1920, 1080, [(16, 16, 24, 24), (210, 210, 218, 218)]),
            ("repaint", 1920, 1080, [(0, 0, 1920, 1080)]),
        ]
    print(json.dumps([_measure(*case, args.rounds) for case in cases], indent=2))


if __name__ == "__main__":
    main()
