"""Render a Status into an image sized for the panel."""

from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont

from .config import RGB, DisplayConfig
from .status import Status, StatusKind

_FONT = ImageFont.load_default_imagefont()
LETTER_GAP = 1
SPACE_WIDTH = 3


@dataclass(frozen=True)
class RenderedImage:
    data: bytes
    extension: str  # file suffix pypixelcolor uses to detect the format, e.g. ".png"


def format_until(until: datetime, tz: ZoneInfo, time_format: str) -> str:
    """Format the end of a busy run, e.g. "til 8:00" (12h) or "til 20:00" (24h)."""
    local = until.astimezone(tz)
    hour = local.hour if time_format == "24h" else (local.hour % 12 or 12)
    return f"til {hour}:{local.minute:02d}"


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

    Text is enlarged to fill the panel where it fits; text wider than the
    panel is clipped, never an error.
    """
    lines, color = _lines(status, display, height)
    out = io.BytesIO()
    _colorize(_layout_mask(lines, width, height), color).save(out, format="PNG")
    return RenderedImage(out.getvalue(), ".png")
