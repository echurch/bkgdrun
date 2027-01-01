#!/usr/bin/env python3
"""Delete BackgroundExplorer models by name (exact names or a regex). EC 01-Jan-2027

The front page lists every saved version of each model, each with a delete button that
POSTs {modelid} to <base>/models/del. The server refuses to delete a model that another
one derives from, so versions go newest first, re-reading the front page after each pass.
--version 1.0 restricts the selection to that version.

Without --yes it only lists what would be deleted. Models are not in a per-db area: this
deletes from the shared server, whatever simsdb the model uses. There is no undo.

Usage:
    delete_models.py EC_v8_2ev_fid5cm_simrates EC_v8_2ev_fid100cm_simrates        # list
    delete_models.py --regex '^EC_v8_2ev_.*_simrates$' --yes                         # delete
    delete_models.py --regex '^EC_v8_2ev_fid' --version 1.0                          # list v1.0 only
    delete_models.py --all --keep '^Carlos_Moreno_Model_2-2-26$' --keep '^EC_'        # everything else
"""
import argparse
import html
import re
import sys

import requests

BASE = "http://bgtest01.pnl.gov/dune"
BTN = re.compile(r'data-modelid="([0-9a-f]+)"\s+data-modelname="([^"]*)"\s+data-modelversion="([^"]*)"')


def listing(s, base):
    r = s.get(base + "/", timeout=300)
    r.raise_for_status()
    m = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', r.text)
    return [(i, html.unescape(n), v) for i, n, v in BTN.findall(r.text)], (m.group(1) if m else None)


def vkey(m):
    """newest first: numbered versions by number (desc); temporary (timestamp) versions after them"""
    v = m[2]
    return (m[1], 0, -float(v)) if re.match(r"^[\d.]+$", v) else (m[1], 1, v)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("names", nargs="*", help="exact model names")
    p.add_argument("--regex", help="also select names matching this regex")
    p.add_argument("--all", action="store_true", help="select every model (use with --keep)")
    p.add_argument("--keep", action="append", default=[], metavar="REGEX",
                   help="never select names matching this regex (repeatable)")
    p.add_argument("--version", help="only this version, e.g. 1.0")
    p.add_argument("--yes", action="store_true", help="really delete")
    p.add_argument("--base", default=BASE)
    a = p.parse_args()
    if not a.names and not a.regex and not a.all:
        sys.exit("give model names, --regex or --all")
    rx = re.compile(a.regex) if a.regex else None
    keeps = [re.compile(k) for k in a.keep]
    seln = lambda n: ((a.all or n in a.names or (rx is not None and rx.search(n)))
                      and not any(k.search(n) for k in keeps))

    s = requests.Session()
    models, _ = listing(s, a.base)
    sel = lambda m: seln(m[1]) and (a.version is None or m[2] == a.version)
    hit = sorted((m for m in models if sel(m)), key=vkey)
    if not hit:
        sys.exit("no model on the front page matches")
    for i, n, v in hit:
        print(f"  {n}  version {v}  id {i}")
    if not a.yes:
        print(f"{len(hit)} model version(s) selected. Re-run with --yes to delete.")
        return

    done, seen = 0, set()
    while True:
        models, token = listing(s, a.base)
        hit = sorted((m for m in models if sel(m) and m[0] not in seen), key=vkey)
        if not hit:
            break
        for i, n, v in hit:
            seen.add(i)
            data = {"modelid": i}
            if token:  # (the delete form has no csrf field today)
                data["csrf_token"] = token
            r = s.post(a.base + "/models/del", data=data, timeout=300, allow_redirects=True)
            ok = r.status_code == 200 and "Successfully deleted" in r.text
            print(f"  {'deleted' if ok else 'FAILED '} {n} v{v} ({i}): HTTP {r.status_code}"
                  + ("" if ok else " " + str(re.findall(r'alert[^>]*>\s*(.*?)\s*<', r.text, re.S)[:2])))
            done += ok
    print(f"{done} model version(s) deleted")


if __name__ == "__main__":
    main()
