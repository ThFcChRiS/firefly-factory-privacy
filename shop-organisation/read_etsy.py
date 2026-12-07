"""Acquisition through an existing authenticated Firefly client's GET callable."""


def read_audit(get, shop_id, listing_ids, metadata=None):
    from datetime import datetime, timezone

    sections = get(f"/v3/application/shops/{shop_id}/sections")["results"]
    rows = []
    for index, identity in enumerate(listing_ids, 1):
        listing = get(f"/v3/application/listings/{identity}")
        if listing["shop_id"] != shop_id or str(listing["listing_id"]) != identity or "shop_section_id" not in listing:
            raise ValueError(f"Incomplete or wrong-shop listing detail for {identity}")
        response = get(f"/v3/application/listings/{identity}/images")
        primary = next((image for image in response["results"] if image.get("rank") == 1), None)
        extra = (metadata or {}).get(identity, {})
        row = {field: extra[field] for field in
               ("collection", "artwork_subject", "fulfilment_type", "size_or_variation", "discount_price") if field in extra}
        row.update({key: listing[key] for key in ("listing_id", "state", "title", "shop_section_id", "price")})
        row["primary_image"] = ({"url_570xN": primary.get("url_570xN", ""),
                                 "width": primary.get("full_width"), "height": primary.get("full_height")} if primary else None)
        rows.append(row)
        if index % 10 == 0 or index == len(listing_ids):
            print(f"Read {index} of {len(listing_ids)} active listings and primary images", flush=True)
    return {"shop_id": shop_id, "checked_at_utc": datetime.now(timezone.utc).isoformat(),
            "sections": sections, "listings": rows}
