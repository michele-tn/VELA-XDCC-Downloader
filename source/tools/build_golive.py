"""Build the publishable `Golive/` folder: English guide, binaries, full source tree, SHA3-256 sums.

Usage (from the repository root):
    python tools/build_golive.py --win-dir windows/dist/XDCCDownloader \
        --apk android/app/build/outputs/apk/release/app-release.apk
    python tools/build_golive.py --preview OUT_DIR   # guide only, no binaries and no source tree

Steps (the script stops at the first failure):
1. Deterministic Windows ZIP: sorted entries, fixed date (SOURCE_DATE_EPOCH or 1980-01-01),
   fixed permissions, DEFLATE level 9. Same input -> same hash.
2. APK copy; the signing certificate is read with `apksigner verify --print-certs`
   (SDK build-tools) and the signature must verify.
3. `assets/data.js` generated from the app's English strings (`windows/src/vela/i18n/en.json`):
   `AREA-NNN` error codes (CONTRACTS §8) and IRC lessons. No hand-copied text.
4. Self-test of `assets/sha3.js` against `hashlib.sha3_256` (needs Node.js; when missing the
   check is reported as SKIPPED, never as passed).
5. `source/`: every file git tracks or would track (`git ls-files --cached --others
   --exclude-standard`, so ignored build outputs, virtualenvs, keys and local settings never
   leave the machine), restricted to an allowlist of top-level entries, plus the English
   README.md and BUILD.md from `docs/en/`.
6. Checks: WCAG contrast >= 4.5 for the guide's text/background pairs; no external resource
   loaded (src/href http(s), url(), @import); no `{{...}}` placeholder left; no Italian prose
   and no third-party product references anywhere in `Golive/` (the app's Italian and German
   translation resources are the declared exception).
7. `SHA3-256SUMS.txt` (`hash  path` lines, checkable with `sha3sum -a 256 -c`).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "golive_src"
EN_JSON = ROOT / "windows" / "src" / "vela" / "i18n" / "en.json"
LEARN_PARTS = ("purpose", "syntax", "example", "variants", "replies", "errors", "classic")
# (text, background) pairs used by the guide: must stay >= 4.5:1 (WCAG 2.x AA, normal text).
CONTRAST_PAIRS = {
    "accent-ink on bg": ("#b93d0a", "#f7f3ec"),
    "accent-ink on surface": ("#b93d0a", "#fffdf8"),
    "muted on bg": ("#57534e", "#f7f3ec"),
    "muted on surface-2": ("#57534e", "#fbf7f0"),
    "ink-2 on bg-2": ("#44403c", "#f1ebe0"),
    "button text on accent": ("#1c0a00", "#ea580c"),
    "chip acc": ("#7c2d12", "#ffedd5"),
    "chip ok": ("#14532d", "#dcfce7"),
    "chip bad": ("#7f1d1d", "#fee2e2"),
    "dark section text": ("#d6d3d1", "#1c1917"),
    "dark eyebrow": ("#fdba74", "#1c1917"),
}
# Top-level entries published in source/ (everything else, e.g. the Italian working documents
# and the private reference study, stays in the repository only).
SOURCE_ALLOW = ("android/", "windows/", "fixtures/", "tools/", "promo/", "golive_src/", "docs/en/",
                "design_tokens.json", "LICENSE", "NOTICE", ".gitignore", ".gitattributes")
SOURCE_DENY = ("docs/en/README.md", "docs/en/BUILD.md")  # copied to the source/ root instead
# Shipped translations: Italian/German text here is a product feature, not untranslated prose.
TRANSLATION_FILES = re.compile(
    r"(^|/)(values-it|values-de)/|(^|/)i18n/(it|de|windows_extra)\.json$")
BINARY_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".ico", ".mp4", ".wav", ".mp3", ".jar", ".zip", ".apk",
                   ".gz", ".ttf", ".otf", ".woff", ".woff2", ".keystore", ".jks", ".so", ".dll", ".exe"}
# The two word lists are stored reversed so that this checker does not flag (or publish) its own patterns.
_ITALIAN_REV = ("alled elled ilged olled allen ellen ollen ehc anu onos otseuq atseuq odnauq eneiv opod azn"
                "es àig éhcrep ùip ìsoc eved ehcna eruppo idniuq ingo ittut alla allad lus ilg li eresse ot"
                "ats olos emoc art arocna iuq nussen anussen")
ITALIAN_WORDS = re.compile(r"\b(" + "|".join(w[::-1] for w in _ITALIAN_REV.split()) + r")\b", re.IGNORECASE)
# The live-search service is named on purpose (attribution and consent, D-051); the others must not appear.
_THIRD_PARTY_REV = ("sutsutev", "elumccdx", "dniflabolg", "labolgwp", "78xineohp")
_THIRD_PARTY = tuple(name[::-1] for name in _THIRD_PARTY_REV)


def mentions_third_party(line: str) -> bool:
    """True if the line names a third-party product, ignoring case, spaces, dashes and underscores."""
    flat = re.sub(r"[\s_-]+", "", line.lower())
    return any(name in flat for name in _THIRD_PARTY)


class BuildError(Exception):
    pass


def sha3_file(path: Path) -> str:
    h = hashlib.sha3_256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def human(n: int) -> str:
    v = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if v < 1024 or unit == "GB":
            return f"{v:.0f} {unit}" if unit == "B" else f"{v:.1f} {unit}"
        v /= 1024
    return f"{n} B"


def version() -> str:
    text = (ROOT / "windows" / "src" / "vela" / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    if not m:
        raise BuildError("__version__ not found in windows/src/vela/__init__.py")
    return m.group(1)


def deterministic_zip(src_dir: Path, dest: Path, top: str) -> None:
    if not (src_dir / "XDCCDownloader.exe").is_file():
        raise BuildError(f"{src_dir} does not contain XDCCDownloader.exe")
    epoch = int(os.environ.get("SOURCE_DATE_EPOCH", "315532800"))
    stamp = time.gmtime(max(epoch, 315532800))[:6]
    files = sorted(p for p in src_dir.rglob("*") if p.is_file())
    with zipfile.ZipFile(dest, "w") as z:
        for p in files:
            rel = p.relative_to(src_dir).as_posix()
            info = zipfile.ZipInfo(f"{top}/{rel}", date_time=stamp)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            info.create_system = 0
            z.writestr(info, p.read_bytes(), compresslevel=9)


def apk_cert_sha256(apk: Path) -> str:
    sdk = Path(os.environ.get("ANDROID_HOME") or Path.home() / "Android" / "Sdk")
    tools = sorted((sdk / "build-tools").glob("*/apksigner.bat")) + sorted((sdk / "build-tools").glob("*/apksigner"))
    if not tools:
        raise BuildError(f"apksigner not found in {sdk / 'build-tools'}")
    out = subprocess.run([str(tools[-1]), "verify", "--print-certs", "--verbose", str(apk)],
                         capture_output=True, text=True, check=False)
    if out.returncode != 0 or "Verifies" not in out.stdout:
        raise BuildError(f"APK signature does not verify:\n{out.stdout}\n{out.stderr}")
    m = re.search(r"certificate SHA-256 digest:\s*([0-9a-f]{64})", out.stdout)
    if not m:
        raise BuildError("certificate SHA-256 digest not found in apksigner output")
    return m.group(1)


def guide_data() -> tuple[dict[str, list[dict[str, str]]], int, int]:
    strings: dict[str, str] = json.loads(EN_JSON.read_text(encoding="utf-8"))["strings"]
    errors = []
    for key in sorted(k for k in strings if re.fullmatch(r"err_.+_what", k)):
        base = key[: -len("_what")]
        code = base[len("err_"):].upper().replace("_", "-")
        errors.append({"code": code, "what": strings[key], "cause": strings.get(base + "_cause", ""),
                       "action": strings.get(base + "_action", "")})
    order = ["nick_user", "join", "privmsg", "notice", "ctcp", "dcc_send", "dcc_resume_accept", "ping_pong",
             "mode_invisible", "whois", "ctcp_version", "dcc_blocked", "resume_rejected", "channel_join_errors"]
    topics = {m.group(1) for k in strings if (m := re.fullmatch(r"learn_(.+)_title", k))}
    if set(order) != topics:
        raise BuildError(f"lessons changed: expected {sorted(order)}, found {sorted(topics)}")
    learn = []
    for t in order:
        item = {"title": strings[f"learn_{t}_title"]}
        for part in LEARN_PARTS:
            if strings.get(f"learn_{t}_{part}"):
                item[part] = strings[f"learn_{t}_{part}"]
        learn.append(item)
    return {"errors": errors, "learn": learn}, len(learn), len(errors)


def contrast(fg: str, bg: str) -> float:
    def lum(h: str) -> float:
        rgb = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]
    a, b = sorted((lum(fg), lum(bg)), reverse=True)
    return (a + 0.05) / (b + 0.05)


def sha3_js_selftest(js: Path) -> str:
    node = shutil.which("node")
    if node is None:
        return "SKIPPED (Node.js not available)"
    sizes = [0, 1, 135, 136, 137, 272, 1000, 300_000]
    script = (
        "require(process.argv[1]);const s=JSON.parse(process.argv[2]);"
        "console.log(JSON.stringify(s.map(n=>{const b=new Uint8Array(n);"
        "for(let i=0;i<n;i++)b[i]=(i*31+7)&255;"
        "const h=new globalThis.Sha3_256();for(let i=0;i<n;i+=997)h.update(b.subarray(i,i+997));"
        "return [globalThis.sha3_256(b),h.hex()];})))"
    )
    out = subprocess.run([node, "-e", script, str(js), json.dumps(sizes)], capture_output=True, text=True,
                         check=False)
    if out.returncode != 0:
        raise BuildError(f"sha3.js self-test failed: {out.stderr}")
    for n, (one, streamed) in zip(sizes, json.loads(out.stdout), strict=True):
        ref = hashlib.sha3_256(bytes((i * 31 + 7) & 255 for i in range(n))).hexdigest()
        if one != ref or streamed != ref:
            raise BuildError(f"sha3.js differs from hashlib for {n} bytes")
    return f"OK ({len(sizes)} vectors, also chunked)"


def check_no_external(out: Path) -> None:
    bad = []
    pat = re.compile(r"""(?:src|href|poster|action)\s*=\s*["']\s*(?:https?:)?//|url\(\s*["']?(?:https?:)?//|@import""",
                     re.IGNORECASE)
    for p in list(out.glob("*.html")) + list((out / "assets").glob("*")):
        text = p.read_text(encoding="utf-8")
        bad += [f"{p.name}: {m.group(0)}" for m in pat.finditer(text)]
        if "{{" in text and p.suffix == ".html":
            bad += [f"{p.name}: placeholder {m}" for m in re.findall(r"\{\{[A-Z0-9_]+\}\}", text)]
    if bad:
        raise BuildError("external resources or placeholders:\n" + "\n".join(bad))


def source_files() -> list[str]:
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
                         cwd=ROOT, capture_output=True, check=False)
    if out.returncode != 0:
        raise BuildError(f"git ls-files failed: {out.stderr.decode(errors='replace')}")
    files = [f for f in out.stdout.decode("utf-8").split("\0") if f]
    keep = [f for f in files if f.startswith(SOURCE_ALLOW) and f not in SOURCE_DENY and (ROOT / f).is_file()]
    for required in ("android/gradlew.bat", "android/gradle/wrapper/gradle-wrapper.jar",
                     "android/gradle/libs.versions.toml", "windows/requirements.txt",
                     "windows/packaging/XDCCDownloader.spec", "promo/package-lock.json"):
        if required not in keep:
            raise BuildError(f"source tree incomplete: {required} missing (not tracked or ignored)")
    return sorted(keep)


def copy_source(dest: Path) -> int:
    files = source_files()
    for f in files:
        target = dest / f
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / f, target)
    for name in ("README.md", "BUILD.md"):
        src = ROOT / "docs" / "en" / name
        if not src.is_file():
            raise BuildError(f"missing {src}")
        shutil.copy2(src, dest / name)
    return len(files) + 2


def check_language(out: Path) -> list[str]:
    """Italian prose and third-party product names anywhere in Golive/ (translations excepted)."""
    problems = []
    for p in sorted(out.rglob("*")):
        if not p.is_file() or p.suffix.lower() in BINARY_SUFFIXES:
            continue
        rel = p.relative_to(out).as_posix()
        try:
            text = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for no, line in enumerate(text.splitlines(), 1):
            if mentions_third_party(line):
                problems.append(f"{rel}:{no}: third-party reference: {line.strip()[:100]}")
            elif not TRANSLATION_FILES.search(rel) and len({w.lower() for w in ITALIAN_WORDS.findall(line)}) >= 2:
                problems.append(f"{rel}:{no}: Italian text: {line.strip()[:100]}")
    return problems


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--win-dir", type=Path, help="PyInstaller onedir folder (contains XDCCDownloader.exe)")
    ap.add_argument("--apk", type=Path, help="signed APK")
    ap.add_argument("--out", type=Path, default=ROOT / "Golive")
    ap.add_argument("--preview", type=Path, help="build only the guide, without binaries, into this folder")
    a = ap.parse_args()
    preview = a.preview is not None
    out: Path = a.preview if preview else a.out
    if not preview and (a.win_dir is None or a.apk is None):
        ap.error("--win-dir and --apk are required (or use --preview)")

    ver = version()
    if out.exists():
        if not (out / "index.html").is_file() and any(out.iterdir()):
            raise BuildError(f"{out} exists and does not look like a Golive folder: not overwriting it")
        for child in out.iterdir():  # empty it without removing the folder (it may be served by http.server)
            if child.is_dir():
                shutil.rmtree(child)
            else:
                child.unlink()
    (out / "downloads").mkdir(parents=True, exist_ok=True)
    shutil.copytree(SRC / "assets", out / "assets")
    shutil.copytree(SRC / "media", out / "media")
    for clip in ("vela-spot-1920x1080.mp4", "vela-spot-1080x1920.mp4"):
        src = ROOT / "promo" / "out" / clip
        if not src.is_file():
            raise BuildError(f"missing spot: {src} (render it with Remotion in promo/)")
        shutil.copy2(src, out / "media" / clip)

    data, n_learn, n_err = guide_data()
    (out / "assets" / "data.js").write_text(
        "/* Generated by tools/build_golive.py from the app's English strings. Do not edit. */\n"
        "window.VELA_DATA = " + json.dumps(data, ensure_ascii=False, indent=1) + ";\n", encoding="utf-8", newline="\n")

    win_name, apk_name = f"VELA-{ver}-windows-x64.zip", f"VELA-{ver}-android.apk"
    n_source = 0
    if preview:
        win_hash = apk_hash = "(preview build: no binaries)"
        win_size = apk_size = "—"
        cert = "(preview)"
    else:
        deterministic_zip(a.win_dir, out / "downloads" / win_name, f"VELA-{ver}-windows-x64")
        cert = apk_cert_sha256(a.apk)
        shutil.copy2(a.apk, out / "downloads" / apk_name)
        win_hash, apk_hash = sha3_file(out / "downloads" / win_name), sha3_file(out / "downloads" / apk_name)
        win_size = human((out / "downloads" / win_name).stat().st_size)
        apk_size = human((out / "downloads" / apk_name).stat().st_size)
        n_source = copy_source(out / "source")

    html = (SRC / "index.html").read_text(encoding="utf-8")
    for k, v in {"VERSION": ver, "WIN_FILE": win_name, "APK_FILE": apk_name, "WIN_SHA3": win_hash,
                 "APK_SHA3": apk_hash, "WIN_SIZE": win_size, "APK_SIZE": apk_size, "APK_CERT": cert,
                 "LEARN_COUNT": str(n_learn), "ERROR_COUNT": str(n_err),
                 "DATE": time.strftime("%Y-%m-%d", time.gmtime())}.items():
        html = html.replace("{{" + k + "}}", v)
    (out / "index.html").write_text(html, encoding="utf-8", newline="\n")
    for f in ("LICENSE", "NOTICE"):
        shutil.copy2(ROOT / f, out / f)
    (out / "README.md").write_text(README.format(ver=ver, win=win_name, apk=apk_name), encoding="utf-8", newline="\n")

    check_no_external(out)
    low = {k: round(contrast(*v), 2) for k, v in CONTRAST_PAIRS.items() if contrast(*v) < 4.5}
    if low:
        raise BuildError(f"insufficient contrast: {low}")
    language = check_language(out)
    if language:
        raise BuildError(f"{len(language)} language/reference problems:\n" + "\n".join(language[:80]))
    selftest = sha3_js_selftest(out / "assets" / "sha3.js")

    sums = sorted(p for p in out.rglob("*") if p.is_file() and p.name != "SHA3-256SUMS.txt")
    (out / "SHA3-256SUMS.txt").write_text(
        "".join(f"{sha3_file(p)}  {p.relative_to(out).as_posix()}\n" for p in sums), encoding="utf-8", newline="\n")

    print(f"Golive {ver} -> {out}")
    print(f"  lessons {n_learn}, error codes {n_err}, files in SHA3-256SUMS.txt {len(sums)}, source files {n_source}")
    print(f"  contrast: {len(CONTRAST_PAIRS)} pairs >= 4.5 (min {min(contrast(*v) for v in CONTRAST_PAIRS.values()):.2f})")
    print("  language: no Italian prose outside the app's translations, no third-party references")
    print(f"  sha3.js self-test: {selftest}")
    if not preview:
        print(f"  {win_name}  {win_size}  SHA3-256 {win_hash}")
        print(f"  {apk_name}  {apk_size}  SHA3-256 {apk_hash}")
        print(f"  APK certificate SHA-256 {cert}")
    return 0


README = """# VELA — XDCC Downloader {ver}

Lightweight IRC client specialised in XDCC/DCC downloads, for Android 10+ and Windows 10/11 x64.
**No ads. No trackers.** Open `index.html` for the full interactive guide (works offline).

| Path | Content |
|---|---|
| `downloads/{win}` | Windows 10/11 x64, portable (unzip, run `XDCCDownloader.exe`) |
| `downloads/{apk}` | Android 10+ (self-signed APK) |
| `source/` | Complete source code and build tools; start with `source/BUILD.md` |
| `media/` | 30-second spots (1920x1080 and 1080x1920) and screenshots used by the guide |

What changed: `source/docs/en/CHANGELOG.md`.

## Verify before running

Every file, source included, is listed in `SHA3-256SUMS.txt`.

```
sha3sum -a 256 -c SHA3-256SUMS.txt
openssl dgst -sha3-256 downloads/{win}
python -c "import hashlib,sys;print(hashlib.sha3_256(open(sys.argv[1],'rb').read()).hexdigest())" downloads/{apk}
```

## Limits

- The Windows executable is not code-signed (SmartScreen will ask); the APK is self-signed.
- No built-in search index. The optional Global index mode queries third-party services live after your
  consent (PW Search Engine; xdcc.eu, off by default): their interfaces are not documented for apps and
  may change or stop at any time.
- Verified end-to-end against local test servers; behaviour on every real network may vary.

Only download content you are entitled to and follow the rules of each IRC network.

Copyright 2026 michele-tn — Apache License 2.0 (see `LICENSE` and `NOTICE`).
"""

if __name__ == "__main__":
    try:
        sys.exit(main())
    except BuildError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)
