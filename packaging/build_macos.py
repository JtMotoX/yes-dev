#!/usr/bin/env python3
"""Build and sign YesDev.app.

    uv run --no-project --python 3.13 --with-requirements requirements.txt \\
        --with-requirements packaging/macos-requirements.txt \\
        python packaging/build_macos.py --output DIR

macOS ties permissions to the signature. Signed with the same certificate, a new
build keeps them; signed ad hoc (--sign -), every build has to be allowed again.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
CERTIFICATE = "YesDev Code Signing"


def run(*command, **kwargs):
    return subprocess.run([str(c) for c in command], check=True, text=True, **kwargs)


def git(*args):
    return run("git", "-C", ROOT, *args, capture_output=True).stdout.strip()


# The menu bar's cloud, in units of a cloud 100 wide: lobes (centre x, centre y, radius)
# and base. Drawn with sharp edges; puffs' soft ones look blurry at this size.
CLOUD_LOBES = ((28, 31.4, 20), (50, 37.4, 26), (72, 30.4, 19), (40, 44.5, 17), (62, 42.1, 15))
CLOUD_BASE = (28, 11.4, 72, 35.4)
CLOUD_CENTRE = (49.5, 37.4)
CHECK = ((34, 37), (45, 48), (67, 25))
GREEN_TOP, GREEN_BOTTOM, GREEN_CHECK = "#5ACB6C", "#1C8037", "#1F8C3B"


def draw_icon(size: int, margin: float = 100 / 1024):
    """A green tile with a white cloud and a green check. The margin is Apple's; macOS
    puts a gray tile behind an icon that does not fill this shape."""
    from PIL import Image, ImageDraw
    side = size * max(4, 1024 // size)               # drawn large, then scaled down once
    edge, tile = margin * side, side * (1 - 2 * margin)
    k = tile * .86 / 83                              # the cloud is 83 units wide
    width = 9.5 if size <= 64 else 7.5               # a thin check disappears in lists

    def at(x, y):
        return side / 2 + (x - CLOUD_CENTRE[0]) * k, side / 2 + (y - CLOUD_CENTRE[1]) * k

    def dot(draw, x, y, r, fill):
        x, y = at(x, y)
        draw.ellipse((x - r * k, y - r * k, x + r * k, y + r * k), fill=fill)

    shape = Image.new("L", (side, side), 0)
    ImageDraw.Draw(shape).rounded_rectangle((edge, edge, edge + tile - 1, edge + tile - 1), tile * 185 / 824, fill=255)
    icon = Image.composite(Image.new("RGB", shape.size, GREEN_BOTTOM), Image.new("RGB", shape.size, GREEN_TOP),
                           Image.linear_gradient("L").resize(shape.size))
    draw = ImageDraw.Draw(icon)
    draw.rectangle((*at(*CLOUD_BASE[:2]), *at(*CLOUD_BASE[2:])), fill="white")
    for lobe in CLOUD_LOBES:
        dot(draw, *lobe, "white")
    draw.line([at(*p) for p in CHECK], fill=GREEN_CHECK, width=round(width * k))
    for point in CHECK:                              # round ends and corner
        dot(draw, *point, width / 2, GREEN_CHECK)
    icon.putalpha(shape)
    return icon.resize((size, size), Image.LANCZOS)


def make_icon(folder: Path) -> Path:
    """Every size an .icns holds, each drawn for itself."""
    path = folder / "YesDev.icns"
    draw_icon(1024).save(path, append_images=[draw_icon(size) for size in (32, 64, 128, 256, 512)])
    return path


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--output", type=Path, required=True, help="a folder that does not exist yet")
    p.add_argument("--sign", default=CERTIFICATE, help=f"certificate name (default: {CERTIFICATE}), or - for ad hoc")
    p.add_argument("--allow-dirty", action="store_true", help="for local testing: build uncommitted changes")
    a = p.parse_args()
    if sys.platform != "darwin":
        p.error("build this on a Mac")
    output = a.output.expanduser().resolve()
    if output.exists():
        p.error("the output folder already exists")
    dirty = bool(git("status", "--porcelain"))
    if dirty and not a.allow_dirty:
        p.error("commit your changes first, or use --allow-dirty for a test build")
    version = re.search(r"^## (\d+\.\d+\.\d+)", (ROOT / "CHANGELOG.md").read_text(), re.M).group(1)
    output.mkdir(parents=True)
    env = {**os.environ, "YESDEV_ICON": str(make_icon(output)), "YESDEV_VERSION": version,
           "YESDEV_BUILD": git("rev-list", "--count", "HEAD"),
           "YESDEV_COMMIT": git("rev-parse", "HEAD") + ("-dirty" if dirty else "")}
    run(sys.executable, "-m", "PyInstaller", "--noconfirm", "--log-level", "WARN", "--distpath", output / "dist",
        "--workpath", output / "work", ROOT / "packaging" / "YesDev.spec", env=env)
    app = output / "dist" / "YesDev.app"
    run("codesign", "--force", "--deep", "--sign", a.sign, app)
    run("codesign", "--verify", "--deep", "--strict", app)
    print(f"{app}\n{version}, commit {env['YESDEV_COMMIT']}, signed with {a.sign!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
