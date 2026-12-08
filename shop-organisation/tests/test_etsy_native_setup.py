"""Check native December 6 setup reuse without credentials or network access."""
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


@unittest.skipUnless(POWERSHELL, "PowerShell is required for native setup regression")
class NativeSetupTest(unittest.TestCase):
    def invoke(self, import_expression, setup="", native_function=None):
        if native_function is None:
            native_function = """function EtsyGet($Path) {
    foreach ($field in @('Authorization')) {
        $etsyHeaders[$field] = 'local fixture'
    }
    return @{route=$Path; marker=$etsyHeaders.marker; base=$etsyBase}
}"""
        with TemporaryDirectory() as directory:
            root = Path(directory)
            december = root / "batches/pinterest-p2-20261206/read_active.ps1"
            december.parent.mkdir(parents=True)
            december.write_text(
                rf"""$etsyHeaders = @{{}}
foreach ($field in @('marker')) {{ $etsyHeaders[$field] = 'native setup' }}
{setup}
$sourceText = Get-Content -Raw -LiteralPath './scripts/Christmas-Prepublication-Audit.ps1'
$functionText = [regex]::Match($sourceText, '(?ms)^\$etsyBase.*?^}}').Value
{import_expression}
$report = EtsyGet '{ROUTE}'
throw 'December 6 export tail must not run'
""",
                encoding="ascii",
            )
            original = root / "scripts/Christmas-Prepublication-Audit.ps1"
            original.parent.mkdir()
            original.write_text(
                "throw 'Christmas audit body must not run'\n$etsyBase = 'https://api.etsy.com'\n"
                + native_function
                + "\nthrow 'Christmas export tail must not run'\n",
                encoding="ascii",
            )
            return subprocess.run(
                [POWERSHELL, "-NoProfile", "-NonInteractive", "-File", str(BRIDGE), "-FireflyRoot", str(root)],
                input=ROUTE + "\n", text=True, capture_output=True, timeout=20,
                env={**os.environ, "FIREFLY_ETSY_PATH_STYLE": ""},
            )

    def test_reuses_original_setup_and_function_with_foreach_locals(self):
        for importer in ("Invoke-Expression $functionText", ". ([scriptblock]::Create($functionText))"):
            with self.subTest(importer=importer):
                result = self.invoke(importer)
                self.assertEqual(result.returncode, 0, result.stderr)
                ready, response = map(json.loads, result.stdout.splitlines())
                self.assertEqual(ready, {"ready": True})
                self.assertEqual(
                    response["result"], {"route": ROUTE, "marker": "native setup", "base": "https://api.etsy.com"}
                )

    def test_loading_the_whole_christmas_audit_is_blocked(self):
        result = self.invoke("Invoke-Expression $sourceText")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("Blocked native import", result.stderr)
        self.assertNotIn('"ready":true', result.stdout)
        self.assertNotIn("Christmas audit body must not run", result.stderr)

    def test_setup_cannot_make_network_calls_before_the_guarded_acquisition(self):
        result = self.invoke(
            "Invoke-Expression $functionText",
            setup="Invoke-RestMethod -Uri 'https://api.etsy.com/v3/application/shops/67777227/sections'",
        )
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertNotIn('"ready":true', result.stdout)
        self.assertIn("Unsupported command", result.stderr)


if __name__ == "__main__":
    unittest.main()
