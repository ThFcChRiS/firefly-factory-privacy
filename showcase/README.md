# Elowen Digital Studios artwork showcase

The proposed GitHub Pages route is `https://thfcchris.github.io/firefly-factory-privacy/artwork/`. Build on the showcase branch. Keep the two existing privacy pages at their current paths. The branch contains the generator, styles and tests. It contains no catalogue export, artwork or live feed.

For the initial 20-listing launch and Windows handover, see [Phase P3](PHASE-P3.md).

## Owner inputs

- An Etsy readback for shop `67777227`, taken within the last 72 hours, with `checked_at_utc` and a `listings` array containing each `listing_id` and current `state`. Only `active` listings enter the showcase. Export shop listing data without customer or credential data.
- A private approval manifest and an asset directory containing one or more approved promotional compositions for each listing. Use existing artwork-led, mockup and detail assets where available. Use only images cleared for public promotion. The builder checks each source hash and emits metadata-free 1000 × 1500 JPEGs. Keep original print masters outside the asset directory and upload only the generated site.
- A public website hostname Pinterest permits the Elowen account to claim. Check that it is available for Elowen before claiming any GitHub Pages hostname shared with another project or Pinterest account.

Use this manifest shape. Replace illustrative values with verified data. Add a separate release entry for each approved variation.

```json
{
  "pinterest_production": "HOLD",
  "listings": [{
    "id": "1234567890",
    "title": "Approved product title",
    "description": "Approved product description",
    "category": "landscapes",
    "etsy_url": "https://www.etsy.com/listing/1234567890",
    "quality": "cleared",
    "fulfilment": "cleared",
    "assets": [
      {"variant": "artwork", "file": "artwork.jpg", "sha256": "<source sha256>", "alt": "Describe the visible artwork"},
      {"variant": "room", "file": "room.jpg", "sha256": "<source sha256>", "alt": "Describe the approved room mockup"},
      {"variant": "detail", "file": "detail.jpg", "sha256": "<source sha256>", "alt": "Describe the detail shown"}
    ],
    "web_approval": {"at": "<ISO 8601 approval time with offset>", "sha256": "<listing digest>"},
    "releases": [{
      "variant": "artwork",
      "at": "<ISO 8601 release time with offset>",
      "title": "Approved Pin title",
      "description": "Approved Pin description",
      "approval": {"at": "<ISO 8601 approval time with offset>", "sha256": "<release digest>"}
    }]
  }]
}
```

Calculate source hashes with `sha256sum` or Windows `Get-FileHash -Algorithm SHA256` (lowercase the result). To review the exact listing and Pin digests, run in `showcase/`:

```sh
python3 -c 'import json,sys; from build import listing_digest,release_digest; data=json.load(open(sys.argv[1],encoding="utf-8-sig")); [(print(item["id"],"website",listing_digest(item)),[print(item["id"],r["variant"],"RSS",release_digest(item,r)) for r in item.get("releases",[])]) for item in data["listings"]]' /path/to/approvals.json
```

Record the digest and timestamp once the owner has reviewed the matching content. The website approval and each scheduled Pin approval are independent. Fresh active status and cleared quality and fulfilment are required on every build. Each approval binds the files, copy and destination. RSS approval also binds the release time. Schedule up to three distinct assets in total per Europe/London day across all categories.

## Build and test without publishing RSS

Python 3.10+ and Pillow are required. Use the existing local Pillow environment or install Pillow in a virtual environment. On Windows, ensure IANA timezone support through the free `tzdata` package if `Europe/London` is unavailable.

```sh
cd showcase
python3 -m unittest -v
python3 build.py --manifest /path/to/approvals.json --catalogue /path/to/catalogue.json \
  --assets /path/to/approved-promos --output /path/to/new-build
```

The default build has `site/` with the website, `offline-feeds/` with private RSS previews and `nexus-status.json` with the approval queue and due dates. Deploy only `site/` to the Pages source as `artwork/`. The website build contains no live RSS endpoints. The RSS items use claimed-site variation pages, each with a direct Etsy button. The public site has no runtime or subscription. If a different site is used, pass its exact HTTPS base path with `--base`.

## Pinterest website verification

1. Sign in to the **Elowen** Pinterest business account. Open **Settings → Claimed accounts → Websites → Claim**. Choose **Add HTML tag**.
2. Copy the content of Pinterest’s `p:domain_verify` tag into `--verification-token` and rebuild. If Pinterest validates the hostname root instead of the full gallery URL, put the identical Pinterest-provided tag in the head of the owner-controlled root page for that hostname. Preserve the existing privacy page content and confirm the hostname is appropriate for Elowen first. Pinterest also offers HTML file verification in the claim dialog.
3. Deploy the site without RSS and confirm the verification tag is present in the public page source. Enter the public URL in Pinterest’s claim dialog and choose **Verify**. Continue only when Pinterest reports the site claimed for Elowen. If the shared GitHub Pages hostname cannot be claimed independently, use a dedicated claimable hostname before proceeding.

[Claim your website](https://help.pinterest.com/en/business/article/claim-your-website)

## Connect category feeds after a separate owner release decision

Keep both production holds in place during testing. After approval, use manifest mode `RELEASE`, `--feed-mode release` and `--previous-ledger /path/to/ledger.json`. For the first release only, start the ledger with `[]`. Retain the new private `release-ledger.json` after each successful Pages deployment. Run a build each release day to make today’s approved, due entries available. A missed day does not cause a backlog to publish in one batch. Keep approved historical entries in the manifest for continuity. Feed polling time is controlled by Pinterest.

1. Deploy the release build’s `site/` to `artwork/`. Confirm the intended feed and all its item pages and image URLs return HTTP 200 without login. Example for the landscapes category: `https://thfcchris.github.io/firefly-factory-privacy/artwork/rss/landscapes.xml`.
2. In the **Elowen** Pinterest business account, open **Settings → Create Pins in bulk**. Under **Auto-publish**, select **Connect RSS feed**.
3. Paste the exact public feed URL, choose an Elowen board matching the category and save. Connect each category once. Verify the feed status and first Pins before expanding to other boards. RSS links go to the showcase on the claimed site and each page links through to the listing on Etsy.
4. To pause ingestion, disconnect the feed in Pinterest and return the next website build to `HOLD`. Existing Pins require separate handling in Pinterest.

[Auto-publish Pins from your RSS feed](https://help.pinterest.com/en/business/article/auto-publish-pins-from-your-rss-feed)

Direct API access can be added later for analytics or advanced publishing. The file-based CLI and versioned Nexus status output provide the orchestration boundary for RSS. The site builder does not use Pinterest, Etsy or PrintShrimp credentials.
