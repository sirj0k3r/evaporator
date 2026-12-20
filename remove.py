#!/usr/bin/env python3
"""
remove.py: removes Hidden games one by one through the Steam client's own UI.

Start Steam with -cef-enable-debugging, open View > Hidden Games and expand HIDDEN in the sidebar.

  python3 remove.py               poster method (main grid)
  python3 remove.py --sidebar     sidebar method (HIDDEN list on the left)
  add --dry   to stop at the confirmation dialog (it cancels it for you)
  add --once  to remove exactly one game

If Steam leaves Hidden Games, the script waits until you bring it back. It never navigates by itself.
"""
import re, sys, time
from datetime import datetime
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

ARGS = set(sys.argv[1:])
KNOWN = {"--dry", "--once", "--sidebar"}
if ARGS - KNOWN:
    sys.exit(f"Unknown option(s): {' '.join(sorted(ARGS - KNOWN))}\n{__doc__}")
DRY, ONCE, SIDEBAR = "--dry" in ARGS, "--once" in ARGS, "--sidebar" in ARGS

CDP = "http://localhost:8080"
TILE = '[role="gridcell"] [role="link"].Panel'          # main-grid poster
CELL = '.ReactVirtualized__List [role="gridcell"]'      # sidebar row
MAX_FAILS = 3          # consecutive failures before stopping
MAX_LOAD_WAITS = 5     # poster method: waits for unloaded tiles before moving on
PAUSE = 1.0            # seconds between removals
WAIT_POLL = 5          # seconds between checks while waiting for you
LOG = "removed.log"
SKIP_FILE = "skip.txt" # one entry per line: App IDs or game names never to touch

page = browser = None
stats = {"removed": 0, "fails": 0}

def sleep(seconds):
    """Waits while keeping Playwright responsive (time.sleep would block it)."""
    page.wait_for_timeout(seconds * 1000)

# ---------------------------------------------------------------- basics

def log(msg):
    line = f"{datetime.now().isoformat(timespec='seconds')} {msg}"
    print(line)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")

try:
    skip = {l.strip() for l in open(SKIP_FILE, encoding="utf-8").read().splitlines() if l.strip()}
except FileNotFoundError:
    skip = set()

def skip_forever(key):
    skip.add(key)
    with open(SKIP_FILE, "a", encoding="utf-8") as f:
        f.write(key + "\n")

def exact(text):
    return re.compile(rf"^\s*{re.escape(text)}\s*$")

def norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[™®©]", "", s)).strip().lower()

HEADER_RE = re.compile(r"\n\s*\((\d+)(?:/(\d+))?\)\s*$")

# ---------------------------------------------------------------- page scripts

# Main grid: every rendered poster with position and a key (App ID, else the text on the tile).
TILES_JS = r"""(sel) => [...document.querySelectorAll(sel)].map((t, i) => {
  const r = t.getBoundingClientRect();
  const img = t.querySelector('img[src*="/assets/"]');
  const m = img && img.src.match(/\/assets\/(\d+)\//);
  const name = (t.innerText || t.getAttribute('aria-label') || '').trim().replace(/\s+/g, ' ');
  return { i, y: Math.round(r.y), x: r.x, h: r.height, name, key: m ? m[1] : (name || null) };
})"""

GRID_SCROLL_JS = r"""(sel) => {
  const t = document.querySelector(sel);
  if (!t) return -1;
  let e = t.parentElement;
  while (e && !(e.scrollHeight > e.clientHeight + 10 &&
                /(auto|scroll)/.test(getComputedStyle(e).overflowY))) e = e.parentElement;
  if (!e) return -1;
  const before = e.scrollTop;
  e.scrollTop = before + e.clientHeight * 0.8;
  return e.scrollTop - before;
}"""

# Sidebar: scroll state plus every rendered row.
SIDEBAR_JS = r"""(cellSel) => {
  const W = innerWidth;
  const list = [...document.querySelectorAll('.ReactVirtualized__List')]
    .find(l => { const r = l.getBoundingClientRect(); return r.width > 0 && r.right < W * 0.45; });
  if (!list) return { ok: false };
  const lr = list.getBoundingClientRect();
  const rows = [];
  document.querySelectorAll(cellSel).forEach((c, i) => {
    if (!list.contains(c)) return;
    const r = c.getBoundingClientRect();
    rows.push({ i, y: r.y, h: r.height, text: (c.innerText || '').trim() });
  });
  rows.sort((a, b) => a.y - b.y);
  return { ok: true, top: lr.top, bottom: lr.bottom, scrollTop: list.scrollTop,
           scrollHeight: list.scrollHeight, clientHeight: list.clientHeight, rows };
}"""

SIDEBAR_SCROLL_JS = r"""(to) => {
  const W = innerWidth;
  const list = [...document.querySelectorAll('.ReactVirtualized__List')]
    .find(l => { const r = l.getBoundingClientRect(); return r.width > 0 && r.right < W * 0.45; });
  if (!list) return -1;
  const before = list.scrollTop;
  list.scrollTop = (to === 'top') ? 0 : before + list.clientHeight * 0.8;
  return list.scrollTop - before;
}"""

# Text of the smallest container around the confirm button that also holds "Cancel".
DIALOG_TEXT_JS = r"""(b) => {
  for (let e = b, i = 0; e && i < 12; e = e.parentElement, i++) {
    const t = e.innerText || '';
    if (t.includes('Cancel') && t.length > 40) return t.length < 3000 ? t : '';
  }
  return '';
}"""

# ---------------------------------------------------------------- shared helpers

def menu_item(text):
    return page.locator('[role="menuitem"].contextMenuItem:visible', has_text=exact(text))

def close_menus():
    for _ in range(2):
        cancel = page.locator(".DialogButton:visible", has_text=exact("Cancel"))
        if cancel.count():
            cancel.first.click()
        else:
            page.keyboard.press("Escape")
        sleep(0.2)

def sidebar():
    sb = page.evaluate(SIDEBAR_JS, CELL)
    if sb.get("ok"):
        for r in sb["rows"]:
            r["header"] = bool(HEADER_RE.search(r["text"]))
            r["name"] = r["text"].split("\n")[0].strip()
    return sb

def header_row(sb):
    return next((r for r in sb.get("rows", []) if r["header"]), None) if sb.get("ok") else None

def header_counts(hdr):
    m = HEADER_RE.search(hdr["text"])
    return int(m.group(1)), int(m.group(2) or m.group(1))

def check(sb):
    """None if the sidebar shows only the HIDDEN section, else why not."""
    if not sb.get("ok"):
        return "sidebar list not found"
    for r in sb["rows"]:
        if r["header"] and not r["name"].upper().startswith("HIDDEN"):
            return f"another section in the sidebar: {r['name']!r}"
    return None

def view_bad():
    return check(sidebar())

def exit_if_empty(sb):
    hdr = header_row(sb)
    if hdr and header_counts(hdr)[0] == 0:
        log(f"HIDDEN section is empty. Done. removed={stats['removed']} skipped={len(skip)}")
        sys.exit(0)

def wait_for(ready, what):
    """Polls ready() until it returns something truthy; logs once a minute while waiting."""
    waited, last = False, 0.0
    while True:
        res = ready()
        if res:
            if waited:
                log("Resuming.")
            return res
        if time.time() - last > 60:
            log(f"Waiting for you: {what}")
            last = time.time()
        waited = True
        sleep(WAIT_POLL)

def setup():
    """Reads the HIDDEN header once, for the log."""
    page.evaluate(SIDEBAR_SCROLL_JS, "top")
    sleep(1)

    def ready():
        sb = sidebar()
        return sb if check(sb) is None and header_row(sb) else None

    sb = wait_for(ready, "open View > Hidden Games so the HIDDEN header is visible in the sidebar")
    shown, total = header_counts(header_row(sb))
    log(f"HIDDEN shows {shown} of {total}.")
    if shown < total:
        log(f"Note: {total - shown} hidden items aren't listed and won't be processed.")
    exit_if_empty(sb)

# ---------------------------------------------------------------- the removal itself (both methods)

def remove_via_menu(target, name):
    """Right-click target, Manage > Remove from account, confirm.
    name: if given, the dialog must mention it before confirming.
    Returns: confirmed | no_manage | not_removable | mismatch | view | dry"""
    try:
        target.click(button="right")
    except PWTimeout:
        close_menus()
        return "view"
    try:
        menu_item("Manage").hover(timeout=3000)
    except PWTimeout:
        close_menus()
        return "view" if view_bad() else "no_manage"

    rm = menu_item("Remove from account")
    try:
        rm.wait_for(timeout=2000)
    except PWTimeout:
        close_menus()
        return "view" if view_bad() else "not_removable"
    rm.click()

    confirm, end = None, time.time() + 5
    while confirm is None and time.time() < end:
        loc = page.locator(".DialogButton:visible", has_text=exact("Remove"))
        if loc.count():
            confirm = loc.first
        else:
            sleep(0.3)
    text = confirm.evaluate(DIALOG_TEXT_JS) if confirm else ""
    named = bool(name) and norm(name)[:25] in norm(text)

    if DRY:
        print("Dialog text:\n  " + (text or "<none found>").replace("\n", "\n  "))
        print("Visible dialog buttons:", page.locator(".DialogButton:visible").all_inner_texts())
        print("Name found in dialog:", named if name else "n/a (identified by App ID)")
        close_menus()
        print("Cancelled. Nothing was removed.")
        return "dry"
    if confirm is None:
        close_menus()
        log("STOP: couldn't find the 'Remove' confirmation button")
        sys.exit(2)

    # last checks before the irreversible click
    if view_bad():
        close_menus()
        return "view"
    if name and not named:
        close_menus()
        return "mismatch"
    confirm.click()
    return "confirmed"

def failed(key, label, why):
    stats["fails"] += 1
    skip.add(key)                              # not saved: may be temporary
    log(f"{why} {label}; skipping for now | fails in a row={stats['fails']}")
    if stats["fails"] >= MAX_FAILS:
        log(f"STOP: {MAX_FAILS} failures in a row")
        sys.exit(2)

def handle(status, key, label, is_gone):
    """Acts on remove_via_menu's result. Returns True when the run should end."""
    if status == "dry":
        return True
    if status == "view":
        log(f"View changed while handling {label}; will retry it")
        return False
    if status in ("no_manage", "not_removable"):
        skip_forever(key)
        reason = "no 'Manage' in menu" if status == "no_manage" else "not removable"
        log(f"skipped {label}: {reason} | removed={stats['removed']} skipped={len(skip)}")
        return False
    if status == "mismatch":
        failed(key, label, "dialog didn't mention")
        return False
    # confirmed: wait for it to disappear
    end = time.time() + 10
    while time.time() < end:
        if view_bad() is None and is_gone():
            stats["removed"] += 1
            stats["fails"] = 0
            log(f"removed {label} | removed={stats['removed']} skipped={len(skip)}")
            return ONCE
        sleep(0.5)
    failed(key, label, "removal didn't take for")
    return False

# ---------------------------------------------------------------- poster method

def tiles():
    """(identified, unloaded): identified = [(key, name, locator)] in reading order."""
    data = [d for d in page.evaluate(TILES_JS, TILE) if d["h"] > 0]
    data.sort(key=lambda d: (d["y"], d["x"]))
    loc = page.locator(TILE)
    known = [(d["key"], d["name"], loc.nth(d["i"])) for d in data if d["key"]]
    unknown = [loc.nth(d["i"]) for d in data if not d["key"]]
    return known, unknown

def ensure_posters():
    def ready():
        sb = sidebar()
        if check(sb) is not None:
            return None
        if page.locator(TILE).count():
            return True
        exit_if_empty(sb)
        return None
    wait_for(ready, "open View > Hidden Games (posters not visible)")

def run_posters():
    load_waits = 0
    while True:
        ensure_posters()
        known, unknown = tiles()
        candidates = [c for c in known if c[0] not in skip]

        if not candidates:
            if unknown and load_waits < MAX_LOAD_WAITS:
                load_waits += 1
                try:
                    unknown[0].scroll_into_view_if_needed(timeout=3000)
                except PWTimeout:
                    pass
                sleep(1.5)
                continue
            moved = page.evaluate(GRID_SCROLL_JS, TILE)
            if moved == 0:
                log(f"Reached the bottom of the grid. removed={stats['removed']} "
                    f"skipped={len(skip)} unidentified={len(unknown)}")
                return
            load_waits = 0
            sleep(1)
            continue
        load_waits = 0

        key, name, tile = candidates[0]
        is_appid = key.isdigit()
        label = f"{key} ({name})" if is_appid and name else (key if is_appid else repr(key))
        if DRY:
            print(f"Dry run (posters) on {label}.")
        status = remove_via_menu(tile, None if is_appid else name)
        is_gone = lambda: not any(k == key for k, _, _ in tiles()[0])
        if handle(status, key, label, is_gone):
            return
        sleep(PAUSE)

# ---------------------------------------------------------------- sidebar method

def game_rows(sb):
    return [r for r in sb["rows"] if not r["header"] and r["name"]
            and r["y"] + r["h"] > sb["top"] and r["y"] < sb["bottom"]]

def ensure_sidebar():
    def ready():
        sb = sidebar()
        if check(sb) is not None:
            return None
        if game_rows(sb):
            return sb
        exit_if_empty(sb)
        return None
    return wait_for(ready, "open View > Hidden Games and expand HIDDEN in the sidebar")

def run_sidebar():
    while True:
        sb = ensure_sidebar()
        candidates = [r for r in game_rows(sb) if r["name"] not in skip]

        if not candidates:
            if sb["scrollTop"] + sb["clientHeight"] >= sb["scrollHeight"] - 2:
                log(f"Reached the bottom of the sidebar. removed={stats['removed']} skipped={len(skip)}")
                return
            page.evaluate(SIDEBAR_SCROLL_JS, "down")
            sleep(0.8)
            continue

        row = candidates[0]
        name = row["name"]
        before = sum(1 for r in game_rows(sb) if r["name"] == name)
        if DRY:
            print(f"Dry run (sidebar) on {name!r}.")
        status = remove_via_menu(page.locator(CELL).nth(row["i"]), name)
        is_gone = lambda: sum(1 for r in game_rows(sidebar()) if r["name"] == name) < before
        if handle(status, name, repr(name), is_gone):
            return
        sleep(PAUSE)

# ---------------------------------------------------------------- main

with sync_playwright() as p:
    browser = p.chromium.connect_over_cdp(CDP)
    page = next(x for x in browser.contexts[0].pages if x.title() == "Steam")
    page.set_default_timeout(5000)

    mode = "sidebar" if SIDEBAR else "posters"
    flags = " ".join(f for f in ("--dry" if DRY else "", "--once" if ONCE else "") if f)
    log(f"=== start: {mode} method{' ' + flags if flags else ''} ===")
    if skip:
        log(f"Loaded {len(skip)} entries to skip from {SKIP_FILE}")

    setup()
    if SIDEBAR:
        run_sidebar()
    else:
        run_posters()
