"""Run independent LoRA variants and write each result before starting the next."""

import csv
import json
import logging
import math
import re
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import numpy as np
from PIL import PngImagePlugin
import torch

import comfy.model_management as mm
import comfy.samplers
import comfy.utils
from comfy.cli_args import args
import folder_paths
import nodes
from server import PromptServer

from .plan import parse_weights, prompt_seed, split_prompts, variants
from .render import annotate, render_grids
from .sampling import Encoder, apply_variant, sample
from ..engine import available_schedulers
from ..xy_nodes import check_names, make_pairs


LOG = logging.getLogger(__name__)
COLUMNS = ["index", "prompt_index", "variant_index", "pair_index", "sampler", "scheduler",
           "seed", "lora", "weight", "clip_weight", "model_patches",
           "clip_patches", "status", "seconds", "width", "height", "filename",
           "original_filename", "error", "prompt_sha256"]


def _notify(hidden, row, total, phase):
    try:
        server = getattr(PromptServer, "instance", None)
        if server:
            server.send_sync("loulan-lora-progress", {
                "node_id": str(hidden.unique_id), "index": row["index"], "total": total,
                "prompt_index": row["prompt_index"], "lora": row["lora"],
                "weight": row["weight"], "phase": phase,
                "sampler": row.get("sampler"), "scheduler": row.get("scheduler"),
            }, getattr(server, "client_id", None))
    except Exception:
        LOG.debug("LoRA progress event unavailable", exc_info=True)


def _save_png(image, path, hidden, info):
    metadata = None
    if not args.disable_metadata:
        metadata = PngImagePlugin.PngInfo()
        data = dict(hidden.extra_pnginfo or {})
        if hidden.prompt is not None:
            data["prompt"] = hidden.prompt
        data["loulan_lora"] = info
        for key, value in data.items():
            metadata.add_text(str(key), json.dumps(value, ensure_ascii=False, default=str))
    tmp = path.with_suffix(".tmp")
    try:
        image.save(tmp, format="PNG", pnginfo=metadata, compress_level=4)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _save_cell(directory, original, row, hidden, save_originals):
    label = Path(row["lora"]).stem if row["lora"] else "base"
    slug = re.sub(r"[^\w-]+", "-", label)[:42].strip("-") or "lora"
    name = f'{row["index"]:05d}_p{row["prompt_index"]:03d}_{slug}_w{row["weight"]:.6f}'.rstrip("0").rstrip(".")
    pair = re.sub(r"[^\w.-]+", "-", row["sampler"] + "_" + row["scheduler"])[:62]
    name = f"{name}_{pair}"
    row.update(status="ok", width=original.width, height=original.height,
               filename=f"images/{name}.png",
               original_filename=f"originals/{name}.png" if save_originals else "")
    with annotate(original, row) as labeled:
        _save_png(labeled, directory / row["filename"], hidden, row)
    if save_originals:
        _save_png(original, directory / row["original_filename"], hidden, row)


def _error(exc):
    text = f"{type(exc).__name__}: {exc}"
    if (isinstance(exc, (MemoryError, mm.InterruptProcessingException)) or mm.is_oom(exc)
            or any(marker in text.lower() for marker in ("out of memory", "device-side assert", "not enough memory"))):
        raise exc
    return text[:1200]


def _write_manifest(directory, state, rows):
    state["completed"] = sum(row["status"] == "ok" for row in rows)
    state["failed"] = sum(row["status"] == "error" for row in rows)
    state["updated"] = datetime.now().astimezone().isoformat(timespec="seconds")
    tmp = directory / "manifest.tmp"
    tmp.write_text(json.dumps({**state, "rows": rows}, ensure_ascii=False, indent=1,
                              allow_nan=False), encoding="utf-8")
    tmp.replace(directory / "manifest.json")


def _write_record(writer, row):
    # Keep formula-like filenames and error messages as text in spreadsheet viewers.
    data = row.copy()
    for col in ("lora", "sampler", "scheduler", "error"):
        if data[col].lstrip().startswith(("=", "+", "-", "@")):
            data[col] = "'" + data[col]
    writer.writerow(data)


def run_test(*, model, clip, vae, latent, loras, weights, baseline, prompt, prompt_mode,
             negative, seed, seed_mode, steps, cfg, sampler_name, scheduler, denoise,
             clip_mode, save_originals, tile_size, hidden, samplers=None, schedulers=None):
    samples = latent.get("samples")
    if (not isinstance(samples, torch.Tensor) or samples.is_nested or samples.ndim not in (4, 5)
            or samples.shape[0] != 1 or (samples.ndim == 5 and samples.shape[2] != 1)):
        raise ValueError("LoRA 测试需要 batch_size=1 的单帧 Latent。多条提示词请选择 blocks 或 lines。")
    samplers = check_names([sampler_name] if samplers is None else samplers,
                           comfy.samplers.KSampler.SAMPLERS, "采样器")
    schedulers = check_names([scheduler] if schedulers is None else schedulers,
                             available_schedulers(), "调度器")
    pairs, _ = make_pairs(samplers, schedulers, "", None)
    if clip_mode not in ("follow", "model_only") or not math.isfinite(cfg) or not 0 < denoise <= 1:
        raise ValueError("CLIP 模式、CFG 或去噪强度无效。")
    prompts = split_prompts(prompt, prompt_mode)
    seeds = [prompt_seed(seed, seed_mode, i) for i in range(1, len(prompts) + 1)]
    hashes = [sha256(p.encode("utf-8")).hexdigest() for p in prompts]
    cases = variants(loras, folder_paths.get_filename_list("loras"), parse_weights(weights), baseline)
    total = len(cases) * len(prompts) * len(pairs)
    run = datetime.now().strftime("lora-%Y%m%d-%H%M%S-") + uuid4().hex[:8]
    directory = Path(folder_paths.get_output_directory()) / "loulan-xy" / run
    directory.mkdir(parents=True)
    (directory / "images").mkdir()
    if save_originals:
        (directory / "originals").mkdir()
    state = {
        "id": run, "status": "running", "total": total, "grids": [],
        "settings": {"kind": "lora", "pairs": pairs, "steps": steps, "cfg": cfg,
                     "sampler": samplers[0] if len(samplers) == 1 else None,
                     "scheduler": schedulers[0] if len(schedulers) == 1 else None,
                     "denoise": denoise, "clip_mode": clip_mode, "seed_mode": seed_mode,
                     "seeds": [str(s) for s in seeds], "prompt_count": len(prompts),
                     "variants": cases, "save_originals": save_originals, "tile_size": tile_size},
    }
    rows = []
    _write_manifest(directory, state, rows)
    progress = comfy.utils.ProgressBar(total)
    base_encoder = Encoder(clip)
    loader = nodes.LoraLoader()
    row = {"index": 0, "prompt_index": 0, "lora": "", "weight": 0}
    next_checkpoint = 1
    try:
        with (directory / "results.csv").open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.DictWriter(stream, fieldnames=COLUMNS)
            writer.writeheader()
            for variant_index, (name, weight) in enumerate(cases, 1):
                mm.throw_exception_if_processing_interrupted()
                loading_error = ""
                model_hits = clip_hits = None
                variant_model = variant_clip = encoder = None
                try:
                    variant_model, variant_clip, model_hits, clip_hits = apply_variant(
                        loader, model, clip, name, weight, clip_mode)
                    encoder = base_encoder if variant_clip is clip else Encoder(variant_clip)
                except Exception as exc:
                    loading_error = _error(exc)
                for i, (text, current_seed) in enumerate(zip(prompts, seeds), 1):
                    for pair_index, (sampler_name, scheduler) in enumerate(pairs, 1):
                        mm.throw_exception_if_processing_interrupted()
                        row = {"index": len(rows) + 1, "prompt_index": i, "seed": str(current_seed),
                               "variant_index": variant_index, "pair_index": pair_index,
                               "sampler": sampler_name, "scheduler": scheduler,
                               "lora": name, "weight": weight, "clip_weight": weight if clip_mode == "follow" else 0.0,
                               "model_patches": model_hits, "clip_patches": clip_hits,
                               "seconds": None, "width": 0, "height": 0, "filename": "", "original_filename": "",
                               "status": "error", "error": loading_error, "prompt_sha256": hashes[i - 1]}
                        _notify(hidden, row, total, "sampling")
                        LOG.info("Loulan LoRA %d/%d · %s · %s · P%d · seed %d · %s / %s", row["index"], total,
                                 name or "base", weight, i, current_seed, sampler_name, scheduler)
                        if not loading_error:
                            try:
                                original, seconds = sample(
                                    variant_model, vae, latent, encoder.encode(text, "positive"),
                                    encoder.encode(negative, "negative"), current_seed, steps, cfg,
                                    sampler_name, scheduler, denoise)
                            except Exception as exc:
                                row["error"] = _error(exc)
                            else:
                                with original:
                                    row["seconds"] = seconds
                                    _save_cell(directory, original, row, hidden, save_originals)
                        if row["error"]:
                            LOG.warning("Loulan LoRA %s · %s", name or "base", row["error"])
                        rows.append(row)
                        _write_record(writer, row)
                        stream.flush()
                        if len(rows) == next_checkpoint:
                            _write_manifest(directory, state, rows)
                            next_checkpoint += max(1, len(rows) // 50)
                        progress.update_absolute(len(rows), total)

        variant_model = variant_clip = encoder = base_encoder = loader = None
        mm.throw_exception_if_processing_interrupted()
        testing_loras = any(name for name, _ in cases)
        if not any(r["status"] == "ok" and (r["lora"] or not testing_loras) for r in rows):
            failed = next(r for r in rows if r["error"] and (r["lora"] or not testing_loras))
            state["status"] = "failed"
            raise RuntimeError(f'没有成功的测试组合。{failed["lora"] or "基准"} · {failed["error"]}。'
                               f"详情见 loulan-xy/{run}/results.csv")
        _write_manifest(directory, state, rows)
        _notify(hidden, row, total, "rendering")
        first = None
        for page, grid in enumerate(render_grids(directory, rows, tile_size,
                                                 check_cancel=mm.throw_exception_if_processing_interrupted), 1):
            with grid:
                filename = "grid.png" if page == 1 else f"grid-{page:03d}.png"
                _save_png(grid, directory / filename, hidden, {"run": run, "page": page, **state["settings"]})
                state["grids"].append(filename)
                if first is None:
                    first = torch.from_numpy(np.array(grid, dtype=np.float32)).div_(255).unsqueeze(0)
        if first is None:
            raise RuntimeError("未生成对比图。")
        state["status"] = "complete_with_errors" if any(r["error"] for r in rows) else "complete"
        _write_manifest(directory, state, rows)
        _notify(hidden, row, total, "done")
        return first, run, state["grids"]
    except BaseException as exc:
        if state["status"] != "failed":
            state["status"] = "interrupted" if isinstance(exc, (KeyboardInterrupt, mm.InterruptProcessingException)) else "stopped"
        state["message"] = str(exc)[:1500]
        try:
            _write_manifest(directory, state, rows)
        except OSError:
            LOG.exception("Could not save LoRA test status")
        _notify(hidden, row, total, "stopped")
        raise
