"""Read the shop through the owner's existing Firefly GET adapter and build the audit inputs."""
import argparse
import ast
from collections import defaultdict
from datetime import datetime, timezone
from importlib import import_module
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlencode

from audit import SHOP, TARGET, json_write, load_adapter, read
from read_etsy import read_audit

BASELINE = "batches/pinterest-p2-20261206/fresh-catalogue.json"
HISTORY = (
    "batches/overnight-20261204/catalogue-manifest.json",
    "docs/firefly-factory/etsy/listing-mapping.json",
)
FIELDS = {
    "collection": ("collection", "collection_name", "collection_title"),
    "artwork_subject": ("artwork_subject", "subject", "artwork_title"),
    "size_or_variation": ("size_or_variation", "size"),
}


def historical_metadata(root):
    gathered = defaultdict(lambda: defaultdict(set))

    def visit(value, identity=None):
        if isinstance(value, list):
            for item in value:
                visit(item, identity)
        elif isinstance(value, dict):
            raw = value.get("etsy_listing_id", value.get("listing_id", identity))
            identity = str(raw) if raw is not None and str(raw).isdigit() else None
            if identity:
                for field, aliases in FIELDS.items():
                    for alias in aliases:
                        v = value.get(alias)
                        if isinstance(v, str) and v.strip():
                            gathered[identity][field].add(v.strip())
            for key, child in value.items():
                visit(child, key if key.isdigit() else identity)

    for name in HISTORY:
        path = root / name
        if path.is_file():
            visit(read(path))
        else:
            print(f"Optional historical metadata absent: {name}", flush=True)
    return {identity: {k: next(iter(v)) for k, v in fields.items() if len(v) == 1}
            for identity, fields in gathered.items()}


def find_get(root, adapter):
    sys.path.insert(0, str(root))
    if adapter:
        module = load_adapter(adapter)
        if not callable(getattr(module, "etsy_get", None)):
            raise ValueError("The existing local Firefly adapter must export etsy_get(path)")
        return module.etsy_get

    result = subprocess.check_output(["git", "-C", str(root), "ls-files", "-z", "--", "factory", "tools", "scripts"])
    candidates = []
    for name in result.decode().split("\0"):
        if not name.endswith(".py"):
            continue
        path = root / name
        if not path.is_file():
            continue
        try:
            nodes = ast.parse(path.read_bytes()).body
        except SyntaxError:
            continue
        if any(isinstance(n, ast.FunctionDef) and n.name == "etsy_get" and
               len(n.args.posonlyargs + n.args.args) - len(n.args.defaults) == 1 and
               not any(value is None for value in n.args.kw_defaults) for n in nodes):
            candidates.append(path)
    if len(candidates) != 1:
        found = ", ".join(str(p.relative_to(root)) for p in candidates) or "none"
        raise ValueError(f"Could not uniquely identify an existing Firefly etsy_get(path) adapter (found: {found}). "
                         "Set FIREFLY_READ_ADAPTER to the existing December 6 client module or its GET wrapper. "
                         "No credentials or provider calls were attempted.")
    path, = candidates
    print(f"Reusing existing Firefly GET client: {path.relative_to(root)}", flush=True)
    dotted = ".".join(path.relative_to(root).with_suffix("").parts)
    return import_module(dotted).etsy_get


def acquire(root, get):
    baseline = read(root / BASELINE)
    old_ids = {str(row["listing_id"]) for row in baseline["listings"] if row["state"] == "active"}
    if len(old_ids) != TARGET:
        raise ValueError(f"December 6 baseline must contain {TARGET} unique active listings")
    sections_path = f"/v3/application/shops/{SHOP}/sections"
    active_path = f"/v3/application/shops/{SHOP}/listings/active"
    listing_prefix = "/v3/application/listings/"
    cache = {}

    def guarded(path):
        from re import fullmatch
        if path != sections_path and not path.startswith(active_path + "?") and not fullmatch(
            listing_prefix + r"[1-9][0-9]*(?:/images|/inventory)?", path
        ):
            raise ValueError("Unexpected Etsy read path")
        if path not in cache:
            cache[path] = get(path)
        return cache[path]

    rows, total, offset = [], None, 0
    while total is None or offset < total:
        response = guarded(active_path + "?" + urlencode({"limit": 100, "offset": offset}))
        page = response["results"]
        count = response["count"]
        if type(count) is not int or count != TARGET or (total is not None and count != total) or not page:
            raise ValueError("Active listing count differs from the required 148 or pagination is incomplete")
        total = count
        rows.extend(page)
        offset += len(page)
    ids = [str(row["listing_id"]) for row in rows]
    if len(ids) != total or len(set(ids)) != total or any(row.get("state") != "active" or row.get("shop_id") != SHOP for row in rows):
        raise ValueError("Active catalogue is duplicated, inactive or belongs to another shop")
    if set(ids) != old_ids:
        print(f"Catalogue since December 6: {len(set(ids) - old_ids)} added, {len(old_ids - set(ids))} removed", flush=True)
    stamp = datetime.now(timezone.utc).isoformat()
    metadata = historical_metadata(root)
    print(f"Verified {len(ids)} current active listing IDs. Reading sections, price and primary images.", flush=True)
    details = read_audit(guarded, SHOP, ids, metadata)
    for index, row in enumerate(details["listings"], 1):
        identity = str(row["listing_id"])
        listing = cache[listing_prefix + identity]
        if type(listing.get("is_physical")) is bool:
            row["fulfilment_type"] = "physical" if listing["is_physical"] else "digital"
        elif listing.get("type") in {"physical", "download"}:
            row["fulfilment_type"] = "physical" if listing["type"] == "physical" else "digital"
        if listing.get("has_variations") is False:
            row["variations"] = []
        else:
            products = guarded(listing_prefix + identity + "/inventory")["products"]
            row["variations"] = [
                {"properties": [{"name": prop["property_name"], "values": prop["values"]}
                                for prop in product.get("property_values", [])],
                 "prices": [offer["price"] for offer in product.get("offerings", [])
                            if offer.get("is_enabled") and not offer.get("is_deleted")]}
                for product in products if not product.get("is_deleted")
            ]
            signature = sorted({f"{prop['name']}: {', '.join(prop['values'])}"
                                for option in row["variations"] for prop in option["properties"]})
            if signature:
                row["size_or_variation"] = " / ".join(signature)
        if index % 10 == 0 or index == len(ids):
            print(f"Verified variation data for {index} of {len(ids)} listings", flush=True)
    return {"shop_id": SHOP, "checked_at_utc": stamp,
            "listings": [{"listing_id": i, "state": "active"} for i in ids]}, details


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--firefly-root", type=Path, required=True)
    parser.add_argument("--adapter", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = args.firefly_root.resolve()
    catalogue, details = acquire(root, find_get(root, args.adapter))
    args.output.mkdir(parents=True, exist_ok=True)
    json_write(args.output / "catalogue.json", catalogue)
    json_write(args.output / "listing-details.json", details)
    print(f"Saved {len(details['listings'])} detail rows and fresh catalogue in {args.output}", flush=True)


if __name__ == "__main__":
    main()
