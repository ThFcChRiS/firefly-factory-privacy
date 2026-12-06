# Elowen Pinterest P3 handover

The initial batch is 20 active Etsy listings. Each needs at least one promotional image explicitly cleared by the owner. Pinterest and Etsy production remain on HOLD throughout. The supplied takeover evidence reports 148 blocked listings and zero promotional clearances, with an Etsy readback at 20:37 UTC on 6 December 2026.

## Prepare the local inputs

1. Download and extract the [completed export](https://drive.google.com/drive/folders/1frksj55gmAxKJlZkX-5K7LqqyXsLlcUY) and the [owner-review package](https://drive.google.com/drive/folders/1BxNOO1XIkiumQyjJNWjIGkTOoBEKmZwY) on the owner machine. Pass the folder containing `COMPLETE.json`, `evidence-index.json` and `catalogue.json` as `-CompletedExport` for a completed Pinterest export. Use `-Phase33` for an intact Phase 33 export or `-Catalogue` for a verified standalone readback in the format described in the [showcase README](README.md). If the snapshot is older than 72 hours at either stage, refresh it through the existing read-only Firefly workflow.
2. Prepare a candidate JSON file from the owner-review material. Include at least 20 active listings. Put preferred listings and each listing's preferred image first. Include alternates if available so exclusions can be replaced in the same review. Map each candidate to existing Etsy listing JPEG, PNG or WebP files where the owner considers them suitable. Use a folder containing local copies of candidate images. Confirm that the copy, alt text and category describe each exact Etsy listing. Keep print masters and credentials outside the review folder.

Each candidate has the following shape. The example is a format illustration.

```json
{
  "listings": [
    {
      "id": "1234567890",
      "title": "Listing title for owner review",
      "description": "Listing description for owner review",
      "category": "landscapes",
      "etsy_url": "https://www.etsy.com/listing/1234567890",
      "assets": [
        {
          "variant": "artwork",
          "file": "1234567890/etsy-image-1.jpg",
          "alt": "Describe the composition shown"
        }
      ]
    }
  ]
}
```

## Run the Windows handover

Run both stages with the same [PowerShell script](Invoke-ElowenP3.ps1) from the branch checkout, PowerShell 5.1 or newer, and Python 3.10 or newer. Use actual local paths. If Pillow or IANA timezone data is unavailable, the script prepares a virtual environment in the work folder using pip.

```powershell
$handover = 'C:\Elowen\P3'
$evidence = 'C:\Elowen\completed-export'

.\showcase\Invoke-ElowenP3.ps1 -WorkDirectory $handover -CompletedExport $evidence `
  -Candidates 'C:\Elowen\candidates.json' -SourceImages 'C:\Elowen\etsy-images'
```

Open `owner-review\index.html` with the images beside it under `assets\`. To review on another device, transfer the entire folder through a private channel and open it in a local browser or serve the folder on an owner-controlled private connection. The gallery starts with zero selections. The batch button selects the first image for each listing up to 20. The owner can exclude individual images or entire listings, choose alternates, and add extra images. The final confirmation records the owner's clearance of the exact selected images, copy and destinations, plus product quality and fulfilment. Return the downloaded decision JSON to the person running the export. Keep the matching review folder and decisions private.

```powershell
.\showcase\Invoke-ElowenP3.ps1 -WorkDirectory $handover -CompletedExport $evidence `
  -Decisions 'C:\Elowen\elowen-owner-decisions.json' `
  -PagesBase 'https://elowen-digital-studios.pages.dev/' `
  -Drive 'G:\My Drive\Firefly Factory\Cloud Handover\Pinterest'
```

Use the exact assigned dedicated Cloudflare Pages HTTPS root. The project name and resulting hostname are proposals until confirmed by the owner. If available, pass the Pinterest claim meta-tag content using `-VerificationToken` to include the tag in the ZIP.

The second command requires all 20 selected listings to qualify on the latest readback and checks selected source image hashes against the owner-reviewed versions. It creates a `P3-*` Drive run containing the clearance manifest, sanitized approved assets, catalogue, evidence index and completion marker. The completion marker follows mounted readback verification. Let the Drive client finish syncing before copying the private folder link. Preserve the review folder and decisions as the owner approval record.

The command also produces `elowen-p3-pages.zip` in the work folder. It contains the static site root with approved product pages, rendered images and Etsy links. Keep it ready for a separate authorised Cloudflare Pages Direct Upload. The private review and manifest stay outside the ZIP, and RSS stays offline. Website deployment, Pinterest claim and RSS connection require separate owner action after the hold is lifted. [Cloudflare Pages Direct Upload](https://developers.cloudflare.com/pages/get-started/direct-upload/)
