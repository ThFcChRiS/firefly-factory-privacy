"""Build an owner review from the verified active catalogue and local read-only details."""
import argparse
from collections import defaultdict
import csv
from datetime import datetime, timedelta, timezone
from fractions import Fraction
import importlib.util
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "showcase"))
from build import canonical_hash, fresh_catalogue, timestamp  # noqa: E402
from package_p2 import catalogue_from_phase33, read  # noqa: E402
from read_etsy import read_audit
from launch_p3 import catalogue_from_completed_export  # noqa: E402

TARGET = 148
SHOP = 67777227
NEW = {
    "new:still-life": ("Still Life & Kitchen", r"\bstill life\b|\bkitchen\b|\btabletop\b|\bfruit bowl\b|\bdining room\b"),
    "new:heritage": ("British Heritage", r"\bbritish heritage\b|\bcotswolds\b|\bstonehenge\b|\bwestminster\b|\blondon landmark\b|\bhistoric britain\b"),
    "new:wildlife": ("Animals & Wildlife", r"\banimals?\b|\bwildlife\b|\bfox(?:es)?\b|\bhares?\b|\bdeer\b|\bstags?\b|\bhighland cows?\b|\bowls?\b|\brobins?\b"),
}
RETIRE = "side hustle starter kits"


def section_id(value):
    if isinstance(value, bool) or not re.fullmatch(r"[1-9][0-9]*", str(value)):
        raise ValueError("A positive Etsy section ID is required")
    return str(value)


def require_section(shop_id, sections, requested):
    """Use with current sections read from the authenticated shop endpoint before a write."""
    if shop_id != SHOP:
        raise ValueError("Unexpected Etsy shop")
    identity = section_id(requested)
    if not any(section_id(row["shop_section_id"]) == identity
               and row.get("shop_id", shop_id) == shop_id for row in sections):
        raise ValueError(f"Section {identity} is unavailable in this shop")
    return identity


def json_write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def capture(path, now):
    if path.is_dir():
        evidence = catalogue_from_phase33(path) if (path / "provider-evidence.json").is_file() else catalogue_from_completed_export(path)
    else:
        evidence = read(path)
    return evidence, fresh_catalogue(evidence, now)


def image_finding(image):
    if not image:
        return "Primary image missing from readback"
    width, height = image.get("width"), image.get("height")
    if not isinstance(width, int) or not isinstance(height, int) or min(width, height) <= 0:
        return "Dimensions unavailable"
    return f"{width} × {height}"


def thumbnail(image):
    link = image.get("url_570xN", "")
    endpoint = urlsplit(link)
    if endpoint.scheme == "https" and endpoint.netloc == "i.etsystatic.com":
        return link
    return ""


def price_value(value):
    if not isinstance(value, dict):
        return None
    try:
        money = Fraction(value["amount"], value["divisor"])
        currency = value["currency_code"]
        return (money, currency) if money >= 0 and re.fullmatch("[A-Z]{3}", currency) else None
    except (KeyError, ValueError, TypeError, ZeroDivisionError):
        return None


def audit(active, details, now):
    checked = timestamp(details["checked_at_utc"])
    if details["shop_id"] != SHOP or not timedelta(0) <= now - checked <= timedelta(days=3):
        raise ValueError("Use a fresh read-only listing detail export for Elowen")
    records = {str(row["listing_id"]): row for row in details["listings"]}
    if len(records) != len(details["listings"]) or set(records) != set(active):
        raise ValueError(f"Detail IDs differ from the verified catalogue. Missing {sorted(set(active) - set(records))}; extra {sorted(set(records) - set(active))}")
    sections = {section_id(s["shop_section_id"]): s["title"] for s in details["sections"]}
    if len(sections) != len(details["sections"]):
        raise ValueError("Duplicate shop section ID")
    destinations = {key: title for key, title in sections.items() if title.casefold() != RETIRE}
    for key, (title, _) in NEW.items():
        if title.casefold() not in {label.casefold() for label in destinations.values()}:
            destinations[key] = title

    rows, groups, images, same_photo = [], defaultdict(list), defaultdict(list), defaultdict(list)
    for identity, detail in records.items():
        if not re.fullmatch(r"[1-9][0-9]*", identity) or detail.get("state") != "active" or not detail["title"].strip():
            raise ValueError(f"Invalid active detail for listing {identity}")
        raw_section = detail["shop_section_id"]
        current = section_id(raw_section) if raw_section not in (None, 0, "0", "") else ""
        title = detail["title"]
        collection = detail.get("collection") or ""
        subject = detail.get("artwork_subject") or ""
        primary = detail.get("primary_image") or {}
        price = price_value(detail.get("price"))
        name_text = f"{collection} {subject} {title}".casefold()
        candidates = {key for key, label in destinations.items()
                      if re.search(r"(?<!\w)" + re.escape(label.casefold()) + r"(?!\w)", name_text)}
        for (label, pattern) in NEW.values():
            if re.search(pattern, name_text):
                candidates.update(key for key, name in destinations.items() if name.casefold() == label.casefold())
        suggested = next(iter(candidates)) if len(candidates) == 1 else ""
        reason = "Matched title, artwork subject or collection"
        if not suggested:
            reason = "Multiple destinations match; owner must choose" if candidates else "Insufficient metadata to verify a destination"
        row = {"id": identity, "title": title, "collection": collection,
               "subject": subject, "current": current, "proposed": suggested, "reason": reason,
               "image": thumbnail(primary), "image_findings": [image_finding(primary)],
               "price": f"{float(price[0]):.2f} {price[1]}" if price else "",
               "price_findings": [] if price else ["Base price unavailable"], "comparison_group": ""}
        rows.append(row)
        if row["image"]:
            same_photo[urlsplit(row["image"]).path].append(row)
        width, height = primary.get("width"), primary.get("height")
        if collection and isinstance(width, int) and isinstance(height, int) and min(width, height) > 0:
            ratio = width / height
            images[collection].append((row, ratio))
        comparable = (collection, detail.get("fulfilment_type"), detail.get("size_or_variation"))
        if price and all(comparable):
            key = (*comparable, price[1])
            groups[key].append((row, price[0]))
            row["comparison_group"] = " / ".join(key)
        elif price:
            row["price_findings"].append("Comparison needs collection, fulfilment and size or variation")
        if detail.get("discount_price") is not None:
            discount = price_value(detail["discount_price"])
            row["price_findings"].append(f"Observed discount {float(discount[0]):.2f} {discount[1]}" if discount else "Discount present; value unavailable")
    for group in groups.values():
        values = {value for _, value in group}
        if len(values) > 1:
            for row, _ in group:
                row["price_findings"].append("Base prices differ within the comparable group")
        elif len(group) < 2:
            group[0][0]["price_findings"].append("No comparable peer found")
    for group in images.values():
        if len(group) > 1 and max(r for _, r in group) / min(r for _, r in group) > 1.15:
            for row, _ in group:
                row["image_findings"].append("Aspect ratios vary within this collection")
    for group in same_photo.values():
        if len(group) > 1:
            for row in group:
                row["image_findings"].append("Same primary thumbnail as another listing")
    uncategorised = sum(not row["current"] for row in rows)
    retirement = [
        {"id": key, "name": name, "active_count": sum(row["current"] == key for row in rows)}
        for key, name in sections.items() if name.casefold() == RETIRE
    ]
    return {"shop_id": SHOP, "checked_at_utc": details["checked_at_utc"], "sections": sections,
            "destinations": destinations, "rows": rows, "retirement": retirement,
            "baseline": {"active": TARGET, "uncategorised": 87},
            "observed": {"active": len(rows), "uncategorised": uncategorised}}


def diagnose(path):
    if not path:
        return {"status": "missing-evidence", "finding": "Original Etsy failure record unavailable. Use the manual fallback pending diagnosis."}
    data = read(path)
    status = data.get("status")
    scopes = set(data.get("granted_scopes", []))
    endpoint = data.get("endpoint", "")
    method = str(data.get("method", "")).upper()
    required = "shops_w" if method in {"POST", "PUT", "DELETE"} and "/sections" in endpoint else None
    if method == "PATCH" and "/listings/" in endpoint:
        required = "listings_w"
    finding = "Confirm app access, authorised shop identity and response reason in the original request."
    if status == 403 and required and "granted_scopes" in data and required not in scopes:
        finding = f"Recorded authorization lacks {required} for this operation."
    return {"status": status, "method": method, "operation": "section management" if required == "shops_w" else "listing assignment" if required else "unclassified",
            "finding": finding, "request_id": data.get("request_id", "")}


def write_review(packet, output):
    output.mkdir(parents=True, exist_ok=False)
    json_write(output / "audit.json", packet)
    with (output / "proposed-mapping.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        fields = ("id", "title", "collection", "subject", "current", "proposed", "reason", "image_findings",
                  "price", "price_findings", "comparison_group")
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in packet["audit"]["rows"]:
            value = {key: "; ".join(item) if isinstance(item, list) else item for key, item in row.items()}
            value["current"] = packet["audit"]["sections"].get(row["current"], row["current"])
            value["proposed"] = packet["audit"]["destinations"].get(row["proposed"], "")
            # Neutralise spreadsheet formula prefixes in listing-derived text.
            writer.writerow({k: "'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@", "\t", "\r")) else v
                             for k, v in value.items()})
    template = Path(__file__).with_name("review.html").read_text(encoding="utf-8")
    embedded = json.dumps(packet, ensure_ascii=True).replace("<", r"\u003c")
    (output / "index.html").write_text(template.replace("__DATA__", embedded), encoding="utf-8")


def load_adapter(path):
    spec = importlib.util.spec_from_file_location("firefly_owner_adapter", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalogue", type=Path, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--details", type=Path)
    source.add_argument("--read-adapter", type=Path)
    parser.add_argument("--prior-403", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    now = datetime.now(timezone.utc)
    _, active = capture(args.catalogue, now)
    if len(active) != TARGET or any(row["state"] != "active" for row in active.values()):
        raise ValueError("The verified snapshot must contain exactly 148 active listings")
    print(f"Verified {len(active)} active listing IDs; obtaining listing details.", flush=True)
    if args.details:
        details = read(args.details)
    else:
        adapter = load_adapter(args.read_adapter)
        if hasattr(adapter, "etsy_get"):
            details = read_audit(adapter.etsy_get, SHOP, list(active), getattr(adapter, "listing_metadata", None))
        else:
            details = adapter.read_audit(SHOP, list(active))
    result = audit(active, details, datetime.now(timezone.utc))
    result["prior_403"] = diagnose(args.prior_403)
    packet = {"audit": result, "digest": canonical_hash(result)}
    write_review(packet, args.output)
    print(f"Prepared {len(result['rows'])} audit rows. Observed uncategorised: {result['observed']['uncategorised']}; baseline: 87.")
    print(f"Private owner gallery: {args.output / 'index.html'}")


if __name__ == "__main__":
    main()
