"""Inspect Field Shift caches; cleanup can only target explicit incomplete files."""
from __future__ import annotations

import argparse
import os
from collections import defaultdict
from pathlib import Path


def cache_root() -> Path:
    return Path(os.getenv("FIELD_SHIFT_CACHE_DIR") or Path(__file__).resolve().parents[1] / ".cache")


def inspect(root: Path):
    if not root.exists():
        print(f"Cache directory does not exist: {root}")
        return
    groups = defaultdict(lambda: [0, 0])
    for path in root.rglob("*"):
        if path.is_file():
            try:
                rel = path.relative_to(root)
                group = rel.parts[0] if rel.parts else "root"
                groups[group][0] += 1
                groups[group][1] += path.stat().st_size
            except OSError:
                continue
    print(f"Cache root: {root}")
    for group, (count, size) in sorted(groups.items()):
        print(f"{group}: files={count}, bytes={size}")


def cleanup_incomplete(root: Path, confirm: bool):
    candidates = [path for path in root.rglob("*") if path.is_file() and
        (path.name.casefold().endswith((".part", ".part.zip")) or
         path.name.casefold().startswith("partial_") or ".partial." in path.name.casefold())]
    print(f"Incomplete-file candidates: {len(candidates)}")
    for path in candidates:
        print(path)
    if not confirm:
        print("Dry run only. Pass --confirm to remove these incomplete files.")
        return
    removed = 0
    for path in candidates:
        # Deliberately never target ordinary files, processed outputs, or summaries.
        if (path.name.casefold().endswith((".part", ".part.zip")) or
                path.name.casefold().startswith("partial_") or ".partial." in path.name.casefold()):
            path.unlink(missing_ok=True)
            removed += 1
    print(f"Removed {removed} incomplete files. Validated data was not selected.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("inspect", "cleanup-incomplete"))
    parser.add_argument("--root", type=Path, default=cache_root())
    parser.add_argument("--confirm", action="store_true", help="perform incomplete-file cleanup (otherwise dry run)")
    args = parser.parse_args()
    if args.command == "inspect":
        inspect(args.root)
    else:
        cleanup_incomplete(args.root, args.confirm)


if __name__ == "__main__":
    main()
