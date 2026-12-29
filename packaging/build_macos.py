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


def make_icon(folder: Path) -> Path:
    """The logo's tile: a green cloud with a check, hanging as in the menu bar."""
    sys.path.insert(0, str(ROOT))
    import random
    from PIL import Image, ImageDraw, ImageOps
    import puffs
    size, tile, margin = 1024, 824, 100              # Apple's icon grid
    icon = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(icon).rounded_rectangle((margin, margin, margin + tile, margin + tile), 185, fill="#14161C")
    random.seed(7)
    mask = ImageOps.flip(puffs._render_cloud(700, premultiply=False).split()[3])
    lit, dark = Image.new("RGBA", mask.size, "#56C868"), Image.new("RGBA", mask.size, "#1C7A30")
    cloud = Image.composite(dark, lit, Image.linear_gradient("L").resize(mask.size))
    cloud.putalpha(mask)
    icon.alpha_composite(cloud, ((size - mask.width) // 2, (size - mask.height) // 2))
    cx, cy, s = size / 2, size / 2 - 12, 8.2
    ImageDraw.Draw(icon).line([(cx - 13 * s, cy + .5 * s), (cx - 4.5 * s, cy + 9.5 * s), (cx + 13.5 * s, cy - 10 * s)],
                              fill="white", width=int(5.2 * s), joint="curve")
    path = folder / "YesDev.icns"
    icon.save(path)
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
