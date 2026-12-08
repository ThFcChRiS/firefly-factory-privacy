# Firefly Factory shop organisation

Run after Pinterest P3. The review and manual checklist keep Etsy and Pinterest on HOLD. The gallery is private and independent of promotional approvals. Its mobile layout follows the P3 review pattern. Thumbnail previews use Etsy-hosted images when available.

## Inputs

The Windows launcher accepts an intact Phase 33 export, a verified completed Pinterest export, or a verified standalone catalogue via `FIREFLY_CATALOGUE`. It checks for the existing mounted Pinterest export first when this setting is empty. The source must contain 148 active IDs and be within 72 hours. The catalogue, listing details and section list must refer to the same shop and active listings. The audit reports differences from the owner baseline of 87 uncategorised listings.

Set `FIREFLY_LISTING_DETAILS` to a local read-only details JSON, or `FIREFLY_READ_ADAPTER` to a trusted Python module belonging to the existing Firefly client. The adapter can export `etsy_get(path)` returning a decoded Etsy response using the existing authentication and rate-limit handling. Optionally export `listing_metadata`, a dictionary keyed by listing ID. The built-in acquisition then uses GET requests for the section list, listing details and rank-one image. A Firefly adapter with `read_audit(shop_id, listing_ids)` returning the complete details object is also supported. No credential values belong in the files below. The Firefly client and authentication code are in the owner workspace and need to supply one of these interfaces or its existing JSON export.

The details object uses the following shape. Its `listings` array contains a row for every verified ID.

```json
{
  "shop_id": 67777227,
  "checked_at_utc": "2026-12-07T09:30:00+00:00",
  "sections": [{"shop_section_id": 12, "title": "Landscapes"}],
  "listings": [{
    "listing_id": 1234567890,
    "state": "active",
    "title": "Example title",
    "shop_section_id": null,
    "collection": "Example collection",
    "artwork_subject": "Example subject",
    "fulfilment_type": "digital",
    "size_or_variation": "A4",
    "price": {"amount": 700, "divisor": 100, "currency_code": "GBP"},
    "primary_image": {"url_570xN": "", "width": 1500, "height": 2000}
  }]
}
```

Supply `FIREFLY_PRIOR_403` as the path to the sanitised original record containing `status`, `method`, `endpoint`, `request_id` and, if recorded, `granted_scopes`. The audit identifies a missing known scope where the record establishes one. Keep any operation with unresolved access on the manual path.

## Review and checklist

Open the generated `owner-review/index.html` privately. Filter by destination and approve that batch after reviewing its rows. Correct individual destinations with their selectors. Choose a destination for each unresolved row. Then confirm all 148 and download `elowen-section-decisions.json`. The gallery contains the audit data and should stay with authorised reviewers. The CSV includes the section proposals, primary-image findings and like-for-like base-price findings. Use the gallery to inspect crop, border, mockup and product presentation visually.

To generate the exact grouped manual checklist with the same launcher, set `FIREFLY_SECTION_AUDIT` to the generated `audit.json` and `FIREFLY_SECTION_DECISIONS` to the downloaded decision file before running the Windows block again. The checklist includes only approved moves, with listing IDs, current section, destination and group count. Retire **Side Hustle Starter Kits** only after approval and after checking all listing states and template references.

## Release and mandatory validation

`assign.py` defaults to an explicit choice between preparing the manual checklist and consuming a release authorisation. The Windows launcher supports the review and checklist stages only. The executor requires an authorised adapter and a separate release record with action `etsy-section-assignment`, `shop_id`, canonical `decision_sha256`, `authorised_at`, and `assignment_access_verified: true`. Etsy must be explicitly released for that operation while Pinterest stays on HOLD. New sections must already exist under their exact approved names. The executor verifies current listings and sections before its first write and verifies each assignment by readback. Its adapter must recheck the expected previous section immediately before writing and fail if it changed. It must limit its payload to `shop_section_id`.

Use `audit.require_section(shop_id, live_sections, shop_section_id)` as the pre-write gate in every listing create, publish, relist, duplicate, import, and bulk-update entry point. It validates an ID against a live section list obtained for the authenticated shop. Verify the resulting listing after the authorised write and fail the operation if the assignment differs. This repository includes the implementation and applies it to the new executor. Integration into Firefly Factory's other listing workflows requires the owner-side workflow source.

## Local acquisition and private phone review

Run from the owner’s Firefly checkout. The integration parses the local December 6 `batches/pinterest-p2-20261206/read_active.ps1` and `scripts/Christmas-Prepublication-Audit.ps1` and reports the call and function locations without printing source values. It loads only the original `EtsyGet` function and supported setup assignments it depends on. It does not run either script body. The preflight reports unsupported constructs together and checks the request methods and the credential read/write path expressions. Resource calls must be HTTPS GET requests to Etsy and match the exact acquisition request. The only POST is the existing client's optional refresh on Etsy's OAuth token endpoint. It must use the stored refresh token and the standard refresh form. The original client can save its verified response only to the same unchanged credential file it read. Redirects are disabled. Tokens and credential contents stay in the local process.

If the original uses an unsupported setup statement, review its reported source line locally. The optional `FIREFLY_ETSY_BOOTSTRAP` path can supply just the original credential-loading assignments in a local PowerShell file, subject to the same read-only checks. For a computed route whose form cannot be read from the source, set `FIREFLY_ETSY_PATH_STYLE` to `relative` for `/shops/…`, `application` for `/v3/application/shops/…`, or `full` for an HTTPS URI, matching the original call. Do not place credential values in the source or the transcript.

The integration acquires a current active snapshot and requires 148 unique listings for the existing audit. It reads their section assignments, base prices, primary images and variation inventory. Historical collection and subject metadata enrich matching IDs when values agree. The launcher feeds the generated catalogue and listing-detail JSON to the existing audit. The private phone link uses Tailscale Serve on a free HTTPS port, a loopback server and an unguessable gallery path. It checks that Funnel is off for that port, that the bare URL returns 404, and that the full HTTPS link returns the gallery. It serves only the HTML. Treat the URL and transcript as private. If Tailscale fails verification, the owner can still open the completed local gallery.

The Windows launcher verifies the first live catalogue page before continuing. On failure, the transcript includes an `etsy-get-failed` JSON record with the request phase, command and source location when available, parameter binding, and exception classifications. It omits raw exception messages, command text, credentials and response bodies. The December 6 argument shape is reported alongside the current native call shape.

After a complete acquisition, the launcher saves an atomic, checksummed checkpoint under `%LOCALAPPDATA%\Firefly-Shop-Audit`. A rerun reuses it for up to 72 hours if the shop, Firefly checkout, historical inputs, counts and listing IDs still match. That allows retrying gallery generation or private Serve without another Etsy read.
