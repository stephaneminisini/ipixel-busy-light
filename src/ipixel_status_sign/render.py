"""Render a Status into an image sized for the panel."""

from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont

from .config import RGB, DisplayConfig
from .status import Status, StatusKind

PULSE_LEVELS = (0.4, 0.55, 0.7, 0.85, 1.0, 0.85, 0.7, 0.55)
PULSE_FRAME_MS = 150
_FONT = ImageFont.load_default_imagefont()


@dataclass(frozen=True)
class RenderedImage:
    data: bytes
    extension: str  # ".gif" | ".png"


def format_until(until: datetime, tz: ZoneInfo, time_format: str) -> str:
    """Format the end of a busy run, e.g. "til 8:00" (12h) or "til 20:00" (24h)."""
    local = until.astimezone(tz)
    hour = local.hour if time_format == "24h" else (local.hour % 12 or 12)
    return f"til {hour}:{local.minute:02d}"


def _text_mask(text: str) -> Image.Image:
    """Return a 1-bit image cropped to the ink of text."""
    left, top, right, bottom = _FONT.getbbox(text)
    canvas = Image.new("1", (max(right - left, 1), max(bottom - top, 1)))
    ImageDraw.Draw(canvas).text((-left, -top), text, font=_FONT, fill=1)
    ink = canvas.getbbox()
    return canvas.crop(ink) if ink else canvas


def _layout_mask(lines: list[str], width: int, height: int) -> Image.Image:
    """Center each line horizontally and within an equal-height band; clip overflow."""
    mask = Image.new("1", (width, height))
    band = height // len(lines)
    for index, line in enumerate(lines):
        glyphs = _text_mask(line)
        x = (width - glyphs.width) // 2
        y = index * band + (band - glyphs.height) // 2
        mask.paste(glyphs, (x, y))
    return mask


def _frame(mask: Image.Image, color: RGB, level: float = 1.0) -> Image.Image:
    frame = Image.new("P", mask.size, 0)
    scaled = tuple(round(c * level) for c in color)
    frame.putpalette([0, 0, 0, *scaled])
    frame.paste(1, mask=mask)
    return frame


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
    """Render status for a width x height panel.

    BUSY is an animated GIF that pulses; FOCUS and FREE are static PNGs.
    Text wider than the panel is clipped, never an error.
    """
    lines, color = _lines(status, display, height)
    mask = _layout_mask(lines, width, height)
    out = io.BytesIO()
    if status.kind == StatusKind.BUSY:
        frames = [_frame(mask, color, level) for level in PULSE_LEVELS]
        frames[0].save(
            out,
            format="GIF",
            save_all=True,
            append_images=frames[1:],
            duration=PULSE_FRAME_MS,
            loop=0,
            optimize=False,
        )
        return RenderedImage(out.getvalue(), ".gif")
    _frame(mask, color).convert("RGB").save(out, format="PNG")
    return RenderedImage(out.getvalue(), ".png")
