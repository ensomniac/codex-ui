"""Visible, nonactivating activity border and hardware-input coordination."""
import ctypes as ct
from ctypes import wintypes as wt
import os
import json
import threading
import time

import win32api
import win32con as con
import win32event
import win32gui as gui

from ...config import RUNTIME_STATE_PATH
from ...models import UIControlError
from . import desktop, input

COLORS = {"observing": (45, 127, 255), "controlling": (235, 55, 64),
          "paused": (235, 161, 24), "done": (43, 183, 91)}
Hook = ct.WINFUNCTYPE(ct.c_ssize_t, ct.c_int, wt.WPARAM, wt.LPARAM)
user32 = desktop.user32
user32.SetWindowsHookExW.argtypes = [ct.c_int, Hook, wt.HINSTANCE, wt.DWORD]
user32.SetWindowsHookExW.restype = wt.HANDLE
user32.CallNextHookEx.argtypes = [wt.HANDLE, ct.c_int, wt.WPARAM, wt.LPARAM]
user32.CallNextHookEx.restype = ct.c_ssize_t
user32.UnhookWindowsHookEx.argtypes = [wt.HANDLE]


class Session:
    def __init__(self, rect, control):
        self.rect = rect
        self.control = control
        self.state = "controlling" if control else "observing"
        self.pauses = 0
        self.last_physical = 0.
        self.last_tagged_tick = None
        self.window = None
        self.ready = threading.Event()
        self.stop = threading.Event()
        self.error = None

    def __enter__(self):
        self.lock = win32event.CreateMutex(None, False, r"Local\codex-ui-desktop-control")
        if win32event.WaitForSingleObject(self.lock, 30000) not in (0, 128):
            self.lock.Close()
            raise UIControlError("Another desktop command is still running")
        try:
            self.pointer = win32api.GetCursorPos()
            self.thread = threading.Thread(target=self._worker, daemon=True)
            self.thread.start()
            if not self.ready.wait(5) or self.error:
                raise UIControlError(f"Could not start visible desktop session: {self.error or 'timed out'}")
            return self
        except BaseException:
            self.stop.set()
            win32event.ReleaseMutex(self.lock)
            self.lock.Close()
            raise

    def _worker(self):
        hooks, bars, brushes = [], [], []
        registered = False
        try:
            desktop.enable_dpi()
            instance = win32api.GetModuleHandle(None)
            wc = gui.WNDCLASS()
            wc.hInstance = instance
            wc.lpszClassName = f"CodexUiActivity{os.getpid()}-{id(self)}"
            brushes = {k: gui.CreateSolidBrush(win32api.RGB(*rgb)) for k, rgb in COLORS.items()}

            def proc(hwnd, msg, wp, lp):
                if msg == con.WM_PAINT:
                    dc, paint = gui.BeginPaint(hwnd)
                    gui.FillRect(dc, gui.GetClientRect(hwnd), brushes[self.state])
                    gui.EndPaint(hwnd, paint)
                    return 0
                if msg == con.WM_NCHITTEST:
                    return -1
                return gui.DefWindowProc(hwnd, msg, wp, lp)

            wc.lpfnWndProc = proc
            atom = gui.RegisterClass(wc)
            registered = True
            flags = con.WS_EX_NOACTIVATE | con.WS_EX_TOOLWINDOW | con.WS_EX_TRANSPARENT | con.WS_EX_LAYERED
            for _ in range(4):
                hwnd = gui.CreateWindowEx(flags, atom, "", con.WS_POPUP, 0, 0, 1, 1, 0, 0, instance, None)
                bars.append(hwnd)
                gui.SetLayeredWindowAttributes(hwnd, 0, 235, con.LWA_ALPHA)
                user32.SetWindowDisplayAffinity(hwnd, 0x11)

            def hook(flags_offset, tag_offset, mask):
                @Hook
                def receive(code, wp, lp):
                    if code >= 0:
                        flags = wt.DWORD.from_address(lp + flags_offset).value
                        tag = ct.c_size_t.from_address(lp + tag_offset).value
                        if flags & mask and tag == input.TAG:
                            self.last_tagged_tick = wt.DWORD.from_address(lp + flags_offset + 4).value
                        else:
                            # Hardware and other assistive input both take precedence.
                            self.last_physical = time.monotonic()
                    return user32.CallNextHookEx(None, code, wp, lp)
                return receive

            mouse_tag = 24 if ct.sizeof(ct.c_void_p) == 8 else 20
            callbacks = [hook(8, 16, 0x10), hook(12, mouse_tag, 1)]
            if self.control:
                tick = win32api.GetLastInputInfo() & 0xffffffff
                age = ((ct.windll.kernel32.GetTickCount() - tick) & 0xffffffff) / 1000
                try:
                    previous_tick = json.loads(RUNTIME_STATE_PATH.read_text())["windows_tagged_tick"]
                except (OSError, ValueError, KeyError):
                    previous_tick = None
                if age < 3 and tick != previous_tick:
                    self.last_physical = time.monotonic() - age
                for kind, callback in zip((13, 14), callbacks):
                    handle = user32.SetWindowsHookExW(kind, callback, instance, 0)
                    if not handle:
                        raise UIControlError("Could not observe physical keyboard and mouse activity")
                    hooks.append(handle)
            previous = None
            while not self.stop.is_set():
                current = self.rect, self.state
                if previous != current:
                    x, y, w, h = self.rect.to_int_tuple()
                    for hwnd, edges in zip(bars, ((x, y, w, 4), (x, y+h-4, w, 4),
                                                  (x, y, 4, h), (x+w-4, y, 4, h))):
                        gui.SetWindowPos(hwnd, con.HWND_TOPMOST, *edges, con.SWP_SHOWWINDOW | con.SWP_NOACTIVATE)
                        gui.SetWindowText(hwnd, "codex-ui " + self.state)
                        gui.InvalidateRect(hwnd, None, True)
                        gui.UpdateWindow(hwnd)
                    previous = current
                gui.PumpWaitingMessages()
                self.ready.set()
                self.stop.wait(.01)
        except BaseException as exc:
            self.error = exc
            self.ready.set()
        finally:
            for handle in hooks:
                user32.UnhookWindowsHookEx(handle)
            for hwnd in bars:
                gui.DestroyWindow(hwnd)
            if registered:
                gui.UnregisterClass(wc.lpszClassName, instance)
            for brush in brushes.values() if brushes else ():
                gui.DeleteObject(brush)

    def checkpoint(self):
        if self.error:
            raise UIControlError(f"Desktop indicator or input monitor failed: {self.error}")
        if self.control and time.monotonic() - self.last_physical < 3:
            self.pauses += 1
            self.state = "paused"
            while time.monotonic() - self.last_physical < 3:
                time.sleep(.05)
            self.state = "controlling"
        if self.window:
            desktop.check_target(self.window)
            if self.control and gui.GetForegroundWindow() != self.window.window_id:
                raise UIControlError("Target lost foreground focus during the command")

    def __exit__(self, kind, exc, tb):
        try:
            if self.control and win32api.GetCursorPos() != self.pointer:
                self.window = None
                self.checkpoint()
                input.move(self.pointer)
                if win32api.GetCursorPos() != self.pointer:
                    raise UIControlError("Windows did not restore the pointer to its original position")
            if kind is None:
                self.state = "done"
                time.sleep(.12)
                if self.error:
                    raise UIControlError(f"Desktop session failed: {self.error}")
        finally:
            self.stop.set()
            self.thread.join(timeout=2)
            if self.last_tagged_tick is not None:
                try:
                    RUNTIME_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
                    RUNTIME_STATE_PATH.write_text(json.dumps({"windows_tagged_tick": self.last_tagged_tick}))
                except OSError:
                    pass
            win32event.ReleaseMutex(self.lock)
            self.lock.Close()
