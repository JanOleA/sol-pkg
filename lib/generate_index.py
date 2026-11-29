#!/usr/bin/env python3
"""List the package index: package name -> its file in the database (see packages.py).

Usage:
    generate_index.py           list every package and its file; exit 2 if two
                                packages have the same name
"""
import json
import sys

from packages import build_index  # noqa: F401  (load_index etc. are in packages.py)


def render(index: dict[str, str]) -> str:
    return json.dumps(index, indent=4) + "\n"


def main() -> int:
    index, errors = build_index()
    for e in errors:
        print(f"error: {e}", file=sys.stderr)
    width = max((len(n) for n in index), default=0)
    for name, path in index.items():
        print(f"{name:<{width}}  {path}")
    print(f"{len(index)} packages", file=sys.stderr)
    return 2 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
