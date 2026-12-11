"""Command-line entry point.

    python -m dealer_inquiry https://www.some-dealer.com [more URLs...]
    python -m dealer_inquiry --file urls.txt --dry-run
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from typing import List

from playwright.sync_api import sync_playwright

from .config import LeadInfo, RunOptions
from .runner import SiteResult, run_one


def parse_args(argv: List[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="dealer_inquiry",
        description="Open a dealership homepage, find a new vehicle and submit a test inquiry from its detail page.",
    )
    p.add_argument("urls", nargs="*", help="dealership homepage URL(s)")
    p.add_argument("-f", "--file", help="text file with one homepage URL per line (# for comments)")
    p.add_argument("--dry-run", action="store_true", help="fill the form but do not click submit")
    p.add_argument("--headless", action="store_true",
                   help="hide the browser window (some dealer sites block hidden browsers; default is a visible window)")
    p.add_argument("--headed", action="store_true", help=argparse.SUPPRESS)   # old flag, now the default
    p.add_argument("--channel", default=None, help='browser channel, e.g. "chrome" to use installed Google Chrome')
    p.add_argument("--name", default="Test Lead", help='customer name (default "Test Lead")')
    p.add_argument("--email", default=LeadInfo.email, help=f"test e-mail (default {LeadInfo.email})")
    p.add_argument("--phone", default=LeadInfo.phone, help=f"test phone (default {LeadInfo.phone})")
    p.add_argument("--zip", dest="zip_code", default=LeadInfo.zip_code, help=f"ZIP code (default {LeadInfo.zip_code})")
    p.add_argument("--timeout", type=int, default=180, help="seconds allowed per dealership (default 180)")
    p.add_argument("--max-vehicles", type=int, default=3, help="vehicles to try if a page has no form (default 3)")
    p.add_argument("--out", default="results", help="folder for screenshots and results.json (default ./results)")
    p.add_argument("--no-screenshots", action="store_true", help="do not save screenshots")
    p.add_argument("-v", "--verbose", action="store_true", help="print every decision the tool makes")
    args = p.parse_args(argv)
    if args.file:
        with open(args.file, encoding="utf-8") as fh:
            args.urls += [ln.strip() for ln in fh if ln.strip() and not ln.strip().startswith("#")]
    if not args.urls:
        p.error("give at least one homepage URL (or --file urls.txt)")
    return args


def _row(i: int, r: SiteResult) -> str:
    label = {"confirmed": "CONFIRMED", "submitted_unconfirmed": "UNCONFIRMED", "dry_run": "DRY-RUN OK",
             "blocked": "BLOCKED", "failed": "FAILED"}.get(r.status, r.status.upper())
    detail = r.evidence if r.status in ("confirmed", "dry_run") else (r.error or r.evidence)
    return f"{i:>2}  {label:<11} {r.homepage[:38]:<38}  {r.vehicle[:34]:<34}  {detail[:110]}"


def main(argv: List[str] = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    first, _, last = args.name.strip().partition(" ")
    lead = LeadInfo(first_name=first or "Test", last_name=last or "Lead", email=args.email,
                    phone=args.phone, zip_code=args.zip_code)
    run_dir = os.path.join(args.out, time.strftime("%Y%m%d-%H%M%S"))
    opts = RunOptions(headless=args.headless, dry_run=args.dry_run, timeout_s=args.timeout, out_dir=run_dir,
                      channel=args.channel, verbose=args.verbose, max_vehicles=args.max_vehicles,
                      screenshots=not args.no_screenshots)
    os.makedirs(run_dir, exist_ok=True)

    mode = "DRY RUN (no submissions)" if opts.dry_run else "LIVE (forms will be submitted)"
    print(f"{len(args.urls)} dealership(s), {mode}. Name {lead.full_name!r}, e-mail {lead.email}. Output: {run_dir}\n")

    results: List[SiteResult] = []
    with sync_playwright() as pw:
        launch = {"headless": opts.headless}
        if opts.channel:
            launch["channel"] = opts.channel
        try:
            browser = pw.chromium.launch(**launch)
        except Exception as exc:
            if opts.headless:
                raise
            # No screen to draw a window on (e.g. a Linux server): use a hidden browser.
            print(f"Could not open a browser window ({str(exc).splitlines()[0][:100]}); running headless.\n")
            launch["headless"] = True
            browser = pw.chromium.launch(**launch)
        try:
            for i, url in enumerate(args.urls, 1):
                print(f"[{i}/{len(args.urls)}] {url}", flush=True)
                r = run_one(browser, url, lead, opts)
                results.append(r)
                print(f"    -> {r.status} (stage: {r.stage}, {r.duration_s}s) "
                      f"{r.evidence if r.status in ('confirmed', 'dry_run') else r.error or r.evidence}\n", flush=True)
                with open(os.path.join(run_dir, "results.json"), "w", encoding="utf-8") as fh:
                    json.dump([x.to_dict() for x in results], fh, indent=2)
        finally:
            browser.close()

    print("=" * 120)
    print(f"{'#':>2}  {'RESULT':<11} {'DEALERSHIP':<38}  {'VEHICLE':<34}  DETAIL")
    for i, r in enumerate(results, 1):
        print(_row(i, r))
    ok = sum(r.status == ("dry_run" if opts.dry_run else "confirmed") for r in results)
    what = "reached a filled form" if opts.dry_run else "confirmed by the site"
    print("=" * 120)
    print(f"{ok}/{len(results)} {what}.  Details: {os.path.join(run_dir, 'results.json')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
