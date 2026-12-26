"""Render a Status or a custom message into an image sized for the panel."""

from __future__ import annotations

import io
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont

from .config import RGB, DisplayConfig
from .status import Status, StatusKind

_FONT = ImageFont.load_default_imagefont()
LETTER_GAP = 1
SPACE_WIDTH = 3
STACKED_ROTATIONS = (90, 270)
SCROLL_STEP_PX = 2
SCROLL_FRAME_MS = 130
# Measured on a 64x16 panel: 15.7 KB animations play, 17.8 KB ones freeze.
MAX_ANIMATION_BYTES = 16_000
# Pillow's transposes turn counterclockwise, undoing the panel's clockwise turn.
_TO_PANEL = {
    90: Image.Transpose.ROTATE_90,
    180: Image.Transpose.ROTATE_180,
    270: Image.Transpose.ROTATE_270,
}


class MessageTooLong(Exception):
    """Raised when a scrolling message is too big an animation for the panel."""


@dataclass(frozen=True)
class RenderedImage:
    data: bytes
    extension: str  # file suffix pypixelcolor uses to detect the format, e.g. ".png"


def format_clock(instant: datetime, tz: ZoneInfo, time_format: str) -> str:
    """Format a local time, e.g. "8:00" (12h) or "20:00" (24h)."""
    local = instant.astimezone(tz)
    hour = local.hour if time_format == "24h" else (local.hour % 12 or 12)
    return f"{hour}:{local.minute:02d}"


def format_until(until: datetime, tz: ZoneInfo, time_format: str) -> str:
    """Format the end of a busy run, e.g. "til 8:00" (12h) or "til 20:00" (24h)."""
    return f"til {format_clock(until, tz, time_format)}"


def _glyph(char: str, line_height: int) -> Image.Image:
    """Draw one character at full line height, cropped to its inked columns."""
    left, _, right, _ = _FONT.getbbox(char)
    canvas = Image.new("1", (max(right - left, 1), line_height))
    ImageDraw.Draw(canvas).text((-left, 0), char, font=_FONT, fill=1)
    ink = canvas.getbbox()
    if ink is None:
        return Image.new("1", (SPACE_WIDTH, line_height))
    return canvas.crop((ink[0], 0, ink[2], line_height))


def _text_mask(text: str) -> Image.Image:
    """Return a 1-bit image of text with LETTER_GAP blank columns between letters,
    cropped to its ink."""
    line_height = _FONT.getbbox("Ag")[3]
    glyphs = [_glyph(char, line_height) for char in text] or [Image.new("1", (1, 1))]
    width = sum(g.width for g in glyphs) + LETTER_GAP * (len(glyphs) - 1)
    canvas = Image.new("1", (max(width, 1), line_height))
    x = 0
    for glyph in glyphs:
        canvas.paste(glyph, (x, 0))
        x += glyph.width + LETTER_GAP
    ink = canvas.getbbox()
    return canvas.crop(ink) if ink else canvas


def _scale_to_fit(glyphs: Image.Image, width: int, height: int) -> Image.Image:
    """Enlarge by the largest whole factor that still fits; never shrink."""
    factor = max(1, min(width // glyphs.width, height // glyphs.height))
    if factor == 1:
        return glyphs
    size = (glyphs.width * factor, glyphs.height * factor)
    return glyphs.resize(size, Image.Resampling.NEAREST)


def _layout_mask(lines: list[str], width: int, height: int) -> Image.Image:
    """Scale each line up to fill its band, center it, and clip any overflow."""
    mask = Image.new("1", (width, height))
    band = height // len(lines)
    for index, line in enumerate(lines):
        glyphs = _scale_to_fit(_text_mask(line), width, band)
        x = (width - glyphs.width) // 2
        y = index * band + (band - glyphs.height) // 2
        mask.paste(glyphs, (x, y))
    return mask


def _stacked_glyphs(text: str) -> list[Image.Image]:
    """One glyph per character, cropped to the rows any character inks so
    mixed case stays aligned. A space is a blank slot SPACE_WIDTH rows tall."""
    line_height = _FONT.getbbox("Ag")[3]
    glyphs = [_glyph(char, line_height) for char in text]
    boxes = [g.getbbox() for g in glyphs]
    inked = [box for box in boxes if box is not None]
    if not inked:
        return [Image.new("1", (1, SPACE_WIDTH)) for _ in glyphs]
    top, bottom = min(box[1] for box in inked), max(box[3] for box in inked)
    return [
        g.crop((0, top, g.width, bottom)) if box else Image.new("1", (1, SPACE_WIDTH))
        for g, box in zip(glyphs, boxes, strict=True)
    ]


def _stacked_fit(glyphs: list[Image.Image], width: int, height: int) -> tuple[int, int]:
    """Largest whole factor, then the widest gap (LETTER_GAP scaled, else 1),
    at which the stack fits; (1, 1) when nothing fits."""
    widest = max(g.width for g in glyphs)
    total = sum(g.height for g in glyphs)
    for factor in range(max(1, width // widest), 0, -1):
        for gap in (LETTER_GAP * factor, 1):
            if widest * factor <= width and total * factor + gap * (len(glyphs) - 1) <= height:
                return factor, gap
    return 1, 1


def _stacked_mask(text: str, width: int, height: int) -> Image.Image:
    """Stack the letters of text top to bottom, each upright, centred, clipped."""
    glyphs = _stacked_glyphs(text)
    factor, gap = _stacked_fit(glyphs, width, height)
    scaled = [
        g.resize((g.width * factor, g.height * factor), Image.Resampling.NEAREST) for g in glyphs
    ]
    mask = Image.new("1", (width, height))
    y = (height - sum(g.height for g in scaled) - gap * (len(scaled) - 1)) // 2
    for glyph in scaled:
        mask.paste(glyph, ((width - glyph.width) // 2, y))
        y += glyph.height + gap
    return mask


def _to_panel(image: Image.Image, rotation: int) -> Image.Image:
    """Turn an image drawn for the viewer into the panel's own frame."""
    transpose = _TO_PANEL.get(rotation)
    return image if transpose is None else image.transpose(transpose)


def _colorize(mask: Image.Image, color: RGB) -> Image.Image:
    image = Image.new("RGB", mask.size, (0, 0, 0))
    image.paste(color, mask=mask)
    return image


def _lines(status: Status, display: DisplayConfig, height: int) -> tuple[list[str], RGB]:
    if status.kind == StatusKind.BUSY:
        lines = [display.busy_text]
        if status.until is not None and height >= 16:
            lines.append(format_until(status.until, display.timezone, display.time_format))
        return lines, display.busy_color
    if status.kind == StatusKind.FOCUS:
        return [display.focus_text], display.focus_color
    return [display.free_text], display.free_color


def render_status(status: Status, display: DisplayConfig, width: int, height: int) -> RenderedImage:
    """Render status as a static PNG for a width x height panel.

    width and height are the size the panel reports. The text is laid out for
    the viewer, then turned by display.rotation (degrees the panel is turned
    clockwise). At 90 and 270 the letters are stacked top to bottom with no
    end-time line. Text is enlarged to fill the space where it fits; text
    that does not fit is clipped, never an error.
    """
    lines, color = _lines(status, display, height)
    return _render_still(lines, color, display, width, height)


def _render_still(
    lines: list[str], color: RGB, display: DisplayConfig, width: int, height: int
) -> RenderedImage:
    if display.rotation in STACKED_ROTATIONS:
        mask = _stacked_mask(lines[0], height, width)
    else:
        mask = _layout_mask(lines, width, height)
    out = io.BytesIO()
    _to_panel(_colorize(mask, color), display.rotation).save(out, format="PNG")
    return RenderedImage(out.getvalue(), ".png")


def _stacked_length(text: str) -> int:
    """Height of the letters stacked at normal size."""
    glyphs = _stacked_glyphs(text)
    return sum(g.height for g in glyphs) + LETTER_GAP * (len(glyphs) - 1)


def message_fits(text: str, display: DisplayConfig, width: int, height: int) -> bool:
    """Return True if text fits, at normal size, along the way it reads on the panel."""
    if display.rotation in STACKED_ROTATIONS:
        return _stacked_length(text) <= width
    return _text_mask(text).width <= width


def _scroll_masks(
    text: str, display: DisplayConfig, width: int, height: int
) -> Iterator[Image.Image]:
    """Yield each step, as the viewer sees it, of text crossing the panel: right to
    left, or bottom to top when stacked. It starts just off the edge it enters from."""
    if display.rotation in STACKED_ROTATIONS:
        view = (height, width)
        length = _stacked_length(text)
        ink = _stacked_mask(text, view[0], length)
        start, step = (0, view[1]), (0, SCROLL_STEP_PX)
        travel = length + view[1]
    else:
        view = (width, height)
        ink = _text_mask(text)
        start, step = (width, (height - ink.height) // 2), (SCROLL_STEP_PX, 0)
        travel = ink.width + width
    for index in range(-(-travel // SCROLL_STEP_PX)):
        mask = Image.new("1", view)
        mask.paste(ink, (start[0] - index * step[0], start[1] - index * step[1]))
        yield mask


def render_message(
    text: str, color: RGB, display: DisplayConfig, width: int, height: int
) -> RenderedImage:
    """Render a custom message for a width x height panel.

    A message that fits is a still PNG, enlarged and centred like a status; a
    longer one is a GIF that scrolls in a loop. Both are turned by
    display.rotation, as in render_status.

    Raises:
        MessageTooLong: If the animation is bigger than the panel can play.
    """
    if message_fits(text, display, width, height):
        return _render_still([text], color, display, width, height)
    frames = [
        _to_panel(_colorize(mask, color), display.rotation).convert(
            "P", palette=Image.Palette.ADAPTIVE, colors=4
        )
        for mask in _scroll_masks(text, display, width, height)
    ]
    out = io.BytesIO()
    frames[0].save(
        out,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=SCROLL_FRAME_MS,
        loop=0,
    )
    if out.tell() > MAX_ANIMATION_BYTES:
        raise MessageTooLong(f"{out.tell()} bytes, limit {MAX_ANIMATION_BYTES}")
    return RenderedImage(out.getvalue(), ".gif")
