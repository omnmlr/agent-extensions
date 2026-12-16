"""Build a compact, timestamped contact sheet without extra decode or dependencies."""

from __future__ import annotations

# Only fixed, generated label characters are drawn. Do not interpret text from media.
_FONT = {
    "0": "111101101101111", "1": "010110010010111", "2": "111001111100111",
    "3": "111001111001111", "4": "101101111001001", "5": "111100111001111",
    "6": "111100111101111", "7": "111001010010010", "8": "111101111101111",
    "9": "111101111001111", ".": "000000000000010", " ": "000000000000000",
    "F": "111100110100100", "C": "111100100100111", "B": "110101110101110",
    "A": "010101111101101",
}
_COLS = 3
_CELL_W, _CELL_H = 320, 224
_PAD, _LABEL = 8, 24
_BG = b"\x12\x1c\x2a\xff"
_INK = b"\xed\xf5\xff\xff"


def _write_label(canvas, w, x, y, label):
    scale = 3
    for i, char in enumerate(label):
        for j, bit in enumerate(_FONT[char]):
            if bit != "1":
                continue
            px = x + scale * (i * 4 + j % 3)
            py = y + scale * (j // 3)
            for dy in range(scale):
                offset = ((py + dy) * w + px) * 4
                canvas[offset:offset + scale * 4] = _INK * scale


def _placed_image(canvas, sheet_w, cell_x, cell_y, width, height, pixels):
    max_w = _CELL_W - 2 * _PAD
    max_h = _CELL_H - _LABEL - _PAD
    fit = min(max_w / width, max_h / height, 1)
    w, h = max(1, int(width * fit)), max(1, int(height * fit))
    x, y = cell_x + (_CELL_W - w) // 2, cell_y + _LABEL + (max_h - h) // 2
    x_offsets = [4 * min(width - 1, (2 * col + 1) * width // (2 * w)) for col in range(w)]
    # Center-point sampling is local and deterministic. High-resolution
    # originals/crops stay in the pack for checking subtle text or pixels.
    for row in range(h):
        source = 4 * width * min(height - 1, (2 * row + 1) * height // (2 * h))
        target = ((y + row) * sheet_w + x) * 4
        if w == width:
            canvas[target:target + w * 4] = pixels[source:source + w * 4]
        else:
            canvas[target:target + w * 4] = b"".join(
                pixels[source + col:source + col + 4] for col in x_offsets
            )
    return [x, y, x + w, y + h]


def make_sheet(visual, pictures, focus_pictures, check):
    """Return RGBA contact sheet with exact source and placement metadata."""
    entries = []
    frame_ids, focus_ids = {}, {}
    for count, (frame, picture) in enumerate(zip(visual["frames"], pictures), 1):
        label = f"F{count:02d}"
        frame_ids[frame["probe_index"]] = label
        entries.append((label, "full-preview", frame, picture))
    for side, side_name in (("before", "CB"), ("after", "CA")):
        if side in focus_pictures:
            receipt, picture = focus_pictures[side]
            focus_ids[side] = side_name
            entries.append((side_name, "focused-crop", receipt, picture))
    cols = min(len(entries), _COLS)
    rows = (len(entries) + cols - 1) // cols
    sheet_w, sheet_h = cols * _CELL_W, rows * _CELL_H
    pixels = bytearray(_BG * (sheet_w * sheet_h))
    tiles = []
    for i, (key, kind, receipt, (stamp, w, h, rgba)) in enumerate(entries):
        check()
        x, y = (i % cols) * _CELL_W, (i // cols) * _CELL_H
        _write_label(pixels, sheet_w, x + _PAD, y + 5, f"{key} {stamp:.6f}")
        tile = {
            "id": key, "kind": kind, "time_s": stamp,
            "artifact": {"file": receipt["file"], "sha256": receipt["sha256"],
                         "width": w, "height": h},
            "image_bounds": _placed_image(pixels, sheet_w, x, y, w, h, rgba),
        }
        if "preview_bounds" in receipt:
            tile["preview_bounds"] = receipt["preview_bounds"]
            tile["preview_id"] = frame_ids[receipt["probe_index"]]
        tiles.append(tile)
    return (sheet_w, sheet_h, pixels), tiles, frame_ids, focus_ids


def make_manifest(result, overview, tiles, frame_ids, focus_ids):
    visual, signal = result["visual"], result.get("signal", {})
    timeline = visual["timeline"]
    observations = []
    for cue in timeline["candidates"]:
        observations.append({
            "last_before_s": cue["after_s"], "first_observed_s": cue["observed_s"],
            "before_tile": frame_ids.get(cue["before_probe_index"]),
            "after_tile": frame_ids.get(cue["after_probe_index"]),
            "focus_tiles": focus_ids if "focus_pair" in cue else None,
            "approximate_region_grid": cue["approximate_region_grid"],
            "overlapping_audio_blocks": cue["overlapping_audio_blocks"],
        })
    return {
        "schema": "agent-extensions.perception/review-pack/v1",
        "window": result["window"],
        "overview": overview,
        "sheet_bounds": "left-top-right-bottom-exclusive-in-overview-pixels",
        "tiles": tiles,
        "observations": observations,
        "analysis_grid": timeline["grid_pixels"],
        "grid_bounds": timeline["region_order"],
        "probe_focus_per_mille": timeline.get("probe_focus_per_mille"),
        "sampling": {**visual["sampling_gaps"], "probe_count": visual["probe_count"],
                     "omitted_candidates": timeline["omitted_candidates"]},
        "audio": {"status": timeline["audio_status"], "origin": "media-start",
                  "stream_index": result["media"].get("audio", {}).get("index"),
                  "timing_jumps": signal.get("timing_jumps"),
                  "sample_rate_hz": signal.get("sample_rate_hz"),
                  **({"onsets": signal["onsets"]} if "onsets" in signal else {})},
        "limitations": [
            "Thumbnail previews are sampled, not continuous; check original frames for detail.",
            "Visible changes are candidates; regions are approximate.",
            "A measured audio block can overlap a visual bracket without the sound occurring inside it.",
            "No audio waveform, transcript, sound classification, synchronization verdict or model interpretation.",
        ],
    }
