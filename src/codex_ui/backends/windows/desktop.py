"""Win32 discovery and geometry in per-monitor physical pixels."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import time

import win32api
import win32con as con
import win32gui as gui
import win32process

from ...models import DisplayInfo, Rect, UIControlError, WindowInfo
from ..common import preset_window_rect, rect_matches, select_occurrence

user32 = ctypes.windll.user32


def input_desktop_available():
    # UOI_IO reports whether the calling thread's desktop receives physical input.
    user32.GetThreadDesktop.restype = wintypes.HANDLE
    thread_desktop = user32.GetThreadDesktop(win32api.GetCurrentThreadId())
    active = wintypes.BOOL()
    size = wintypes.DWORD()
    ok = user32.GetUserObjectInformationW(ctypes.c_void_p(thread_desktop), 6, ctypes.byref(active),
                                          ctypes.sizeof(active), ctypes.byref(size))
    return bool(ok and active.value)


def enable_dpi():
    # An embedding process can already have established its process-wide context.
    if not user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4)):
        raise UIControlError("Cannot enable per-monitor DPI awareness on this desktop")


def rect_from_edges(edges):
    left, top, right, bottom = edges
    return Rect(left, top, right - left, bottom - top)


def window_rect(hwnd):
    rect = wintypes.RECT()
    result = ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect))
    if result == 0 and rect.right > rect.left and rect.bottom > rect.top and not gui.IsIconic(hwnd):
        return rect_from_edges((rect.left, rect.top, rect.right, rect.bottom))
    return rect_from_edges(gui.GetWindowRect(hwnd))


def displays():
    rows = []
    for handle, _, edges in win32api.EnumDisplayMonitors():
        info = win32api.GetMonitorInfo(handle)
        rect = rect_from_edges(edges)
        rows.append((not bool(info["Flags"] & 1), rect.x, rect.y, int(handle), rect))
    return [DisplayInfo(i, handle, rect, int(rect.width), int(rect.height), not secondary)
            for i, (secondary, _, _, handle, rect) in enumerate(sorted(rows), 1)]


def app_name(path):
    name = Path(path).stem
    return {"chrome": "Google Chrome", "msedge": "Microsoft Edge"}.get(name.lower(), name)


def process_app(pid):
    try:
        handle = win32api.OpenProcess(0x1000, False, pid)
        try:
            buffer = ctypes.create_unicode_buffer(32768)
            size = ctypes.c_uint(len(buffer))
            if not ctypes.windll.kernel32.QueryFullProcessImageNameW(ctypes.c_void_p(int(handle)), 0, buffer, ctypes.byref(size)):
                return ""
            path = buffer.value
        finally:
            handle.Close()
        return app_name(path)
    except (OSError, win32api.error):
        return ""


def windows(include_hidden=False):
    found = []
    apps = {}

    def collect(hwnd, unused):
        if not gui.IsWindowVisible(hwnd):
            return True
        title = gui.GetWindowText(hwnd)
        if not title or gui.GetWindowLong(hwnd, con.GWL_EXSTYLE) & con.WS_EX_TOOLWINDOW:
            return True
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        if pid == os.getpid():
            return True
        rect = window_rect(hwnd)
        cloaked = ctypes.c_uint()
        ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4)
        visible = not (cloaked.value or gui.IsIconic(hwnd)) and rect.area > 0
        if visible or include_hidden:
            if pid not in apps:
                apps[pid] = process_app(pid)
            found.append(WindowInfo(hwnd, pid, apps[pid], title, rect, 0, len(found), visible))
        return True

    gui.EnumWindows(collect, None)
    return found


def check_target(window):
    hwnd = window.window_id
    if not gui.IsWindow(hwnd) or win32process.GetWindowThreadProcessId(hwnd)[1] != window.pid:
        raise UIControlError("The target window closed or changed owner")


def focus(window):
    check_target(window)
    hwnd = window.window_id
    if gui.IsIconic(hwnd):
        gui.ShowWindow(hwnd, con.SW_RESTORE)
    if gui.GetForegroundWindow() == hwnd:
        return
    foreground = gui.GetForegroundWindow()
    if foreground and gui.GetClassName(foreground) == "Windows.UI.Core.CoreWindow":
        owner = process_app(win32process.GetWindowThreadProcessId(foreground)[1]).lower()
        if owner in ("searchhost", "startmenuexperiencehost"):
            # The shell flyout retains activation even when the requested app
            # is visible behind it. Escape dismisses only that verified flyout.
            from . import input
            input.chord("escape")
            time.sleep(.18)
    current = win32api.GetCurrentThreadId()
    foreground = gui.GetForegroundWindow()
    other = win32process.GetWindowThreadProcessId(foreground)[0] if foreground else 0
    target_thread = win32process.GetWindowThreadProcessId(hwnd)[0]
    attached = []
    try:
        for thread in dict.fromkeys((other, target_thread)):
            if thread and thread != current and user32.AttachThreadInput(current, thread, True):
                attached.append(thread)
        user32.BringWindowToTop(hwnd)
        user32.SetActiveWindow(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        for thread in reversed(attached):
            user32.AttachThreadInput(current, thread, False)
    for _ in range(20):
        if gui.GetForegroundWindow() == hwnd:
            return
        time.sleep(.025)
    # Give the target's own UI Automation provider a chance to focus its root.
    from . import accessibility
    try:
        accessibility.client()[1].ElementFromHandle(hwnd).SetFocus()
    except OSError:
        pass
    if gui.GetForegroundWindow() != hwnd:
        user32.SwitchToThisWindow(hwnd, True)
    for _ in range(24):
        if gui.GetForegroundWindow() == hwnd:
            return
        time.sleep(.025)
    fg = gui.GetForegroundWindow()
    raise UIControlError(f"Windows denied foreground focus to {hwnd}; foreground HWND {fg}, "
                         f"class {gui.GetClassName(fg) if fg else 'none'}, owner "
                         f"{process_app(win32process.GetWindowThreadProcessId(fg)[1]) if fg else 'none'}")


def layout(window, args):
    check_target(window)
    hwnd = window.window_id
    original = window_rect(hwnd)
    screens = displays()
    if args.bounds and (args.size or args.position or args.preset) or args.preset and (args.size or args.position):
        raise UIControlError("Select bounds, a preset, or position and size")
    if (args.margin or args.display is not None) and not args.preset:
        raise UIControlError("--margin and --display require --preset")
    if args.preset:
        screen = (select_occurrence(screens, args.display, "display") if args.display is not None
                  else max(screens, key=lambda item: item.rect.intersection_area(original)))
        requested = preset_window_rect(original, args.preset, screen, args.margin)
    elif args.bounds:
        requested = Rect(*args.bounds)
    elif args.size or args.position:
        requested = Rect(*(args.position or (original.x, original.y)), *(args.size or (original.width, original.height)))
    else:
        raise UIControlError("Specify --bounds, --preset, --position or --size")
    if requested.width <= 0 or requested.height <= 0:
        raise UIControlError("Requested size must be positive")
    area = sum(requested.intersection_area(s.rect) for s in screens)
    if area < min(64, requested.width) * min(64, requested.height) or (not args.allow_partial and area < requested.area):
        raise UIControlError("Requested bounds extend outside the active displays")
    placement = gui.GetWindowPlacement(hwnd)
    try:
        if placement[1] == con.SW_SHOWMAXIMIZED:
            gui.ShowWindow(hwnd, con.SW_RESTORE)
        # SetWindowPos includes DWM's invisible resize margins, which change
        # across DPI boundaries. Measure on the destination before the retry.
        for _ in range(2):
            raw = rect_from_edges(gui.GetWindowRect(hwnd))
            visible = window_rect(hwnd)
            frame = Rect(requested.x + raw.x - visible.x, requested.y + raw.y - visible.y,
                         requested.width + raw.width - visible.width, requested.height + raw.height - visible.height)
            gui.SetWindowPos(hwnd, 0, *frame.to_int_tuple(), con.SWP_NOZORDER | con.SWP_NOACTIVATE)
            actual = window_rect(hwnd)
            if rect_matches(actual, requested, position=True, size=True, tolerance=0.5):
                break
        constrained = not rect_matches(actual, requested, position=True, size=True)
        if constrained and not args.allow_constrained:
            raise UIControlError(f"Application constrained the requested bounds to {actual.to_json()}")
    except Exception:
        gui.SetWindowPlacement(hwnd, placement)
        raise
    return actual, {"original_bounds": original.to_json(), "requested_bounds": requested.to_json(),
                    "actual_bounds": actual.to_json(), "constrained_by_application": constrained,
                    "position_changed": bool(args.position or args.bounds or args.preset),
                    "size_changed": bool(args.size or args.bounds or (args.preset and args.preset != "center"))}
