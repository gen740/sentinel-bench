#!/usr/bin/env python3
"""Render the README charts from the recorded trial JSON (stdlib only)."""
import json
import statistics as stats
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"
ASSETS = ROOT / "docs" / "assets"
BEFORE = RESULTS / "before-20261211-145442-7Q7Ats"
AFTER = RESULTS / "after-20261211-152136-DGHbak"
ORANGE = "#ad3d16"
INK = "#172536"
MID = "#41566c"
GRID = "#d9e2ec"

def read(path):
    return json.loads(path.read_text())

def seconds(directory, artifact, case):
    rows = read(directory / f"{artifact}.json")["rows"]
    return [r["seconds"] for r in rows if case is None or r["case"] == case]

class Figure:
    def __init__(self, title, description, height):
        self.height = height
        self.parts = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="860" height="{height}" '
            f'viewBox="0 0 860 {height}" role="img" aria-labelledby="title desc">',
            f'<title id="title">{escape(title)}</title>',
            f'<desc id="desc">{escape(description)}</desc>',
            '<g font-family="system-ui, -apple-system, sans-serif">',
        ]
        self.rect(0, 0, 860, height, "#f6f9fc", 16)

    def rect(self, x, y, w, h, color, radius=0):
        self.parts.append(f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" '
                          f'fill="{color}" rx="{radius}"/>')

    def line(self, x, y, x2, y2, color=GRID, width=1, dashed=False):
        dash = ' stroke-dasharray="4 4"' if dashed else ""
        self.parts.append(f'<line x1="{x:.2f}" y1="{y:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" '
                          f'stroke="{color}" stroke-width="{width}"{dash}/>')

    def text(self, x, y, value, *, size=15, color=INK, weight=400, anchor="start"):
        self.parts.append(f'<text x="{x:.2f}" y="{y:.2f}" font-size="{size}" fill="{color}" '
                          f'font-weight="{weight}" text-anchor="{anchor}">{escape(str(value))}</text>')

    def save(self, filename):
        (ASSETS / filename).write_text("\n".join([*self.parts, "</g>", "</svg>"]) + "\n")

def installation():
    cases = [
        ("Small-file warm reads", "4,096 distinct files × 18 passes", "small", "file_read_warm", 5),
        ("Short-lived processes", "16,000 launches in series", "long", "spawn_serial", 2),
        ("Git build", "make phase only", "git", None, 3),
        ("Python with file I/O", "1,200 child processes in series", "python-io", "spawn_serial", 2),
        ("Vim build", "make phase only", "vim", None, 3),
        ("CPython build", "make phase only", "cpython", None, 3),
        ("Small-file stat", "Metadata only; 130 passes", "small", "file_stat", 5),
    ]
    f = Figure("Runtime before and after SentinelOne installation",
               "Selected workloads on one Apple Silicon Mac. Bars show after divided by before; duration labels show both original means.", 538)
    f.rect(22, 18, 78, 23, "#ffe4d4", 5)
    f.text(33, 34, "MAC ONLY", size=12, color=ORANGE, weight=700)
    f.text(25, 73, "Runtime after SentinelOne installation", size=29, weight=720)
    f.text(26, 100, "One Apple Silicon Mac  •  selected workloads  •  mean elapsed time per trial", color=MID)
    f.text(27, 142, "WORKLOAD", size=12, color=MID, weight=700)
    f.text(300, 142, "AFTER / BEFORE", size=12, color=MID, weight=700)
    f.text(750, 142, "BEFORE → AFTER", size=12, color=MID, weight=700, anchor="end")
    f.text(832, 142, "RATIO", size=12, color=MID, weight=700, anchor="end")
    x, scale = 300, 27
    for tick in (0, 1, 3, 6, 9, 11):
        at = x + tick * scale
        f.line(at, 157, at, 480, MID if tick == 1 else GRID, dashed=tick == 1)
        f.text(at, 501, f"{tick}×", size=12, color=MID, anchor="middle")
    for i, (label, detail, artifact, match, count) in enumerate(cases):
        pre, post = (seconds(d, artifact, match) for d in (BEFORE, AFTER))
        assert len(pre) == len(post) == count
        a, b = stats.mean(pre), stats.mean(post)
        ratio = b / a
        assert 0 < ratio < 11
        y = 179 + 46 * i
        f.text(26, y, label, size=16, weight=650)
        f.text(26, y + 17, f"{detail} · n={count}", size=12, color=MID)
        f.rect(x, y - 11, ratio * scale, 16, ORANGE if ratio > 1.05 else "#71849a", 3)
        f.text(750, y + 2, f"{a:.3g} → {b:.3g} s", size=14, anchor="end")
        f.text(832, y + 2, f"{ratio:.2f}×", size=16, color=ORANGE if ratio > 1.05 else MID, weight=700, anchor="end")
    f.text(622, 501, "Dashed line: baseline (1×)", size=12, color=MID)
    f.save("sentinelone-before-after.svg")

def virtual_machine():
    rg = read(RESULTS / "vz-rg-20261211-194629" / "comparison.json")["samples"]
    vim = read(RESULTS / "vz-vim-20261211-195619-IcPKrL" / "runs.json")
    choices = [
        ("mac", "mac", "Mac native", "#687e98"),
        ("guest_shared", "vm_shared", "VM · Mac shared folder", "#356aa1"),
        ("guest_local", "vm_local", "VM · internal disk", "#007368"),
    ]
    measurements = [[], []]
    for key, vkey, label, color in choices:
        search = [r["seconds"] for r in rg if r["condition"] == key and r["loops"] == 20]
        totals = []
        for trial in (1, 2, 3):
            phases = {r["phase"]: r["seconds"] for r in vim
                      if r["condition"] == vkey and r["trial"] == trial and r["exit_code"] == 0}
            assert set(phases) == {"extract", "configure", "make"}
            totals.append(phases["configure"] + phases["make"])
        assert len(search) == 6 and len(totals) == 3
        for series, values in zip(measurements, (search, totals), strict=True):
            series.append((label, color, stats.median(values)))
    f = Figure("Host or virtual machine: where the files live matters",
               "Two separate workloads. Three conditions per workload: Mac native, VM with a Mac shared folder and VM with its internal disk. Lower elapsed time is better.", 467)
    f.rect(22, 18, 101, 23, "#d8efea", 5)
    f.text(33, 34, "APPLE VZ VM", size=12, color="#006055", weight=700)
    f.text(25, 73, "The VM was fastest with its own disk", size=29, weight=720)
    f.text(26, 100, "Host SentinelOne unchanged  •  median elapsed seconds  •  shorter is better", color=MID)
    for panel, (title, limit, ticks) in enumerate([
        ("ripgrep search × 20  ·  n=6 per condition", 12, (0, 3, 6, 9, 12)),
        ("Vim configure + make -j4  ·  n=3 per condition", 50, (0, 10, 20, 30, 40, 50)),
    ]):
        y = 141 + panel * 159
        f.text(26, y, title, size=17, weight=700)
        x, w = 271, 510
        for tick in ticks:
            at = x + tick / limit * w
            f.line(at, y + 14, at, y + 103)
            f.text(at, y + 122, f"{tick}s", size=12, color=MID, anchor="middle")
        for i, (label, color, value) in enumerate(measurements[panel]):
            row = y + 33 + i * 28
            f.text(28, row + 4, label, size=15, weight=650 if i == 2 else 400)
            f.rect(x, row - 9, value / limit * w, 17, color, 3)
            f.text(832, row + 4, f"{value:.3f} s" if value < 1 else f"{value:.2f} s",
                   size=15, color=color if i == 2 else INK, weight=700, anchor="end")
    f.text(27, 448, "Different workload scales. Search excludes VM startup; the build excludes source extraction.", size=12, color=MID)
    f.save("apple-vz-workloads.svg")

if __name__ == "__main__":
    ASSETS.mkdir(parents=True, exist_ok=True)
    installation()
    virtual_machine()
