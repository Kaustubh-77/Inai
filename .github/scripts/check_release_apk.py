#!/usr/bin/env python3
"""Inspects a signed Inai release APK and its merged manifest (Prompt 15). Standard library only.

Checks, all against the built artefacts rather than the source files:
  - the APK verifies with APK Signature Scheme v2 or v3, and its signer is neither the Android
    debug certificate nor the repository's debug.keystore (optionally: is the expected signer);
  - package name and environment: com.inai (production) or com.inai.staging (staging);
  - the application is not debuggable;
  - the requested permissions are exactly the reviewed set;
  - exported components are exactly the reviewed set, each protected as reviewed;
  - backups are disabled, cleartext traffic is off, and the packaged network security config
    permits no cleartext and trusts only system certificate authorities;
  - the JS bundle contains no CI self-test code, and the configured endpoint is embedded.

Usage:
  check_release_apk.py --apk APK --manifest MERGED_MANIFEST --environment staging|production
      --api-host HOST --build-tools DIR --debug-keystore FILE [--expected-cert-sha256 HEX]
Exit status 0 only if every check passes. Prints PASS/FAIL lines; never prints key material.
"""

import argparse
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

ANDROID = "{http://schemas.android.com/apk/res/android}"

EXPECTED_PERMISSIONS = {
    "android.permission.INTERNET",
    "android.permission.ACCESS_NETWORK_STATE",
    "android.permission.RECORD_AUDIO",
    "android.permission.FOREGROUND_SERVICE",
    "android.permission.FOREGROUND_SERVICE_MICROPHONE",
    "android.permission.POST_NOTIFICATIONS",
    "android.permission.VIBRATE",
    # Added by AndroidX core for context-registered receivers; signature-level, app-private.
    "{package}.DYNAMIC_RECEIVER_NOT_EXPORTED_PERMISSION",
}

# Exported components and the permission a caller needs (None: none, reviewed as intended).
EXPECTED_EXPORTED = {
    "com.inai.MainActivity": None,  # launcher activity
    # AndroidX profile installer; callers need the system-only DUMP permission.
    "androidx.profileinstaller.ProfileInstallReceiver": "android.permission.DUMP",
}

SELFTEST_MARKERS = (b"INAI_SELFTEST", b"INAI_SETTINGS_MARKER", b"INAI_SELFTEST_MARKER")


class Checker:
    def __init__(self) -> None:
        self.failed = False

    def check(self, ok: bool, message: str) -> None:
        print(("PASS|" if ok else "FAIL|") + message)
        if not ok:
            self.failed = True


def run(args: list[str]) -> str:
    return subprocess.run(args, check=True, capture_output=True, text=True).stdout


def tool(build_tools: Path, name: str) -> str:
    for candidate in (name, f"{name}.exe", f"{name}.bat"):
        path = build_tools / candidate
        if path.exists():
            return str(path)
    raise SystemExit(f"{name} not found in {build_tools}")


def debug_cert_sha256(keystore: Path) -> str:
    out = run(
        [
            "keytool",
            "-list",
            "-v",
            "-keystore",
            str(keystore),
            "-storepass",
            "android",  # the public, well-known debug keystore password
            "-alias",
            "androiddebugkey",
        ]
    )
    match = re.search(r"SHA256:\s*([0-9A-F:]+)", out)
    if not match:
        raise SystemExit("could not read the debug certificate digest")
    return match.group(1).replace(":", "").lower()


def check_signature(c: Checker, a: argparse.Namespace) -> None:
    apksigner = tool(a.build_tools, "apksigner")
    out = run([apksigner, "verify", "--verbose", "--print-certs", str(a.apk)])
    c.check("Verifies" in out, "the APK signature verifies")
    v2 = "Verified using v2 scheme (APK Signature Scheme v2): true" in out
    v3 = "Verified using v3 scheme (APK Signature Scheme v3): true" in out
    c.check(v2 or v3, "signed with APK Signature Scheme v2 or v3")
    # apksigner prints one block per verified scheme ("V2 Signer: ...", "V3 Signer: ..."), or
    # "Signer #1 ..." in older versions; the digests are de-duplicated across schemes.
    count = re.search(r"Number of signers: (\d+)", out)
    c.check(bool(count) and count.group(1) == "1", "exactly one signer")
    digests = sorted(
        set(re.findall(r"Signer(?: #\d+)?: certificate SHA-256 digest: ([0-9a-f]+)", out))
    )
    subjects = set(re.findall(r"Signer(?: #\d+)?: certificate DN: (.+)", out))
    c.check(len(digests) == 1 and len(subjects) == 1, "one signer certificate was read")
    c.check(
        bool(subjects) and all("CN=Android Debug" not in s for s in subjects),
        "the signer is not a debug certificate",
    )
    debug = debug_cert_sha256(a.debug_keystore)
    c.check(bool(digests) and debug not in digests, "the signer is not the repository debug.keystore")
    if a.expected_cert_sha256:
        expected = a.expected_cert_sha256.replace(":", "").lower()
        c.check(digests == [expected], "the signer is the expected upload certificate")


def check_badging(c: Checker, a: argparse.Namespace, package: str) -> None:
    aapt2 = tool(a.build_tools, "aapt2")
    out = run([aapt2, "dump", "badging", str(a.apk)])
    found = re.search(r"package: name='([^']+)'", out)
    c.check(bool(found) and found.group(1) == package, f"package name is {package}")
    c.check("application-debuggable" not in out, "the application is not debuggable")
    permissions = set(re.findall(r"uses-permission: name='([^']+)'", out))
    expected = {p.format(package=package) for p in EXPECTED_PERMISSIONS}
    extra, missing = sorted(permissions - expected), sorted(expected - permissions)
    c.check(
        not extra and not missing,
        "permissions are exactly the reviewed set"
        + (f" (unexpected: {extra}; missing: {missing})" if extra or missing else ""),
    )
    label = re.search(r"application-label:'([^']*)'", out)
    want = "Inai Staging" if a.environment == "staging" else "Inai"
    c.check(bool(label) and label.group(1) == want, f"app label is '{want}'")


def check_manifest(c: Checker, a: argparse.Namespace) -> None:
    root = ET.parse(a.manifest).getroot()
    app = root.find("application")
    assert app is not None
    attr = app.attrib
    c.check(attr.get(f"{ANDROID}allowBackup") == "false", "allowBackup is false")
    c.check(attr.get(f"{ANDROID}fullBackupContent") == "false", "fullBackupContent is false")
    c.check(
        attr.get(f"{ANDROID}dataExtractionRules") == "@xml/data_extraction_rules",
        "data extraction rules are set",
    )
    c.check(
        attr.get(f"{ANDROID}usesCleartextTraffic") == "false", "usesCleartextTraffic is false"
    )
    c.check(
        attr.get(f"{ANDROID}networkSecurityConfig") == "@xml/network_security_config",
        "the network security config is set",
    )
    c.check(f"{ANDROID}debuggable" not in attr, "no android:debuggable attribute")
    exported: dict[str, str | None] = {}
    for kind in ("activity", "activity-alias", "service", "receiver", "provider"):
        for element in app.findall(kind):
            if element.get(f"{ANDROID}exported") == "true":
                name = element.get(f"{ANDROID}name", "")
                exported[name] = element.get(f"{ANDROID}permission")
    c.check(
        exported == EXPECTED_EXPORTED,
        f"exported components are exactly the reviewed set ({sorted(exported)})",
    )
    service = next(
        (
            s
            for s in app.findall("service")
            if s.get(f"{ANDROID}name") == "com.inai.audio.RecordingService"
        ),
        None,
    )
    c.check(
        service is not None
        and service.get(f"{ANDROID}exported") == "false"
        and service.get(f"{ANDROID}foregroundServiceType") == "microphone",
        "RecordingService is not exported and declares foregroundServiceType=microphone",
    )


def check_network_security(c: Checker, a: argparse.Namespace) -> None:
    aapt2 = tool(a.build_tools, "aapt2")
    resources = run([aapt2, "dump", "resources", str(a.apk)])
    match = re.search(
        r"xml/network_security_config\s*\n\s*\(\)\s*\(file\)\s*(\S+)\s+type=XML", resources
    )
    c.check(match is not None, "the network security config is packaged")
    if match is None:
        return
    tree = run([aapt2, "dump", "xmltree", "--file", match.group(1), str(a.apk)])
    c.check("cleartextTrafficPermitted=false" in tree, "base config permits no cleartext")
    c.check("cleartextTrafficPermitted=true" not in tree, "no domain permits cleartext")
    c.check("domain-config" not in tree, "no per-domain exceptions in the release config")
    c.check('src="system"' in tree and 'src="user"' not in tree, "only system CAs are trusted")


def check_contents(c: Checker, a: argparse.Namespace) -> None:
    with zipfile.ZipFile(a.apk) as apk:
        names = apk.namelist()
        c.check("assets/index.android.bundle" in names, "the JS bundle is packaged")
        bundle = (
            apk.read("assets/index.android.bundle")
            if "assets/index.android.bundle" in names
            else b""
        )
        c.check(
            bool(bundle) and not any(marker in bundle for marker in SELFTEST_MARKERS),
            "the JS bundle contains no CI self-test code",
        )
        dex = b"".join(apk.read(n) for n in names if re.fullmatch(r"classes\d*\.dex", n))
        c.check(a.api_host.encode() in dex, f"the {a.environment} API host is built in")
        audio = [n for n in names if re.search(r"\.(pcm|wav|raw|m4a|aac|opus|amr)$", n)]
        c.check(not audio, "no audio files are packaged")


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--apk", type=Path, required=True)
    p.add_argument("--manifest", type=Path, required=True)
    p.add_argument("--environment", choices=("staging", "production"), required=True)
    p.add_argument("--api-host", required=True)
    p.add_argument("--build-tools", type=Path, required=True)
    p.add_argument("--debug-keystore", type=Path, required=True)
    p.add_argument("--expected-cert-sha256")
    a = p.parse_args()
    package = "com.inai.staging" if a.environment == "staging" else "com.inai"
    c = Checker()
    check_signature(c, a)
    check_badging(c, a, package)
    check_manifest(c, a)
    check_network_security(c, a)
    check_contents(c, a)
    print("RELEASE APK CHECKS " + ("FAILED" if c.failed else "PASSED"))
    return 1 if c.failed else 0


if __name__ == "__main__":
    sys.exit(main())
