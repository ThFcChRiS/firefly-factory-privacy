"""Render an approved manual checklist or execute an explicitly released section-only plan."""
import argparse
from collections import defaultdict
import csv
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path

from audit import SHOP, TARGET, canonical_hash, load_adapter, read, require_section, section_id, timestamp


def approved_plan(packet, decision, now):
    audit = packet["audit"]
    digest = canonical_hash(audit)
    if packet["digest"] != digest or decision.get("audit_digest") != digest or decision.get("confirmed") is not True:
        raise ValueError("The exact audit must have an explicit owner confirmation")
    if audit["shop_id"] != SHOP or not timestamp(audit["checked_at_utc"]) <= timestamp(decision["approved_at"]) <= now:
        raise ValueError("Approval time or shop does not match the audit")
    rows = {row["id"]: row for row in audit["rows"]}
    assignments = decision["assignments"]
    if len(rows) != TARGET or len(audit["rows"]) != TARGET or set(rows) != set(assignments):
        raise ValueError("Every one of the 148 listing IDs needs an approved assignment")
    plan = []
    for identity, row in rows.items():
        key = assignments[identity]
        if key not in audit["destinations"]:
            raise ValueError(f"Invalid approved destination for {identity}")
        plan.append((identity, row["title"], row["current"], key, audit["destinations"][key]))
    return plan


def manual(plan, destination):
    groups = defaultdict(list)
    for identity, title, current, key, name in plan:
        if current != key:
            groups[(key, name)].append((identity, title, current))
    with destination.open("x", newline="", encoding="utf-8-sig") as stream:
        writer = csv.writer(stream)
        writer.writerow(("destination", "section_id", "create_section_first", "group_count", "listing_id", "title", "current_section_id"))
        for (key, name), rows in sorted(groups.items(), key=lambda row: row[0][1]):
            for identity, title, current in rows:
                if title.startswith(("=", "+", "-", "@", "\t", "\r")):
                    title = "'" + title
                writer.writerow((name, "" if key.startswith("new:") else key, key.startswith("new:"), len(rows), identity, title, current))
    print(f"Prepared {sum(map(len, groups.values()))} moves in {len(groups)} destination groups. Both holds remain in place.")


def execute(plan, audit, decision, release, adapter, now):
    if os.environ.get("ETSY_PRODUCTION") != "RELEASE" or os.environ.get("PINTEREST_PRODUCTION") != "HOLD":
        raise ValueError("Explicit Etsy release is required and Pinterest must remain on HOLD")
    if (release.get("action") != "etsy-section-assignment" or release.get("shop_id") != SHOP
            or release.get("decision_sha256") != canonical_hash(decision)
            or release.get("assignment_access_verified") is not True
            or not timestamp(decision["approved_at"]) <= timestamp(release["authorised_at"]) <= now
            or not timedelta(0) <= now - timestamp(audit["checked_at_utc"]) <= timedelta(days=3)):
        raise ValueError("A current, matching release authorisation and verified access are required")
    live = adapter.read_audit(SHOP, [row[0] for row in plan])
    live_stamp = timestamp(live["checked_at_utc"])
    if live["shop_id"] != SHOP or not timedelta(0) <= datetime.now(timezone.utc) - live_stamp <= timedelta(minutes=15):
        raise ValueError("Current readback must belong to Elowen")
    observed = {str(row["listing_id"]): row for row in live["listings"]}
    if len(live["listings"]) != len(plan) or set(observed) != {row[0] for row in plan}:
        raise ValueError("Current listing IDs differ from the approved audit")
    updates = []
    for identity, _, original, key, name in plan:
        record = observed[identity]
        if key.startswith("new:"):
            matches = [row for row in live["sections"] if row["title"] == name]
            if len(matches) != 1:
                raise ValueError(f"Create the approved section first or resolve duplicate names: {name}")
            key = section_id(matches[0]["shop_section_id"])
        target = require_section(SHOP, live["sections"], key)
        current = str(record.get("shop_section_id") or "")
        if record["state"] != "active" or current not in {original, target}:
            raise ValueError(f"Listing {identity} changed since approval")
        if current != target:
            updates.append((identity, current, target))
    for identity, current, target in updates:
        adapter.assign_section(SHOP, identity, previous_section_id=current, shop_section_id=target)
        checked = adapter.read_audit(SHOP, [identity])
        listing, = checked["listings"]
        if (checked["shop_id"] != SHOP or str(listing["listing_id"]) != identity or listing["state"] != "active"
                or str(listing.get("shop_section_id")) != target):
            raise RuntimeError(f"Readback failed for listing {identity}. Stop and reconcile before retrying.")
        print(f"Verified listing {identity} in section {target}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit", type=Path, required=True)
    parser.add_argument("--decisions", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--manual", type=Path)
    mode.add_argument("--release", type=Path)
    parser.add_argument("--adapter", type=Path)
    args = parser.parse_args()
    packet, decision = read(args.audit), read(args.decisions)
    now = datetime.now(timezone.utc)
    plan = approved_plan(packet, decision, now)
    if args.manual:
        manual(plan, args.manual)
    else:
        if not args.adapter or os.environ.get("ETSY_PRODUCTION") != "RELEASE" or os.environ.get("PINTEREST_PRODUCTION") != "HOLD":
            parser.error("Release requires an authorised adapter, Etsy RELEASE and Pinterest HOLD")
        execute(plan, packet["audit"], decision, read(args.release), load_adapter(args.adapter), now)


if __name__ == "__main__":
    main()
