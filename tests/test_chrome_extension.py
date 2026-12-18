"""Static safety checks for the Manifest V3 extension, plus its Node tests.

These guard the rules the extension must keep: least-privilege permissions,
no remote scripts, no HTML-injection sinks and no API keys or secrets.
"""

import base64
import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
EXT = ROOT / "chrome-extension"
VENDOR = EXT / "vendor"

OWN_SOURCES = [
    p for p in EXT.rglob("*")
    if p.is_file() and VENDOR not in p.parents
    and p.suffix in {".js", ".html", ".css", ".json", ".md"}
]
OWN_SCRIPTS = [p for p in OWN_SOURCES if p.suffix == ".js"]


def manifest():
    return json.loads((EXT / "manifest.json").read_text())


def test_manifest_is_mv3_with_expected_permissions():
    m = manifest()
    assert m["manifest_version"] == 3
    assert sorted(m["permissions"]) == ["identity", "sidePanel", "storage", "tabs"]
    assert m["host_permissions"] == [
        "https://www.youtube.com/*",
        "http://localhost:8000/*",
        "https://sentiment-api.vipani.ai/*",
    ]
    assert m["background"] == {"service_worker": "background.js", "type": "module"}
    assert m["side_panel"]["default_path"] == "sidepanel.html"
    assert "content_security_policy" not in m  # keep the strict MV3 default


def test_manifest_references_existing_files():
    m = manifest()
    for rel in (m["background"]["service_worker"], m["side_panel"]["default_path"]):
        assert (EXT / rel).is_file(), rel


def test_every_backend_url_is_covered_by_host_permissions():
    config = (EXT / "config.js").read_text()
    bases = re.findall(r'baseUrl:\s*"([^"]+)"', config)
    assert len(bases) == 2
    for base in bases:
        assert f"{base.rstrip('/')}/*" in manifest()["host_permissions"], base


def test_request_timeout_is_120_seconds():
    # Must stay above the backend/load-balancer timeout (90 s) so a slow but
    # valid /analyze-video response is not aborted client-side first.
    config = (EXT / "config.js").read_text()
    match = re.search(r"REQUEST_TIMEOUT_MS\s*=\s*(\d+)", config)
    assert match, "REQUEST_TIMEOUT_MS not found in config.js"
    assert int(match.group(1)) == 120000


def test_production_backend_uses_https_and_requires_auth():
    config = (EXT / "config.js").read_text()
    production = re.search(r"production:\s*\{(.*?)\}", config, re.S).group(1)
    assert re.search(r'baseUrl:\s*"https://', production)
    assert re.search(r"requiresAuth:\s*true", production)


def test_manifest_key_is_a_public_key_with_a_stable_id():
    key = manifest()["key"]
    der = base64.b64decode(key, validate=True)
    assert der.startswith(bytes.fromhex("30820122300d06092a864886f70d0101010500"))  # RSA public key
    extension_id = hashlib.sha256(der).hexdigest()[:32].translate(
        str.maketrans("0123456789abcdef", "abcdefghijklmnop"))
    assert re.fullmatch(r"[a-p]{32}", extension_id)


def test_no_private_keys_in_extension():
    for path in EXT.rglob("*"):
        if path.is_file() and VENDOR not in path.parents:
            assert path.suffix not in {".pem", ".crx"}, path.name
            if path.suffix in {".js", ".json", ".html", ".css", ".md"}:
                assert "PRIVATE KEY" not in path.read_text(), path.name


def test_id_token_is_kept_in_session_storage_only():
    code = (EXT / "auth.js").read_text()
    assert "chrome.storage.session" in code
    assert "chrome.storage.local" not in code


def test_html_loads_only_local_scripts():
    for page in EXT.glob("*.html"):
        html = page.read_text()
        srcs = re.findall(r'<script[^>]*\bsrc="([^"]+)"', html)
        assert srcs, page
        for src in srcs:
            assert not re.match(r"^(https?:)?//", src), f"remote script {src} in {page.name}"
            assert (EXT / src).is_file(), src
        # No inline scripts (blocked by the MV3 CSP anyway).
        assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>\s*\S", html)


def test_vendored_chartjs_is_present_with_license():
    assert (VENDOR / "chartjs" / "chart.umd.min.js").is_file()
    assert (VENDOR / "chartjs" / "LICENSE.md").is_file()


@pytest.mark.parametrize("path", OWN_SCRIPTS, ids=lambda p: p.name)
def test_no_html_injection_sinks(path):
    code = path.read_text()
    for pattern in (r"\.innerHTML\b", r"\.outerHTML\b", r"insertAdjacentHTML",
                    r"document\.write", r"\beval\s*\(", r"new\s+Function\s*\(",
                    r"setTimeout\s*\(\s*['\"`]"):
        assert not re.search(pattern, code), f"{pattern} found in {path.name}"


@pytest.mark.parametrize("path", OWN_SOURCES, ids=lambda p: p.name)
def test_no_api_keys_or_secrets(path):
    text = path.read_text()
    assert not re.search(r"AIza[0-9A-Za-z_-]{20,}", text), "Google API key"
    assert "googleapis.com" not in text, "extension must not call Google APIs directly"
    assert not re.search(r"(?i)(api[_-]?key|secret|password)\s*[:=]\s*['\"][^'\"]+['\"]", text)


def test_legacy_extension_is_untouched_by_new_code():
    for path in OWN_SOURCES:
        assert "yt-chrome-plugin-frontend" not in path.read_text(), path.name


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_extension_node_unit_tests():
    files = sorted(str(p) for p in (ROOT / "tests" / "extension").glob("*.test.mjs"))
    assert files
    result = subprocess.run(
        ["node", "--test", *files], cwd=ROOT, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-2000:]
