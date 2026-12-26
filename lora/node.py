"""Loulan LoRA, one V3 output node with native ComfyUI inputs."""

import comfy.samplers
import folder_paths
from comfy_api.latest import io

from .engine import run_test
from ..engine import available_schedulers


class LoulanLoraTest(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="LoulanLoraTest",
            display_name="loulan-xy · LoRA 权重测试",
            category="loulan-xy",
            search_aliases=["loulan-lora", "LoRA 批量测试", "LoRA test", "LoRA sweep", "LoRA XY", "权重测试", "批量对比"],
            description="单独运行可比较 LoRA 和权重。连接 XY 选择节点可同时遍历采样器和调度器。同一提示词始终共用种子与初始 Latent。",
            is_output_node=True,
            hidden=[io.Hidden.unique_id],
            inputs=[
                io.Model.Input("model", tooltip="接入基础模型。上游固定的 LoRA 会保留在所有测试中。"),
                io.Clip.Input("clip", tooltip="连接原始 CLIP。节点按各自的 LoRA 权重编码提示词。"),
                io.Vae.Input("vae"),
                io.Latent.Input("latent", tooltip="单帧、batch size 为 1。所有组合共用输入 Latent。"),
                io.MultiCombo.Input("loras", options=folder_paths.get_filename_list("loras"), default=[],
                                    display_name="选择 LoRA", chip=True, placeholder="勾选一款或多款 LoRA"),
                io.String.Input("weights", default="1.0", display_name="测试权重",
                                tooltip="逗号列表或 起点:终点:步长，如 0.5,0.7,1 或 0.4:1:0.1。0 代表基准。"),
                io.Boolean.Input("baseline", default=True, display_name="加入基准图",
                                 tooltip="每条提示词额外生成一次未叠加测试 LoRA 的结果。权重含 0 时自动加入。"),
                io.String.Input("prompt", multiline=True, default="", dynamic_prompts=False,
                                display_name="正向提示词", placeholder="输入提示词，或连接 Loulan-prompt 的 STRING 输出"),
                io.Combo.Input("prompt_mode", options=["single", "blocks", "lines"], default="single",
                               display_name="提示词模式", tooltip="single 整段一条，blocks 用单独一行 --- 分隔，lines 每行一条。"),
                io.String.Input("negative", multiline=True, default="", dynamic_prompts=False,
                                display_name="负向提示词", placeholder="所有测试共用，可留空"),
                io.Int.Input("seed", default=42, min=0, max=2**64-1, display_name="种子", control_after_generate=False),
                io.Combo.Input("seed_mode", options=["fixed", "increment"], default="fixed", display_name="种子模式",
                               tooltip="fixed 全程固定。increment 每换一条提示词加 1。同一条内的所有组合始终使用相同种子。"),
                io.Int.Input("steps", default=20, min=1, max=10000, display_name="采样步数"),
                io.Float.Input("cfg", default=4.0, min=0, max=100, step=0.1, display_name="CFG"),
                io.Combo.Input("sampler_name", options=list(comfy.samplers.KSampler.SAMPLERS), default="euler",
                               display_name="采样器"),
                io.Combo.Input("scheduler", options=available_schedulers(), default="simple", display_name="调度器"),
                io.Float.Input("denoise", default=1.0, min=0.01, max=1, step=0.01, display_name="去噪强度"),
                io.Combo.Input("clip_mode", options=["follow", "model_only"], default="follow",
                               display_name="CLIP 权重", tooltip="follow 跟随模型权重，model_only 仅加载模型部分，CLIP 不变。"),
                io.Boolean.Input("save_originals", default=False, display_name="另存无标签原图"),
                io.Int.Input("tile_size", default=384, min=128, max=2048, step=16, display_name="对比图格子最长边"),
                io.Custom("LOULAN_SAMPLERS").Input("samplers", optional=True, display_name="采样器列表",
                    tooltip="连接 XY 采样器的 selection 输出，覆盖下方的单一采样器。"),
                io.Custom("LOULAN_SCHEDULERS").Input("schedulers", optional=True, display_name="调度器列表",
                    tooltip="连接 XY 调度器的 selection 输出，覆盖下方的单一调度器。"),
            ],
            outputs=[io.Image.Output(display_name="对比图"), io.String.Output(display_name="结果目录名")],
        )

    @classmethod
    def fingerprint_inputs(cls, **kwargs):
        # A repeated Run should create a fresh result directory, even with a fixed seed.
        return float("nan")

    @classmethod
    def execute(cls, model, clip, vae, latent, loras, weights, baseline, prompt, prompt_mode,
                negative, seed, seed_mode, steps, cfg, sampler_name, scheduler, denoise,
                clip_mode, save_originals, tile_size, samplers=None, schedulers=None):
        grid, run_name, files = run_test(
            model=model, clip=clip, vae=vae, latent=latent, loras=loras, weights=weights,
            baseline=baseline, prompt=prompt, prompt_mode=prompt_mode, negative=negative,
            seed=seed, seed_mode=seed_mode, steps=steps, cfg=cfg, sampler_name=sampler_name,
            scheduler=scheduler, denoise=denoise, clip_mode=clip_mode,
            save_originals=save_originals, tile_size=tile_size, hidden=cls.hidden,
            samplers=samplers, schedulers=schedulers,
        )
        previews = [{"filename": f, "subfolder": f"loulan-xy/{run_name}", "type": "output"}
                    for f in files]
        return io.NodeOutput(grid, run_name, ui={"images": previews, "run_id": [run_name]})
