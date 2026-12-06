"""Build the Elowen showcase and its independent Pinterest RSS release queue."""
import argparse
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import re
import shutil
import tempfile
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

from PIL import Image, ImageOps

MEDIA = "http://search.yahoo.com/mrss/"
ET.register_namespace("media", MEDIA)
DAILY_LIMIT = 3
LONDON = ZoneInfo("Europe/London")
SHOP = "https://www.etsy.com/uk/shop/ElowenDigitalStudios"


def hash_bytes(data):
    return sha256(data).hexdigest()


def canonical_hash(value):
    return hash_bytes(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode())


def listing_digest(listing):
    return canonical_hash({key: listing[key] for key in (
        "id", "title", "description", "category", "etsy_url", "assets"
    )})


def release_digest(listing, release):
    return canonical_hash({"content": listing_digest(listing), **{
        key: release[key] for key in ("variant", "at", "title", "description")
    }})


def timestamp(value):
    result = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    if result.tzinfo is None:
        raise ValueError("Timestamp requires an offset")
    return result.astimezone(timezone.utc)


def slug(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", value):
        raise ValueError("Invalid category or variation slug")
    return value


def public_base(value):
    url = urlsplit(value)
    if (url.scheme != "https" or not url.hostname or url.netloc != url.hostname
            or not re.fullmatch(r"(?:/[a-zA-Z0-9_-]+)*/", url.path) or url.query or url.fragment):
        raise ValueError("Use an HTTPS site base ending in /")
    return value


def fresh_catalogue(evidence, now):
    checked = timestamp(evidence["checked_at_utc"])
    if evidence["shop_id"] != 67777227 or not timedelta(0) <= now - checked <= timedelta(days=3):
        raise ValueError("Supply a fresh (within 72 hours) Elowen Etsy catalogue readback")
    records = evidence["listings"]
    current = {str(item["listing_id"]): item for item in records}
    if len(current) != len(records):
        raise ValueError("Duplicate Etsy listing in catalogue")
    return current


def verified_listings(manifest, evidence, now):
    current = fresh_catalogue(evidence, now)
    seen = set()
    for item in manifest["listings"]:
        identity = item["id"]
        if not isinstance(identity, str) or not re.fullmatch(r"[1-9][0-9]*", identity) or identity in seen:
            raise ValueError("Invalid or duplicate Etsy listing ID")
        seen.add(identity)
        record = current.get(identity)
        if not record or record["state"] != "active":
            continue
        url = urlsplit(item["etsy_url"])
        if (url.scheme != "https" or url.netloc != "www.etsy.com" or url.query or url.fragment
                or not re.fullmatch(rf"/(?:uk/)?listing/{identity}(?:/[a-zA-Z0-9-]+)?/?", url.path)):
            raise ValueError(f"Invalid direct Etsy URL for listing {identity}")
        slug(item["category"])
        if item.get("quality") != "cleared" or item.get("fulfilment") != "cleared":
            continue
        approval = item.get("web_approval", {})
        if approval.get("sha256") != listing_digest(item) or timestamp(approval["at"]) > now:
            continue
        if not item["title"].strip() or not item["description"].strip():
            raise ValueError(f"Missing product text for listing {identity}")
        variants = [slug(asset["variant"]) for asset in item["assets"]]
        if not variants or len(set(variants)) != len(variants):
            raise ValueError(f"One or more distinct variations required for listing {identity}")
        yield item


def render_image(asset_root, asset, destination):
    source = (asset_root / asset["file"]).resolve(strict=True)
    if not source.is_relative_to(asset_root) or not source.is_file():
        raise ValueError("Asset must be inside the approved asset directory")
    if source.stat().st_size > 25 * 1024 * 1024 or not asset["alt"].strip():
        raise ValueError("Promotional image is oversized or lacks alt text")
    from io import BytesIO
    data = source.read_bytes()
    if hash_bytes(data) != asset["sha256"]:
        raise ValueError("Promotional source differs from the approved hash")
    with Image.open(BytesIO(data)) as original:
        if original.format not in {"JPEG", "PNG", "WEBP"} or getattr(original, "is_animated", False):
            raise ValueError("Use a still JPEG, PNG or WebP promotional asset")
        photo = ImageOps.exif_transpose(original).convert("RGBA")
        # Contain the approved composition and strip source metadata.
        photo.thumbnail((1000, 1500), Image.Resampling.LANCZOS)
        bg = Image.new("RGB", (1000, 1500), "#f4eee5")
        bg.paste(photo, ((1000 - photo.width) // 2, (1500 - photo.height) // 2), photo)
        bg.save(destination, "JPEG", quality=85, optimize=True)
    return hash_bytes(destination.read_bytes())


def html_page(title, description, canonical, base, body, image=None, token=None):
    e = escape
    social_image = f'<meta property="og:image" content="{e(image)}"><meta property="og:image:width" content="1000"><meta property="og:image:height" content="1500">' if image else ""
    verification = f'<meta name="p:domain_verify" content="{e(token)}">' if token else ""
    return f'''<!doctype html>
<html lang="en-GB"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(title)} | Elowen Digital Studios</title><meta name="description" content="{e(description)}">
<link rel="canonical" href="{e(canonical)}"><meta property="og:type" content="website">
<meta property="og:title" content="{e(title)}"><meta property="og:description" content="{e(description)}">
<meta property="og:url" content="{e(canonical)}">{social_image}{verification}
<link rel="stylesheet" href="{e(urlsplit(base).path)}style.css"></head>
<body><a class="skip" href="#main">Skip to content</a><header class="shell"><a href="{e(urlsplit(base).path)}">Elowen <span>Digital Studios</span></a><a href="{SHOP}">Etsy shop</a></header>
<main class="shell" id="main">{body}</main><footer class="shell"><span>Elowen Digital Studios</span><a href="https://thfcchris.github.io/firefly-factory-privacy/ElowenDigitalStudios/">Privacy policy</a></footer></body></html>
'''


def card(base_path, item):
    cover = item["assets"][0]
    identity = item["id"]
    return (f'<article class="card"><a href="{base_path}products/{identity}/">'
            f'<img src="{base_path}{cover["output"]}" alt="{escape(cover["alt"])}" loading="lazy" width="1000" height="1500">'
            f'<h3>{escape(item["title"])}</h3></a></article>')


def rss(category, base, items):
    node = ET.Element("rss", version="2.0")
    channel = ET.SubElement(node, "channel")
    for key, value in (("title", f"Elowen Digital Studios · {category.replace('-', ' ').title()}"),
                       ("link", base), ("description", "Approved artwork promotions by Elowen Digital Studios.")):
        ET.SubElement(channel, key).text = value
    for release in items:
        item = ET.SubElement(channel, "item")
        for key in ("title", "link", "description", "guid", "pubDate"):
            element = ET.SubElement(item, key, {"isPermaLink": "false"} if key == "guid" else {})
            element.text = release[key]
        ET.SubElement(item, f"{{{MEDIA}}}content", url=release["image"], medium="image",
                      type="image/jpeg", width="1000", height="1500")
    return ET.tostring(node, encoding="utf-8", xml_declaration=True)


def release_queue(items, base, now):
    queue, dates, images = [], Counter(), set()
    for item in items:
        assets = {a["variant"]: a for a in item["_rendered_assets"]}
        variants = set()
        for release in item.get("releases", []):
            variant = release["variant"]
            approval = release.get("approval", {})
            if approval.get("sha256") != release_digest(item, release):
                continue
            when = timestamp(release["at"])
            approved = timestamp(approval["at"])
            if approved > now or approved > when:
                continue
            if variant in variants or variant not in assets:
                raise ValueError("Duplicate or unknown approved release variation")
            variants.add(variant)
            asset = assets[variant]
            image_hash = asset["rendered_sha256"]
            if image_hash in images:
                raise ValueError("Duplicate promotional image in release queue")
            images.add(image_hash)
            day = when.astimezone(LONDON).date().isoformat()
            dates[day] += 1
            if dates[day] > DAILY_LIMIT:
                raise ValueError(f"More than {DAILY_LIMIT} approved assets scheduled on {day}")
            if not release["title"].strip() or not release["description"].strip():
                raise ValueError("Missing RSS item text")
            # A distinct claimed-site page per pin gives each variation a unique RSS link.
            link = f'{base}products/{item["id"]}/{variant}/'
            queue.append({"guid": f'urn:elowen:etsy:{item["id"]}:{variant}',
                          "id": item["id"], "variant": variant, "category": item["category"],
                          "link": link, "image": base + asset["output"],
                          "title": release["title"], "description": release["description"],
                          "pubDate": format_datetime(when, usegmt=True), "at": when.isoformat(),
                          "day": day, "eligible_now": when <= now,
                          "approval_sha256": approval["sha256"], "image_sha256": image_hash})
    return sorted(queue, key=lambda row: (row["at"], row["guid"]), reverse=True)


def build(manifest, evidence, asset_root, output, base, now, feed_mode="offline", previous=None, token=None):
    base = public_base(base)
    if token and not re.fullmatch(r"[0-9a-fA-F]{32,128}", token):
        raise ValueError("Supply only the Pinterest verification meta-tag content")
    if output.exists():
        raise ValueError("Choose a new output directory")
    output.parent.mkdir(parents=True, exist_ok=True)
    path = urlsplit(base).path
    items = list(verified_listings(manifest, evidence, now))
    with tempfile.TemporaryDirectory(dir=output.parent) as scratch:
        stage = Path(scratch) / "build"
        site = stage / "site"
        (site / "media").mkdir(parents=True)
        (stage / "offline-feeds").mkdir()
        (site / ".nojekyll").touch()
        shutil.copyfile(Path(__file__).with_name("style.css"), site / "style.css")
        for item in items:
            assets = []
            for approved in item["assets"]:
                name = f'media/{item["id"]}-{approved["variant"]}-{approved["sha256"]}.jpg'
                rendered = render_image(asset_root, approved, site / name)
                assets.append(dict(approved, output=name, rendered_sha256=rendered))
            if len({a["rendered_sha256"] for a in assets}) != len(assets):
                raise ValueError("Approved variations must have distinct promotional images")
            item["_rendered_assets"] = assets
        # Hash owner approval against source fields, then substitute generated asset URLs only for rendering.
        queue = release_queue(items, base, now)
        sections = []
        categories = sorted({item["category"] for item in items})
        for category in categories:
            cards = "".join(card(path, {**i, "assets": i["_rendered_assets"]})
                            for i in items if i["category"] == category)
            sections.append(f'<section><h2>{escape(category.replace("-", " ").title())}</h2><div class="grid">{cards}</div></section>')
        intro = f'<div class="hero"><h1>Art for the<br>rooms you love.</h1><p>Explore wall art from Elowen Digital Studios.</p><a class="button" href="{SHOP}">Browse the Etsy shop</a></div>'
        (site / "index.html").write_text(html_page("Artwork collection", "Discover wall art by Elowen Digital Studios.", base, base, intro + "".join(sections), token=token), encoding="utf-8")
        for item in items:
            identity = item["id"]
            assets = item["_rendered_assets"]
            for selected in [None, *assets]:
                product = f"products/{identity}/" + (selected["variant"] + "/" if selected else "")
                folder = site / product
                folder.mkdir(parents=True, exist_ok=True)
                ordered = assets if selected is None else [selected, *[a for a in assets if a != selected]]
                figures = "".join(f'<img src="{path}{a["output"]}" alt="{escape(a["alt"])}" width="1000" height="1500" loading="{ "eager" if index == 0 else "lazy" }">'
                                  for index, a in enumerate(ordered))
                body = (f'<a class="back" href="{path}">← Artwork gallery</a><section class="product"><div class="photos">{figures}</div>'
                        f'<div class="details"><h1>{escape(item["title"])}</h1><p>{escape(item["description"])}</p>'
                        f'<a class="button" href="{escape(item["etsy_url"])}">Shop on Etsy</a></div></section>')
                (folder / "index.html").write_text(html_page(item["title"], item["description"], base + product, base, body, base + ordered[0]["output"]), encoding="utf-8")
        release_mode = feed_mode == "release"
        published = []
        if release_mode:
            if manifest.get("pinterest_production") != "RELEASE" or not isinstance(previous, list):
                raise ValueError("RSS release requires owner release mode and the previous release ledger")
            past = {row["guid"]: row for row in previous}
            if len(past) != len(previous) or len({row["link"] for row in previous}) != len(previous):
                raise ValueError("Invalid previous release ledger")
            eligible = [row for row in queue if row["eligible_now"]]
            for row in eligible:
                old = past.get(row["guid"])
                if old and old != row:
                    raise ValueError("Previously released item was changed")
                if not old and row["day"] != now.astimezone(LONDON).date().isoformat():
                    continue  # no burst catch-up following a delayed run
                if not old and any(row["image_sha256"] == old_row["image_sha256"] or row["link"] == old_row["link"]
                                   for old_row in previous):
                    raise ValueError("Promotional image or link was already released")
                published.append(row)
            ledger = {**past, **{row["guid"]: row for row in published}}
            if any(count > DAILY_LIMIT for count in Counter(row["day"] for row in ledger.values()).values()):
                raise ValueError("Release exceeds the daily cap in the previous ledger")
            (site / "rss").mkdir()
            (stage / "release-ledger.json").write_text(json.dumps(list(ledger.values()), indent=2), encoding="utf-8")
        for category in categories:
            due = [row for row in queue if row["category"] == category and row["eligible_now"]]
            (stage / "offline-feeds" / f"{category}.xml").write_bytes(rss(category, base, due))
            if release_mode:
                (site / "rss" / f"{category}.xml").write_bytes(rss(category, base, [row for row in published if row["category"] == category]))
        (stage / "nexus-status.json").write_text(json.dumps({
            "schema_version": 1, "provider": "pinterest-rss", "mode": feed_mode,
            "site_base": base, "eligible_listings": len(items), "approved_queue": queue,
            "released_in_feed": len(published), "generated_at": now.isoformat()
        }, indent=2), encoding="utf-8")
        stage.rename(output)
    return len(items), len(queue)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--catalogue", type=Path, required=True)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--base", default="https://thfcchris.github.io/firefly-factory-privacy/artwork/")
    parser.add_argument("--verification-token")
    parser.add_argument("--feed-mode", default="offline", choices=("offline", "release"))
    parser.add_argument("--previous-ledger", type=Path)
    args = parser.parse_args()
    def read(path):
        return json.loads(path.read_text(encoding="utf-8-sig"))
    count, queue = build(read(args.manifest), read(args.catalogue), args.assets.resolve(), args.output.resolve(),
                         args.base, datetime.now(timezone.utc), args.feed_mode,
                         read(args.previous_ledger) if args.previous_ledger else None,
                         args.verification_token)
    print(f"Built {count} eligible products and {queue} approved RSS entries ({args.feed_mode}).")


if __name__ == "__main__":
    main()
