#!/usr/bin/env python3
"""Create durable, checksummed local archives for survey campaign versions."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import zipfile
from pathlib import Path


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def archive_version(source: Path, destination: Path) -> dict:
    if not source.is_dir():
        raise FileNotFoundError(f"Source version directory not found: {source}")
    if destination.exists():
        raise FileExistsError(f"Refusing to overwrite preserved archive: {destination}")
    shutil.copytree(source, destination)
    files = []
    for path in sorted(destination.rglob("*")):
        if path.is_file():
            files.append({
                "path": path.relative_to(destination).as_posix(),
                "bytes": path.stat().st_size,
                "sha256": sha256(path),
            })
    manifest = {"source": str(source), "files": files}
    (destination / "archive-manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    # Append .zip to version labels such as "version-2.1"; with_suffix()
    # would incorrectly collapse that label to "version-2.zip".
    zip_path = destination.parent / f"{destination.name}.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
        for path in sorted(destination.rglob("*")):
            if path.is_file():
                archive.write(path, arcname=(destination.name + "/" + path.relative_to(destination).as_posix()))
    return {"directory": str(destination), "zip": str(zip_path), "files": len(files), "zip_bytes": zip_path.stat().st_size, "sha256": sha256(zip_path)}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--v1", type=Path, required=True)
    parser.add_argument("--v2", type=Path, required=True)
    parser.add_argument("--v21", type=Path, required=True)
    parser.add_argument("--archive-root", type=Path, required=True)
    args = parser.parse_args()
    root = args.archive_root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    versions = [
        ("version-1", args.v1.resolve()),
        ("version-2", args.v2.resolve()),
        ("version-2.1", args.v21.resolve()),
    ]
    report = {name: archive_version(source, root / name) for name, source in versions}
    (root / "preservation-report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
