# Panel rotation: design

**Date:** 2026-12-23
**Size:** small change

## Intent

The owner needs to mount the panel with its power cable on the left instead
of the right, which means hanging it upside down. They also want the option
of standing the panel on its side. The sign must stay readable in every
mounting, from any iPixel panel, whatever side its cable is on.

## Goals

- One new required setting, `PANEL_ROTATION`, set to `0`, `90`, `180` or `270`:
  how far the panel is turned clockwise from its normal position, seen from
  the front.
- At `0` and `180` the layout is today's: the word on top, with "til 8:00"
  under BUSY on panels at least 16 rows tall. At `180` the image is turned
  upside down to match the panel.
- At `90` and `270` the panel is taller than it is wide (16 x 64 for the
  tested panel). The letters are stacked top to bottom, each one upright,
  and the image is turned to match the panel.

## Non-goals

- Sideways text that you tilt your head to read. It was considered and
  rejected.
- The end time ("til 8:00") in stacked mode. BUSY already takes 54 of the
  64 rows at double size.
- A rotation setting on the panel itself. The panel has none, so the
  service turns the image before sending it.

## Anti-goals

- A default value. Like every other setting, `PANEL_ROTATION` is required.
  If it is missing or not one of the four values, the service refuses to
  start and names it alongside any other problems.
- Values named after the cable position (`cable_left` and so on). They would
  be wrong for panels whose cable is on another side.

## Approaches

1. **One setting in degrees (picked).** The layout follows from the shape:
   normal at 0 and 180, stacked at 90 and 270. It is one setting and works
   for any panel.
2. Two settings: rotation, plus a separate stacked or sideways choice. That
   adds an extra required setting for a layout the owner doesn't want.
3. Values named after the cable position. These read well for the tested
   panel but are wrong for others.

## Stacked layout (90 and 270)

- Capital letters in the built-in font are about 6 x 6 pixels. On a
  16-wide panel they are drawn at double size, 12 x 12, centred across the
  width.
- Letters are separated by a 2-pixel gap. If the word fits at the larger
  size only with a 1-pixel gap, the gap is 1 pixel. This is what lets FOCUS
  (5 letters: 60 rows plus 4 gaps) fit in 64 rows at double size.
- The stack is centred top to bottom.
- A space in the text becomes an empty gap. Text that still doesn't fit is
  drawn at the largest size that fits; if it doesn't fit even at normal
  size, it is cut off. This is today's rule for text that's too wide.

## Rotation direction

The value is how far the panel is turned clockwise, seen from the front.
For the tested panel, whose cable is on the right at `0`:

| `PANEL_ROTATION` | Cable is on the | Layout |
|---|---|---|
| `0` | right | normal |
| `90` | bottom | stacked |
| `180` | left | normal, image turned upside down |
| `270` | top | stacked |

## Constraints

- The size the panel reports (64 x 16) stays the source of truth. At 90 and
  270 the text is laid out for the swapped size (16 x 64), then turned back
  to 64 x 16 before sending.
- The service still sends only when the image changes. Changing
  `PANEL_ROTATION` needs a service restart, like any other setting.
- `.env.example`, the README settings table and the README hardware notes
  are updated. Existing installs must add `PANEL_ROTATION` before
  upgrading, or the service refuses to start. The README says so.

## Left to the builder

- Whether the image is turned with Pillow's transpose or rotate. It must be
  exact, with no resampling.
- Test shapes: every rotation; the BUSY, FOCUS and FREE stacked fits; the
  1-pixel gap fallback; the config error for a missing or invalid value.
- A check on the real panel at 180, and at 90 or 270, with the owner
  watching.
