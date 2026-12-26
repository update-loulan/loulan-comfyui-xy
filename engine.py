"""Run a comparison against the native KSampler and checkpoint results per cell."""

from contextlib import contextmanager
import csv
from datetime import datetime, timezone
import hashlib
import inspect
import json
import logging
import math
import os
from pathlib import Path
import re
from statistics import fmean
import time
from uuid import uuid4

import numpy as np
from PIL import Image, PngImagePlugin
import torch

import comfy.model_management as mm
import comfy.sample
import comfy.samplers
import comfy.utils
from comfy.cli_args import args
from comfy_execution.utils import get_executing_context
import folder_paths
import nodes
from server import PromptServer

from .render import annotate_single, image_path, plan_pages, render_saved_grids


LOG = logging.getLogger(__name__)
IDEOGRAM46_SCHEDULER = "ideogram_4.6"
CSV_FIELDS = ("row", "column", "sampler", "scheduler", "seed", "status", "seconds", "relative_speed",
              "relative_time", "width", "height", "filename", "error", "timing_class", "rank",
              "original_filename")


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _digest(value):
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _slug(value, length):
    return re.sub(r"[^a-z0-9_-]+", "-", value.lower()).strip("-_")[:length] or "xy"


@contextmanager
def _atomic_output(path):
    temporary = path.with_name("." + path.name + "." + uuid4().hex + ".tmp")
    try:
        yield temporary
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _write_json(path, data):
    with _atomic_output(path) as tmp:
        with tmp.open("w", encoding="utf-8") as fp:
            json.dump(data, fp, ensure_ascii=False, allow_nan=False, indent=1)


def _checkpoint(directory, manifest, ordered_keys, records):
    manifest["rows"] = [records[key] for key in ordered_keys if key in records]
    manifest["updated"] = _now()
    written = sum(r["status"] == "ok" for r in manifest["rows"])
    manifest["counts"] = {"total": len(ordered_keys), "ok": written,
                          "error": sum(r["status"] == "error" for r in manifest["rows"])}
    with _atomic_output(directory / "results.csv") as tmp:
        with tmp.open("w", encoding="utf-8-sig", newline="") as fp:
            writer = csv.DictWriter(fp, fieldnames=CSV_FIELDS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(manifest["rows"])
    _write_json(directory / "manifest.json", manifest)


class _Busy(Exception):
    pass


@contextmanager
def _run_lock(directory):
    # OS file locks disappear on process exit, so interrupted runs remain resumable.
    with (directory / ".run.lock").open("a+b") as fp:
        fp.seek(0, os.SEEK_END)
        if fp.tell() == 0:
            fp.write(b"0")
            fp.flush()
        fp.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise _Busy() from exc
        try:
            yield
        finally:
            if os.name == "nt":
                fp.seek(0)
                msvcrt.locking(fp.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(fp.fileno(), fcntl.LOCK_UN)


@contextmanager
def _select_run(root, session, signature, resume):
    prefix = _slug(session, 28) + "-" + _digest(session)[:6] + "-"
    root.mkdir(parents=True, exist_ok=True)
    if resume:
        for directory in sorted(root.glob(prefix + "*"), reverse=True):
            if not directory.is_dir() or directory.resolve().parent != root.resolve():
                continue
            path = directory / "manifest.json"
            if not path.exists():
                continue
            try:
                with _run_lock(directory):
                    try:
                        data = json.loads(path.read_text(encoding="utf-8"))
                    except (ValueError, UnicodeError):
                        continue
                    if (isinstance(data, dict) and data.get("id") == directory.name
                            and isinstance(data.get("rows"), list)
                            and data.get("signature") == signature and data.get("session") == session):
                        yield directory, data
                        return
            except _Busy:
                continue
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    directory = root / (prefix + stamp + "-" + uuid4().hex[:8])
    directory.mkdir()
    with _run_lock(directory):
        yield directory, None


def _sha256(path):
    with path.open("rb") as fp:
        return hashlib.file_digest(fp, "sha256").hexdigest()


def _filename(sampler, scheduler, seed, row, column):
    key = _digest([sampler, scheduler, str(seed)])[:12]
    return (f"images/r{row:02d}_c{column:02d}__{_slug(sampler, 55)}__"
            f"{_slug(scheduler, 32)}__s{seed}__{key}.png")


def _healthy(directory, row):
    try:
        if (row["status"] != "ok" or row["width"] <= 0 or row["height"] <= 0
                or not math.isfinite(row["seconds"]) or row["seconds"] < 0
                or row["filename"] != _filename(row["sampler"], row["scheduler"], row["seed"],
                                                row["row"], row["column"])):
            return False
        path = image_path(directory, row)
        with Image.open(path) as source:
            if source.format != "PNG" or source.width != row["width"] or source.height <= row["height"]:
                return False
        return _sha256(path) == row["sha256"]
    except (TypeError, KeyError, ValueError, OSError):
        return False


def _output_folder(directory, name):
    folder = directory / name
    if folder.resolve() != directory.resolve() / name:
        raise ValueError(f"Invalid XY output folder: {name}")
    folder.mkdir(exist_ok=True)
    return folder


def _clear_grids(directory):
    # Never expose an old overview as the result of an interrupted repair.
    (directory / "grid.png").unlink(missing_ok=True)
    for path in directory.glob("grid-*.png"):
        if re.fullmatch(r"grid-[0-9]{3,}\.png", path.name):
            path.unlink(missing_ok=True)


def _valid_original(directory, row):
    if not row.get("original_filename") or not row.get("original_sha256"):
        return False
    expected = "originals/" + Path(row["filename"]).name
    path = directory / expected
    try:
        return (row["original_filename"] == expected and path.is_file()
                and path.resolve() == directory.resolve() / expected
                and _sha256(path) == row["original_sha256"])
    except OSError:
        return False


def _restore_records(directory, rows, coordinates):
    records = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        key = row.get("sampler"), row.get("scheduler"), str(row.get("seed"))
        if not all(isinstance(item, str) for item in key) or key not in coordinates:
            continue
        r, c = coordinates[key]
        if (row.get("row"), row.get("column")) == (r, c) and _healthy(directory, row):
            row.setdefault("timing_class", "legacy")
            row["rank"] = ""
            if not _valid_original(directory, row):
                row.update(original_filename="", original_sha256="")
            records[key] = row
        else:
            # Preserve existing gallery indices while clearing stale success counts.
            records[key] = {"sampler": key[0], "scheduler": key[1], "seed": key[2],
                            "row": r, "column": c, "status": "pending", "filename": ""}
    return records


def _timing(rows):
    """Separate each invocation's first sample from steady-state measurements."""
    first, regular = [], []
    by_pair = {}
    for row in rows:
        row["rank"] = ""
        if row["status"] != "ok":
            continue
        if row.get("timing_class") == "first":
            first.append(row["seconds"])
        elif row.get("timing_class") == "regular":
            regular.append(row["seconds"])
            key = row["sampler"], row["scheduler"]
            by_pair.setdefault(key, []).append(row["seconds"])
    result = {"first_count": len(first), "first_mean": fmean(first) if first else None,
              "regular_count": len(regular), "regular_mean": fmean(regular) if regular else None,
              "fastest": None, "slowest": None}
    if len(by_pair) >= 2:
        means = {key: fmean(times) for key, times in by_pair.items()}
        for label, bound in (("fastest", min), ("slowest", max)):
            key = bound(means, key=means.get)
            result[label] = {"sampler": key[0], "scheduler": key[1], "seconds": means[key]}
            for row in rows:
                pair = row["sampler"], row["scheduler"]
                if (row["status"] == "ok" and row.get("timing_class") == "regular"
                        and means[pair] == means[key]):
                    row["rank"] = "both" if row["rank"] else label
    return result


def _png_info(prompt, extra_pnginfo, cell):
    if args.disable_metadata:
        return None
    info = PngImagePlugin.PngInfo()
    entries = dict(extra_pnginfo or {})
    if prompt is not None:
        entries["prompt"] = prompt
    entries["loulan_xy"] = cell
    for name, value in entries.items():
        info.add_text(str(name), json.dumps(value, ensure_ascii=False, default=str))
    return info


def _write_png(image, path, metadata):
    with _atomic_output(path) as tmp:
        image.save(tmp, format="PNG", pnginfo=metadata, compress_level=4)


class _UnsupportedImageShape(ValueError):
    pass


def available_schedulers():
    names = list(comfy.samplers.KSampler.SCHEDULERS)
    execute = getattr(nodes.NODE_CLASS_MAPPINGS.get("Ideogram4Scheduler"), "execute", None)
    if (execute is not None and IDEOGRAM46_SCHEDULER not in names
            and "alpha" in inspect.signature(execute).parameters):
        names.append(IDEOGRAM46_SCHEDULER)
    return names


def _ideogram46_sample(model, positive, negative, latent, sampler, seed, steps, cfg, denoise):
    from comfy_extras.nodes_custom_sampler import CFGGuider, RandomNoise, SamplerCustomAdvanced

    samples = latent["samples"]
    scale = model.get_model_object("latent_format").spacial_downscale_ratio
    source_scale = latent.get("downscale_ratio_spacial")
    if source_scale is not None and source_scale != scale:
        # The advanced sampler resizes empty latents tagged with another VAE's ratio.
        samples = comfy.sample.fix_empty_latent_channels(model, samples, source_scale)
    height, width = samples.shape[-2:]
    if denoise > 0:
        full_steps = int(steps / denoise)
        schedule = nodes.NODE_CLASS_MAPPINGS["Ideogram4Scheduler"]
        sigmas = schedule.execute(full_steps, width * scale, height * scale, 1.25, 2.25, 0.25)[0]
        sigmas = sigmas[-(steps + 1):]
    else:
        sigmas = torch.empty(0, dtype=torch.float32)
    # Match common_ksampler. Comfy skips the negative branch at CFG 1 when
    # possible, but CFG++ samplers explicitly request it even at that scale.
    guider = CFGGuider.execute(model, positive, negative, cfg)[0]
    noise = RandomNoise.execute(int(seed))[0]
    algo = comfy.samplers.sampler_object(sampler)
    return SamplerCustomAdvanced.execute(noise, guider, algo, sigmas, latent)[0]


def _sample_one(model, positive, negative, latent, vae, sampler, scheduler,
                seed, steps, cfg, denoise):
    mm.synchronize()
    start = time.perf_counter()
    if scheduler == IDEOGRAM46_SCHEDULER and scheduler not in comfy.samplers.KSampler.SCHEDULERS:
        sampled = _ideogram46_sample(model, positive, negative, latent, sampler, seed, steps, cfg, denoise)
    else:
        sampled, = nodes.common_ksampler(model, int(seed), steps, cfg, sampler, scheduler,
                                         positive, negative, latent, denoise=denoise)
    mm.synchronize()
    seconds = time.perf_counter() - start
    mm.throw_exception_if_processing_interrupted()
    output = vae.decode(sampled["samples"])
    if output.ndim == 5 and output.shape[:2] == (1, 1):
        output = output[:, 0]
    if output.ndim != 4 or output.shape[0] != 1 or output.shape[-1] not in (3, 4):
        raise _UnsupportedImageShape("Loulan XY requires one decoded RGB/RGBA still image per cell.")
    array = output[0, :, :, :3].detach().to(device="cpu", dtype=torch.float32).numpy()
    if not np.isfinite(array).all():
        raise ValueError("The decoder produced non-finite image pixels.")
    pixels = np.clip(255.0 * array, 0, 255).astype(np.uint8)
    return Image.fromarray(pixels), seconds


def _set_relative(row, reference):
    seconds = row.get("seconds")
    row["relative_speed"] = reference / seconds if reference and seconds else None
    row["relative_time"] = seconds / reference if reference and seconds else None


def _save_cell(directory, original, row, signature, prompt, extra_pnginfo, *,
               save_originals=False, annotate=True):
    if save_originals:
        row["original_filename"] = "originals/" + Path(row["filename"]).name
    info = _png_info(prompt, extra_pnginfo, {**row, "signature": signature, "sha256": None,
                                             "original_sha256": None})
    if annotate:
        with annotate_single(original, row) as annotated:
            path = image_path(directory, row)
            _write_png(annotated, path, info)
        row["sha256"] = _sha256(path)
    if save_originals:
        path = directory / row["original_filename"]
        _write_png(original, path, info)
        row["original_sha256"] = _sha256(path)


def _publish_cell(run_id, index, total, sampler, scheduler):
    server = getattr(PromptServer, "instance", None)
    if server is None:
        return
    context = get_executing_context()
    node_id = context.node_id if context is not None else getattr(server, "last_node_id", None)
    try:
        server.send_sync("loulan-xy-progress", {
            "run_id": run_id, "index": index, "total": total, "sampler": sampler,
            "scheduler": scheduler, "node_id": node_id,
        }, getattr(server, "client_id", None))
    except (OSError, RuntimeError):
        LOG.debug("Loulan XY progress listener unavailable", exc_info=True)


def run_matrix(*, pairs, seeds, model, positive, negative, latent, vae, steps, cfg,
               denoise, session, resume, identity, prompt, extra_pnginfo, transpose,
               tile_size, baseline, paired, save_originals=False, page_names=None):
    """Save every grid page and return the first as a single Comfy IMAGE."""
    pairs = list(dict.fromkeys(tuple(pair) for pair in pairs))
    seeds = list(dict.fromkeys(str(int(s)) for s in seeds))
    baseline = tuple(baseline) if baseline else None
    if not pairs or not seeds:
        raise ValueError("Select at least one pair and one seed.")
    if any(not 0 <= int(s) < 2**64 for s in seeds):
        raise ValueError("Seeds must be unsigned 64-bit integers.")
    if baseline is not None and baseline not in pairs:
        raise ValueError("The baseline must be one of the selected pairs.")
    native = comfy.samplers.KSampler
    schedules = available_schedulers()
    for s, t in pairs:
        if s not in native.SAMPLERS or t not in schedules:
            raise ValueError(f"Sampler or scheduler no longer available: {s} / {t}")
    samples = latent["samples"]
    if (getattr(samples, "is_nested", False) or samples.ndim not in (4, 5)
            or samples.shape[0] != 1 or (samples.ndim == 5 and samples.shape[2] != 1)):
        raise ValueError("Loulan XY requires one image LATENT [1,C,H,W] or [1,C,1,H,W]. Use seeds for variations.")
    session = str(session or "loulan-xy").strip() or "loulan-xy"
    settings = {"pairs": [list(pair) for pair in pairs], "seeds": seeds, "steps": steps,
                "cfg": cfg, "denoise": denoise, "paired": bool(paired),
                "baseline": list(baseline) if baseline else None}
    page_count = len(plan_pages(settings, transpose=transpose, tile_size=tile_size))
    if resume and identity is None:
        LOG.warning("Loulan XY: input identity unavailable. Starting a new test instead of reusing images.")
        resume = False
    signature_data = {"format": 2, "identity": identity, "settings": settings}
    if cfg == 1.0 and any(d == IDEOGRAM46_SCHEDULER for _, d in pairs):
        # Do not reuse cells sampled without negative conditioning in older runs.
        signature_data["ideogram_guider"] = "CFGGuider"
    signature = _digest(signature_data)
    root = Path(folder_paths.get_output_directory()) / "loulan-xy"
    keys = [(s, t, seed) for seed in seeds for s, t in pairs]
    if paired or len(seeds) > 1:
        columns = {pair: i for i, pair in enumerate(pairs, 1)}
        coordinates = {(s, t, seed): (j, columns[s, t])
                       for j, seed in enumerate(seeds, 1) for s, t in pairs}
    else:
        columns = {s: i for i, s in enumerate(dict.fromkeys(s for s, t in pairs), 1)}
        rows = {t: i for i, t in enumerate(dict.fromkeys(t for s, t in pairs), 1)}
        coordinates = {(s, t, seed): (rows[t], columns[s]) for s, t, seed in keys}
    if baseline:
        # The viewer addresses cells by published row index; process and publish
        # in the same order so appending cells never changes earlier URLs.
        keys.sort(key=lambda key: key[:2] != baseline)
    with _select_run(root, session, signature, resume) as (directory, manifest):
        if manifest is None:
            manifest = {"version": 2, "id": directory.name, "session": session,
                        "created": _now(), "settings": settings, "signature": signature,
                        "baseline": settings["baseline"], "rows": []}
        records = _restore_records(directory, manifest["rows"], coordinates)
        manifest.pop("message", None)
        manifest.pop("timing", None)
        manifest.update(status="running", grid="grid.png", grids=[], page_count=page_count,
                        transpose=bool(transpose), tile_size=tile_size, save_originals=bool(save_originals),
                        resumable=identity is not None)
        reference_times = {}
        total = len(keys)
        progress = comfy.utils.ProgressBar(total)
        last_event = 0.0
        first_sample = True
        try:
            _clear_grids(directory)
            _output_folder(directory, "images")
            if save_originals:
                _output_folder(directory, "originals")
            _checkpoint(directory, manifest, keys, records)
            for index, key in enumerate(keys, start=1):
                mm.throw_exception_if_processing_interrupted()
                sampler, scheduler, seed = key
                now = time.monotonic()
                if index in (1, total) or now - last_event >= .2:
                    _publish_cell(directory.name, index, total, sampler, scheduler)
                    last_event = now
                previous = records.get(key)
                LOG.info("Loulan XY %d/%d: %s / %s, seed %s", index, total, sampler, scheduler, seed)
                if previous and previous["status"] == "ok":
                    if key[:2] == baseline:
                        reference_times[seed] = previous["seconds"]
                    old_ratio = previous.get("relative_speed")
                    _set_relative(previous, reference_times.get(seed))
                    update_label = old_ratio != previous["relative_speed"]
                    need_original = save_originals and not previous.get("original_filename")
                    if update_label or need_original:
                        with Image.open(image_path(directory, previous)) as annotated:
                            original = annotated.crop((0, 0, previous["width"], previous["height"]))
                        with original:
                            _save_cell(directory, original, previous, signature, prompt, extra_pnginfo,
                                       save_originals=need_original, annotate=update_label)
                        _checkpoint(directory, manifest, keys, records)
                    progress.update_absolute(index, total)
                    continue
                r, c = coordinates[key]
                row = {"row": r, "column": c, "sampler": sampler, "scheduler": scheduler, "seed": seed,
                       "status": "error", "seconds": None, "width": 0, "height": 0,
                       "filename": "", "original_filename": "", "relative_time": None, "relative_speed": None,
                       "timing_class": "first" if first_sample else "regular", "rank": ""}
                first_sample = False
                try:
                    original, seconds = _sample_one(model, positive, negative, latent, vae,
                                                    sampler, scheduler, seed, steps, cfg, denoise)
                except (MemoryError, OSError, _UnsupportedImageShape, mm.InterruptProcessingException):
                    raise
                except Exception as exc:
                    text = str(exc).lower()
                    if mm.is_oom(exc) or any(marker in text for marker in
                                              ("device-side assert", "out of memory", "not enough memory")):
                        raise
                    row["error"] = f"{type(exc).__name__}: {exc}"[:1800]
                    LOG.warning("Loulan XY failed cell %s / %s: %s", sampler, scheduler, row["error"])
                else:
                    with original:
                        row.update(status="ok", seconds=seconds, width=original.width,
                                   height=original.height, filename=_filename(sampler, scheduler, seed, r, c))
                        if key[:2] == baseline:
                            reference_times[seed] = seconds
                        _set_relative(row, reference_times.get(seed))
                        _save_cell(directory, original, row, signature, prompt, extra_pnginfo,
                                   save_originals=save_originals)
                records[key] = row
                _checkpoint(directory, manifest, keys, records)
                progress.update_absolute(index, total)
            mm.throw_exception_if_processing_interrupted()
            if not manifest["counts"]["ok"]:
                failure = manifest["rows"][0]
                manifest["status"] = "failed"
                raise RuntimeError(f"Loulan XY 全部 {total} 个组合均失败。"
                                   f"首个错误 {failure['sampler']} / {failure['scheduler']}：{failure['error']}。"
                                   f"详情见 {directory.name}/results.csv")
            manifest["timing"] = _timing(manifest["rows"])
            pages = render_saved_grids(directory, manifest, transpose=transpose, tile_size=tile_size,
                                       check_cancel=mm.throw_exception_if_processing_interrupted)
            for number, grid in enumerate(pages, 1):
                name = "grid.png" if number == 1 else f"grid-{number:03d}.png"
                with grid:
                    info = _png_info(prompt, extra_pnginfo, {"run": directory.name, "signature": signature,
                                     "settings": settings, "page": number, "page_count": page_count})
                    _write_png(grid, directory / name, info)
                    mm.throw_exception_if_processing_interrupted()
                    if number == 1:
                        tensor = torch.from_numpy(np.array(grid)).to(torch.float32).div_(255).unsqueeze(0)
                manifest["grids"].append(name)
            manifest["status"] = ("complete_with_errors" if manifest["counts"]["error"] else "complete")
            _checkpoint(directory, manifest, keys, records)
            if page_names is not None:
                page_names.extend(manifest["grids"])
            return tensor, directory.name
        except BaseException as exc:
            if manifest["status"] != "failed":
                interrupted = isinstance(exc, (KeyboardInterrupt, mm.InterruptProcessingException))
                manifest["status"] = "interrupted" if interrupted else "stopped"
            manifest["grids"] = []
            manifest["timing"] = _timing(list(records.values()))
            manifest["message"] = str(exc)[:1800]
            try:
                _clear_grids(directory)
            except OSError:
                LOG.exception("Loulan XY could not remove incomplete grid pages.")
            try:
                _checkpoint(directory, manifest, keys, records)
            except OSError:
                LOG.exception("Loulan XY could not save the last status update.")
            raise
