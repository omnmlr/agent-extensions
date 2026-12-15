"""Exact-pixel change localization on a bounded, four-connected tile grid."""

from bisect import bisect_left
from dataclasses import dataclass, replace

TILE_SIZES = (32, 64, 128, 256)
_REGION_LIMIT = 32


@dataclass(slots=True)
class _Box:
    left: int
    top: int
    right: int
    bottom: int
    count: int

    def include(self, left, top, right, bottom, count):
        self.left = min(self.left, left)
        self.top = min(self.top, top)
        self.right = max(self.right, right)
        self.bottom = max(self.bottom, bottom)
        self.count += count


class RegionMap:
    """One aggregate per occupied tile, never a graph of individual pixels."""

    def __init__(self, tile_size: int):
        self.size = tile_size
        self.cells: dict[tuple[int, int], _Box] = {}

    def add_row(self, y: int, xs: list[int]) -> None:
        """Group the sorted coordinates from the existing exact comparison."""
        start = 0
        while start < len(xs):
            left = xs[start]
            col = left // self.size
            end = bisect_left(xs, (col + 1) * self.size, lo=start + 1)
            key = (col, y // self.size)
            right = xs[end - 1] + 1
            box = self.cells.get(key)
            if box is None:
                self.cells[key] = _Box(left, y, right, y + 1, end - start)
            else:
                box.include(left, y, right, y + 1, end - start)
            start = end

    def report(self) -> dict:
        pending = self.cells.copy()
        groups = []
        while pending:
            key, first = pending.popitem()
            group = replace(first)
            stack = [key]
            while stack:
                x, y = stack.pop()
                for neighbor in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                    cell = pending.pop(neighbor, None)
                    if cell is not None:
                        group.include(cell.left, cell.top, cell.right, cell.bottom, cell.count)
                        stack.append(neighbor)
            groups.append(group)
        groups.sort(key=lambda b: (-b.count, b.top, b.left, b.bottom, b.right))
        return {
            "tile_size_px": self.size, "adjacency": "shared-edge",
            "changed_tiles": len(self.cells), "region_count": len(groups),
            "regions": [
                {"changed_pixels": b.count,
                 "bounds_xyxy_exclusive": [b.left, b.top, b.right, b.bottom]}
                for b in groups[:_REGION_LIMIT]
            ],
            "omitted_regions": max(0, len(groups) - _REGION_LIMIT),
            "omitted_changed_pixels": sum(b.count for b in groups[_REGION_LIMIT:]),
        }
