#!/usr/bin/env python3
"""Render a job summary in Markdown from the validation report.

Kept as a file rather than an inline heredoc so the workflow stays readable and
the formatting is testable on its own.

    python3 tools/summary.py assets/validation.json >> "$GITHUB_STEP_SUMMARY"
"""

from __future__ import annotations

import json
import os
import sys


def main() -> int:
    if len(sys.argv) < 2:
        print("## Asset factory build\n\nNo report path given.\n")
        return 0

    path = sys.argv[1]
    if not os.path.isfile(path):
        print("## Asset factory build\n\nValidation report was not produced, see the log.\n")
        return 0

    try:
        with open(path, encoding="utf-8") as handle:
            report = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"## Asset factory build\n\nReport unreadable: `{exc}`\n")
        return 0

    geometry = report["geometry"]
    skin = report["skin"]
    animation = report["animation"]
    material = report["material"]

    print("## Asset factory build\n")
    print(f"- **file**: `{report['file']}` — {report['bytes']:,} bytes")
    print(f"- **geometry**: {geometry['vertices']:,} verts, "
          f"{geometry['triangles']:,} tris, {geometry['primitives']} primitives")
    print(f"- **skeleton**: {skin['skins']} skin, {skin['joints']} joints")
    print(f"- **animation**: {animation['animations']} clip(s) "
          f"{animation['names']}, {animation['duration_seconds']}s")
    print(f"- **materials**: {material['materials']} {material['names']}")
    print(f"- **generator**: {report['scene']['generator']}")
    print("\nDownload the model from the **character-glb** artifact.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
