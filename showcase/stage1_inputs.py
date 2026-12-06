"""Find existing P3 inputs with explicit metadata and file associations."""
import argparse
from datetime import datetime, timezone
import os
from pathlib import Path

from build import fresh_catalogue, timestamp
from export_pinterest import write
from launch_p3 import catalogue_from_completed_export
from package_p2 import catalogue_from_phase33, read


def discover(roots, evidence_path, candidates_path, assets_path):
    files, folders = set(), set()
    ignored = {".git", ".venv", "node_modules", "__pycache__", "owner-review", "approved-web-assets"}
    for root in roots:
        if not root.is_dir():
            continue
        print(f"Looking for Firefly inputs under {root}", flush=True)
        for base, dirs, names in os.walk(root):
            path = Path(base)
            depth = len(path.relative_to(root).parts)
            dirs[:] = [d for d in dirs if d.lower() not in ignored and not d.startswith(".")] if depth < 6 else []
            folders.add(path)
            files.update(path / n for n in names if n.lower().endswith(".json"))

    now = datetime.now(timezone.utc)
    snapshots = []
    for path in [evidence_path] if evidence_path else sorted(files):
        try:
            if path.is_dir():
                load = catalogue_from_phase33 if (path / "provider-evidence.json").is_file() else catalogue_from_completed_export
                snapshot = load(path)
            elif path.name == "COMPLETE.json":
                if (path.parent / "catalogue.json").is_file():
                    snapshot = catalogue_from_completed_export(path.parent)
                elif (path.parent / "provider-evidence.json").is_file():
                    snapshot = catalogue_from_phase33(path.parent)
                else:
                    continue
                path = path.parent
            elif evidence_path or ("catalogue" in path.stem.lower() and not (path.parent / "COMPLETE.json").exists()):
                snapshot = read(path)
            else:
                continue
            fresh_catalogue(snapshot, now)
            snapshots.append((snapshot, path))
        except (OSError, ValueError, KeyError, TypeError) as error:
            if evidence_path:
                raise ValueError(f"Cannot use evidence at {path}: {error}") from error
    if not snapshots:
        raise ValueError("No fresh Elowen catalogue found. Supply a completed Firefly export or verified catalogue within 72 hours.")
    snapshot, snapshot_path = max(snapshots, key=lambda entry: timestamp(entry[0]["checked_at_utc"]))
    active = {key for key, record in fresh_catalogue(snapshot, now).items() if record["state"] == "active"}

    options = []
    for path in [candidates_path] if candidates_path else sorted(files):
        if not candidates_path and path.name.lower() in {"clearance-manifest.json", "catalogue.json", "review.json", "provider-evidence.json", "complete.json", "evidence-index.json"}:
            continue
        try:
            if path.stat().st_size > 10 * 1024 * 1024:
                continue
            rows = read(path)["listings"]
            rows = [row for row in rows if isinstance(row, dict) and row.get("id") in active
                    and {"title", "description", "category", "etsy_url", "assets"} <= row.keys()
                    and isinstance(row["assets"], list) and row["assets"]
                    and all(isinstance(a, dict) and {"file", "variant", "alt"} <= a.keys() for a in row["assets"])]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if len({row["id"] for row in rows}) < 20:
            continue
        possible = [assets_path] if assets_path else list(dict.fromkeys([path.parent, *sorted(
            folder for folder in folders if folder.name.lower() in {"assets", "etsy-images", "listing-images", "images", "source-images", "approved-web-assets"}
        )]))
        for root in possible:
            root = root.resolve()
            matched = {}
            for row in rows:
                available = []
                for asset in row["assets"]:
                    relative = Path(asset["file"])
                    image = (root / relative).resolve()
                    if (not relative.is_absolute() and image.is_relative_to(root)
                            and image.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"} and image.is_file()):
                        available.append(asset)
                if available:
                    matched.setdefault(row["id"], {**row, "assets": available})
            if len(matched) >= 20:
                options.append((list(matched.values()), root, path))
    if not options:
        raise ValueError("Could not match 20 active listings to local images. Supply the owner-review candidate JSON and its image root. The JSON must give explicit listing IDs, copy, categories and image paths; see showcase/PHASE-P3.md.")
    best = max(len(rows) for rows, _, _ in options)
    best_options = [option for option in options if len(option[0]) == best]
    if len(best_options) != 1:
        raise ValueError("Several candidate JSON or image roots match. Specify -Candidates and -SourceImages to select the intended owner-review material.")
    rows, root, path = best_options[0]
    print(f"Fresh Etsy evidence: {snapshot_path} ({snapshot['checked_at_utc']})", flush=True)
    print(f"Matched {len(rows)} active review candidates in {path}; image root: {root}", flush=True)
    return snapshot, rows, root


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", action="append", type=Path, default=[])
    parser.add_argument("--evidence", type=Path)
    parser.add_argument("--candidates", type=Path)
    parser.add_argument("--images", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    evidence, candidates, images = discover(args.root, args.evidence, args.candidates, args.images)
    write(args.output / "stage1-catalogue.json", evidence)
    write(args.output / "stage1-candidates.json", {"listings": candidates})
    write(args.output / "stage1-inputs.json", {"images": str(images)})
