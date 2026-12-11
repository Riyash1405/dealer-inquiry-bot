"""JavaScript run inside the page (and inside iframes) to collect facts.

These scripts never decide anything. They list links, buttons and form fields
with their text, labels and visibility, and tag each element with a
``data-dlq="<n>"`` attribute so Python can act on it later with a normal
Playwright locator (``[data-dlq="12"]``). Playwright's CSS engine pierces open
shadow roots, so the locator also works for elements inside web components.
"""

HELPERS = r"""
const __dlqState = window.__dlqState || (window.__dlqState = { n: 0 });
const mark = (el) => {
  let id = el.getAttribute('data-dlq');
  if (!id) { id = String(++__dlqState.n); el.setAttribute('data-dlq', id); }
  return id;
};
// querySelectorAll that also walks into open shadow roots.
const deepAll = (root, selector) => {
  const out = [], seen = new Set();
  const walk = (node) => {
    let list = [];
    try { list = node.querySelectorAll(selector); } catch (e) { return; }
    for (const el of list) if (!seen.has(el)) { seen.add(el); out.push(el); }
    let all = [];
    try { all = node.querySelectorAll('*'); } catch (e) { return; }
    for (const el of all) if (el.shadowRoot) walk(el.shadowRoot);
  };
  walk(root);
  return out;
};
const clean = (s) => (s || '').replace(/\s+/g, ' ').trim();
const isVisible = (el) => {
  if (!el || !el.isConnected) return false;
  try {
    if (el.checkVisibility && !el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true })) return false;
  } catch (e) {}
  const cs = getComputedStyle(el);
  if (cs.display === 'none' || cs.visibility === 'hidden' || cs.visibility === 'collapse') return false;
  const r = el.getBoundingClientRect();
  if (r.width < 3 || r.height < 3) return false;
  const docW = Math.max(document.documentElement.scrollWidth, window.innerWidth);
  if (r.right < 0 || r.left > docW + 20) return false;           // parked off-screen (honeypots)
  if (r.bottom + window.scrollY < 0) return false;
  if (cs.position === 'absolute' && /rect\(0(px)?,? 0(px)?,? 0(px)?,? 0(px)?\)/.test(cs.clip)) return false;
  return true;
};
const inDialog = (el) => {
  let node = el;
  for (let i = 0; node && i < 40; i++) {
    if (node.nodeType === 1) {
      const role = node.getAttribute('role') || '';
      const cls = (node.getAttribute('class') || '').toLowerCase();
      if (node.tagName === 'DIALOG' || role === 'dialog' || role === 'alertdialog' ||
          node.getAttribute('aria-modal') === 'true' || /\bmodal\b|lightbox|popup|overlay|drawer|flyout/.test(cls)) return true;
    }
    node = node.parentElement || (node.getRootNode && node.getRootNode().host) || null;
  }
  return false;
};
const inFixedLayer = (el) => {
  let node = el;
  for (let i = 0; node && node.nodeType === 1 && i < 30; i++) {
    const pos = getComputedStyle(node).position;
    if (pos === 'fixed' || pos === 'sticky') return true;
    node = node.parentElement || (node.getRootNode && node.getRootNode().host) || null;
  }
  return false;
};
const labelText = (el) => {
  const parts = [];
  try { if (el.labels) for (const l of el.labels) parts.push(l.innerText || l.textContent); } catch (e) {}
  const lb = el.getAttribute('aria-labelledby');
  if (lb) {
    const root = el.getRootNode();
    for (const id of lb.split(/\s+/)) {
      const n = (root.getElementById && root.getElementById(id)) || document.getElementById(id);
      if (n) parts.push(n.innerText || n.textContent);
    }
  }
  const wrap = el.closest && el.closest('label');
  if (wrap) parts.push(wrap.innerText || wrap.textContent);
  if (!parts.length && !el.getAttribute('placeholder') && !el.getAttribute('aria-label')) {
    // Fallback for <div>-based forms without <label>: short text just before the
    // control. Headings are skipped (they name the form, not the field).
    const usable = (n) => n && !/^H[1-6]$/.test(n.tagName) && clean(n.innerText).length > 0 && clean(n.innerText).length < 80;
    const prev = el.previousElementSibling;
    if (usable(prev)) parts.push(prev.innerText);
    else if (el.parentElement && usable(el.parentElement.previousElementSibling)) parts.push(el.parentElement.previousElementSibling.innerText);
  }
  return clean(parts.join(' ')).slice(0, 200);
};
const textOf = (el) => {
  let t = el.tagName === 'INPUT' ? (el.value || '') : (el.innerText || '');
  t = clean(t);
  if (!t) {
    const img = el.querySelector && el.querySelector('img[alt]');
    if (img) t = clean(img.alt);
  }
  return t;
};
"""

# All <a href> elements: candidates for "new inventory" and "vehicle detail" links.
COLLECT_LINKS = "() => {" + HELPERS + r"""
  const out = [];
  deepAll(document, 'a[href]').forEach((a, i) => {
    const href = a.href;
    if (typeof href !== 'string' || !href) return;
    out.push({
      i, href,
      text: textOf(a).slice(0, 160),
      aria: clean(a.getAttribute('aria-label') || a.getAttribute('title') || '').slice(0, 160),
      visible: isVisible(a),
      mid: mark(a),
    });
  });
  return out;
}"""

# Visible clickable things: candidates for the "Check availability" button and
# for closing cookie banners / promo pop-ups.
COLLECT_CLICKABLES = "() => {" + HELPERS + r"""
  const sel = 'button, a, [role="button"], input[type="button"], input[type="submit"], ' +
              '[class*="btn"], [class*="button"], [class*="cta"], [onclick]';
  const out = [];
  const candidates = deepAll(document, sel);
  const known = new Set(candidates);
  // Many sites (Vue/React) make plain <div>s clickable with a JS handler and only
  // a pointer cursor to show it, e.g. Team Velocity's "Send us a message". The
  // cursor style is inherited, so keep only the outermost element that has it.
  for (const el of deepAll(document, 'div, span, li, p, label, em, strong, h3, h4, h5, h6')) {
    const tc = (el.textContent || '').trim();
    if (tc.length < 2 || tc.length > 60 || known.has(el)) continue;
    let cs; try { cs = getComputedStyle(el); } catch (e) { continue; }
    if (cs.cursor !== 'pointer') continue;
    const parent = el.parentElement;
    if (parent && getComputedStyle(parent).cursor === 'pointer') continue;
    candidates.push(el);
  }
  for (const el of candidates) {
    if (!isVisible(el)) continue;
    const text = textOf(el);
    const aria = clean(el.getAttribute('aria-label') || el.getAttribute('title') || '');
    if (!text && !aria) continue;
    if (text.length > 80) continue;
    const r = el.getBoundingClientRect();
    out.push({
      mid: mark(el),
      tag: el.tagName.toLowerCase(),
      role: el.getAttribute('role') || '',
      type: (el.getAttribute('type') || '').toLowerCase(),
      text, aria: aria.slice(0, 120),
      href: el.tagName === 'A' ? (el.getAttribute('href') || '') : '',
      target: el.getAttribute('target') || '',
      in_dialog: inDialog(el),
      fixed: inFixedLayer(el),
      y: Math.round(r.top + window.scrollY),
    });
  }
  return out;
}"""

# Every <form>, plus the smallest container around each visible e-mail box
# (many dealer sites build forms from <div>s, or wrap the whole page in one
# ASP.NET <form>). Each container lists its fields and buttons.
SCAN_FORMS = "() => {" + HELPERS + r"""
  const FIELD_SEL = 'input, select, textarea';
  const BTN_SEL = 'button, input[type="submit"], input[type="button"], input[type="image"], [role="button"], ' +
                  'a[class*="btn"], a[class*="button"], a[class*="submit"], div[class*="submit"], span[class*="submit"]';
  const SKIP_TYPES = ['hidden', 'submit', 'button', 'image', 'reset', 'file'];
  const typeOf = (el) => (el.tagName === 'SELECT' ? 'select' : el.tagName === 'TEXTAREA' ? 'textarea'
                         : (el.getAttribute('type') || 'text').toLowerCase());
  const fieldVisible = (el, type) => {
    if (isVisible(el)) return true;
    if (type === 'checkbox' || type === 'radio') {   // custom-styled boxes hide the real input
      try { if (el.labels && [...el.labels].some(isVisible)) return true; } catch (e) {}
      return isVisible(el.parentElement);
    }
    if (type === 'select') {                           // select2 / chosen style widgets
      const sib = el.nextElementSibling;
      return !!(sib && isVisible(sib) && /select|chosen|choices|dropdown/i.test(sib.getAttribute('class') || ''));
    }
    return false;
  };
  const visibleInputs = (node) => [...node.querySelectorAll(FIELD_SEL)]
      .filter(e => !SKIP_TYPES.includes(typeOf(e)) && fieldVisible(e, typeOf(e)));
  const visibleButtons = (node) => [...node.querySelectorAll(BTN_SEL)].filter(isVisible);

  const containers = [];
  const add = (c) => { if (c && !containers.includes(c)) containers.push(c); };
  for (const f of deepAll(document, 'form')) add(f);
  const seeds = deepAll(document, 'input[type="email"], input[name*="mail" i], input[id*="mail" i], ' +
                                  'input[placeholder*="mail" i], input[autocomplete="email"]');
  for (const inp of seeds) {
    if (!isVisible(inp)) continue;
    let node = inp.parentElement, depth = 0;
    while (node && depth < 12) {
      if (visibleInputs(node).length >= 2 && visibleButtons(node).length >= 1) { add(node); break; }
      if (node.tagName === 'FORM' || node.tagName === 'BODY') break;
      node = node.parentElement || (node.getRootNode && node.getRootNode().host) || null;
      depth++;
    }
  }

  const out = [];
  for (const c of containers) {
    let ctrls = deepAll(c, FIELD_SEL);
    if (c.tagName === 'FORM' && c.id) {
      try { document.querySelectorAll('[form="' + CSS.escape(c.id) + '"]').forEach(e => { if (!ctrls.includes(e)) ctrls.push(e); }); } catch (e) {}
    }
    const fields = [];
    let visibleCount = 0, hasPassword = false;
    for (const el of ctrls) {
      const type = typeOf(el);
      if (type === 'password') hasPassword = hasPassword || isVisible(el);
      if (SKIP_TYPES.includes(type)) continue;
      const vis = fieldVisible(el, type);
      if (vis) visibleCount++;
      const label = labelText(el);
      fields.push({
        mid: mark(el), tag: el.tagName.toLowerCase(), type,
        name: el.getAttribute('name') || '', id: el.id || '',
        placeholder: el.getAttribute('placeholder') || '',
        aria: el.getAttribute('aria-label') || '',
        autocomplete: el.getAttribute('autocomplete') || '',
        label,
        required: !!(el.required || el.getAttribute('aria-required') === 'true' || /\*/.test(label)),
        honeypot: !!(el.closest && el.closest('[class*="honeypot" i], [id*="honeypot" i], [aria-label*="honeypot" i], ' +
                                               '[class*="hp-field" i], [class*="hidden-field" i]')),
        visible: vis,
        value: (type === 'checkbox' || type === 'radio') ? (el.value || '') : (el.value || ''),
        checked: !!el.checked,
        disabled: !!(el.disabled || el.readOnly),
        invalid: (() => { try { return el.matches(':invalid') || el.getAttribute('aria-invalid') === 'true'; } catch (e) { return false; } })(),
        maxlength: el.maxLength > 0 ? el.maxLength : null,
        options: el.tagName === 'SELECT'
          ? [...el.options].slice(0, 100).map(o => ({ value: o.value, text: clean(o.text), disabled: o.disabled }))
          : null,
      });
    }
    if (!visibleCount) continue;
    const buttons = [];
    let bset = deepAll(c, BTN_SEL);
    if (c.tagName === 'FORM' && c.id) {
      try { document.querySelectorAll('[form="' + CSS.escape(c.id) + '"]').forEach(e => { if (!bset.includes(e)) bset.push(e); }); } catch (e) {}
    }
    for (const b of bset) {
      if (!isVisible(b)) continue;
      buttons.push({
        mid: mark(b), tag: b.tagName.toLowerCase(),
        type: (b.getAttribute('type') || '').toLowerCase(),
        text: textOf(b).slice(0, 80),
        aria: clean(b.getAttribute('aria-label') || b.getAttribute('title') || '').slice(0, 80),
        in_form: !!b.closest('form'),
      });
    }
    out.push({
      cmid: mark(c), tag: c.tagName.toLowerCase(),
      in_dialog: inDialog(c),
      text: clean(c.innerText).slice(0, 800),
      has_password: hasPassword,
      fields, buttons,
    });
  }
  return out;
}"""

# Visible text of the document, including text inside open shadow roots.
VISIBLE_TEXT = "() => {" + HELPERS + r"""
  let text = document.body ? (document.body.innerText || '') : '';
  for (const host of deepAll(document, '*')) {
    if (host.shadowRoot) {
      for (const child of host.shadowRoot.children) {
        if (child.innerText && isVisible(child)) text += '\n' + child.innerText;
      }
    }
  }
  return text;
}"""

# Is a tagged element still present and visible? (Used to notice that a form
# disappeared after submit, which usually means it was replaced by a thank-you.)
IS_MARK_VISIBLE = "(mid) => {" + HELPERS + r"""
  const el = deepAll(document, '[data-dlq="' + mid + '"]')[0];
  return !!el && isVisible(el);
}"""

# Validation messages near the form after a failed submit.
FORM_ERRORS = "(mid) => {" + HELPERS + r"""
  const c = deepAll(document, '[data-dlq="' + mid + '"]')[0];
  if (!c) return { gone: true, messages: [], invalid: [] };
  const msgs = [];
  for (const el of deepAll(c, '[class*="error" i], [class*="invalid" i], [class*="validation" i], [role="alert"], .help-block, .field-error')) {
    if (isVisible(el)) { const t = clean(el.innerText); if (t && t.length < 200) msgs.push(t); }
  }
  const invalid = [];
  for (const el of deepAll(c, 'input, select, textarea')) {
    try {
      if ((el.matches(':invalid') || el.getAttribute('aria-invalid') === 'true') && el.type !== 'hidden') invalid.push(mark(el));
    } catch (e) {}
  }
  return { gone: false, messages: [...new Set(msgs)].slice(0, 10), invalid };
}"""

# A short title for the vehicle on its detail page: the highest heading that
# contains a model year (some platforms use <h2> for it), else the <h1>.
# Returns '' if nothing fits; the caller then uses the listing link text.
VEHICLE_TITLE = "() => {" + HELPERS + r"""
  const yr = /\b(19[89]\d|20[0-3]\d)\b/;
  const heads = deepAll(document, 'h1, h2, h3').filter(isVisible).map(h => ({
    t: clean(h.innerText), h1: h.tagName === 'H1' ? 1 : 0,
    y: h.getBoundingClientRect().top + window.scrollY }));
  const withYear = heads.filter(c => c.t.length < 120 && yr.test(c.t));
  withYear.sort((a, b) => (b.h1 - a.h1) || (a.y - b.y));
  if (withYear.length) return withYear[0].t;
  const h1 = heads.find(c => c.h1 && c.t.length < 120);
  return h1 ? h1.t : '';
}"""

# Submit a form programmatically (fallback when no clickable submit button).
REQUEST_SUBMIT = "(mid) => {" + HELPERS + r"""
  const c = deepAll(document, '[data-dlq="' + mid + '"]')[0];
  if (!c) return false;
  // Never c.closest('form'): that could be a page-wide wrapper form.
  const form = c.tagName === 'FORM' ? c : c.querySelector('form');
  if (!form) return false;
  if (form.requestSubmit) form.requestSubmit(); else form.submit();
  return true;
}"""
