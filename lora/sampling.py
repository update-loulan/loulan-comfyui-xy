"""Independent LoRA patches and prompt encoding for each comparison column."""

from ..engine import _sample_one


def _added(base, patched):
    """Check actual native patch registrations, even when the input already has LoRAs."""
    if base is patched:
        return 0
    if not all(hasattr(p, "patches") for p in (base, patched)):
        return None
    count = sum(max(0, len(entries) - len(base.patches.get(key, ())))
                for key, entries in patched.patches.items())
    before = getattr(base, "object_patches", {})
    count += sum(before.get(k) is not v for k, v in getattr(patched, "object_patches", {}).items())
    return count


def apply_variant(loader, model, clip, name, weight, clip_mode):
    if not name:
        return model, clip, 0, 0
    follow = clip_mode == "follow"
    # Always start at the original inputs. Never pass the previous patcher downstream.
    new_model, new_clip = loader.load_lora(model, clip if follow else None, name,
                                           weight, weight if follow else 0.0)
    model_hits = _added(model, new_model)
    clip_hits = _added(clip.patcher, new_clip.patcher) if follow else 0
    if model_hits == 0 and clip_hits == 0:
        raise ValueError("没有匹配的 LoRA 层，请检查底模与 LoRA 是否兼容，以及是否需要启用 CLIP。")
    return (model if model_hits == 0 else new_model, clip if clip_hits == 0 else new_clip,
            model_hits, clip_hits)


class Encoder:
    """Keep only the last positive and negative conditionings for a given CLIP."""

    def __init__(self, clip):
        self.clip = clip
        self.last = {}

    def encode(self, text, kind):
        if kind not in self.last or self.last[kind][0] != text:
            tokens = self.clip.tokenize(text)
            self.last[kind] = (text, self.clip.encode_from_tokens_scheduled(tokens))
        return self.last[kind][1]


def sample(model, vae, latent, positive, negative, seed, steps, cfg, sampler, scheduler, denoise):
    # Protect the next variant even when a third-party sampler modifies its input.
    source = dict(latent)
    source["samples"] = latent["samples"].clone()
    if source.get("noise_mask") is not None:
        source["noise_mask"] = source["noise_mask"].clone()
    return _sample_one(model, positive, negative, source, vae, sampler, scheduler,
                       seed, steps, cfg, denoise)
