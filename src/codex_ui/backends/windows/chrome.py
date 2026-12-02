"""Use the selected Chrome tab and its own DevTools through Windows UI Automation."""
import json
import re
import time
import uuid

from ...models import ChromeTabInfo, ResolvedTarget, UIControlError
from ..common import build_dom_expression, devtools_eval_wrapper, select_occurrence, DEVTOOLS_RESULT_PREFIX
from . import accessibility as ax, desktop, input
from .clipboard import result_transfer


def ancestors(node):
    while node:
        yield node
        node = node.parent


def document_url(node):
    return node.data["value"] or node.data["legacy_value"] or ""


def in_devtools(node):
    return any(n.native_role == "Document" and document_url(n).startswith("devtools://")
               for n in ancestors(node))


def snapshot(window):
    nodes = ax.nodes(window.window_id)
    tabs = [n for n in nodes if n.native_role == "TabItem" and n.data["class"] == "Tab"
            and not any(a.native_role == "Document" for a in ancestors(n))]
    pages = [n for n in nodes if n.native_role == "Document" and n.data["id"] == "RootWebArea"
             and not any(a.native_role == "Document" for a in ancestors(n.parent)) and not in_devtools(n)]
    selected = next((i for i, n in enumerate(tabs, 1) if n.data["selected"]), None)
    return tabs, selected, pages[0] if len(pages) == 1 else None


def select_tab(window, number, session):
    session.checkpoint()
    tabs, selected, page = snapshot(window)
    if not 1 <= number <= len(tabs):
        raise UIControlError("Chrome tabs changed during selection")
    if number != selected:
        tabs[number-1].activate("select")
        time.sleep(.12)
    deadline = time.monotonic() + 3
    while True:
        tabs, selected, page = snapshot(window)
        if selected == number and page and document_url(page):
            return tabs, page
        if time.monotonic() >= deadline:
            raise UIControlError("Could not verify the selected Chrome tab URL")
        time.sleep(.08)


def resolve(spec, windows, session):
    active, groups = [], []
    for index, window in enumerate((w for w in windows if w.app == "Google Chrome" and w.on_screen), 1):
        tabs, selected, page = snapshot(window)
        if selected is None:
            continue
        groups.append((index, window, len(tabs), selected))
        if page and spec.chrome_url in document_url(page):
            active.append(make_target(index, window, selected, selected, page))
    if active and spec.occurrence is None:
        return select_occurrence(active, None, "active Chrome tab")
    matches = []
    # Chrome exposes the full URL on the active document. Visit background tabs,
    # restoring each original selection even when a provider call fails.
    for index, window, count, original in groups:
        session.rect = window.rect
        try:
            for number in range(1, count + 1):
                _, page = select_tab(window, number, session)
                if spec.chrome_url in document_url(page):
                    matches.append(make_target(index, window, number, original, page))
        finally:
            select_tab(window, original, session)
    return select_occurrence(matches, spec.occurrence, "Chrome tab")


def make_target(index, window, number, active, page):
    tab = ChromeTabInfo(index, number, active, page.name, document_url(page), window.rect,
                        True, False, window.window_id)
    return ResolvedTarget(window, tab)


def activate(target, session):
    tab = target.chrome_tab
    _, page = select_tab(target.window, tab.tab_index, session)
    if document_url(page) != tab.url:
        raise UIControlError("Chrome tab URL changed before activation")


def devtools_nodes(window):
    return [n for n in ax.nodes(window.window_id) if in_devtools(n)]


def tools_windows(page_window):
    # Undocked DevTools runs in a separate top-level Chrome window. Bind it to
    # the inspected URL using its title, never to an arbitrary DevTools window.
    return [w for w in desktop.windows() if w.app == "Google Chrome" and
            w.window_id != page_window.window_id and w.title.startswith("DevTools - ")]


def locate(target):
    window = target.window
    nodes = devtools_nodes(window)
    if nodes:
        return window, nodes
    expected = target.chrome_tab.url
    for other in tools_windows(window):
        title_url = other.title.removeprefix("DevTools - ").removesuffix(" - Google Chrome")
        if title_url in (expected, re.sub(r"^https?://", "", expected)):
            rows = devtools_nodes(other)
            if rows:
                return other, rows
    return window, []


def panel(nodes):
    return next((n.data["id"] for n in nodes if n.native_role == "TabItem" and
                 (n.data["id"] or "").startswith("tab-") and n.data["selected"]), None)


def prompt(nodes):
    return next((n for n in nodes if n.native_role == "Edit" and
                 "cm-content" in (n.data["class"] or "") and n.name == "Console prompt"), None)


def message_rows(nodes):
    return [n for n in nodes if "console-message-wrapper" in (n.data["class"] or "").split()]


def descendants_text(node, nodes):
    values = []
    for child in nodes:
        if child.native_role == "Text" and node in ancestors(child) and child.name:
            values.append(child.name)
    return " ".join(values) or node.name


def console_entries(nodes, args):
    if prompt(nodes) is None:
        raise UIControlError("The Chrome Console prompt is unavailable")
    rows = message_rows(nodes)
    entries = []
    for row in rows:
        message = descendants_text(row, nodes)
        css = row.data["class"] or ""
        match = re.search(r"console-(error|warning|info|debug|verbose|log)-level", css)
        level = match.group(1) if match else "unknown"
        if args.level != "all" and args.level != level or args.search and args.search.casefold() not in message.casefold():
            continue
        entries.append({"message": message, "level": level, "source": None})
    if not rows and not any(n.data["class"] == "message-count" and n.name.startswith("0 ") for n in nodes):
        raise UIControlError("Chrome did not expose readable Console rows or a zero message count")
    return {"scope": "visible_accessibility_rows", "visible_entry_count": len(rows),
            "matched_count": len(entries), "entries": entries[:args.limit], "truncated": len(entries) > args.limit}


def evaluate(window, nodes, expression, session, timeout):
    editor = prompt(nodes)
    if not editor:
        raise UIControlError("Could not locate the Console prompt")
    if (editor.data["value"] or "").strip():
        raise UIControlError("The DevTools prompt already contains an unfinished expression")
    marker = "codexui" + uuid.uuid4().hex
    source = devtools_eval_wrapper(expression).replace(json.dumps(DEVTOOLS_RESULT_PREFIX), json.dumps(marker), 1)
    module = ax.client()[0]
    with result_transfer(marker) as read:
        editor.element.SetFocus()
        session.checkpoint()
        value = editor.element.GetCurrentPattern(10002).QueryInterface(module.IUIAutomationValuePattern)
        value.SetValue(source)
        editor.element.SetFocus()
        time.sleep(.10)
        session.checkpoint()
        input.chord("enter")
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            transfer = read()
            if transfer is not None:
                payload = json.loads(transfer)
                if not payload["ok"]:
                    error = payload["error"]
                    raise UIControlError(f"Chrome evaluation failed: {error['name']}: {error['message']}")
                return payload["value"]
            time.sleep(.04)
    raise UIControlError("Timed out waiting for the DevTools evaluation result")


def inspect(args, target, session):
    if getattr(args, "timeout", 1) <= 0 or getattr(args, "limit", 1) < 1:
        raise UIControlError("Timeout and limit must be positive")
    if args.command == "chrome-dom":
        if not 0 <= args.depth <= 10 or min(args.node_limit, args.text_limit, args.html_limit) < 1:
            raise UIControlError("Invalid DOM depth or output limits")
        expression = build_dom_expression(args.selector, depth=args.depth, node_limit=args.node_limit,
                                          text_limit=args.text_limit, include_html=args.include_html,
                                          html_limit=args.html_limit, pierce_shadow=args.pierce_shadow)
    else:
        expression = getattr(args, "expression", None)
    win, before = locate(target)
    prior_panel = panel(before)
    opened = False
    try:
        if not before or not prompt(before):
            session.checkpoint()
            console_tab = next((n for n in before if n.data["id"] == "tab-console"), None)
            if console_tab:
                console_tab.activate("select")
            else:
                input.chord("ctrl+shift+j")
                opened = not before
        deadline = time.monotonic() + 6
        while True:
            win, nodes = locate(target)
            if prompt(nodes):
                break
            if time.monotonic() >= deadline:
                raise UIControlError("The selected tab did not expose a DevTools Console prompt")
            time.sleep(.12)
        if win.window_id != target.window.window_id:
            desktop.focus(win)
            session.window = win
            session.rect = win.rect
        if args.command == "chrome-console":
            result = console_entries(nodes, args)
        else:
            result = {"dom" if args.command == "chrome-dom" else "value":
                      evaluate(win, nodes, expression, session, args.timeout)}
    finally:
        if not args.keep_open and (opened or prior_panel):
            win, nodes = locate(target)
            if opened and nodes:
                close = next((n for n in nodes if n.native_role == "Button" and
                              any("close-devtools" in (a.data["class"] or "").split() for a in ancestors(n))), None)
                if close and close.rect.area and win.rect.contains(*close.rect.center):
                    desktop.focus(win)
                    session.window = win
                    session.checkpoint()
                    input.click(close.rect.center)
                else:
                    desktop.focus(win)
                    input.chord("f12")
                deadline = time.monotonic() + 3
                while locate(target)[1]:
                    if time.monotonic() >= deadline:
                        raise UIControlError("DevTools remained visible after close")
                    time.sleep(.1)
            elif prior_panel and panel(nodes) != prior_panel:
                item = select_occurrence([n for n in nodes if n.data["id"] == prior_panel], None, "previous DevTools panel")
                item.activate("select")
                deadline = time.monotonic() + 3
                while panel(locate(target)[1]) != prior_panel:
                    if time.monotonic() >= deadline:
                        raise UIControlError(f"Chrome did not restore DevTools panel {prior_panel}")
                    time.sleep(.1)
            desktop.focus(target.window)
            session.window = target.window
    return {"result": result, "devtools": {"was_open": bool(before), "original_panel": prior_panel,
                                           "kept_open": bool(before or args.keep_open)}}
