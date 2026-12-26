"""Pure input parsing and variant planning, independent of ComfyUI."""

from decimal import Decimal
import re


NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]{0,6})?|\.[0-9]{1,6})\Z")
MAX_WEIGHTS = 256


def _weight(value):
    if not NUMBER.fullmatch(value):
        raise ValueError(f"权重 {value!r} 格式不正确。请使用普通十进制数，最多 6 位小数。")
    number = Decimal(value)
    if not -100 <= number <= 100:
        raise ValueError("LoRA 权重和步长需在 -100 到 100 之间。")
    return number


def parse_weights(text):
    """Use decimal steps to avoid drifting endpoints, preserving user order."""
    values = {}
    text = re.sub(r"\s*[:：]\s*", ":", text.strip())
    for item in re.split(r"[,，;；\s]+", text):
        if not item:
            continue
        parts = item.split(":")
        if len(parts) == 1:
            values[_weight(item)] = None
        elif len(parts) == 3:
            start, end, step = map(_weight, parts)
            if step == 0 or (end - start) * step < 0:
                raise ValueError(f"权重范围 {item!r} 的步长不能为 0，且方向必须从起点指向终点。")
            count = int((end - start) // step) + 1
            if count > MAX_WEIGHTS:
                raise ValueError(f"单次最多 {MAX_WEIGHTS} 个不同权重，请增大步长。")
            for index in range(count):
                values[start + step * index] = None
        else:
            raise ValueError("请填 0.5, 0.7, 1.0 或 起点:终点:步长，例如 0.4:1:0.1。")
        if len(values) > MAX_WEIGHTS:
            raise ValueError(f"单次最多 {MAX_WEIGHTS} 个不同权重。")
    if not values:
        raise ValueError("请填写至少一个 LoRA 权重。")
    return [float(value) if value else 0.0 for value in values]


def split_prompts(text, mode):
    if mode == "single":
        parts = [text]
    elif mode == "blocks":
        parts = re.split(r"(?m)^[ \t]*---[ \t]*$", text.replace("\r\n", "\n").replace("\r", "\n"))
    elif mode == "lines":
        parts = text.splitlines()
    else:
        raise ValueError("提示词模式无效。")
    prompts = [p if mode == "single" else p.strip() for p in parts if p.strip()]
    if not prompts:
        raise ValueError("请填写提示词，或把 Loulan-prompt 的 STRING 输出连接到正向提示词。")
    return prompts


def variants(selection, available, weights, baseline):
    """Return independent (LoRA, strength) variants. The base model is shared."""
    if not isinstance(selection, (list, tuple)) or not selection:
        raise ValueError("请先在「选择 LoRA」中至少勾选一款 LoRA。")
    lookup = {name.replace("\\", "/"): name for name in available}
    names = {}
    for name in selection:
        actual = lookup.get(name.replace("\\", "/")) if isinstance(name, str) else None
        if actual is None:
            raise ValueError(f"未在本机 LoRA 列表中找到 {name!r}，请刷新列表后重新选择。")
        names[actual] = None
    pairs = [("", 0.0)] if baseline or 0 in weights else []
    pairs.extend((name, weight) for name in names for weight in weights if weight != 0)
    return pairs


def prompt_seed(seed, mode, index):
    if mode == "fixed":
        return seed
    if mode == "increment":
        return (seed + index - 1) % (1 << 64)
    raise ValueError("种子模式无效。")
