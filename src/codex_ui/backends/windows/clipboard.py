"""Preserve Win32 clipboard formats during a DevTools copy() result transfer."""
import ctypes as ct
from ctypes import wintypes as wt
from contextlib import contextmanager
import time

import win32api
import win32gui

from ...models import UIControlError

user32 = ct.windll.user32
ole32 = ct.windll.ole32
user32.GetClipboardData.argtypes = [wt.UINT]
user32.GetClipboardData.restype = wt.HANDLE
user32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
user32.SetClipboardData.restype = wt.HANDLE
ole32.OleDuplicateData.argtypes = [wt.HANDLE, wt.UINT, wt.UINT]
ole32.OleDuplicateData.restype = wt.HANDLE
ct.windll.kernel32.GlobalLock.argtypes = [wt.HANDLE]
ct.windll.kernel32.GlobalLock.restype = ct.c_void_p
ct.windll.kernel32.GlobalUnlock.argtypes = [wt.HANDLE]


@contextmanager
def opened(hwnd):
    deadline = time.monotonic() + 1
    while not user32.OpenClipboard(hwnd):
        if time.monotonic() >= deadline:
            raise UIControlError("The Windows clipboard is busy")
        time.sleep(.015)
    try:
        yield
    finally:
        user32.CloseClipboard()


def text_value():
    handle = user32.GetClipboardData(13)  # CF_UNICODETEXT
    address = ct.windll.kernel32.GlobalLock(handle) if handle else None
    if address:
        try:
            return ct.wstring_at(address)
        finally:
            ct.windll.kernel32.GlobalUnlock(handle)
    return None


class Medium(ct.Structure):
    _fields_ = [("medium", wt.DWORD), ("data", wt.HANDLE), ("owner", ct.c_void_p)]


@contextmanager
def result_transfer(marker):
    hwnd = win32gui.CreateWindow("STATIC", "", 0, 0, 0, 0, 0, -3, 0, win32api.GetModuleHandle(None), None)
    copies = {}

    def read():
        with opened(hwnd):
            value = text_value()
            return value[len(marker):] if value and value.startswith(marker) else None

    try:
        with opened(hwnd):
            fmt = user32.EnumClipboardFormats(0)
            while fmt:
                # Windows assigns ownership and cleanup of private formats to
                # the originating window. They cannot be faithfully recreated.
                if fmt == 0x80 or 0x200 <= fmt < 0x400:
                    raise UIControlError("The clipboard contains an owner-managed format that cannot be restored")
                source = user32.GetClipboardData(fmt)
                copy = ole32.OleDuplicateData(source, fmt, 0) if source else None
                if not copy:
                    raise UIControlError(f"Could not preserve clipboard format {fmt}")
                copies[fmt] = copy
                fmt = user32.EnumClipboardFormats(fmt)
        try:
            yield read
        finally:
            with opened(hwnd):
                value = text_value()
                if value and value.startswith(marker):
                    if not user32.EmptyClipboard():
                        raise UIControlError("Could not restore the original Windows clipboard")
                    for fmt in list(copies):
                        if not user32.SetClipboardData(fmt, copies[fmt]):
                            raise UIControlError(f"Could not restore clipboard format {fmt}")
                        del copies[fmt]  # Ownership transferred to the system.
    finally:
        for fmt, handle in copies.items():
            medium = {2: 16, 9: 16, 3: 32, 14: 64, 0x82: 16, 0x83: 32, 0x8e: 64}.get(fmt, 1)
            ole32.ReleaseStgMedium(ct.byref(Medium(medium, handle, None)))
        win32gui.DestroyWindow(hwnd)
