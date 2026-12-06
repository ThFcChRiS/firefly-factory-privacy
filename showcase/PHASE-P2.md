# Phase P2 website deployment

Keep both production holds. This procedure only packages the approved website for the owner to deploy. It does not upload the ZIP, publish listings or release RSS.

## Evidence and eligibility

Use the existing Firefly Factory Windows Phase 33 evidence export for a fresh read-only list of active Etsy listings. Its sanitized `provider-evidence.json` must contain a complete Etsy active readback. The packager checks its hash against the completed bundle. An existing fresh, sanitized Etsy catalogue in the generator's documented shape also works with `--catalogue`.

For each listing in the approval manifest, use one or more previously approved promotional files such as artwork-led, room mockup or detail images. Record their hashes, descriptive alt text, exact product link, approved title and description, and independent quality, fulfilment and website clearance. An Etsy live inventory check or a past publication receipt does not confer marketing image approval. Keep the private manifest and original artwork outside the upload.

## Dedicated free host

Proposed project `elowen-digital-studios` on Cloudflare Pages. Use the exact project URL assigned by Cloudflare, expected to be `https://elowen-digital-studios.pages.dev/` if the project name is available and Cloudflare assigns it without a suffix. The project root is owner-controlled and uses a separate hostname from the existing GitHub Pages privacy and SoloTally sites. Cloudflare's default hostname and Free plan are documented. Name availability and Pinterest claim acceptance must be verified by the owner before the hostname is relied on for RSS.

If Pinterest refuses the provider hostname, use a dedicated subdomain of a domain Elowen already controls, if one exists and can be used without new fees. Keep the privacy and SoloTally DNS and Pinterest accounts unchanged.

[Cloudflare Pages Direct Upload](https://developers.cloudflare.com/pages/get-started/direct-upload/) · [Pages limits](https://developers.cloudflare.com/pages/platform/limits/)

## Produce and deploy the exact website ZIP

1. In the Elowen Cloudflare account, create a separate Direct Upload Pages project to establish the assigned hostname. Use the free plan. Run the following from `showcase/` on the machine with access to the sanitized export and approved assets. Replace paths and the base URL with the actual values. The command stops before writing a ZIP if zero listings qualify.

   ```sh
   python3 package_p2.py --phase33 /path/to/completed-export \
     --manifest /path/to/approved-products.json --assets /path/to/approved-web-assets \
     --base https://elowen-digital-studios.pages.dev/ --output elowen-site.zip
   ```

2. In Cloudflare **Workers & Pages**, select that Pages project and upload `elowen-site.zip` as a production deployment once the owner has approved the preview. The ZIP root contains `index.html`, styles and any eligible product pages and web JPEGs. The CLI does not include offline feeds, the approval manifest, original files or listing readback. Open the public home page, inspect representative product pages and confirm the direct Etsy links and that `/rss/` is unavailable.
3. In the **Elowen Pinterest business account**, open **Settings → Claimed accounts → Websites → Claim → Add HTML tag**. Copy the `content` value from the Pinterest-provided `p:domain_verify` tag.
4. Repeat the packaging command with `--verification-token <content-value>` and a new output filename such as `elowen-site-verify.zip`. Upload to the same Elowen project. Check the tag in the public homepage source, submit the exact root URL to Pinterest and select **Verify**. Confirm Pinterest reports it claimed by Elowen. Leave the RSS connection untouched.

[Pinterest website claim instructions](https://help.pinterest.com/en/business/article/claim-your-website)

## Owner-side Drive handover

Run on the owner machine with an existing fresh readback and its approved product manifest. Prefer an intact completed Phase 33 export if its catalogue is still within 72 hours. Otherwise use the approved Firefly read-only catalogue mechanism and pass the resulting snapshot with `--catalogue`.

```powershell
python export_pinterest.py --phase33 "H:\path\to\completed-export" --manifest "H:\path\to\approved-products.json" --assets "H:\path\to\approved-web-assets"
```

The exporter creates a uniquely named run beneath `G:\My Drive\Firefly Factory\Cloud Handover\Pinterest`. It copies hash-matched existing web promotional files, excludes unknown and pending assets, and writes their listing IDs and blockers to a separate review file. It records exact approved copy, category, destination and image hashes in the clearance manifest. The catalogue file provides listing IDs and observed states. It verifies the mounted copy before writing `COMPLETE.json`. Wait for Drive synchronisation, then use **Share → Copy link** on the completed run folder and keep access limited to authorised reviewers. A mounted path alone does not provide the server-side sharing link.
