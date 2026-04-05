#!/usr/bin/env python3
import hashlib
from pathlib import Path
from collections import defaultdict

# CHANGE THIS if your folder is different:
ROOT = Path("/mnt/ganymede/The Vatican Archives/vesperautofeed")

# Allowed media extensions (match your bot config)
ALLOWED_EXTS = {
    ".jpg", ".jpeg", ".png", ".webp", ".gif",
    ".apng", ".bmp", ".tiff", ".tif", ".avif",
}

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(1024 * 1024)  # 1MB
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()

def main():
    if not ROOT.is_dir():
        print(f"ERROR: folder not found: {ROOT}")
        return

    files = [p for p in ROOT.rglob("*") if p.is_file() and p.suffix.lower() in ALLOWED_EXTS]
    print(f"Scanning {len(files)} file(s) under: {ROOT}")

    by_hash = defaultdict(list)

    for i, p in enumerate(files, 1):
        try:
            d = sha256_file(p)
            by_hash[d].append(p)
        except Exception as e:
            print(f"FAILED: {p} ({type(e).__name__})")

        if i % 100 == 0:
            print(f"  ... {i}/{len(files)} scanned")

    dup_groups = [(h, ps) for h, ps in by_hash.items() if len(ps) > 1]
    dup_groups.sort(key=lambda x: len(x[1]), reverse=True)

    if not dup_groups:
        print("No duplicates found ✅")
        return

    print(f"\nFound {len(dup_groups)} duplicate hash group(s):\n")

    total_dupe_files = 0
    for idx, (h, ps) in enumerate(dup_groups, 1):
        print(f"Group {idx}: {len(ps)} files share hash {h[:12]}…")
        # Print full paths so you can delete confidently
        for p in sorted(ps):
            print(f"  {p}")
        print()
        # count duplicates beyond the first "keeper"
        total_dupe_files += (len(ps) - 1)

    print(f"Total duplicate files beyond keepers: {total_dupe_files}")
    print("\nTip: for each group, keep one file and delete the rest.")
