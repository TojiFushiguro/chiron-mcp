"""The docs site (docs/site, built by scripts/docs_site): it is what the generator builds,
no link inside it leads nowhere, it explains every setting the code reads, it names no
site, and it loads nothing from elsewhere.

Offline: no database, no model, no server.

    .venv/bin/python tests/docs_site.py

Exit code 0 means every check held.
"""

import html
import os
import pathlib
import re
import subprocess
import sys

import importlib.util

ROOT = pathlib.Path(__file__).resolve().parent.parent
# by its path: scripts/how_page has a build.py too, and the docs builder puts that folder on the path
_spec = importlib.util.spec_from_file_location("docs_site_build", ROOT / "scripts" / "docs_site" / "build.py")
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)

import settings_data  # noqa: E402  (scripts/docs_site, on the path now)

fails: list[str] = []


def check(label: str, cond: bool, detail="") -> None:
    print(f"{'PASS' if cond else 'FAIL'}  {label}  {str(detail)[:200]}")
    if not cond:
        fails.append(label)


SITE = ROOT / "docs" / "site"
built = subprocess.run([sys.executable, str(ROOT / "scripts" / "docs_site" / "build.py"), "--check"], capture_output=True, text=True)
check("the site on disk is what scripts/docs_site builds, and no link inside it leads nowhere", built.returncode == 0,
      built.stdout.strip() or built.stderr.strip())

files = build.build()
pages = {n: t for n, t in files.items() if n.endswith(".html")}
check("every page in the list of pages is built", sorted(pages) == sorted(f"{s}.html" for s in build.ORDER), sorted(pages))
check("and every page file is in the list", sorted(p.stem for p in (ROOT / "scripts" / "docs_site" / "pages").glob("[!_]*.html")) == sorted(build.ORDER))


def text(page: str) -> str:
    body = re.sub(r"<(script|style)\b.*?</\1>", " ", page, flags=re.S)
    return html.unescape(re.sub(r"<[^>]+>", " ", body))


# the words
named = {n: re.findall(r"(?i)genoquery|pcgc|oblix|cchmc|\bmy mac\b", text(t)) for n, t in pages.items()}
check("no page names a site", not any(named.values()), {n: v[:3] for n, v in named.items() if v})
dashes = {n: text(t).count("—") for n, t in pages.items()}
check("no page uses an em dash", not any(dashes.values()), {n: c for n, c in dashes.items() if c})
unfinished = [n for n, t in pages.items() if re.search(r"(?i)to be written|lorem ipsum|TODO", text(t))]
check("no page is unfinished", not unfinished, unfinished)

# nothing from elsewhere
outside = {n: re.findall(r"""(?i)<(?:script|link|img|iframe)[^>]+(?:src|href)=["']https?:[^"']*""", t) for n, t in pages.items()}
check("no page loads anything from elsewhere", not any(outside.values()), {n: v[:2] for n, v in outside.items() if v})
css_urls = re.findall(r"url\((?!\s*[\"']?data:)[^)]*\)", files["assets/docs.css"])
check("nor does the stylesheet", not css_urls, css_urls[:3])
js = files["assets/docs.js"]
check("the script fetches nothing but the site's own search index", not re.search(r"fetch\(|XMLHttpRequest|https?://", js) and "assets/search-index.js" in js)

# each page has one h1, and no "For / Time / You need" block under it (the user had it taken out, 19 Dec 2026)
for name, page in sorted(pages.items()):
    if name == "index.html":
        continue
    check(f"{name}: one title, and no For / Time block", page.count("<h1") == 1 and 'class="glance"' not in page
          and not re.search(r"<dt>[^<]*(For|Time|You need)</dt>", page))

# the settings: everything the code reads is explained, or left out for a stated reason
code = "\n".join(p.read_text() for p in (ROOT / "chiron_mcp").glob("*.py"))
read = set(re.findall(r"\b((?:CHIRON_MCP|CHIRON_SSO)_[A-Z0-9_]+)\b", code))
explained = settings_data.documented()
missing = sorted(read - explained - set(settings_data.INTERNAL))
check(f"every one of the {len(read)} settings the code reads is on the Settings page, or left out with a reason", not missing, missing)
gone = sorted((explained | set(settings_data.INTERNAL)) - read - {"CHIRON_MCP_WEB_PORT"})
gone = [g for g in gone if g.startswith(("CHIRON_MCP_", "CHIRON_SSO_"))]
check("and none that the code no longer reads", not gone, gone)
settings_page = text(pages["settings.html"])
unshown = sorted(n for rows in settings_data.GROUPS.values() for row in rows for n in row["names"] if n not in settings_page)
check("every setting in the list is shown on the page", not unshown, unshown)
both = [(row["names"][0], row["stack"]) for rows in settings_data.GROUPS.values() for row in rows if row.get("stack") and row["stack"] != "set for you"]
compose = (ROOT / "deploy" / "compose.yml").read_text()
wrong = [(n, s) for n, s in both for one in s.split(", ") if "${" + one not in compose]
check(f"the {len(both)} full-stack names are the ones deploy/compose.yml reads", not wrong, wrong)
env_example = (ROOT / "askpatch" / "env.example").read_text()
shown = {n for rows in settings_data.GROUPS.values() for row in rows for n in row["names"]}
example = set(re.findall(r"^#?([A-Z][A-Z0-9_]+)=", env_example, flags=re.M))
unexplained = sorted(example - shown - {"COMPOSE_PATH_SEPARATOR", "DISABLE_AUTOUPDATER", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"})
check("every line of the add-on's env.example is explained", not unexplained, unexplained)

# what the setup guide shows is what the add-on ships
setup = pages["setup.html"]
for snippet, name in (("ask-nginx.conf", "nginx"), ("ask-apache.conf", "Apache"), ("ask.caddy", "Caddy")):
    shipped = [l.strip() for l in (ROOT / "askpatch" / "proxy" / snippet).read_text().splitlines() if l.strip() and not l.strip().startswith("#")]
    absent = [l for l in shipped if html.escape(l, quote=False) not in setup]
    check(f"the {name} lines in the setup guide are the ones askpatch/proxy/{snippet} holds", not absent, absent[:3])
prompt_src = (ROOT / "askpatch" / "guide.md").read_text()
prompt = re.search(r"## Set up with AI \(fastest\).*?```text\n(.*?)\n```", prompt_src, flags=re.S).group(1)
page_prompt = html.unescape(re.search(r'data-lang="prompt".*?<pre><code>(.*?)</code></pre>', setup, flags=re.S).group(1))
check("the prompt for an AI assistant is the one in askpatch/guide.md", page_prompt.strip() == prompt.strip(),
      [a for a, b in zip(page_prompt.splitlines(), prompt.splitlines()) if a != b][:2])

# the pictures and tables shared with the "How Ask works" page are there
how = pages["how-it-works.html"]
check("How it works has its four diagrams and the 18 steps", how.count('<svg class="fig') == 4 and how.count('<span class="num">') >= 18,
      how.count('<svg class="fig'))
perm = pages["permissions.html"]
check("Permissions has the gates and the stores", 'id="gates"' in perm and 'id="kept"' in perm and perm.count('<svg class="fig') == 1)

# the code tool page: every limit it names is the one the code uses
code_page = " ".join(text(pages["code-tool.html"]).split())
runner_src = (ROOT / "chiron_mcp" / "runner.py").read_text()
coderun_src = (ROOT / "chiron_mcp" / "coderun.py").read_text()


def const(src: str, pattern: str) -> int:
    m = re.search(pattern, src, flags=re.M)
    return int(m.group(1).replace("_", "")) if m else -1


def mb(src: str, name: str) -> int:
    return const(src, rf"^{name} = (\d+) \* 1024 \* 1024")


said = {
    "time, memory and processes": "{} seconds, {} MB of memory, 1 CPU and {} processes".format(
        const(runner_src, r'^SECONDS = _int_env\("CHIRON_RUNNER_SECONDS", (\d+)\)'),
        const(runner_src, r'^MEMORY = \(os.environ.get\("CHIRON_RUNNER_MEMORY"\) or "(\d+)m"\)'),
        const(runner_src, r"^PIDS = (\d+)")),
    "working and scratch space": "{} MB of working space and {} MB of scratch space".format(
        const(runner_src, r"^WORK_MB = (\d+)"), const(runner_src, r"^TMP_MB = (\d+)")),
    "files a run keeps": "at most {} files, {} MB each, {} MB a run".format(
        const(runner_src, r"^FILES_MAX = (\d+)"), mb(runner_src, "FILE_MAX"), mb(runner_src, "FILES_TOTAL")),
    "turns": "at most {} runs waiting or going".format(const(runner_src, r'^PER_PERSON = _int_env\("CHIRON_RUNNER_PER_PERSON", (\d+)\)')),
    "the wait": "up to {} seconds".format(const(runner_src, r'^WAIT = _int_env\("CHIRON_RUNNER_WAIT", (\d+)\)')),
    "one box at a time": "One box at a time" if const(runner_src, r'^AT_ONCE = _int_env\("CHIRON_RUNNER_AT_ONCE", (\d+)\)') == 1 else "?",
    "runs per answer": "at most {} times".format(const(coderun_src, r"^RUNS_MAX = (\d+)")),
    "what is kept": "At most {} MB from one answer, and {} MB across one person's conversations".format(
        mb(coderun_src, "ANSWER_BYTES"), const(coderun_src, r'"CHIRON_MCP_CODE_KEEP_MB"\) or (\d+)\)')),
    "rows of a table": "at most {:,} rows".format(const(coderun_src, r'^DATA_ROWS = _setting\("CHIRON_MCP_CODE_ROWS", ([\d_]+)')),
    "size of a run's tables": "a run's tables {} MB together".format(mb(coderun_src, "DATA_BYTES")),
    "rows the code makes": "keep at most {} rows".format(const(coderun_src, r"^OUT_ROWS = (\d+)")),
    "memory for tables": "only while {} MB is free".format(const(coderun_src, r'^BUILD_MB = _setting\("CHIRON_MCP_CODE_BUILD_MB", (\d+)\)')),
}
unsaid = {k: v for k, v in said.items() if "-1" in v or v not in code_page}
check(f"the code tool page names the code's own {len(said)} limits", not unsaid, unsaid)
code_names = [n for row in settings_data.GROUPS["code"] for n in row["names"] if n != "COMPOSE_PROFILES"]
unread = [n for n in code_names if "${" + n not in compose]
check(f"the {len(code_names)} code tool names are the ones deploy/compose.yml reads", not unread, unread)

# the security page: its counts add up, and it leads with them
inc = build.includes
check(f"the review's ratings and its places each add up to the {inc.FOUND} problems found",
      sum(n for _, n, _ in inc.RATINGS) == inc.FOUND == sum(n for _, n, _ in inc.AREAS),
      (sum(n for _, n, _ in inc.RATINGS), sum(n for _, n, _ in inc.AREAS)))
sec = pages["security.html"]
check("the Security page leads with that figure, and lists the 14 promises",
      f"<b>{inc.FOUND}</b>" in sec and len(inc.PROMISES) == 14 and sec.count('<span class="num">') == 14)
# the checks at a glance, at the top of the Security page (the user's call, 20 Dec 2026): the parts add up
ask_ok, ask_run = sum(p[2] for p in inc.PLACES), sum(p[3] for p in inc.PLACES)
card_wrong = [c["title"] for c in inc.OUTSIDE + inc.DATA
              if f"<b>{inc._card_checks(c):,}</b> checks" not in sec or ("promise" in c and not 1 <= c["promise"] <= len(inc.PROMISES))]
check(f"the Security page opens with the checks at a glance, and they add up: {ask_ok:,} of {ask_run:,} in {len(inc.PLACES)} places, "
      f"{inc.ADDON[1]:,} in the add-on's image",
      'id="at-a-glance"' in sec and sec.index('id="at-a-glance"') < sec.index('id="promises"')
      and f"<b>{ask_ok:,}<small> / {ask_run:,}</small></b>" in sec
      and f"<b>{ask_run + inc.ADDON[1]:,}</b><span>automated checks ran" in sec
      and f"<b>{len(inc.PLACES) + 1}</b><span>places" in sec
      and f"<b>{inc.holds()}<small> / {len(inc.PROMISES)}</small></b><span>promises hold" in sec
      and inc.ADDON[0] <= inc.ADDON[1] and all(p[2] <= p[3] for p in inc.PLACES)
      and all(live <= everywhere for _, _, live, everywhere, _, _ in inc.PROMISES)
      and not card_wrong and sec.count('class="sec-count"') == len(inc.OUTSIDE) + len(inc.DATA),
      card_wrong)
check("the first page's live figure is the Security page's", f"A live server passes {inc.live_checks()} security checks" in text(pages["index.html"]))

# light unless the reader picks dark (the user's call, 20 Dec 2026): nothing follows the computer's own setting
css = files["assets/docs.css"]
check("the docs open light, and turn dark only when the reader picks it",
      "prefers-color-scheme" not in css and "matchMedia" not in js and ":root[data-theme=\"dark\"] {" in css
      and "root.dataset.theme === 'dark'" in js and all(build.THEME_BOOT in t for t in pages.values()))

stale = [n for n, t in pages.items() if re.search(r"(?i)travels in the address|in the address of its request", text(t))]
check("no page says a question travels in a request's address (it travels in the body)", not stale, stale)

# the changelog: each entry is a real version of this repository, dated as the repository dates it, newest first
import changelog_data  # noqa: E402

releases = changelog_data.RELEASES
known = {k for k, _ in changelog_data.KINDS}


def commit_day(version: str) -> str:
    out = subprocess.run(["git", "-C", str(ROOT), "log", "-1", "--format=%ad", "--date=short", version + "^{commit}"],
                         capture_output=True, text=True)
    return out.stdout.strip() if out.returncode == 0 else f"no such version ({out.stderr.strip()[:60]})"


wrong_day = {r["version"]: (r["date"], commit_day(r["version"])) for r in releases if commit_day(r["version"]) != r["date"]}
check(f"each of the {len(releases)} changelog entries is a version in this repository, with that version's date", not wrong_day, wrong_day)
days = [r["date"] for r in releases]
versions = [r["version"] for r in releases]
odd = [r["version"] for r in releases if not r["changes"] or any(k not in known for k, _ in r["changes"]) or not r["title"] or not r["summary"]]
check("the changelog is newest first, names each version once, and every entry has a title, a summary and changes of known kinds",
      days == sorted(days, reverse=True) and len(set(versions)) == len(versions) and not odd, odd)
cl = pages["changelog.html"]
months = sorted({r["date"][:7] for r in releases}, reverse=True)
rail = re.search(r'<nav class="toc".*?</nav>', cl, re.S)
rail = rail.group(0) if rail else ""
order = re.findall(r'<section class="cl-month" aria-labelledby="m-(\d{4}-\d{2})"', cl)
missing = [v for v in versions if cl.count(f'id="v-{v}"') != 1]
misplaced = []
for part in re.split(r'(?=<section class="cl-month")', cl)[1:]:
    month = re.search(r'id="m-(\d{4}-\d{2})"', part).group(1)
    misplaced += [f"{day} under {month}" for day in re.findall(r'<time datetime="(\d{4}-\d{2}-\d{2})"', part) if not day.startswith(month)]
dated = len(re.findall(r"<time datetime=", cl)) == len(releases)
rail_wrong = [m for m in months if f'href="#m-{m}"' not in rail] + [v for v in versions if f'href="#v-{v}"' in rail]
check(f"the Changelog is one timeline: its {len(months)} months newest first, and each of the {len(releases)} entries once, "
      "dated, under its own month",
      order == months and dated and not (missing or misplaced), (order, missing, misplaced))
check("the Changelog's list of headings holds the months only, so it stays short", rail and not rail_wrong, rail_wrong)
newest = releases[0]
check("the first page shows the newest entry, and leads to it",
      f'href="changelog.html#v-{newest["version"]}"' in pages["index.html"] and html.escape(newest.get("announce") or newest["title"], quote=False) in pages["index.html"])

index = files["assets/search-index.js"]
check("the search index covers every page", all(f'"p":"{s}"' in index for s in build.ORDER))
check("search finds each changelog entry, though the list of headings no longer names them",
      all(f'"a":"v-{v}"' in index for v in versions), [v for v in versions if f'"a":"v-{v}"' not in index])

# each page as Markdown (llms-full.txt holds them all)
import json  # noqa: E402

def fences_out(md: str) -> str:
    return re.sub(r"```.*?```", " ", md, flags=re.S)


mds = {f"{s}.html": p["md"] for s, p in build.load_pages().items()}
bad_md = {}
for name, page in sorted(pages.items()):
    md = mds.get(name)
    title = build.front_matter((ROOT / "scripts" / "docs_site" / "pages" / name).read_text())[0]["title"]
    problems = []
    if not md:
        problems.append("no Markdown")
    else:
        if not md.startswith(f"# {title}\n"):
            problems.append("does not start with its title")
        if re.search(r"</?(?:div|span|p|a|b|ul|li|table|tr|td|figure|svg|button|section|details)\b", fences_out(md)):
            problems.append("HTML left in it")
        if "—" in md:
            problems.append("an em dash")
        if re.search(r"\*\*\*\*|\]\(\[|\n{3,}", md):
            problems.append("broken marks")
    if problems:
        bad_md[name] = problems
check(f"every one of the {len(pages)} pages turns into clean Markdown, under its title", not bad_md, bad_md)

# a page opens with its title: no group label above it, and no Copy for AI button anywhere (the user's call, 19 Dec 2026)
labelled = sorted(n for n, t in pages.items() if 'class="eyebrow"' in t or 'class="page-top"' in t)
check("no page has a label above its title", not labelled, labelled)
copy_for_ai = sorted(n for n, t in pages.items() if 'class="ai-copy"' in t or 'id="page-md"' in t or "Copy for AI" in t)
check("no page has a Copy for AI button", not copy_for_ai, copy_for_ai)

# the setup page's "Set up Ask with AI": one button, and it copies the whole prompt
setup = pages["setup.html"]
buttons = re.findall(r'<button class="prompt-copy" type="button" data-copy="#([^"]+)">', setup)
target = re.search(r'<details class="fold ai-setup-prompt" id="setup-prompt">.*?<pre><code>(.*?)</code></pre>', setup, re.S)
prompt = html.unescape(re.sub(r"<[^>]+>", "", target.group(1))) if target else ""
check("the setup page's Set up Ask with AI copies the whole prompt",
      buttons == ["setup-prompt"] and prompt.startswith("Set up the Ask add-on") and "{{" not in prompt
      and "askpatch/guide.md" in prompt and "python3 check.py" in prompt and prompt.rstrip().endswith("how to remove it."),
      {"buttons": buttons, "prompt starts": prompt[:40]})
check("no other page has a prompt button", [n for n, t in pages.items() if "prompt-copy" in t and n != "setup.html"] == [])
check("Set up Ask with AI comes first on the setup page, under the PHI warning",
      setup.index('class="callout phi"') < setup.index('id="with-ai"') < setup.index('id="what"') < setup.index('id="steps"'))

full, short = files["llms-full.txt"], files["llms.txt"]
spots = [full.find(f"\n{mds[f'{s}.html'].splitlines()[0]}\n") for s in build.ORDER]
check("llms-full.txt holds every page, in the order of the list of pages", all(x > 0 for x in spots) and spots == sorted(spots), spots)
check("llms.txt lists every page and leads to llms-full.txt",
      all(f"]({s}.html)" in short for s in build.ORDER) and "](llms-full.txt)" in short and short.startswith("# "))
named_txt = re.findall(r"(?i)genoquery|pcgc|oblix|cchmc|\bmy mac\b", full + short)
check("neither file names a site or uses an em dash", not named_txt and "—" not in full + short, named_txt[:3])

# the screenshots
imgs = {n: re.findall(r"<img\b[^>]*>", t) for n, t in pages.items()}
no_alt = {n: [i[:80] for i in v if not re.search(r'\balt="[^"]{20,}"', i)] for n, v in imgs.items()}
check("every picture says what it shows, in its alt text", not any(no_alt.values()), {n: v for n, v in no_alt.items() if v})
used = {re.search(r'src="img/([^"]+)"', i).group(1) for v in imgs.values() for i in v if 'src="img/' in i}
taken = {p.name for p in (ROOT / "scripts" / "docs_site" / "img").glob("*.webp")}
check(f"each of the {len(taken)} screenshots is on a page, and every one a page shows is there", used == taken,
      {"unused": sorted(taken - used), "missing": sorted(used - taken)})
check("every screenshot is listed with its alt text and caption", taken == {f"{k}.webp" for k in inc.SHOTS}, sorted(inc.SHOTS))
sized = [i[:80] for v in imgs.values() for i in v if not re.search(r'\bwidth="\d+" height="\d+"', i)]
check("every picture states its size, so the page does not jump as it loads", not sized, sized[:3])

# the accuracy page, against what it reports
acc = text(pages["accuracy.html"])
cases = inc.e2e_count()
check(f"the Accuracy page's fixed question set is the one tests/ask_e2e.py holds ({cases} cases)",
      f"{cases} of {cases}" in acc and f"{cases} questions and flows" in acc, cases)
check("the Accuracy page has its diagram of where a figure comes from", 'id="fig-source"' in pages["accuracy.html"])

print()
print("ALL PASS" if not fails else f"{len(fails)} FAILED")
for label in fails:
    print("  FAIL", label)
raise SystemExit(1 if fails else 0)
