"""
Build a zip that Decky Loader can install ("Install plugin from ZIP file"
in Decky's developer settings). Run `pnpm run build` first.

    python scripts/package.py
"""

import json
import os
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NAME = "decky-time"
FILES = ["main.py", "plugin.json", "package.json", "LICENSE", "README.md", "dist/index.js"]
DIRS = ["py_modules"]


def main():
    if not os.path.exists(os.path.join(ROOT, "dist", "index.js")):
        raise SystemExit("dist/index.js missing: run `pnpm run build` first")
    version = json.load(open(os.path.join(ROOT, "package.json")))["version"]
    out_dir = os.path.join(ROOT, "out")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, f"{NAME}-v{version}.zip")
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in FILES:
            z.write(os.path.join(ROOT, f), f"{NAME}/{f}")
        for d in DIRS:
            for base, _, files in os.walk(os.path.join(ROOT, d)):
                if "__pycache__" in base:
                    continue
                for f in files:
                    full = os.path.join(base, f)
                    rel = os.path.relpath(full, ROOT).replace(os.sep, "/")
                    z.write(full, f"{NAME}/{rel}")
    print(out)


if __name__ == "__main__":
    main()
