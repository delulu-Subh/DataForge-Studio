"""Regenerate the source-tree SHA-256 manifest for the current DataForge checkout.

This is intended for a local remediation workspace whose documented source files
may have changed after the original release ZIP was unpacked. Runtime and QA
folders are pruned using the same rules as release_audit.py.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path
import sys

# When run as ``python scripts/update_release_manifest.py``, the scripts folder
# is sys.path[0], so the adjacent audit module can be imported directly.
from release_audit import MANIFEST_PATH, _iter_project_files, _sha256  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
EXPLANATION = (
    "",
    "Excluded by design: virtual environments, instance data, uploads, datasets,",
    "SQLite databases, generated reports, exports, logs, caches and build artifacts.",
    "Audit evidence under docs/audits/ is allowed to remain unmanifested.",
    "The manifest updater does not delete or modify any source files.",
)


def regenerate(root: Path) -> Path:
    root = root.expanduser().resolve()
    manifest_path = root / MANIFEST_PATH
    files = sorted(
        (
            path for path in _iter_project_files(root)
            if path.relative_to(root).as_posix() != MANIFEST_PATH
        ),
        key=lambda path: path.relative_to(root).as_posix(),
    )
    lines = [
        "DataForge Studio source release manifest",
        f"Created UTC: {datetime.now(timezone.utc).isoformat()}",
        "Source scope: reporting-focused active product",
        f"Files: {len(files)}",
        "",
        "Included files (SHA-256):",
    ]
    for path in files:
        relative = path.relative_to(root).as_posix()
        lines.append(f"{_sha256(path)}  {relative}")
    lines.extend(EXPLANATION)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = manifest_path.with_name(manifest_path.name + ".tmp")
    temporary.write_text("\n".join(lines) + "\n", encoding="utf-8")
    temporary.replace(manifest_path)
    return manifest_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    path = regenerate(args.root)
    print(f"Updated source manifest: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
