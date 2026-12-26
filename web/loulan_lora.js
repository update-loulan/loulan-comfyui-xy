import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const TYPE = "LoulanLoraTest";
const panels = new WeakMap();
const SCALE = 1_000_000;
const tracked = ["loras", "weights", "baseline", "prompt", "prompt_mode"];
const axes = [
  { input: "samplers", local: "sampler_name", type: "LoulanXYSampler", label: "采样器" },
  { input: "schedulers", local: "scheduler", type: "LoulanXYScheduler", label: "调度器" },
];
const widget = (node, key) => node.widgets?.find(w => w.name === key);
const value = (node, key) => widget(node, key)?.value;
const linked = (node, key) => node.inputs?.some(i => i.name === key && i.link != null);
const pathKey = name => name.replaceAll("\\", "/");
let registeredNames = [];

function choices(node) {
  const w = widget(node, "loras");
  const names = w?.inputSpec?.options ?? w?.options?.values;
  return Array.isArray(names) ? names : registeredNames;
}

function selected(node) {
  const raw = value(node, "loras");
  if (!Array.isArray(raw)) return [];
  // A workflow moved between Windows and Linux can use either separator.
  const names = new Map(raw.filter(name => typeof name === "string").map(name => [pathKey(name), name]));
  return [...names.values()];
}

function commit(node, key, next) {
  const item = widget(node, key);
  if (!item || linked(node, key)) return;
  const graph = node.graph;
  graph?.beforeChange?.();
  try {
    item.value = next;
    // Vue MultiCombo calls the widget callback from its own setter.
    if (!item.component) item.callback?.call(item, next, app.canvas, node);
  } finally {
    graph?.afterChange?.();
    graph?.change?.();
    node.setDirtyCanvas?.(true, true);
    panels.get(node)?.refresh();
  }
}

// Keep inclusive decimal ranges exact, even for descending steps and zero crossings.
function scaled(input) {
  if (!/^[+-]?(?:\d+(?:\.\d{0,6})?|\.\d{1,6})$/.test(input)) {
    throw Error("请输入普通小数，最多 6 位小数");
  }
  if (Math.abs(Number(input)) > 100) throw Error("权重和步长需在 -100 至 100 之间");
  return Math.round(Number(input) * SCALE);
}

function parseWeights(input) {
  const weights = new Set();
  const items = String(input ?? "").replace(/\s*[:：]\s*/g, ":").split(/[,，;；\s]+/).filter(Boolean);
  if (!items.length) throw Error("请填入权重或选择下方预设");
  for (const token of items) {
    const parts = token.split(":");
    if (parts.length === 1) {
      weights.add(scaled(token));
    } else {
      if (parts.length !== 3) throw Error("范围请填写起点、终点和步长，如 0.4:1:0.1");
      const [a, b, step] = parts.map(scaled);
      if (!step) throw Error("步长不能为 0");
      if ((b - a) * step < 0) throw Error("从高到低时用负步长，从低到高时用正步长");
      if (Math.floor(Math.abs((b - a) / step)) >= 256) throw Error("最多 256 个不同权重");
      for (let n = a; step > 0 ? n <= b : n >= b; n += step) weights.add(n);
    }
    if (weights.size > 256) throw Error("最多 256 个不同权重");
  }
  return [...weights].map(n => n / SCALE);
}

function promptCount(node) {
  if (linked(node, "prompt") || linked(node, "prompt_mode")) return null;
  const text = String(value(node, "prompt") ?? "").replace(/\r\n?/g, "\n");
  switch (value(node, "prompt_mode")) {
    case "lines": return text.split("\n").filter(s => s.trim()).length;
    case "blocks": return text.split(/^[ \t]*---[ \t]*$/m).filter(s => s.trim()).length;
    default: return text.trim() ? 1 : 0;
  }
}

function readAxis(node, axis) {
  const index = node.inputs?.findIndex(i => i.name === axis.input) ?? -1;
  if (index < 0 || node.inputs[index].link == null) return { ...axis, count: 1 };
  let source = node.getInputNode?.(index);
  const seen = new Set();
  while (source && !seen.has(source) && source.inputs?.length === 1 &&
         /reroute/i.test(source.comfyClass ?? source.type)) {
    seen.add(source);
    source = source.getInputNode?.(0);
  }
  const result = { ...axis, connected: true, count: null };
  if ((source?.comfyClass ?? source?.type) !== axis.type) return result;
  result.test = !linked(source, "mode") && value(source, "mode") === "test";
  const names = value(source, "selection");
  if (!linked(source, "selection") && Array.isArray(names)) result.count = new Set(names).size;
  return result;
}

function estimate(node, count, inputs) {
  const empty = inputs.find(a => a.count === 0);
  if (empty) throw Error("0 张 · 请在上游至少勾选一个" + empty.label);
  const unknown = inputs.filter(a => a.count == null);
  if (unknown.length) return ["外接" + unknown.map(a => a.label).join("、") + "列表 · 运行时确定数量"];
  if (["loras", "weights", "baseline"].some(k => linked(node, k))) {
    return ["使用外部参数 · 运行时确定数量"];
  }
  if (!count) return ["请选择要对比的 LoRA"];
  const weights = parseWeights(value(node, "weights"));
  const baseline = !!value(node, "baseline") || weights.includes(0);
  const levels = weights.length - Number(weights.includes(0));
  const each = count * levels + Number(baseline);
  const rows = promptCount(node);
  if (rows === 0) throw Error("请填写提示词，或连接提示词节点");
  const details = levels ? count + " 个 LoRA × " + levels + " 档" + (baseline ? " + 1 基准" : "") : "1 张基准图";
  const [samplers, schedulers] = inputs;
  const total = (rows ?? 1) * each * samplers.count * schedulers.count;
  const large = total > 100;
  const amount = rows == null ? "外接提示词 · 每条 " + total + " 张" : "共 " + total + " 张";
  const prompts = rows == null ? "" : rows + " 条词 × ";
  const factors = inputs.some(a => a.connected)
    ? " × " + inputs.map(a => a.count + " " + a.label).join(" × ") : "";
  return [amount + " · " + prompts + "(" + details + ")" + factors + (large ? " · 数量较多" : ""), large];
}

function element(tag, role, text) {
  const el = document.createElement(tag);
  if (role) el.dataset.role = role;
  if (text != null) el.textContent = text;
  return el;
}

function button(role, text, action, title) {
  const b = element("button", role, text);
  b.type = "button";
  if (title) b.title = title;
  b.addEventListener("click", action);
  return b;
}

function dialog(node, kind, label) {
  const panel = panels.get(node);
  const dlg = element("dialog");
  dlg.className = "loulan-lora-dialog loulan-lora-" + kind;
  dlg.setAttribute("aria-label", label);
  dlg.append(element("strong", "heading", label));
  dlg.addEventListener("keydown", event => event.stopPropagation());
  dlg.addEventListener("close", () => {
    if (panel.dialog === dlg) panel.dialog = null;
    dlg.remove();
  }, { once: true });
  panel.dialog = dlg;
  document.body.append(dlg);
  return dlg;
}

function picker(node) {
  const dlg = dialog(node, "picker", "选择 LoRA");
  const known = new Set(choices(node));
  const local = new Map([...known].map(name => [pathKey(name), name]));
  const picks = new Set(selected(node).map(name => local.get(pathKey(name)) ?? name));
  const folders = new Set();
  const entries = [...new Set([...known, ...picks])].map(name => {
    const path = pathKey(name);
    const split = path.lastIndexOf("/") + 1;
    const folder = path.slice(0, split);
    for (let i = folder.indexOf("/"); i >= 0; i = folder.indexOf("/", i + 1)) {
      folders.add(folder.slice(0, i + 1));
    }
    return { name, folder, file: path.slice(split), search: path.toLowerCase(), missing: !known.has(name) };
  });
  const bar = element("div", "filters");
  const query = element("input", "search");
  query.type = "search";
  query.placeholder = "搜索文件名或目录";
  query.setAttribute("aria-label", query.placeholder);
  const folder = element("select", "folder");
  folder.setAttribute("aria-label", "按目录筛选");
  folder.add(new Option("全部目录", ""));
  folder.add(new Option("仅根目录", "."));
  for (const path of [...folders].sort((a, b) => a.localeCompare(b, "zh-CN", { numeric: true }))) {
    folder.add(new Option(path, path));
  }
  bar.append(query, folder);
  const only = element("input", "selected-only");
  only.type = "checkbox";
  const label = element("label");
  label.append(only, "只看已选");
  const actions = element("div", "actions");
  const list = element("div", "list");
  const status = element("output", "selection-count");
  const pageSize = 80;
  let page = 0, filtered = [];

  function change(entries, enabled) {
    for (const { name, missing } of entries) {
      if (!enabled) picks.delete(name);
      else if (!missing) picks.add(name);
    }
    render();
  }

  const all = button("all", "全选筛选结果", () => change(filtered, true), "包含筛选结果的所有分页，保留其他已选文件");
  const remove = button("unselect", "取消筛选项", () => change(filtered, false));
  const clear = button("clear", "清空全部", () => { picks.clear(); render(); });
  const prev = button("prev", "上一页", () => { page--; render(); });
  const next = button("next", "下一页", () => { page++; render(); });
  const pageInfo = element("span", "page");
  const apply = button("apply", "完成", () => {
    commit(node, "loras", [...picks]);
    dlg.close();
  });
  const footer = element("footer");
  footer.append(prev, pageInfo, next, status, button("cancel", "取消", () => dlg.close()), apply);
  actions.append(all, remove, clear, label);

  function updateStatus() {
    status.textContent = "已选 " + picks.size + " · 符合 " + filtered.length;
    clear.disabled = !picks.size;
    all.disabled = !filtered.some(e => !e.missing && !picks.has(e.name));
    remove.disabled = !filtered.some(e => picks.has(e.name));
  }

  function render() {
    const terms = query.value.toLowerCase().replaceAll("\\", "/").split(/\s+/).filter(Boolean);
    filtered = entries.filter(e => (!only.checked || picks.has(e.name))
      && (folder.value === "." ? !e.folder : e.folder.startsWith(folder.value))
      && terms.every(term => e.search.includes(term)));
    const pages = Math.max(1, Math.ceil(filtered.length / pageSize));
    page = Math.max(0, Math.min(page, pages - 1));
    prev.disabled = page === 0;
    next.disabled = page === pages - 1;
    prev.hidden = pageInfo.hidden = next.hidden = pages === 1;
    pageInfo.textContent = page + 1 + " / " + pages;
    const fragment = document.createDocumentFragment();
    for (const item of filtered.slice(page * pageSize, (page + 1) * pageSize)) {
      const row = element("label", "file");
      row.title = item.name;
      const checkbox = element("input");
      checkbox.type = "checkbox";
      checkbox.value = item.name;
      checkbox.checked = picks.has(item.name);
      checkbox.disabled = item.missing && !checkbox.checked;
      checkbox.onchange = () => {
        if (checkbox.checked) picks.add(item.name);
        else picks.delete(item.name);
        if (only.checked) render();
        else {
          checkbox.disabled = item.missing && !checkbox.checked;
          updateStatus();
        }
      };
      row.append(checkbox, element("span", null, item.file), element("small", null,
        item.missing ? "本机缺少 · " + item.folder : item.folder || "根目录"));
      fragment.append(row);
    }
    if (!filtered.length) fragment.append(element("p", null, known.size ? "没有匹配的文件" : "当前未检测到 LoRA 文件"));
    list.replaceChildren(fragment);
    updateStatus();
  }

  const refilter = () => { page = 0; render(); list.scrollTop = 0; };
  query.oninput = folder.onchange = only.onchange = refilter;
  prev.addEventListener("click", () => { list.scrollTop = 0; });
  next.addEventListener("click", () => { list.scrollTop = 0; });
  dlg.append(bar, actions, list, footer);
  render();
  dlg.showModal();
  query.focus();
}

function rangePicker(node) {
  const dlg = dialog(node, "range", "设置权重范围");
  const fields = element("div", "range-fields");
  const parts = String(value(node, "weights")).replace(/\s*[:：]\s*/g, ":").trim().split(":");
  const defaults = parts.length === 3 ? parts : ["0.5", "1.0", "0.1"];
  const inputs = ["start", "end", "step"].map((role, i) => {
    const label = element("label", null, ["起点", "终点", "步长"][i]);
    const input = element("input", role);
    input.type = "text";
    input.value = defaults[i];
    input.maxLength = 20;
    label.append(input);
    fields.append(label);
    return input;
  });
  const result = element("output", "preview");
  const expression = () => inputs.map(input => input.value.trim()).join(":");
  const apply = button("apply", "应用", () => {
    if (!check()) return;
    commit(node, "weights", expression());
    dlg.close();
  });
  function check() {
    try {
      for (const input of inputs) scaled(input.value.trim());
      const values = parseWeights(expression());
      const sample = values.length <= 10 ? values.join("、") : values.slice(0, 6).join("、") + " … " + values.at(-1);
      result.textContent = values.length + " 个权重 · " + sample;
      result.dataset.warning = "false";
      apply.disabled = false;
      return true;
    } catch (error) {
      result.textContent = error.message;
      result.dataset.warning = "true";
      apply.disabled = true;
      return false;
    }
  }
  for (const input of inputs) input.oninput = check;
  const footer = element("footer");
  footer.append(button("cancel", "取消", () => dlg.close()), apply);
  dlg.append(fields, result, element("small", null,
    "包含能按步长抵达的终点。权重 0 与基准图只计算一次。"), footer);
  check();
  dlg.showModal();
  inputs[0].select();
}

function openReview(node) {
  const route = "/loulan-xy/review";
  const url = new URL(api.apiURL?.(route) ?? api.fileURL?.(route) ?? (api.api_base ?? "") + route, location.origin);
  const run = node.properties?.loulan_xy_run;
  if (run) url.searchParams.set("run", run);
  window.open(url.href, "_blank", "noopener");
}

function install(node) {
  if (panels.has(node)) return;
  const root = element("div");
  root.className = "loulan-lora-panel";
  const summary = element("output", "count");
  const overrides = element("output", "overrides");
  overrides.hidden = true;
  const row = element("div", "tools");
  const pick = button("pick", "选择 LoRA", () => picker(node));
  const single = button("weight-single", "1.0", () => commit(node, "weights", "1.0"), "单权重 · 1.0");
  const quick = button("weight-quick", "0.6 / 0.8 / 1.0",
    () => commit(node, "weights", "0.6, 0.8, 1.0"), "替换为 3 个常用权重");
  const range = button("weight-range", "自定范围", () => rangePicker(node));
  const review = button("review", "查看结果", () => openReview(node), "在新窗口打开结果查看器");
  row.append(pick, single, quick, range, review);
  root.append(summary, overrides, row);
  for (const event of ["pointerdown", "dblclick", "wheel"]) root.addEventListener(event, e => e.stopPropagation());
  node.addDOMWidget("loulan_lora_controls", "loulan_lora_controls", root, {
    serialize: false, getMinHeight: () => 96, getMaxHeight: () => 128,
  });
  // Leave room for the prompt fields and buttons when adding a fresh node.
  // A loaded workflow will subsequently restore its own size.
  node.setSize?.([Math.max(520, node.size?.[0] ?? 0), Math.max(860, node.size?.[1] ?? 0)]);

  let removed = false, timer;
  const disabled = new Map();
  function restore(item) {
    item.disabled = disabled.get(item);
    disabled.delete(item);
  }
  function stopWatching() {
    if (timer != null) window.clearInterval(timer);
    timer = null;
    for (const item of disabled.keys()) restore(item);
  }
  function readInputs() { return axes.map(axis => readAxis(node, axis)); }
  function syncInputs(inputs) {
    const external = inputs.filter(a => a.connected);
    const overridden = external.map(a => widget(node, a.local)).filter(Boolean);
    for (const item of disabled.keys()) if (!overridden.includes(item)) restore(item);
    for (const item of overridden) {
      if (!disabled.has(item)) disabled.set(item, item.disabled);
      item.disabled = true;
    }
    overrides.hidden = !external.length;
    if (!external.length) { stopWatching(); return; }
    const testing = external.filter(a => a.test);
    const labels = list => list.map(a => a.label).join("、");
    overrides.textContent = overrides.title = "外接列表覆盖本地" + labels(external) +
      (testing.length ? " · 请将上游" + labels(testing) + "用途改为 selection" : " · 断开后恢复");
    overrides.dataset.warning = String(!!testing.length);
    // Other nodes may edit selections directly, including via presets or reroutes.
    // Watch only connected lists without replacing any upstream callbacks.
    if (timer == null && node.graph) timer = window.setInterval(() => {
      if (!node.graph) { stopWatching(); return; }
      const next = readInputs();
      if (next.some((a, i) => a.connected !== panel.inputs[i].connected ||
          a.count !== panel.inputs[i].count || a.test !== panel.inputs[i].test)) panel.refresh(next);
    }, 300);
  }
  const panel = {
    refresh(inputs) {
      if (removed) return;
      inputs ??= readInputs();
      panel.inputs = inputs;
      syncInputs(inputs);
      const count = selected(node).length;
      pick.disabled = !!linked(node, "loras");
      pick.textContent = pick.disabled ? "外接 LoRA" : "选择 LoRA (" + count + ")";
      single.disabled = quick.disabled = range.disabled = !!linked(node, "weights");
      if (panel.progress) {
        summary.textContent = summary.title = panel.progress;
        summary.dataset.warning = "false";
        return;
      }
      try {
        const [text, warn] = estimate(node, count, inputs);
        summary.textContent = summary.title = text;
        summary.dataset.warning = String(!!warn);
      } catch (error) {
        summary.textContent = summary.title = error.message;
        summary.dataset.warning = "true";
      }
    },
  };
  panels.set(node, panel);
  let scheduled = false;
  function changed() {
    if (scheduled) return;
    scheduled = true;
    queueMicrotask(() => { scheduled = false; panel.refresh(); });
  }
  // Chain only this node's hooks and preserve existing callbacks.
  function after(owner, key, action) {
    const previous = owner[key];
    owner[key] = function (...args) {
      const result = previous?.apply(this, args);
      action();
      return result;
    };
  }
  for (const name of tracked) {
    const w = widget(node, name);
    if (w) after(w, "callback", changed);
  }
  for (const hook of ["onConnectionsChange", "onConfigure", "onWidgetChanged"]) after(node, hook, changed);
  after(node, "onAdded", () => { removed = false; changed(); });
  after(node, "onRemoved", () => {
    removed = true;
    stopWatching();
    panel.dialog?.close();
    panel.progress = "";
  });
  changed();
}

function activeNode(id) {
  // Progress events use strings, while some graph versions index nodes by number.
  for (const graph of [app.graph, app.rootGraph]) {
    const node = graph?.getNodeById?.(id) ??
      (/^\d+$/.test(id) ? graph?.getNodeById?.(Number(id)) : null);
    if (panels.has(node)) return node;
  }
}

app.registerExtension({
  name: "loulan.lora.comparison",
  setup() {
    const css = element("link");
    css.rel = "stylesheet";
    css.href = new URL("./loulan_lora.css", import.meta.url).href;
    document.head.append(css);
    let running;
    function clearProgress() {
      const panel = running?.deref();
      if (panel) { panel.progress = ""; panel.refresh(); }
      running = null;
    }
    api.addEventListener("loulan-lora-progress", ({ detail: d }) => {
      if (!d) return;
      const panel = panels.get(activeNode(d.node_id));
      if (running?.deref() !== panel) clearProgress();
      if (!panel) return;
      running = new WeakRef(panel);
      if (d.phase === "rendering") panel.progress = "正在拼接对比图";
      else if (d.phase === "sampling") panel.progress = [
        "采样 " + d.index + "/" + d.total,
        [d.sampler, d.scheduler].filter(Boolean).join(" / "),
        "第 " + d.prompt_index + " 条",
        d.lora ? "权重 " + d.weight + " · " + pathKey(d.lora).split("/").pop() : "基准图",
      ].filter(Boolean).join(" · ");
      else { clearProgress(); return; }
      panel.refresh();
    });
    for (const event of ["execution_start", "execution_error", "execution_interrupted", "execution_success"]) {
      api.addEventListener(event, clearProgress);
    }
  },
  beforeRegisterNodeDef(nodeType, data) {
    if (data.name !== TYPE) return;
    const spec = data.input?.required?.loras ?? data.input?.optional?.loras;
    registeredNames = Array.isArray(spec?.[0]) ? spec[0] : spec?.[1]?.options ?? [];
    const previous = nodeType.prototype.onExecuted;
    nodeType.prototype.onExecuted = function (result) {
      const returned = previous?.apply(this, arguments);
      const run = Array.isArray(result?.run_id) ? result.run_id[0] : result?.run_id;
      if (typeof run === "string" && run) {
        this.properties ??= {};
        this.properties.loulan_xy_run = run;
      }
      const panel = panels.get(this);
      if (panel) { panel.progress = ""; panel.refresh(); }
      return returned;
    };
  },
  nodeCreated(node) {
    if ((node.comfyClass ?? node.type) === TYPE) install(node);
  },
  loadedGraphNode(node) {
    if (panels.has(node)) queueMicrotask(() => panels.get(node).refresh());
  },
});
