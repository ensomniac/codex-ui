"""Send tagged Win32 INPUT records in virtual-desktop coordinates."""
import ctypes as ct
from ctypes import wintypes as wt
import time

import win32api

from ...models import UIControlError
from .desktop import displays, user32

TAG = 0x43445549


class Mouse(ct.Structure):
    _fields_ = [("x", wt.LONG), ("y", wt.LONG), ("data", wt.DWORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("tag", ct.c_size_t)]


class Key(ct.Structure):
    _fields_ = [("vk", wt.WORD), ("scan", wt.WORD), ("flags", wt.DWORD), ("time", wt.DWORD),
                ("tag", ct.c_size_t)]


class Payload(ct.Union):
    _fields_ = [("mouse", Mouse), ("key", Key)]


class Input(ct.Structure):
    _fields_ = [("kind", wt.DWORD), ("data", Payload)]


def send(events):
    records = (Input * len(events))(*events)
    if user32.SendInput(len(events), records, ct.sizeof(Input)) != len(events):
        raise UIControlError("Windows rejected input. Check the interactive desktop and target privilege level")


def mouse(flags, data=0, x=0, y=0):
    return Input(0, Payload(mouse=Mouse(x, y, data, flags, 0, TAG)))


def key(vk, scan=0, flags=0):
    return Input(1, Payload(key=Key(vk, scan, flags, 0, TAG)))


def validate(point):
    x, y = point
    if not any(d.rect.x <= x < d.rect.right and d.rect.y <= y < d.rect.bottom for d in displays()):
        raise UIControlError(f"Point {point} is outside the active displays")


def move(point):
    x, y = map(round, point)
    validate((x, y))
    left, top, width, height = (user32.GetSystemMetrics(n) for n in (76, 77, 78, 79))
    ax = int((x - left + .5) * 65536 / width)
    ay = int((y - top + .5) * 65536 / height)
    send([mouse(0xC001, x=ax, y=ay)])


def click(point, button="left", count=1):
    move(point)
    down, up = {"left": (2, 4), "right": (8, 16)}[button]
    for _ in range(count):
        send([mouse(down), mouse(up)])


def glide(start, end, duration, checkpoint):
    validate(start)
    validate(end)
    steps = max(1, round(duration * 60))
    for i in range(1, steps + 1):
        checkpoint()
        move(tuple(a + (b - a) * i / steps for a, b in zip(start, end)))
        time.sleep(max(0, duration) / steps)


def drag(start, end, duration, checkpoint):
    move(start)
    send([mouse(2)])
    try:
        glide(start, end, duration, checkpoint)
    finally:
        send([mouse(4)])


def scroll(point, dx, dy):
    move(point)
    if dy:
        send([mouse(0x0800, dy)])
    if dx:
        send([mouse(0x1000, dx)])


MODIFIERS = {"ctrl": 17, "control": 17, "shift": 16, "alt": 18, "option": 18,
             "win": 91, "windows": 91, "meta": 91, "cmd": 17, "command": 17}
KEYS = {"enter": 13, "return": 13, "backspace": 8, "tab": 9, "escape": 27, "space": 32,
        "pageup": 33, "pagedown": 34, "end": 35, "home": 36, "left": 37, "up": 38,
        "right": 39, "down": 40, "insert": 45, "delete": 46,
        **{f"f{i}": 111 + i for i in range(1, 25)}}


def chord(value):
    parts = value.lower().replace("+", " ").split()
    modifiers = [MODIFIERS[p] for p in parts if p in MODIFIERS]
    keys = [p for p in parts if p not in MODIFIERS]
    if len(keys) != 1:
        raise UIControlError(f"Invalid key chord {value!r}")
    name = keys[0]
    vk = KEYS.get(name)
    if vk is None and len(name) == 1:
        mapped = win32api.VkKeyScan(name)
        if mapped != -1:
            vk = mapped & 255
            modifiers += [v for bit, v in ((1, 16), (2, 17), (4, 18)) if mapped >> 8 & bit]
    if vk is None:
        raise UIControlError(f"Unknown key {name!r}")
    extended = int(vk in range(33, 47))
    mods = list(dict.fromkeys(modifiers))
    send([key(m) for m in mods] + [key(vk, flags=extended), key(vk, flags=extended | 2)]
         + [key(m, flags=2) for m in reversed(mods)])


def type_text(text, checkpoint):
    for offset in range(0, len(text), 32):
        checkpoint()
        units = text[offset:offset + 32].encode("utf-16-le")
        events = []
        for index in range(0, len(units), 2):
            scan = int.from_bytes(units[index:index + 2], "little")
            events.extend((key(0, scan, 4), key(0, scan, 6)))
        send(events)
