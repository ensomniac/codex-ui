"""Cached Microsoft UI Automation property snapshots and control patterns."""
from functools import lru_cache
import time

import comtypes.client
from comtypes import COMError

from ...models import Rect, UIControlError, normalize_role, text_matches
from ..common import select_occurrence

# UIA property identifiers are stable across localized desktops.
PROPS = {"type": 30003, "name": 30005, "enabled": 30010, "id": 30011, "class": 30012,
         "help": 30013, "password": 30019, "offscreen": 30022, "value": 30045,
         "selected": 30079, "legacy_value": 30093, "aria": 30101, "status": 30026,
         "invoke": 30031, "toggle": 30041, "select": 30036, "expand": 30028,
         "focusable": 30009, "legacy_description": 30094, "access_key": 30007}

PATTERNS = {"invoke": (10000, "Invoke", "Invoke"), "select": (10010, "SelectionItem", "Select"),
            "toggle": (10015, "Toggle", "Toggle"), "expand": (10005, "ExpandCollapse", "Expand")}


@lru_cache(maxsize=1)
def client():
    module = comtypes.client.GetModule("UIAutomationCore.dll")
    automation = comtypes.client.CreateObject("{ff48dba4-60ef-4201-aa87-54103eef594e}",
                                               interface=module.IUIAutomation)
    cache = automation.CreateCacheRequest()
    for prop in (*PROPS.values(), 30001):
        cache.AddProperty(prop)
    cache.TreeScope = 7
    roles = {getattr(module, attr): attr[4:-13] for attr in dir(module)
             if attr.startswith("UIA_") and attr.endswith("ControlTypeId")}
    return module, automation, cache, roles


class Node:
    def __init__(self, element, parent=None):
        self.element = element
        self.parent = parent
        self.depth = parent.depth + 1 if parent else 0
        self.data = {}
        for name, prop in PROPS.items():
            val = element.GetCachedPropertyValue(prop)
            self.data[name] = val if isinstance(val, (str, bool, int, float)) else None
        role = client()[3].get(self.data["type"], "Custom")
        self.native_role = role
        self.role = {"Edit": "text_field", "Text": "static_text", "Document": "web_area",
                     "TabItem": "tab", "CheckBox": "check_box", "RadioButton": "radio_button"}.get(role, role.lower())
        r = element.CachedBoundingRectangle
        self.rect = Rect(r.left, r.top, r.right-r.left, r.bottom-r.top)
        self.name = self.data["name"] or ""
        self.actions = [a for a in PATTERNS if self.data[a]]
        if self.data["focusable"]:
            self.actions.append("focus")

    def to_json(self):
        return {"role": self.role, "uia_role": self.native_role, "name": self.name,
                "title": self.name or None, "description": self.data["help"] or None,
                "value": None if self.data["password"] else self.data["value"],
                "enabled": bool(self.data["enabled"]), "actions": self.actions, "depth": self.depth,
                "frame_points": self.rect.to_json(), "automation_id": self.data["id"],
                "offscreen": bool(self.data["offscreen"])}

    def activate(self, action=None):
        if not self.data["enabled"]:
            raise UIControlError(f"Control {self.name!r} is disabled")
        action = action or next(iter(self.actions), None)
        if action == "focus":
            self.element.SetFocus()
        elif action in PATTERNS:
            pattern, name, method = PATTERNS[action]
            raw = self.element.GetCurrentPattern(pattern)
            interface = getattr(client()[0], f"IUIAutomation{name}Pattern")
            getattr(raw.QueryInterface(interface), method)()
        else:
            raise UIControlError(f"No supported activation pattern on {self.name!r}")
        return action


def nodes(hwnd):
    _, automation, cache, _ = client()
    # Chromium rebuilds its root provider when DevTools docks or closes.
    # Only retry this read. Repeating an activation could dispatch it twice.
    deadline = time.monotonic() + 1.5
    while True:
        try:
            root = automation.ElementFromHandleBuildCache(hwnd, cache)
            break
        except COMError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(.05)
    pending = [(root, None)]
    result = []
    while pending:
        element, parent = pending.pop()
        try:
            node = Node(element, parent)
            result.append(node)
            if len(result) > 30000:
                raise UIControlError("UI Automation tree exceeds 30000 elements")
            children = element.GetCachedChildren()
            if children:
                pending.extend((children.GetElement(i), node) for i in reversed(range(children.Length)))
        except COMError:
            continue  # A transient element may disappear during inspection.
    return result


def match(nodes_, name, role, contains, occurrence):
    candidates = [n for n in nodes_ if n.actions and not n.data["offscreen"]
                  and (not role or normalize_role(role) in (normalize_role(n.role), normalize_role(n.native_role)))
                  and any(text_matches(s, name, contains) for s in
                          (n.name, n.data["help"], None if n.data["password"] else n.data["value"]) if isinstance(s, str) and s)]
    return select_occurrence(candidates, occurrence, "Accessibility element")
