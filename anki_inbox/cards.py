"""Turn the cards Claude drafts into Anki note fields: text formatting, SVG clean-up, tags."""
from __future__ import annotations

import datetime as dt
import hashlib
import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

KINDS = ("concept", "fact", "visual")
MAX_TEXT = 4000
MAX_SVG = 300_000


class CardError(ValueError):
    """A drafted card can't be turned into a note."""


@dataclass
class Media:
    filename: str
    svg: str


@dataclass
class Note:
    fields: dict
    tags: list
    media: list = field(default_factory=list)

    @property
    def front(self) -> str:
        return self.fields["Front"]


# --- text -----------------------------------------------------------------

_PLACEHOLDER = "\x00{}\x00"
_DISPLAY_DOLLARS = re.compile(r"\$\$(.+?)\$\$", re.S)
# Pandoc's rule: no space just inside the dollars, and no digit right after the closing one,
# so "$5 and $10" stays text.
_INLINE_DOLLARS = re.compile(r"(?<![\\$\w])\$(?=\S)([^$\n]+?)(?<=\S)\$(?![\d$])")
_MATH = re.compile(r"\\\(.+?\\\)|\\\[.+?\\\]", re.S)
_CODE = re.compile(r"`([^`\n]+)`")
_ALLOWED_TAG = re.compile(r"&lt;(/?)(b|i|u|em|strong|code|sub|sup)&gt;")


def format_text(text: str) -> str:
    """Escape text for an Anki field, keeping a little markdown, simple tags and MathJax."""
    s = str(text or "").replace("\x00", "").strip()
    if len(s) > MAX_TEXT:
        raise CardError(f"text is longer than {MAX_TEXT} characters")

    kept = []

    def keep(fragment: str) -> str:
        kept.append(fragment)
        return _PLACEHOLDER.format(len(kept) - 1)

    # Code first, so "$HOME" or "**kwargs" inside backticks is left alone.
    s = _CODE.sub(lambda m: keep("<code>" + html.escape(m.group(1), quote=False) + "</code>"), s)
    s = _DISPLAY_DOLLARS.sub(lambda m: r"\[" + m.group(1) + r"\]", s)
    s = _INLINE_DOLLARS.sub(lambda m: r"\(" + m.group(1) + r"\)", s)
    s = _MATH.sub(lambda m: keep(html.escape(m.group(0), quote=False)), s)
    s = html.escape(s, quote=False)
    s = _ALLOWED_TAG.sub(r"<\1\2>", s)
    s = re.sub(r"&lt;br\s*/?&gt;", "<br>", s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"(?<![\w*])\*(?=\S)(.+?)(?<=\S)\*(?![\w*])", r"<i>\1</i>", s)
    s = s.replace("\n", "<br>")
    while "\x00" in s:  # kept fragments can themselves contain placeholders
        s = re.sub("\x00(\\d+)\x00", lambda m: kept[int(m.group(1))], s)
    return s


def plain(field_html: str) -> str:
    """Field HTML to plain text, for searching and comparing cards."""
    text = re.sub(r"<[^>]+>", " ", field_html or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def normalize(field_html: str) -> str:
    """Plain text reduced to lowercase words, so trivial differences don't hide duplicates."""
    return " ".join(re.findall(r"[a-z0-9]+", plain(field_html).lower()))


# --- SVG ------------------------------------------------------------------

def clean_svg(svg: str) -> str:
    """Return a standalone SVG that renders inside an <img>, or raise CardError."""
    m = re.search(r"<svg\b.*</svg\s*>", svg or "", re.S | re.I)
    if not m:
        raise CardError("an SVG must contain a complete <svg>...</svg> element")
    s = m.group(0)
    if len(s) > MAX_SVG:
        raise CardError(f"the SVG is larger than {MAX_SVG // 1000} kB")
    # An <img> never runs scripts, but there's no reason to keep them either.
    s = re.sub(r"<script\b.*?</script\s*>", "", s, flags=re.S | re.I)
    s = re.sub(r"<foreignObject\b.*?</foreignObject\s*>", "", s, flags=re.S | re.I)
    s = re.sub(r"\son[a-z]+\s*=\s*(\"[^\"]*\"|'[^']*')", "", s, flags=re.I)
    s = s.replace("&nbsp;", "&#160;")

    root = re.match(r"<svg\b[^>]*>", s, re.I).group(0)
    new_root = root
    if not re.search(r"\sxmlns\s*=", root):
        new_root = new_root.replace("<svg", '<svg xmlns="http://www.w3.org/2000/svg"', 1)
    if "xlink:" in s and "xmlns:xlink" not in root:
        new_root = new_root.replace("<svg", '<svg xmlns:xlink="http://www.w3.org/1999/xlink"', 1)
    if not re.search(r"\sviewBox\s*=", root, re.I):
        width, height = _attr(root, "width"), _attr(root, "height")
        if width and height:
            new_root = new_root.replace("<svg", f'<svg viewBox="0 0 {width} {height}"', 1)
    s = new_root + s[len(root):]

    try:
        ET.fromstring(s)
    except ET.ParseError as e:
        raise CardError(f"the SVG isn't well-formed XML ({e})") from e
    return s


def _attr(tag: str, name: str):
    m = re.search(rf'\s{name}\s*=\s*["\']\s*([\d.]+)(?:px)?\s*["\']', tag)
    return m.group(1) if m else None


def _svg_media(svg: str) -> Media:
    clean = clean_svg(svg)
    digest = hashlib.sha1(clean.encode("utf-8")).hexdigest()[:16]
    return Media(filename=f"claude-{digest}.svg", svg=clean)


# --- notes ----------------------------------------------------------------

def build_note(card: dict, source: str, today: dt.date, app: str = "") -> Note:
    """Validate one drafted card and turn it into note fields, tags and media. `app` is the
    client that saved it (e.g. claude-ai, antigravity), recorded as an app:: tag."""
    if not isinstance(card, dict):
        raise CardError("each card must be an object")
    kind = str(card.get("kind") or "").strip().lower()
    if kind not in KINDS:
        raise CardError(f"kind must be one of {', '.join(KINDS)}")
    front, back = format_text(card.get("front", "")), format_text(card.get("back", ""))
    if not front:
        raise CardError("front is empty")
    if not back and not card.get("back_svg"):
        raise CardError("back is empty")

    media, images = [], {}
    for key, field_name in (("front_svg", "Front Image"), ("back_svg", "Back Image")):
        if card.get(key):
            item = _svg_media(card[key])
            media.append(item)
            images[field_name] = f'<img src="{item.filename}">'
    if kind == "visual" and not media:
        raise CardError("a visual card needs front_svg or back_svg")

    stamp = f"{today.day} {today:%b %Y}"
    origin = html.escape((source or "").strip()[:200], quote=False)
    tags = ["claude", f"claude::{kind}"] + _clean_tags(card.get("tags") or [])
    tags += [f"app::{name}" for name in _clean_tags([app.replace(":", "")]) if app]
    return Note(
        fields={
            "Front": front,
            "Back": back,
            "Front Image": images.get("Front Image", ""),
            "Back Image": images.get("Back Image", ""),
            "Context": format_text(card.get("context", "")),
            "Source": f"{origin} · {stamp}" if origin else stamp,
        },
        tags=list(dict.fromkeys(tags)),
        media=media,
    )


def _clean_tags(tags) -> list:
    if isinstance(tags, str):
        tags = [tags]
    cleaned = []
    for tag in tags[:5]:
        tag = re.sub(r"\s+", "_", str(tag).strip().lower())
        tag = re.sub(r"[^a-z0-9_:\-]", "", tag)
        if tag:
            cleaned.append(tag[:40])
    return cleaned
