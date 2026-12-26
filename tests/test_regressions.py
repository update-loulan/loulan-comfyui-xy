"""Run from the ComfyUI root with its Python interpreter. No model files needed."""

import importlib
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import torch

package = Path(__file__).resolve().parents[1]
with patch.object(sys, "argv", [sys.argv[0], "--cpu"]), patch.object(
    sys, "path", [str(Path.cwd()), str(package.parent), *sys.path]
):
    import nodes
    from comfy_extras.nodes_custom_sampler import SamplerCustomAdvanced
    xy = importlib.import_module(package.name + ".xy_nodes")
    engine = importlib.import_module(package.name + ".engine")
    render = importlib.import_module(package.name + ".render")
    lora = importlib.import_module(package.name + ".lora.engine")
    lora_node = importlib.import_module(package.name + ".lora.node")


class ResumeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.image = Path(tmp.name, "control.png")
        self.weights = Path(tmp.name, "model.patch")
        self.image.write_bytes(b"first")
        self.weights.write_bytes(b"v1")
        self.enterContext(patch.object(xy.folder_paths, "get_annotated_filepath", return_value=str(self.image)))
        self.enterContext(patch.object(xy.folder_paths, "get_full_path", side_effect=self.lookup))
        self.graph = {
            "xy": {"inputs": {"model": ["apply", 0]}},
            "apply": {"class_type": "ZImageFunControlnet", "inputs": {
                "model_patch": ["patch", 0], "image": ["img", 0]}},
            "patch": {"class_type": "ModelPatchLoader", "inputs": {"name": self.weights.name}},
            "img": {"class_type": "LoadImage", "inputs": {"image": self.image.name}},
        }

    def lookup(self, category, name):
        self.assertEqual((category, name), ("model_patches", self.weights.name))
        return str(self.weights)

    def identity(self):
        hidden = SimpleNamespace(unique_id="xy", dynprompt=SimpleNamespace(get_node=self.graph.__getitem__))
        return xy.source_identity(hidden, {}, [], [])

    def test_same_name_image_and_patch_changes(self):
        for loader in ("LoadImage", "LoadImageMask", "LoadImageOutput"):
            with self.subTest(loader=loader):
                self.graph["img"]["class_type"] = loader
                self.image.write_bytes(b"first")
                before = self.identity()
                self.assertIsNotNone(before)
                self.assertEqual(before, self.identity())
                self.image.write_bytes(b"other")
                self.assertNotEqual(before, self.identity())
        self.graph["apply"]["class_type"] = "QwenImageDiffsynthControlnet"
        before = self.identity()
        self.weights.write_bytes(b"updated")
        self.assertNotEqual(before, self.identity())

    def test_opaque_or_missing_inputs_cannot_resume(self):
        self.weights.unlink()
        self.assertIsNone(self.identity())
        self.weights.write_bytes(b"restored")
        self.graph["patch"]["inputs"]["name"] = ["picker", 0]
        self.assertIsNone(self.identity())
        self.graph["patch"]["inputs"]["name"] = self.weights.name
        self.image.unlink()
        self.assertIsNone(self.identity())


class GuidanceTests(unittest.TestCase):
    def test_cfg_pp_keeps_negative_at_unit_scale(self):
        model = SimpleNamespace(model_options={}, is_dynamic=lambda: False,
                                get_model_object=lambda _: SimpleNamespace(spacial_downscale_ratio=8))
        latent = {"samples": torch.zeros(1, 4, 64, 64)}
        schedule = SimpleNamespace(execute=lambda *args: (torch.linspace(1, 0, 7),))
        with patch.dict(nodes.NODE_CLASS_MAPPINGS, {"Ideogram4Scheduler": schedule}), \
                patch.object(SamplerCustomAdvanced, "execute", return_value=(latent,)) as sample:
            engine._ideogram46_sample(model, [], [], latent, "euler_cfg_pp", 42, 6, 1.0, 1.0)
        guider = sample.call_args.args[1]
        self.assertEqual(guider.cfg, 1.0)
        self.assertEqual(set(guider.original_conds), {"positive", "negative"})


class LoraComparisonTests(unittest.TestCase):
    def test_original_node_id_and_optional_axes(self):
        schema = lora_node.LoulanLoraTest.define_schema()
        self.assertEqual(schema.node_id, "LoulanLoraTest")
        self.assertEqual([i.id for i in schema.inputs[-2:]], ["samplers", "schedulers"])
        self.assertTrue(all(i.optional for i in schema.inputs[-2:]))

    def test_fixed_seed_groups_and_independent_variants(self):
        import json
        from PIL import Image
        env = SimpleNamespace(unique_id="test", prompt=None, extra_pnginfo=None)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch.object(xy.folder_paths, "get_output_directory", return_value=temp.name))
        self.enterContext(patch.object(xy.folder_paths, "get_filename_list", return_value=["a.safetensors"]))
        self.enterContext(patch.object(lora, "_notify"))
        self.enterContext(patch.object(lora.Encoder, "encode", return_value=[]))
        apply = self.enterContext(patch.object(lora, "apply_variant", return_value=(None, None, 1, 0)))
        self.enterContext(patch.object(lora, "sample", side_effect=lambda *a: (Image.new("RGB", (96, 96)), 0.2)))
        _, run, _ = lora.run_test(
            model=None, clip=None, vae=None, latent={"samples": torch.zeros(1, 4, 12, 12)},
            loras=["a.safetensors"], weights="0,0.5,1", baseline=True, prompt="one\ntwo",
            prompt_mode="lines", negative="", seed=42, seed_mode="fixed", steps=8, cfg=1,
            sampler_name="euler", scheduler="simple", denoise=1, clip_mode="model_only",
            save_originals=True, tile_size=192, hidden=env, samplers=["euler","heun","euler"],
            schedulers=["simple","karras"])
        self.assertEqual(apply.call_count, 3)
        directory = Path(temp.name) / "loulan-xy" / run
        manifest = json.loads((directory / "manifest.json").read_bytes())
        rows = manifest["rows"]
        self.assertEqual(manifest["completed"], 24)
        self.assertEqual(len({(r["prompt_index"], r["weight"], r["sampler"], r["scheduler"])
                              for r in rows}), 24)
        self.assertEqual({r["seed"] for r in rows}, {"42"})
        self.assertEqual(len({r["filename"] for r in rows}), 24)
        pages = 0
        for image in render.render_saved_grids(directory, manifest, tile_size=128):
            image.close()
            pages += 1
        self.assertEqual(pages, 6)


if __name__ == "__main__":
    unittest.main()
