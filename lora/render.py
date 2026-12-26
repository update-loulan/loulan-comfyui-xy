"""Caption original images and stream LoRA weight × sampling pair comparisons."""

from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from itertools import groupby
from math import ceil
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


MAX_GRID_PIXELS = 12_000_000
BG, PANEL, MATTE = "#10151C", "#1C2530", "#161D26"
TEXT, MUTED, TEAL, GOLD, RED = "#F1F6FC", "#BBC9D9", "#79E0D1", "#F3C382", "#FC9F99"
TINTS = (TEAL, "#A7C8FF", "#D5B8FF", "#ABDDA4")


@lru_cache(maxsize=1)
def _typeface():
    for name in ("msyh.ttc", "NotoSansCJK-Regular.ttc", "NotoSansSC-VF.ttf",
                 "PingFang.ttc", "Deng.ttf", "wqy-zenhei.ttc", "DejaVuSans.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(name, 16).path, name not in ("DejaVuSans.ttf", "arial.ttf")
        except OSError:
            pass
    return None, False


@lru_cache(maxsize=48)
def _font(size):
    path, _ = _typeface()
    if path:
        return ImageFont.truetype(path, size)
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow before 10.1
        return ImageFont.load_default()


def _label(cn, en):
    return cn if _typeface()[1] else en


@lru_cache(maxsize=4096)
def _bounds(text, size):
    return _font(size).getbbox(text)


def _width(text, size):
    left, _, right, _ = _bounds(text, size)
    return right - left


def _lines(text, size, width, color):
    """Measure text in pixels, including unbroken filenames and wide CJK glyphs."""
    text = " ".join(text.splitlines()).strip()
    while text:
        end = len(text)
        if _width(text, size) > width:
            lo, hi = 1, end
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if _width(text[:mid], size) <= width:
                    lo = mid
                else:
                    hi = mid - 1
            end = lo
            split = max(text.rfind(sep, 0, end) + 1 for sep in (" ", "/", "_", "-"))
            if split >= end * .55:
                end = split
        yield text[:end].rstrip(), size, color
        text = text[end:].lstrip()


def _line_height(line):
    text, size, _ = line
    _, top, _, bottom = _bounds(text, size)
    return max(ceil(size * 1.42), bottom - top + 2)


def _height(lines):
    return sum(map(_line_height, lines))


def _write(draw, x, y, lines, *, center=False):
    for line in lines:
        text, size, color = line
        left, top, _, bottom = _bounds(text, size)
        height = _line_height(line)
        offset = _width(text, size) // 2 if center else 0
        draw.text((x - left - offset, y + (height - bottom + top) // 2 - top),
                  text, font=_font(size), fill=color)
        y += height


def _group_lines(row, width, size, color, *, page_space=0, pair=""):
    """Keep a long seed intact on narrow sheets. Only the first line shares the page number."""
    prompt = f"{_label('提示词', 'Prompt')} {int(row['prompt_index']):02d}"
    seed = f"Seed {row['seed']}"
    title = f"{prompt}   /   {seed}"
    if pair and _width(f"{title}     ·     {pair}", size) <= width - page_space:
        yield f"{title}     ·     {pair}", size, color
        return
    if _width(title, size) <= width - page_space:
        yield title, size, color
    else:
        yield from _lines(prompt, size, width - page_space, color)
        seed_size = size
        while seed_size > 10 and _width(seed, seed_size) > width:
            seed_size -= 1
        yield from _lines(seed, seed_size, width, color)
    yield from _lines(pair, size, width, color)


def _name(row):
    return row["lora"].replace("\\", "/").removesuffix(".safetensors") or _label("基准图", "Baseline")


def _pair(row):
    return "  /  ".join(filter(None, (row.get("sampler"), row.get("scheduler"))))


def _weight(value):
    # Preserve small decimal steps without scientific notation.
    return f"{float(value):.6f}".rstrip("0").rstrip(".")


def _stats(row, width, size, color):
    patched = bool(row["lora"]) and row.get("status") == "ok"
    model = "—" if patched and row.get("model_patches") == 0 else _weight(row["weight"])
    clip = "—" if patched and row.get("clip_patches") == 0 else _weight(row["clip_weight"])
    stats = [f"MODEL {model}", f"CLIP {clip}"]
    if row.get("seconds") is not None:
        stats.append(f"{row['seconds']:.2f} s")
    # Wrap between fields to keep numbers beside their units.
    line = stats[0]
    for value in stats[1:]:
        if _width(line + "  ·  " + value, size) > width:
            yield from _lines(line, size, width, color)
            line = value
        else:
            line += "  ·  " + value
    yield from _lines(line, size, width, color)


def annotate(image: Image.Image, row: dict) -> Image.Image:
    """Leave the full original RGB rectangle intact above the caption."""
    width, height = image.size
    size = max(12, min(36, width // 28))
    pad = max(4, size * 2 // 3)
    detail, space = max(11, round(size * .82)), max(1, width - 2 * pad)
    lines = list(_lines(_name(row), size, space, TEXT))
    lines.extend(_stats(row, space, detail, TEAL if row["lora"] else GOLD))
    lines.extend(_lines(_pair(row), detail, space, TEXT))
    lines.extend(_group_lines(row, space, detail, MUTED))
    result = Image.new("RGB", (width, height + _height(lines) + 2 * pad), PANEL)
    result.paste(image, (0, 0))
    _write(ImageDraw.Draw(result), pad, height + pad, lines)
    return result


def _span(count, limit):
    """Balance strips to avoid leaving a single item on the last one."""
    return ceil(count / ceil(count / limit))


def _matrices(rows, columns):
    """Reassemble the axes independently of sampling order, including legacy rows."""
    groups = {}
    for row in rows:
        groups.setdefault((row["prompt_index"], row["seed"]), []).append(row)
    for group in groups.values():
        variants, pairs = {}, {}
        for row in group:
            variant = row.get("variant_index", (row["lora"], row["weight"]))
            pair = row.get("pair_index", (row.get("sampler"), row.get("scheduler")))
            variants.setdefault(variant, row)
            pairs.setdefault(pair, {})[variant] = row

        keys = sorted(variants) if "variant_index" in group[0] else list(variants)
        order = sorted(pairs) if "pair_index" in group[0] else list(pairs)
        base = [key for key in keys if not variants[key]["lora"]]
        files = {}
        for key in keys:
            if variants[key]["lora"]:
                files.setdefault(variants[key]["lora"], []).append(key)

        # Keep whole files together, and repeat the matching baseline on each strip.
        room = columns - len(base)
        series = list(files.values()) or [[]]
        count = max(1, max(map(len, series)))
        per_strip = 1 if len(order) == 1 and count > 1 else _span(len(series), max(1, room // count))
        span = _span(count, room)
        for start in range(0, count, span):
            for index in range(0, len(series), per_strip):
                strip = series[index:index + per_strip]
                keys = [key for file in strip for key in file[start:start + span]]
                if files and not keys:
                    continue
                matrix = []
                for pair in order:
                    cells = pairs[pair]
                    sample = next(iter(cells.values()))
                    matrix.append([
                        cells.get(key) or dict(variants[key], status="pending", seconds=None,
                                               sampler=sample.get("sampler"), scheduler=sample.get("scheduler"))
                        for key in base + keys
                    ])
                yield matrix


def _paste(grid, directory, row, x, y, width, height, size):
    status = row["status"]
    if status == "ok":
        try:
            path = (directory / row["filename"]).resolve()
            if not path.is_relative_to(directory) or path.suffix.lower() != ".png":
                raise ValueError("Invalid LoRA result path")
            with Image.open(path) as source:
                view = source.crop((0, 0, row["width"], row["height"]))
            with view:
                view.thumbnail((width, height), Image.Resampling.LANCZOS)
                grid.paste(view, (x + (width - view.width) // 2, y + (height - view.height) // 2))
            return
        except (OSError, ValueError):
            status = "missing"
    message = {"error": _label("采样失败", "Failed"), "pending": _label("待采样", "Pending"),
               "missing": _label("图片不可用", "Missing image")}[status]
    line = (message, size, MUTED if status == "pending" else RED)
    _write(ImageDraw.Draw(grid), x + (width - _width(message, size)) // 2,
           y + (height - _line_height(line)) // 2, [line])


@dataclass
class _Block:
    title: list
    names: list
    weights: list
    bands: list
    name_h: int
    header_h: int
    row_h: int


def _measure(matrix, page_w, page_space, left, width, image_h, size, gap, colors, check_cancel):
    """Measure merged file headings and captions before deciding where to break."""
    detail = max(12, round(.78 * size))
    first = matrix[0][0]
    heading = list(_group_lines(first, page_w - 4 * gap, size, TEXT, page_space=page_space,
                                pair="" if left else _pair(first)))

    names, weights = [], []
    for name, group in groupby(matrix[0], key=lambda r: r["lora"]):
        cells = list(group)
        span = len(cells) * (width + gap) - gap
        tint = colors[name]
        lines = list(_lines(_name(cells[0]), size, span - 2 * gap, TEXT))
        names.append((span, lines, tint))
        for cell in cells:
            label = f"{_label('权重', 'Weight')}  {_weight(cell['weight'])}"
            weights.append(list(_lines(label, size, width - gap, tint)))
    name_h = max(_height(lines) for _, lines, _ in names) + 2 * gap
    header_h = _height(heading) + name_h + max(map(_height, weights)) + 5 * gap

    bands = []
    row_h = image_h
    for cells in matrix:
        if check_cancel:
            check_cancel()
        labels = []
        if left:
            labels.extend(_lines(cells[0]["sampler"], size, left - 3 * gap, TEXT))
            labels.extend(_lines(cells[0]["scheduler"], size, left - 3 * gap, TEAL))
        cards = [(r, list(_stats(r, width - gap, detail, MUTED))) for r in cells]
        footer = max(_height(lines) for _, lines in cards) + gap
        row_h = max(row_h, image_h + footer, _height(labels) + 2 * gap)
        bands.append((labels, cards))
    return _Block(heading, names, weights, bands, name_h, header_h, row_h + gap)


def _pages(blocks, page_w, gap):
    """Keep each matrix together when possible. Repeat both axes on continuation pages."""
    max_h = min(16_000, MAX_GRID_PIXELS // page_w)
    pages, page, y = [], [], gap
    for block in blocks:
        count = len(block.bands)
        room = (max_h - gap - block.header_h) // block.row_h
        if room < 1:
            raise ValueError("LoRA 对比图标签过长，请减小总图格子尺寸或缩短文件名。")
        span = _span(count, room)
        for start in range(0, count, span):
            bands = block.bands[start:start + span]
            height = block.header_h + len(bands) * block.row_h
            if page and y + height > max_h:
                pages.append((page, y))
                page, y = [], gap
            page.append((block, bands, y))
            y += height
    if page:
        pages.append((page, y))
    return pages


def _panel(draw, x, y, w, h, lines, fill=PANEL):
    draw.rectangle((x, y, x + w - 1, y + h - 1), fill=fill)
    _write(draw, x + w // 2, y + (h - _height(lines)) // 2, lines, center=True)


def _header(draw, block, y, left, width, size, gap):
    draw.rounded_rectangle((gap, y + gap, gap + 3, y + gap + _height(block.title) - 1), 2, fill=TEAL)
    _write(draw, 2 * gap, y + gap, block.title)
    top = y + _height(block.title) + 3 * gap
    if left:
        legend = [(_label("采样器", "Sampler"), size, TEXT), (_label("调度器", "Scheduler"), size, TEAL)]
        _panel(draw, gap, top, left - gap, block.header_h - (top - y) - gap, legend)
    x = left + gap
    for span, lines, tint in block.names:
        _panel(draw, x, top, span, block.name_h, lines)
        draw.rectangle((x, top, x + span - 1, top + 2), fill=tint)
        x += span + gap
    top += block.name_h
    for column, lines in enumerate(block.weights):
        x = left + gap + column * (width + gap)
        _panel(draw, x, top, width, y + block.header_h - gap - top, lines, MATTE)


def render_grids(directory: Path, rows: list[dict], tile_size: int, *, check_cancel=None) -> Iterator[Image.Image]:
    """Yield RGB sheets with LoRA columns and sampling pair rows, one page in memory."""
    if not rows:
        return
    directory = Path(directory).resolve()
    first = next((r for r in rows if r["status"] == "ok"), None)
    longest = max(128, min(2048, int(tile_size)))
    w, h = (first["width"], first["height"]) if first else (longest, longest)
    scale = min(1., longest / max(w, h))
    width, image_h = max(184, round(w * scale)), max(64, round(h * scale))
    size = max(16, min(28, width // 15))
    gap = max(6, size * 2 // 5)
    columns = max(2, min(8, 5000 // (width + gap)))
    matrices = list(_matrices(rows, columns))
    left = 0
    if any(len(matrix) > 1 for matrix in matrices):
        names = (r.get(key, "") for r in rows for key in ("sampler", "scheduler"))
        left = max(size * 7, min(size * 12, max(_width(n, size) for n in names) + 3 * gap))
    page_w = left + max(len(m[0]) for m in matrices) * (width + gap) + gap
    page_space = _width(f"{len(rows)} / {len(rows)}", size) + gap
    files = dict.fromkeys(r["lora"] for r in rows if r["lora"])
    colors = {name: TINTS[i % len(TINTS)] for i, name in enumerate(files)}
    colors[""] = GOLD
    blocks = (_measure(m, page_w, page_space, left, width, image_h, size, gap, colors, check_cancel)
              for m in matrices)
    pages = _pages(blocks, page_w, gap)
    for index, (page, page_h) in enumerate(pages, 1):
        if check_cancel:
            check_cancel()
        grid = Image.new("RGB", (page_w, page_h), BG)
        draw = ImageDraw.Draw(grid)
        if len(pages) > 1:
            number = f"{index} / {len(pages)}"
            _write(draw, page_w - gap - _width(number, size), 2 * gap, [(number, size, MUTED)])
        for block, bands, top in page:
            _header(draw, block, top, left, width, size, gap)
            top += block.header_h
            for labels, cards in bands:
                if left:
                    _panel(draw, gap, top, left - gap, block.row_h - gap, labels)
                for column, (row, lines) in enumerate(cards):
                    if check_cancel:
                        check_cancel()
                    x = left + gap + column * (width + gap)
                    draw.rectangle((x, top, x + width - 1, top + image_h - 1), fill=MATTE)
                    _paste(grid, directory, row, x, top, width, image_h, size)
                    _panel(draw, x, top + image_h, width, block.row_h - gap - image_h, lines)
                top += block.row_h
        yield grid
        del draw, grid
