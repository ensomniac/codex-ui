"""Contracts shared by native desktop backends."""
from __future__ import annotations

import argparse
import csv
import io
import subprocess
import json
from pathlib import Path
from typing import Any, Iterable, Sequence

from ..models import (AmbiguousTargetError, NoMatchError, DisplayInfo, Rect, ResolvedTarget, TargetSpec,
                      UIControlError, WindowInfo, text_matches)

DEVTOOLS_RESULT_PREFIX = "__CODEX_UI_RESULT__:"

def filter_windows(
    windows: Iterable[WindowInfo],
    *,
    app: str | None = None,
    title: str | None = None,
    pid: int | None = None,
) -> list[WindowInfo]:
    matches = []
    for window in windows:
        if pid is not None and window.pid != pid:
            continue
        if app and app.casefold() not in window.app.casefold():
            continue
        if title and title.casefold() not in window.title.casefold():
            continue
        matches.append(window)
    return matches


def select_occurrence(items: Sequence[Any], occurrence: int | None, description: str) -> Any:
    if not items:
        raise NoMatchError(f"No {description} matched")
    if occurrence is not None:
        if occurrence < 1 or occurrence > len(items):
            raise UIControlError(
                f"{description} occurrence {occurrence} is out of range; {len(items)} matched"
            )
        return items[occurrence - 1]
    if len(items) > 1:
        raise AmbiguousTargetError(
            f"{len(items)} {description}s matched; add --occurrence or a narrower selector"
        )
    return items[0]


def target_from_args(args: argparse.Namespace) -> TargetSpec:
    return TargetSpec(
        window_id=getattr(args, "window_id", None),
        app=getattr(args, "app", None),
        title=getattr(args, "title", None),
        chrome_url=getattr(args, "chrome_url", None),
        frontmost=getattr(args, "frontmost", False),
        occurrence=getattr(args, "occurrence", None),
    )


def target_from_mapping(row: dict[str, Any] | None) -> TargetSpec:
    row = row or {}
    return TargetSpec(
        window_id=int(row["window_id"]) if row.get("window_id") is not None else None,
        app=row.get("app"),
        title=row.get("title"),
        chrome_url=row.get("chrome_url"),
        frontmost=bool(row.get("frontmost", False)),
        occurrence=int(row["occurrence"]) if row.get("occurrence") else None,
    )


def preset_window_rect(current: Rect, preset: str, display: DisplayInfo, margin: float) -> Rect:
    if margin < 0:
        raise UIControlError("Window preset margin cannot be negative")
    usable = Rect(
        display.rect.x + margin,
        display.rect.y + margin,
        display.rect.width - 2 * margin,
        display.rect.height - 2 * margin,
    )
    if usable.width <= 0 or usable.height <= 0:
        raise UIControlError("Window preset margin leaves no usable display area")
    if preset == "maximize":
        return usable
    if preset == "center":
        return Rect(
            usable.x + (usable.width - current.width) / 2,
            usable.y + (usable.height - current.height) / 2,
            current.width,
            current.height,
        )
    half_width = usable.width / 2
    half_height = usable.height / 2
    presets = {
        "left-half": Rect(usable.x, usable.y, half_width, usable.height),
        "right-half": Rect(usable.x + half_width, usable.y, half_width, usable.height),
        "top-half": Rect(usable.x, usable.y, usable.width, half_height),
        "bottom-half": Rect(usable.x, usable.y + half_height, usable.width, half_height),
        "top-left": Rect(usable.x, usable.y, half_width, half_height),
        "top-right": Rect(usable.x + half_width, usable.y, half_width, half_height),
        "bottom-left": Rect(usable.x, usable.y + half_height, half_width, half_height),
        "bottom-right": Rect(
            usable.x + half_width,
            usable.y + half_height,
            half_width,
            half_height,
        ),
    }
    try:
        return presets[preset]
    except KeyError as exc:  # pragma: no cover - argparse normally constrains this
        raise UIControlError(f"Unsupported window preset {preset!r}") from exc


def rect_matches(
    actual: Rect,
    requested: Rect,
    *,
    position: bool,
    size: bool,
    tolerance: float = 2.0,
) -> bool:
    values: list[tuple[float, float]] = []
    if position:
        values.extend(((actual.x, requested.x), (actual.y, requested.y)))
    if size:
        values.extend(((actual.width, requested.width), (actual.height, requested.height)))
    return all(abs(left - right) <= tolerance for left, right in values)


def load_capture_metadata(image_or_metadata_path: str) -> dict[str, Any]:
    path = Path(image_or_metadata_path).expanduser().resolve()
    candidates = [path]
    if path.suffix.lower() in {".jpg", ".jpeg", ".png"}:
        candidates.insert(0, path.with_suffix(path.suffix + ".json"))
    for candidate in candidates:
        if candidate.exists() and candidate.suffix == ".json":
            return json.loads(candidate.read_text())
    raise UIControlError(f"No screenshot metadata sidecar was found for {path}")


def capture_pixel_to_screen(
    metadata: dict[str, Any], pixel_x: float, pixel_y: float
) -> tuple[float, float]:
    rect = metadata["screen_rect_points"]
    scale = metadata["scale"]
    return (
        float(rect["x"]) + pixel_x / float(scale["x"]),
        float(rect["y"]) + pixel_y / float(scale["y"]),
    )


def point_from_args(args: argparse.Namespace, target: ResolvedTarget | None) -> tuple[float, float]:
    if getattr(args, "at", None):
        return float(args.at[0]), float(args.at[1])
    if getattr(args, "window_point", None):
        if target is None:
            raise UIControlError("--window-point requires a resolved target window")
        return (
            target.window.rect.x + float(args.window_point[0]),
            target.window.rect.y + float(args.window_point[1]),
        )
    if getattr(args, "normalized", None):
        if target is None:
            raise UIControlError("--normalized requires a resolved target window")
        nx, ny = map(float, args.normalized)
        if not (0 <= nx <= 1 and 0 <= ny <= 1):
            raise UIControlError("Normalized coordinates must be between 0 and 1")
        return (
            target.window.rect.x + target.window.rect.width * nx,
            target.window.rect.y + target.window.rect.height * ny,
        )
    if getattr(args, "pixel", None):
        if not getattr(args, "capture", None):
            raise UIControlError("--pixel requires --capture IMAGE_OR_METADATA")
        metadata = load_capture_metadata(args.capture)
        return capture_pixel_to_screen(metadata, float(args.pixel[0]), float(args.pixel[1]))
    raise UIControlError("Provide --at, --window-point, --normalized, or --capture with --pixel")


def ocr_text_matches(
    words: Sequence[dict[str, Any]], text: str, contains: bool
) -> list[dict[str, Any]]:
    direct = [word for word in words if text_matches(word["text"], text, contains)]
    if direct or len(text.split()) < 2:
        return direct
    groups: dict[str, list[dict[str, Any]]] = {}
    for word in words:
        groups.setdefault(str(word.get("line_key", "")), []).append(word)
    wanted_count = len(text.split())
    matches: list[dict[str, Any]] = []
    for line in groups.values():
        ordered = sorted(
            line,
            key=lambda word: (
                int(word.get("word_number", 0)),
                word["pixel_rect"]["x"],
            ),
        )
        for start in range(len(ordered)):
            spans = range(start + 1, len(ordered) + 1) if contains else [start + wanted_count]
            for end in spans:
                if end > len(ordered):
                    continue
                phrase = ordered[start:end]
                actual = " ".join(word["text"] for word in phrase)
                if not text_matches(actual, text, contains):
                    continue
                left = min(word["pixel_rect"]["x"] for word in phrase)
                top = min(word["pixel_rect"]["y"] for word in phrase)
                right = max(
                    word["pixel_rect"]["x"] + word["pixel_rect"]["width"]
                    for word in phrase
                )
                bottom = max(
                    word["pixel_rect"]["y"] + word["pixel_rect"]["height"]
                    for word in phrase
                )
                matches.append(
                    {
                        "text": actual,
                        "confidence": min(word["confidence"] for word in phrase),
                        "line_key": phrase[0].get("line_key", ""),
                        "word_number": phrase[0].get("word_number", 0),
                        "pixel_rect": {
                            "x": left,
                            "y": top,
                            "width": right - left,
                            "height": bottom - top,
                        },
                    }
                )
    return matches


def devtools_eval_wrapper(expression: str) -> str:
    prefix = json.dumps(DEVTOOLS_RESULT_PREFIX)
    return f"""(() => {{
const prefix = {prefix};
const seen = new WeakSet();
const replacer = (_key, item) => {{
  if (typeof item === 'bigint') return `${{item}}n`;
  if (typeof item === 'function') return `[Function ${{item.name || 'anonymous'}}]`;
  if (typeof item === 'symbol') return String(item);
  if (typeof Element !== 'undefined' && item instanceof Element) return {{
    __type: 'Element', tag: item.tagName.toLowerCase(), id: item.id || null,
    classes: Array.from(item.classList), text: (item.innerText || item.textContent || '').trim().slice(0, 500)
  }};
  if (item && typeof item === 'object') {{
    if (seen.has(item)) return '[Circular]';
    seen.add(item);
  }}
  return item;
}};
try {{
  const value = ({expression});
  const encoded = JSON.stringify(value, replacer);
  copy(prefix + JSON.stringify({{ok: true, value: encoded === undefined ? {{__type: 'undefined'}} : JSON.parse(encoded)}}));
}} catch (error) {{
  copy(prefix + JSON.stringify({{ok: false, error: {{name: error.name, message: error.message, stack: error.stack || null}}}}));
}}
}})()"""


def build_dom_expression(
    selector: str,
    *,
    depth: int,
    node_limit: int,
    text_limit: int,
    include_html: bool,
    html_limit: int,
    pierce_shadow: bool,
) -> str:
    return f"""(() => {{
const selector = {json.dumps(selector)};
const maxDepth = {depth};
const nodeLimit = {node_limit};
const textLimit = {text_limit};
const includeHTML = {str(include_html).lower()};
const htmlLimit = {html_limit};
const pierceShadow = {str(pierce_shadow).lower()};
let visited = 0;
let truncated = false;
const clip = (value, limit) => {{
  const text = String(value || '').trim().replace(/\\s+/g, ' ');
  return text.length > limit ? text.slice(0, limit) + '…' : text;
}};
const pathFor = (element) => {{
  if (element.id) return '#' + CSS.escape(element.id);
  const parts = [];
  let current = element;
  while (current && current.nodeType === Node.ELEMENT_NODE && parts.length < 6) {{
    let part = current.tagName.toLowerCase();
    const siblings = current.parentElement ? Array.from(current.parentElement.children).filter(node => node.tagName === current.tagName) : [];
    if (siblings.length > 1) part += `:nth-of-type(${{siblings.indexOf(current) + 1}})`;
    parts.unshift(part);
    current = current.parentElement;
  }}
  return parts.join(' > ');
}};
const visit = (element, currentDepth) => {{
  if (visited >= nodeLimit) {{ truncated = true; return null; }}
  visited += 1;
  const rect = element.getBoundingClientRect();
  const style = getComputedStyle(element);
  const attributes = Object.fromEntries(Array.from(element.attributes).map(attribute => [attribute.name, attribute.value]));
  const record = {{
    path: pathFor(element),
    tag: element.tagName.toLowerCase(),
    id: element.id || null,
    classes: Array.from(element.classList),
    attributes,
    text: clip(element.innerText || element.textContent, textLimit),
    rect: {{x: rect.x, y: rect.y, width: rect.width, height: rect.height}},
    visible: style.display !== 'none' && style.visibility !== 'hidden' && Number(style.opacity) !== 0 && rect.width > 0 && rect.height > 0,
    computed_style: {{display: style.display, visibility: style.visibility, opacity: style.opacity, color: style.color, background_color: style.backgroundColor, font_size: style.fontSize}},
    child_element_count: element.children.length,
    shadow_root: Boolean(element.shadowRoot),
  }};
  if (includeHTML) record.outer_html = clip(element.outerHTML, htmlLimit);
  if (currentDepth < maxDepth) {{
    const children = Array.from(element.children);
    if (pierceShadow && element.shadowRoot) children.push(...element.shadowRoot.querySelectorAll(':scope > *'));
    record.children = children.map(child => visit(child, currentDepth + 1)).filter(Boolean);
  }}
  return record;
}};
const matches = Array.from(document.querySelectorAll(selector));
const roots = [];
for (const element of matches) {{
  const record = visit(element, 0);
  if (record) roots.push(record);
  if (visited >= nodeLimit) break;
}}
return {{url: location.href, title: document.title, selector, matched_count: matches.length, visited_count: visited, truncated, roots}};
}})()"""


def read_ocr(image_path: str, tesseract: str, *, psm: int = 11) -> list[dict[str, Any]]:
    if not Path(tesseract).exists():
        raise UIControlError("Tesseract is unavailable; OCR fallback cannot run")
    result = subprocess.run(
        [tesseract, image_path, "stdout", "--psm", str(psm), "tsv"],
        check=False,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        raise UIControlError("Tesseract failed: " + (result.stderr.strip() or "unknown error"))
    rows: list[dict[str, Any]] = []
    # OCR text is untrusted TSV data and frequently contains bare quote marks
    # from page copy. Treat quotes literally so one glyph cannot make the CSV
    # reader swallow the remaining lines into a single field.
    for row in csv.DictReader(
        io.StringIO(result.stdout), delimiter="\t", quoting=csv.QUOTE_NONE
    ):
        text = (row.get("text") or "").strip()
        if not text:
            continue
        try:
            confidence = float(row.get("conf", -1))
            rows.append(
                {
                    "text": text,
                    "confidence": confidence,
                    "line_key": ":".join(
                        str(row.get(name, ""))
                        for name in ("page_num", "block_num", "par_num", "line_num")
                    ),
                    "word_number": int(row.get("word_num", 0)),
                    "pixel_rect": {
                        "x": int(row["left"]),
                        "y": int(row["top"]),
                        "width": int(row["width"]),
                        "height": int(row["height"]),
                    },
                }
            )
        except (KeyError, TypeError, ValueError):
            continue
    return rows
