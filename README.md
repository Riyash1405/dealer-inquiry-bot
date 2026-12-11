# Dealer Inquiry Bot

A command-line tool that takes **any car dealership's homepage URL** and, without manual steps:

1. finds and opens the **new-vehicle inventory** page,
2. picks a vehicle and opens its **vehicle details page (VDP)**,
3. opens that vehicle's **inquiry form**, fills it with test contact details for the customer **"Test Lead"** and submits it,
4. **reports whether the site confirmed the submission**, with the evidence (thank-you text, redirect URL or alert) and screenshots.

It is a deterministic browser automation script (Python + [Playwright](https://playwright.dev/python/)). **It makes zero LLM calls.** Every decision is a keyword heuristic in one file, `dealer_inquiry/keywords.py`.

---

## Setup

Requires Python 3.9+.

```bash
git clone <this repo> && cd dealer-inquiry-bot
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m playwright install chromium
```

## Run

```bash
# one dealership
python -m dealer_inquiry https://www.example-dealer.com

# several, or a file with one URL per line
python -m dealer_inquiry https://www.dealer-one.com https://www.dealer-two.com
python -m dealer_inquiry --file urls.txt

# fill the form but do NOT click submit (safe for trying the tool on any site)
python -m dealer_inquiry --dry-run --file urls.txt

# use your installed Google Chrome instead of Playwright's Chromium
python -m dealer_inquiry --channel chrome https://www.example-dealer.com
```

A browser window opens while it runs; no input is needed. This is on purpose: several dealer sites
(notably Dealer.com sites behind Akamai) answer a hidden "headless" browser with *HTTP 403 Access Denied*
but load normally in a regular window. For example, `cmascolonialcadillac.com` was blocked in headless
mode and worked in a visible window. Use `--headless` to hide the window; on a machine with no display
the tool switches to headless automatically.

| Option | Default | |
|---|---|---|
| `--name` | `Test Lead` | customer name (split into first/last when the form asks for both) |
| `--email` | `test.lead@example.com` | test e-mail |
| `--phone` | `2015550123` | test phone (555-01xx is the reserved fictional range) |
| `--zip` | `10001` | ZIP code, used only if the form asks |
| `--dry-run` | off | fill everything, don't submit |
| `--headless` | off | hide the browser window (some sites then refuse access) |
| `--timeout` | `180` | seconds allowed per dealership |
| `--max-vehicles` | `3` | vehicles to try if a detail page has no usable form |
| `--out` | `results/` | where screenshots and `results.json` go |
| `-v` | off | print every decision (links scored, button clicked, fields filled) |

The comment box always says the lead is an automated test and needs no follow-up.

### Output

```
[1/3] https://www.dealer-one.com
    -> confirmed (stage: done, 21.4s) page shows: Thank You! Your request has been submitted.
...
 #  RESULT      DEALERSHIP                     VEHICLE                       DETAIL
 1  CONFIRMED   https://www.dealer-one.com     2025 Ford Mustang EcoBoost    page shows: Thank You! ...
 2  BLOCKED     https://www.dealer-two.com     2025 Subaru Outback           form requires solving a reCAPTCHA checkbox ...
2/3 confirmed by the site.  Details: results/20261209-142723/results.json
```

Each run writes `results/<timestamp>/results.json` and, per dealership, screenshots of every step:
`1-homepage.png`, `2-inventory.png`, `3-vehicle.png`, `4-form-filled.png`, `5-after-submit.png`.

| Status | Meaning |
|---|---|
| `confirmed` | Submitted, and the site showed proof (see below). **This is the success criterion.** |
| `submitted_unconfirmed` | Submit was clicked but no confirmation appeared (errors are listed if any) |
| `blocked` | The site refused automation, showed a bot-check page that did not clear by itself (e.g. Cloudflare "Verifying you are human"), or demanded a CAPTCHA. The tool does not solve these. |
| `dry_run` | Form found and filled; submit intentionally not clicked |
| `failed` | Stopped at `stage` (homepage / inventory / vehicle / form / submit), with the reason |

---

## How it works

```
homepage ──► new-inventory page ──► vehicle detail page ──► inquiry form ──► submit ──► confirmation?
 (score <a> links)  (wait/scroll for listing links)  (click best CTA)   (classify + fill)     (text / URL / alert)
```

Code layout:

| File | Role |
|---|---|
| `dealer_inquiry/keywords.py` | **All decisions.** Regexes and point-based scoring for links, buttons, fields, forms and confirmations. Pure Python, unit-tested. |
| `dealer_inquiry/page_scripts.py` | JavaScript that *collects facts* (links, buttons, fields, labels, visibility) and tags elements with `data-dlq="n"` so Python can act on them. Walks into iframes and open shadow DOM. |
| `dealer_inquiry/navigation.py` | Steps 2–3: inventory page and vehicle page |
| `dealer_inquiry/forms.py` | Step 4: find, fill, submit, confirm |
| `dealer_inquiry/browser.py` | Robust clicking, overlays, frames, CAPTCHA detection, screenshots |
| `dealer_inquiry/runner.py` / `cli.py` | Runs one site end-to-end / command line and summary |

**Step 2: find new inventory.** Every `<a>` on the homepage is scored. Dropdown menus are in the DOM even when collapsed, so hidden links count. URL shapes of the common dealer platforms score highly: `searchnew.aspx` (DealerOn), `/new-inventory/` (Dealer.com), `/new-vehicles/` (Dealer Inspire), `/inventory/new` (Team Velocity), `/search/new-honda/?tp=new` (Dealer eProcess), any `?…=new` parameter, and so on. Link text like "New Vehicles", "Shop New" or "2957 New Cars" adds points. Anything mentioning used, pre-owned, specials, finance or service is ruled out. Duplicate links (header + footer) add confidence. If nothing qualifies, it hovers the top-level menu items (some menus render on hover) and looks again. As a last resort it tries the standard inventory paths of those platforms on the given domain. The inventory URL itself is never hard-coded.

**Step 3: pick a vehicle.** Listings are rendered by JavaScript and often lazy-loaded, so the tool polls for up to 20 s and scrolls between polls. Some platforms show model tiles first ("46 Tacomas from $33,518") instead of cars; then the tool follows a tile one level down (`/inventory/new` → `/inventory/new/toyota/tacoma`) and looks there. Vehicle links are recognised by a 17-character VIN in the URL, known VDP URL shapes (`/new/Make/2025-...htm`, `/new-City-2025-...-VIN`, `/inventory/new-2025-...`, `/viewdetails/new/...`) and a model year. Window-sticker, CARFAX and used-vehicle links are excluded (judged on the URL path, so tracking parameters like `?type=lease` don't disqualify a good link). The first listing is opened. If its page has no usable form, the next one is tried (up to `--max-vehicles`).

**Step 4: open the form.** Cookie banners and promo pop-ups are closed first, always choosing the privacy-preserving button ("Deny", "Reject", "No thanks", "×"), never "Accept all". Clickables include real buttons and links, plus plain `<div>`s that sites make clickable with JavaScript and a pointer cursor (Team Velocity's "Send us a message" is one). They are ranked: "Confirm/Check Availability" > "Request Info" > "Get ePrice / Get Price" > "Contact". Trade-in, financing, chat, text-us and buy-online buttons are excluded, and ties go to the button highest on the page, so it isn't one from the "similar vehicles" carousel. After a click the tool polls up to 8 s for a form to appear, in the page or in any visible iframe. Order of attempts: buttons that open a form in place, then a lead form already on the page, then buttons that navigate to a form page.

**Which form is the lead form?** Every `<form>` is a candidate, plus the smallest container around each visible e-mail box. That covers `<div>`-only forms and DealerOn-style pages where one ASP.NET `<form>` wraps the whole page. Each candidate gets points for e-mail, name, phone, comments, a submit button, being in a dialog and having just appeared after the click. It loses points for being a newsletter, trade-in, credit, login, search or chat-widget form, or for having no name field. Chat-widget iframes are skipped.

**Filling.** Each field is classified from its label, placeholder, name, id, aria-label and autocomplete (`first_name`, `last_name`, `full_name`, `email`, `phone`, `zip`, `comments`, `contact_method`, `consent`, ...). Then:
- Hidden fields and honeypots are never touched.
- Pre-filled values are kept.
- Consent checkboxes are ticked; marketing opt-ins are not.
- Required selects get a sensible option ("Email" for contact method).
- Unknown required boxes get "Test".
- Fields asking for SSN, date of birth, income and the like rule the whole form out.

Values are typed with Playwright `fill()` and read back. If a masked input (phone) mangles the value, the tool clears it and types character by character.

**Submit and confirmation.** Before clicking, the tool records any confirmation-like sentences already on the page (e.g. "Thank you for visiting"), so they cannot cause a false positive. After clicking, for up to 25 s, it treats the submission as **confirmed** only when one of these happens:
- a *new* thank-you/success message appears in the page or in the form's iframe;
- the page or form iframe moves to a thank-you/confirmation URL;
- the site shows a JavaScript `alert()` with a thank-you message.

If validation errors appear, or a multi-step form reveals step 2, it fills the newly visible or invalid fields and submits again (max 3 rounds). It never resubmits a form that was simply reset after success. POST responses are logged as extra evidence but do not count as confirmation on their own.

**What it deliberately does not do:** solve or bypass CAPTCHAs, disguise itself as a non-automated browser, or accept cookie tracking. A visible "I'm not a robot" box or challenge is reported as `blocked`.

---

## Why no LLM

The pages differ in markup but not in vocabulary. Every dealer platform says "New Inventory", "Confirm Availability", "First Name" and "Thank you". Keyword scoring is fast (a site takes ~10–40 s), free, deterministic, and explainable: `-v` prints why each link, button and field was chosen. When a site fails, the fix is a regex or a point value in `keywords.py`, covered by a unit test.

---

## Testing

### Automated tests: `pytest` (21 tests)

```bash
pip install pytest
python -m pytest -q
```

- **`tests/test_keywords.py`**: unit tests for every heuristic. They use URL and label patterns taken from real dealer platforms: DealerOn VIN URLs, Dealer.com `/new/Make/...htm`, Dealer Inspire `/inventory/new-...`, Gravity Forms "First"/"Last" labels, ASP.NET field names like `ctl00$Lead$txtEmail`.
- **`tests/test_end_to_end.py`**: runs the real tool, headless, against eight **local mock dealership sites** (`tests/sites/`, served by `tests/fixture_server.py`). The server **records every POST**, so the tests assert that *exactly one* lead with the right name, e-mail and phone arrived, not just what the tool printed.

| Mock site | Reproduces | Expected |
|---|---|---|
| `alpha` | DealerOn-style: whole page in one ASP.NET `<form>`, nav dropdowns made of `<button>`s, misleading links, cookie banner over the page, JS-rendered listing, modal whose content swaps after opening, `fetch()` submit, trade-in modal and chat box as traps | confirmed (thank-you text) |
| `bravo` | Dealer Inspire-style: promo pop-up, lazy-loaded listing (needs scrolling), used-car link first, lead form inside an **iframe** with split First/Last name, phone mask, invisible custom consent checkbox, off-screen **honeypot**, full-page POST | confirmed (iframe moved to thanks page); honeypot left empty |
| `charlie` | Dealer.com-style: inventory link exists only after **hovering** the menu, listing inside **shadow DOM**, VDP with trade-in / test-drive traps and a newsletter form, **two-step** ePrice form | confirmed (redirect to /thank-you) |
| `delta` | Form protected by a visible reCAPTCHA box | `blocked`, nothing submitted |
| `echo` | No inventory link on the homepage (path fallback), `<div>`-only form, unmarked required field that errors on first submit, `alert()` confirmation | confirmed after a retry |
| `foxtrot` | "Thank you for visiting" already on the page, and a form that never confirms | **not** confirmed (no false positive) |
| `golf` | Team Velocity-style: `/inventory/new` shows only model tiles, inquiry opened by a plain `<div>` ("Send us a message") with a JS handler, floating labels, a honeypot that looks like an e-mail box, `?type=lease` on vehicle links | confirmed; honeypot left empty |
| `hotel` | Dealer eProcess-style `?tp=new` inventory link, then a Cloudflare-style "Verifying you are human" page that never clears | `blocked` at the vehicle step, nothing submitted |

Also tested: `--dry-run` sends nothing.

You can click around the mock sites yourself: `python tests/fixture_server.py`.

### Live dealership sites

Dry run (`--dry-run`: everything up to, but not including, clicking submit) on 10 real dealer homepages
across several site builders (including DealerOn, Team Velocity and Dealer eProcess), visible browser, Windows:

| # | Dealership | Result |
|---|---|---|
| 1 | andymohr.com | filled inquiry form (2024 GMC Hummer EV SUV 3X) |
| 2 | wyler.com | filled inquiry form (2025 Nissan Versa) |
| 3 | cmascolonialcadillac.com | filled inquiry form (2026 Cadillac CT5); refused headless mode with HTTP 403, worked in a visible window |
| 4 | jallentoyota.com | **failed**: no inquiry form found on its vehicle pages |
| 5 | toyotaofgreensboro.com | filled inquiry form (2027 Toyota Camry LE) |
| 6 | communitycars.com | filled inquiry form (2026 Nissan Rogue SV); inventory page shows model tiles, tool drilled down |
| 7 | lexusoffreehold.com | **blocked**: Cloudflare "Just a moment..." check on vehicle pages did not clear |
| 8 | galpinhonda.com | filled inquiry form (2027 Honda Civic Sedan LX) |
| 9 | folsomlakehonda.com | **blocked**: Cloudflare "Just a moment..." check did not clear |
| 10 | hendrickcars.com | filled inquiry form (2026 GMC Sierra 1500 SLT) |

**7/10 reached a filled inquiry form.** The 2 blocked sites are reported as `blocked` rather than worked around.
J. Allen Toyota is a known gap: Community Cars, built on the same platform, works, so the difference is
specific to that site's vehicle pages and still needs investigating.

<!-- Live submissions: run e.g. `python -m dealer_inquiry https://www.andymohr.com https://www.communitycars.com`
     and add the confirmed count here, or delete this comment if you only ran dry runs. -->

The heuristics were calibrated by inspecting live dealer sites built on DealerOn, Team Velocity and Dealer eProcess, and on custom-built group sites. Each failure in a dry run was traced to its cause and became a rule change plus a mock site in `tests/sites/`. That covered the inventory links, VDP URL shapes, CTA labels and modal forms. Screenshots in `results/` show each step for review.

---

## Known limitations

- **Bot protection.** Some dealer sites sit behind Akamai or Cloudflare bot managers that return "Access Denied" to automated browsers. Headless mode is refused most often, which is why the default is a visible window. Others show a "Verifying you are human" page, sometimes only on the vehicle pages; the tool waits up to 20 s for it to clear by itself and otherwise reports `blocked` at that step. A site that still refuses is reported as `blocked`. The tool does not spoof its identity or try to evade detection.
- **CAPTCHAs** (visible reCAPTCHA / hCaptcha / Turnstile challenges) are reported, not solved. Invisible reCAPTCHA v3 is fine for the browser, but the site's server may silently reject the lead. That shows up as `submitted_unconfirmed`.
- **Confirmation wording.** If a site confirms with an unusual phrase that is not in `CONFIRM_RE`, the result is `submitted_unconfirmed` even though the lead went through. The screenshot and logged POST responses help to check. Conversely, a chat widget that happens to post "Thanks…" right after submit could be read as a confirmation. The evidence string shows which text matched.
- **Unusual flows.** Forms that open only after a multi-page "digital retailing" flow, forms that need date/time pickers built from custom widgets, or forms inside closed shadow roots may not be completed.
- **Inventory heuristics** assume the site distinguishes new from used in its URLs or link text, as virtually all US dealer platforms do. Sites that list only a mixed inventory may end up on a used vehicle's page only if it isn't labelled as used.
- **English-language sites** only.
- **Real leads.** A live run sends a real (clearly labelled) test inquiry to the dealership. Use `--dry-run` while experimenting.
- Runs sites one at a time (about 10–40 s each).
