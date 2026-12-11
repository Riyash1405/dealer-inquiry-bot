"""Heuristics: keyword lists, regular expressions and scoring functions.

The browser-side scripts (page_scripts.py) only *collect facts* about a page:
links, buttons and form fields. Every decision, such as "is this the
new-inventory link?", "is this a vehicle detail link?" or "is this the
first-name box?", is made here in plain Python. That keeps the decisions in one
place and lets them be unit-tested without a browser (tests/test_keywords.py).

Scores are additive points. A positive pattern adds points, a negative pattern
subtracts enough to rule the candidate out. Thresholds sit next to the scoring
functions.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional
from urllib.parse import urlparse

# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------


def normalize(text: str) -> str:
    """Lower-case, split camelCase and turn separators into spaces.

    "contact.firstName" -> "contact first name", "input_1_3" -> "input 1 3".
    """
    if not text:
        return ""
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    text = re.sub(r"[_\-.\[\]:/|*()]+", " ", text)
    return re.sub(r"\s+", " ", text).strip().lower()


def site_key(host: str) -> str:
    """Registrable part of a host name: www.foo-toyota.com -> foo-toyota.com."""
    host = (host or "").lower().split(":")[0].strip(".")
    if not host or re.fullmatch(r"[\d.]+", host) or host == "localhost":
        return host
    if host.startswith("www."):
        host = host[4:]
    parts = host.split(".")
    if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in {"co", "com", "net", "org"}:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def same_site(url: str, base: str) -> bool:
    """True when url is an http(s) URL on the same dealership site as base."""
    try:
        a, b = urlparse(url), urlparse(base)
    except ValueError:
        return False
    if a.scheme not in ("http", "https"):
        return False
    if (a.hostname or "") == (b.hostname or "") and (a.port or 0) != (b.port or 0):
        return False  # different local test servers
    return site_key(a.hostname or "") == site_key(b.hostname or "")


def strip_fragment(url: str) -> str:
    return url.split("#", 1)[0]


VIN_RE = re.compile(r"(?<![A-Za-z0-9])([A-HJ-NPR-Z0-9]{17})(?![A-Za-z0-9])", re.I)
YEAR_RE = re.compile(r"(?<!\d)(19[89]\d|20[0-3]\d)(?!\d)")


def find_vin(text: str) -> Optional[str]:
    """Return the first plausible 17-character VIN in text (letters + digits)."""
    for m in VIN_RE.finditer(text or ""):
        v = m.group(1)
        digits = sum(c.isdigit() for c in v)
        if 4 <= digits <= 15:
            return v.upper()
    return None


# ---------------------------------------------------------------------------
# Step 2: the "new inventory" link on the homepage
# ---------------------------------------------------------------------------

INVENTORY_HREF_PATTERNS = [
    (re.compile(r"searchnew\.aspx", re.I), 12),                                   # DealerOn
    (re.compile(r"/new-inventory(/|\.htm|$|\?)", re.I), 12),                      # Dealer.com & many
    (re.compile(r"/(new-vehicles|new-cars|new-trucks|new-suvs)(/|\.htm|$|\?)", re.I), 10),
    (re.compile(r"/(cars|vehicles|inventory|search|shop|showroom-inventory)/new(/|\.htm|$|\?)", re.I), 10),
    (re.compile(r"/(search|inventory|cars|vehicles|shop)/new-[a-z]", re.I), 10),      # Dealer eProcess: /search/new-honda/
    (re.compile(r"[?&](search|condition|type|status|stocktype|stock_type|vehicle_?type|saletype|inventory_?type|"
                r"listing_?type|new_?used|nu)=new\b", re.I), 9),
    (re.compile(r"[?&][a-z_]{1,20}=new(&|/|$)", re.I), 8),                              # any ?xx=new, e.g. ?tp=new
    (re.compile(r"/new(/|$|\?)", re.I), 5),
    (re.compile(r"(^|[^a-z])new([^a-z]|$)", re.I), 2),
]

INVENTORY_TEXT_PATTERNS = [
    (re.compile(r"^(view |shop |search |browse |see )?(all |our )?new (inventory|vehicles|cars|cars (&|and) trucks|"
                r"vehicle inventory|car inventory)$", re.I), 10),
    (re.compile(r"\bnew (inventory|vehicles|cars|cars & trucks)\b", re.I), 7),
    (re.compile(r"\b(shop|search|browse|view) (all )?new\b", re.I), 7),
    (re.compile(r"^[\d,]+\+? new\b", re.I), 7),        # "2957 New Cars"
    (re.compile(r"^new$", re.I), 4),
    (re.compile(r"\bnew\b", re.I), 2),
]

INVENTORY_NEGATIVE = re.compile(
    r"used|pre-?owned|certified|\bcpo\b|special|offer|incentive|rebate|lease|financ|credit|service|parts|"
    r"collision|body-?shop|research|showroom(?!-inventory)|model-?info|compare|trade|sell|value-?your|review|"
    r"blog|career|about|contact|privacy|schedule|appointment|coupon|accessor|warranty|tires|fleet|rental|"
    r"direction|hours|staff|login|sign-?in|account|saved|favorite|build|configur|calculator|payment|apply|"
    r"quote|alert|newsletter|news\b|sitemap|wholesale|auction|subscribe|order|reserve|express|video|tel:|mailto:",
    re.I,
)


def score_inventory_link(href: str, text: str, homepage: str) -> int:
    """Points for one <a> on the homepage being the new-vehicle inventory link."""
    if not href or not same_site(href, homepage):
        return -100
    if strip_fragment(href).rstrip("/") == strip_fragment(homepage).rstrip("/"):
        return -100
    parsed = urlparse(href)
    path_q = (parsed.path or "") + ("?" + parsed.query if parsed.query else "")
    t = normalize(text)[:80]
    if looks_like_vdp(href):
        return -50                      # a single vehicle, not the listing page
    if INVENTORY_NEGATIVE.search(path_q) or INVENTORY_NEGATIVE.search(t):
        return -40
    score = 0
    for rx, pts in INVENTORY_HREF_PATTERNS:
        if rx.search(path_q):
            score += pts
            break
    for rx, pts in INVENTORY_TEXT_PATTERNS:
        if rx.search(t):
            score += pts
            break
    if parsed.query and re.search(r"(make|model|trim|body|year|price|fuel)", parsed.query, re.I):
        score -= 2                      # a filtered listing still works, but prefer the full one
    return score


INVENTORY_THRESHOLD = 7


def rank_inventory_links(links: List[Dict], homepage: str) -> List[Dict]:
    """Score every collected link, merge duplicates and return the best first."""
    best: Dict[str, Dict] = {}
    for link in links:
        href = strip_fragment(link.get("href") or "")
        text = link.get("text") or link.get("aria") or ""
        s = score_inventory_link(href, text, homepage)
        if s < INVENTORY_THRESHOLD - 3:
            continue
        cur = best.get(href)
        if cur is None:
            best[href] = {"href": href, "text": text, "score": s, "count": 1,
                          "visible": bool(link.get("visible")), "order": link.get("i", 0)}
        else:
            cur["count"] += 1
            cur["visible"] = cur["visible"] or bool(link.get("visible"))
            if s > cur["score"]:
                cur["score"], cur["text"] = s, text
    ranked = []
    for c in best.values():
        c["total"] = c["score"] + min(c["count"] - 1, 3) + (1 if c["visible"] else 0)
        if c["total"] >= INVENTORY_THRESHOLD:
            ranked.append(c)
    ranked.sort(key=lambda c: (-c["total"], c["order"]))
    return ranked


# ---------------------------------------------------------------------------
# Step 3: a vehicle detail page (VDP) link on the inventory page
# ---------------------------------------------------------------------------

VDP_SHAPES = [
    re.compile(r"/new/[^/?#]+/(19|20)\d{2}-[^/?#]+\.htm", re.I),          # Dealer.com
    re.compile(r"/new-[A-Za-z0-9+%_.]+(-[A-Za-z0-9+%_.]+)*-(19|20)\d{2}-", re.I),  # DealerOn
    re.compile(r"/inventory/new-(19|20)\d{2}-", re.I),                     # Dealer Inspire, DealerSocket
    re.compile(r"/auto/new-(19|20)\d{2}-", re.I),                          # Dealer eProcess
    re.compile(r"/viewdetails/new/", re.I),                                # Sincro, Team Velocity
    re.compile(r"/(vehicle-details|vehicledetails|vehicle-detail|vehicle-info|vdp)(/|-|\.)", re.I),
    re.compile(r"/(inventory|vehicle|vehicles|detail|details)/[^?#]*(19|20)\d{2}", re.I),
]

VDP_NEGATIVE = re.compile(r"used|pre-?owned|certified|\bcpo\b", re.I)
VDP_JUNK = re.compile(
    r"window-?sticker|sticker|monroney|carfax|autocheck|compare|print|\.pdf|\.jpe?g|\.png|share|payment|"
    r"calculator|credit|financ|trade|apply|build|research|special|review|video|gallery|brochure|lease|incentive|"
    r"schedule|test-?drive|mailto:|tel:|javascript:|login|favorite|saved",
    re.I,
)
SRP_LIKE = re.compile(r"searchnew|search-?results|new-inventory|new-vehicles/?$|[?&](page|sort|pn|start)=", re.I)


def looks_like_vdp(href: str) -> bool:
    if not href:
        return False
    path = urlparse(href).path or ""
    if VDP_JUNK.search(path):
        return False
    if find_vin(path):
        return True
    return any(rx.search(path) for rx in VDP_SHAPES[:5])


def score_vdp_link(href: str, text: str, inventory_url: str) -> int:
    """Points for one <a> on the listing page being a link to a NEW vehicle's detail page."""
    if not href or not same_site(href, inventory_url):
        return -100
    parsed = urlparse(href)
    path_q = (parsed.path or "") + ("?" + parsed.query if parsed.query else "")
    t = normalize(text)
    if strip_fragment(href).rstrip("/") == strip_fragment(inventory_url).rstrip("/"):
        return -100
    if VDP_NEGATIVE.search(path_q) or re.search(r"\b(used|pre owned|certified)\b", t):
        return -50
    # Junk words only count in the path: query strings carry tracking such as
    # ?type=lease on perfectly good vehicle links (Team Velocity sites).
    if VDP_JUNK.search(parsed.path or ""):
        return -40
    score = 0
    vin = find_vin(path_q)
    if vin:
        score += 6
    if any(rx.search(path_q) for rx in VDP_SHAPES):
        score += 5
    if YEAR_RE.search(path_q):
        score += 2
    if re.search(r"(^|[^a-z])new([^a-z]|$)", path_q, re.I):
        score += 2
    if YEAR_RE.search(t) and len(t.split()) >= 2:
        score += 2
    if SRP_LIKE.search(path_q) and not vin:
        score -= 8
    return score


VDP_THRESHOLD = 7


def rank_vdp_links(links: List[Dict], inventory_url: str) -> List[Dict]:
    best: Dict[str, Dict] = {}
    for link in links:
        href = strip_fragment(link.get("href") or "")
        text = link.get("text") or link.get("aria") or ""
        s = score_vdp_link(href, text, inventory_url)
        if s < VDP_THRESHOLD:
            continue
        cur = best.get(href)
        if cur is None:
            best[href] = {"href": href, "text": text, "score": s, "count": 1,
                          "visible": bool(link.get("visible")), "order": link.get("i", 0)}
        else:
            cur["count"] += 1
            cur["visible"] = cur["visible"] or bool(link.get("visible"))
            if len(text) > len(cur["text"]) and YEAR_RE.search(text):
                cur["text"] = text
    ranked = list(best.values())
    for c in ranked:
        c["total"] = c["score"] + min(c["count"] - 1, 2) + (2 if c["visible"] else 0)
    # Highest score first; among equals keep page order (the first listing card).
    ranked.sort(key=lambda c: (-c["total"], c["order"]))
    return ranked


# ---------------------------------------------------------------------------
# Step 4a: the button on the VDP that opens the inquiry form
# ---------------------------------------------------------------------------

CTA_PATTERNS = [
    (re.compile(r"confirm availability|check availability|availability|is (it|this)( vehicle)?( still)? available", re.I), 10),
    (re.compile(r"request (more )?info|more info|get (more )?info|request information|ask (a question|about)|"
                r"\binquire\b|\benquire\b|i'?m interested|interested in this", re.I), 9),
    (re.compile(r"\be ?-?price|get (today'?s |your |our |best |internet |sale |instant |special |a )?price|unlock (the )?price|"
                r"request (a )?price|price quote|get (a )?quote|out[- ]the[- ]door|best price|sale price|"
                r"lock (in )?(this |your )?price|reveal price|price details|value price", re.I), 8),
    (re.compile(r"contact (us|dealer|dealership|seller|store)|email (us|dealer)|send (a |us a )?message|"
                r"message (us|dealer)|get in touch|\bcontact\b", re.I), 7),
    (re.compile(r"(schedule|book|request) (a )?test ?drive|\btest ?drive\b", re.I), 3),
]

CTA_NEGATIVE = re.compile(
    r"trade|apply|financ|credit|pre-?approv|pre-?qualif|buy (it )?(now|online)|start (my |your |the )?(purchase|deal|buying)|"
    r"reserve|deposit|build (your|my) deal|payment|lease|chat|\bcall\b|\btext\b|sms|direction|sticker|carfax|"
    r"history report|share|\bsave\b|compare|print|photo|video|gallery|calculator|\bclose\b|search|filter|sort|"
    r"log ?in|sign ?in|subscribe|newsletter|alert|notify|espa[nñ]ol|spanish|similar|view details|see details|"
    r"more details|^details$",
    re.I,
)


def score_cta(item: Dict) -> int:
    """Points for a clickable on the VDP being the 'open inquiry form' button."""
    raw = (item.get("text") or "").strip()
    text = normalize(raw or item.get("aria") or "")
    if not text or len(text) > 60:
        return -100
    if CTA_NEGATIVE.search(text):
        return -50
    score = -100
    for rx, pts in CTA_PATTERNS:
        if rx.search(text):
            score = pts
            break
    if score < 0:
        return score
    href = (item.get("href") or "").strip()
    if item.get("tag") == "a" and href and not href.startswith(("#", "javascript")):
        score -= 2      # navigates away; a modal on the VDP is preferred
    if item.get("tag") in ("button",) or item.get("role") == "button":
        score += 1
    return score


CTA_THRESHOLD = 3


def rank_ctas(items: List[Dict]) -> List[Dict]:
    ranked, seen = [], set()
    for it in items:
        s = score_cta(it)
        if s < CTA_THRESHOLD:
            continue
        key = (normalize(it.get("text") or it.get("aria") or ""), it.get("href") or "")
        if key in seen:
            continue
        seen.add(key)
        ranked.append({**it, "score": s})
    # Best score first; among equals the one highest on the page (the main vehicle,
    # not the "similar vehicles" carousel further down).
    ranked.sort(key=lambda c: (-c["score"], c.get("y", 0)))
    return ranked


# ---------------------------------------------------------------------------
# Overlays: cookie banners, promo pop-ups. Prefer the privacy-preserving choice.
# ---------------------------------------------------------------------------

DISMISS_RE = re.compile(
    r"^(x|×|✕|✖|close|close (dialog|modal|window|banner|popup|pop up|this)|no,? thanks?|no thank you|dismiss|"
    r"maybe later|not now|skip|continue to (site|website)|reject( all)?( cookies)?|decline( all)?( cookies)?|"
    r"deny( all)?|deny targeting cookies|only (necessary|essential)( cookies)?|(necessary|essential) (cookies )?only|"
    r"reject non-essential|use necessary cookies only|i understand|got it|ok|okay)$",
    re.I,
)


def is_dismiss_button(item: Dict) -> bool:
    text = (item.get("text") or "").strip() or (item.get("aria") or "").strip()
    return bool(text) and bool(DISMISS_RE.match(text.lower()))


# ---------------------------------------------------------------------------
# Step 4b: form fields
# ---------------------------------------------------------------------------

HONEYPOT_RE = re.compile(r"honey|\bhp\b|leave (this )?(field )?(blank|empty)|do not (fill|complete)|\bbot\b|"
                         r"^url$|\bwebsite\b|fax", re.I)
TRADE_RE = re.compile(r"\btrade\b|trade in|appraisal|\bmileage\b|\bodometer\b|\bpayoff\b|\bvin\b|stock number", re.I)
SENSITIVE_RE = re.compile(r"ssn|social security|date of birth|\bdob\b|birth ?date|income|salary|employer|"
                          r"driver'?s? licen[cs]e|password|credit card|card number|routing|account number", re.I)
CONSENT_RE = re.compile(r"agree|consent|accept|acknowledg|terms|privacy|authoriz|permission|tcpa|i understand|"
                        r"by checking|certify", re.I)
MARKETING_RE = re.compile(r"newsletter|subscribe|special offers|promotion|marketing|offers|deals|updates|\bnews\b|"
                          r"sign me up|price alert", re.I)
CONTACT_METHOD_RE = re.compile(r"(contact|reach|respond|reply|communicat)\w*.{0,25}(method|pref|by|via|how)|"
                               r"prefer|best way|how (should|would|do|may|can) we", re.I)
NOT_A_PERSON_NAME = re.compile(r"(user|company|business|dealer|dealership|street|middle|nick|vehicle|model|make|"
                               r"trim|file|account)\s*name", re.I)

FIELD_RULES = [
    ("email", re.compile(r"e ?mail", re.I)),
    ("phone", re.compile(r"phone|mobile|\bcell\b|\btel\b|telephone", re.I)),
    ("first_name", re.compile(r"first ?name|\bfname\b|\bfirst\b|given name|forename", re.I)),
    ("last_name", re.compile(r"last ?name|\blname\b|\blast\b|surname|family name", re.I)),
    ("full_name", re.compile(r"\bname\b", re.I)),
    ("zip", re.compile(r"\bzip|postal|post ?code", re.I)),
    ("comments", re.compile(r"comment|message|question|inquir|enquir|\bnotes?\b|additional|how can we help|"
                            r"tell us|anything else", re.I)),
    ("city", re.compile(r"\bcity\b|\btown\b", re.I)),
    ("address", re.compile(r"address|street", re.I)),
    ("date", re.compile(r"\bdate\b|\bday\b", re.I)),
]


def field_descriptor(f: Dict) -> str:
    parts = [f.get("label"), f.get("placeholder"), f.get("aria"), f.get("name"), f.get("id"), f.get("autocomplete")]
    return normalize(" | ".join(p for p in parts if p))


def classify_field(f: Dict) -> str:
    """Return what a form control is for: email, phone, first_name, comments, consent..."""
    ftype = (f.get("type") or "text").lower()
    tag = (f.get("tag") or "input").lower()
    d = field_descriptor(f)
    ac = (f.get("autocomplete") or "").lower().strip()

    if f.get("honeypot"):
        return "honeypot"
    if SENSITIVE_RE.search(d):
        return "sensitive"
    if ftype == "checkbox":
        if MARKETING_RE.search(d) and not CONSENT_RE.search(d):
            return "marketing"
        return "consent" if CONSENT_RE.search(d) else "checkbox"
    if ftype == "radio":
        return "contact_method" if (CONTACT_METHOD_RE.search(d) or re.search(r"\bemail\b|\bphone\b|\btext\b", d)) else "radio"
    if tag == "select":
        if CONTACT_METHOD_RE.search(d):
            return "contact_method"
        if re.search(r"\bstate\b|province", d):
            return "state"
        return "select"
    if f.get("honeypot") or (HONEYPOT_RE.search(d) and ftype not in ("email", "tel")):
        return "honeypot"
    if ftype in ("password", "search", "file", "range", "color"):
        return "ignore"
    if ftype == "email" or ac == "email":
        return "email"
    if ftype == "tel" or ac.startswith("tel"):
        return "phone"
    if ac == "given-name":
        return "first_name"
    if ac == "family-name":
        return "last_name"
    if ac == "name":
        return "full_name"
    if ac == "postal-code":
        return "zip"
    if ftype == "date":
        return "date"
    if TRADE_RE.search(d):
        return "other"
    if tag == "textarea":
        return "email" if re.search(r"^e ?mail\b", d) else "comments"
    for kind, rx in FIELD_RULES:
        if rx.search(d):
            if kind == "full_name" and NOT_A_PERSON_NAME.search(d):
                return "other"
            if kind == "email" and CONTACT_METHOD_RE.search(d):
                continue
            return kind
    return "other"


# ---------------------------------------------------------------------------
# Picking the lead form among all forms on the page
# ---------------------------------------------------------------------------

NEWSLETTER_RE = re.compile(r"newsletter|subscribe|sign up for|join our (mailing|email)|stay (up to date|informed)", re.I)
BAD_FORM_RE = re.compile(r"trade[- ]?in value|value your trade|appraisal|credit application|pre-?approv|"
                         r"social security|date of birth|log ?in|sign ?in|password|search inventory", re.I)
VEHICLE_HINT_RE = re.compile(r"\b(19|20)\d{2}\b|\bvin\b|stock|availability|e-?price|this vehicle", re.I)


def score_form(form: Dict, *, is_new: bool = False) -> int:
    """Points for a scanned form container being the vehicle inquiry form."""
    fields = [f for f in form.get("fields", []) if f.get("visible") and not f.get("disabled")]
    kinds = [f.get("kind") or classify_field(f) for f in fields]
    text = form.get("text") or ""
    if not fields:
        return -100
    if any(k == "sensitive" for k in kinds) or form.get("has_password"):
        return -100
    score = 0
    if "email" in kinds:
        score += 6
    elif "phone" in kinds:
        score += 2
    else:
        score -= 10
    if ("first_name" in kinds and "last_name" in kinds) or "full_name" in kinds:
        score += 4
    elif "first_name" in kinds or "last_name" in kinds:
        score += 2
    else:
        score -= 6                      # every real lead form asks for a name
    if "phone" in kinds and "email" in kinds:
        score += 2
    if "comments" in kinds:
        score += 1
    buttons = form.get("buttons") or []
    if any(score_submit_button(b) > 0 for b in buttons):
        score += 3
    elif not buttons:
        score -= 3
    text_inputs = [k for k in kinds if k not in ("consent", "marketing", "checkbox", "radio", "contact_method")]
    if len(text_inputs) <= 1:
        score -= 6
    if len(fields) > 18:
        score -= 6
    # A whole-page wrapper (e.g. ASP.NET <form> around everything) also holds the
    # site search box and every button on the page; the inner lead form should win.
    if any((f.get("type") or "") == "search" or re.search(r"\bsearch\b", normalize(f.get("placeholder") or ""))
           for f in fields):
        score -= 4
    if len(buttons) > 6:
        score -= 3
    if form.get("tag") == "form" and len(fields) <= 12 and len(buttons) <= 4:
        score += 1                      # tie-break: a real, compact <form>

    if NEWSLETTER_RE.search(text) and len(text_inputs) <= 2:
        score -= 5
    if BAD_FORM_RE.search(text[:300]):
        score -= 8
    if re.search(r"\b(start|live) chat\b|\bchat (now|with)\b|type your message|text us", text[:400], re.I):
        score -= 6                      # chat widget asking for contact details
    if form.get("in_dialog"):
        score += 2
    if is_new:
        score += 4
    if VEHICLE_HINT_RE.search(text):
        score += 1
    return score


FORM_THRESHOLD = 10

SUBMIT_TEXT_RE = re.compile(r"submit|send|request|\bget\b|confirm|check|contact|continue|next|\bgo\b|done|finish|"
                            r"inquire|enquire|ask|reserve my|unlock|reveal|schedule|book|let'?s go|i'?m interested", re.I)
NOT_SUBMIT_RE = re.compile(r"close|cancel|back|reset|clear|previous|prev\b|no thanks|chat|\bcall\b|\btext\b|edit|"
                           r"remove|login|sign in|×|✕", re.I)


def score_submit_button(b: Dict) -> int:
    text = normalize((b.get("text") or "") + " " + (b.get("aria") or ""))
    btype = (b.get("type") or "").lower()
    if NOT_SUBMIT_RE.search(text):
        return -20
    score = 0
    if btype == "submit" or (b.get("tag") == "button" and btype in ("", "submit") and b.get("in_form")):
        score += 5
    if SUBMIT_TEXT_RE.search(text):
        score += 4
    if btype == "image":
        score += 2
    if not text and btype != "submit":
        score -= 3
    return score


# ---------------------------------------------------------------------------
# Step 4c: did the site confirm the submission?
# ---------------------------------------------------------------------------

CONFIRM_RE = re.compile(
    r"thank(s| you)\b|we('ve| have) received|received your|has been (sent|submitted|received)|"
    r"(was|were) (sent|submitted|received)( successfully)?|successfully (sent|submitted|received)|"
    r"submission (was )?(successful|received)|we('ll| will) (be in touch|contact you|get back|reach out|respond)|"
    r"(someone|a representative|our team|a member of our team)( will| is going to)? (contact|be in touch|reach out|get back)|"
    r"(request|message|inquiry|enquiry|information|lead) (has been|was|is) (sent|received|submitted)|"
    r"\bmessage sent\b|\brequest sent\b|\bsuccess!|get in touch with you",
    re.I,
)
CONFIRM_URL_RE = re.compile(r"thank|confirm(ation|ed)|success|submitted|received", re.I)

# Bot-check interstitials (Cloudflare "Just a moment...", Akamai, Imperva). Some
# clear by themselves after a few seconds in a normal browser; the tool waits,
# but never clicks a "verify you are human" box.
CHALLENGE_TITLE_RE = re.compile(r"just a moment|attention required|security check|access denied|"
                                r"pardon our interruption|are you a robot|request blocked", re.I)
CHALLENGE_TEXT_RE = re.compile(r"verify(ing)? you are (a )?human|checking (if the site connection is secure|your browser)|"
                               r"needs to review the security of your connection|enable javascript and cookies to continue|"
                               r"press (&|and) hold|ddos protection by", re.I)
ERROR_RE = re.compile(
    r"(is |are |field )?required\b|\binvalid\b|please (enter|provide|select|fill|complete|check|correct|choose|use)|"
    r"is not valid|must (be|contain|include)|not a valid|enter a valid|there (was|were) (a |an )?(error|problem)|"
    r"something went wrong|try again|error",
    re.I,
)


def confirmation_snippets(text: str) -> List[str]:
    """Sentences in text that look like a submission confirmation."""
    out = []
    for m in CONFIRM_RE.finditer(text or ""):
        start = max(0, (text.rfind("\n", 0, m.start()) + 1))
        end = text.find("\n", m.end())
        end = len(text) if end == -1 else end
        snippet = re.sub(r"\s+", " ", text[start:end]).strip()[:200]
        out.append(snippet)
    return out
