# loulan-xy

用相同的提示词、初始 Latent 和种子比较采样器、调度器、LoRA 和权重。一次排队生成对比总图、每个成功组合的带标签 PNG 和一份耗时表。三个节点使用 ComfyUI V3 接口，读取当前 KSampler 已注册的选项。

## 1.3.0 · LoRA 权重与采样组合

[查看更新说明](https://github.com/update-loulan/loulan-comfyui-xy/releases/tag/v1.3.0) · [下载 16 份示例工作流](https://github.com/update-loulan/loulan-comfyui-xy/releases/download/v1.3.0/Loulan-XY-v1.3.0-workflows.zip) · [下载节点安装包](https://github.com/update-loulan/loulan-comfyui-xy/releases/download/v1.3.0/loulan-xy-v1.3.0.zip)

在 `loulan-xy` 分类里选「LoRA 权重测试」。旧版独立节点的 ID 和控件顺序保持不变。如果装过独立版，升级前将旧的 `loulan-lora` 目录移出 `custom_nodes`，避免重复注册，然后重启 ComfyUI 并刷新页面。

1. 接入基础 MODEL、CLIP、VAE 和单帧、批量为 1 的 LATENT。点「选择 LoRA」勾选适配底模的文件。各款都从同一组输入独立加载，上游已加载的 LoRA 会保留在基准图里。
2. 测一款的多个权重可填 `0.5:1:0.1`，会从 0.5 跑到 1.0。多款同权重直接填 `1`。勾选「加入基准图」或在权重中包含 0，每条提示词的每个采样组合只加一张基准图。`follow` 让 CLIP 跟随权重，`model_only` 仅作用于模型。
3. 不接列表时使用本节点的两个下拉框。接入「采样器测试」或「调度器测试」的列表输出时，上游用途设为 `selection`。可以只接一个轴。连接两个轴后，横向比较 LoRA 和权重，纵向比较采样器与调度器组合。每个组合都使用右侧 LoRA 节点的步数、CFG、种子和去噪强度。
4. 提示词模式 `single` 保留整段，`lines` 每行一条，`blocks` 使用单独一行 `---` 分段。同一条提示词的所有结果共用种子。`increment` 仅在更换提示词时递增。接 Loulan-prompt 时请选择 `single`，每条提示词单独排队。

例如，1 款 LoRA 的 3 档权重加基准图，配合 2 个采样器和 2 个调度器，每条提示词生成 16 张。运行前先核对节点下方的预计数量。大图按页保存，IMAGE 输出第一页。点「查看结果」可筛选提示词与权重、滑动对比两张图、把各权重分别导出为 XY 图。收藏以采样器和调度器配对为单位。

LoRA 结果保存在 `output/loulan-xy/lora-<时间>-<编号>/`。每次运行新建目录。单图和 CSV 会标注权重、采样器、调度器、种子和采样耗时。可打开「另存无标签原图」。LoRA 测试会记录匹配层数，未匹配的组合会报告失败。原有纯采样 XY 的续跑功能保持不变。

### LoRA 示例

示例不绑定私人 LoRA。打开后选择本地文件再运行。

- [Anima 多权重](examples/lora/01-anima-lora-weights.json) · [Z-Image 多款对比](examples/lora/02-z-image-turbo-lora-compare.json) · [Anima 联动 Loulan-prompt](examples/lora/03-anima-lora-prompt-batch.json)
- 双轴交叉测试支持 [Krea 2 Turbo](examples/lora/04-krea-2-turbo-lora-xy.json) · [Ideogram 4.6](examples/lora/05-ideogram-4-6-lora-xy.json) · [MOSS Image](examples/lora/06-moss-image-lora-xy.json) · [Qwen Image 2.1](examples/lora/07-qwen-image-2-1-lora-xy.json) · [Anima](examples/lora/08-anima-lora-xy.json) · [Z-Image Turbo](examples/lora/09-z-image-turbo-lora-xy.json)

## Krea 2 Turbo 实测

用同一个种子比较三种采样器和两种调度器，均为 8 步、CFG 1。横向看同一调度器下的采样差异，纵向看同一采样器换调度器的效果。每格下方标出实际采样时间及相对基准 `res_2s / beta` 的速度。

[![Krea 2 Turbo 的 3×2 对比总图，列为 res_2s、Euler、Heun，行为 beta、simple](docs/images/krea-2-turbo/grid.webp)](docs/images/krea-2-turbo/grid.webp)

<details>
<summary>展开 6 张独立结果，点击可查看原尺寸与耗时</summary>

| 调度器 | res_2s | Euler | Heun |
| --- | --- | --- | --- |
| **beta** | [![res_2s / beta](docs/images/krea-2-turbo/res_2s-beta.webp)](docs/images/krea-2-turbo/res_2s-beta.webp) | [![Euler / beta](docs/images/krea-2-turbo/euler-beta.webp)](docs/images/krea-2-turbo/euler-beta.webp) | [![Heun / beta](docs/images/krea-2-turbo/heun-beta.webp)](docs/images/krea-2-turbo/heun-beta.webp) |
| **simple** | [![res_2s / simple](docs/images/krea-2-turbo/res_2s-simple.webp)](docs/images/krea-2-turbo/res_2s-simple.webp) | [![Euler / simple](docs/images/krea-2-turbo/euler-simple.webp)](docs/images/krea-2-turbo/euler-simple.webp) | [![Heun / simple](docs/images/krea-2-turbo/heun-simple.webp)](docs/images/krea-2-turbo/heun-simple.webp) |

</details>

[可下载的 Krea 2 Turbo 示例工作流](examples/krea-2-turbo-xy.json)使用静物提示词，可替换成自己的测试题材。

## 安装

在 ComfyUI Manager 的自定义节点列表中搜索 `loulan-xy`。核对显示名 **Loulan XY** 和发布者 `@update-loulan`，选择安装，再重启 ComfyUI。[查看 Comfy Registry 条目](https://registry.comfy.org/nodes/loulan-xy)

从仓库的 **Code → Download ZIP** 下载并解压，将包含 `__init__.py` 的目录命名为 `loulan-xy`，放入本机 ComfyUI 的 `custom_nodes/`，重启 ComfyUI 后搜索 `loulan-xy`。

## 从示例开始

将 [Anima 3×2 工作流](examples/anima-xy.json) 拖入画布。示例使用 `anima-base-v1.0.safetensors`、`qwen_3_06b_base.safetensors` 和 `qwen_image_vae.safetensors`，以相同的 seed 比较 3 个采样器 × 2 个调度器。点击运行，随后使用执行端的「查看结果」。

其他模型也有单独的示例。将对应 JSON 拖入画布，在加载器里选择已安装的模型权重、文本编码器和 VAE。每个示例使用中性静物提示词，同一矩阵中的所有组合共用固定种子。[Ideogram 4.6 dev](examples/ideogram-4-6-text-to-image-xy.json) · [Qwen Image 2.1](examples/qwen-image-2-1-xy.json) · [MOSS Image](examples/moss-image-xy.json) · [Krea 2 Turbo](examples/krea-2-turbo-xy.json) · [Z-Image Turbo](examples/z-image-turbo-xy.json)

也可以在节点搜索框输入 `loulan-xy`，把节点接进自己的文生图、图生图工作流。测试单位为一张静态图，使用单帧、batch size 为 1 的 Latent。

| 测试方式 | 连接方法 |
| --- | --- |
| 多种采样器，同一调度器 | 「采样器测试」设为 `test`，勾选采样器，选择固定调度器。 |
| 同一采样器，多种调度器 | 「调度器测试」设为 `test`，勾选调度器，选择固定采样器。 |
| 两轴交叉 | 一端设为 `selection` 并输出列表，连接另一端的相应列表输入。另一端设为 `test`。连接方向可以互换。 |

只在测试端连接 `model`、`positive`、`negative`、`latent`、`vae`。模型的 LoRA、采样模型设置等照常接在上游。每次测试端都按照它的 steps、CFG、denoise 执行。

## 1.2.1 更新说明

续跑时，XY 会检查接入模型分支的原生加载器所读取的控制图内容，以及模型补丁的路径、大小和修改时间。修复了 CFG 为 1 时部分采样器缺少负面条件的问题。涉及这些修复的旧测试在升级后可能会重新采样。[完整更新说明与 7 份示例下载](https://github.com/update-loulan/loulan-comfyui-xy/releases/tag/v1.2.1)

### 1.2.0 更新说明

试用 [Anima 收藏配对复测工作流](examples/anima-favorites-2x2.json)。示例只测 `euler / simple` 和 `heun / karras` 两组配对，每组分别用种子 42 和 43，共生成 4 张图。这个示例已打开「另存无标签原图」，原有 6 份工作流默认关闭该选项。[查看完整更新说明](https://github.com/update-loulan/loulan-comfyui-xy/releases/tag/v1.2.0)

- 采样器和调度器各自支持预设。在「勾选」里选好项目，输入预设名称并点「保存当前」。预设保存在本浏览器的当前站点，应用时会提示本机缺少的选项。
- 结果页单列每轮首次采样的耗时。首张可能包含加载时间。至少两个组合有后续成功记录时，按各组合这些记录的平均秒数标出最快与最慢。基准比值仍按同种子的实测耗时计算。
- 大矩阵开跑前会检查布局，按需缩小格子或自动分页。预览和「查看结果」提供全部页，节点的 IMAGE 输出为第一页。单图保存生成时的分辨率。
- 打开执行端的「另存无标签原图」可额外保存不带信息栏的 PNG。已有带标签单图且校验通过时，打开续跑可补存原图，无需重新采样。

## 选择、运行和续跑

- 点 Euler、RES、DPM++ 等家族按钮会替换当前勾选，之后可打开「勾选」搜索、增减。全选和清空分别针对当前轴。组合数随两个节点的有效选择变化。
- 运行时，普通矩阵按采样器分列、调度器分行。每一格从相同的原始 Latent 和 seed 生成起始噪声。底栏记录采样器、调度器、采样秒数。计时覆盖设备同步后的原生采样调用，VAE 解码、绘图和写盘另行处理。首格可能包含模型载入，算法自身的随机步骤也会影响画面。
- 打开「加入基准组合」并选择基准采样器、调度器。每个种子都有对应的基准时间，清单记录相对耗时和相对速度。若算法主要使用噪声序列端点（如 dpm_fast、dpm_adaptive），不同调度器可能产生很接近的结果。
- 默认每次排队都实际采样。要补图，沿用相同的测试名称和采样设置，打开「续跑同配置 / 只补缺图」。程序检查源输入签名及已保存单图的完整性，复用完整 PNG，重新计算缺失、损坏和失败的格子。中断时保留已经保存的单图。更换模型、输入或组合计划后会创建相应的新测试。
- 续跑会检查原生 ControlNet 的控制图内容。同名文件换图也会重新采样。无法可靠识别的输入（如部分第三方控制对象）会新建测试，避免沿用旧图。
- 部分组合报错会在总图和 CSV 保留位置与原因。全部失败时节点直接报错，保留诊断记录。中断、磁盘错误或显存不足会停止这轮任务，旧总图不再作为本轮结果显示。

## 收藏、细节与复测

1. 从执行端打开「查看结果」，在满意的组合上点收藏。
2. 需要检查细节时指定 A 和 B，用滑杆对比。框出一处细节，导出局部总图，所有格子都会使用同一相对位置。也可调整格子尺寸或交换横纵轴，直接重排已有图片。
3. 在结果页填入复测种子，发送给打开它的执行端。独立窗口可以复制配置并在执行端「导入复测」。回到画布检查组数，再点运行。收藏按**确切配对**测试，例如 3 个收藏 × 4 个种子产生 12 张图。复测矩阵按配对分列、种子分行。未收藏的基准组合不会额外加入。
4. 若有失败记录，可点「排除失败组合后复测」。只保留至少成功一次且没有失败记录的配对，同一配对在任一种子下失败都会排除。
5. 点击节点上的「退出收藏复测」即可恢复普通 XY 选择。再次排队之前可查看组合数。

## 输出

每轮使用 ComfyUI 输出目录下的独立子目录 `loulan-xy/<测试ID>/`。

| 内容 | 用途 |
| --- | --- |
| `grid.png`、`grid-002.png` 等 | 第一页与后续分页，小矩阵只生成一张总图 |
| `images/` | 原分辨率带信息栏的单图，文件名包含行列号、采样器、调度器与种子 |
| `originals/` | 按需保存的无标签原图，可在结果页打开单图下载 |
| `results.csv` | 各格的采样秒数、首张或后续标记、快慢排名、基准比值、状态、图像尺寸、文件名和错误信息 |
| `manifest.json` | 保存本轮计划、实际进度和文件校验信息，供查看与续跑使用 |
| `favorites.json`、`derived/` | 使用收藏、局部裁切或重排后生成的文件 |

迁移到其他安装时，将整个 `loulan-xy` 目录放入该实例的 `custom_nodes` 后重启。使用实例已有的 ComfyUI、PyTorch、NumPy、Pillow 和 aiohttp。

## 分享生成结果

ComfyUI 默认会把提示词和工作流写入生成的 PNG。若准备公开样图，可在生成时使用 ComfyUI 的 `--disable-metadata`。分享 CSV 或错误清单前，请检查其中的文件名和报错内容。结果查看器使用当前 ComfyUI 实例的输出目录；能够访问同一实例的人也可以浏览该目录里的 XY 测试。
