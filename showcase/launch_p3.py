"""Prepare an offline owner review and package a cleared 20-listing launch."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from PIL import Image, ImageOps

from build import canonical_hash, fresh_catalogue, hash_bytes, listing_digest, public_base, slug, timestamp
from export_pinterest import export, write
from package_p2 import catalogue_from_phase33, package_site, read

TARGET = 20
HOLD = {"pinterest_production": "HOLD", "etsy_production": "HOLD"}
HERE = Path(__file__).resolve().parent


def catalogue_from_completed_export(folder):
    index = folder / "evidence-index.json"
    if read(folder / "COMPLETE.json")["index_sha256"] != hash_bytes(index.read_bytes()):
        raise ValueError("Completed export index hash mismatch")
    catalogue = folder / "catalogue.json"
    data = catalogue.read_bytes()
    if read(index)["catalogue.json"] != hash_bytes(data):
        raise ValueError("Completed export catalogue hash mismatch")
    return json.loads(data)


def review(evidence, candidates, source, output, now):
    active = fresh_catalogue(evidence, now)
    source = source.resolve(strict=True)
    if output.exists():
        raise ValueError("Choose a new review directory")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as scratch:
        staging = Path(scratch) / "review"
        assets = staging / "assets"
        assets.mkdir(parents=True)
        listings = []
        seen = set()
        for row in candidates["listings"]:
            identity = row["id"]
            if not isinstance(identity, str) or not re.fullmatch(r"[1-9][0-9]*", identity) or identity in seen:
                raise ValueError("Invalid or duplicate Etsy listing ID")
            seen.add(identity)
            if identity not in active or active[identity]["state"] != "active":
                raise ValueError(f"Listing {identity} is missing or inactive in the Etsy readback")
            item = {key: row[key] for key in ("id", "title", "description", "category", "etsy_url")}
            slug(item["category"])
            if any(not item[key].strip() for key in ("title", "description")):
                raise ValueError(f"Missing copy for listing {identity}")
            url = urlsplit(item["etsy_url"])
            if (url.scheme != "https" or url.netloc != "www.etsy.com" or url.query or url.fragment
                    or not re.fullmatch(rf"/(?:uk/)?listing/{identity}(?:/[a-zA-Z0-9-]+)?/?", url.path)):
                raise ValueError(f"Invalid direct Etsy URL for listing {identity}")
            item["assets"] = []
            variants = set()
            for asset in row["assets"]:
                variant = slug(asset["variant"])
                if variant in variants or not asset["alt"].strip():
                    raise ValueError(f"Duplicate variation or missing alt text for {identity}")
                variants.add(variant)
                relative = Path(asset["file"])
                path = (source / relative).resolve(strict=True)
                if relative.is_absolute() or not path.is_relative_to(source) or not path.is_file():
                    raise ValueError("Candidate image must be inside the local source directory")
                if path.stat().st_size > 25 * 1024 * 1024:
                    raise ValueError(f"Candidate image exceeds the source size limit: {path.name}")
                filename = f"{identity}-{variant}.jpg"
                with Image.open(path) as original:
                    if original.format not in {"JPEG", "PNG", "WEBP"} or getattr(original, "is_animated", False):
                        raise ValueError(f"Use a still JPEG, PNG or WebP for {path.name}")
                    photo = ImageOps.exif_transpose(original).convert("RGBA")
                    photo.thumbnail((1500, 1500), Image.Resampling.LANCZOS)
                    clean = Image.new("RGB", photo.size, "#f4eee5")
                    clean.paste(photo, mask=photo.getchannel("A"))
                    clean.save(assets / filename, "JPEG", quality=88, optimize=True)
                item["assets"].append({"variant": variant, "file": filename, "alt": asset["alt"],
                                       "sha256": hash_bytes((assets / filename).read_bytes())})
            if not item["assets"] or len({a["sha256"] for a in item["assets"]}) != len(item["assets"]):
                raise ValueError(f"Supply distinct candidate images for listing {identity}")
            listings.append(item)
        if len(listings) < TARGET:
            raise ValueError(f"Supply at least {TARGET} active candidates")
        payload = {"target": TARGET, "listings": listings}
        packet = {"digest": canonical_hash(payload), "payload": payload}
        write(staging / "review.json", packet)
        data = json.dumps(packet, ensure_ascii=True).replace("<", r"\u003c")
        template = (HERE / "review_p3.html").read_text(encoding="utf-8")
        (staging / "index.html").write_text(template.replace("__REVIEW_DATA__", data), encoding="utf-8")
        staging.rename(output)


def clearance(packet, decisions, now):
    payload = packet["payload"]
    if canonical_hash(payload) != packet["digest"] or decisions["review_digest"] != packet["digest"]:
        raise ValueError("Decisions must match the exact review packet")
    if decisions.get("confirmed") is not True or timestamp(decisions["approved_at"]) > now:
        raise ValueError("Supply an explicit owner decision with a valid approval time")
    selected = decisions["selected"]
    if not isinstance(selected, dict) or len(selected) != TARGET or payload["target"] != TARGET:
        raise ValueError(f"The owner must select exactly {TARGET} listings")
    entries = []
    for item in payload["listings"]:
        if item["id"] not in selected:
            continue
        variants = selected[item["id"]]
        if not isinstance(variants, list) or not variants or len(set(variants)) != len(variants):
            raise ValueError(f"Select one or more distinct images for {item['id']}")
        assets = [a for a in item["assets"] if a["variant"] in variants]
        if len(assets) != len(variants):
            raise ValueError(f"Unknown image selected for {item['id']}")
        entry = {**item, "assets": assets, "quality": "cleared", "fulfilment": "cleared"}
        entry["web_approval"] = {"at": decisions["approved_at"], "sha256": listing_digest(entry)}
        entries.append(entry)
    if len(entries) != TARGET:
        raise ValueError("Selections contain unknown listing IDs")
    return {**HOLD, "listings": entries}


def finish(evidence, review_dir, decisions, drive, base, destination, token, now):
    base = public_base(base)
    host = urlsplit(base).hostname
    if urlsplit(base).path != "/" or host in {"thfcchris.github.io", "pages.dev", "etsy.com", "www.etsy.com"}:
        raise ValueError("Supply the dedicated Cloudflare Pages project root or its dedicated custom hostname")
    if not drive.is_dir():
        raise ValueError("The existing Drive export destination is unavailable")
    if destination.exists():
        raise ValueError("Choose a new ZIP path")
    manifest = clearance(read(review_dir / "review.json"), decisions, now)
    assets = review_dir / "assets"
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as scratch:
        staged_zip = Path(scratch) / "site.zip"
        package_site(manifest, evidence, assets, base, staged_zip, token=token, required_count=TARGET)
        exported = export(evidence, manifest, assets, drive, required_count=TARGET, phase="P3")
        with destination.open("xb") as output, staged_zip.open("rb") as source:
            shutil.copyfileobj(source, output)
    print(f"Cloudflare Pages website ZIP: {destination}")
    return exported


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    prepare = modes.add_parser("review")
    complete = modes.add_parser("finish")
    for mode in (prepare, complete):
        evidence = mode.add_mutually_exclusive_group(required=True)
        evidence.add_argument("--catalogue", type=Path)
        evidence.add_argument("--phase33", type=Path)
        evidence.add_argument("--completed-export", type=Path)
        mode.add_argument("--review", type=Path, required=True)
    prepare.add_argument("--candidates", type=Path, required=True)
    prepare.add_argument("--source", type=Path, required=True)
    complete.add_argument("--decisions", type=Path, required=True)
    complete.add_argument("--drive", type=Path, required=True)
    complete.add_argument("--base", required=True)
    complete.add_argument("--output", type=Path, required=True)
    complete.add_argument("--verification-token")
    args = parser.parse_args()
    if args.completed_export:
        evidence = catalogue_from_completed_export(args.completed_export)
    elif args.phase33:
        evidence = catalogue_from_phase33(args.phase33)
    else:
        evidence = read(args.catalogue)
    now = datetime.now(timezone.utc)
    if args.mode == "review":
        review(evidence, read(args.candidates), args.source, args.review, now)
        print(f"Private owner gallery: {args.review / 'index.html'}")
    else:
        finish(evidence, args.review, read(args.decisions), args.drive, args.base,
               args.output, args.verification_token, now)


if __name__ == "__main__":
    main()
