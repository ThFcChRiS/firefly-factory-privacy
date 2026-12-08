"""Read the shop through the owner's existing Firefly GET adapter and build the audit inputs."""
import argparse
from contextlib import contextmanager
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import subprocess
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode

from audit import SHOP, TARGET, canonical_hash, fresh_catalogue, json_write, read, timestamp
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


@contextmanager
def read_bridge(root, powershell):
    script = Path(__file__).with_name("Invoke-FireflyEtsyGet.ps1")
    argv = [powershell, "-NoProfile", "-NonInteractive", "-File", str(script),
            "-FireflyRoot", str(root)]
    with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          text=True, encoding="utf-8", bufsize=1) as process:
        def receive():
            line = process.stdout.readline()
            if not line:
                raise RuntimeError(f"The local EtsyGet bridge stopped (exit {process.wait()}). See its diagnostic above.")
            try:
                return json.loads(line)
            except ValueError:
                raise RuntimeError("Unexpected output from the local EtsyGet bridge; payload withheld.") from None

        def get(path):
            process.stdin.write(path + "\n")
            process.stdin.flush()
            reply = receive()
            if not isinstance(reply.get("result"), dict):
                raise RuntimeError("The local EtsyGet bridge did not return a JSON object")
            return reply["result"]

        try:
            if receive() != {"ready": True}:
                raise RuntimeError("The local EtsyGet bridge did not report readiness")
            yield get
        finally:
            process.stdin.close()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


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
    print("Verifying one live active-catalogue GET through the original Windows EtsyGet.", flush=True)
    while total is None or offset < total:
        response = guarded(active_path + "?" + urlencode({"limit": 100, "offset": offset}))
        page = response["results"]
        count = response["count"]
        if type(count) is not int or count != TARGET or (total is not None and count != total) or not page:
            raise ValueError("Active listing count differs from the required 148 or pagination is incomplete")
        if offset == 0:
            if (len(page) != min(100, count) or any(row.get("shop_id") != SHOP or row.get("state") != "active" for row in page)
                    or len({str(row["listing_id"]) for row in page}) != len(page)):
                raise ValueError("Initial live catalogue GET failed shop, listing or pagination verification")
            print(f"First live catalogue GET verified: {len(page)} rows of {count}. Continuing acquisition.", flush=True)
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


def checkpoint_identity(root):
    paths = (BASELINE, *HISTORY)
    return canonical_hash({"root": str(root), "shop": SHOP, "sources": {
        name: sha256((root / name).read_bytes()).hexdigest() if (root / name).is_file() else None
        for name in paths
    }})


def read_checkpoint(path, identity, now):
    try:
        wrapper = read(path)
        data = wrapper["data"]
        if wrapper["digest"] != canonical_hash(data) or data["schema"] != 1 or data["identity"] != identity:
            return None
        catalogue, details = data["catalogue"], data["details"]
        rows = fresh_catalogue(catalogue, now)
        listing_rows = details["listings"]
        if (details["shop_id"] != SHOP or not timedelta(0) <= now - timestamp(details["checked_at_utc"]) <= timedelta(days=3)
                or len(rows) != TARGET or len(listing_rows) != TARGET
                or set(rows) != {str(row["listing_id"]) for row in listing_rows}
                or not all(row["state"] == "active" for row in rows.values())
                or not all(row["state"] == "active" for row in listing_rows)):
            return None
        return catalogue, details
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def write_checkpoint(path, identity, catalogue, details):
    data = {"schema": 1, "identity": identity, "catalogue": catalogue, "details": details}
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
    try:
        json_write(temporary, {"data": data, "digest": canonical_hash(data)})
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--firefly-root", type=Path, required=True)
    parser.add_argument("--powershell", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--checkpoint", type=Path, required=True)
    args = parser.parse_args()
    root = args.firefly_root.resolve()
    identity = checkpoint_identity(root)
    cached = read_checkpoint(args.checkpoint, identity, datetime.now(timezone.utc))
    if cached is not None:
        catalogue, details = cached
        print(f"Reusing complete local catalogue checkpoint from {catalogue['checked_at_utc']}; no Etsy calls.", flush=True)
    else:
        with read_bridge(root, args.powershell) as get:
            catalogue, details = acquire(root, get)
        write_checkpoint(args.checkpoint, identity, catalogue, details)
        print(f"Saved complete local catalogue checkpoint: {args.checkpoint}", flush=True)
    args.output.mkdir(parents=True, exist_ok=True)
    json_write(args.output / "catalogue.json", catalogue)
    json_write(args.output / "listing-details.json", details)
    print(f"Saved {len(details['listings'])} detail rows and fresh catalogue in {args.output}", flush=True)


if __name__ == "__main__":
    main()
