const $ = id => document.getElementById(id);
let state = { instances: [], models: [] }, busy = false, editing = null, lastSubmit = 0;
let text, lang;
let importSessions = [], importPicked = null, importLoaded = false;
const en = { subtitle: "Independent Codex homes, managed together.", refresh: "Refresh", add: "Add instance", defaultLabel: "Default Codex", defaultNote: "Manage in Magpie: Agents → Codex", empty: "Add a CODEX_HOME directory to get started.", footer: "Model selections take effect the next time the instance starts.", model: "Model", choose: "Choose a model…", managed: "Magpie on", original: "Original config", rename: "Rename", remove: "Remove", name: "Name", create: "Create the directory if it does not exist", cancel: "Cancel", save: "Save", working: "Updating…", timeout: "The backend has not answered yet. Refresh in a moment.", pending: "Another operation is still running.", removeAsk: "Remove this instance from MultiCodex? Its files and sessions will stay.", importOpen: "Import session", importTitle: "Import a Codex session", importTarget: "Target instance", importTargetPick: "Choose an instance…", importSource: "Recent sessions", importSourceLoading: "Reading recent sessions…", importSourcePick: "Choose a session…", importSourceEmpty: "No Codex sessions found", importRefresh: "Refresh list", importId: "Session ID", importIdPlaceholder: "Paste a session UUID, or choose one above", importPrompt: "Start a new session with a fixed init prompt instead of converting the history", importNoteConvert: "Creates a new Codex session in the target instance, like Magpie's “Continue in another agent”: messages, tool calls and images are kept; encrypted reasoning is dropped.", importNotePrompt: "Writes a Markdown transcript into the target instance and returns a command that starts a new session with a fixed init prompt to read it.", importRun: "Import", importWorking: "Importing…", importNoInstance: "Add an instance before importing.", importNeedsTarget: "Choose a target instance.", importNeedsId: "Choose a session or paste its session ID.", importDone: "Imported as a new session:", importReused: "Already imported; reusing the earlier session:", importPrepared: "Prepared a command for a new session.", importResumeHint: "Copy and run this command to continue:", importCopy: "Copy command", importCopied: "Copied", importFailed: "The import did not finish." };
const zh = { subtitle: "不同配置的 Codex，放在一起管理。", refresh: "刷新", add: "添加实例", defaultLabel: "主 Codex", defaultNote: "在 Magpie「Agent → Codex」中管理", empty: "添加一个 CODEX_HOME 目录，即可开始管理。", footer: "模型选择在下次启动实例时生效。", model: "模型", choose: "选择模型…", managed: "Magpie 接管", original: "使用原配置", rename: "重命名", remove: "移除", name: "名称", create: "目录不存在时创建", cancel: "取消", save: "保存", working: "正在更新…", timeout: "后台暂未返回，请稍后刷新。", pending: "另一个操作正在处理中。", removeAsk: "从 MultiCodex 中移除此实例？配置文件和会话仍会保留。", importOpen: "导入会话", importTitle: "导入 Codex 会话", importTarget: "目标实例", importTargetPick: "选择实例…", importSource: "最近的会话", importSourceLoading: "正在读取最近的会话…", importSourcePick: "选择会话…", importSourceEmpty: "没有可导入的 Codex 会话", importRefresh: "刷新列表", importId: "会话 ID", importIdPlaceholder: "粘贴会话 UUID，或在上方选择", importPrompt: "用新会话读取已有会话（固定 init prompt，不转换历史）", importNoteConvert: "在目标实例中生成新的 Codex 会话，和 Magpie「换 Agent 继续」相同：保留对话、工具调用和图片，丢弃加密的推理内容。", importNotePrompt: "在目标实例中生成 Markdown 对话记录，并给出启动新会话的命令；新会话会用固定 init prompt 先读取它。", importRun: "导入", importWorking: "正在导入…", importNoInstance: "请先添加实例再导入。", importNeedsTarget: "请选择目标实例。", importNeedsId: "请选择会话或粘贴会话 ID。", importDone: "已导入为新会话：", importReused: "此前已导入，复用已有会话：", importPrepared: "已准备新会话的启动命令。", importResumeHint: "复制并运行下面的命令继续：", importCopy: "复制命令", importCopied: "已复制", importFailed: "导入没有完成。" };

function element(tag, content, className) {
  const e = document.createElement(tag);
  if (content !== undefined) e.textContent = content;
  if (className) e.className = className;
  return e;
}
function status(message, error = false) { $("status").textContent = message; $("status").className = error ? "error" : ""; }
function render() {
  $("instances").replaceChildren();
  $("default-path").textContent = state.defaultHome || "~/.codex";
  $("empty").hidden = state.instances.length > 0;
  for (const item of state.instances) {
    const card = element("article", undefined, "instance"); card.dataset.instance = item.id;
    const top = element("div", undefined, "instance-top");
    const icon = element("span", "›_", "agent-icon"); icon.setAttribute("aria-hidden", "true");
    const identity = element("div", undefined, "identity");
    identity.append(element("h2", item.name), element("code", item.home, "home"));
    top.append(icon, identity);
    const toggle = element("button", item.enabled ? text.managed : text.original, "switch");
    toggle.type = "button"; toggle.setAttribute("role", "switch"); toggle.setAttribute("aria-checked", String(item.enabled)); toggle.setAttribute("aria-label", item.name+" · "+text.managed);
    toggle.addEventListener("click", () => send("toggle", { id: item.id, enabled: !item.enabled }));
    const label = element("label", undefined, "model-field"), select = element("select");
    label.append(element("span", text.model));
    select.setAttribute("aria-label", item.name+" · "+text.model);
    const initial = element("option", text.choose); initial.value = ""; select.append(initial);
    const models = [...state.models];
    const current = item.model || item.lastModel;
    if (current && !models.some(m => m.id === current)) models.unshift({ id: current, name: current });
    for (const model of models) { const option = element("option", model.name); option.value = model.id; select.append(option); }
    select.value = current || "";
    select.addEventListener("change", () => { if (select.value) send("model", { id: item.id, model: select.value }); });
    label.append(select); top.append(label, toggle); card.append(top);
    const bottom = element("div", undefined, "bottom");
    bottom.append(element("code", item.launch, "launch"));
    const actions = element("div", undefined, "instance-actions");
    const rename = element("button", text.rename, "quiet"); rename.type = "button"; rename.addEventListener("click", () => edit(item));
    const remove = element("button", text.remove, "quiet"); remove.type = "button"; remove.addEventListener("click", () => send("remove", { id: item.id }));
    actions.append(rename, remove); bottom.append(actions); card.append(bottom); $("instances").append(card);
  }
  document.querySelectorAll("button,select").forEach(e => { e.disabled = busy && e.id !== "import-cancel"; });
}
function edit(item = null) {
  editing = item;
  $("editor-title").textContent = item ? text.rename : text.add;
  $("instance-name").value = item?.name || "";
  $("instance-home").value = "";
  $("path-row").hidden = $("create-row").hidden = Boolean(item);
  $("instance-home").required = !item;
  $("instance-create").checked = false;
  $("editor").showModal(); $("instance-name").focus();
}
async function send(action, args = {}, quiet = false) {
  if (busy) return null;
  busy = true; if (!quiet) status(text.working); render();
  try {
    const latest = await magpie.options.get();
    if (latest.request) throw new Error(text.pending);
    const id = Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, "0")).join("");
    const delay = Math.max(0, lastSubmit+1200-Date.now());
    if (delay) await new Promise(r => setTimeout(r, delay));
    lastSubmit = Date.now();
    await magpie.options.set({ schema: 1, request: { id, action, args } });
    for (let attempt = 0; attempt < 100; attempt++) {
      await new Promise(r => setTimeout(r, 500));
      const options = await magpie.options.get();
      if (options.result?.id === id) {
        if (options.state) state = options.state;
        if (!quiet) status(options.result.message, !options.result.ok);
        return options.result;
      }
    }
    throw new Error(text.timeout);
  } catch (error) {
    if (!quiet) status(error.message, true);
    return { ok: false, message: error.message };
  }
  finally { busy = false; render(); }
}

function importError(message) {
  const node = $("import-status");
  node.textContent = message;
  node.className = "import-status error";
}
function importInfo(message) {
  const node = $("import-status");
  node.textContent = message;
  node.className = "import-status";
}
function updateImportNote() {
  $("import-note").textContent = $("import-prompt").checked ? text.importNotePrompt : text.importNoteConvert;
}
function sourceName(session) {
  return session.source === "default" ? text.defaultLabel : (session.source || "Codex");
}
function sessionOption(session, index) {
  const when = new Date(session.updated);
  const stamp = isNaN(when.getTime()) ? "" : when.toLocaleString(lang, { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" });
  const title = (session.title || session.id).replace(/\s+/g, " ").slice(0, 96);
  const option = element("option", [title, sourceName(session), stamp].filter(Boolean).join(" · "));
  option.value = String(index);
  return option;
}
function renderImportTargets() {
  const select = $("import-target");
  select.replaceChildren();
  const placeholder = element("option", text.importTargetPick);
  placeholder.value = "";
  select.append(placeholder);
  for (const item of state.instances) {
    const option = element("option", item.name + " — " + item.home);
    option.value = item.id;
    select.append(option);
  }
  if (state.instances.length === 1) select.value = state.instances[0].id;
}
async function loadImportSessions() {
  const select = $("import-source");
  const loading = element("option", text.importSourceLoading);
  loading.value = "";
  select.replaceChildren(loading);
  importSessions = []; importPicked = null; importLoaded = false;
  const result = await send("sessions", {}, true);
  if (result === null) {
    select.replaceChildren(element("option", text.importSourceEmpty));
    importError(text.pending);
    return;
  }
  if (!result?.ok) {
    select.replaceChildren(element("option", text.importSourceEmpty));
    importError(result?.message || text.importFailed);
    return;
  }
  importSessions = result.data?.sessions || [];
  importLoaded = true;
  fillImportSessions();
}
function openImport() {
  importPicked = null;
  $("import-id").value = "";
  $("import-id").placeholder = text.importIdPlaceholder;
  $("import-prompt").checked = false;
  $("import-result").hidden = true;
  $("import-command").textContent = "";
  $("import-status").textContent = state.instances.length ? "" : text.importNoInstance;
  $("import-status").className = state.instances.length ? "import-status" : "import-status error";
  renderImportTargets();
  updateImportNote();
  $("importer").showModal();
  if (importLoaded) fillImportSessions();
  else loadImportSessions();
}
function fillImportSessions() {
  const select = $("import-source");
  select.replaceChildren();
  if (!importSessions.length) {
    const empty = element("option", text.importSourceEmpty);
    empty.value = "";
    select.append(empty);
    return;
  }
  const pick = element("option", text.importSourcePick);
  pick.value = "";
  select.append(pick);
  importSessions.forEach((session, index) => select.append(sessionOption(session, index)));
}
async function copyText(value) {
  try {
    if (magpie.copy) { await magpie.copy(value); return true; }
  } catch {}
  try { await navigator.clipboard.writeText(value); return true; } catch { return false; }
}
async function runImport() {
  const target = $("import-target").value;
  const identity = $("import-id").value.trim();
  if (!state.instances.length) return importError(text.importNoInstance);
  if (!target) return importError(text.importNeedsTarget);
  if (!identity) return importError(text.importNeedsId);
  $("import-result").hidden = true;
  importInfo(text.importWorking);
  const args = {
    target,
    sourceId: identity,
    mode: $("import-prompt").checked ? "prompt" : "convert",
    lang: lang.startsWith("zh") ? "zh" : "en",
  };
  if (importPicked && importPicked.id === identity) args.sourcePath = importPicked.path;
  const result = await send("import", args, true);
  if (result === null) return importError(text.pending);
  if (!result?.ok) return importError(result?.message || text.importFailed);
  const data = result.data || {};
  const headline = data.mode === "prompt"
    ? text.importPrepared
    : (data.reused ? text.importReused : text.importDone) + " " + (data.id || "");
  $("import-result-text").textContent = headline;
  $("import-resume-hint").textContent = text.importResumeHint;
  $("import-command").textContent = data.command || "";
  $("import-copy").textContent = text.importCopy;
  $("import-result").hidden = false;
  importInfo(data.mode === "prompt" ? text.importPrepared : headline);
  $("import-copy").onclick = async () => {
    if (await copyText(data.command || "")) $("import-copy").textContent = text.importCopied;
  };
}
magpie.ready.then(async () => {
  lang = magpie.theme?.lang || navigator.language || "en";
  text = lang.startsWith("zh") ? zh : en;
  for (const [id, key] of Object.entries({ subtitle: "subtitle", refresh: "refresh", add: "add", "import-open": "importOpen", "default-label": "defaultLabel", "default-note": "defaultNote", empty: "empty", footer: "footer", "name-label": "name", "create-label": "create", cancel: "cancel", save: "save", "import-title": "importTitle", "import-target-label": "importTarget", "import-source-label": "importSource", "import-id-label": "importId", "import-prompt-label": "importPrompt", "import-run": "importRun", "import-cancel": "cancel", "import-copy": "importCopy", "import-refresh": "importRefresh" })) $(id).textContent = text[key];
  $("add").addEventListener("click", () => edit());
  $("refresh").addEventListener("click", () => send("refresh"));
  $("import-open").addEventListener("click", openImport);
  $("import-refresh").addEventListener("click", loadImportSessions);
  $("import-cancel").addEventListener("click", () => $("importer").close());
  $("import-run").addEventListener("click", runImport);
  $("import-prompt").addEventListener("change", updateImportNote);
  $("import-source").addEventListener("change", () => {
    const index = $("import-source").value;
    if (index === "") { importPicked = null; return; }
    importPicked = importSessions[Number(index)] || null;
    if (importPicked) $("import-id").value = importPicked.id;
  });
  $("import-id").addEventListener("input", () => {
    if (!importPicked || importPicked.id !== $("import-id").value.trim()) importPicked = null;
  });
  $("cancel").addEventListener("click", () => $("editor").close());
  $("save").addEventListener("click", () => {
    if (!$("instance-name").reportValidity() || (!editing && !$("instance-home").reportValidity())) return;
    const args = editing ? { id: editing.id, name: $("instance-name").value } : { name: $("instance-name").value, home: $("instance-home").value, create: $("instance-create").checked };
    const action = editing ? "rename" : "add";
    $("editor").close(); send(action, args);
  });
  $("instance-form").addEventListener("keydown", event => {
    if (event.key === "Enter") { event.preventDefault(); $("save").click(); }
  });
  const options = await magpie.options.get();
  if (options.state) state = options.state;
  render();
  if (!options.state) send("refresh");
}).catch(error => status(error.message, true));
