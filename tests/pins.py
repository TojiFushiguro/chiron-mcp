"""The packages underneath are fixed in place, and carry their makers' security fixes.

Ask and Chiron run on other people's packages: Django, the REST framework, the database
driver, the web server program, the model program. Which version of each is installed is
decided in one file (constraints.txt) and one line of each image recipe, so that a rebuild
installs what was tested and nothing newer by accident. This suite checks that this is
still so, and that no version named there is older than a security fix its makers have
published.

  [pinned]     every line of the pins file names one exact version, once; both image
               recipes install with it; the model program is one exact version too;
  [installed]  what is installed here is what the pins say, and (in the server's image)
               nothing is installed that has no pin;
  [fixes]      no pin is older than a published security fix: FLOORS below, as known on
               FLOORS_AS_OF;
  [worker]     the web server program's faults fixed in its newest version are in a part
               this deployment does not use, as long as it is started the way it is now;
  [base]       every image recipe (the server's, the add-on's, the two code boxes) names its
               base image by digest and takes Debian's security updates when it is built;
  [lean]       the app images keep no package installer (npm, pip): nothing can be installed
               in a running container, and the installers' own known holes go with them.

    .venv/bin/python tests/pins.py

Exit code 0 means every check held.

When a security release comes out: add it to FLOORS with where it was published, raise the
pin in constraints.txt, rebuild the image, and run every suite before it goes anywhere.
"""

import importlib.metadata as metadata
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# inside the server's own image (the run that checks the image sets EXPECT_LOCKED)
IN_IMAGE = os.environ.get("EXPECT_LOCKED") == "1" or Path("/.dockerenv").exists()

FLOORS_AS_OF = "2026-12-19"
# package, the release line it is about, the first version that carries the fixes, what they
# are in general words, and where that is published
FLOORS = [
    ("Django", "5.2", "5.2.20", "security fixes of 2 December 2026, two of them rated high",
     "https://docs.djangoproject.com/en/stable/releases/5.2.20/"),
    ("djangorestframework", "3.18", "3.18.3", "three security fixes (3.18.2 had them first, with a fault of its own)",
     "https://security-tracker.debian.org/tracker/source-package/djangorestframework"),
    # found by a scan of the images with Grype on 19 Dec 2026
    ("certifi", "2026", "2026.10.18", "takes out root certificates whose intermediate keys were exposed (rated critical)",
     "https://github.com/advisories/GHSA-6q48-6c7w-9gw2"),
    ("urllib3", "2", "2.8.0", "three fixes, two rated high (an unbounded chunk-size line, HTTPS proxy settings)",
     "https://github.com/advisories/GHSA-vxq7-64xx-v4gw"),
    ("PyJWT", "2", "2.15.0", "two fixes in reading signed tokens",
     "https://github.com/advisories/GHSA-42vr-xj54-vc7v"),
    ("opentelemetry-api", "1", "1.45.2", "two fixes rated medium: slow parsing of a crafted trace header",
     "https://github.com/advisories/GHSA-mf5v-w3w3-f6cg"),
]
# Fixed in a newer version, in a part that is not used here: said, and the reason checked.
NOT_USED_HERE = [
    ("gunicorn", "27.0.0", "its fixes are in the ASGI worker; Chiron is started as a WSGI app on the default worker",
     "https://security-tracker.debian.org/tracker/source-package/gunicorn"),
]
# installed by the image itself, not by the pins
OWN = {"pip", "setuptools", "wheel", "chiron-mcp"}
# pinned, but installed in one image only: the web server program runs Chiron in the server's
# image (the add-on serves no Chiron of its own), and a site's own Chiron brings in its own
# packages in the add-on's image, only when that Chiron asks for them
SERVER_ONLY = {"gunicorn"}
SITE_ONLY = {"django-picklefield", "django-q2", "et-xmlfile", "openpyxl"}
# the add-on's image holds the site's Chiron at /srv/chiron (askpatch/Dockerfile); the server's does not
ADDON_IMAGE = Path("/srv/chiron/requirements/base.txt").exists()

FAILED = 0
NOTES = 0


def check(name: str, ok: bool, detail: object = "") -> bool:
    global FAILED
    FAILED += not ok
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {str(detail)[:300]}".rstrip())
    return ok


def note(text: str) -> None:
    global NOTES
    NOTES += 1
    print(f"NOTE  {text}")


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def key(version: str) -> tuple:
    """Order for the plain versions these packages use (5.2.20, 2026.7.22, 2.9.0.post0)."""
    out = []
    for part in re.split(r"[.+!-]", version):
        m = re.fullmatch(r"(\d+)(.*)", part)
        out.append((int(m.group(1)), m.group(2)) if m else (-1, part))
    return tuple(out)


def read_pins() -> tuple[dict, list]:
    """The pins file: {name as written: version}, and every line that is not one exact pin."""
    pins, odd = {}, []
    for raw in (ROOT / "constraints.txt").read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = re.fullmatch(r"([A-Za-z0-9][A-Za-z0-9_.\-]*)==([0-9][A-Za-z0-9.!+\-]*)", line)
        if not m or "*" in line:
            odd.append(line)
            continue
        if norm(m.group(1)) in {norm(n) for n in pins}:
            odd.append(line + "  (named twice)")
            continue
        pins[m.group(1)] = m.group(2)
    return pins, odd


def part1(pins: dict, odd: list) -> None:
    check("[pinned] every line of the pins file names one package at one exact version, once", not odd and len(pins) >= 30,
          odd or f"{len(pins)} packages")
    recipes = [p for p in (ROOT / "deploy" / "Dockerfile", ROOT / "askpatch" / "Dockerfile") if p.exists()]
    check("[pinned] an image recipe is here to read", bool(recipes), [str(p.relative_to(ROOT)) for p in recipes])
    for path in recipes:
        text, name = path.read_text(), str(path.relative_to(ROOT))
        # every pip line that installs requirements names the pins file (the project itself is
        # installed with --no-deps, which installs nothing else)
        lines = [l for l in re.findall(r"pip install[^\n]*(?:\\\n[^\n]*)*", text)]
        loose = [l.split("\n")[0][:90] for l in lines
                 if "--no-deps" not in l and "constraints.txt" not in l and "$c " not in l]
        check(f"[pinned] {name}: every package install goes through the pins file", bool(lines) and not loose, loose or len(lines))
        m = re.search(r"(?m)^ARG CLAUDE_CODE_VERSION=(\S+)", text)
        check(f"[pinned] {name}: the model program is one exact version",
              bool(m) and re.fullmatch(r"\d+\.\d+\.\d+", m.group(1)) is not None
              and "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" in text, m.group(1) if m else "no version line")
    compose = ROOT / "askpatch" / "compose.yml"
    if compose.exists():
        check("[pinned] the add-on uses the pins unless its operator turns them off",
              "USE_CONSTRAINTS: ${USE_CONSTRAINTS:-1}" in compose.read_text())
    install = ROOT / "install.sh"
    if install.exists():
        check("[pinned] an install on a computer (install.sh) uses the pins too",
              re.search(r"pip install[^\n]*-c constraints\.txt", install.read_text()) is not None)


def part2(pins: dict) -> None:
    have = {norm(d.metadata["Name"]): d.version for d in metadata.distributions() if d.metadata["Name"]}
    wanted = {norm(n): v for n, v in pins.items()}
    differ = sorted((n, v, have[n]) for n, v in wanted.items() if n in have and have[n] != v)
    absent = sorted(n for n in wanted if n not in have)
    extra = sorted((n, v) for n, v in have.items() if n not in wanted and n not in OWN)
    check("[installed] every pinned package that is installed here is at the pinned version", not differ,
          differ or f"{len(wanted) - len(absent)} of {len(wanted)} installed")
    check("[pinned] the packages pinned for one image only are in the pins file",
          (SERVER_ONLY | SITE_ONLY) <= set(wanted), sorted((SERVER_ONLY | SITE_ONLY) - set(wanted)))
    if IN_IMAGE:
        # a site's packages are there only if its Chiron asks; the web server program only in the server's image
        optional = SITE_ONLY | (SERVER_ONLY if ADDON_IMAGE else set())
        missing = [n for n in absent if n not in optional]
        check(f"[installed] in the {'add-on' if ADDON_IMAGE else 'server'}'s image every pinned package it uses is there",
              not missing, missing or f"not used by this image: {', '.join(n for n in absent if n in optional) or 'none'}")
        check("[installed] and nothing is installed there that has no pin (a package another one "
              "brings in would otherwise change by itself at a rebuild)", not extra, extra)
    else:
        rest = [n for n in absent if n not in SITE_ONLY]
        if rest:
            note(f"not installed on this computer (the server's image has them): {', '.join(rest)}")
        if any(n in SITE_ONLY for n in absent):
            note(f"pinned for a site's own Chiron (the add-on), not installed here: {', '.join(n for n in absent if n in SITE_ONLY)}")
        if extra:
            note(f"{len(extra)} package(s) on this computer have no pin; the check for that runs in the server's image")


def part3(pins: dict) -> None:
    by_name = {norm(n): v for n, v in pins.items()}
    for name, line, floor, what, where in FLOORS:
        pinned = by_name.get(norm(name))
        if pinned is None:
            note(f"{name} is not in the pins file: nothing to compare with {floor}")
            continue
        if not (pinned == line or pinned.startswith(line + ".")):
            note(f"{name} is pinned at {pinned}, another release line than {line}: look up that line's security "
                 f"releases and add it to FLOORS")
            continue
        check(f"[fixes] {name} is pinned at {floor} or newer: {what}", key(pinned) >= key(floor),
              f"pinned {pinned}; fixes in {floor} ({where}; as known on {FLOORS_AS_OF})")
    for name, fixed, why, where in NOT_USED_HERE:
        pinned = by_name.get(norm(name))
        if pinned and key(pinned) < key(fixed):
            note(f"{name} is pinned at {pinned}; {fixed} has security fixes, in a part not used here: {why} ({where})")


def part4() -> None:
    start = ROOT / "deploy" / "entrypoint-chiron.sh"
    if not start.exists():
        note("the deployment's start script is not here: how the web server program is started was not read")
        return
    text = start.read_text()
    m = re.search(r"gunicorn[^\n]*(?:\\\n[^\n]*)*", text)
    line = m.group(0) if m else ""
    check("[worker] Chiron is started as a WSGI app on the web server program's default worker "
          "(its ASGI worker, where the newest fixes are, is not used)",
          "project.wsgi:application" in line and not re.search(r"(^|\s)(-k|--worker-class)\b", line)
          and "asgi" not in line.lower(), " ".join(line.split())[:200])


RECIPES = ["deploy/Dockerfile", "askpatch/Dockerfile", "sandbox/python/Dockerfile", "sandbox/r/Dockerfile"]
APP_RECIPES = ["deploy/Dockerfile", "askpatch/Dockerfile"]


def part5() -> None:
    for name in RECIPES:
        path = ROOT / name
        if not path.exists():
            note(f"{name} is not here: its base image was not read")
            continue
        text = path.read_text()
        stages = set(re.findall(r"(?mi)^FROM\s+\S+\s+AS\s+(\S+)", text))
        bases = [b for b in re.findall(r"(?mi)^FROM\s+(\S+)", text) if b not in stages]
        loose = [b for b in bases if not re.search(r"@sha256:[0-9a-f]{64}$", b)]
        check(f"[base] {name}: every base image is named by digest", bool(bases) and not loose, loose or len(bases))
        check(f"[base] {name}: Debian's security updates are taken when it is built",
              re.search(r"apt-get (-y upgrade|upgrade -y)", text) is not None)
    for name in APP_RECIPES:
        path = ROOT / name
        if path.exists():
            text = path.read_text()
            check(f"[lean] {name}: npm is removed once the model program is in, and pip once the packages are",
                  "rm -rf /usr/local/lib/node_modules/npm" in text and "pip uninstall -y pip" in text)
    if IN_IMAGE:
        import importlib.util
        left = [n for n, gone in (("npm", not Path("/usr/local/lib/node_modules/npm").exists()),
                                  ("npx", not Path("/usr/local/bin/npx").exists()),
                                  ("pip", importlib.util.find_spec("pip") is None)) if not gone]
        check("[lean] in the server's image no package installer is left (npm, npx, pip)", not left, left)


def main() -> int:
    if not (ROOT / "constraints.txt").exists():
        check("[pinned] the pins file (constraints.txt) is here", False, str(ROOT))
        print("\n1 FAILED")
        return 1
    pins, odd = read_pins()
    part1(pins, odd)
    part2(pins)
    part3(pins)
    part4()
    part5()
    print(f"\n{'ALL PASS' if not FAILED else f'{FAILED} FAILED'}" + (f"  ({NOTES} note(s))" if NOTES else ""))
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
