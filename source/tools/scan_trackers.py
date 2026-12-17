"""Anti-ads/tracker scan (project rule: absolutely no ads or trackers).

Usage:
  python tools/scan_trackers.py --deps <dependency-tree.txt> [--manifest <merged AndroidManifest.xml>]

The tree is obtained with:
  gradlew :app:dependencies --configuration releaseRuntimeClasspath > deps.txt

Exits with code 1 if it finds Maven groups, permissions or known entries of
advertising, analytics, crash-reporting or attribution SDKs. The list is
deliberately conservative and documented in THIRD_PARTY.md: a clean result
means "no match against the list", not a certification.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

FORBIDDEN_GROUPS = [
    "com.google.firebase", "com.google.android.gms:play-services-ads", "com.google.android.gms:play-services-analytics",
    "com.google.android.gms:play-services-measurement", "com.google.ads", "com.google.android.ump",
    "com.crashlytics", "io.fabric", "io.sentry", "com.bugsnag", "com.instabug", "ch.acra",
    "com.facebook.android", "com.facebook.sdk", "com.appsflyer", "com.adjust.sdk", "io.branch",
    "com.mixpanel", "com.amplitude", "com.segment", "com.flurry", "com.yandex.android:mobmetricalib",
    "com.onesignal", "com.applovin", "com.unity3d.ads", "com.ironsource", "com.chartboost",
    "com.inmobi", "com.mopub", "com.vungle", "com.startapp", "com.newrelic", "com.datadoghq",
    "com.microsoft.appcenter", "io.embrace", "com.heapanalytics", "com.posthog",
]
FORBIDDEN_MANIFEST = [
    "com.google.android.gms.permission.AD_ID", "android.permission.ACCESS_ADSERVICES",
    "com.google.android.gms.ads", "firebase", "crashlytics", "MANAGE_EXTERNAL_STORAGE",
]


def scan_deps(text: str) -> list[str]:
    coords = set(re.findall(r"([a-zA-Z0-9_.\-]+:[a-zA-Z0-9_.\-]+):", text))
    hits = []
    for c in sorted(coords):
        for f in FORBIDDEN_GROUPS:
            if c == f or c.startswith(f + ":") or c.split(":")[0] == f or c.startswith(f):
                hits.append(f"forbidden dependency: {c} (rule {f})")
    return hits, len(coords)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--deps", type=Path, required=True)
    ap.add_argument("--manifest", type=Path)
    a = ap.parse_args()
    hits, n = scan_deps(a.deps.read_text(encoding="utf-8", errors="replace"))
    print(f"artifacts scanned: {n}")
    if a.manifest:
        m = a.manifest.read_text(encoding="utf-8")
        hits += [f"manifest: {k}" for k in FORBIDDEN_MANIFEST if k.lower() in m.lower()]
        print(f"manifest scanned: {a.manifest}")
    for h in hits:
        print(h)
    print(f"forbidden matches: {len(hits)}")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
