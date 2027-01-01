#!/usr/bin/env python3
"""Upload simulation JSONs to a BackgroundExplorer simulation database. EC 01-Jan-2027

    POST <base>/simulations/<db>/api/upload   (multipart, field "fupload", several files per request)

The server answers {"entries": {...}, "errors": {...}} per request; both are printed and
appended to upload_log_<db>.json next to the first file. Uploads go to the `testing` database
unless --db default is given together with --really-default.

Usage:
    upload_simdata.py upload_2ev/fid5cm/*.json upload_2ev/fid100cm/*.json
    upload_simdata.py --db default --really-default upload_prod/fid5cm/*.json
"""
import argparse
import datetime
import json
import os
import sys

import requests

BASE = "http://bgtest01.pnl.gov/dune"


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("files", nargs="+")
    p.add_argument("--db", default="testing", choices=("testing", "default"))
    p.add_argument("--really-default", action="store_true", help="required with --db default")
    p.add_argument("--base", default=BASE)
    p.add_argument("--batch", type=int, default=10, help="files per request")
    p.add_argument("--dry-run", action="store_true", help="list what would be sent")
    a = p.parse_args()
    if a.db == "default" and not a.really_default:
        sys.exit("--db default writes to the shared production database: add --really-default")

    url = f"{a.base}/simulations/{a.db}/api/upload"
    files = [f for f in a.files if f.endswith(".json") and not os.path.basename(f).startswith("upload_log")]
    print(f"{len(files)} files -> {url}")
    if a.dry_run:
        for f in files:
            d = json.load(open(f))
            print(f"  {os.path.basename(f)}: volume={d['volume']} nuclide={d['nuclide']}")
        return

    log, nok, nerr = [], 0, 0
    for i in range(0, len(files), a.batch):
        chunk = files[i:i + a.batch]
        handles = [open(f, "rb") for f in chunk]
        try:
            r = requests.post(url, files=[("fupload", (os.path.basename(f), h, "application/json"))
                                          for f, h in zip(chunk, handles)], timeout=600)
        finally:
            for h in handles:
                h.close()
        try:
            res = r.json()
        except ValueError:
            res = {"entries": {}, "errors": {None: f"HTTP {r.status_code}: {r.text[:300]}"}}
        ent, err = res.get("entries") or {}, res.get("errors") or {}
        nok += len(ent)
        nerr += len(err)
        for k, v in ent.items():
            print(f"  ok    {k}: {v}")
        for k, v in err.items():
            print(f"  ERROR {k}: {v}")
        log.append({"time": datetime.datetime.now().isoformat(timespec="seconds"), "url": url,
                    "files": [os.path.basename(f) for f in chunk], "status": r.status_code, "result": res})
    logfn = os.path.join(os.path.dirname(os.path.abspath(files[0])), f"upload_log_{a.db}.json")
    old = json.load(open(logfn)) if os.path.exists(logfn) else []
    json.dump(old + log, open(logfn, "w"), indent=1)
    print(f"{nok} entries inserted, {nerr} errors; log {logfn}")
    sys.exit(1 if nerr else 0)


if __name__ == "__main__":
    main()
