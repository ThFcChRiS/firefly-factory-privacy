"""Exercise the reported native header initialisation pattern without a network call."""
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

BRIDGE = Path(__file__).resolve().parents[1] / "Invoke-FireflyEtsyGet.ps1"
ROUTE = "/v3/application/shops/67777227/listings/active?limit=100&offset=0"
POWERSHELL = os.environ.get("FIREFLY_TEST_POWERSHELL") or shutil.which("powershell") or shutil.which("pwsh")


@unittest.skipUnless(POWERSHELL, "PowerShell is required for native AST regression")
class HeaderDependenciesTest(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        baseline = self.root / "batches/pinterest-p2-20261206/read_active.ps1"
        baseline.parent.mkdir(parents=True)
        baseline.write_text(f"EtsyGet '{ROUTE}'\n", encoding="ascii")
        self.original = self.root / "scripts/Christmas-Prepublication-Audit.ps1"
        self.original.parent.mkdir()
        (self.root / "token.json").write_text(
            '{"access_token":"fixture-access","refresh_token":"fixture-refresh"}', encoding="ascii"
        )
        self.env = {
            **os.environ, "ETSY_KEYSTRING": "fixture-key", "ETSY_SHARED_SECRET": "fixture-secret",
            "FIREFLY_ETSY_BOOTSTRAP": "", "FIREFLY_ETSY_PATH_STYLE": "",
        }

    def invoke_bridge(self, assignment, headers="@{'x-api-key' = \"${env:ETSY_KEYSTRING}:$env:ETSY_SHARED_SECRET\"}"):
        self.original.write_text(
            f"""$etsyBase = 'https://api.etsy.com'
$etsyHeaders = {headers}
$TokenPath = Join-Path $PWD 'token.json'
function EtsyGet($Path) {{
    $uri = "$etsyBase/v3/application/listings/9"
    $token = Get-Content -LiteralPath $TokenPath -Raw | ConvertFrom-Json
    {assignment}
    Invoke-RestMethod -Uri $uri -Headers $etsyHeaders
}}
""",
            encoding="ascii",
        )
        result = subprocess.run(
            [POWERSHELL, "-NoProfile", "-NonInteractive", "-File", str(BRIDGE), "-FireflyRoot", str(self.root)],
            input=ROUTE + "\n", text=True, capture_output=True, env=self.env, timeout=20,
        )
        for value in ("fixture-key", "fixture-secret", "fixture-access", "fixture-refresh"):
            self.assertNotIn(value, result.stdout + result.stderr)
        return result

    def test_index_and_member_writes_reach_get_guard_with_external_hashtable(self):
        for update in ("$etsyHeaders['Authorization']", "$etsyHeaders.Authorization"):
            with self.subTest(update=update):
                result = self.invoke_bridge(update + " = 'Bearer ' + $token.access_token")
                self.assertEqual(result.returncode, 3, result.stderr)
                self.assertIn("including 1 header hashtables", result.stderr)
                event = json.loads(result.stderr.splitlines()[-1])
                # The deliberately different resource URI stops at the local guard.
                self.assertEqual(event["reason"], "resource-route-guard")
                self.assertEqual(event["phase"], "resource-get-guard")
                self.assertEqual(event["originalSourceLine"], 8)

    def test_missing_environment_dependencies_are_reported_together(self):
        self.env.pop("ETSY_KEYSTRING")
        self.env.pop("ETSY_SHARED_SECRET")
        result = self.invoke_bridge("$etsyHeaders['Authorization'] = $token.access_token")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("Missing environment dependency: env:ETSY_KEYSTRING", result.stderr)
        self.assertIn("Missing environment dependency: env:ETSY_SHARED_SECRET", result.stderr)
        self.assertNotIn('"ready":true', result.stdout)

    def test_invalid_header_type_blocks_before_first_get(self):
        result = self.invoke_bridge("$etsyHeaders['Authorization'] = $token.access_token", headers="'wrong type'")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("External header dependency must be a hashtable: etsyHeaders", result.stderr)
        self.assertNotIn('"ready":true', result.stdout)


if __name__ == "__main__":
    unittest.main()
