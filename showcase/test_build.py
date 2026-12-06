import copy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

from PIL import Image

from build import build, hash_bytes, listing_digest, release_digest

BASE = "https://thfcchris.github.io/firefly-factory-privacy/artwork/"
NOW = datetime(2026, 12, 6, 16, tzinfo=timezone.utc)

class ShowcaseTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.manifest = {"pinterest_production": "HOLD", "listings": []}
        self.catalogue = {"shop_id": 67777227, "checked_at_utc": NOW.isoformat(), "listings": []}
        for identity, category in (("100", "landscapes"), ("200", "botanical"), ("300", "nursery")):
            listing = {"id": identity, "category": category, "title": "Test <art> " + identity,
                       "description": "Synthetic fixture only.", "etsy_url": f"https://www.etsy.com/listing/{identity}",
                       "quality": "cleared", "fulfilment": "cleared", "assets": [], "releases": []}
            for index, variant in enumerate(("artwork", "room", "detail")):
                image = self.root / f"{identity}-{variant}.png"
                Image.new("RGB", (40, 60), (int(identity) // 2, 20 * index, 90)).save(image)
                listing["assets"].append({"variant": variant, "file": image.name,
                                          "sha256": hash_bytes(image.read_bytes()), "alt": "Test image"})
            stamp = (NOW - timedelta(days=1)).isoformat()
            listing["web_approval"] = {"at": stamp, "sha256": listing_digest(listing)}
            days = (0, 0, 1) if identity == "100" else (0, 1, 1)
            for asset, day in zip(listing["assets"], days):
                release = {"variant": asset["variant"], "at": (NOW + timedelta(days=day)).isoformat(),
                           "title": "Test pin " + asset["variant"], "description": "Promotional test."}
                release["approval"] = {"at": stamp, "sha256": release_digest(listing, release)}
                listing["releases"].append(release)
            self.manifest["listings"].append(listing)
            self.catalogue["listings"].append({"listing_id": identity, "state": "draft" if identity == "300" else "active"})

    def run_build(self, name="result", **kwargs):
        output = self.root / name
        result = build(copy.deepcopy(self.manifest), self.catalogue, self.root, output, BASE, NOW, **kwargs)
        return result, output

    def test_offline_routes_feed_and_images(self):
        result, output = self.run_build(token="a"*32)
        self.assertEqual(result, (2, 6))
        site = output / "site"
        self.assertFalse((site / "rss").exists())
        self.assertFalse((site / "products/300").exists())
        self.assertIn('name="p:domain_verify"', (site / "index.html").read_text())
        rss = ET.parse(output / "offline-feeds/landscapes.xml")
        self.assertEqual(len(rss.findall("./channel/item")), 2)
        for row in rss.findall("./channel/item"):
            link = row.findtext("link").removeprefix(BASE)
            self.assertIn("Shop on Etsy", (site / link / "index.html").read_text())
            self.assertTrue(row.findtext("guid").startswith("urn:elowen:etsy:100:"))
            image_url = row.find("{http://search.yahoo.com/mrss/}content").attrib["url"]
            with Image.open(site / image_url.removeprefix(BASE)) as photo:
                self.assertEqual(photo.size, (1000, 1500))
                self.assertFalse(photo.getexif())
        self.assertIn("&lt;art&gt;", (site / "index.html").read_text())

    def test_release_hold_and_idempotent_readback(self):
        with self.assertRaisesRegex(ValueError, "owner release mode"):
            self.run_build(feed_mode="release", previous=[])
        self.manifest["pinterest_production"] = "RELEASE"
        _, first = self.run_build("first", feed_mode="release", previous=[])
        ledger = json.loads((first / "release-ledger.json").read_text())
        self.assertEqual(len(ledger), 3)
        _, second = self.run_build("second", feed_mode="release", previous=ledger)
        self.assertEqual((first / "site/rss/landscapes.xml").read_bytes(), (second / "site/rss/landscapes.xml").read_bytes())

    def test_listing_and_asset_approval(self):
        self.manifest["listings"][0]["description"] += " changed"
        self.assertEqual(self.run_build("excluded")[0], (1, 3))
        image = self.root / "200-artwork.png"
        image.write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "approved hash"):
            self.run_build("unchanged")
        self.assertFalse((self.root / "unchanged").exists())

    def test_daily_limit(self):
        listing = self.manifest["listings"][0]
        release = listing["releases"][-1]
        release["at"] = NOW.isoformat()
        release["approval"]["sha256"] = release_digest(listing, release)
        with self.assertRaisesRegex(ValueError, "More than 3"):
            self.run_build()

    def test_stale_catalogue(self):
        self.catalogue["checked_at_utc"] = (NOW - timedelta(days=4)).isoformat()
        with self.assertRaisesRegex(ValueError, "fresh"):
            self.run_build()

if __name__ == "__main__":
    unittest.main()
