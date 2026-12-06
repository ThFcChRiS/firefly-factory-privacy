"""Copy approved Pinterest inputs to an existing Google Drive mount."""
import argparse
from datetime import datetime, timezone
import json
from io import BytesIO
from pathlib import Path
import shutil
import tempfile

from PIL import Image

from build import hash_bytes, listing_digest, verified_listings
from package_p2 import catalogue_from_phase33, read


def write(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def export(evidence, manifest, assets, drive, *, required_count=None, phase="P2"):
    now = datetime.now(timezone.utc)
    candidates = list(verified_listings(manifest, evidence, now))
    approved, eligible, pending = [], set(), []
    assets = assets.resolve()
    with tempfile.TemporaryDirectory() as work:
        staging = Path(work)
        promos = staging / "approved-web-assets"
        promos.mkdir()
        for item in candidates:
            files = []
            reason = None
            for asset in item["assets"]:
                if set(asset) != {"variant", "file", "sha256", "alt"}:
                    reason = "REQUIRE_SANITISED_ASSET_MANIFEST"
                    break
                source = (assets / asset["file"]).resolve()
                if not source.is_relative_to(assets) or not source.is_file():
                    reason = "APPROVED_SOURCE_MISSING"
                    break
                if source.stat().st_size > 5 * 1024 * 1024:
                    reason = "SOURCE_EXCEEDS_WEB_EXPORT_LIMIT"
                    break
                data = source.read_bytes()
                if hash_bytes(data) != asset["sha256"]:
                    reason = "SOURCE_HASH_MISMATCH"
                    break
                with Image.open(BytesIO(data)) as photo:
                    if (photo.format not in {"JPEG", "PNG", "WEBP"} or photo.width > 1500 or photo.height > 1500
                            or getattr(photo, "is_animated", False)
                            or set(photo.info) & {"exif", "xmp", "XML:com.adobe.xmp", "iptc", "photoshop", "comment"}
                            or getattr(photo, "text", {})):
                        reason = "REQUIRE_EXISTING_SANITISED_WEB_RESOLUTION_ASSET"
                        break
                with Image.open(BytesIO(data)) as photo:
                    photo.verify()
                relative = asset["file"]
                if relative not in {source.relative_to(assets).as_posix(), str(source.relative_to(assets))}:
                    reason = "ASSET_PATH_MUST_BE_RELATIVE"
                    break
                files.append((source.relative_to(assets), data))
            if reason:
                pending.append({"listing_id": item["id"], "variant": asset["variant"], "reason": reason})
                continue
            for name, data in files:
                destination = promos / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                if not destination.exists():
                    with destination.open("xb") as stream:
                        stream.write(data)
            fields = ("id", "title", "description", "category", "etsy_url", "quality", "fulfilment", "assets", "web_approval")
            entry = {key: item[key] for key in fields}
            entry["web_approval"] = {key: entry["web_approval"][key] for key in ("at", "sha256")}
            if listing_digest(entry) != item["web_approval"]["sha256"]:
                raise ValueError("Sanitised manifest changed an approved listing")
            approved.append(entry)
            eligible.add(item["id"])
        pending_ids = {entry["listing_id"] for entry in pending}
        pending.extend({"listing_id": item["id"], "reason": "ACTIVE_CLEARANCE_OR_WEBSITE_APPROVAL_UNVERIFIED"}
                       for item in manifest["listings"] if item["id"] not in eligible | pending_ids)
        if required_count is not None and len(approved) != required_count:
            raise ValueError(f"Verified {len(approved)} eligible listings, expected {required_count}: {pending}")
        public_records = []
        for row in evidence["listings"]:
            entry = {key: row[key] for key in ("listing_id", "state") if key in row}
            public_records.append(entry)
        write(staging / "catalogue.json", {**{key: evidence[key] for key in ("shop_id", "checked_at_utc")},
                                         "listings": public_records})
        clearance = {"pinterest_production": "HOLD", "listings": approved}
        if phase == "P3":
            clearance["etsy_production"] = "HOLD"
        write(staging / "clearance-manifest.json", clearance)
        write(staging / "pending-owner-review.json", pending)
        index = {p.relative_to(staging).as_posix(): hash_bytes(p.read_bytes())
                 for p in sorted(staging.rglob("*")) if p.is_file()}
        write(staging / "evidence-index.json", index)
        target = drive / now.strftime(f"{phase}-%Y%m%dT%H%M%S%fZ")
        shutil.copytree(staging, target)
        for key, digest in index.items():
            if hash_bytes((target / key).read_bytes()) != digest:
                raise OSError(f"Drive readback did not match {key}")
        index_hash = hash_bytes((staging / "evidence-index.json").read_bytes())
        if hash_bytes((target / "evidence-index.json").read_bytes()) != index_hash:
            raise OSError("Drive evidence index did not match")
        write(target / "COMPLETE.json", {"index_sha256": index_hash, "eligible_listings": len(approved)})
    print(f"Verified {len(index)} files on the mounted Drive. Eligible listings: {len(approved)}")
    print(f"Drive folder: {target}")
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--catalogue", type=Path)
    source.add_argument("--phase33", type=Path)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--drive", type=Path, default=Path(r"G:\My Drive\Firefly Factory\Cloud Handover\Pinterest"))
    args = parser.parse_args()
    if not args.drive.parent.is_dir():
        parser.error("The existing Firefly Factory Drive handover mount is unavailable")
    evidence = read(args.catalogue) if args.catalogue else catalogue_from_phase33(args.phase33)
    export(evidence, read(args.manifest), args.assets, args.drive)


if __name__ == "__main__":
    main()
