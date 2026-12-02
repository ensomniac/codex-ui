"""Capture the visible virtual desktop, preserving signed screen coordinates."""
from datetime import datetime
import json
import re

from PIL import ImageGrab
import win32api

from ...config import SCHEMA_VERSION, SCREENSHOTS_ROOT
from ...models import UIControlError


def capture(rect, *, target=None, label=None, image_format="jpg", quality=.92):
    x, y, w, h = rect.to_int_tuple()
    if min(w, h) < 1:
        raise UIControlError("Capture width and height must be positive")
    if not 0 <= quality <= 1:
        raise UIControlError("Image quality must be between 0 and 1")
    image = ImageGrab.grab(bbox=(x, y, x+w, y+h), all_screens=True, include_layered_windows=True)
    now = datetime.now().astimezone()
    safe = re.sub(r"[^\w-]", "-", label or "").strip("-")[:48]
    name = f"screen_{now:%Y%m%dT%H%M%S.%f%z}__{safe}__screen_xywh_{x}_{y}_{w}_{h}pt.{image_format}"
    SCREENSHOTS_ROOT.mkdir(parents=True, exist_ok=True)
    path = (SCREENSHOTS_ROOT / name).resolve()
    image.save(path, **({"quality": round(100*quality)} if image_format == "jpg" else {}))
    sidecar = path.with_suffix(path.suffix + ".json")
    cx, cy = win32api.GetCursorPos()
    result = {"schema_version": SCHEMA_VERSION, "captured_at": now.isoformat(), "path": str(path),
              "format": image_format, "screen_rect_points": rect.to_json(),
              "image_size_pixels": {"width": image.width, "height": image.height},
              "scale": {"x": image.width/rect.width, "y": image.height/rect.height},
              "target": target.to_json() if target else None, "cursor_points": {"x": cx, "y": cy},
              "metadata_path": str(sidecar)}
    sidecar.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result
