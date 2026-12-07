"""The sheet as one labelled picture, to keep or to post next to a LoRA.

Strengths across the top, LoRA files down the side, and above them what was
held fixed (models, seed, sampling, prompt). The PNG carries no metadata —
like the dataset export, nothing in it says where the files live.

What is written on it is chosen per save (``captions``, see CAPTIONS): the
strengths across the top, the LoRA names down the side, the base model, and
the details (title, seed and sampling, prompt, section headings). For
posting, where the prompt is not meant to be read off the picture, keep only
the strengths. ``strength_only`` is the old spelling of that.

``compose_pins`` lays a few chosen pictures (the compare board's pins) side
by side at full size, each captioned with what was chosen.
"""
from __future__ import annotations

import io
import textwrap
from collections.abc import Callable
from dataclasses import dataclass

from PIL import Image, ImageDraw, ImageFont

from . import sheet as sh

CELL_W = 320
#: The whole picture stays under this many pixels: cells shrink to fit
#: (12 tall sheets of 16 rows would otherwise ask for a ~700 MB canvas).
MAX_PIXELS = 60_000_000
MIN_CELL_W = 64
LABEL_W = 230
HEAD_H = 34
PAD = 12
BG = (17, 17, 20)
FG = (235, 235, 235)
DIM = (150, 150, 160)
EMPTY = (40, 40, 46)
ACCENT = (240, 190, 110)

#: What can be written on a saved picture.
CAPTIONS = ("strength", "lora", "model", "details")


def captions_of(captions=None, strength_only: bool = False) -> frozenset[str]:
    """The captions to write: the given ones (unknown names dropped), only the
    strengths for ``strength_only``, else all of them."""
    if captions is not None:
        return frozenset(c for c in captions if c in CAPTIONS)
    return frozenset({"strength"}) if strength_only else frozenset(CAPTIONS)


def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except Exception:  # Pillow without FreeType
        return ImageFont.load_default()


def column_label(col: dict) -> str:
    s = col["strength"]
    if not col["trigger_on"]:
        return f"{s:g} · no trigger"
    return "0 · base" if not s else f"{s:g}"


def row_label(row: dict) -> str:
    if row.get("label"):
        return row["label"]
    name = row["lora"].rsplit("/", 1)[-1]
    return name[:-12] if name.endswith(".safetensors") else name


def _wrap(draw, text: str, font, width: int, max_lines: int) -> list[str]:
    # Rough character budget from the font's average width, then trim.
    avg = max(1.0, draw.textlength("abcdefghijklmnopqrstuvwxyz", font=font) / 26)
    lines = textwrap.wrap(text, width=max(10, int(width / avg))) or [""]
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][: max(0, len(lines[-1]) - 1)] + "…"
    return lines


def _settings(sheet: dict) -> str:
    return (f"seed {sheet['seed']}  ·  {sheet['steps']} steps  ·  cfg {sheet['cfg']:g}"
            f"  ·  {sheet['sampler']}/{sheet['scheduler']}  ·  {sheet['width']}x{sheet['height']}")


def compose(sheet: dict, open_image: Callable[[str], Image.Image | None],
            strength_only: bool = False, captions=None) -> bytes:
    """Build the PNG. ``open_image(sha256)`` returns the picture or None."""
    cap = captions_of(captions, strength_only)
    unet = sheet["models"]["unet"]
    info = f"{unet}  ·  {_settings(sheet)}"
    return _draw(sheet["name"], info, sheet["prompt"], sh.columns(sheet),
                 [_section(sheet, "", sh.grid(sheet))], open_image, cap, sh.file_stem(unet))


def compose_stack(sheets: list[dict], open_image: Callable[[str], Image.Image | None],
                  strength_only: bool = False, captions=None) -> bytes:
    """Several sheets stacked on shared strength columns. The header says what
    they all share; each section's heading says what sets that sheet apart."""
    from . import sheet_compare as cmp

    common, per = cmp.diff_fields(sheets)
    cols = cmp.merged_columns(sheets)
    prompts = {s["prompt"] for s in sheets}
    title = "  |  ".join(dict.fromkeys(s["name"] for s in sheets))
    sections = [_section(s, "  ·  ".join(d) or s["name"], cmp.aligned_grid(s, cols))
                for s, d in zip(sheets, per)]
    models = "  |  ".join(dict.fromkeys(sh.file_stem(s["models"]["unet"]) for s in sheets))
    return _draw(title, "  ·  ".join(common), prompts.pop() if len(prompts) == 1 else "",
                 cols, sections, open_image, captions_of(captions, strength_only), models)


def _section(sheet: dict, heading: str, keys: list[list[str]]) -> dict:
    return {"heading": heading, "rows": sheet["rows"], "keys": keys,
            "renders": sheet.get("renders") or {},
            "ratio": sheet["height"] / sheet["width"]}


SECTION_H = 30


def _cell_width(n_cols: int, sections: list[dict]) -> int:
    """CELL_W, or less when the cells alone would pass MAX_PIXELS."""
    rows_ratio = sum(sec["ratio"] * len(sec["keys"]) for sec in sections)
    area = n_cols * rows_ratio  # cells' area per (cell width)^2
    if area <= 0 or area * CELL_W * CELL_W <= MAX_PIXELS:
        return CELL_W
    return max(MIN_CELL_W, int((MAX_PIXELS / area) ** 0.5))


def _draw(title: str, info: str, prompt: str, cols: list[dict], sections: list[dict],
          open_image: Callable[[str], Image.Image | None], cap: frozenset[str],
          model: str = "") -> bytes:
    big, small = _font(20), _font(15)
    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    cw = _cell_width(len(cols), sections)
    label_w = LABEL_W if "lora" in cap else PAD
    width = label_w + cw * len(cols) + PAD
    details = "details" in cap
    if not details and "model" in cap:
        info, title, prompt = model, "", ""  # the base model alone
    elif not details:
        info, title, prompt = "", "", ""
    title_lines = _wrap(probe, title, big, width - 2 * PAD, 2) if title else []
    info_lines = _wrap(probe, info, small, width - 2 * PAD, 3) if info else []
    prompt_lines = _wrap(probe, prompt, small, width - 2 * PAD, 4) if prompt else []
    written = len(title_lines) + len(info_lines) + len(prompt_lines)
    top = PAD + 26 * len(title_lines) + 20 * (len(info_lines) + len(prompt_lines)) + PAD if written else 0
    head_h = HEAD_H if "strength" in cap else PAD
    for sec in sections:
        sec["cell_h"] = max(1, round(cw * sec["ratio"]))
        sec["heading_lines"] = (_wrap(probe, sec["heading"], small, width - 2 * PAD, 2)
                                if sec["heading"] and details else [])
    body = sum((SECTION_H * bool(sec["heading_lines"]) + 18 * max(0, len(sec["heading_lines"]) - 1))
               + sec["cell_h"] * len(sec["keys"]) for sec in sections)
    height = top + head_h + body + PAD

    out = Image.new("RGB", (width, height), BG)
    d = ImageDraw.Draw(out)
    y = PAD
    for line in title_lines:
        d.text((PAD, y), line, font=big, fill=FG)
        y += 26
    for line in info_lines + prompt_lines:
        d.text((PAD, y), line, font=small, fill=DIM)
        y += 20

    if "strength" in cap:
        for ci, col in enumerate(cols):
            x = label_w + ci * cw
            d.text((x + cw // 2, top + HEAD_H // 2), column_label(col), font=big, fill=FG,
                   anchor="mm")

    y0 = top + head_h
    for sec in sections:
        if sec["heading_lines"]:
            d.line((PAD, y0 + 4, width - PAD, y0 + 4), fill=EMPTY, width=1)
            hy = y0 + 9
            for line in sec["heading_lines"]:
                d.text((PAD, hy), line, font=small, fill=ACCENT)
                hy += 18
            y0 += SECTION_H + 18 * (len(sec["heading_lines"]) - 1)
        cell_h = sec["cell_h"]
        for row, row_keys in zip(sec["rows"], sec["keys"]):
            _draw_row(d, out, probe, row, row_keys, sec["renders"], y0, cell_h, open_image,
                      big, small, cw, label_w)
            y0 += cell_h

    buf = io.BytesIO()
    out.save(buf, format="PNG", optimize=False, compress_level=6)
    return buf.getvalue()


def _draw_row(d, out, probe, row, row_keys, renders, y0, cell_h, open_image, big, small,
              cw=CELL_W, label_w=LABEL_W):
    label = _wrap(probe, row_label(row), big, LABEL_W - 2 * PAD, 3) if label_w == LABEL_W else []
    ty = y0 + PAD
    for line in label:
        d.text((PAD, ty), line, font=big, fill=FG)
        ty += 24
    if label and row.get("trigger"):
        for line in _wrap(probe, row["trigger"], small, LABEL_W - 2 * PAD, 2):
            d.text((PAD, ty + 4), line, font=small, fill=DIM)
            ty += 19
    for ci, key in enumerate(row_keys):
        x0 = label_w + ci * cw
        if not key:  # this sheet has no such column
            continue
        r = renders.get(key) or {}
        im = open_image(r["sha256"]) if r.get("sha256") else None
        if im is None:
            d.rectangle((x0 + 2, y0 + 2, x0 + cw - 3, y0 + cell_h - 3), fill=EMPTY)
            mark = "error" if r.get("status") == sh.ERROR else "—"
            d.text((x0 + cw // 2, y0 + cell_h // 2), mark, font=small, fill=DIM, anchor="mm")
            continue
        with im:
            tile = im.convert("RGB").resize((cw - 4, cell_h - 4), Image.LANCZOS)
        out.paste(tile, (x0 + 2, y0 + 2))


# ── Pinned pictures ───────────────────────────────────────────────────────────

#: Pinned pictures are laid out at their own size, down to this height when
#: several would pass MAX_PIXELS together.
PIN_GAP = 16
SEP = "  ·  "


def _wrap_parts(draw, text: str, font, width: int) -> list[str]:
    """Wrap a ``a · b · c`` caption between its parts, never inside one
    unless a part alone is too wide."""
    lines: list[str] = []
    for part in text.split(SEP):
        if lines and draw.textlength(lines[-1] + SEP + part, font=font) <= width:
            lines[-1] += SEP + part
        else:
            lines.append(part)
    out: list[str] = []
    for line in lines:
        out += _wrap(draw, line, font, width, 2) if draw.textlength(line, font=font) > width else [line]
    return out


def pin_caption(sheet: dict, key: str, cap: frozenset[str]) -> list[str]:
    """What is written above one pinned picture: LoRA · strength · model, then
    the settings when the details are on."""
    r = (sheet.get("renders") or {}).get(key) or {}
    parts: list[str] = []
    if "lora" in cap:
        lora = r.get("lora", "")
        row = next((row for row in sheet["rows"] if row["lora"] == lora), None)
        parts.append(row_label(row) if row else (sh.file_stem(lora) if lora else "base"))
    if "strength" in cap and r:
        parts.append(column_label({"strength": r.get("strength", 0.0),
                                   "trigger_on": r.get("trigger_on", True)}))
    if "model" in cap:
        parts.append(sh.file_stem(sheet["models"]["unet"]))
    lines = [SEP.join(parts)] if parts else []
    if "details" in cap:
        lines.append(_settings(sheet))
    return lines


def compose_pins(items: list[tuple[dict, str]], open_image: Callable[[str], Image.Image | None],
                 captions=None) -> bytes:
    """The chosen pictures side by side, each at its own size (scaled to one
    height), captioned above. The shared prompt goes on top with the details."""
    cap = captions_of(captions)
    pics: list[Pic] = []
    for sheet, key in items:
        r = (sheet.get("renders") or {}).get(key) or {}
        im = open_image(r["sha256"]) if r.get("sha256") else None
        pics.append(Pic(im, sheet["width"] / sheet["height"], sheet["height"],
                        pin_caption(sheet, key, cap), sheet["prompt"]))
    return compose_side_by_side(pics, "details" in cap)


@dataclass
class Pic:
    """One picture of a side-by-side PNG: the image (None when it cannot be
    read: an empty box of ``ratio`` is drawn), the caption lines written above
    it (the first one large), and its prompt."""
    image: Image.Image | None
    ratio: float
    height: int
    lines: list[str]
    prompt: str = ""


def compose_side_by_side(pics: list[Pic], with_prompt: bool) -> bytes:
    """Pictures side by side, scaled to one height, captioned above. With
    ``with_prompt`` and one prompt shared by all, that prompt goes on top."""
    try:
        h = min((p.image.height for p in pics if p.image), default=0) or \
            min(p.height for p in pics)
        ratios = [(p.image.width / p.image.height) if p.image else p.ratio for p in pics]
        h = min(h, int((MAX_PIXELS / max(sum(ratios), 0.01)) ** 0.5))
        widths = [max(1, round(h * ratio)) for ratio in ratios]
        size = max(18, h // 48)
        big, small = _font(size), _font(max(14, size * 3 // 4))
        probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
        width = PAD * 2 + sum(widths) + PIN_GAP * (len(pics) - 1)

        prompts = {p.prompt for p in pics}
        prompt_lines = (_wrap(probe, prompts.pop(), small, width - 2 * PAD, 4)
                        if with_prompt and len(prompts) == 1 and next(iter(prompts), "") else [])
        line_h, small_h = size + 8, size * 3 // 4 + 8
        top = PAD + small_h * len(prompt_lines) + (PAD if prompt_lines else 0)
        wrapped = [[_wrap_parts(probe, line, big if i == 0 else small, w)
                    for i, line in enumerate(p.lines)] for p, w in zip(pics, widths)]
        cap_h = max((sum((line_h if i == 0 else small_h) * len(ls) for i, ls in enumerate(c))
                     for c in wrapped), default=0)
        cap_h += 6 if cap_h else 0
        height = top + cap_h + h + PAD

        out = Image.new("RGB", (width, height), BG)
        d = ImageDraw.Draw(out)
        y = PAD
        for line in prompt_lines:
            d.text((PAD, y), line, font=small, fill=DIM)
            y += small_h
        x = PAD
        for p, w, c in zip(pics, widths, wrapped):
            ty = top
            for i, ls in enumerate(c):
                for line in ls:
                    d.text((x, ty), line, font=big if i == 0 else small, fill=ACCENT if i == 0 else DIM)
                    ty += line_h if i == 0 else small_h
            if p.image is None:
                d.rectangle((x, top + cap_h, x + w - 1, top + cap_h + h - 1), fill=EMPTY)
            else:
                out.paste(p.image.convert("RGB").resize((w, h), Image.LANCZOS), (x, top + cap_h))
            x += w + PIN_GAP
    finally:
        for p in pics:
            if p.image is not None:
                p.image.close()
    buf = io.BytesIO()
    out.save(buf, format="PNG", optimize=False, compress_level=6)
    return buf.getvalue()
