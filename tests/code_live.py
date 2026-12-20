"""The code tool on a live server: four real code questions (part of the weekly full checks,
deploy/security/checks.py, and run by hand right after the tool is switched on).

Signs in as a demo account that sees patient rows and as the aggregate-only one, asks each
question as the page does, one at a time, and checks that whoami offers code to the first and
not to the second, each answer ran code in a box and its figures equal raw SQL, a chart and a
table made by code open under their locked headers and only while their conversation exists,
and the aggregate-only account's question ran no code. At its end it forgets its conversations
(their files go with them), removes its sessions and puts the accounts' live query and table
back if a question changed one. What it asked stays in the usage record.
"""
import json, math, os, re, sys, time, urllib.error, urllib.parse, urllib.request

sys.path.insert(0, os.environ.get("CODE_LIVE_TESTS", "/app/tests"))
import ask_e2e as E  # noqa: E402  (sessions, raw SQL, cleanup)

USER, AGG, DS = os.environ.get("CODE_LIVE_USER", "demouser"), os.environ.get("CODE_LIVE_AGG", "agguser"), E.DS
fails, t00 = [], time.time()


def check(name, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {str(detail)[:240]}", flush=True)
    if not ok:
        fails.append(name)


def ask(q, cookie, model=None, dataset=None):
    body = {"q": q, "dataset": dataset or DS}
    if model:
        body["model"] = model
    req = urllib.request.Request(f"{E.ASK}/ask", data=json.dumps(body).encode(), method="POST",
                                 headers={"Cookie": f"sessionid={cookie}", "Content-Type": "application/json"})
    ev, event, t0 = {"step": []}, None, time.time()
    with urllib.request.urlopen(req, timeout=400) as resp:
        for raw in resp:
            line = raw.decode().rstrip("\n")
            if line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: ") and event:
                data = json.loads(line[6:])
                if event == "step":
                    ev["step"].append(data)
                elif event not in ("thinking", "ping"):
                    ev[event] = data
                if event == "done":
                    break
    ev["seconds"] = round(time.time() - t0, 1)
    if isinstance(ev.get("thread"), str):
        E.STARTED.add((ev["thread"], cookie))
    ev["text"] = ev.get("answer") if isinstance(ev.get("answer"), str) else json.dumps(ev.get("answer") or ev.get("error") or "")
    ev["runs"] = (ev.get("code") or {}).get("runs") or []
    ev["all"] = ev["text"] + "\n" + "\n".join(str(r.get("printed") or "") for r in ev["runs"])
    return ev


def fetch(path, cookie):
    req = urllib.request.Request(f"{E.ASK}/{path}", headers={"Cookie": f"sessionid={cookie}"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as exc:
        return exc.code, {}, b""


def model_of(ev, cookie):
    try:
        return str(E.get_json(f"{E.ASK}/trace?id={ev['trace_start']['id']}", cookie).get("model"))
    except Exception as exc:  # noqa: BLE001
        return f"not read ({type(exc).__name__})"


def ran(ev, language):
    ok = [r for r in ev["runs"] if r.get("ok") and (not language or r.get("language") == language)]
    return bool(ok), [(r.get("language"), r.get("ok"), r.get("seconds"), (r.get("problem") or "")[:60]) for r in ev["runs"]]


def has(ev, *figures):
    seen = E.numbers(ev["all"])
    return all(n in seen for n in figures), f"wanted {list(figures)}"


def main():
    asthma, obese = E.cond("lower(DESC) in ('asthma','asthm')"), E.cond("lower(DESC) like 'body mass index 30%'")
    alb = (f'select m._subject_id from medication m join "lkp_{E.P}medication__description" l on l._collection_id = m._id '
           f'where lower(l."{E.P}medication__description") like \'albuterol%\'')
    fem, mal = E.subj("gender", "upper(VAL) = 'F'"), E.subj("gender", "upper(VAL) = 'M'")
    T = {"asthma": E.count_of(asthma), "alb": E.count_of(asthma, alb), "F": E.count_of(fem), "M": E.count_of(mal),
         "Fo": E.count_of(obese, fem), "Mo": E.count_of(obese, mal), "Fa": E.count_of(asthma, fem), "Ma": E.count_of(asthma, mal)}
    print("raw SQL:", T, flush=True)
    me, agg = E.mint_session(USER), E.mint_session(AGG)
    kept = E.live_queries(E.live_accounts([USER, AGG]))
    try:
        d = E.get_json(f"{E.ASK}/datasets?dataset={urllib.parse.quote(DS)}", me)
        live = d.get("identity") == USER  # false on a dev copy that answers as one fixed person
        check(f"[offer] {USER} is offered the code tool on {DS}", d.get("code") is True, (d.get("identity"), d.get("access_level"), d.get("code")))
        da = E.get_json(f"{E.ASK}/datasets", agg)
        # a dataset on which the second account sees counts only (never patient rows)
        agg_ds = next((x["id"] for x in da.get("datasets") or [] if x.get("access_level") not in ("phi", "deid")), None) if live else None
        print("the second account's levels:", [(x["id"], x.get("access_level")) for x in da.get("datasets") or []], "| asks on:", agg_ds, flush=True)
        if agg_ds:
            wa = E.get_json(f"{E.ASK}/datasets?dataset={urllib.parse.quote(agg_ds)}", agg)
            check(f"[offer] {AGG}, aggregate-only on {agg_ds}, is not offered it there", wa.get("code") is False and wa.get("identity") == AGG,
                  (wa.get("identity"), wa.get("access_level"), wa.get("code")))
        opus = next((m["id"] for m in d.get("models") or [] if "opus" in m["id"].lower() and not m.get("server")), None)
        print("models offered:", [m["id"] for m in d.get("models") or []], "| default:", d.get("model"), flush=True)

        a = ask("Use code to work out what percent of patients with asthma have an albuterol inhaler recorded.", me)
        check("[python] the answer ran code in a box and the run worked", *ran(a, None))
        check("[python] its two counts equal raw SQL", *has(a, T["alb"], T["asthma"]))
        pct = f"{100 * T['alb'] / T['asthma']:.1f}"
        check("[python] and so does the percent", pct in a["all"], f"{pct}% | {a['seconds']} s | {model_of(a, me)} | {a['text'][:110]!r}")

        b = ask("In R, run a chi-squared test of gender against obesity (body mass index 30+). Print the 2 by 2 table and the p-value.", me)
        check("[r] the answer ran R in a box and the run worked", *ran(b, "r"))
        cells = (T["Fo"], T["F"] - T["Fo"], T["Mo"], T["M"] - T["Mo"])
        check("[r] the four cells of its table equal raw SQL", *has(b, *cells))
        (p, q), (r, s) = (cells[0], cells[1]), (cells[2], cells[3])
        n, den = p + q + r + s, (p + q) * (r + s) * (p + r) * (q + s)
        ps = [math.erfc(math.sqrt(x / 2)) for x in (n * (p * s - q * r) ** 2 / den, n * max(0, abs(p * s - q * r) - n / 2) ** 2 / den)]
        forms = {f for v in ps for f in (f"{v:.4f}", f"{v:.3f}", f"{v:.2f}", f"{v:.3g}", f"{v:.2g}")}
        check("[r] its p-value is the test's own (with or without the continuity correction)", any(f in b["all"] for f in forms),
              f"{ps[0]:.4f} or {ps[1]:.4f} | {b['seconds']} s | {b['text'][:100]!r}")

        c = ask("Using Python, make an interactive bar chart of the number of patients with asthma by gender, and save the numbers as a CSV file.", me, opus)
        check("[chart] the answer ran Python in a box and the run worked", *ran(c, "python"))
        if opus:
            check("[chart] asked of Opus, as the page offers for code, and Opus answered", model_of(c, me) == opus, model_of(c, me))
        files = [f for r in c["runs"] if r.get("ok") for f in r.get("files") or []]
        trace = urllib.parse.quote(str((c.get("code") or {}).get("trace")))
        chart = next((f for f in files if f.get("kind") == "chart" or str(f.get("stored")).endswith(".fig")), None)
        table = next((f for f in files if str(f.get("name")).lower().endswith(".csv")), None)
        check("[chart] the run kept a chart and a CSV file", bool(chart and table), [(f.get("name"), f.get("kind"), f.get("bytes")) for f in files])
        if chart:
            st, hd, blob = fetch(f"code-figure?trace={trace}&name={urllib.parse.quote(chart['stored'])}", me)
            figs = (json.loads(blob).get("figures") or []) if st == 200 else []
            check("[chart] the chart opens as numbers for the page to draw, under a policy that lets it do nothing",
                  st == 200 and len(figs) >= 1 and "default-src 'none'" in hd.get("content-security-policy", "") and hd.get("x-content-type-options") == "nosniff",
                  (st, len(figs), hd.get("content-security-policy"), len(blob)))
            if live:
                st, _, _ = fetch(f"code-figure?trace={trace}&name={urllib.parse.quote(chart['stored'])}", agg)
                check("[chart] another account cannot open it", st in (403, 404), st)
        if table:
            path = f"code-file?trace={trace}&name={urllib.parse.quote(table['stored'])}"
            st, hd, blob = fetch(path, me)
            seen = {int(x) for x in re.findall(r"\d+", blob.decode("utf-8", "replace"))}
            check("[chart] the CSV opens as text only, and holds the two counts raw SQL gives",
                  st == 200 and hd.get("content-type", "").startswith("text/csv") and "sandbox" in hd.get("content-security-policy", "")
                  and hd.get("x-content-type-options") == "nosniff" and T["Fa"] in seen and T["Ma"] in seen,
                  (st, hd.get("content-type"), [T["Fa"], T["Ma"]], blob[:80]))
            gone = E.post_json(f"{E.ASK}/forget", {"thread": c["thread"]}, me).get("forgotten")
            E.STARTED.discard((c["thread"], me))
            st, _, _ = fetch(path, me)
            check("[chart] deleting the conversation deletes its files", bool(gone) and st == 404, (gone, st))
        print(f"        {c['seconds']} s | {c['text'][:120]!r}", flush=True)

        if agg_ds:
            g = ask("Use Python to count the patients of each gender.", agg, dataset=agg_ds)
            check(f"[agg] {AGG}'s question on {agg_ds} ran no code", not g["runs"] and "run_code" not in [str(x) for x in g["step"]],
                  f"steps={g['step'][:6]} | {g['seconds']} s | {g['text'][:120]!r}")
    finally:
        E.cleanup([])
        E.put_back(kept)
    print(f"\n{'ALL PASS' if not fails else str(len(fails)) + ' FAILED: ' + '; '.join(fails)}  ({time.time() - t00:.0f} s)")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
