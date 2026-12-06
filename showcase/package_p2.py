"""Package an independently approved Elowen website with RSS held offline."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

from build import build, hash_bytes


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def catalogue_from_phase33(folder):
    """Use the existing Firefly export, with explicit checks on its readback."""
    index_path = folder / "evidence-index.json"
    marker = read(folder / "COMPLETE.json")
    if marker["index_sha256"] != hash_bytes(index_path.read_bytes()):
        raise ValueError("Phase 33 index hash mismatch")
    entry, = [file for file in read(index_path)["files"] if file["file"] == "provider-evidence.json"]
    evidence_path = folder / entry["file"]
    data = evidence_path.read_bytes()
    if len(data) != entry["bytes"] or hash_bytes(data) != entry["sha256"]:
        raise ValueError("Phase 33 provider evidence hash mismatch")
    evidence = json.loads(data)
    active = evidence["etsy"].get("active", {})
    if active.get("status") != "OBSERVED":
        raise ValueError("Phase 33 did not complete the Etsy active catalogue readback")
    result = active["result"]
    rows = result["listings"]
    if len(rows) != result["count"] or len({entry["listing_id"] for entry in rows}) != len(rows):
        raise ValueError("Phase 33 catalogue is incomplete or duplicated")
    if any(entry.get("state") != "active" for entry in rows):
        raise ValueError("Unexpected state in active catalogue readback")
    # The existing Phase 33 exporter fixes its Etsy shop to 67777227.
    return {"shop_id": 67777227, "checked_at_utc": evidence["observed_at"], "listings": rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--catalogue", type=Path)
    source.add_argument("--phase33", type=Path)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--base", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--verification-token")
    args = parser.parse_args()
    manifest = read(args.manifest)
    if manifest.get("pinterest_production") != "HOLD":
        parser.error("P2 requires pinterest_production=HOLD in the owner manifest")
    evidence = read(args.catalogue) if args.catalogue else catalogue_from_phase33(args.phase33)
    with TemporaryDirectory() as work:
        output = Path(work) / "build"
        count, _ = build(manifest, evidence, args.assets.resolve(), output, args.base,
                         datetime.now(timezone.utc), token=args.verification_token)
        if count == 0:
            parser.error("No eligible listings. No deployment ZIP was produced.")
        site = output / "site"
        with ZipFile(args.output, "x", compression=ZIP_DEFLATED) as archive:
            for path in sorted(site.rglob("*")):
                if path.is_file():
                    archive.write(path, path.relative_to(site))
        with ZipFile(args.output) as archive:
            if archive.testzip():
                raise ValueError("Deployment ZIP failed integrity check")
        print(f"Verified {args.output} with {count} eligible listings. RSS remains offline.")


if __name__ == "__main__":
    main()
