/* NovelWriter Studio 前端交互引擎 (Editorial Ink UI) */

const RULE_LABELS = {
  banned_cliche: "禁词 / AI 烂梗",
  repetition_density: "局部高频重复",
  brick_paragraph: "段落过长（砖头段）",
  unclosed_quotes: "中文引号未闭合",
  markup_leak: "格式标记泄漏",
  character_typo: "人名疑似错别字",
  negation_contrast: "隐性否定转折（AI腔）",
  redundant_dash: "冗余解释破折号",
};

const STAGE_LABELS = {
  planning: "细纲规划",
  writing: "正文写作",
  surgery: "微创手术",
  diagnose: "读者诊断",
  keyword_bank_plan: "细纲词库生成",
  keyword_bank_write: "正文词库生成",
};

const MODEL_SHORT_TAGS = {
  "claude-opus-4-6": "文笔第1",
  "claude-sonnet-5-6": "质感均衡",
  "claude-haiku-5-5": "平民质感",
  "kimi-k3.1-pro": "对话灵气",
  "kimi-k3.2-flash": "极速主力",
  "glm-5.4": "起点铺量",
  "deepseek-v4-pro-0813": "15s黑马",
  "deepseek-v4.1-flash": "高性价比",
  "deepseek-v4.1-flash-uncensored": "去审查稳",
  "qwen4-35b-a3b-abliterated": "极速去审查",
};

const REASONING_SHORT_TAGS = {
  auto: "",
  none: "关思考",
  minimal: "极简思考",
  low: "轻思考",
  medium: "中思考",
  high: "深思考",
};

const DRAFT_STORAGE_KEY_LEGACY = "novelwriter_v1_autosave_draft";
const DRAFT_STORAGE_KEY_PREFIX = "novelwriter_v1_autosave_draft_";
const LAST_TENANT_STORAGE_KEY = "novelwriter_v1_last_tenant_id";
const THEME_STORAGE_KEY = "novelwriter_v1_theme";
const BANK_PREFS_STORAGE_KEY = "novelwriter_v1_bank_prefs";
const LEFT_RAIL_STORAGE_KEY = "novelwriter_v1_left_rail";
const RIGHT_RAIL_STORAGE_KEY = "novelwriter_v1_right_rail";
const EDITOR_MODE_STORAGE_KEY = "novelwriter_v1_editor_mode";
const READER_FONT_SIZE_STORAGE_KEY = "novelwriter_v1_reader_font_size";
const READER_PAGING_STORAGE_KEY = "novelwriter_v1_reader_paging";
const READER_LINE_HEIGHT_STORAGE_KEY = "novelwriter_v1_reader_line_height";
const READER_FONT_FAMILY_STORAGE_KEY = "novelwriter_v1_reader_font_family";
const READER_BRIGHTNESS_STORAGE_KEY = "novelwriter_v1_reader_brightness";
const READER_PROGRESS_STORAGE_KEY = "novelwriter_v1_reader_progress";
const CHROME_HIDDEN_STORAGE_KEY = "novelwriter_v1_chrome_hidden";

const VALID_THEMES = ["dark", "oled", "light", "sepia", "green"];
const THEME_NAMES = {
  dark: "暗夜墨韵",
  oled: "深夜纯黑",
  light: "羊皮暖纸",
  sepia: "复古羊皮",
  green: "护眼豆沙绿",
};

const state = {
  config: null,
  billing: null,
  lastMetricsCostUsd: 0,
  leftRailCollapsed: false,
  leftRailTab: "blocks", // "history" | "blocks"
  rightRailCollapsed: false,
  rightRailTab: "lint", // "lint" | "diff" | "diagnose"
  allModels: [],
  recommendedModels: [],
  activeModelTarget: "writer", // "writer" | "tool" | "surgery" | "bank"
  modelFilter: "all",
  modelKbdIdx: -1,
  activeBankStage: "write", // "plan" | "write"
  bankPresets: {},
  banks: {
    plan: {
      enabled: false,
      mode: "realtime", // "realtime" | "static"
      focus_preset: "plot_variables",
      custom_instruction: "",
      target_count: 100,
      skip_head: 20,
      draw_count: 3,
      seed: 204917,
      items: [],
      picked: [],
      model: "",
      updated_at: "",
    },
    write: {
      enabled: false,
      mode: "realtime", // "realtime" | "static"
      focus_preset: "scene_life",
      custom_instruction: "",
      target_count: 120,
      skip_head: 25,
      draw_count: 3,
      seed: 518362,
      items: [],
      picked: [],
      model: "",
      updated_at: "",
    },
  },
  segmentSeeds: {},
  seedBannerCollapsed: false,
  blocks: [],
  plan: null,
  segmentTexts: {},
  currentChapterId: null,
  activeView: "write", // "plan" | "write"
  mode: "edit", // "edit" | "read" | "book"
  readerFontSize: 17,
  readerPaging: "scroll", // "scroll" | "paged"
  readerLineHeight: 2.0,
  readerFontFamily: "serif", // "serif" | "sans"
  readerBrightness: 100,
  bookPageIndex: 0,
  bookTotalPages: 1,
  bookPageStride: 0,
  chromeHidden: false,
  hudVisible: false,
  passcodesCache: [],
  editingQuotaTenantId: null,
  lastShareInfo: null,
  lintReport: null,
  annotations: [],
  undoStack: [],
  redoStack: [],
  lastSurgery: null,
  abortController: null,
  activeWriteJobId: null,
  writeJobPollTimer: null,
  resumeSegmentIndex: null,
  diagnoseAbort: null,
  pendingAnnPara: null,
  pendingAnnQuote: "",
  chaptersCache: [],
};

const $ = (id) => document.getElementById(id);

function showToast(msg, duration = 2500) {
  const el = $("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(showToast._timer);
  showToast._timer = setTimeout(() => el.classList.add("hidden"), duration);
}

function escapeHtml(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function splitParagraphs(text) {
  const norm = (text || "").replace(/\r\n/g, "\n").replace(/\r/g, "\n").trim();
  if (!norm) return [];
  const raw = norm.includes("\n\n") ? norm.split(/\n{2,}/) : norm.split("\n");
  return raw.map((s) => s.trim()).filter(Boolean);
}

function countProseChars(text) {
  return (text || "").replace(/\s+/g, "").length;
}

function estimateTokensLocal(text) {
  if (!text) return 0;
  const cjk = (text.match(/[\u4e00-\u9fff]/g) || []).length;
  const other = text.length - cjk;
  return Math.max(1, Math.round(cjk * 0.8 + other * 0.35));
}

function getBannedWords() {
  return ($("bannedWordsInput").value || "")
    .split(/[,，、\n]+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

function formatRuleName(rule) {
  return RULE_LABELS[rule] || rule;
}

function formatLintMessage(iss) {
  let msg = iss.message || "";
  if (iss.rule === "banned_cliche") {
    msg = msg.replace(/[:：]\s*[^:：]+$/, "");
  }
  return msg;
}

// =======================
// 主题切换（暗夜墨韵 / 羊皮暖纸）与视图切换
// =======================

function applyTheme(theme) {
  const safe = VALID_THEMES.includes(theme) ? theme : "dark";
  document.documentElement.setAttribute("data-theme", safe);
  localStorage.setItem(THEME_STORAGE_KEY, safe);
  const isDarkLike = safe === "dark" || safe === "oled";
  $("themeIconSun").classList.toggle("hidden", !isDarkLike);
  $("themeIconMoon").classList.toggle("hidden", isDarkLike);
  document.querySelectorAll(".hud-theme-swatch").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.themePick === safe);
  });
}

function switchStageView(view) {
  state.activeView = view;
  $("viewPlanBtn").classList.toggle("active", view === "plan");
  $("viewWriteBtn").classList.toggle("active", view === "write");
  $("planView").classList.toggle("hidden", view !== "plan");
  $("writeView").classList.toggle("hidden", view !== "write");
  $("selectionAnnBtn").classList.add("hidden");
  closeMobileToolsMenu();
  if (view === "plan") {
    setReaderHudVisible(false);
    if (state.chromeHidden) setChromeHidden(false, { persist: false });
  } else {
    syncChromeRestorePill();
  }
}

// =======================
// 撤销 / 重做快照栈
// =======================

function pushUndoSnapshot(text, label = "编辑前") {
  if (typeof text !== "string") return;
  const last = state.undoStack[state.undoStack.length - 1];
  if (last && last.text === text) return;
  state.undoStack.push({ text, label });
  if (state.undoStack.length > 25) state.undoStack.shift();
  state.redoStack = [];
  syncUndoRedoButtons();
}

function syncUndoRedoButtons() {
  const uBtn = $("undoBtn");
  const rBtn = $("redoBtn");
  const topUndo = state.undoStack[state.undoStack.length - 1];
  const topRedo = state.redoStack[state.redoStack.length - 1];
  uBtn.disabled = !topUndo;
  rBtn.disabled = !topRedo;
  uBtn.title = topUndo ? `撤销至：${topUndo.label}` : "暂无可撤销快照";
  rBtn.title = topRedo ? `重做：${topRedo.label}` : "暂无可重做快照";
  if ($("mToolUndoBtn")) $("mToolUndoBtn").disabled = !topUndo;
  if ($("mToolRedoBtn")) $("mToolRedoBtn").disabled = !topRedo;
}

async function performUndo() {
  const current = $("proseEditor").value;
  while (state.undoStack.length && state.undoStack[state.undoStack.length - 1].text === current) {
    state.undoStack.pop();
  }
  const snap = state.undoStack.pop();
  if (!snap) {
    syncUndoRedoButtons();
    return showToast("当前已是最初版本");
  }
  state.redoStack.push({ text: current, label: snap.label });
  $("proseEditor").value = snap.text;
  syncUndoRedoButtons();
  updateProseStats();
  saveAutoDraft();
  if (snap.text.trim()) await runLint(true);
  showToast(`已撤销至：${snap.label}`);
}

async function performRedo() {
  const snap = state.redoStack.pop();
  if (!snap) return;
  state.undoStack.push({ text: $("proseEditor").value, label: snap.label });
  $("proseEditor").value = snap.text;
  syncUndoRedoButtons();
  updateProseStats();
  saveAutoDraft();
  if (snap.text.trim()) await runLint(true);
  showToast("已重做");
}

// =======================
// 租户隔离本地自动暂存
// =======================

function getCurrentTenantId() {
  return state.config?.auth?.tenant_id || localStorage.getItem(LAST_TENANT_STORAGE_KEY) || "default";
}

function getDraftStorageKey(tenantId = getCurrentTenantId()) {
  const safeId = String(tenantId || "default").trim() || "default";
  return `${DRAFT_STORAGE_KEY_PREFIX}${safeId}`;
}

function clearAllLocalDrafts() {
  try {
    const keysToRemove = [];
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i);
      if (k && (k === DRAFT_STORAGE_KEY_LEGACY || k.startsWith(DRAFT_STORAGE_KEY_PREFIX) || k === LAST_TENANT_STORAGE_KEY)) {
        keysToRemove.push(k);
      }
    }
    keysToRemove.forEach((k) => localStorage.removeItem(k));
  } catch {
    // ignore
  }
}

function resetEditorWorkspaceState() {
  state.currentChapterId = null;
  state.plan = null;
  state.segmentTexts = {};
  state.segmentSeeds = {};
  state.annotations = [];
  state.lastSurgery = null;
  state.lintReport = null;
  $("chapterTitleInput").value = "";
  $("promptInput").value = "";
  $("bannedWordsInput").value = "";
  $("proseEditor").value = "";
  $("autosaveHint").textContent = "";
  renderOutline();
  renderAnnotationsList();
  renderSurgeryOps();
  renderLintPanel();
  updateProseStats();
}

function saveAutoDraft() {
  try {
    const tenantId = getCurrentTenantId();
    const payload = {
      chapterId: state.currentChapterId || null,
      title: $("chapterTitleInput").value,
      prompt: $("promptInput").value,
      banned: $("bannedWordsInput").value,
      text: $("proseEditor").value,
      plan: state.plan,
      segmentTexts: state.segmentTexts || {},
      savedAt: new Date().toLocaleTimeString(),
    };
    localStorage.setItem(getDraftStorageKey(tenantId), JSON.stringify(payload));
    localStorage.setItem(LAST_TENANT_STORAGE_KEY, tenantId);
    if (payload.text.trim()) {
      $("autosaveHint").textContent = `已暂存 ${payload.savedAt}`;
    }
  } catch {
    // ignore
  }
}

function restoreAutoDraftIfPresent(explicitTenantId = null) {
  try {
    const tenantId = explicitTenantId || getCurrentTenantId();
    let raw = localStorage.getItem(getDraftStorageKey(tenantId));
    // 主空间 default 兼容回退读取旧版单空间暂存 key
    if (!raw && tenantId === "default") {
      raw = localStorage.getItem(DRAFT_STORAGE_KEY_LEGACY);
    }
    if (!raw) return false;
    const d = JSON.parse(raw);
    if (!d) return false;
    if (d.chapterId) state.currentChapterId = d.chapterId;
    if (d.title) $("chapterTitleInput").value = d.title;
    if (d.prompt) $("promptInput").value = d.prompt;
    if (d.banned) $("bannedWordsInput").value = d.banned;
    if (d.segmentTexts && typeof d.segmentTexts === "object") {
      state.segmentTexts = d.segmentTexts;
    }
    if (d.plan) {
      state.plan = d.plan;
      syncParamsFromPlan(state.plan);
      renderOutline();
    }
    if (d.text) {
      $("proseEditor").value = d.text;
      updateProseStats();
      $("autosaveHint").textContent = `已恢复暂存`;
    }
    return Boolean((d.text && d.text.trim()) || (d.plan && Array.isArray(d.plan.segments) && d.plan.segments.length));
  } catch {
    return false;
  }
}

let _autoArchiveQueue = Promise.resolve();

function autoArchiveCurrentChapter() {
  const run = async () => {
    const text = ($("proseEditor").value || "").trim();
    const hasPlan = Boolean(state.plan && Array.isArray(state.plan.segments) && state.plan.segments.length);
    if (!text && !hasPlan) return;
    const fallbackTitle = ($("promptInput").value || "").trim().slice(0, 18) || "未命名章节";
    const title =
      ($("chapterTitleInput").value || "").trim() ||
      (state.plan?.chapter_title || "").trim() ||
      fallbackTitle;
    try {
      const data = await apiJson("/api/chapters", {
        method: "POST",
        body: JSON.stringify({
          chapter_id: state.currentChapterId,
          title,
          user_prompt: $("promptInput").value || "",
          plan: state.plan,
          text,
          banned_words: getBannedWords(),
        }),
      });
      if (data?.saved?.chapter_id) {
        state.currentChapterId = data.saved.chapter_id;
        saveAutoDraft();
      }
      await loadSidebarChapters();
      if ($("autosaveHint")) {
        $("autosaveHint").textContent = `已入历史 ${new Date().toLocaleTimeString()}`;
      }
    } catch (err) {
      console.warn("自动归档历史章节失败:", err);
    }
  };
  _autoArchiveQueue = _autoArchiveQueue.then(run, run);
  return _autoArchiveQueue;
}

function syncParamsFromPlan(plan) {
  if (!plan || !Array.isArray(plan.segments) || !plan.segments.length) return;
  $("segmentCountInput").value = plan.segments.length;
  const totalW = plan.segments.reduce((acc, s) => acc + (parseInt(s.target_words, 10) || 0), 0);
  if (totalW > 0) $("targetWordsInput").value = totalW;
}

function updateProseStats() {
  const text = $("proseEditor").value;
  const chars = countProseChars(text);
  const paras = splitParagraphs(text).length;
  $("proseStats").textContent = `${chars} 字 · ${paras} 段`;
  if (state.mode === "read") renderReader();
  else if (state.mode === "book") renderBookReader();
}

function updateMetricsUI(m) {
  if (!m) return;
  $("mCalls").textContent = `${m.calls ?? 0} 次`;
  $("mTime").textContent = `${Number(m.elapsed_sec ?? 0).toFixed(1)}s`;
  $("mPrompt").textContent = (m.prompt_tokens ?? 0).toLocaleString();
  $("mComp").textContent = (m.completion_tokens ?? 0).toLocaleString();

  const cached = Number(m.cached_tokens ?? 0);
  const hitRate = Number(m.cache_hit_rate_pct ?? 0);
  if ($("mCached")) {
    $("mCached").textContent = cached.toLocaleString();
    $("mCached").classList.toggle("metric-val-cache", cached > 0);
  }
  if ($("mCacheRate")) {
    $("mCacheRate").textContent = `命中率 ${hitRate.toFixed(1)}%`;
  }

  state.lastMetricsCostUsd = Number(m.cost_usd ?? 0);
  if (state.billing?.mode !== "host_quota" && !state.billing?.ok && $("mSessionCost")) {
    $("mSessionCost").textContent = `本次累计 $${state.lastMetricsCostUsd.toFixed(4)}`;
  }

  const stageBox = $("stageMetricsList");
  const byStage = m.by_stage || {};
  const entries = Object.entries(byStage);
  if (!entries.length) {
    stageBox.innerHTML = "";
    return;
  }
  stageBox.innerHTML = entries
    .map(([st, info]) => {
      const label = STAGE_LABELS[st] || st;
      const cachePart = info.cached_tokens > 0 ? ` · 命中${Number(info.cached_tokens).toLocaleString()}t` : "";
      const costPart = info.cost_usd > 0 ? ` · $${Number(info.cost_usd).toFixed(4)}` : "";
      return `<div class="stage-row"><span>${escapeHtml(label)}</span><span>${info.calls}次 · ${info.elapsed_sec}s · ${(info.total_tokens || 0).toLocaleString()}t${cachePart}${costPart}</span></div>`;
    })
    .join("");
}

async function loadBillingInfo(showToastOnDone = false, forceRefresh = false) {
  const balEl = $("mBalance");
  const costEl = $("mSessionCost");
  if (!balEl || !costEl) return;
  try {
    const data = await apiJson(`/api/billing${forceRefresh ? "?refresh=true" : ""}`);
    state.billing = data;
    if (data.mode === "host_quota") {
      const quota = Number(data.quota_usd ?? 0);
      const used = Number(data.used_usd ?? 0);
      const remaining = data.remaining_usd != null ? Number(data.remaining_usd) : Math.max(0, quota - used);
      const hasQuota = Boolean(data.has_host_quota ?? quota > 0);
      if (hasQuota) {
        balEl.textContent = "主号赠额";
        balEl.title = `剩余 $${remaining.toFixed(4)} / 总额 $${quota.toFixed(2)}`;
        costEl.textContent = `已用 $${used.toFixed(4)} / $${quota.toFixed(2)}`;
        if (showToastOnDone) {
          showToast(`主号赠额：已用 $${used.toFixed(4)} / $${quota.toFixed(2)}（剩 $${remaining.toFixed(4)}）`);
        }
      } else {
        balEl.textContent = "未分配赠额";
        balEl.title = "请配置自有 API Key";
        costEl.textContent = "请在设置中填写自有 API Key";
        if (showToastOnDone) showToast("主号未分配额度，请在设置中配置自有 API Key");
      }
      return;
    }
    balEl.title = "";
    if (data.ok && data.total_available != null) {
      balEl.textContent = `$${Number(data.total_available).toFixed(4)}`;
      const sessionSpent = Number(data.session_spent_usd ?? 0);
      const totalUsed = Number(data.total_used ?? 0);
      costEl.textContent = `本次实扣 $${sessionSpent.toFixed(4)} · 累计 $${totalUsed.toFixed(3)}`;
      if (showToastOnDone) {
        showToast(`余额已刷新：剩余 $${Number(data.total_available).toFixed(4)}（本次实扣 $${sessionSpent.toFixed(4)}）`);
      }
    } else {
      balEl.textContent = "--";
      costEl.textContent =
        state.lastMetricsCostUsd > 0
          ? `本次接口累扣 $${state.lastMetricsCostUsd.toFixed(4)}`
          : "当前网关未提供余额接口";
      if (showToastOnDone) showToast(data.error || "当前网关不支持余额查询");
    }
  } catch (err) {
    if (showToastOnDone) showToast(`刷新余额失败: ${err.message}`);
  }
}

async function apiJson(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const err = new Error(data.detail || `请求失败 (${res.status})`);
    err.status = res.status;
    err.data = data;
    throw err;
  }
  return data;
}

// =======================
// 配置与模型弹层
// =======================

function getThinkingBudget() {
  const raw = parseInt($("popThinkingBudget")?.value ?? "0", 10);
  if (Number.isNaN(raw) || raw < 0) return 0;
  return Math.min(raw, 32768);
}

function syncThinkingControls({ writerEffort, toolEffort, surgeryEffort, bankEffort, budget }) {
  if (writerEffort !== undefined) {
    $("writerReasoningSelect").value = writerEffort;
    $("planReasoningSelect").value = writerEffort;
    $("cfgWriterReasoning").value = writerEffort;
  }
  if (toolEffort !== undefined) {
    $("toolReasoningSelect").value = toolEffort;
    $("cfgToolReasoning").value = toolEffort;
  }
  if (surgeryEffort !== undefined) {
    if ($("surgeryReasoningSelect")) $("surgeryReasoningSelect").value = surgeryEffort;
    if ($("cfgSurgeryReasoning")) $("cfgSurgeryReasoning").value = surgeryEffort;
  }
  if (bankEffort !== undefined) {
    if ($("bankReasoningSelect")) $("bankReasoningSelect").value = bankEffort;
    if ($("cfgBankReasoning")) $("cfgBankReasoning").value = bankEffort;
  }
  if (budget !== undefined) {
    const clean = Math.max(0, Math.min(parseInt(budget, 10) || 0, 32768));
    $("popThinkingBudget").value = clean;
    $("cfgThinkingBudget").value = clean;
    document.querySelectorAll(".budget-chip:not(.tail-chip)").forEach((btn) => {
      btn.classList.toggle("active", parseInt(btn.dataset.budget, 10) === clean);
    });
  }
  refreshModelPillLabel();
}

function syncTailChips(val) {
  const clean = Math.max(0, Math.min(parseInt(val, 10) || 0, 30000));
  $("cfgTailChars").value = clean;
  document.querySelectorAll(".tail-chip").forEach((btn) => {
    btn.classList.toggle("active", parseInt(btn.dataset.tail, 10) === clean);
  });
}

function refreshModelPillLabel() {
  const w = $("writerModelSelect").value || "未选模型";
  const t = $("toolModelSelect").value || w;
  const s = $("surgeryModelSelect")?.value || "deepseek-v4-pro-0813";
  const b = $("bankModelSelect")?.value || "deepseek-v4-pro-0813";
  const tag = MODEL_SHORT_TAGS[w];
  const eff = $("writerReasoningSelect")?.value || "auto";
  const effTag = REASONING_SHORT_TAGS[eff] || "";
  const budget = getThinkingBudget();
  const suffixParts = [];
  if (effTag) suffixParts.push(effTag);
  else if (tag) suffixParts.push(tag);
  if (budget > 0 && eff !== "none") suffixParts.push(`${budget >= 1024 && budget % 1024 === 0 ? `${budget / 1024}k` : budget}t`);
  $("activeModelLabel").textContent = suffixParts.length ? `${w} · ${suffixParts.join(" · ")}` : w;
  if ($("writerSlotValue")) $("writerSlotValue").textContent = w;
  if ($("toolSlotValue")) $("toolSlotValue").textContent = t;
  if ($("surgerySlotValue")) $("surgerySlotValue").textContent = s;
  if ($("bankSlotValue")) $("bankSlotValue").textContent = b;
}

function setActiveModelTarget(target) {
  state.activeModelTarget = ["writer", "tool", "surgery", "bank"].includes(target) ? target : "writer";
  $("writerModelSlot").classList.toggle("active", state.activeModelTarget === "writer");
  $("toolModelSlot").classList.toggle("active", state.activeModelTarget === "tool");
  if ($("surgeryModelSlot")) $("surgeryModelSlot").classList.toggle("active", state.activeModelTarget === "surgery");
  if ($("bankModelSlot")) $("bankModelSlot").classList.toggle("active", state.activeModelTarget === "bank");
  renderModelPickerList();
}

function highlightMatch(text, query) {
  if (!query) return escapeHtml(text);
  const idx = text.toLowerCase().indexOf(query.toLowerCase());
  if (idx < 0) return escapeHtml(text);
  return (
    escapeHtml(text.slice(0, idx)) +
    `<mark>${escapeHtml(text.slice(idx, idx + query.length))}</mark>` +
    escapeHtml(text.slice(idx + query.length))
  );
}

function matchModelFilter(modelId, filterKey, recSet) {
  const id = modelId.toLowerCase();
  if (filterKey === "all") return true;
  if (filterKey === "recommended") return recSet.has(modelId);
  if (filterKey === "flash") return id.includes("flash") || id.includes("mini") || id.includes("haiku") || id.includes("35b");
  if (filterKey === "uncensored") return id.includes("uncensored") || id.includes("abliterated");
  return id.includes(filterKey);
}

function renderModelPickerList() {
  const box = $("modelPickerList");
  if (!box) return;
  const query = ($("modelSearchInput")?.value || "").trim();
  const qLower = query.toLowerCase();
  const currentVal =
    state.activeModelTarget === "tool"
      ? $("toolModelSelect").value
      : state.activeModelTarget === "surgery"
      ? $("surgeryModelSelect").value
      : state.activeModelTarget === "bank"
      ? $("bankModelSelect").value
      : $("writerModelSelect").value;

  const recMap = new Map();
  (state.recommendedModels || []).forEach((m) => {
    if (m && m.id) recMap.set(m.id, m.label || "");
  });
  const recIds = Array.from(recMap.keys());
  const recSet = new Set(recIds);

  const allPool = Array.from(
    new Set(
      [
        ...(state.allModels || []),
        ...recIds,
        $("writerModelSelect").value,
        $("toolModelSelect").value,
        $("surgeryModelSelect")?.value,
        $("bankModelSelect")?.value,
      ].filter(Boolean)
    )
  );

  const matchesItem = (id) => {
    if (!matchModelFilter(id, state.modelFilter, recSet)) return false;
    if (!qLower) return true;
    const label = (recMap.get(id) || "").toLowerCase();
    const shortTag = (MODEL_SHORT_TAGS[id] || "").toLowerCase();
    return id.toLowerCase().includes(qLower) || label.includes(qLower) || shortTag.includes(qLower);
  };

  const matchedRec = recIds.filter(matchesItem);
  const matchedOther = allPool.filter((id) => !recSet.has(id) && matchesItem(id));
  const exactExists = query && allPool.some((id) => id.toLowerCase() === qLower);

  const renderOpt = (id) => {
    const selected = id === currentVal;
    const tag = MODEL_SHORT_TAGS[id] || (id.toLowerCase().includes("uncensored") || id.toLowerCase().includes("abliterated") ? "去审查" : "");
    const title = recMap.get(id) || id;
    return `<button type="button" class="model-opt ${selected ? "selected" : ""}" data-model-id="${escapeHtml(id)}" title="${escapeHtml(title)}">
      <span class="model-opt-id">${highlightMatch(id, query)}</span>
      <span class="model-opt-tag">${selected ? "✓ 当前" : escapeHtml(tag)}</span>
    </button>`;
  };

  const parts = [];
  if (matchedRec.length) {
    parts.push(`<div class="model-group-label">实测推荐 (${matchedRec.length})</div>`);
    parts.push(...matchedRec.map(renderOpt));
  }
  if (matchedOther.length) {
    const label = query || state.modelFilter !== "all" ? `匹配模型 (${matchedOther.length})` : `全部网关模型 (${matchedOther.length})`;
    parts.push(`<div class="model-group-label">${label}</div>`);
    parts.push(...matchedOther.map(renderOpt));
  }
  if (query && !exactExists) {
    parts.push(
      `<button type="button" class="model-opt custom-entry" data-model-id="${escapeHtml(query)}">
        <span class="model-opt-id">+ 使用自定义模型：${escapeHtml(query)}</span>
        <span class="model-opt-tag">回车确认</span>
      </button>`
    );
  }
  if (!parts.length) {
    parts.push(`<div class="model-picker-empty">未匹配到模型，可直接输入任意模型 ID 回车使用</div>`);
  }

  box.innerHTML = parts.join("");
  state.modelKbdIdx = -1;

  box.querySelectorAll(".model-opt").forEach((btn) => {
    btn.addEventListener("click", () => selectModelForActiveTarget(btn.dataset.modelId));
  });
}

async function selectModelForActiveTarget(modelId) {
  const cleaned = (modelId || "").trim();
  if (!cleaned) return;
  const target = state.activeModelTarget;
  if (target === "tool") {
    $("toolModelSelect").value = cleaned;
    refreshModelPillLabel();
    renderModelPickerList();
    await apiJson("/api/config", { method: "POST", body: JSON.stringify({ tool_model: cleaned }) });
    showToast(`细纲规划模型：${cleaned}`);
  } else if (target === "surgery") {
    $("surgeryModelSelect").value = cleaned;
    refreshModelPillLabel();
    renderModelPickerList();
    await apiJson("/api/config", { method: "POST", body: JSON.stringify({ surgery_model: cleaned }) });
    showToast(`手术 / 诊断模型：${cleaned}`);
  } else if (target === "bank") {
    $("bankModelSelect").value = cleaned;
    refreshModelPillLabel();
    renderModelPickerList();
    renderKeywordBankPanel();
    await apiJson("/api/config", { method: "POST", body: JSON.stringify({ bank_model: cleaned }) });
    showToast(`词库生成模型：${cleaned}`);
  } else {
    $("writerModelSelect").value = cleaned;
    refreshModelPillLabel();
    renderModelPickerList();
    await apiJson("/api/config", { method: "POST", body: JSON.stringify({ writer_model: cleaned }) });
    showToast(`写作模型：${cleaned}`);
  }
}

async function loadAllModels(forceRefresh = false) {
  const lbl = $("modelCountLabel");
  if (lbl) lbl.textContent = forceRefresh ? "刷新中..." : "拉取中...";
  try {
    const data = await apiJson(`/api/models${forceRefresh ? "?refresh=true" : ""}`);
    state.allModels = data.models || [];
    if (Array.isArray(data.recommended_models) && data.recommended_models.length) {
      state.recommendedModels = data.recommended_models;
    }
    if (lbl) {
      lbl.textContent = data.ok ? `${data.total_count} 个模型` : `推荐 ${state.recommendedModels.length} 个`;
    }
    renderModelPickerList();
    if (forceRefresh) {
      showToast(data.ok ? `已刷新网关全部模型（共 ${data.total_count} 个）` : data.error || "刷新失败");
    }
  } catch (err) {
    if (lbl) lbl.textContent = `推荐 ${state.recommendedModels.length} 个`;
    renderModelPickerList();
    if (forceRefresh) showToast(`拉取模型失败: ${err.message}`);
  }
}

function applyConfigData(cfg) {
  state.config = cfg;
  state.recommendedModels = cfg.recommended_models || [];

  $("writerModelSelect").value = cfg.writer_model || "";
  $("toolModelSelect").value = cfg.tool_model || cfg.writer_model || "";
  if ($("surgeryModelSelect")) $("surgeryModelSelect").value = cfg.surgery_model || "deepseek-v4-pro-0813";
  if ($("bankModelSelect")) $("bankModelSelect").value = cfg.bank_model || "deepseek-v4-pro-0813";
  syncThinkingControls({
    writerEffort: cfg.writer_reasoning_effort || "auto",
    toolEffort: cfg.tool_reasoning_effort || "auto",
    surgeryEffort: cfg.surgery_reasoning_effort || "auto",
    bankEffort: cfg.bank_reasoning_effort || "low",
    budget: cfg.thinking_budget ?? 0,
  });
  if ($("writerStreamToggle")) $("writerStreamToggle").checked = cfg.writer_stream !== false;
  if ($("toolStreamToggle")) $("toolStreamToggle").checked = cfg.tool_stream !== false;
  if ($("surgeryStreamToggle")) $("surgeryStreamToggle").checked = cfg.surgery_stream !== false;
  if ($("bankStreamToggle")) $("bankStreamToggle").checked = cfg.bank_stream !== false;
  renderModelPickerList();
  $("tempInput").value = cfg.writer_temperature ?? 0.78;

  const primaryLan = (cfg.lan_urls && cfg.lan_urls[0]) || cfg.local_url;
  $("lanUrlText").textContent = primaryLan.replace("http://", "");
  $("lanBadgeBtn").dataset.url = primaryLan;

  $("cfgBaseUrl").value = cfg.quota?.own_base_url ?? cfg.base_url ?? "";
  const hasOwnKey = cfg.quota ? Boolean(cfg.quota.has_own_api ?? cfg.has_api_key) : Boolean(cfg.has_api_key);
  const maskedKey = cfg.quota?.own_api_key_masked || cfg.api_key_masked || "未配置";
  $("cfgKeyMask").textContent = hasOwnKey ? maskedKey : "未配置";
  syncTailChips(cfg.tail_context_chars ?? 0);
  updateMetricsUI(cfg.session_metrics);
  updateAuthUI(cfg);
  updateTenantQuotaUI(cfg);
}

// =======================
// 多口令空间鉴权、密钥分发中心与子号额度 UI
// =======================

function isAdminSudoLocked(cfg = state.config) {
  const auth = cfg?.auth;
  if (!auth?.enabled || !auth?.is_admin) return false;
  return Boolean(auth.has_second_password && !auth.admin_unlocked);
}

function isRequireAdminVerifyError(err) {
  return Boolean(
    err &&
      err.status === 403 &&
      (err.data?.require_admin_verify || String(err.message || "").includes("二级密码"))
  );
}

function formatUsdQuota(val, digits = 3) {
  const num = Number(val ?? 0);
  if (!Number.isFinite(num) || num <= 0) return Number(0).toFixed(digits);
  return num.toFixed(digits);
}

function updateTenantQuotaUI(cfg = state.config) {
  const card = $("tenantQuotaCard");
  const fieldsWrap = $("apiOwnFieldsWrap");
  const testBtn = $("testConnBtn");
  if (!card || !fieldsWrap) return;

  const q = cfg?.quota || null;
  if (!q) {
    card.classList.add("hidden");
    fieldsWrap.classList.remove("hidden");
    if (testBtn) testBtn.classList.remove("hidden");
    return;
  }

  card.classList.remove("hidden");
  const quotaUsd = Number(q.quota_usd ?? 0);
  const usedUsd = Number(q.used_usd ?? 0);
  const remainingUsd = q.remaining_usd != null ? Number(q.remaining_usd) : Math.max(0, quotaUsd - usedUsd);
  const hasHostQuota = Boolean(q.has_host_quota ?? quotaUsd > 0);
  const useOwnApi = hasHostQuota ? Boolean(q.use_own_api) : true;

  const statsBox = $("tenantQuotaStats");
  const noQuotaNotice = $("tenantNoQuotaNotice");
  const sourceToggle = $("tenantSourceToggle");
  const modeBadge = $("tenantQuotaModeBadge");
  const hostRadio = $("apiSourceHostRadio");
  const ownRadio = $("apiSourceOwnRadio");

  if (hasHostQuota) {
    if (statsBox) statsBox.classList.remove("hidden");
    if (noQuotaNotice) noQuotaNotice.classList.add("hidden");
    if (sourceToggle) sourceToggle.classList.remove("hidden");
    if ($("tenantQuotaSummaryText")) {
      $("tenantQuotaSummaryText").textContent = `剩余 $${remainingUsd.toFixed(4)} / 总额 $${quotaUsd.toFixed(2)}`;
    }
    if ($("tenantQuotaUsedText")) {
      $("tenantQuotaUsedText").textContent = `已用 $${usedUsd.toFixed(4)}`;
    }
    const bar = $("tenantQuotaProgressBar");
    if (bar) {
      const pct = quotaUsd > 0 ? Math.min(100, Math.max(0, (usedUsd / quotaUsd) * 100)) : 0;
      bar.style.width = `${pct.toFixed(1)}%`;
      bar.classList.toggle("is-danger", pct >= 95);
      bar.classList.toggle("is-warn", pct >= 75 && pct < 95);
      bar.classList.toggle("is-ok", pct < 75);
    }
    if (hostRadio) hostRadio.checked = !useOwnApi;
    if (ownRadio) ownRadio.checked = useOwnApi;
    if ($("sourceOptionHost")) $("sourceOptionHost").classList.toggle("active", !useOwnApi);
    if ($("sourceOptionOwn")) $("sourceOptionOwn").classList.toggle("active", useOwnApi);
    if (modeBadge) {
      modeBadge.textContent = useOwnApi ? "自有 API Key" : "主号赠额";
      modeBadge.classList.toggle("badge-own-key", useOwnApi);
      modeBadge.classList.toggle("badge-host-key", !useOwnApi);
    }
  } else {
    if (statsBox) statsBox.classList.add("hidden");
    if (noQuotaNotice) noQuotaNotice.classList.remove("hidden");
    if (sourceToggle) sourceToggle.classList.add("hidden");
    if (hostRadio) hostRadio.checked = false;
    if (ownRadio) ownRadio.checked = true;
    if (modeBadge) {
      modeBadge.textContent = "仅自带 Key";
      modeBadge.classList.remove("badge-host-key");
      modeBadge.classList.add("badge-own-key");
    }
  }

  fieldsWrap.classList.toggle("hidden", hasHostQuota && !useOwnApi);
  if (testBtn) testBtn.classList.toggle("hidden", hasHostQuota && !useOwnApi);
}

function syncTenantApiSourceToggle() {
  const q = state.config?.quota;
  if (!q) return;
  const hasHostQuota = Boolean(q.has_host_quota ?? Number(q.quota_usd ?? 0) > 0);
  const useOwn = !hasHostQuota || Boolean($("apiSourceOwnRadio")?.checked);
  if ($("sourceOptionHost")) $("sourceOptionHost").classList.toggle("active", !useOwn);
  if ($("sourceOptionOwn")) $("sourceOptionOwn").classList.toggle("active", useOwn);
  if ($("apiOwnFieldsWrap")) $("apiOwnFieldsWrap").classList.toggle("hidden", hasHostQuota && !useOwn);
  if ($("testConnBtn")) $("testConnBtn").classList.toggle("hidden", hasHostQuota && !useOwn);
  const modeBadge = $("tenantQuotaModeBadge");
  if (modeBadge && hasHostQuota) {
    modeBadge.textContent = useOwn ? "自有 API Key" : "主号赠额";
    modeBadge.classList.toggle("badge-own-key", useOwn);
    modeBadge.classList.toggle("badge-host-key", !useOwn);
  }
}

function updateAuthUI(cfg) {
  const auth = cfg?.auth || { enabled: false, tenant_id: "default", label: "主空间", is_admin: false };
  const enabled = Boolean(auth.enabled);
  const isAdmin = Boolean(enabled && auth.is_admin);
  const spaceLabel = auth.label || (auth.tenant_id === "default" ? "主空间" : auth.tenant_id || "未命名空间");
  const tenantId = auth.tenant_id || "default";

  if ($("passcodeHubBtn")) {
    $("passcodeHubBtn").classList.toggle("hidden", !isAdmin);
  }
  if ($("openHubFromApiBtn")) {
    $("openHubFromApiBtn").classList.toggle("hidden", !isAdmin);
  }
  if ($("apiConfigBtn")) {
    $("apiConfigBtn").title = enabled ? `API 与参数设置 · 当前空间：${spaceLabel}` : "API 与参数设置";
  }
  if ($("authStatusSection")) {
    $("authStatusSection").classList.toggle("hidden", !enabled);
  }
  if ($("authSpaceLabel")) $("authSpaceLabel").textContent = spaceLabel;
  if ($("authRoleBadge")) $("authRoleBadge").textContent = isAdmin ? "管理员" : "独立空间";
  if ($("authTenantId")) $("authTenantId").textContent = tenantId;
  syncHubSudoView();
}

function syncHubSudoView() {
  const auth = state.config?.auth || {};
  const hasSecondPwd = Boolean(auth.has_second_password);
  const locked = isAdminSudoLocked();
  if ($("hubSudoGate")) $("hubSudoGate").classList.toggle("hidden", !locked);
  if ($("hubContent")) $("hubContent").classList.toggle("hidden", locked);
  if ($("hubSudoStatusBar")) {
    $("hubSudoStatusBar").classList.toggle("hidden", !(hasSecondPwd && !locked));
  }
}

function handleHubAdminVerifyRequired(message = "") {
  if (state.config?.auth) {
    state.config.auth.has_second_password = true;
    state.config.auth.admin_unlocked = false;
  }
  syncHubSudoView();
  const errEl = $("adminSudoError");
  if (errEl) {
    if (message) {
      errEl.textContent = message;
      errEl.classList.remove("hidden");
    } else {
      errEl.classList.add("hidden");
    }
  }
  setTimeout(() => $("adminSudoPwdInput")?.focus(), 40);
}

function openPasscodeHubModal() {
  if (!state.config?.auth?.enabled || !state.config?.auth?.is_admin) {
    return showToast("仅主号管理员可打开密钥分发中心");
  }
  if ($("adminSudoPwdInput")) $("adminSudoPwdInput").value = "";
  if ($("adminSudoError")) $("adminSudoError").classList.add("hidden");
  syncHubQuotaChips(parseFloat($("hubNewQuotaUsd")?.value ?? "0") || 0);
  syncHubSudoView();
  $("passcodeHubModal").classList.remove("hidden");
  if (isAdminSudoLocked()) {
    setTimeout(() => $("adminSudoPwdInput")?.focus(), 50);
  } else {
    loadPasscodes();
  }
}

async function verifyAdminSecondPassword() {
  const inp = $("adminSudoPwdInput");
  const errEl = $("adminSudoError");
  const btn = $("adminSudoVerifyBtn");
  const password = (inp?.value || "").trim();
  if (!password) {
    if (errEl) {
      errEl.textContent = "请输入主号二级管理密码";
      errEl.classList.remove("hidden");
    }
    inp?.focus();
    return;
  }
  if (btn) btn.disabled = true;
  if (errEl) errEl.classList.add("hidden");
  try {
    await apiJson("/__auth/admin-verify", {
      method: "POST",
      body: JSON.stringify({ password }),
    });
    if (state.config?.auth) state.config.auth.admin_unlocked = true;
    if (inp) inp.value = "";
    syncHubSudoView();
    await loadPasscodes();
    showToast("管理态已解锁");
  } catch (err) {
    if (errEl) {
      errEl.textContent = err.message || "二级密码错误";
      errEl.classList.remove("hidden");
    }
    inp?.focus();
    inp?.select();
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function lockAdminSecondPassword() {
  const btn = $("adminSudoLockBtn");
  if (btn) btn.disabled = true;
  try {
    await apiJson("/__auth/admin-lock", { method: "POST" });
  } catch {
    // ignore
  } finally {
    if (btn) btn.disabled = false;
  }
  if (state.config?.auth) state.config.auth.admin_unlocked = false;
  state.editingQuotaTenantId = null;
  if ($("hubShareCard")) $("hubShareCard").classList.add("hidden");
  syncHubSudoView();
  showToast("管理态已锁定");
}

function syncHubQuotaChips(val) {
  const clean = Math.max(0, Number.isFinite(Number(val)) ? Number(val) : 0);
  if ($("hubNewQuotaUsd")) $("hubNewQuotaUsd").value = String(clean);
  document.querySelectorAll(".hub-quota-chip").forEach((chip) => {
    const cv = parseFloat(chip.dataset.quota || "0");
    chip.classList.toggle("active", Math.abs(cv - clean) < 1e-6);
  });
}

async function loadPasscodes() {
  const listEl = $("hubPasscodesList");
  if (!listEl || !state.config?.auth?.enabled || !state.config?.auth?.is_admin) return;
  if (isAdminSudoLocked()) {
    syncHubSudoView();
    return;
  }
  try {
    const data = await apiJson("/api/passcodes");
    const items = Array.isArray(data)
      ? data
      : Array.isArray(data?.passcodes)
      ? data.passcodes
      : Array.isArray(data?.items)
      ? data.items
      : [];
    state.passcodesCache = items;
    renderPasscodesList();
  } catch (err) {
    if (isRequireAdminVerifyError(err)) {
      handleHubAdminVerifyRequired("管理会话已锁定，请重新输入二级密码");
      return;
    }
    listEl.innerHTML = `<div class="empty-state compact" style="color:var(--danger)">加载子号列表失败：${escapeHtml(err.message)}</div>`;
  }
}

function renderPasscodesList() {
  const listEl = $("hubPasscodesList");
  if (!listEl) return;
  const items = state.passcodesCache || [];
  if ($("hubCountChip")) $("hubCountChip").textContent = `${items.length} 个空间`;
  if (!items.length) {
    listEl.innerHTML = `<div class="empty-state compact">暂无已分配的子号空间，在上方填写备注名即可快速创建。</div>`;
    return;
  }
  const currentTenant = state.config?.auth?.tenant_id || "default";
  listEl.innerHTML = items
    .map((p) => {
      const tid = p.tenant_id || p.id || "";
      const label = p.label || tid || "未命名空间";
      const chCount = p.chapter_count ?? p.chapters_count ?? 0;
      const blkCount = p.block_count ?? p.blocks_count ?? 0;
      const createdAt = (p.created_at || "").replace("T", " ").slice(0, 16);
      const isDefaultOrCurrent = tid === "default" || tid === currentTenant || Boolean(p.is_admin);
      const quotaUsd = Number(p.quota_usd ?? 0);
      const usedUsd = Number(p.used_usd ?? 0);
      const remainingUsd = p.remaining_usd != null ? Number(p.remaining_usd) : Math.max(0, quotaUsd - usedUsd);
      const hasQuota = quotaUsd > 0;
      const pct = hasQuota ? Math.min(100, Math.max(0, (usedUsd / quotaUsd) * 100)) : 0;
      const barCls = pct >= 95 ? "is-danger" : pct >= 75 ? "is-warn" : "is-ok";
      const hasOwnApi = Boolean(p.has_own_api);
      const usingOwnNow = Boolean(p.use_own_api);
      const isEditing = state.editingQuotaTenantId === tid;

      const quotaBlock = isDefaultOrCurrent
        ? ""
        : hasQuota
        ? `<div class="passcode-quota-box">
             <div class="passcode-quota-line">
               <span>赠送额度：已用 $${formatUsdQuota(usedUsd, 3)} / $${formatUsdQuota(quotaUsd, 3)}（剩 $${formatUsdQuota(remainingUsd, 3)}）</span>
               ${usingOwnNow ? `<span class="muted-text">当前切至自有 Key</span>` : ""}
             </div>
             <div class="quota-progress-track">
               <div class="quota-progress-fill ${barCls}" style="width:${pct.toFixed(1)}%"></div>
             </div>
           </div>`
        : `<div class="passcode-quota-box">
             <div class="passcode-quota-line is-none"><span>未分配额度 · 仅自带 Key</span></div>
           </div>`;

      const inlineEditor = isEditing
        ? `<div class="hub-inline-quota-editor" data-editor-tenant="${escapeHtml(tid)}">
             <div class="hub-usd-wrap">
               <span class="hub-usd-prefix">$</span>
               <input type="number" class="hub-inline-quota-input" min="0" step="0.1" value="${escapeHtml(String(quotaUsd))}" aria-label="调整额度（USD）" />
             </div>
             <label class="hub-inline-reset-label">
               <input type="checkbox" class="hub-inline-reset-chk" />
               <span>重置已用</span>
             </label>
             <div class="hub-inline-actions">
               <button class="btn btn-ghost btn-xs hub-inline-cancel-btn" type="button">取消</button>
               <button class="btn btn-primary btn-xs hub-inline-save-btn" data-tenant="${escapeHtml(tid)}" data-label="${escapeHtml(label)}" type="button">保存</button>
             </div>
           </div>`
        : "";

      return `
      <div class="passcode-row" data-tenant="${escapeHtml(tid)}">
        <div class="passcode-row-top">
          <div class="passcode-row-main">
            <div class="passcode-row-title">
              <span>${escapeHtml(label)}</span>
              <code class="passcode-tenant-id">${escapeHtml(tid)}</code>
              ${p.is_admin ? `<span class="auth-role-badge">主空间</span>` : ""}
              ${hasOwnApi ? `<span class="auth-role-badge badge-own-key">已接自有Key</span>` : ""}
            </div>
            <div class="passcode-row-meta">${chCount} 章 · ${blkCount} 积木${createdAt ? ` · ${escapeHtml(createdAt)}` : ""}</div>
          </div>
          <div class="passcode-row-actions">
            ${
              isDefaultOrCurrent
                ? `<span class="muted-text">${tid === currentTenant ? "当前使用" : "主空间"}</span>`
                : `<button class="btn btn-ghost btn-xs hub-edit-quota-btn" data-tenant="${escapeHtml(tid)}" type="button">${isEditing ? "收起" : "调额度"}</button>
                   <button class="btn btn-danger-outline btn-xs hub-revoke-btn" data-tenant="${escapeHtml(tid)}" data-label="${escapeHtml(label)}" type="button">撤销</button>`
            }
          </div>
        </div>
        ${quotaBlock}
        ${inlineEditor}
      </div>`;
    })
    .join("");

  listEl.querySelectorAll(".hub-edit-quota-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const tid = btn.dataset.tenant;
      state.editingQuotaTenantId = state.editingQuotaTenantId === tid ? null : tid;
      renderPasscodesList();
    });
  });
  listEl.querySelectorAll(".hub-inline-cancel-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.editingQuotaTenantId = null;
      renderPasscodesList();
    });
  });
  listEl.querySelectorAll(".hub-inline-save-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const row = btn.closest(".hub-inline-quota-editor");
      const rawVal = parseFloat(row?.querySelector(".hub-inline-quota-input")?.value ?? "0");
      const resetUsed = Boolean(row?.querySelector(".hub-inline-reset-chk")?.checked);
      updatePasscodeQuota(btn.dataset.tenant, btn.dataset.label, rawVal, resetUsed, btn);
    });
  });
  listEl.querySelectorAll(".hub-revoke-btn").forEach((btn) => {
    btn.addEventListener("click", () => revokePasscode(btn.dataset.tenant, btn.dataset.label, btn));
  });
}

async function createPasscode() {
  const labelInp = $("hubNewLabel");
  const codeInp = $("hubNewPasscode");
  const quotaInp = $("hubNewQuotaUsd");
  const copyChk = $("hubCopyBlocks");
  const btn = $("hubCreatePasscodeBtn");
  const label = (labelInp?.value || "").trim();
  const passcode = (codeInp?.value || "").trim();
  const rawQuota = parseFloat(quotaInp?.value ?? "0");
  const quotaUsd = Number.isFinite(rawQuota) && rawQuota >= 0 ? Number(rawQuota.toFixed(4)) : 0;
  const copyBlocks = Boolean(copyChk?.checked);

  if (!label) {
    labelInp?.focus();
    return showToast("请填写子号备注名（如：朋友A）");
  }
  btn.disabled = true;
  try {
    const data = await apiJson("/api/passcodes", {
      method: "POST",
      body: JSON.stringify({
        label,
        passcode: passcode || undefined,
        quota_usd: quotaUsd,
        copy_blocks: copyBlocks,
        clone_default_blocks: copyBlocks,
      }),
    });
    const revealedCode = data.passcode || data.entry?.passcode || data.created?.passcode || data.token || passcode || "";
    const revealedLabel = data.label || data.entry?.label || data.created?.label || label;
    const actualQuota = Number(data.quota_usd ?? data.entry?.quota_usd ?? quotaUsd);
    const origin = window.location.origin;
    const quotaDesc = actualQuota > 0 ? `已赠送 $${actualQuota.toFixed(2)} 额度` : "仅自带 API Key 使用";

    state.lastShareInfo = {
      label: revealedLabel,
      passcode: revealedCode,
      quotaUsd: actualQuota,
      quotaDesc,
      origin,
    };

    if ($("hubShareCard") && revealedCode) {
      $("hubShareLabel").textContent = revealedLabel;
      $("hubShareQuotaText").textContent = quotaDesc;
      $("hubShareCode").textContent = revealedCode;
      $("hubShareUrl").textContent = origin;
      $("hubShareCard").classList.remove("hidden");
    }
    if (labelInp) labelInp.value = "";
    if (codeInp) codeInp.value = "";
    syncHubQuotaChips(0);
    await loadPasscodes();
    showToast(`已为「${revealedLabel}」分配新子号（${quotaDesc}）`);
  } catch (err) {
    if (isRequireAdminVerifyError(err)) {
      handleHubAdminVerifyRequired("管理会话已锁定，请重新输入二级密码");
      return;
    }
    showToast(`分配子号失败：${err.message}`, 3600);
  } finally {
    btn.disabled = false;
  }
}

async function updatePasscodeQuota(tenantId, label, rawQuota, resetUsed, btn) {
  if (!tenantId) return;
  const quotaUsd = Number.isFinite(rawQuota) && rawQuota >= 0 ? Number(rawQuota.toFixed(4)) : 0;
  if (btn) btn.disabled = true;
  try {
    await apiJson(`/api/passcodes/${encodeURIComponent(tenantId)}`, {
      method: "PATCH",
      body: JSON.stringify({
        quota_usd: quotaUsd,
        reset_used: Boolean(resetUsed),
      }),
    });
    state.editingQuotaTenantId = null;
    await loadPasscodes();
    showToast(
      `已更新「${label || tenantId}」额度为 $${quotaUsd.toFixed(2)}${resetUsed ? "（已重置已用）" : ""}`
    );
  } catch (err) {
    if (isRequireAdminVerifyError(err)) {
      handleHubAdminVerifyRequired("管理会话已锁定，请重新输入二级密码");
      return;
    }
    showToast(`调整额度失败：${err.message}`, 3600);
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function revokePasscode(tenantId, label, btn) {
  if (!tenantId) return;
  if (!btn.dataset.armed) {
    btn.dataset.armed = "1";
    btn.textContent = "确认撤销?";
    btn.classList.add("btn-danger-confirm");
    setTimeout(() => {
      btn.dataset.armed = "";
      btn.textContent = "撤销";
      btn.classList.remove("btn-danger-confirm");
    }, 4500);
    return;
  }
  btn.disabled = true;
  try {
    await apiJson(`/api/passcodes/${encodeURIComponent(tenantId)}`, { method: "DELETE" });
    if (state.editingQuotaTenantId === tenantId) state.editingQuotaTenantId = null;
    await loadPasscodes();
    showToast(`已撤销「${label || tenantId}」口令`);
  } catch (err) {
    btn.disabled = false;
    if (isRequireAdminVerifyError(err)) {
      handleHubAdminVerifyRequired("管理会话已锁定，请重新输入二级密码");
      return;
    }
    showToast(`撤销失败：${err.message}`, 3600);
  }
}

async function logoutAndSwitchPasscode() {
  const btn = $("logoutBtn");
  if (btn) btn.disabled = true;
  try {
    await fetch("/__auth/logout", { method: "POST" });
  } catch {
    // 即使网络抖动也继续清本地草稿并刷新
  }
  clearAllLocalDrafts();
  window.location.reload();
}

async function loadConfig() {
  const cfg = await apiJson("/api/config");
  applyConfigData(cfg);
}

// =======================
// 上下文长尾词库 & 随机种子抽签
// =======================

function saveBankPrefsLocal() {
  try {
    const payload = {
      activeBankStage: state.activeBankStage,
      plan: {
        enabled: state.banks.plan.enabled,
        mode: state.banks.plan.mode,
        focus_preset: state.banks.plan.focus_preset,
        custom_instruction: state.banks.plan.custom_instruction,
        target_count: state.banks.plan.target_count,
        skip_head: state.banks.plan.skip_head,
        draw_count: state.banks.plan.draw_count,
        seed: state.banks.plan.seed,
        picked: state.banks.plan.picked,
      },
      write: {
        enabled: state.banks.write.enabled,
        mode: state.banks.write.mode,
        focus_preset: state.banks.write.focus_preset,
        custom_instruction: state.banks.write.custom_instruction,
        target_count: state.banks.write.target_count,
        skip_head: state.banks.write.skip_head,
        draw_count: state.banks.write.draw_count,
        seed: state.banks.write.seed,
        picked: state.banks.write.picked,
      },
    };
    localStorage.setItem(BANK_PREFS_STORAGE_KEY, JSON.stringify(payload));
  } catch {
    // ignore
  }
}

function restoreBankPrefsLocal() {
  try {
    const raw = localStorage.getItem(BANK_PREFS_STORAGE_KEY);
    if (!raw) return;
    const saved = JSON.parse(raw);
    if (!saved || typeof saved !== "object") return;
    if (saved.activeBankStage === "plan" || saved.activeBankStage === "write") {
      state.activeBankStage = saved.activeBankStage;
    }
    ["plan", "write"].forEach((st) => {
      const s = saved[st];
      if (!s || typeof s !== "object") return;
      const slot = state.banks[st];
      if (typeof s.enabled === "boolean") slot.enabled = s.enabled;
      if (s.mode === "realtime" || s.mode === "static") slot.mode = s.mode;
      if (typeof s.focus_preset === "string" && s.focus_preset) slot.focus_preset = s.focus_preset;
      if (typeof s.custom_instruction === "string") slot.custom_instruction = s.custom_instruction;
      if (typeof s.target_count === "number") slot.target_count = s.target_count;
      if (typeof s.skip_head === "number") slot.skip_head = s.skip_head;
      if (typeof s.draw_count === "number") slot.draw_count = s.draw_count;
      if (typeof s.seed === "number") slot.seed = s.seed;
      if (Array.isArray(s.picked)) slot.picked = s.picked;
    });
  } catch {
    // ignore
  }
}

function applyKeywordBanksData(data) {
  state.bankPresets = data.presets || {};
  ["plan", "write"].forEach((st) => {
    const serverBank = data[st] || {};
    const slot = state.banks[st];
    slot.items = serverBank.items || [];
    if (!slot.focus_preset && serverBank.focus_preset) slot.focus_preset = serverBank.focus_preset;
    if (!slot.custom_instruction && serverBank.custom_instruction) slot.custom_instruction = serverBank.custom_instruction;
    slot.model = serverBank.model || "";
    slot.updated_at = serverBank.updated_at || "";
  });
  renderKeywordBankPanel();
}

async function loadKeywordBanks() {
  restoreBankPrefsLocal();
  try {
    const data = await apiJson("/api/keyword-banks");
    applyKeywordBanksData(data);
  } catch (err) {
    console.warn("加载长尾词库失败:", err);
  }
}

function renderKeywordBankPanel() {
  const st = state.activeBankStage;
  const slot = state.banks[st];
  if (!slot || !$("bankFocusSelect")) return;

  $("bankTabPlanBtn").classList.toggle("active", st === "plan");
  $("bankTabWriteBtn").classList.toggle("active", st === "write");
  $("bankStageEnabled").checked = Boolean(slot.enabled);
  $("bankStageEnabledLabel").textContent = st === "plan" ? "启用细纲抽签" : "启用正文抽签";

  const presets = (state.bankPresets && state.bankPresets[st]) || {};
  const sel = $("bankFocusSelect");
  sel.innerHTML = "";
  Object.entries(presets).forEach(([k, info]) => {
    const opt = document.createElement("option");
    opt.value = k;
    opt.textContent = info.label || k;
    sel.appendChild(opt);
  });
  if (slot.focus_preset && presets[slot.focus_preset]) sel.value = slot.focus_preset;
  if ($("bankModeSelect")) $("bankModeSelect").value = slot.mode || "realtime";

  $("bankTargetCount").value = slot.target_count;
  $("bankSkipHead").value = slot.skip_head;
  $("bankDrawCount").value = slot.draw_count;
  $("bankCustomPromptInput").value = slot.custom_instruction || "";
  $("bankSeedInput").value = slot.seed;

  const bankModel = $("bankModelSelect")?.value || "deepseek-v4-pro-0813";
  const isRealtime = (slot.mode || "realtime") === "realtime";
  $("genBankBtnText").textContent = isRealtime
    ? `试造 / 预生成词库 (${bankModel})`
    : `按当前上下文生成词库 (${bankModel})`;
  $("bankMetaLabel").textContent = slot.items.length
    ? `最近词库：${slot.items.length} 词${slot.model ? ` · ${slot.model}` : ""}`
    : isRealtime
    ? "实时模式：无需提前造库，开写前自动结合最新前文现造"
    : "当前词库：0 词（点击下方一键生成）";
  $("bankItemsEditor").value = slot.items.join("\n");

  const drawnBox = $("drawnKeywordsBox");
  if (!slot.picked.length) {
    if (isRealtime) {
      drawnBox.innerHTML =
        st === "write"
          ? `<span class="muted-text">逐段实时模式：开启「启用正文抽签」后直接点「逐段写作」，每段开写前会自动带着最新已写前文造词库 → 采样 → 立即写作（无需预生成）。</span>`
          : `<span class="muted-text">实时模式：开启「启用细纲抽签」后直接点「生成结构化细纲」，会自动造细纲词库并采样（也可点「试造词库」提前预览挑词）。</span>`;
    } else {
      drawnBox.innerHTML = slot.items.length
        ? `<span class="muted-text">已有 ${slot.items.length} 个词条，点击「重骰抽签」从长尾区抽选本轮灵感词。</span>`
        : `<span class="muted-text">静态复用模式：请先点击「按当前上下文生成词库」，再点「重骰抽签」预览。</span>`;
    }
  } else {
    const prefix = isRealtime ? `<span class="muted-text">最近采样 (Seed #${slot.seed})：</span>` : "";
    drawnBox.innerHTML =
      prefix +
      slot.picked
        .map(
          (kw, idx) =>
            `<span class="drawn-kw-pill"><span>${escapeHtml(kw)}</span><button type="button" data-remove-kw="${idx}" title="移除该词">×</button></span>`
        )
        .join("");
    drawnBox.querySelectorAll("[data-remove-kw]").forEach((btn) => {
      btn.addEventListener("click", () => {
        slot.picked.splice(parseInt(btn.dataset.removeKw, 10), 1);
        saveBankPrefsLocal();
        renderKeywordBankPanel();
      });
    });
  }
}

async function rollKeywordDraw(useNewSeed = true) {
  const st = state.activeBankStage;
  const slot = state.banks[st];
  if (!slot.items.length) {
    return showToast("当前阶段词库为空，请先点击「按当前上下文生成词库」");
  }
  const seedVal = useNewSeed ? null : parseInt($("bankSeedInput").value, 10) || null;
  try {
    const data = await apiJson("/api/keyword-banks/draw", {
      method: "POST",
      body: JSON.stringify({
        stage: st,
        seed: seedVal,
        count: slot.draw_count,
        skip_head: slot.skip_head,
      }),
    });
    slot.seed = data.seed;
    slot.picked = data.picked || [];
    slot.enabled = true;
    saveBankPrefsLocal();
    renderKeywordBankPanel();
    showToast(`Seed #${data.seed} 已抽中 ${slot.picked.length} 个长尾词`);
  } catch (err) {
    showToast(`抽签失败: ${err.message}`);
  }
}

async function generateCurrentKeywordBank() {
  const st = state.activeBankStage;
  const slot = state.banks[st];
  const btn = $("genBankBtn");
  const txtEl = $("genBankBtnText");
  btn.disabled = true;
  const t0 = performance.now();
  const timerId = setInterval(() => {
    txtEl.textContent = `生成词库中... ${((performance.now() - t0) / 1000).toFixed(1)}s`;
  }, 250);

  try {
    const data = await apiJson("/api/keyword-banks/generate", {
      method: "POST",
      body: JSON.stringify({
        stage: st,
        user_prompt: $("promptInput").value.trim(),
        plan: st === "write" ? state.plan : null,
        focus_preset: slot.focus_preset,
        custom_instruction: slot.custom_instruction,
        target_count: slot.target_count,
        model: $("bankModelSelect")?.value || null,
        reasoning_effort: $("bankReasoningSelect")?.value || "low",
      }),
    });
    const bank = data.bank || {};
    slot.items = bank.items || [];
    slot.model = bank.model || "";
    slot.updated_at = bank.updated_at || "";
    slot.enabled = true;
    updateMetricsUI(data.session_metrics);
    loadBillingInfo(false);
    await rollKeywordDraw(true);
    showToast(`已生成 ${slot.items.length} 条长尾词库（${data.metrics.total_elapsed_sec}s）`);
  } catch (err) {
    showToast(`词库生成失败: ${err.message}`, 4200);
  } finally {
    clearInterval(timerId);
    btn.disabled = false;
    renderKeywordBankPanel();
  }
}

async function saveEditedKeywordBank() {
  const st = state.activeBankStage;
  const slot = state.banks[st];
  const lines = ($("bankItemsEditor").value || "")
    .split("\n")
    .map((s) => s.trim())
    .filter(Boolean);
  try {
    const data = await apiJson("/api/keyword-banks/save", {
      method: "POST",
      body: JSON.stringify({
        stage: st,
        items: lines,
        focus_preset: slot.focus_preset,
        custom_instruction: slot.custom_instruction,
      }),
    });
    slot.items = data.bank.items || [];
    renderKeywordBankPanel();
    showToast(`已保存词库（共 ${slot.items.length} 词）`);
  } catch (err) {
    showToast(`保存失败: ${err.message}`);
  }
}

// =======================
// 设定积木块
// =======================

function syncBlocksBadges(blocks, enabledCount, totalBlocks) {
  const en = enabledCount ?? (blocks || []).filter((b) => b.enabled).length;
  const tot = totalBlocks ?? (blocks || []).length;
  if ($("leftBlocksCountBadge")) $("leftBlocksCountBadge").textContent = `${en}/${tot}`;
  if ($("miniBlocksBadge")) {
    $("miniBlocksBadge").textContent = String(en);
    $("miniBlocksBadge").classList.toggle("hidden", en <= 0);
  }
}

function applyBlocksData(data) {
  state.blocks = data.blocks || [];
  $("blocksSummary").textContent = `${data.enabled_count}/${data.total_blocks} 已启用 · ~${data.enabled_token_estimate}t`;
  syncBlocksBadges(state.blocks, data.enabled_count, data.total_blocks);
  renderBlocks();
}

async function loadBlocks() {
  const data = await apiJson("/api/blocks");
  applyBlocksData(data);
}

async function persistBlockOrder(newOrderedBlocks) {
  const prev = state.blocks.slice();
  state.blocks = newOrderedBlocks.map((b, i) => ({ ...b, priority: (i + 1) * 10 }));
  renderBlocks();
  try {
    const data = await apiJson("/api/blocks/reorder", {
      method: "POST",
      body: JSON.stringify({ order: state.blocks.map((b) => b.name) }),
    });
    applyBlocksData(data);
  } catch (err) {
    state.blocks = prev;
    renderBlocks();
    showToast(`调整顺序失败: ${err.message}`);
  }
}

function renderBlocks() {
  const container = $("blocksList");
  if (!state.blocks.length) {
    container.innerHTML = `<div class="empty-state compact">暂无设定积木，点右上角 + 新建角色卡、世界观或文风范例。</div>`;
    return;
  }
  const total = state.blocks.length;
  container.innerHTML = state.blocks
    .map(
      (b, idx) => `
    <div class="block-item ${b.enabled ? "enabled" : ""}" data-name="${escapeHtml(b.name)}" data-idx="${idx}" draggable="true">
      <div class="block-top">
        <span class="block-drag-handle" title="拖拽调整顺序" aria-hidden="true">⋮⋮</span>
        <input type="checkbox" class="toggle-switch block-check" data-name="${escapeHtml(b.name)}" ${b.enabled ? "checked" : ""} />
        <span class="block-title" data-edit="${escapeHtml(b.name)}" title="点击编辑">${escapeHtml(b.title)}</span>
        <span class="block-tokens">${b.token_estimate}t</span>
        <span class="block-order-actions">
          <button class="block-move-btn" data-move="up" data-idx="${idx}" type="button" title="上移" aria-label="上移" ${idx === 0 ? "disabled" : ""}>↑</button>
          <button class="block-move-btn" data-move="down" data-idx="${idx}" type="button" title="下移" aria-label="下移" ${idx === total - 1 ? "disabled" : ""}>↓</button>
        </span>
      </div>
      <div class="block-preview" data-edit="${escapeHtml(b.name)}">${escapeHtml(b.content.slice(0, 88))}</div>
    </div>`
    )
    .join("");

  container.querySelectorAll(".block-check").forEach((chk) => {
    chk.addEventListener("change", async (e) => {
      const name = e.target.dataset.name;
      try {
        const data = await apiJson(`/api/blocks/${encodeURIComponent(name)}/toggle`, {
          method: "PATCH",
          body: JSON.stringify({ enabled: e.target.checked }),
        });
        state.blocks = data.blocks || [];
        $("blocksSummary").textContent = `${data.enabled_count}/${data.total_blocks} 已启用 · ~${data.enabled_token_estimate}t`;
        syncBlocksBadges(state.blocks, data.enabled_count, data.total_blocks);
        renderBlocks();
      } catch (err) {
        showToast(err.message);
      }
    });
  });

  container.querySelectorAll(".block-move-btn").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const idx = parseInt(btn.dataset.idx, 10);
      const dir = btn.dataset.move;
      const targetIdx = dir === "up" ? idx - 1 : idx + 1;
      if (targetIdx < 0 || targetIdx >= state.blocks.length) return;
      const next = state.blocks.slice();
      const [moved] = next.splice(idx, 1);
      next.splice(targetIdx, 0, moved);
      persistBlockOrder(next);
    });
  });

  let dragFromIdx = -1;
  container.querySelectorAll(".block-item").forEach((item) => {
    item.addEventListener("dragstart", (e) => {
      dragFromIdx = parseInt(item.dataset.idx, 10);
      item.classList.add("is-dragging");
      if (e.dataTransfer) {
        e.dataTransfer.effectAllowed = "move";
        e.dataTransfer.setData("text/plain", item.dataset.name || "");
      }
    });
    item.addEventListener("dragover", (e) => {
      if (dragFromIdx < 0) return;
      e.preventDefault();
      const rect = item.getBoundingClientRect();
      const after = e.clientY > rect.top + rect.height / 2;
      item.classList.toggle("drag-over-top", !after);
      item.classList.toggle("drag-over-bottom", after);
    });
    item.addEventListener("dragleave", () => {
      item.classList.remove("drag-over-top", "drag-over-bottom");
    });
    item.addEventListener("drop", (e) => {
      e.preventDefault();
      const targetIdx = parseInt(item.dataset.idx, 10);
      const rect = item.getBoundingClientRect();
      const after = e.clientY > rect.top + rect.height / 2;
      item.classList.remove("drag-over-top", "drag-over-bottom");
      if (dragFromIdx < 0 || targetIdx < 0) return;
      let insertIdx = after ? targetIdx + 1 : targetIdx;
      if (dragFromIdx < insertIdx) insertIdx -= 1;
      if (insertIdx === dragFromIdx) return;
      const next = state.blocks.slice();
      const [moved] = next.splice(dragFromIdx, 1);
      next.splice(insertIdx, 0, moved);
      dragFromIdx = -1;
      persistBlockOrder(next);
    });
    item.addEventListener("dragend", () => {
      dragFromIdx = -1;
      container.querySelectorAll(".block-item").forEach((el) => {
        el.classList.remove("is-dragging", "drag-over-top", "drag-over-bottom");
      });
    });
  });

  container.querySelectorAll("[data-edit]").forEach((el) => {
    el.addEventListener("click", () => openBlockModal(el.dataset.edit));
  });
}

function updateBlockModalLiveStats() {
  const txt = $("blockEditContent").value || "";
  $("blockEditLiveStats").textContent = `${countProseChars(txt)} 字 · ~${estimateTokensLocal(txt)} tokens`;
}

function resetDeleteBlockConfirm() {
  const btn = $("deleteBlockBtn");
  btn.dataset.armed = "";
  btn.textContent = "删除积木";
  btn.classList.remove("btn-danger-confirm");
  clearTimeout(resetDeleteBlockConfirm._timer);
}

function openBlockModal(name = null) {
  const block = name ? state.blocks.find((b) => b.name === name) : null;
  $("blockModalTitle").textContent = block ? `编辑设定 · ${block.title}` : "新建设定积木";
  $("blockEditName").value = block ? block.name : "";
  $("blockEditTitle").value = block ? block.title : "";
  $("blockEditPriority").value = block ? block.priority : 100;
  $("blockEditEnabled").checked = block ? block.enabled : true;
  $("blockEditEnabledLabel").textContent = block ? "当前启用" : "创建后立即启用";
  $("blockEditContent").value = block ? block.content : "";
  $("deleteBlockBtn").classList.toggle("hidden", !block);
  resetDeleteBlockConfirm();
  updateBlockModalLiveStats();
  $("blockModal").classList.remove("hidden");
}

async function saveBlock() {
  const title = $("blockEditTitle").value.trim();
  if (!title) return showToast("请填写积木标题");
  try {
    const data = await apiJson("/api/blocks", {
      method: "POST",
      body: JSON.stringify({
        name: $("blockEditName").value || null,
        title,
        priority: parseInt($("blockEditPriority").value, 10) || 100,
        enabled: $("blockEditEnabled").checked,
        content: $("blockEditContent").value,
      }),
    });
    state.blocks = data.blocks || [];
    $("blocksSummary").textContent = `${data.enabled_count}/${data.total_blocks} 已启用 · ~${data.enabled_token_estimate}t`;
    syncBlocksBadges(state.blocks, data.enabled_count, data.total_blocks);
    renderBlocks();
    $("blockModal").classList.add("hidden");
    showToast("设定积木已保存");
  } catch (err) {
    showToast(err.message);
  }
}

async function deleteCurrentBlock() {
  const name = $("blockEditName").value;
  if (!name) return;
  const btn = $("deleteBlockBtn");
  if (!btn.dataset.armed) {
    btn.dataset.armed = "1";
    btn.textContent = "确认永久删除？再点一次";
    btn.classList.add("btn-danger-confirm");
    clearTimeout(resetDeleteBlockConfirm._timer);
    resetDeleteBlockConfirm._timer = setTimeout(resetDeleteBlockConfirm, 4500);
    return;
  }
  resetDeleteBlockConfirm();
  try {
    const data = await apiJson(`/api/blocks/${encodeURIComponent(name)}`, { method: "DELETE" });
    state.blocks = data.blocks || [];
    $("blocksSummary").textContent = `${data.enabled_count}/${data.total_blocks} 已启用 · ~${data.enabled_token_estimate}t`;
    syncBlocksBadges(state.blocks, data.enabled_count, data.total_blocks);
    renderBlocks();
    $("blockModal").classList.add("hidden");
    showToast("积木已删除");
  } catch (err) {
    showToast(err.message);
  }
}

// =======================
// 细纲分镜
// =======================

function updateOutlineSummary() {
  const pill = $("outlineCountPill");
  if (!state.plan || !state.plan.segments || !state.plan.segments.length) {
    $("outlineSummaryChip").textContent = "0 段";
    pill.classList.add("hidden");
    return;
  }
  const sumWords = state.plan.segments.reduce((acc, s) => acc + (parseInt(s.target_words, 10) || 0), 0);
  $("outlineSummaryChip").textContent = `${state.plan.segments.length} 段 · 目标 ${sumWords} 字`;
  pill.textContent = String(state.plan.segments.length);
  pill.classList.remove("hidden");
}

function renderOutline() {
  const container = $("outlineCards");
  updateOutlineSummary();
  if (!state.plan || !state.plan.segments || !state.plan.segments.length) {
    container.innerHTML = `<div class="empty-state">点击上方「生成结构化细纲」由 Tool Calling 自动拆解，或点「+ 添加分镜段」手工编排。</div>`;
    return;
  }
  $("chapterTitleInput").value = state.plan.chapter_title || "";

  container.innerHTML = state.plan.segments
    .map(
      (seg, idx) => {
        const segSeed = state.segmentSeeds[seg.index];
        const seedRow =
          segSeed && segSeed.keywords && segSeed.keywords.length
            ? `<div class="seg-seed-strip"><span>本段采样 (Seed #${escapeHtml(segSeed.seed ?? "")})：</span>${segSeed.keywords
                .map((k) => `<span class="seg-seed-chip">${escapeHtml(k)}</span>`)
                .join("")}</div>`
            : "";
        return `
    <div class="seg-card" data-idx="${idx}">
      <div class="seg-card-head">
        <span class="seg-num">第 ${seg.index} 段</span>
        <input class="seg-title-input" type="text" value="${escapeHtml(seg.title)}" data-field="title" placeholder="本段场景小标题" />
        <input class="seg-words-input" type="number" min="200" step="100" value="${seg.target_words}" data-field="target_words" title="本段目标字数" />
      </div>
      <textarea class="seg-plot-input" data-field="plot" placeholder="本段剧情推进与冲突...">${escapeHtml(seg.plot)}</textarea>
      <textarea class="seg-details-input" data-field="key_details" rows="2" placeholder="必须落地的细节、道具、动作（分号或换行隔开）">${escapeHtml((seg.key_details || []).join("；"))}</textarea>
      ${seedRow}
      <div class="seg-card-foot">
        <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
          <button class="btn btn-ghost btn-xs seg-rewrite-btn" data-seg-index="${seg.index}" type="button">仅重写本段</button>
          <button class="btn btn-ghost btn-xs seg-continue-btn" data-seg-index="${seg.index}" type="button" title="保留前面已写段落，从第 ${seg.index} 段一路续写到本章末尾">从本段续写</button>
        </div>
        <button class="text-btn text-danger seg-del-btn" data-idx="${idx}" type="button">删除本段</button>
      </div>
    </div>`;
      }
    )
    .join("");

  container.querySelectorAll(".seg-card").forEach((card) => {
    const idx = parseInt(card.dataset.idx, 10);
    card.querySelectorAll("[data-field]").forEach((inp) => {
      inp.addEventListener("input", () => {
        const f = inp.dataset.field;
        const seg = state.plan.segments[idx];
        if (!seg) return;
        if (f === "target_words") {
          seg.target_words = parseInt(inp.value, 10) || 1000;
          updateOutlineSummary();
        } else if (f === "key_details") {
          seg.key_details = inp.value.split(/[;；\n]+/).map((s) => s.trim()).filter(Boolean);
        } else {
          seg[f] = inp.value;
        }
        saveAutoDraft();
      });
    });
  });

  container.querySelectorAll(".seg-del-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = parseInt(btn.dataset.idx, 10);
      state.plan.segments.splice(idx, 1);
      state.plan.segments.forEach((s, i) => (s.index = i + 1));
      renderOutline();
      saveAutoDraft();
    });
  });

  container.querySelectorAll(".seg-rewrite-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      startStreamingWrite(parseInt(btn.dataset.segIndex, 10));
    });
  });
  container.querySelectorAll(".seg-continue-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      startStreamingWrite(null, { startFromSegment: parseInt(btn.dataset.segIndex, 10) });
    });
  });
}

async function generatePlan() {
  const prompt = $("promptInput").value.trim();
  if (!prompt) {
    switchStageView("plan");
    $("promptInput").focus();
    return showToast("请先填写本章剧情构思");
  }
  const btn = $("planBtn");
  const btnTextEl = btn.querySelector("span");
  const statusPill = $("planStreamStatus");
  btn.disabled = true;
  const outlineBox = $("outlineCards");
  const hasExistingPlan = Boolean(state.plan && Array.isArray(state.plan.segments) && state.plan.segments.length);
  if (outlineBox && hasExistingPlan) {
    outlineBox.classList.add("is-regenerating");
    if ($("outlineSummaryChip")) $("outlineSummaryChip").textContent = "新细纲生成中，旧细纲已置灰...";
  }
  const planBank = state.banks.plan;

  const t0 = performance.now();
  let phaseLabel =
    planBank.enabled && planBank.mode === "realtime" && !planBank.picked.length ? "造词库中" : "思考中";
  let detailLabel = "";
  const refreshPlanStatus = () => {
    const sec = ((performance.now() - t0) / 1000).toFixed(1);
    const full = detailLabel ? `${phaseLabel} (${detailLabel}) · ${sec}s` : `${phaseLabel}... ${sec}s`;
    if (btnTextEl) btnTextEl.textContent = full;
    if (statusPill) {
      statusPill.textContent = full;
      statusPill.classList.remove("hidden");
    }
  };
  refreshPlanStatus();
  const statusTimer = setInterval(refreshPlanStatus, 250);

  try {
    let planSeedKeywords = [];
    let planSeedNumber = planBank.enabled ? planBank.seed || null : null;
    if (planBank.enabled) {
      if (planBank.mode === "static") {
        if (!planBank.picked.length && planBank.items.length) {
          const d = await apiJson("/api/keyword-banks/draw", {
            method: "POST",
            body: JSON.stringify({
              stage: "plan",
              seed: planBank.seed || null,
              count: planBank.draw_count,
              skip_head: planBank.skip_head,
            }),
          });
          planBank.seed = d.seed;
          planBank.picked = d.picked || [];
        }
        planSeedKeywords = planBank.picked;
        planSeedNumber = planBank.seed;
      } else if (planBank.picked.length) {
        planSeedKeywords = planBank.picked;
      }
    }

    const res = await fetch("/api/plan/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        user_prompt: prompt,
        segment_count: parseInt($("segmentCountInput").value, 10) || 2,
        total_words: parseInt($("targetWordsInput").value, 10) || 2600,
        model: $("toolModelSelect").value || null,
        reasoning_effort: $("toolReasoningSelect").value || "auto",
        thinking_budget: getThinkingBudget(),
        seed_keywords: planSeedKeywords,
        seed_number: planSeedNumber,
        plan_seed_enabled: Boolean(planBank.enabled),
        plan_seed_mode: planBank.mode || "realtime",
        plan_focus_preset: planBank.focus_preset,
        plan_custom_instruction: planBank.custom_instruction,
        plan_target_count: planBank.target_count,
        plan_skip_head: planBank.skip_head,
        plan_draw_count: planBank.draw_count,
        bank_model: $("bankModelSelect")?.value || null,
        bank_reasoning_effort: $("bankReasoningSelect")?.value || "low",
        inter_segment_surgery: $("interSegSurgerySelect")?.value || "off",
        surgery_model: $("surgeryModelSelect")?.value || null,
        surgery_reasoning_effort: $("surgeryReasoningSelect")?.value || "auto",
      }),
    });
    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      throw new Error(errData.detail || `细纲规划请求失败 (${res.status})`);
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder("utf-8");
    let buffer = "";
    let donePayload = null;

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const parts = buffer.split("\n\n");
      buffer = parts.pop() || "";

      for (const block of parts) {
        let evName = "message";
        let dataLine = "";
        for (const line of block.split("\n")) {
          if (line.startsWith("event:")) evName = line.slice(6).trim();
          else if (line.startsWith("data:")) dataLine += line.slice(5).trim();
        }
        if (!dataLine) continue;
        const payload = JSON.parse(dataLine);

        if (evName === "stage") {
          if (payload.phase === "bank_generating") {
            phaseLabel = "造词库中";
            detailLabel = "";
          } else if (payload.phase === "planning_nonstream") {
            phaseLabel = "非流式规划中";
            detailLabel = "整包返回";
          } else if (payload.phase === "planning_retry") {
            phaseLabel = "整理细纲中";
            detailLabel = "";
          } else {
            phaseLabel = "思考中";
            detailLabel = "";
          }
          refreshPlanStatus();
        } else if (evName === "bank_done") {
          phaseLabel = "思考中";
          detailLabel = payload.bank_count ? `词库 ${payload.bank_count} 词` : "";
          refreshPlanStatus();
        } else if (evName === "thinking") {
          phaseLabel = "思考中";
          detailLabel = payload.thinking_chars > 0 ? `${payload.thinking_chars}字` : "";
          refreshPlanStatus();
        } else if (evName === "writing") {
          phaseLabel = "撰写细纲中";
          const segPart = payload.segments_seen > 0 ? `第 ${payload.segments_seen} 段 · ` : "";
          detailLabel = payload.output_chars > 0 ? `${segPart}${payload.output_chars}字` : "";
          refreshPlanStatus();
        } else if (evName === "done") {
          donePayload = payload;
        } else if (evName === "error") {
          throw new Error(payload.message || "细纲规划失败");
        }
      }
    }

    if (!donePayload || !donePayload.plan) {
      throw new Error("未收到完整细纲结果，请重试");
    }

    if (donePayload.bank && Array.isArray(donePayload.bank.items)) {
      planBank.items = donePayload.bank.items;
      planBank.model = donePayload.bank.model || "";
    }
    if (donePayload.used_keywords && donePayload.used_keywords.length) {
      planBank.seed = donePayload.used_seed || planBank.seed;
      planBank.picked = donePayload.used_keywords;
      saveBankPrefsLocal();
      renderKeywordBankPanel();
    }
    state.plan = donePayload.plan;
    state.segmentTexts = {};
    state.segmentSeeds = {};
    renderOutline();
    saveAutoDraft();
    autoArchiveCurrentChapter();
    updateMetricsUI(donePayload.session_metrics);
    loadBillingInfo(false);

    const usedKws = donePayload.used_keywords || [];
    const partsInfo = [`${state.plan.segments.length} 段`, `${donePayload.elapsed_sec}s`];
    // 仅当上游返回真实精确 Token 时展示具体用量；闭源/未返回 usage 时不显示估算值
    if (donePayload.usage_exact && donePayload.prompt_tokens != null && donePayload.completion_tokens != null) {
      partsInfo.push(`输入 ${donePayload.prompt_tokens.toLocaleString()}t / 输出 ${donePayload.completion_tokens.toLocaleString()}t`);
      if (donePayload.cached_tokens > 0) {
        partsInfo.push(`缓存命中 ${donePayload.cached_tokens.toLocaleString()}t`);
      }
    }
    if (usedKws.length) partsInfo.push(`采样 ${usedKws.length} 词`);
    showToast(`细纲已生成（${partsInfo.join(" · ")}）`, 3600);
  } catch (err) {
    showToast(`规划失败: ${err.message}`, 4000);
  } finally {
    clearInterval(statusTimer);
    btn.disabled = false;
    if (btnTextEl) btnTextEl.textContent = "生成结构化细纲";
    if (statusPill) statusPill.classList.add("hidden");
    if (outlineBox) outlineBox.classList.remove("is-regenerating");
    updateOutlineSummary();
  }
}

// =======================
// SSE 流式逐段写作
// =======================

function renderActiveSeedBanner({ summaryText = "", chipsHtml = "", visible = true }) {
  const banner = $("activeSeedBanner");
  if (!banner) return;
  if (!visible) {
    banner.classList.add("hidden");
    return;
  }
  if ($("activeSeedSummary")) $("activeSeedSummary").textContent = summaryText;
  if ($("activeSeedChips")) $("activeSeedChips").innerHTML = chipsHtml;
  banner.classList.toggle("collapsed", Boolean(state.seedBannerCollapsed));
  if ($("toggleSeedBannerBtn")) {
    $("toggleSeedBannerBtn").textContent = state.seedBannerCollapsed ? "展开 ▼" : "收起 ▲";
  }
  banner.classList.remove("hidden");
}

let _screenWakeLock = null;
async function acquireScreenWakeLock() {
  try {
    if ("wakeLock" in navigator && navigator.wakeLock?.request) {
      _screenWakeLock = await navigator.wakeLock.request("screen");
    }
  } catch {
    // 浏览器不支持或页面未在前台时静默忽略
  }
}
async function releaseScreenWakeLock() {
  try {
    if (_screenWakeLock) {
      await _screenWakeLock.release();
      _screenWakeLock = null;
    }
  } catch {
    _screenWakeLock = null;
  }
}

function setStreamingUI(active, statusText = "") {
  $("writeBtn").disabled = active;
  $("writeFromPlanBtn").disabled = active;
  $("planBtn").disabled = active;
  $("writeBtn").classList.toggle("hidden", active);
  $("stopBtn").classList.toggle("hidden", !active);
  if (active) $("stopBtn").disabled = false;
  const chip = $("streamStatus");
  if (statusText) {
    chip.textContent = statusText;
    chip.classList.remove("hidden");
  } else {
    chip.classList.add("hidden");
  }
}

function showWriteResumeBanner({ segmentIndex, title = "生成已中断", detail = "", isCancelled = false }) {
  const banner = $("writeResumeBanner");
  if (!banner) return;
  state.resumeSegmentIndex = segmentIndex || 1;
  banner.classList.toggle("is-cancelled", Boolean(isCancelled));
  if ($("writeResumeTitle")) $("writeResumeTitle").textContent = title;
  if ($("writeResumeDetail")) $("writeResumeDetail").textContent = detail;
  if ($("resumeWriteFromSegBtn")) {
    $("resumeWriteFromSegBtn").textContent = `▶ 从第 ${state.resumeSegmentIndex} 段继续续写`;
  }
  banner.classList.remove("hidden");
}

function hideWriteResumeBanner() {
  state.resumeSegmentIndex = null;
  $("writeResumeBanner")?.classList.add("hidden");
}

function stopWriteJobPolling() {
  if (state.writeJobPollTimer) {
    clearTimeout(state.writeJobPollTimer);
    state.writeJobPollTimer = null;
  }
}

function applyWriteJobSnapshot(job, { isFinal = false } = {}) {
  if (!job) return;
  if (job.chapter_id) state.currentChapterId = job.chapter_id;
  if (job.title && !$("chapterTitleInput").value.trim()) {
    $("chapterTitleInput").value = job.title;
  }
  if (job.plan && (!state.plan || !state.plan.segments?.length)) {
    state.plan = job.plan;
    syncParamsFromPlan(state.plan);
    renderOutline();
  }
  if (job.segment_texts && typeof job.segment_texts === "object") {
    Object.entries(job.segment_texts).forEach(([k, v]) => {
      state.segmentTexts[parseInt(k, 10)] = v;
    });
  }
  if (job.segment_seeds && typeof job.segment_seeds === "object") {
    Object.entries(job.segment_seeds).forEach(([k, v]) => {
      state.segmentSeeds[parseInt(k, 10)] = v;
    });
  }

  const b = job.active_banner;
  if (b && b.type === "generating") {
    renderActiveSeedBanner({
      summaryText: `第 ${b.segment_index} 段《${b.segment_title}》`,
      chipsHtml: `<span>正在由 <strong>${escapeHtml(b.model)}</strong> ${b.has_prev_text ? "结合已写前文" : "结合设定与细纲"}实时生成长尾词库并采样...</span>`,
      visible: true,
    });
  } else if (b && b.type === "drawn" && Array.isArray(b.seed_keywords) && b.seed_keywords.length) {
    state.banks.write.seed = b.seed_number || state.banks.write.seed;
    state.banks.write.picked = b.seed_keywords;
    saveBankPrefsLocal();
    renderActiveSeedBanner({
      summaryText: `第 ${b.segment_index} 段${b.bank_mode === "realtime" ? "实时采样" : "抽签"} (Seed #${b.seed_number ?? ""}${b.bank_count ? ` · 库 ${b.bank_count} 词` : ""} · ${b.seed_keywords.length} 词)：`,
      chipsHtml: b.seed_keywords.map((k) => `<span class="seg-seed-chip">${escapeHtml(k)}</span>`).join(""),
      visible: true,
    });
  }

  if (typeof job.full_text === "string" && job.full_text !== $("proseEditor").value) {
    const vp = $("paperViewport");
    const nearBottom = vp ? vp.scrollHeight - vp.scrollTop - vp.clientHeight < 140 : true;
    $("proseEditor").value = job.full_text;
    autoResizeEditor();
    updateProseStats();
    if (state.mode === "book") renderBookReader();
    if (nearBottom && vp && state.mode === "edit") {
      vp.scrollTop = vp.scrollHeight;
    }
  }

  if (job.status === "running") {
    hideWriteResumeBanner();
    setStreamingUI(true, `${job.status_text || "后台写作中..."} · ${Number(job.elapsed_sec || 0).toFixed(0)}s`);
  }

  if (isFinal) {
    stopWriteJobPolling();
    state.activeWriteJobId = null;
    releaseScreenWakeLock();
    // 明确退出「正在生成中」UI 状态，恢复底部按钮
    setStreamingUI(false, "");
    if (job.session_metrics) updateMetricsUI(job.session_metrics);
    loadBillingInfo(false);
    if (job.latest_bank && Array.isArray(job.latest_bank.items)) {
      state.banks.write.items = job.latest_bank.items;
      state.banks.write.model = job.latest_bank.model || "";
      renderKeywordBankPanel();
    }
    renderOutline();
    if (job.lint_report) {
      state.lintReport = job.lint_report;
      renderLintPanel();
    }
    saveAutoDraft();
    loadSidebarChapters();

    if (job.status === "done") {
      hideWriteResumeBanner();
      const hitTok = Number(job.metrics?.total_cached_tokens ?? 0);
      const hitPct = Number(job.metrics?.cache_hit_rate_pct ?? 0);
      const cacheNote = hitTok > 0 ? ` · 缓存命中 ${hitTok.toLocaleString()}t (${hitPct}%)` : "";
      const segSurgVals = Object.values(job.segment_surgery || {});
      const interEdits = segSurgVals.reduce((acc, x) => acc + Number(x?.edits || 0), 0);
      const surgNote = interEdits > 0 ? ` · 段间已洗稿 ${interEdits} 处` : "";
      showToast(`成稿完成：${job.char_count} 字 · ${job.elapsed_sec}s${cacheNote}${surgNote}`, 4200);
    } else if (job.status === "cancelled") {
      const resumeAt = job.failed_segment_index || job.current_segment_index || 1;
      showWriteResumeBanner({
        segmentIndex: resumeAt,
        title: `已停止生成（停在第 ${resumeAt} 段）`,
        detail: "前面已完成段落已自动保存，可随时从断点继续往下写。",
        isCancelled: true,
      });
      showToast("已停止生成（已写正文已存入历史）", 3000);
    } else if (job.status === "error") {
      const resumeAt = job.failed_segment_index || job.current_segment_index || 1;
      showWriteResumeBanner({
        segmentIndex: resumeAt,
        title: `第 ${resumeAt} 段生成已中断`,
        detail: `${job.error || "模型未返回有效内容"}（已写段落已保存）`,
        isCancelled: false,
      });
      showToast(`第 ${resumeAt} 段中断：${job.error || "模型未返回有效消息"}`, 5000);
    }
  }
}

function attachToWriteJob(jobId, initialJob = null) {
  stopWriteJobPolling();
  state.activeWriteJobId = jobId;
  if (initialJob) {
    applyWriteJobSnapshot(initialJob, { isFinal: initialJob.status !== "running" });
    if (initialJob.status !== "running") return;
  } else {
    setStreamingUI(true, "连接后台写作任务...");
  }
  acquireScreenWakeLock();

  let consecutiveErrs = 0;
  const pollOnce = async () => {
    if (state.activeWriteJobId !== jobId) return;
    try {
      const data = await apiJson(`/api/write/jobs/${encodeURIComponent(jobId)}`);
      // 若在轮询返回前用户已点击停止或切换了任务，丢弃过期快照，防止把 UI 重新翻回「写作中」
      if (state.activeWriteJobId !== jobId) return;
      consecutiveErrs = 0;
      const job = data.job;
      if (!job) {
        stopWriteJobPolling();
        state.activeWriteJobId = null;
        releaseScreenWakeLock();
        setStreamingUI(false, "");
        return;
      }
      const finished = job.status !== "running";
      applyWriteJobSnapshot(job, { isFinal: finished });
      if (!finished && state.activeWriteJobId === jobId) {
        state.writeJobPollTimer = setTimeout(pollOnce, 650);
      }
    } catch (err) {
      consecutiveErrs += 1;
      // 404 说明任务已不存在（例如服务重启），立即退出生成状态而不是死挂
      if (/404|不存在/.test(String(err.message || "")) || consecutiveErrs >= 25) {
        stopWriteJobPolling();
        state.activeWriteJobId = null;
        releaseScreenWakeLock();
        setStreamingUI(false, "");
        showWriteResumeBanner({
          segmentIndex: 1,
          title: "后台连接已断开",
          detail: "请检查网络或刷新页面后点击续写。",
          isCancelled: false,
        });
        return;
      }
      if (state.activeWriteJobId === jobId) {
        setStreamingUI(true, "网络重连中（电脑后台继续写作）...");
        state.writeJobPollTimer = setTimeout(pollOnce, 1500);
      }
    }
  };
  state.writeJobPollTimer = setTimeout(pollOnce, 500);
}

async function checkAndReattachActiveWriteJob({ silent = true } = {}) {
  try {
    const data = await apiJson("/api/write/jobs/active");
    if (data?.active && data.job?.job_id) {
      if (state.activeWriteJobId !== data.job.job_id) {
        attachToWriteJob(data.job.job_id, data.job);
        if (!silent) showToast("已重新接管电脑后台正在进行的写作任务");
      }
      return true;
    }
  } catch {
    // ignore
  }
  return false;
}

async function cancelActiveWriteJob() {
  if (state.activeWriteJobId) {
    const jid = state.activeWriteJobId;
    const stopBtn = $("stopBtn");
    if (stopBtn) stopBtn.disabled = true;
    stopWriteJobPolling();
    setStreamingUI(true, "正在停止...");
    if (stopBtn) stopBtn.disabled = true;
    try {
      const data = await apiJson(`/api/write/jobs/${encodeURIComponent(jid)}/cancel`, { method: "POST" });
      if (data?.job) {
        applyWriteJobSnapshot(data.job, { isFinal: true });
      } else {
        state.activeWriteJobId = null;
        releaseScreenWakeLock();
        setStreamingUI(false, "");
        showToast("已停止生成");
      }
    } catch (err) {
      // 即使任务已结束/404/瞬时断网，也立刻退出生成中状态，绝不让按钮卡死
      state.activeWriteJobId = null;
      releaseScreenWakeLock();
      setStreamingUI(false, "");
      showWriteResumeBanner({
        segmentIndex: state.resumeSegmentIndex || 1,
        title: "已停止生成",
        detail: `后台状态同步提示：${err.message || "连接已断开"}（已写内容可从断点续写）`,
        isCancelled: true,
      });
      showToast("已停止生成");
    } finally {
      if (stopBtn) stopBtn.disabled = false;
    }
    return;
  }
  if (state.abortController) state.abortController.abort();
  setStreamingUI(false, "");
}

async function startStreamingWrite(onlySegmentIndex = null, { startFromSegment = null } = {}) {
  if (state.activeWriteJobId) {
    return showToast("当前已有写作任务在后台运行中");
  }
  if (!state.plan || !state.plan.segments || !state.plan.segments.length) {
    if (!$("promptInput").value.trim()) {
      switchStageView("plan");
      $("promptInput").focus();
      return showToast("请先在「构思与分镜」填写剧情构思或生成细纲");
    }
    await generatePlan();
    if (!state.plan || !state.plan.segments.length) return;
  }

  hideWriteResumeBanner();
  state.plan.chapter_title = $("chapterTitleInput").value.trim() || state.plan.chapter_title || "未命名章节";
  const prevText = $("proseEditor").value;
  if (prevText.trim()) {
    const snapLabel = onlySegmentIndex
      ? `重写第${onlySegmentIndex}段前`
      : startFromSegment
      ? `从第${startFromSegment}段续写前`
      : "重新写作前";
    pushUndoSnapshot(prevText, snapLabel);
  }

  switchStageView("write");
  if (state.mode !== "edit") switchMode("edit");

  const startStatus = onlySegmentIndex
    ? `启动重写第 ${onlySegmentIndex} 段...`
    : startFromSegment
    ? `启动从第 ${startFromSegment} 段续写...`
    : "启动电脑后台写作...";
  setStreamingUI(true, startStatus);

  const pivotIdx = onlySegmentIndex !== null ? onlySegmentIndex : startFromSegment;
  let prevTailOverride = null;
  let priorSegments = [];
  if (pivotIdx !== null && pivotIdx > 1) {
    priorSegments = state.plan.segments
      .filter((s) => s.index < pivotIdx)
      .map((s) => ({ index: s.index, text: (state.segmentTexts[s.index] || "").trim() }))
      .filter((x) => x.text);
    if (priorSegments.length) {
      prevTailOverride = priorSegments.map((x) => x.text).join("\n\n");
    } else if (prevText.trim()) {
      // 兜底：若页面重载后 segmentTexts 尚未按段拆分，则把当前已有正文作为前文传入保证不断片
      prevTailOverride = prevText.trim();
    }
  }

  const existingSegTexts = {};
  if (onlySegmentIndex === null && startFromSegment === null) {
    state.segmentTexts = {};
    $("proseEditor").value = "";
  } else if (onlySegmentIndex !== null) {
    Object.entries(state.segmentTexts || {}).forEach(([k, v]) => {
      if (parseInt(k, 10) !== onlySegmentIndex && v) existingSegTexts[String(k)] = v;
    });
    state.segmentTexts[onlySegmentIndex] = "";
  } else if (startFromSegment !== null) {
    Object.entries(state.segmentTexts || {}).forEach(([k, v]) => {
      if (parseInt(k, 10) < startFromSegment && v) existingSegTexts[String(k)] = v;
    });
    state.plan.segments.forEach((s) => {
      if (s.index >= startFromSegment) delete state.segmentTexts[s.index];
    });
  }

  try {
    const writeBank = state.banks.write;
    const writeMode = writeBank.mode || "realtime";
    const writeSeedEnabled = Boolean(writeBank.enabled && (writeMode === "realtime" || writeBank.items.length));
    let writeSeedKeywords = [];
    let writeSeedNumber = writeSeedEnabled ? writeBank.seed || null : null;
    if (writeSeedEnabled && writeMode === "static") {
      if (!writeBank.picked.length && writeBank.items.length) {
        const d = await apiJson("/api/keyword-banks/draw", {
          method: "POST",
          body: JSON.stringify({
            stage: "write",
            seed: writeBank.seed || null,
            count: writeBank.draw_count,
            skip_head: writeBank.skip_head,
          }),
        });
        writeBank.seed = d.seed;
        writeBank.picked = d.picked || [];
        renderKeywordBankPanel();
      }
      writeSeedKeywords = writeBank.picked;
      writeSeedNumber = writeBank.seed;
    }

    renderActiveSeedBanner({ visible: false });

    const data = await apiJson("/api/write/jobs", {
      method: "POST",
      body: JSON.stringify({
        chapter_id: state.currentChapterId,
        title: state.plan.chapter_title,
        start_from_segment: startFromSegment,
        existing_segment_texts: existingSegTexts,
        plan: state.plan,
        user_prompt: $("promptInput").value.trim(),
        segment_index: onlySegmentIndex,
        prev_tail_override: prevTailOverride,
        prior_segments: priorSegments,
        custom_banned_words: getBannedWords(),
        writer_temperature: parseFloat($("tempInput").value) || 0.78,
        model: $("writerModelSelect").value || null,
        reasoning_effort: $("writerReasoningSelect").value || "auto",
        thinking_budget: getThinkingBudget(),
        seed_keywords: writeSeedKeywords,
        seed_number: writeSeedNumber,
        write_seed_enabled: writeSeedEnabled,
        write_seed_mode: writeMode,
        write_focus_preset: writeBank.focus_preset,
        write_custom_instruction: writeBank.custom_instruction,
        write_target_count: writeBank.target_count,
        write_draw_count: writeBank.draw_count,
        write_skip_head: writeBank.skip_head,
        bank_model: $("bankModelSelect")?.value || null,
        bank_reasoning_effort: $("bankReasoningSelect")?.value || "low",
        inter_segment_surgery: $("interSegSurgerySelect")?.value || "off",
        surgery_model: $("surgeryModelSelect")?.value || null,
        surgery_reasoning_effort: $("surgeryReasoningSelect")?.value || "auto",
      }),
    });
    if (data.chapter_id) state.currentChapterId = data.chapter_id;
    attachToWriteJob(data.job_id, data.job);
    showToast(
      startFromSegment
        ? `已从第 ${startFromSegment} 段交由电脑后台续写`
        : "已交由电脑后台写作，手机可放心锁屏或切后台",
      3200
    );
  } catch (err) {
    setStreamingUI(false, "");
    const resumeAt = onlySegmentIndex || startFromSegment || 1;
    showWriteResumeBanner({
      segmentIndex: resumeAt,
      title: "启动写作失败",
      detail: err.message || "请求未成功",
      isCancelled: false,
    });
    showToast(`启动写作失败: ${err.message}`, 4200);
  }
}

let _resizeRafId = null;
function autoResizeEditor() {
  if (_resizeRafId !== null) return;
  _resizeRafId = requestAnimationFrame(() => {
    _resizeRafId = null;
    const ta = $("proseEditor");
    if (!ta) return;
    ta.style.height = "auto";
    ta.style.height = `${Math.max(460, ta.scrollHeight + 40)}px`;
  });
}

// =======================
// 阅读模式 / 精读批注 / 沉浸全屏 HUD
// =======================

function applyReaderFontSize(size, persist = true) {
  const clamped = Math.max(14, Math.min(26, Math.round(Number(size) || 17)));
  state.readerFontSize = clamped;
  document.documentElement.style.setProperty("--book-font-size", `${clamped}px`);
  if ($("bookFontSizeVal")) $("bookFontSizeVal").textContent = `${clamped}px`;
  if ($("hudFontSizeVal")) $("hudFontSizeVal").textContent = String(clamped);
  if ($("bookFontDecBtn")) $("bookFontDecBtn").disabled = clamped <= 14;
  if ($("bookFontIncBtn")) $("bookFontIncBtn").disabled = clamped >= 26;
  if ($("hudFontDecBtn")) $("hudFontDecBtn").disabled = clamped <= 14;
  if ($("hudFontIncBtn")) $("hudFontIncBtn").disabled = clamped >= 26;
  if (persist) {
    try {
      localStorage.setItem(READER_FONT_SIZE_STORAGE_KEY, String(clamped));
    } catch {
      // ignore
    }
  }
  if (state.mode === "book" && state.readerPaging === "paged") {
    scheduleBookPageLayout({ preserveRatio: true });
  }
}

function applyReaderLineHeight(lh, persist = true) {
  const val = [1.7, 2.0, 2.3].includes(Number(lh)) ? Number(lh) : 2.0;
  state.readerLineHeight = val;
  document.documentElement.style.setProperty("--book-line-height", String(val));
  document.querySelectorAll(".hud-lh-btn").forEach((btn) => {
    btn.classList.toggle("active", Math.abs(parseFloat(btn.dataset.lh) - val) < 0.05);
  });
  if (persist) {
    try {
      localStorage.setItem(READER_LINE_HEIGHT_STORAGE_KEY, String(val));
    } catch {
      // ignore
    }
  }
  if (state.mode === "book" && state.readerPaging === "paged") {
    scheduleBookPageLayout({ preserveRatio: true });
  }
}

function applyReaderFontFamily(ff, persist = true) {
  const safe = ff === "sans" ? "sans" : "serif";
  state.readerFontFamily = safe;
  document.documentElement.style.setProperty(
    "--book-font-family",
    safe === "sans" ? "var(--font-ui)" : "var(--font-prose)"
  );
  document.querySelectorAll(".hud-ff-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.ff === safe);
  });
  if (persist) {
    try {
      localStorage.setItem(READER_FONT_FAMILY_STORAGE_KEY, safe);
    } catch {
      // ignore
    }
  }
  if (state.mode === "book" && state.readerPaging === "paged") {
    scheduleBookPageLayout({ preserveRatio: true });
  }
}

function applyReaderBrightness(val, persist = true) {
  const clamped = Math.max(35, Math.min(100, Math.round(Number(val) || 100)));
  state.readerBrightness = clamped;
  const overlay = $("readerBrightnessOverlay");
  if (overlay) {
    // 100% = 0 遮罩，35% = 0.65 * 0.72 ≈ 0.47 柔和深夜暗化
    overlay.style.opacity = String(((100 - clamped) / 100) * 0.72);
  }
  if ($("hudBrightnessRange")) $("hudBrightnessRange").value = String(clamped);
  if ($("hudBrightnessVal")) $("hudBrightnessVal").textContent = `${clamped}%`;
  if (persist) {
    try {
      localStorage.setItem(READER_BRIGHTNESS_STORAGE_KEY, String(clamped));
    } catch {
      // ignore
    }
  }
}

function applyReaderPaging(paging, { persist = true, notify = false } = {}) {
  const safe = paging === "paged" ? "paged" : "scroll";
  state.readerPaging = safe;
  const isPaged = safe === "paged";
  $("studioShell")?.classList.toggle("book-paged-active", isPaged);
  if ($("bookPagingToggleBtn")) {
    $("bookPagingToggleBtn").textContent = isPaged ? "横向翻页" : "竖向滚动";
    $("bookPagingToggleBtn").classList.toggle("active", isPaged);
  }
  if ($("hudPagingToggleBtn")) {
    $("hudPagingToggleBtn").classList.toggle("active", isPaged);
  }
  if ($("hudPagingLabel")) {
    $("hudPagingLabel").textContent = isPaged ? "横向翻页" : "竖向滚动";
  }
  if (persist) {
    try {
      localStorage.setItem(READER_PAGING_STORAGE_KEY, safe);
    } catch {
      // ignore
    }
  }
  if (state.mode === "book") {
    renderBookReader();
  }
  if (notify) {
    showToast(isPaged ? "已切换横向翻页 · 点左右/滑动/按键翻页" : "已切换竖向滚动阅读");
  }
}

function getCurrentBookProgressKey() {
  return state.currentChapterId || (($("chapterTitleInput")?.value || "").trim() || "draft");
}

function saveBookProgressRatio() {
  if (state.bookTotalPages <= 1) return;
  try {
    const raw = localStorage.getItem(READER_PROGRESS_STORAGE_KEY);
    const map = raw ? JSON.parse(raw) : {};
    map[getCurrentBookProgressKey()] = state.bookPageIndex / Math.max(1, state.bookTotalPages - 1);
    const keys = Object.keys(map);
    if (keys.length > 40) delete map[keys[0]];
    localStorage.setItem(READER_PROGRESS_STORAGE_KEY, JSON.stringify(map));
  } catch {
    // ignore
  }
}

function loadBookProgressRatio() {
  try {
    const raw = localStorage.getItem(READER_PROGRESS_STORAGE_KEY);
    if (!raw) return 0;
    const map = JSON.parse(raw);
    const r = Number(map?.[getCurrentBookProgressKey()]);
    return Number.isFinite(r) ? Math.max(0, Math.min(1, r)) : 0;
  } catch {
    return 0;
  }
}

let _bookLayoutRaf = null;
function scheduleBookPageLayout({ preserveRatio = true, restoreSaved = false } = {}) {
  if (_bookLayoutRaf !== null) cancelAnimationFrame(_bookLayoutRaf);
  _bookLayoutRaf = requestAnimationFrame(() => {
    _bookLayoutRaf = null;
    layoutBookPages({ preserveRatio, restoreSaved });
  });
}

function updateBookPageFooter() {
  const footer = $("bookPageFooter");
  if (!footer) return;
  const show = state.mode === "book" && state.readerPaging === "paged";
  footer.classList.toggle("hidden", !show);
  if (!show) return;
  const title =
    ($("chapterTitleInput")?.value || "").trim() ||
    (state.plan?.chapter_title || "").trim() ||
    "未命名章节";
  const pct =
    state.bookTotalPages <= 1
      ? 100
      : Math.round(((state.bookPageIndex + 1) / state.bookTotalPages) * 100);
  if ($("bookFooterTitle")) $("bookFooterTitle").textContent = title;
  if ($("bookFooterPage")) {
    $("bookFooterPage").textContent = `${state.bookPageIndex + 1} / ${state.bookTotalPages} · ${pct}%`;
  }
}

function layoutBookPages({ preserveRatio = true, restoreSaved = false } = {}) {
  const footer = $("bookPageFooter");
  if (state.mode !== "book" || state.readerPaging !== "paged") {
    if (footer) footer.classList.add("hidden");
    return;
  }
  const viewport = document.querySelector("#proseBookReader .book-page-viewport");
  const track = document.querySelector("#proseBookReader .book-page-track");
  if (!viewport || !track) return;

  const prevRatio = restoreSaved
    ? loadBookProgressRatio()
    : state.bookTotalPages > 1
    ? state.bookPageIndex / Math.max(1, state.bookTotalPages - 1)
    : 0;

  const pageW = Math.max(200, Math.floor(viewport.clientWidth));
  const pageH = Math.max(180, Math.floor(viewport.clientHeight));
  const gap = 32;
  const stride = pageW + gap;

  track.classList.remove("animated");
  track.style.columnWidth = `${pageW}px`;
  track.style.columnGap = `${gap}px`;
  track.style.height = `${pageH}px`;
  track.style.width = `${pageW}px`;
  track.style.transform = "translate3d(0, 0, 0)";

  const totalW = track.scrollWidth;
  const totalPages = Math.max(1, Math.round((totalW + gap) / stride));
  state.bookTotalPages = totalPages;
  state.bookPageStride = stride;

  let targetIdx = preserveRatio || restoreSaved ? Math.round(prevRatio * (totalPages - 1)) : state.bookPageIndex;
  targetIdx = Math.max(0, Math.min(totalPages - 1, targetIdx));
  goToBookPage(targetIdx, { animate: false, save: false });
}

function goToBookPage(index, { animate = true, save = true } = {}) {
  const track = document.querySelector("#proseBookReader .book-page-track");
  const clamped = Math.max(0, Math.min(state.bookTotalPages - 1, index));
  state.bookPageIndex = clamped;
  if (track && state.bookPageStride > 0) {
    track.classList.toggle("animated", Boolean(animate));
    track.style.transform = `translate3d(${-clamped * state.bookPageStride}px, 0, 0)`;
  }
  updateBookPageFooter();
  if (save) saveBookProgressRatio();
}

function nextBookPage() {
  if (state.mode !== "book") return;
  if (state.readerPaging === "paged") {
    if (state.bookPageIndex < state.bookTotalPages - 1) {
      goToBookPage(state.bookPageIndex + 1, { animate: true });
    } else {
      showToast("已是本章最后一页", 1400);
    }
  } else {
    const vp = $("paperViewport");
    if (vp) vp.scrollBy({ top: Math.round(vp.clientHeight * 0.85), behavior: "smooth" });
  }
}

function prevBookPage() {
  if (state.mode !== "book") return;
  if (state.readerPaging === "paged") {
    if (state.bookPageIndex > 0) {
      goToBookPage(state.bookPageIndex - 1, { animate: true });
    } else {
      showToast("已是本章第一页", 1400);
    }
  } else {
    const vp = $("paperViewport");
    if (vp) vp.scrollBy({ top: -Math.round(vp.clientHeight * 0.85), behavior: "smooth" });
  }
}

function closeMobileToolsMenu() {
  const menu = $("mobileToolsMenu");
  const btn = $("mobileToolsBtn");
  if (menu) menu.classList.add("hidden");
  if (btn) btn.setAttribute("aria-expanded", "false");
}

function syncChromeRestorePill() {
  const pill = $("chromeRestorePill");
  if (!pill) return;
  // 阅读模式下彻底不显示右上角「展开栏」浮标（轻点正文中央即可呼出菜单），仅编辑/批注模式收起顶栏时显示
  const show = Boolean(
    state.chromeHidden && state.mode !== "book" && !state.hudVisible && state.activeView === "write"
  );
  pill.classList.toggle("hidden", !show);
}

function setReaderHudVisible(visible) {
  const show = Boolean(visible);
  state.hudVisible = show;
  const hud = $("readerFloatingHud");
  if (hud) {
    hud.classList.toggle("hidden", !show);
  }
  syncChromeRestorePill();
}

function setChromeHidden(hidden, { persist = true } = {}) {
  const next = Boolean(hidden);
  state.chromeHidden = next;
  const shell = $("studioShell");
  if (shell) shell.classList.toggle("mobile-chrome-hidden", next);
  if (next) {
    closeMobileToolsMenu();
    $("modelPopover")?.classList.add("hidden");
    $("modelPopoverBackdrop")?.classList.add("hidden");
  } else {
    setReaderHudVisible(false);
  }
  syncChromeRestorePill();
  if (state.mode === "book" && state.readerPaging === "paged") {
    setTimeout(() => layoutBookPages({ preserveRatio: true }), 240);
  }
  if (persist) {
    try {
      localStorage.setItem(CHROME_HIDDEN_STORAGE_KEY, next ? "1" : "0");
    } catch {
      // ignore
    }
  }
}

function restoreReaderPrefs() {
  try {
    const savedMode = localStorage.getItem(EDITOR_MODE_STORAGE_KEY);
    if (savedMode === "edit" || savedMode === "read" || savedMode === "book") {
      state.mode = savedMode;
    }
    const savedFont = parseInt(localStorage.getItem(READER_FONT_SIZE_STORAGE_KEY) || "17", 10);
    applyReaderFontSize(Number.isNaN(savedFont) ? 17 : savedFont, false);
    const savedLh = parseFloat(localStorage.getItem(READER_LINE_HEIGHT_STORAGE_KEY) || "2.0");
    applyReaderLineHeight(Number.isNaN(savedLh) ? 2.0 : savedLh, false);
    const savedFf = localStorage.getItem(READER_FONT_FAMILY_STORAGE_KEY) || "serif";
    applyReaderFontFamily(savedFf, false);
    const savedBright = parseInt(localStorage.getItem(READER_BRIGHTNESS_STORAGE_KEY) || "100", 10);
    applyReaderBrightness(Number.isNaN(savedBright) ? 100 : savedBright, false);
    const savedPaging = localStorage.getItem(READER_PAGING_STORAGE_KEY) || "scroll";
    state.readerPaging = savedPaging === "paged" ? "paged" : "scroll";
    const savedChromeHidden = localStorage.getItem(CHROME_HIDDEN_STORAGE_KEY);
    if (savedChromeHidden === "1" || savedChromeHidden === "true") {
      state.chromeHidden = true;
    } else if (state.mode === "book" && window.innerWidth <= 768) {
      state.chromeHidden = true;
    }
  } catch {
    applyReaderFontSize(17, false);
  }
}

function renderBookReader() {
  const container = $("proseBookReader");
  if (!container) return;
  const paras = splitParagraphs($("proseEditor").value);
  const isPaged = state.readerPaging === "paged";
  $("studioShell")?.classList.toggle("book-paged-active", isPaged);
  if ($("bookPagingToggleBtn")) {
    $("bookPagingToggleBtn").textContent = isPaged ? "横向翻页" : "竖向滚动";
    $("bookPagingToggleBtn").classList.toggle("active", isPaged);
  }
  if ($("hudPagingToggleBtn")) $("hudPagingToggleBtn").classList.toggle("active", isPaged);
  if ($("hudPagingLabel")) $("hudPagingLabel").textContent = isPaged ? "横向翻页" : "竖向滚动";

  if (!paras.length) {
    container.innerHTML = `<div class="empty-state">暂无正文。切换到「纯享编辑」开始落笔吧。</div>`;
    if ($("bookPageFooter")) $("bookPageFooter").classList.add("hidden");
    return;
  }
  const title =
    ($("chapterTitleInput")?.value || "").trim() ||
    (state.plan?.chapter_title || "").trim() ||
    "未命名章节";
  const innerHtml = `
    <h1 class="book-chapter-title">${escapeHtml(title)}</h1>
    ${paras.map((p) => `<p class="book-para">${escapeHtml(p)}</p>`).join("")}
    <div class="book-end-mark" aria-hidden="true">· · ·</div>
  `;
  if (isPaged) {
    container.innerHTML = `<div class="book-page-viewport"><div class="book-page-track">${innerHtml}</div></div>`;
    scheduleBookPageLayout({ preserveRatio: false, restoreSaved: true });
  } else {
    container.innerHTML = innerHtml;
    if ($("bookPageFooter")) $("bookPageFooter").classList.add("hidden");
  }
}

function switchMode(mode, { fromRestore = false, fromHud = false } = {}) {
  const safeMode = mode === "read" || mode === "book" ? mode : "edit";
  state.mode = safeMode;
  try {
    localStorage.setItem(EDITOR_MODE_STORAGE_KEY, safeMode);
  } catch {
    // ignore
  }

  $("modeEditBtn").classList.toggle("active", safeMode === "edit");
  $("modeReadBtn").classList.toggle("active", safeMode === "read");
  if ($("modeBookBtn")) $("modeBookBtn").classList.toggle("active", safeMode === "book");
  document.querySelectorAll(".hud-mode-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.hudMode === safeMode);
  });

  $("proseEditor").classList.toggle("hidden", safeMode !== "edit");
  $("proseReader").classList.toggle("hidden", safeMode !== "read");
  if ($("proseBookReader")) $("proseBookReader").classList.toggle("hidden", safeMode !== "book");
  if ($("bookFontControls")) $("bookFontControls").classList.toggle("hidden", safeMode !== "book");
  $("studioShell")?.classList.toggle("book-mode-active", safeMode === "book");
  $("selectionAnnBtn").classList.add("hidden");
  closeMobileToolsMenu();

  if (safeMode === "book") {
    try {
      window.getSelection()?.removeAllRanges?.();
    } catch {
      // ignore
    }
    renderBookReader();
    if (!fromRestore && window.innerWidth <= 768) {
      setChromeHidden(true, { persist: true });
      setReaderHudVisible(false);
      showToast(
        state.readerPaging === "paged"
          ? "沉浸横向阅读 · 点左右/滑动翻页，点中间呼出菜单"
          : "沉浸阅读 · 轻点正文中央呼出菜单"
      );
    } else if (fromHud) {
      setReaderHudVisible(false);
    }
  } else {
    $("studioShell")?.classList.remove("book-paged-active");
    if ($("bookPageFooter")) $("bookPageFooter").classList.add("hidden");
    if (fromHud) {
      setChromeHidden(false, { persist: true });
    }
    if (safeMode === "read") renderReader();
    else autoResizeEditor();
  }
  syncChromeRestorePill();
}

function highlightSnippetsInParagraph(rawText, pIssues) {
  let html = escapeHtml(rawText);
  const terms = [];
  for (const iss of pIssues) {
    if (iss.rule === "banned_cliche") {
      const m = iss.message.match(/「([^」]+)」/);
      if (m && m[1] && !m[1].includes("……")) terms.push(m[1]);
      else if (iss.snippet && iss.snippet.length <= 24) terms.push(iss.snippet);
    } else if (iss.rule === "character_typo") {
      const m = iss.message.match(/「([^」]+)」/);
      if (m && m[1]) terms.push(m[1]);
    } else if (iss.rule === "negation_contrast" || iss.rule === "redundant_dash") {
      if (iss.snippet) terms.push(iss.snippet);
    }
  }
  const unique = [...new Set(terms)].filter((t) => t.length >= 2).sort((a, b) => b.length - a.length);
  for (const term of unique) {
    const escapedTerm = escapeHtml(term).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    html = html.replace(new RegExp(escapedTerm, "g"), `<mark class="inline-lint-mark">${escapeHtml(term)}</mark>`);
  }
  return html;
}

function renderReader() {
  const container = $("proseReader");
  const paras = splitParagraphs($("proseEditor").value);
  if (!paras.length) {
    container.innerHTML = `<div class="empty-state">暂无正文。请在「纯享编辑」中写作或粘贴文本。</div>`;
    return;
  }

  const issuesByPara = {};
  (state.lintReport?.issues || []).forEach((iss) => {
    (issuesByPara[iss.para_index] ||= []).push(iss);
  });
  const annsByPara = {};
  state.annotations.forEach((ann) => {
    (annsByPara[ann.para_index] ||= []).push(ann);
  });

  container.innerHTML = paras
    .map((p, idx) => {
      const pIssues = issuesByPara[idx] || [];
      const pAnns = annsByPara[idx] || [];
      const hasErr = pIssues.some((i) => i.severity === "error");
      const hasWarn = pIssues.some((i) => i.severity !== "error");
      const cls = hasErr ? "has-error" : pAnns.length ? "has-ann" : hasWarn ? "has-warning" : "";
      const tags = [
        ...pIssues.map(
          (i) => `<span class="tag ${i.severity === "error" ? "tag-err" : "tag-warn"}">${escapeHtml(formatRuleName(i.rule))}：${escapeHtml(formatLintMessage(i))}</span>`
        ),
        ...pAnns.map((a) => `<span class="tag tag-ann">批注：${escapeHtml(a.comment)}</span>`),
      ].join("");

      return `
        <div class="para-row ${cls}" id="para-row-${idx}" data-para="${idx}">
          <div class="para-head">
            <span class="para-idx">第 ${idx + 1} 段 · ${countProseChars(p)} 字</span>
            <div class="para-actions">
              <button class="text-btn inline-edit-btn" data-para="${idx}" type="button">就地改</button>
              <button class="text-btn add-ann-btn" data-para="${idx}" type="button">+ 批注</button>
            </div>
          </div>
          <div class="para-text" data-para-text="${idx}">${highlightSnippetsInParagraph(p, pIssues)}</div>
          ${tags ? `<div class="para-tags">${tags}</div>` : ""}
        </div>`;
    })
    .join("");

  container.querySelectorAll(".add-ann-btn").forEach((btn) => {
    btn.addEventListener("click", () => openAnnModal(parseInt(btn.dataset.para, 10), ""));
  });
  container.querySelectorAll(".inline-edit-btn").forEach((btn) => {
    btn.addEventListener("click", () => startInlineParaEdit(parseInt(btn.dataset.para, 10)));
  });
}

function startInlineParaEdit(paraIdx) {
  const row = document.getElementById(`para-row-${paraIdx}`);
  if (!row || row.querySelector(".inline-para-editor")) return;
  const paras = splitParagraphs($("proseEditor").value);
  const textEl = row.querySelector(`[data-para-text="${paraIdx}"]`);
  const actionsEl = row.querySelector(".para-actions");
  const orig = paras[paraIdx] || "";
  const origActionsHtml = actionsEl.innerHTML;

  actionsEl.innerHTML = `
    <button class="btn btn-ghost btn-xs cancel-inline-btn" type="button">取消</button>
    <button class="btn btn-primary btn-xs save-inline-btn" type="button">保存本段</button>`;

  const ta = document.createElement("textarea");
  ta.className = "inline-para-editor";
  ta.rows = Math.max(2, Math.min(6, Math.ceil(orig.length / 36)));
  ta.value = orig;
  textEl.classList.add("hidden");
  textEl.after(ta);
  ta.focus();

  const restore = () => {
    actionsEl.innerHTML = origActionsHtml;
    renderReader();
  };

  actionsEl.querySelector(".cancel-inline-btn").addEventListener("click", restore);
  actionsEl.querySelector(".save-inline-btn").addEventListener("click", async () => {
    const updated = ta.value.trim();
    if (updated !== orig) {
      pushUndoSnapshot($("proseEditor").value, `就地编辑第${paraIdx + 1}段前`);
      paras[paraIdx] = updated;
      $("proseEditor").value = paras.filter(Boolean).join("\n\n");
      autoResizeEditor();
      updateProseStats();
      saveAutoDraft();
      await runLint(true);
      showToast(`已更新第 ${paraIdx + 1} 段`);
    } else {
      restore();
    }
  });
}

function handleReaderSelection() {
  const floatBtn = $("selectionAnnBtn");
  if (state.mode === "book" || state.activeView !== "write" || state.mode !== "read") {
    floatBtn.classList.add("hidden");
    return;
  }
  const sel = window.getSelection();
  if (!sel || sel.isCollapsed) {
    floatBtn.classList.add("hidden");
    return;
  }
  const text = sel.toString().trim();
  if (text.length < 2) {
    floatBtn.classList.add("hidden");
    return;
  }
  const node = sel.anchorNode?.nodeType === 1 ? sel.anchorNode : sel.anchorNode?.parentElement;
  const row = node?.closest?.(".para-row");
  if (!row) {
    floatBtn.classList.add("hidden");
    return;
  }
  const rect = sel.getRangeAt(0).getBoundingClientRect();
  state.pendingAnnPara = parseInt(row.dataset.para, 10);
  state.pendingAnnQuote = text.slice(0, 80);
  floatBtn.style.left = `${Math.min(window.innerWidth - 140, Math.max(12, rect.left + rect.width / 2 - 58))}px`;
  const topPos = rect.top < 145 ? Math.min(window.innerHeight - 44, rect.bottom + 8) : rect.top - 36;
  floatBtn.style.top = `${topPos}px`;
  floatBtn.classList.remove("hidden");
}

function openAnnModal(paraIdx, quote = "") {
  const paras = splitParagraphs($("proseEditor").value);
  state.pendingAnnPara = paraIdx;
  state.pendingAnnQuote = quote;
  $("annModalTitle").textContent = quote
    ? `为第 ${paraIdx + 1} 段选中片段添加批注`
    : `为第 ${paraIdx + 1} 段添加人工批注`;
  $("annParaPreview").textContent = quote ? `选中片段：「${quote}」` : paras[paraIdx] || "";
  $("annCommentInput").value = quote ? `针对「${quote}」：` : "";
  $("selectionAnnBtn").classList.add("hidden");
  $("annModal").classList.remove("hidden");
  $("annCommentInput").focus();
}

function renderAnnotationsList() {
  const box = $("annotationsList");
  if (!state.annotations.length) {
    box.innerHTML = `<div class="empty-state compact">切换到「精读批注」模式，划选任意句子或点段落「+ 批注」精准下发指令。</div>`;
  } else {
    box.innerHTML = state.annotations
      .map(
        (ann, idx) => `
      <div class="issue-card ann">
        <div class="issue-head">
          <span>第 ${ann.para_index + 1} 段 · 批注</span>
          <button class="text-btn del-ann-btn" data-idx="${idx}" type="button">移除</button>
        </div>
        <div>${escapeHtml(ann.comment)}</div>
      </div>`
      )
      .join("");
    box.querySelectorAll(".del-ann-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.annotations.splice(parseInt(btn.dataset.idx, 10), 1);
        renderAnnotationsList();
        updateIssueBadge();
        if (state.mode === "read") renderReader();
      });
    });
  }
  updateIssueBadge();
}

function updateIssueBadge() {
  const lintCount = state.lintReport?.total_count || 0;
  const errCount = state.lintReport?.error_count || 0;
  const total = lintCount + state.annotations.length;
  $("issueCountBadge").textContent = String(total);
  const miniBadge = $("miniIssueBadge");
  if (miniBadge) {
    miniBadge.textContent = total > 99 ? "99+" : String(total);
    miniBadge.classList.toggle("hidden", total <= 0);
    miniBadge.classList.toggle("has-error", errCount > 0);
  }
}

function renderLintPanel() {
  const rep = state.lintReport;
  const list = $("lintList");
  updateIssueBadge();
  if (!rep) {
    $("lintSummaryText").textContent = "尚未体检";
    list.innerHTML = `<div class="empty-state compact">点击底部「静态体检」，0 Token 扫描禁词、AI 烂梗、重复词、砖头段与未闭合引号。</div>`;
    return;
  }
  $("lintSummaryText").textContent = `${rep.error_count} 错误 · ${rep.warning_count} 提醒`;
  if (!rep.issues.length) {
    list.innerHTML = `<div class="empty-state compact" style="color: var(--success)">零违规 — 禁词、重复词、砖头段与引号全部干净。</div>`;
  } else {
    list.innerHTML = rep.issues
      .map(
        (iss) => `
      <div class="issue-card ${iss.severity === "error" ? "" : "warning"}" data-jump-para="${iss.para_index}">
        <div class="issue-head">
          <span>第 ${iss.para_index + 1} 段 · ${escapeHtml(formatRuleName(iss.rule))}</span>
          <span class="muted-text">${iss.severity === "error" ? "错误" : "提醒"}</span>
        </div>
        <div>${escapeHtml(formatLintMessage(iss))}</div>
        <div class="issue-snippet">「${escapeHtml(iss.snippet)}」</div>
      </div>`
      )
      .join("");

    list.querySelectorAll("[data-jump-para]").forEach((card) => {
      card.addEventListener("click", () => {
        const pIdx = parseInt(card.dataset.jumpPara, 10);
        switchStageView("write");
        switchMode("read");
        const row = document.getElementById(`para-row-${pIdx}`);
        if (row) {
          row.scrollIntoView({ behavior: "smooth", block: "center" });
          row.classList.add("highlight-flash");
          setTimeout(() => row.classList.remove("highlight-flash"), 1400);
        }
      });
    });
  }
  if (state.mode === "read") renderReader();
}

async function runLint(silent = false) {
  const text = $("proseEditor").value.trim();
  if (!text) {
    state.lintReport = null;
    renderLintPanel();
    if (!silent) showToast("正文为空，无法体检");
    return;
  }
  try {
    const data = await apiJson("/api/lint", {
      method: "POST",
      body: JSON.stringify({
        text,
        custom_banned_words: getBannedWords(),
      }),
    });
    state.lintReport = data.report;
    if (!silent) {
      openRightRailIfMobile();
      activateTab("lint");
    }
    renderLintPanel();
    if (!silent) showToast(`静态体检完成：${data.report.total_count} 项问题（0 Token）`);
  } catch (err) {
    if (!silent) showToast(err.message);
  }
}

// =======================
// ProseHarness 微创手术 + 词级对比
// =======================

function renderInlineCharDiff(oldStr, newStr) {
  let pre = 0;
  const minLen = Math.min(oldStr.length, newStr.length);
  while (pre < minLen && oldStr[pre] === newStr[pre]) pre++;
  let suf = 0;
  while (suf < minLen - pre && oldStr[oldStr.length - 1 - suf] === newStr[newStr.length - 1 - suf]) {
    suf++;
  }
  const commonPre = escapeHtml(oldStr.slice(0, pre));
  const delMid = escapeHtml(oldStr.slice(pre, oldStr.length - suf));
  const addMid = escapeHtml(newStr.slice(pre, newStr.length - suf));
  const commonSuf = escapeHtml(suf ? oldStr.slice(oldStr.length - suf) : "");

  return (
    commonPre +
    (delMid ? `<span class="word-del">${delMid}</span>` : "") +
    (addMid ? `<span class="word-add">${addMid}</span>` : "") +
    commonSuf
  );
}

function renderRawUnifiedDiff(diffText) {
  const details = $("rawDiffDetails");
  const box = $("diffViewer");
  if (!diffText || !diffText.trim()) {
    details.classList.add("hidden");
    return;
  }
  details.classList.remove("hidden");
  box.innerHTML = diffText
    .split("\n")
    .map((line) => {
      let cls = "diff-line";
      if (line.startsWith("+") && !line.startsWith("+++")) cls += " diff-add";
      else if (line.startsWith("-") && !line.startsWith("---")) cls += " diff-del";
      else if (line.startsWith("@@")) cls += " diff-hunk";
      return `<span class="${cls}">${escapeHtml(line)}</span>`;
    })
    .join("");
}

function formatTraceEventRow(ev) {
  const kind = ev.kind || "tool_result";
  const tool = ev.tool || "";
  const ok = ev.ok !== false;
  let icon = "•";
  if (kind === "step_start") icon = "⚡";
  else if (kind === "user_followup") icon = "💬";
  else if (kind === "agent_report" || kind === "thought") icon = "🗣️";
  else if (kind === "gate_reject") icon = "🛡️";
  else if (kind === "done") icon = "✅";
  else if (tool === "list_files" || tool === "read_file" || tool === "read_paragraphs") icon = "📂";
  else if (tool === "grep_search" || tool === "run_analysis") icon = "🔍";
  else if (tool === "edit_manuscript" || tool === "split_paragraph") icon = ok ? "✂️" : "↩️";
  else if (tool === "revert_paragraph") icon = "⏪";
  else if (tool === "view_diff") icon = "📋";
  else if (tool === "submit_surgery") icon = "🛡️";
  const cls =
    kind === "step_start"
      ? "trace-step"
      : kind === "user_followup"
      ? "trace-followup"
      : kind === "gate_reject"
      ? "trace-gate_reject"
      : kind === "done"
      ? "trace-done"
      : kind === "agent_report" || kind === "thought"
      ? "trace-thought"
      : !ok
      ? "trace-fail"
      : "";
  const tTag = ev.elapsed_sec != null ? `${Number(ev.elapsed_sec).toFixed(1)}s` : "";
  const toolLabel = tool ? `[${tool}] ` : "";
  return `<div class="trace-row ${cls}">
    <span class="trace-badge">${icon}${tTag ? ` ${tTag}` : ""}</span>
    <span class="trace-text">${escapeHtml(toolLabel + (ev.summary || ""))}</span>
  </div>`;
}

function renderSurgeryReportFeed(traceList, { liveProgress = null, running = false, statusText = "" } = {}) {
  const feed = $("surgeryReportFeed");
  if (!feed) return;
  const rows = [];
  for (const ev of traceList || []) {
    const kind = ev.kind || "";
    const stepTag = ev.step ? `第 ${ev.step} 步` : "";
    const tTag = ev.elapsed_sec != null ? `${Number(ev.elapsed_sec).toFixed(1)}s` : "";
    if (kind === "agent_report" || kind === "thought") {
      const txt = (ev.detail || ev.summary || "").trim();
      if (!txt) continue;
      rows.push(
        `<div class="report-bubble">
          <div class="report-bubble-head"><span>🗣️ Agent 汇报${stepTag ? ` · ${stepTag}` : ""}</span><span>${tTag}</span></div>
          <div>${escapeHtml(txt)}</div>
        </div>`
      );
    } else if (kind === "user_followup") {
      const txt = (ev.detail || ev.summary || "").replace(/^用户继续指令：/, "").trim();
      rows.push(
        `<div class="report-bubble is-user">
          <div class="report-bubble-head"><span>💬 你的追问</span><span>${tTag}</span></div>
          <div>${escapeHtml(txt)}</div>
        </div>`
      );
    } else if (kind === "gate_reject") {
      const txt = (ev.detail || ev.summary || "").trim();
      rows.push(
        `<div class="report-bubble is-gate">
          <div class="report-bubble-head"><span>🛡️ 门禁提醒${stepTag ? ` · ${stepTag}` : ""}</span><span>${tTag}</span></div>
          <div>${escapeHtml(txt)}</div>
        </div>`
      );
    } else if (kind === "done") {
      const txt = (ev.summary || ev.detail || "").trim();
      rows.push(
        `<div class="report-bubble is-done">
          <div class="report-bubble-head"><span>✅ 完工汇报</span><span>${tTag}</span></div>
          <div>${escapeHtml(txt)}</div>
        </div>`
      );
    }
  }

  if (running) {
    let liveBody = statusText || "正在执行...";
    let liveHead = "正在工作中";
    if (liveProgress && liveProgress.report_text) {
      liveHead = `🗣️ 第 ${liveProgress.step || ""} 步 · Agent 实时汇报中`;
      liveBody = liveProgress.report_text;
    } else if (liveProgress && liveProgress.phase === "tool_calling") {
      const names = liveProgress.tool_names || [];
      const uniq = [...new Set(names)];
      liveHead = `✂️ 第 ${liveProgress.step || ""} 步 · 正在调用工具`;
      liveBody = names.length ? `${uniq.join(" / ")}（共 ${names.length} 项）…` : statusText;
    } else if (liveProgress && liveProgress.phase === "thinking") {
      liveHead = `💭 第 ${liveProgress.step || ""} 步 · 深度思考中`;
      liveBody = `已思考 ${liveProgress.thinking_chars || 0} 字，马上向你汇报并下刀…`;
    }
    rows.push(
      `<div class="report-bubble is-live">
        <div class="report-bubble-head"><span><span class="report-live-dot"></span>${escapeHtml(liveHead)}</span><span>进行中</span></div>
        <div>${escapeHtml(liveBody)}</div>
      </div>`
    );
  }

  if (!rows.length) {
    feed.classList.add("hidden");
    feed.innerHTML = "";
    return;
  }
  const nearBottom = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 60;
  feed.classList.remove("hidden");
  feed.innerHTML = rows.join("");
  if (running || nearBottom) feed.scrollTop = feed.scrollHeight;
}

function renderSurgeryTrace(traceList, { open = false, summaryText = "" } = {}) {
  const details = $("surgeryTraceDetails");
  const listEl = $("surgeryTraceList");
  const sumEl = $("surgeryTraceSummary");
  if (!details || !listEl) return;
  if (!traceList || !traceList.length) {
    details.classList.add("hidden");
    listEl.innerHTML = "";
    return;
  }
  details.classList.remove("hidden");
  details.open = Boolean(open);
  if (sumEl && summaryText) sumEl.textContent = summaryText;
  listEl.innerHTML = traceList.map(formatTraceEventRow).join("");
  listEl.scrollTop = listEl.scrollHeight;
}

function renderSurgeryOps() {
  const container = $("diffOpsList");
  const s = state.lastSurgery;
  const badge = $("diffStatusBadge");
  const opsSumEl = $("surgeryOpsSummaryText");
  const followupBox = $("surgeryFollowupBox");
  const turnPill = $("surgeryTurnPill");

  if (!s) {
    badge.classList.add("hidden");
    $("surgeryMeta").classList.add("hidden");
    $("rollbackSurgeryBtn").classList.add("hidden");
    $("rawDiffDetails").classList.add("hidden");
    if (followupBox) followupBox.classList.add("hidden");
    if (opsSumEl) opsSumEl.textContent = "修改内容";
    renderSurgeryReportFeed([]);
    renderSurgeryTrace([]);
    container.innerHTML = `<div class="empty-state compact">点击「微创手术」启动 Code Harness：Agent 将读取设定积木、细纲、用户输入与静态体检，主动检索漏网文病，逐段微创修改并过门禁验收。</div>`;
    return;
  }

  badge.classList.remove("hidden");
  if (s.rolledBack) {
    badge.textContent = "已撤销";
    badge.className = "status-tag";
  } else {
    badge.textContent = "已生效";
    badge.className = "status-tag applied";
  }

  $("rollbackSurgeryBtn").classList.toggle("hidden", s.rolledBack || !s.changed);

  if (followupBox) {
    const canShowFollowup = Boolean(s.jobId && s.canFollowup !== false && !state.activeSurgeryJobId);
    followupBox.classList.toggle("hidden", !canShowFollowup);
    if (turnPill) turnPill.textContent = `第 ${s.turnCount || 1} 轮 · 保留上下文`;
  }

  if (Array.isArray(s.trace) && s.trace.length) {
    const fCnt = (s.filesInspected || []).length;
    const srCnt = (s.searchesPerformed || []).length;
    renderSurgeryReportFeed(s.trace, { running: false });
    renderSurgeryTrace(s.trace, {
      open: false,
      summaryText: `底层工具调用明细（${s.stepsExecuted || 1} 步 · 读档 ${fCnt} 文件 · 主动检索 ${srCnt} 次）`,
    });
  } else {
    renderSurgeryReportFeed([]);
    renderSurgeryTrace([]);
  }

  if (opsSumEl) {
    const parts = [];
    if (s.lintCount) parts.push(`静态 ${s.lintCount}`);
    if (s.semanticCount) parts.push(`自主巡检 ${s.semanticCount}`);
    if (s.followupCount) parts.push(`继续对话 ${s.followupCount}`);
    if (s.annCount) parts.push(`批注 ${s.annCount}`);
    opsSumEl.textContent = s.ops.length
      ? `修改内容（共 ${s.ops.length} 处${parts.length ? ` · ${parts.join(" / ")}` : ""}）`
      : "修改内容（0 处）";
  }

  if (!s.ops.length) {
    container.innerHTML = `<div class="empty-state compact">本次未产生正文替换记录，可在上方输入框继续对 Agent 提要求。</div>`;
    return;
  }

  container.innerHTML = s.ops
    .map((op, idx) => {
      const canReject = !s.rolledBack && !op.rejected && op.tool === "replace_text" && op.args?.new_text;
      const cat = op.args?.category || "lint";
      const catLabel =
        cat === "semantic"
          ? "自主巡检"
          : cat === "followup"
          ? "继续对话"
          : cat === "annotation"
          ? "人工批注"
          : "静态体检";
      const pTag = op.args?.para_index != null ? `P${op.args.para_index} · ` : "";
      let bodyHtml = "";
      if (op.tool === "replace_text") {
        bodyHtml = renderInlineCharDiff(op.args.old_text || "", op.args.new_text || "");
      } else if (op.tool === "split_paragraph") {
        bodyHtml = `<span class="word-add">[拆分段落]</span>\n${escapeHtml(op.args.first_part || "")}\n\n${escapeHtml(op.args.second_part || "")}`;
      }
      return `
        <div class="diff-op-card ${op.rejected || s.rolledBack ? "rejected" : ""} ${op.collapsed ? "is-collapsed" : ""}" data-card-idx="${idx}">
          <div class="diff-op-head" title="点击收起/展开此条对比">
            <span><span class="op-cat-tag cat-${escapeHtml(cat)}">${catLabel}</span>#${idx + 1} · ${escapeHtml(pTag + (op.args?.reason || op.detail || "局部替换"))}</span>
            ${
              op.rejected
                ? `<span class="muted-text">已拒绝</span>`
                : canReject
                ? `<button class="text-btn reject-op-btn" data-op-idx="${idx}" type="button">拒绝此条</button>`
                : ""
            }
          </div>
          <div class="diff-inline-box">${bodyHtml}</div>
        </div>`;
    })
    .join("");

  container.querySelectorAll(".diff-op-head").forEach((headEl) => {
    headEl.addEventListener("click", (e) => {
      if (e.target.closest(".reject-op-btn")) return;
      const card = headEl.closest(".diff-op-card");
      if (!card) return;
      const idx = parseInt(card.dataset.cardIdx, 10);
      const op = state.lastSurgery?.ops?.[idx];
      if (op) op.collapsed = !op.collapsed;
      card.classList.toggle("is-collapsed");
    });
  });

  container.querySelectorAll(".reject-op-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const idx = parseInt(btn.dataset.opIdx, 10);
      const op = state.lastSurgery.ops[idx];
      if (!op || !op.args) return;
      const cur = $("proseEditor").value;
      if (!cur.includes(op.args.new_text)) {
        return showToast("该片段已被手动修改，无法单条回退");
      }
      pushUndoSnapshot(cur, `拒绝改动#${idx + 1}前`);
      $("proseEditor").value = cur.replace(op.args.new_text, op.args.old_text);
      op.rejected = true;
      autoResizeEditor();
      updateProseStats();
      saveAutoDraft();
      renderSurgeryOps();
      await runLint(true);
      showToast(`已回退改动 #${idx + 1} 并重新体检`);
    });
  });
}

const SURGERY_JOB_STORAGE_KEY = "nw_v1_active_surgery_job_id";

function stopSurgeryJobPolling() {
  if (state.surgeryJobPollTimer) {
    clearTimeout(state.surgeryJobPollTimer);
    state.surgeryJobPollTimer = null;
  }
}

function setSurgeryRunningUI(active, statusText = "") {
  const btn = $("surgeryBtn");
  const stopBtn = $("stopSurgeryBtn");
  const fuBtn = $("surgeryFollowupBtn");
  const fuInput = $("surgeryFollowupInput");
  if (btn) {
    btn.disabled = active;
    const sp = btn.querySelector("span");
    if (sp) sp.textContent = active ? "后台手术中..." : "微创手术";
  }
  if (stopBtn) {
    stopBtn.classList.toggle("hidden", !active);
    stopBtn.disabled = false;
    stopBtn.onclick = active ? cancelActiveSurgeryJob : null;
  }
  if (fuBtn) fuBtn.disabled = active;
  if (fuInput) fuInput.disabled = active;
  const traceSumEl = $("surgeryTraceSummary");
  if (active && traceSumEl && statusText) {
    traceSumEl.textContent = statusText;
  }
}

function applySurgeryJobSnapshot(job, { isFinal = false } = {}) {
  if (!job) return;
  const details = $("surgeryTraceDetails");
  const traceListEl = $("surgeryTraceList");
  const traceSumEl = $("surgeryTraceSummary");

  const traceArr = Array.isArray(job.trace) ? job.trace : [];
  if (details && traceListEl) {
    details.classList.remove("hidden");
    const rendered = Number(state.surgeryTraceRenderedCount || 0);
    if (traceArr.length < rendered) {
      traceListEl.innerHTML = "";
      state.surgeryTraceRenderedCount = 0;
    }
    const startIdx = Number(state.surgeryTraceRenderedCount || 0);
    if (traceArr.length > startIdx) {
      const htmlChunk = traceArr.slice(startIdx).map(formatTraceEventRow).join("");
      traceListEl.insertAdjacentHTML("beforeend", htmlChunk);
      traceListEl.scrollTop = traceListEl.scrollHeight;
      state.surgeryTraceRenderedCount = traceArr.length;
    }
  }

  if (job.status === "running") {
    const elapsed = Number(job.elapsed_sec || 0).toFixed(0);
    renderSurgeryReportFeed(traceArr, {
      liveProgress: job.live_progress || null,
      running: true,
      statusText: `${job.status_text || "运行中..."} (${elapsed}s)`,
    });
    setSurgeryRunningUI(
      true,
      `底层工具调用明细 · ${job.model || ""} · ${job.status_text || "运行中..."} (${elapsed}s)`
    );
    const timerEl = $("surgeryTimer");
    if (timerEl) timerEl.textContent = `${elapsed}s`;
    return;
  }

  if (isFinal) {
    stopSurgeryJobPolling();
    state.activeSurgeryJobId = null;
    if (job.job_id) {
      state.lastSurgeryJobId = job.job_id;
      try {
        localStorage.setItem(SURGERY_JOB_STORAGE_KEY, job.job_id);
      } catch {
        // ignore
      }
    }
    setSurgeryRunningUI(false, "");

    if (job.session_metrics) updateMetricsUI(job.session_metrics);
    loadBillingInfo(false);

    if (job.status === "error") {
      if (state.lastSurgery && job.job_id) {
        state.lastSurgery.jobId = job.job_id;
        state.lastSurgery.canFollowup = Boolean(job.can_followup);
      }
      renderSurgeryOps();
      showToast(`后台手术中断: ${job.error || "执行异常"}`, 4500);
      return;
    }

    const s = job.surgery;
    if (!s) {
      if (!state.lastSurgery && job.job_id && job.can_followup) {
        state.lastSurgery = {
          jobId: job.job_id,
          canFollowup: true,
          turnCount: job.turn_count || 1,
          beforeText: $("proseEditor").value,
          annotations: [],
          ops: [],
          changed: false,
          rolledBack: false,
          trace: traceArr,
          stepsExecuted: job.current_step || 0,
          filesInspected: [],
          searchesPerformed: [],
          semanticCount: 0,
          lintCount: 0,
          followupCount: 0,
          annCount: 0,
        };
      }
      renderSurgeryOps();
      if (job.status === "cancelled") showToast("已手动停止手术，可继续输入指令对话");
      return;
    }

    state.lintReport = s.after_report;
    const appliedOps = [];
    for (const r of s.rounds || []) {
      for (const op of r.operations || []) {
        if (op.applied && (op.tool === "replace_text" || op.tool === "split_paragraph")) {
          appliedOps.push({ ...op, rejected: false, collapsed: false });
        }
      }
    }

    const origText = typeof job.original_text === "string" ? job.original_text : $("proseEditor").value;
    const finalText = typeof job.final_text === "string" ? job.final_text : origText;
    const curEditorVal = $("proseEditor").value;
    const changed = Boolean(!s.rolled_back_any && finalText !== origText);
    const sameChapter = !job.chapter_id || !state.currentChapterId || job.chapter_id === state.currentChapterId;

    if (changed && sameChapter && curEditorVal !== finalText) {
      pushUndoSnapshot(curEditorVal, "Code Harness 手术前");
      $("proseEditor").value = finalText;
      autoResizeEditor();
      updateProseStats();
      if (state.mode === "book") renderBookReader();
      saveAutoDraft();
      autoArchiveCurrentChapter();
    }
    loadSidebarChapters();

    state.lastSurgery = {
      jobId: job.job_id,
      canFollowup: Boolean(job.can_followup),
      turnCount: s.turn_count || job.turn_count || 1,
      beforeText: origText,
      annotations: state.pendingSurgeryAnnotations || [],
      ops: appliedOps,
      changed,
      rolledBack: Boolean(s.rolled_back_any),
      trace: s.trace || traceArr,
      stepsExecuted: s.steps_executed || s.rounds_executed || 1,
      filesInspected: s.files_inspected || [],
      searchesPerformed: s.searches_performed || [],
      semanticCount: s.semantic_edits_count || 0,
      lintCount: s.lint_edits_count || 0,
      followupCount: s.followup_edits_count || 0,
      annCount: s.annotation_edits_count || 0,
    };
    state.pendingSurgeryAnnotations = [];

    if (!s.rolled_back_any && job.status === "done" && state.annotations.length) {
      state.annotations = [];
      renderAnnotationsList();
    }

    renderLintPanel();
    const meta = $("surgeryMeta");
    meta.classList.remove("hidden");
    const hitRate = Number(job.metrics?.cache_hit_rate_pct || 0);
    const cacheStr = hitRate > 0 ? ` · 缓存 ${hitRate}%` : "";
    const statusNote =
      job.status === "cancelled"
        ? ` · <span style="color:var(--accent)">已手动停止</span>`
        : s.rolled_back_any
        ? ` · <span style="color:var(--danger)">已安全回滚</span>`
        : "";
    const fuPart = s.followup_edits_count ? ` / 对话 <strong>${s.followup_edits_count}</strong>` : "";
    meta.innerHTML =
      `累计 <strong>${s.steps_executed || s.rounds_executed}</strong> 步（第 ${s.turn_count || job.turn_count || 1} 轮） · 体检 <strong>${s.before_report.total_count} → ${s.after_report.total_count}</strong>` +
      ` · 静态 <strong>${s.lint_edits_count ?? 0}</strong> / 自主巡检 <strong>${s.semantic_edits_count ?? 0}</strong>${fuPart}` +
      ` · <strong>${job.metrics?.total_elapsed_sec ?? job.elapsed_sec}s</strong>${cacheStr}${statusNote}`;

    renderSurgeryOps();
    renderRawUnifiedDiff(s.combined_diff);
    activateTab("diff");
    if (traceSumEl && details) details.open = false;

    if (job.status === "cancelled") {
      showToast("已手动停止手术，可在下方继续输入要求");
    } else {
      showToast(
        `后台手术完成：体检 ${s.before_report.total_count} → ${s.after_report.total_count}（自主巡检 ${s.semantic_edits_count ?? 0} 处）`,
        4200
      );
    }
  }
}

function attachToSurgeryJob(jobId, initialJob = null) {
  stopSurgeryJobPolling();
  const switching = state.activeSurgeryJobId !== jobId;
  state.activeSurgeryJobId = jobId;
  try {
    localStorage.setItem(SURGERY_JOB_STORAGE_KEY, jobId);
  } catch {
    // ignore
  }

  if (switching) {
    state.surgeryTraceRenderedCount = 0;
    const traceListEl = $("surgeryTraceList");
    if (traceListEl) traceListEl.innerHTML = "";
  }

  if (!initialJob || initialJob.status === "running") {
    openRightRailIfMobile();
    activateTab("diff");
    const details = $("surgeryTraceDetails");
    if (details) {
      details.classList.remove("hidden");
      details.open = true;
    }
    if ($("diffOpsList")) {
      $("diffOpsList").innerHTML = `<div class="loading-card"><div class="spinner"></div><div>电脑后台运行 Code Harness（手机可放心锁屏或切后台）... <strong id="surgeryTimer">${Number(initialJob?.elapsed_sec || 0).toFixed(0)}s</strong></div></div>`;
    }
  }

  if (initialJob) {
    applySurgeryJobSnapshot(initialJob, { isFinal: initialJob.status !== "running" });
    if (initialJob.status !== "running") return;
  } else {
    setSurgeryRunningUI(true, "连接电脑后台手术任务...");
  }

  let consecutiveErrs = 0;
  const pollOnce = async () => {
    if (state.activeSurgeryJobId !== jobId) return;
    try {
      const data = await apiJson(`/api/surgery/jobs/${encodeURIComponent(jobId)}`);
      if (state.activeSurgeryJobId !== jobId) return;
      consecutiveErrs = 0;
      const job = data.job;
      if (!job) {
        stopSurgeryJobPolling();
        state.activeSurgeryJobId = null;
        try { localStorage.removeItem(SURGERY_JOB_STORAGE_KEY); } catch {}
        setSurgeryRunningUI(false, "");
        return;
      }
      const finished = job.status !== "running";
      applySurgeryJobSnapshot(job, { isFinal: finished });
      if (!finished && state.activeSurgeryJobId === jobId) {
        state.surgeryJobPollTimer = setTimeout(pollOnce, 650);
      }
    } catch (err) {
      consecutiveErrs += 1;
      if (/404|不存在/.test(String(err.message || "")) || consecutiveErrs >= 25) {
        stopSurgeryJobPolling();
        state.activeSurgeryJobId = null;
        try { localStorage.removeItem(SURGERY_JOB_STORAGE_KEY); } catch {}
        setSurgeryRunningUI(false, "");
        renderSurgeryOps();
        return;
      }
      if (state.activeSurgeryJobId === jobId) {
        setSurgeryRunningUI(true, "网络重连中（电脑后台继续运行手术）...");
        state.surgeryJobPollTimer = setTimeout(pollOnce, 1500);
      }
    }
  };
  state.surgeryJobPollTimer = setTimeout(pollOnce, 500);
}

async function checkAndReattachActiveSurgeryJob({ silent = true } = {}) {
  try {
    const data = await apiJson("/api/surgery/jobs/active");
    if (data?.active && data.job?.job_id) {
      if (state.activeSurgeryJobId !== data.job.job_id) {
        attachToSurgeryJob(data.job.job_id, data.job);
        if (!silent) showToast("已重新接管电脑后台正在运行的微创手术");
      }
      return true;
    }
    // 若刚才锁屏/刷新期间手术刚好跑完了，从本地记录的 job_id 拉回最终 Diff 与轨迹
    let savedId = null;
    try {
      savedId = localStorage.getItem(SURGERY_JOB_STORAGE_KEY);
    } catch {
      savedId = null;
    }
    if (savedId) {
      try {
        const res = await apiJson(`/api/surgery/jobs/${encodeURIComponent(savedId)}`);
        if (res?.job) {
          attachToSurgeryJob(savedId, res.job);
          return true;
        }
      } catch {
        try { localStorage.removeItem(SURGERY_JOB_STORAGE_KEY); } catch {}
      }
    }
  } catch {
    // ignore
  }
  return false;
}

async function cancelActiveSurgeryJob() {
  if (!state.activeSurgeryJobId) {
    setSurgeryRunningUI(false, "");
    return;
  }
  const jid = state.activeSurgeryJobId;
  const stopBtn = $("stopSurgeryBtn");
  if (stopBtn) stopBtn.disabled = true;
  stopSurgeryJobPolling();
  setSurgeryRunningUI(true, "正在停止手术...");
  if (stopBtn) stopBtn.disabled = true;
  try {
    const data = await apiJson(`/api/surgery/jobs/${encodeURIComponent(jid)}/cancel`, { method: "POST" });
    if (data?.job) {
      applySurgeryJobSnapshot(data.job, { isFinal: true });
    } else {
      state.activeSurgeryJobId = null;
      try { localStorage.removeItem(SURGERY_JOB_STORAGE_KEY); } catch {}
      setSurgeryRunningUI(false, "");
      renderSurgeryOps();
      showToast("已手动停止手术");
    }
  } catch (err) {
    state.activeSurgeryJobId = null;
    try { localStorage.removeItem(SURGERY_JOB_STORAGE_KEY); } catch {}
    setSurgeryRunningUI(false, "");
    renderSurgeryOps();
    showToast("已停止手术");
  } finally {
    if (stopBtn) stopBtn.disabled = false;
  }
}

async function runSurgery() {
  const text = $("proseEditor").value.trim();
  if (!text) return showToast("正文为空");
  if (state.activeSurgeryJobId) {
    openRightRailIfMobile();
    activateTab("diff");
    return showToast("当前已有后台手术正在运行中");
  }

  state.pendingSurgeryAnnotations = state.annotations.map((a) => ({ ...a }));
  setSurgeryRunningUI(true, "正在启动电脑后台 Code Harness...");
  openRightRailIfMobile();
  activateTab("diff");
  if ($("surgeryFollowupBox")) $("surgeryFollowupBox").classList.add("hidden");
  $("diffOpsList").innerHTML = `<div class="loading-card"><div class="spinner"></div><div>正在启动后台 Code Harness（不限步数）...</div></div>`;

  try {
    const data = await apiJson("/api/surgery/jobs", {
      method: "POST",
      body: JSON.stringify({
        text,
        chapter_id: state.currentChapterId || null,
        annotations: state.annotations,
        custom_banned_words: getBannedWords(),
        max_steps: 0,
        mode: "agent",
        chapter_title: $("chapterTitleInput")?.value?.trim() || "",
        user_prompt: $("promptInput")?.value?.trim() || "",
        plan: state.plan || null,
        model: $("surgeryModelSelect")?.value || $("toolModelSelect").value || null,
        reasoning_effort: $("surgeryReasoningSelect")?.value || "auto",
        thinking_budget: getThinkingBudget(),
      }),
    });
    attachToSurgeryJob(data.job_id, data.job);
    showToast("微创手术已交由电脑后台运行（不限步数），手机可放心锁屏或切后台", 3200);
  } catch (err) {
    setSurgeryRunningUI(false, "");
    renderSurgeryOps();
    showToast(`启动手术失败: ${err.message}`, 4200);
  }
}

async function sendSurgeryFollowup() {
  const input = $("surgeryFollowupInput");
  const msg = (input?.value || "").trim();
  if (!msg) return showToast("请输入想让手术 Agent 继续修改的要求");
  if (state.activeSurgeryJobId) return showToast("当前手术正在后台执行中，请稍候");

  const jid = state.lastSurgery?.jobId || state.lastSurgeryJobId;
  if (!jid) return showToast("当前暂无可继续对话的手术会话，请先点击「微创手术」");

  setSurgeryRunningUI(true, `继续对话 · ${msg.slice(0, 36)}`);
  if (input) input.value = "";
  const details = $("surgeryTraceDetails");
  if (details) {
    details.classList.remove("hidden");
    details.open = true;
  }

  try {
    const data = await apiJson(`/api/surgery/jobs/${encodeURIComponent(jid)}/followup`, {
      method: "POST",
      body: JSON.stringify({
        message: msg,
        current_text: $("proseEditor").value,
        model: $("surgeryModelSelect")?.value || $("toolModelSelect").value || null,
        reasoning_effort: $("surgeryReasoningSelect")?.value || "auto",
        thinking_budget: getThinkingBudget(),
      }),
    });
    attachToSurgeryJob(data.job_id, data.job);
    showToast("已将追问发给电脑后台的手术 Agent（复用上下文与缓存）", 3000);
  } catch (err) {
    setSurgeryRunningUI(false, "");
    if (input) input.value = msg;
    renderSurgeryOps();
    showToast(`继续对话失败: ${err.message}`, 4200);
  }
}

async function rollbackLastSurgery() {
  const s = state.lastSurgery;
  if (!s || s.rolledBack) return;
  pushUndoSnapshot($("proseEditor").value, "撤销手术前");
  $("proseEditor").value = s.beforeText;
  s.rolledBack = true;

  if (s.annotations && s.annotations.length) {
    state.annotations = s.annotations.map((a) => ({ ...a }));
    renderAnnotationsList();
  }

  autoResizeEditor();
  updateProseStats();
  saveAutoDraft();
  renderSurgeryOps();
  await runLint(true);
  showToast("已撤销本次手术，批注与体检状态已同步恢复");
}

// =======================
// 读者诊断
// =======================

async function runDiagnose() {
  const text = $("proseEditor").value.trim();
  if (!text) return showToast("正文为空");
  const btn = $("diagnoseBtn");
  const panelBtn = $("panelDiagnoseBtn");
  btn.disabled = true;
  btn.querySelector("span").textContent = "诊断中...";
  if (panelBtn) {
    panelBtn.disabled = true;
    panelBtn.textContent = "诊断中...";
  }

  state.diagnoseAbort = new AbortController();
  const t0 = performance.now();
  openRightRailIfMobile();
  activateTab("diagnose");
  $("diagnoseBox").innerHTML = `
    <div class="loading-card">
      <div class="spinner"></div>
      <div>读者与责编正在通读正文... <strong id="diagTimer">0.0s</strong></div>
      <button id="cancelDiagBtn" class="btn btn-ghost btn-xs" type="button">取消诊断</button>
    </div>`;
  $("cancelDiagBtn").addEventListener("click", () => {
    if (state.diagnoseAbort) state.diagnoseAbort.abort();
  });

  const timerId = setInterval(() => {
    const el = $("diagTimer");
    if (el) el.textContent = `${((performance.now() - t0) / 1000).toFixed(1)}s`;
  }, 200);

  try {
    const data = await apiJson("/api/diagnose", {
      method: "POST",
      signal: state.diagnoseAbort.signal,
      body: JSON.stringify({
        text,
        model: $("surgeryModelSelect")?.value || $("toolModelSelect").value || null,
        reasoning_effort: $("surgeryReasoningSelect")?.value || "auto",
        thinking_budget: getThinkingBudget(),
      }),
    });
    const d = data.diagnosis || {};
    updateMetricsUI(data.session_metrics);
    loadBillingInfo(false);

    const hasContent =
      !data.parse_failed &&
      ((d.highlights && d.highlights.length) ||
        (d.drag_points && d.drag_points.length) ||
        (d.ai_flavor_warnings && d.ai_flavor_warnings.length) ||
        (d.actionable_tips && d.actionable_tips.length) ||
        (d.verdict && d.verdict.length > 8));

    if (!hasContent) {
      $("diagnoseBox").innerHTML = `
        <div class="error-banner">
          <strong>诊断结构返回为空</strong>
          <div>本次耗时 ${data.metrics.total_elapsed_sec}s（${data.metrics.total_tokens}t），未提取到有效条目，请重试或切换工具模型。</div>
          <div><button id="retryDiagBtn" class="btn btn-primary btn-xs" type="button">重新诊断</button></div>
          ${data.raw_fallback ? `<details><summary>查看原始输出</summary><pre style="white-space:pre-wrap;margin-top:6px;">${escapeHtml(data.raw_fallback)}</pre></details>` : ""}
        </div>`;
      $("retryDiagBtn").addEventListener("click", runDiagnose);
      return showToast("诊断返回为空，请重试", 3200);
    }

    const renderRich = (s) =>
      escapeHtml(s || "")
        .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
        .replace(/\*([^*]+)\*/g, "<em>$1</em>");

    const listHtml = (title, arr) =>
      arr && arr.length
        ? `<div class="diag-group"><h4>${title}</h4><ul>${arr.map((x) => `<li>${renderRich(x)}</li>`).join("")}</ul></div>`
        : "";

    $("diagnoseBox").innerHTML = `
      <div class="diag-score">${escapeHtml(d.score ?? "?")} <span style="font-size:13px;color:var(--ink-muted);font-weight:400">/ 10</span></div>
      <div>${renderRich(d.verdict || "")}</div>
      ${listHtml("亮点", d.highlights)}
      ${listHtml("拖沓与别扭处", d.drag_points)}
      ${listHtml("AI 味提醒", d.ai_flavor_warnings)}
      ${listHtml("可执行修改建议", d.actionable_tips)}
    `;
    showToast(`读者诊断完成（${data.metrics.total_elapsed_sec}s）`);
  } catch (err) {
    if (err.name === "AbortError") {
      $("diagnoseBox").innerHTML = `<div class="empty-state compact">已取消本次诊断。</div>`;
      showToast("已取消诊断");
    } else {
      $("diagnoseBox").innerHTML = `<div class="error-banner"><strong>诊断失败</strong><div>${escapeHtml(err.message)}</div></div>`;
      showToast(`诊断失败: ${err.message}`, 4000);
    }
  } finally {
    clearInterval(timerId);
    state.diagnoseAbort = null;
    btn.disabled = false;
    btn.querySelector("span").textContent = "读者诊断";
    if (panelBtn) {
      panelBtn.disabled = false;
      panelBtn.textContent = "开始诊断";
    }
  }
}

// =======================
// 章节存档
// =======================

async function saveChapter() {
  const text = $("proseEditor").value.trim();
  const title = $("chapterTitleInput").value.trim() || state.plan?.chapter_title || "未命名章节";
  if (!text && !state.plan) return showToast("没有可保存的内容");
  try {
    const data = await apiJson("/api/chapters", {
      method: "POST",
      body: JSON.stringify({
        chapter_id: state.currentChapterId,
        title,
        user_prompt: $("promptInput").value,
        plan: state.plan,
        text,
        banned_words: getBannedWords(),
      }),
    });
    state.currentChapterId = data.saved.chapter_id;
    saveAutoDraft();
    loadSidebarChapters();
    showToast(`已保存「${title}」`);
  } catch (err) {
    showToast(err.message);
  }
}

function saveLeftRailState() {
  try {
    localStorage.setItem(
      LEFT_RAIL_STORAGE_KEY,
      JSON.stringify({ collapsed: Boolean(state.leftRailCollapsed), tab: state.leftRailTab })
    );
  } catch {
    // ignore
  }
}

function restoreLeftRailState() {
  try {
    const raw = localStorage.getItem(LEFT_RAIL_STORAGE_KEY);
    if (!raw) return;
    const saved = JSON.parse(raw);
    if (saved && typeof saved === "object") {
      if (saved.tab === "history" || saved.tab === "blocks") state.leftRailTab = saved.tab;
      if (typeof saved.collapsed === "boolean") state.leftRailCollapsed = saved.collapsed;
    }
  } catch {
    // ignore
  }
}

function applyLeftRailUI() {
  const grid = $("workspaceGrid");
  if (!isNarrowViewport()) {
    grid.classList.toggle("left-hidden", Boolean(state.leftRailCollapsed));
  }
  document.querySelectorAll(".left-tab").forEach((b) => {
    b.classList.toggle("active", b.dataset.leftTab === state.leftRailTab);
  });
  document.querySelectorAll(".mini-rail-btn[data-left-tab]").forEach((b) => {
    b.classList.toggle("active", b.dataset.leftTab === state.leftRailTab);
  });
  if ($("leftPaneHistory")) $("leftPaneHistory").classList.toggle("active", state.leftRailTab === "history");
  if ($("leftPaneBlocks")) $("leftPaneBlocks").classList.toggle("active", state.leftRailTab === "blocks");
}

function saveRightRailState() {
  try {
    localStorage.setItem(
      RIGHT_RAIL_STORAGE_KEY,
      JSON.stringify({ collapsed: Boolean(state.rightRailCollapsed), tab: state.rightRailTab })
    );
  } catch {
    // ignore
  }
}

function restoreRightRailState() {
  try {
    const raw = localStorage.getItem(RIGHT_RAIL_STORAGE_KEY);
    if (!raw) return;
    const saved = JSON.parse(raw);
    if (saved && typeof saved === "object") {
      if (["lint", "diff", "diagnose"].includes(saved.tab)) state.rightRailTab = saved.tab;
      if (typeof saved.collapsed === "boolean") state.rightRailCollapsed = saved.collapsed;
    }
  } catch {
    // ignore
  }
}

function applyRightRailUI() {
  const grid = $("workspaceGrid");
  if (!isNarrowViewport()) {
    grid.classList.toggle("right-hidden", Boolean(state.rightRailCollapsed));
  }
  const tab = ["lint", "diff", "diagnose"].includes(state.rightRailTab) ? state.rightRailTab : "lint";
  document.querySelectorAll(".ins-tab").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === tab);
  });
  document.querySelectorAll(".mini-rail-btn[data-right-tab]").forEach((b) => {
    b.classList.toggle("active", b.dataset.rightTab === tab);
  });
  document.querySelectorAll(".ins-pane").forEach((p) => {
    p.classList.toggle("active", p.id === `tab-${tab}`);
  });
}

function syncDrawerBackdrop() {
  const backdrop = $("drawerBackdrop");
  const grid = $("workspaceGrid");
  if (!backdrop || !grid) return;
  const open =
    isNarrowViewport() &&
    (grid.classList.contains("mobile-left-open") || grid.classList.contains("mobile-right-open"));
  backdrop.classList.toggle("hidden", !open);
  backdrop.classList.toggle("open", open);
  backdrop.setAttribute("aria-hidden", open ? "false" : "true");
}

function closeMobileDrawers() {
  const grid = $("workspaceGrid");
  grid.classList.remove("mobile-left-open", "mobile-right-open");
  syncDrawerBackdrop();
}

function toggleRightRailCollapsed() {
  const grid = $("workspaceGrid");
  if (isNarrowViewport()) {
    grid.classList.remove("mobile-left-open", "left-hidden", "right-hidden", "focus-mode");
    grid.classList.toggle("mobile-right-open");
    syncDrawerBackdrop();
    return;
  }
  grid.classList.remove("focus-mode", "mobile-left-open", "mobile-right-open");
  $("focusModeBtn").classList.remove("active");
  state.rightRailCollapsed = !state.rightRailCollapsed;
  applyRightRailUI();
  saveRightRailState();
  syncDrawerBackdrop();
}

function setLeftRailTab(tab, { expand = false } = {}) {
  state.leftRailTab = tab === "history" ? "history" : "blocks";
  if (expand) {
    const grid = $("workspaceGrid");
    if (isNarrowViewport()) {
      grid.classList.remove("mobile-right-open", "focus-mode");
      grid.classList.add("mobile-left-open");
    } else {
      state.leftRailCollapsed = false;
      grid.classList.remove("focus-mode");
      $("focusModeBtn").classList.remove("active");
    }
  }
  applyLeftRailUI();
  saveLeftRailState();
  syncDrawerBackdrop();
  if (state.leftRailTab === "history") loadSidebarChapters();
}

function toggleLeftRailCollapsed() {
  const grid = $("workspaceGrid");
  if (isNarrowViewport()) {
    grid.classList.remove("mobile-right-open", "left-hidden", "right-hidden", "focus-mode");
    grid.classList.toggle("mobile-left-open");
    syncDrawerBackdrop();
    return;
  }
  grid.classList.remove("focus-mode", "mobile-left-open", "mobile-right-open");
  $("focusModeBtn").classList.remove("active");
  state.leftRailCollapsed = !state.leftRailCollapsed;
  applyLeftRailUI();
  saveLeftRailState();
  syncDrawerBackdrop();
}

function startNewBlankChapter() {
  const curText = $("proseEditor").value;
  if (curText.trim()) {
    pushUndoSnapshot(curText, "新建空白章节前");
  }
  state.currentChapterId = null;
  state.plan = null;
  state.segmentTexts = {};
  state.segmentSeeds = {};
  state.annotations = [];
  state.lastSurgery = null;
  state.lintReport = null;
  $("chapterTitleInput").value = "";
  $("promptInput").value = "";
  $("proseEditor").value = "";
  $("diagnoseBox").innerHTML = `<div class="empty-state compact">写完后若想听第二双眼睛挑刺，点击底部「读者诊断」。</div>`;
  renderOutline();
  renderAnnotationsList();
  renderSurgeryOps();
  renderLintPanel();
  renderActiveSeedBanner({ visible: false });
  autoResizeEditor();
  updateProseStats();
  saveAutoDraft();
  renderSidebarChapters($("sidebarChapterSearch")?.value || "");
  switchStageView("plan");
  if (isNarrowViewport()) closeMobileDrawers();
  setTimeout(() => $("promptInput")?.focus(), 40);
  showToast("已新建空白章节，开始构思吧");
}

async function loadChapterById(chapterId, { runLintAfter = false, silentToast = false } = {}) {
  const ch = await apiJson(`/api/chapters/${encodeURIComponent(chapterId)}`);
  const curText = $("proseEditor").value;
  if (curText.trim() && curText !== (ch.text || "")) {
    pushUndoSnapshot(curText, `载入「${ch.title}」前`);
  }
  state.currentChapterId = ch.chapter_id;
  $("chapterTitleInput").value = ch.title || "";
  $("promptInput").value = ch.user_prompt || "";
  $("bannedWordsInput").value = (ch.banned_words || []).join("，");
  state.plan = ch.plan || null;
  state.segmentTexts = {};
  syncParamsFromPlan(state.plan);
  renderOutline();
  $("proseEditor").value = ch.text || "";

  state.annotations = [];
  state.lastSurgery = null;
  state.lintReport = null;
  renderAnnotationsList();
  renderSurgeryOps();
  renderLintPanel();
  renderActiveSeedBanner({ visible: false });
  $("diagnoseBox").innerHTML = `<div class="empty-state compact">已载入「${escapeHtml(ch.title)}」，如需诊断请点击「读者诊断」。</div>`;

  autoResizeEditor();
  updateProseStats();
  saveAutoDraft();
  $("chaptersModal").classList.add("hidden");
  if (isNarrowViewport()) closeMobileDrawers();
  renderSidebarChapters($("sidebarChapterSearch")?.value || "");
  switchStageView(ch.text && ch.text.trim() ? "write" : "plan");
  if (state.mode === "book") renderBookReader();
  else if (state.mode === "read") renderReader();
  if (runLintAfter) runLint(true);
  if (!silentToast) showToast(`已载入「${ch.title}」`);
}

function syncHistoryBadges(count) {
  const n = Number(count || 0);
  if ($("leftHistoryCountBadge")) $("leftHistoryCountBadge").textContent = String(n);
  if ($("miniHistoryBadge")) {
    $("miniHistoryBadge").textContent = String(n);
    $("miniHistoryBadge").classList.toggle("hidden", n <= 0);
  }
}

async function loadSidebarChapters() {
  try {
    const data = await apiJson("/api/chapters");
    state.chaptersCache = data.chapters || [];
    syncHistoryBadges(state.chaptersCache.length);
    renderSidebarChapters($("sidebarChapterSearch")?.value || "");
  } catch (err) {
    console.warn("加载历史章节失败:", err);
  }
}

function renderSidebarChapters(filterText = "") {
  const box = $("sidebarChaptersList");
  if (!box) return;
  const q = filterText.trim().toLowerCase();
  const items = state.chaptersCache.filter(
    (ch) => !q || (ch.title || "").toLowerCase().includes(q) || (ch.excerpt || "").toLowerCase().includes(q)
  );
  if (!items.length) {
    box.innerHTML = `<div class="empty-state compact">${q ? "无匹配章节。" : "暂无历史章节，点上方「新建空白章节」或 Ctrl+S 归档当前章。"}</div>`;
    return;
  }
  box.innerHTML = items
    .map((ch) => {
      const active = ch.chapter_id === state.currentChapterId ? "active" : "";
      const shortTime = (ch.updated_at || "").replace(/^\d{4}-/, "");
      return `
      <div class="history-item ${active}" data-ch-id="${escapeHtml(ch.chapter_id)}">
        <div class="history-item-top">
          <span class="history-item-title" title="${escapeHtml(ch.title)}">${escapeHtml(ch.title)}</span>
          <div class="history-item-actions">
            <a class="history-mini-act" href="/api/chapters/${encodeURIComponent(ch.chapter_id)}/export?fmt=txt" download="${escapeHtml(ch.title)}.txt" title="导出 TXT">TXT</a>
            <button class="history-mini-act danger del-hist-btn" data-id="${escapeHtml(ch.chapter_id)}" type="button" title="删除章节">✕</button>
          </div>
        </div>
        <div class="history-item-meta">${ch.char_count} 字 · ${escapeHtml(shortTime)}</div>
        ${ch.excerpt ? `<div class="history-item-excerpt">${escapeHtml(ch.excerpt)}</div>` : ""}
      </div>`;
    })
    .join("");

  box.querySelectorAll(".history-item").forEach((row) => {
    row.addEventListener("click", async (e) => {
      if (e.target.closest(".history-item-actions")) return;
      try {
        await loadChapterById(row.dataset.chId);
      } catch (err) {
        showToast(`载入失败: ${err.message}`);
      }
    });
  });

  box.querySelectorAll(".del-hist-btn").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      e.stopPropagation();
      if (!btn.dataset.armed) {
        btn.dataset.armed = "1";
        btn.textContent = "删?";
        btn.classList.add("armed");
        setTimeout(() => {
          btn.dataset.armed = "";
          btn.textContent = "✕";
          btn.classList.remove("armed");
        }, 4000);
        return;
      }
      const delId = btn.dataset.id;
      await apiJson(`/api/chapters/${encodeURIComponent(delId)}`, { method: "DELETE" });
      if (state.currentChapterId === delId) state.currentChapterId = null;
      await loadSidebarChapters();
      showToast("章节已删除");
    });
  });
}

function renderChaptersList(filterText = "") {
  const box = $("chaptersList");
  const q = filterText.trim().toLowerCase();
  const items = state.chaptersCache.filter(
    (ch) => !q || (ch.title || "").toLowerCase().includes(q) || (ch.excerpt || "").toLowerCase().includes(q)
  );
  if (!items.length) {
    box.innerHTML = `<div class="empty-state compact">${q ? "无匹配章节。" : "暂无已保存章节。"}</div>`;
    return;
  }
  box.innerHTML = items
    .map(
      (ch) => `
    <div class="chapter-row">
      <div class="chapter-info">
        <strong>${escapeHtml(ch.title)}</strong>
        <div class="chapter-meta">${ch.char_count} 字 · ${escapeHtml(ch.updated_at)}</div>
        ${ch.excerpt ? `<div class="chapter-excerpt">${escapeHtml(ch.excerpt)}</div>` : ""}
      </div>
      <div class="chapter-actions">
        <button class="btn btn-primary btn-xs load-ch-btn" data-id="${escapeHtml(ch.chapter_id)}" type="button">载入</button>
        <a class="btn btn-ghost btn-xs" href="/api/chapters/${encodeURIComponent(ch.chapter_id)}/export?fmt=txt" download="${escapeHtml(ch.title)}.txt">TXT</a>
        <button class="btn btn-danger-outline btn-xs del-ch-btn" data-id="${escapeHtml(ch.chapter_id)}" type="button">删除</button>
      </div>
    </div>`
    )
    .join("");

  box.querySelectorAll(".load-ch-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      try {
        await loadChapterById(btn.dataset.id);
      } catch (err) {
        showToast(`载入失败: ${err.message}`);
      }
    });
  });

  box.querySelectorAll(".del-ch-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      if (!btn.dataset.armed) {
        btn.dataset.armed = "1";
        btn.textContent = "确认删?";
        btn.classList.add("btn-danger-confirm");
        setTimeout(() => {
          btn.dataset.armed = "";
          btn.textContent = "删除";
          btn.classList.remove("btn-danger-confirm");
        }, 4000);
        return;
      }
      const delId = btn.dataset.id;
      await apiJson(`/api/chapters/${encodeURIComponent(delId)}`, { method: "DELETE" });
      if (state.currentChapterId === delId) state.currentChapterId = null;
      await loadSidebarChapters();
      openChaptersModal();
      showToast("章节已删除");
    });
  });
}

async function openChaptersModal() {
  try {
    const data = await apiJson("/api/chapters");
    state.chaptersCache = data.chapters || [];
    $("chapterSearchInput").value = "";
    renderChaptersList("");
    $("chaptersModal").classList.remove("hidden");
  } catch (err) {
    showToast(err.message);
  }
}

function exportTxtLocal() {
  const text = $("proseEditor").value.trim();
  if (!text) return showToast("正文为空");
  const title = $("chapterTitleInput").value.trim() || "novel_chapter";
  const blob = new Blob([`${title}\n\n${text}\n`], { type: "text/plain;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `${title}.txt`;
  a.click();
  URL.revokeObjectURL(a.href);
  showToast(`已导出 ${title}.txt`);
}

function activateTab(name, { expand = false } = {}) {
  const tab = ["lint", "diff", "diagnose"].includes(name) ? name : "lint";
  state.rightRailTab = tab;
  if (expand) {
    const grid = $("workspaceGrid");
    if (isNarrowViewport()) {
      grid.classList.remove("mobile-left-open", "focus-mode");
      grid.classList.add("mobile-right-open");
    } else {
      state.rightRailCollapsed = false;
      grid.classList.remove("focus-mode");
      $("focusModeBtn").classList.remove("active");
    }
  }
  applyRightRailUI();
  saveRightRailState();
  syncDrawerBackdrop();
}

function isNarrowViewport() {
  return window.innerWidth <= 1080;
}

function openRightRailIfMobile() {
  const grid = $("workspaceGrid");
  if (isNarrowViewport()) {
    grid.classList.remove("mobile-left-open");
    grid.classList.add("mobile-right-open");
  } else {
    state.rightRailCollapsed = false;
    grid.classList.remove("right-hidden", "focus-mode");
    $("focusModeBtn").classList.remove("active");
    applyRightRailUI();
    saveRightRailState();
  }
  syncDrawerBackdrop();
}

// =======================
// 事件绑定
// =======================

async function importLocalBlockFiles(fileList) {
  if (!fileList || !fileList.length) return;
  const payloadFiles = [];
  for (const file of fileList) {
    if (!/\.(md|txt|json)$/i.test(file.name)) continue;
    const content = await file.text();
    payloadFiles.push({ filename: file.name, content });
  }
  if (!payloadFiles.length) return showToast("请选择 .md / .txt / .json 文件");
  try {
    const data = await apiJson("/api/blocks/import", {
      method: "POST",
      body: JSON.stringify({
        files: payloadFiles,
        enabled_by_default: false,
        split_json_keys: false,
      }),
    });
    state.blocks = data.blocks || [];
    $("blocksSummary").textContent = `${data.enabled_count}/${data.total_blocks} 已启用 · ~${data.enabled_token_estimate}t`;
    syncBlocksBadges(state.blocks, data.enabled_count, data.total_blocks);
    renderBlocks();
    showToast(`已导入 ${data.imported_count} 块设定（默认关闭，请按需拨开开关）`);
  } catch (err) {
    showToast(`导入失败: ${err.message}`, 3500);
  }
}

function bindEvents() {
  $("viewPlanBtn").addEventListener("click", () => switchStageView("plan"));
  $("viewWriteBtn").addEventListener("click", () => switchStageView("write"));

  $("toggleLeftBtn").addEventListener("click", toggleLeftRailCollapsed);
  if ($("collapseLeftBtn")) $("collapseLeftBtn").addEventListener("click", toggleLeftRailCollapsed);
  if ($("miniExpandLeftBtn")) $("miniExpandLeftBtn").addEventListener("click", toggleLeftRailCollapsed);
  if ($("newChapterBtn")) $("newChapterBtn").addEventListener("click", startNewBlankChapter);
  if ($("miniNewChapterBtn")) $("miniNewChapterBtn").addEventListener("click", startNewBlankChapter);
  if ($("miniImportBtn")) $("miniImportBtn").addEventListener("click", () => $("importBlocksInput").click());

  document.querySelectorAll(".left-tab").forEach((btn) => {
    btn.addEventListener("click", () => setLeftRailTab(btn.dataset.leftTab, { expand: false }));
  });
  document.querySelectorAll(".mini-rail-btn[data-left-tab]").forEach((btn) => {
    btn.addEventListener("click", () => setLeftRailTab(btn.dataset.leftTab, { expand: true }));
  });
  if ($("sidebarChapterSearch")) {
    $("sidebarChapterSearch").addEventListener("input", (e) => renderSidebarChapters(e.target.value));
  }

  $("toggleRightBtn").addEventListener("click", toggleRightRailCollapsed);
  if ($("collapseRightBtn")) $("collapseRightBtn").addEventListener("click", toggleRightRailCollapsed);
  if ($("miniExpandRightBtn")) $("miniExpandRightBtn").addEventListener("click", toggleRightRailCollapsed);
  if ($("closeRightDrawerBtn")) $("closeRightDrawerBtn").addEventListener("click", closeMobileDrawers);
  if ($("closeLeftDrawerBtn")) $("closeLeftDrawerBtn").addEventListener("click", closeMobileDrawers);
  if ($("drawerBackdrop")) $("drawerBackdrop").addEventListener("click", closeMobileDrawers);

  document.querySelectorAll(".mini-rail-btn[data-right-tab]").forEach((btn) => {
    btn.addEventListener("click", () => activateTab(btn.dataset.rightTab, { expand: true }));
  });

  window.addEventListener("resize", () => {
    if (!isNarrowViewport()) {
      $("workspaceGrid").classList.remove("mobile-left-open", "mobile-right-open");
      applyLeftRailUI();
      applyRightRailUI();
    } else {
      $("workspaceGrid").classList.remove("left-hidden", "right-hidden");
    }
    syncDrawerBackdrop();
  });

  $("focusModeBtn").addEventListener("click", () => {
    const grid = $("workspaceGrid");
    const on = grid.classList.toggle("focus-mode");
    $("focusModeBtn").classList.toggle("active", on);
    if (on) {
      closeMobileDrawers();
      showToast("已进入专注码字模式");
    }
  });

  $("themeToggleBtn").addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme") || "dark";
    const isDarkLike = cur === "dark" || cur === "oled";
    const next = isDarkLike ? "light" : "dark";
    applyTheme(next);
    showToast(`已切换：${THEME_NAMES[next] || next}`);
  });

  const setModelPopoverOpen = (open) => {
    const pop = $("modelPopover");
    const bd = $("modelPopoverBackdrop");
    if (!pop) return;
    pop.classList.toggle("hidden", !open);
    if (bd) bd.classList.toggle("hidden", !open);
    if (open) {
      renderModelPickerList();
      if (!state.allModels.length) loadAllModels(false);
      // 手机端不自动拉起软键盘遮挡列表；桌面端自动聚焦搜索框
      if (window.innerWidth > 768) {
        setTimeout(() => $("modelSearchInput")?.focus(), 30);
      }
    }
  };

  // 模型弹层（全量搜索 + 四槽位切换）
  $("modelPopoverBtn").addEventListener("click", (e) => {
    e.stopPropagation();
    const opening = $("modelPopover").classList.contains("hidden");
    setModelPopoverOpen(opening);
  });
  if ($("closeModelPopoverBtn")) {
    $("closeModelPopoverBtn").addEventListener("click", (e) => {
      e.stopPropagation();
      setModelPopoverOpen(false);
    });
  }
  if ($("modelPopoverBackdrop")) {
    $("modelPopoverBackdrop").addEventListener("click", () => setModelPopoverOpen(false));
  }
  $("modelSearchInput").addEventListener("focus", () => {
    if (window.innerWidth <= 768) {
      setTimeout(() => {
        $("modelSearchInput")?.closest(".model-search-box")?.scrollIntoView({ block: "start", behavior: "smooth" });
      }, 220);
    }
  });
  document.addEventListener("click", (e) => {
    if (!e.target.closest(".popover-anchor")) {
      setModelPopoverOpen(false);
    }
  });
  $("openApiFromPopBtn").addEventListener("click", () => {
    setModelPopoverOpen(false);
    $("apiConfigBtn").click();
  });

  $("writerModelSlot").addEventListener("click", () => setActiveModelTarget("writer"));
  $("toolModelSlot").addEventListener("click", () => setActiveModelTarget("tool"));
  if ($("surgeryModelSlot")) $("surgeryModelSlot").addEventListener("click", () => setActiveModelTarget("surgery"));
  if ($("bankModelSlot")) $("bankModelSlot").addEventListener("click", () => setActiveModelTarget("bank"));
  $("syncToolToWriterBtn").addEventListener("click", async () => {
    const w = $("writerModelSelect").value;
    if (!w) return;
    $("toolModelSelect").value = w;
    refreshModelPillLabel();
    renderModelPickerList();
    await apiJson("/api/config", { method: "POST", body: JSON.stringify({ tool_model: w }) });
    showToast(`细纲规划模型已同步为：${w}`);
  });
  $("refreshModelsBtn").addEventListener("click", () => loadAllModels(true));
  if ($("refreshBillingBtn")) $("refreshBillingBtn").addEventListener("click", () => loadBillingInfo(true, true));
  if ($("toggleSeedBannerBtn")) {
    $("toggleSeedBannerBtn").addEventListener("click", () => {
      state.seedBannerCollapsed = !state.seedBannerCollapsed;
      const banner = $("activeSeedBanner");
      if (banner) banner.classList.toggle("collapsed", state.seedBannerCollapsed);
      $("toggleSeedBannerBtn").textContent = state.seedBannerCollapsed ? "展开 ▼" : "收起 ▲";
    });
  }
  if ($("closeSeedBannerBtn")) {
    $("closeSeedBannerBtn").addEventListener("click", () => renderActiveSeedBanner({ visible: false }));
  }

  $("modelSearchInput").addEventListener("input", () => renderModelPickerList());
  $("modelSearchInput").addEventListener("keydown", (e) => {
    const opts = Array.from($("modelPickerList").querySelectorAll(".model-opt"));
    if (e.key === "ArrowDown" && opts.length) {
      e.preventDefault();
      state.modelKbdIdx = (state.modelKbdIdx + 1) % opts.length;
      opts.forEach((o, i) => o.classList.toggle("kbd-focus", i === state.modelKbdIdx));
      opts[state.modelKbdIdx].scrollIntoView({ block: "nearest" });
    } else if (e.key === "ArrowUp" && opts.length) {
      e.preventDefault();
      state.modelKbdIdx = (state.modelKbdIdx - 1 + opts.length) % opts.length;
      opts.forEach((o, i) => o.classList.toggle("kbd-focus", i === state.modelKbdIdx));
      opts[state.modelKbdIdx].scrollIntoView({ block: "nearest" });
    } else if (e.key === "Enter") {
      e.preventDefault();
      const chosen = state.modelKbdIdx >= 0 && opts[state.modelKbdIdx] ? opts[state.modelKbdIdx].dataset.modelId : opts[0]?.dataset.modelId || $("modelSearchInput").value.trim();
      if (chosen) selectModelForActiveTarget(chosen);
    }
  });

  $("modelFilterChips").querySelectorAll(".filter-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      state.modelFilter = chip.dataset.filter || "all";
      $("modelFilterChips").querySelectorAll(".filter-chip").forEach((c) => {
        c.classList.toggle("active", c === chip);
      });
      renderModelPickerList();
    });
  });

  const updateWriterReasoning = async (val) => {
    syncThinkingControls({ writerEffort: val });
    await apiJson("/api/config", { method: "POST", body: JSON.stringify({ writer_reasoning_effort: val }) });
    showToast(`写作思考：${REASONING_SHORT_TAGS[val] || "默认自动"}`);
  };
  const updateToolReasoning = async (val) => {
    syncThinkingControls({ toolEffort: val });
    await apiJson("/api/config", { method: "POST", body: JSON.stringify({ tool_reasoning_effort: val }) });
    showToast(`细纲思考：${REASONING_SHORT_TAGS[val] || "默认自动"}`);
  };
  const updateSurgeryReasoning = async (val) => {
    syncThinkingControls({ surgeryEffort: val });
    await apiJson("/api/config", { method: "POST", body: JSON.stringify({ surgery_reasoning_effort: val }) });
    showToast(`手术 / 诊断思考：${REASONING_SHORT_TAGS[val] || "默认自动"}`);
  };
  const updateBankReasoning = async (val) => {
    syncThinkingControls({ bankEffort: val });
    await apiJson("/api/config", { method: "POST", body: JSON.stringify({ bank_reasoning_effort: val }) });
    showToast(`词库思考：${REASONING_SHORT_TAGS[val] || "默认自动"}`);
  };
  const bindStreamToggle = (elId, key, label) => {
    const el = $(elId);
    if (!el) return;
    el.addEventListener("change", async () => {
      const enabled = Boolean(el.checked);
      try {
        await apiJson("/api/config", { method: "POST", body: JSON.stringify({ [key]: enabled }) });
        showToast(`${label}：${enabled ? "已开启流式" : "已切为非流式整包返回"}`);
      } catch (err) {
        el.checked = !enabled;
        showToast(`保存失败: ${err.message}`);
      }
    });
  };
  bindStreamToggle("writerStreamToggle", "writer_stream", "正文写作");
  bindStreamToggle("toolStreamToggle", "tool_stream", "细纲规划");
  bindStreamToggle("surgeryStreamToggle", "surgery_stream", "微创手术");
  bindStreamToggle("bankStreamToggle", "bank_stream", "长尾词库");

  const updateBudgetImmediate = async (val) => {
    const clean = Math.max(0, Math.min(parseInt(val, 10) || 0, 32768));
    syncThinkingControls({ budget: clean });
    await apiJson("/api/config", { method: "POST", body: JSON.stringify({ thinking_budget: clean }) });
    showToast(clean > 0 ? `思考预算上限：${clean} tokens` : "思考预算：自动不限");
  };

  $("writerReasoningSelect").addEventListener("change", (e) => updateWriterReasoning(e.target.value));
  $("planReasoningSelect").addEventListener("change", (e) => updateWriterReasoning(e.target.value));
  $("toolReasoningSelect").addEventListener("change", (e) => updateToolReasoning(e.target.value));
  if ($("surgeryReasoningSelect")) $("surgeryReasoningSelect").addEventListener("change", (e) => updateSurgeryReasoning(e.target.value));
  if ($("bankReasoningSelect")) $("bankReasoningSelect").addEventListener("change", (e) => updateBankReasoning(e.target.value));
  $("popThinkingBudget").addEventListener("change", (e) => updateBudgetImmediate(e.target.value));

  document.querySelectorAll(".budget-chip:not(.tail-chip)").forEach((btn) => {
    btn.addEventListener("click", () => {
      const val = parseInt(btn.dataset.budget, 10) || 0;
      const group = btn.closest(".budget-presets")?.dataset.budgetGroup;
      if (group === "pop") {
        updateBudgetImmediate(val);
      } else {
        $("cfgThinkingBudget").value = val;
        document.querySelectorAll('[data-budget-group="modal"] .budget-chip').forEach((c) => {
          c.classList.toggle("active", parseInt(c.dataset.budget, 10) === val);
        });
      }
    });
  });

  document.querySelectorAll(".tail-chip").forEach((btn) => {
    btn.addEventListener("click", () => syncTailChips(parseInt(btn.dataset.tail, 10) || 0));
  });

  // 上下文长尾词库 & 随机种子面板事件
  $("bankTabPlanBtn").addEventListener("click", () => {
    state.activeBankStage = "plan";
    saveBankPrefsLocal();
    renderKeywordBankPanel();
  });
  $("bankTabWriteBtn").addEventListener("click", () => {
    state.activeBankStage = "write";
    saveBankPrefsLocal();
    renderKeywordBankPanel();
  });
  $("bankStageEnabled").addEventListener("change", (e) => {
    state.banks[state.activeBankStage].enabled = e.target.checked;
    saveBankPrefsLocal();
    showToast(`${state.activeBankStage === "plan" ? "细纲" : "正文"}随机种子抽签：${e.target.checked ? "已开启" : "已关闭"}`);
  });
  $("bankFocusSelect").addEventListener("change", (e) => {
    state.banks[state.activeBankStage].focus_preset = e.target.value;
    saveBankPrefsLocal();
  });
  if ($("bankModeSelect")) {
    $("bankModeSelect").addEventListener("change", (e) => {
      state.banks[state.activeBankStage].mode = e.target.value;
      saveBankPrefsLocal();
      renderKeywordBankPanel();
    });
  }
  $("bankTargetCount").addEventListener("change", (e) => {
    state.banks[state.activeBankStage].target_count = Math.max(30, Math.min(parseInt(e.target.value, 10) || 120, 200));
    saveBankPrefsLocal();
  });
  $("bankSkipHead").addEventListener("change", (e) => {
    state.banks[state.activeBankStage].skip_head = Math.max(0, Math.min(parseInt(e.target.value, 10) || 0, 100));
    saveBankPrefsLocal();
  });
  $("bankDrawCount").addEventListener("change", (e) => {
    state.banks[state.activeBankStage].draw_count = Math.max(1, Math.min(parseInt(e.target.value, 10) || 3, 8));
    saveBankPrefsLocal();
  });
  $("bankCustomPromptInput").addEventListener("input", (e) => {
    state.banks[state.activeBankStage].custom_instruction = e.target.value;
    saveBankPrefsLocal();
  });
  const interSegSel = $("interSegSurgerySelect");
  if (interSegSel) {
    try {
      const savedMode = localStorage.getItem("nw_v1_inter_seg_surgery");
      if (savedMode && ["off", "fast", "deep"].includes(savedMode)) interSegSel.value = savedMode;
    } catch {}
    interSegSel.addEventListener("change", () => {
      try {
        localStorage.setItem("nw_v1_inter_seg_surgery", interSegSel.value);
      } catch {}
      const labels = { off: "关闭", fast: "极速洗稿", deep: "深度 Harness" };
      showToast(`段间自动手术：${labels[interSegSel.value] || interSegSel.value}`);
    });
  }

  $("bankSeedInput").addEventListener("change", () => rollKeywordDraw(false));
  $("rollSeedBtn").addEventListener("click", () => rollKeywordDraw(true));
  $("genBankBtn").addEventListener("click", generateCurrentKeywordBank);
  $("saveBankItemsBtn").addEventListener("click", saveEditedKeywordBank);

  $("lanBadgeBtn").addEventListener("click", async () => {
    const url = $("lanBadgeBtn").dataset.url;
    try {
      await navigator.clipboard.writeText(url);
      showToast(`已复制局域网地址：${url}`);
    } catch {
      showToast(`局域网地址：${url}`);
    }
  });

  $("newBlockBtn").addEventListener("click", () => openBlockModal(null));
  $("importBlocksBtn").addEventListener("click", () => $("importBlocksInput").click());
  $("importBlocksInput").addEventListener("change", async (e) => {
    await importLocalBlockFiles(Array.from(e.target.files || []));
    e.target.value = "";
  });

  // 支持直接拖拽本地 .txt / .md / .json 到左侧设定栏导入（忽略积木块内部拖拽排序）
  const blocksPanel = $("blocksPanel");
  blocksPanel.addEventListener("dragover", (e) => {
    if (!e.dataTransfer?.types?.includes("Files")) return;
    e.preventDefault();
    blocksPanel.style.outline = "1.5px dashed var(--accent)";
  });
  blocksPanel.addEventListener("dragleave", () => {
    blocksPanel.style.outline = "";
  });
  blocksPanel.addEventListener("drop", async (e) => {
    if (!e.dataTransfer?.types?.includes("Files")) return;
    e.preventDefault();
    blocksPanel.style.outline = "";
    await importLocalBlockFiles(Array.from(e.dataTransfer?.files || []));
  });
  $("blockEditContent").addEventListener("input", updateBlockModalLiveStats);
  $("saveBlockBtn").addEventListener("click", saveBlock);
  $("deleteBlockBtn").addEventListener("click", deleteCurrentBlock);

  $("apiConfigBtn").addEventListener("click", () => {
    $("cfgApiKey").value = "";
    $("connTestResult").textContent = "";
    updateAuthUI(state.config);
    updateTenantQuotaUI(state.config);
    $("apiModal").classList.remove("hidden");
  });

  if ($("passcodeHubBtn")) $("passcodeHubBtn").addEventListener("click", openPasscodeHubModal);
  if ($("openHubFromApiBtn")) {
    $("openHubFromApiBtn").addEventListener("click", () => {
      $("apiModal").classList.add("hidden");
      openPasscodeHubModal();
    });
  }

  if ($("apiSourceHostRadio")) $("apiSourceHostRadio").addEventListener("change", syncTenantApiSourceToggle);
  if ($("apiSourceOwnRadio")) $("apiSourceOwnRadio").addEventListener("change", syncTenantApiSourceToggle);

  if ($("adminSudoVerifyBtn")) $("adminSudoVerifyBtn").addEventListener("click", verifyAdminSecondPassword);
  if ($("adminSudoPwdInput")) {
    $("adminSudoPwdInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        verifyAdminSecondPassword();
      }
    });
  }
  if ($("adminSudoLockBtn")) $("adminSudoLockBtn").addEventListener("click", lockAdminSecondPassword);

  if ($("logoutBtn")) $("logoutBtn").addEventListener("click", logoutAndSwitchPasscode);
  if ($("hubRefreshPasscodesBtn")) $("hubRefreshPasscodesBtn").addEventListener("click", loadPasscodes);
  if ($("hubCreatePasscodeBtn")) $("hubCreatePasscodeBtn").addEventListener("click", createPasscode);
  if ($("hubNewQuotaUsd")) {
    $("hubNewQuotaUsd").addEventListener("input", (e) => {
      const val = parseFloat(e.target.value);
      document.querySelectorAll(".hub-quota-chip").forEach((chip) => {
        const cv = parseFloat(chip.dataset.quota || "0");
        chip.classList.toggle("active", Number.isFinite(val) && Math.abs(cv - val) < 1e-6);
      });
    });
  }
  document.querySelectorAll(".hub-quota-chip").forEach((chip) => {
    chip.addEventListener("click", () => syncHubQuotaChips(parseFloat(chip.dataset.quota || "0")));
  });
  if ($("hubDismissShareBtn")) {
    $("hubDismissShareBtn").addEventListener("click", () => $("hubShareCard").classList.add("hidden"));
  }
  if ($("hubCopyCodeBtn")) {
    $("hubCopyCodeBtn").addEventListener("click", async () => {
      const code = $("hubShareCode")?.textContent || "";
      if (!code) return;
      try {
        await navigator.clipboard.writeText(code);
        showToast("已复制新子号口令");
      } catch {
        showToast(`口令：${code}`);
      }
    });
  }
  if ($("hubCopyGuideBtn")) {
    $("hubCopyGuideBtn").addEventListener("click", async () => {
      const info = state.lastShareInfo;
      const url = info?.origin || window.location.origin;
      const code = info?.passcode || $("hubShareCode")?.textContent || "";
      const label = info?.label || $("hubShareLabel")?.textContent || "朋友";
      const quotaUsd = Number(info?.quotaUsd ?? 0);
      const quotaLine =
        quotaUsd > 0
          ? `已为你赠送 $${quotaUsd.toFixed(2)} 创作额度，登录后可直接使用（也可在右上角设置中切换成你自己的 API Key）。`
          : `当前空间未预置额度，登录后请点右上角「设置」填入你自己的 Base URL 和 API Key 即可开始创作。`;
      const guideText = `给你开通了 NovelWriter 独立写作空间（${label}）\n访问网址：${url}\n专属口令：${code}\n说明：${quotaLine}\n你的章节和设定完全独立隔离，放心使用。`;
      try {
        await navigator.clipboard.writeText(guideText);
        showToast("已复制完整分享引导");
      } catch {
        showToast("复制失败，请手动选中复制");
      }
    });
  }

  $("testConnBtn").addEventListener("click", async () => {
    const resEl = $("connTestResult");
    resEl.textContent = "测试中...";
    try {
      const data = await apiJson("/api/test-connection", {
        method: "POST",
        body: JSON.stringify({
          base_url: $("cfgBaseUrl").value.trim() || null,
          api_key: $("cfgApiKey").value.trim() || null,
        }),
      });
      resEl.innerHTML = `<span style="color:var(--success)">连通成功 (${data.elapsed_ms}ms · ${data.model_count} 个模型)</span>`;
    } catch (err) {
      resEl.innerHTML = `<span style="color:var(--danger)">${escapeHtml(err.message)}</span>`;
    }
  });

  $("saveApiBtn").addEventListener("click", async () => {
    try {
      const rawTail = parseInt($("cfgTailChars").value, 10);
      const payload = {
        tail_context_chars: Number.isNaN(rawTail) ? 0 : Math.max(0, Math.min(rawTail, 30000)),
        writer_reasoning_effort: $("cfgWriterReasoning").value || "auto",
        tool_reasoning_effort: $("cfgToolReasoning").value || "auto",
        surgery_reasoning_effort: $("cfgSurgeryReasoning")?.value || "auto",
        bank_reasoning_effort: $("cfgBankReasoning")?.value || "low",
        thinking_budget: Math.max(0, Math.min(parseInt($("cfgThinkingBudget").value, 10) || 0, 32768)),
      };
      const baseUrlVal = $("cfgBaseUrl").value.trim();
      const apiKeyVal = $("cfgApiKey").value.trim();
      if (state.config?.quota) {
        const hasHostQuota = Boolean(
          state.config.quota.has_host_quota ?? Number(state.config.quota.quota_usd ?? 0) > 0
        );
        const useOwnApi = !hasHostQuota || Boolean($("apiSourceOwnRadio")?.checked);
        payload.use_own_api = useOwnApi;
        if (useOwnApi) {
          payload.base_url = baseUrlVal || null;
          payload.api_key = apiKeyVal || null;
        }
      } else {
        payload.base_url = baseUrlVal || null;
        payload.api_key = apiKeyVal || null;
      }
      await apiJson("/api/config", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      await loadConfig();
      loadAllModels(true);
      loadBillingInfo(false, true);
      $("apiModal").classList.add("hidden");
      showToast("API、额度来源与思考参数已保存");
    } catch (err) {
      showToast(err.message);
    }
  });

  $("chaptersBtn").addEventListener("click", () => setLeftRailTab("history", { expand: true }));
  $("chapterSearchInput").addEventListener("input", (e) => renderChaptersList(e.target.value));

  $("fillDemoBtn").addEventListener("click", () => {
    $("promptInput").value =
      "深夜暴雨，苏晚带着一只指针逆着走、表盘裂了的铜怀表闯进林澈快打烊的古董钟表店，要求他在凌晨三点前修好，否则整条老街会陷入一小时死循环。林澈嫌麻烦冷嘲热讽赶人，却在指腹触碰怀表裂纹瞬间看见三分钟后橱窗玻璃炸碎的预知画面，被迫接单，两人在修表过程中听见门外卷帘门传来慢节奏刮擦声。";
    $("segmentCountInput").value = 2;
    $("targetWordsInput").value = 2400;
    saveAutoDraft();
    showToast("已填入示例剧情");
  });

  $("planBtn").addEventListener("click", generatePlan);
  $("writeFromPlanBtn").addEventListener("click", () => startStreamingWrite(null));
  $("writeBtn").addEventListener("click", () => startStreamingWrite(null));
  $("stopBtn").addEventListener("click", cancelActiveWriteJob);
  if ($("resumeWriteFromSegBtn")) {
    $("resumeWriteFromSegBtn").addEventListener("click", () => {
      const segIdx = state.resumeSegmentIndex || 1;
      startStreamingWrite(null, { startFromSegment: segIdx });
    });
  }
  if ($("closeWriteResumeBannerBtn")) {
    $("closeWriteResumeBannerBtn").addEventListener("click", hideWriteResumeBanner);
  }
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
      if (state.activeWriteJobId) {
        attachToWriteJob(state.activeWriteJobId);
      } else {
        checkAndReattachActiveWriteJob({ silent: false });
      }
      if (state.activeSurgeryJobId) {
        attachToSurgeryJob(state.activeSurgeryJobId);
      } else {
        checkAndReattachActiveSurgeryJob({ silent: false });
      }
    }
  });

  $("addSegmentBtn").addEventListener("click", () => {
    if (!state.plan) {
      state.plan = {
        chapter_title: $("chapterTitleInput").value.trim() || "未命名章节",
        total_target_words: parseInt($("targetWordsInput").value, 10) || 2600,
        segments: [],
      };
    }
    const nextIdx = state.plan.segments.length + 1;
    state.plan.segments.push({
      index: nextIdx,
      title: `场景 ${nextIdx}`,
      plot: "",
      characters: [],
      target_words: 1200,
      key_details: [],
    });
    renderOutline();
    saveAutoDraft();
  });

  let draftSaveTimer = null;
  $("proseEditor").addEventListener("input", () => {
    autoResizeEditor();
    updateProseStats();
    clearTimeout(draftSaveTimer);
    draftSaveTimer = setTimeout(saveAutoDraft, 600);
  });

  $("chapterTitleInput").addEventListener("input", () => {
    if (state.plan) state.plan.chapter_title = $("chapterTitleInput").value;
    if (state.mode === "book") renderBookReader();
    clearTimeout(draftSaveTimer);
    draftSaveTimer = setTimeout(saveAutoDraft, 600);
  });

  $("modeEditBtn").addEventListener("click", () => switchMode("edit"));
  $("modeReadBtn").addEventListener("click", () => switchMode("read"));
  if ($("modeBookBtn")) $("modeBookBtn").addEventListener("click", () => switchMode("book"));

  // 字号调节（次级栏 & 浮动 HUD 共用）
  const stepFont = (delta) => applyReaderFontSize(state.readerFontSize + delta, true);
  if ($("bookFontDecBtn")) $("bookFontDecBtn").addEventListener("click", () => stepFont(-1));
  if ($("bookFontIncBtn")) $("bookFontIncBtn").addEventListener("click", () => stepFont(1));
  if ($("hudFontDecBtn")) $("hudFontDecBtn").addEventListener("click", () => stepFont(-1));
  if ($("hudFontIncBtn")) $("hudFontIncBtn").addEventListener("click", () => stepFont(1));

  // 手机端单行次级栏折叠工具菜单 & 沉浸全屏切换
  if ($("mobileToolsBtn")) {
    $("mobileToolsBtn").addEventListener("click", (e) => {
      e.stopPropagation();
      const menu = $("mobileToolsMenu");
      const opening = menu.classList.contains("hidden");
      syncUndoRedoButtons();
      menu.classList.toggle("hidden", !opening);
      $("mobileToolsBtn").setAttribute("aria-expanded", opening ? "true" : "false");
    });
  }
  document.addEventListener("click", (e) => {
    if (!e.target.closest("#mobileToolsAnchor")) closeMobileToolsMenu();
  });
  if ($("mToolUndoBtn")) $("mToolUndoBtn").addEventListener("click", () => { closeMobileToolsMenu(); performUndo(); });
  if ($("mToolRedoBtn")) $("mToolRedoBtn").addEventListener("click", () => { closeMobileToolsMenu(); performRedo(); });
  if ($("mToolCopyBtn")) $("mToolCopyBtn").addEventListener("click", () => { closeMobileToolsMenu(); $("copyBtn").click(); });
  if ($("mToolSaveBtn")) $("mToolSaveBtn").addEventListener("click", () => { closeMobileToolsMenu(); saveChapter(); });
  if ($("mToolExportBtn")) $("mToolExportBtn").addEventListener("click", () => { closeMobileToolsMenu(); exportTxtLocal(); });

  if ($("toggleChromeBtn")) {
    $("toggleChromeBtn").addEventListener("click", () => {
      const nextHidden = !state.chromeHidden;
      setChromeHidden(nextHidden, { persist: true });
      if (nextHidden) showToast("已收起顶栏 · 轻点右上角「展开栏」或正文菜单恢复");
    });
  }
  if ($("chromeRestorePill")) {
    $("chromeRestorePill").addEventListener("click", (e) => {
      e.stopPropagation();
      if (state.mode === "book") {
        setReaderHudVisible(true);
      } else {
        setChromeHidden(false, { persist: true });
      }
    });
  }
  if ($("hudShowChromeBtn")) {
    $("hudShowChromeBtn").addEventListener("click", () => {
      setChromeHidden(false, { persist: true });
    });
  }
  document.querySelectorAll(".hud-mode-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchMode(btn.dataset.hudMode, { fromHud: true }));
  });
  if ($("hudHistoryBtn")) {
    $("hudHistoryBtn").addEventListener("click", () => {
      setReaderHudVisible(false);
      setChromeHidden(false, { persist: true });
      setLeftRailTab("history", { expand: true });
    });
  }
  const togglePaging = () => {
    applyReaderPaging(state.readerPaging === "paged" ? "scroll" : "paged", { persist: true, notify: true });
  };
  if ($("bookPagingToggleBtn")) $("bookPagingToggleBtn").addEventListener("click", togglePaging);
  if ($("hudPagingToggleBtn")) $("hudPagingToggleBtn").addEventListener("click", togglePaging);

  if ($("hudBrightnessRange")) {
    $("hudBrightnessRange").addEventListener("input", (e) => applyReaderBrightness(e.target.value, true));
  }
  document.querySelectorAll(".hud-lh-btn").forEach((btn) => {
    btn.addEventListener("click", () => applyReaderLineHeight(parseFloat(btn.dataset.lh), true));
  });
  document.querySelectorAll(".hud-ff-btn").forEach((btn) => {
    btn.addEventListener("click", () => applyReaderFontFamily(btn.dataset.ff, true));
  });
  document.querySelectorAll(".hud-theme-swatch").forEach((btn) => {
    btn.addEventListener("click", () => {
      const t = btn.dataset.themePick;
      applyTheme(t);
      showToast(`已切换主题：${THEME_NAMES[t] || t}`, 1400);
    });
  });

  // 阅读模式：彻底禁止误触选择、右键菜单、复制、剪切、拖拽 + 横向滑动/三区点击翻页
  const bookReader = $("proseBookReader");
  let bookSwipeJustEnded = false;
  if (bookReader) {
    ["contextmenu", "copy", "cut", "selectstart", "dragstart"].forEach((evName) => {
      bookReader.addEventListener(evName, (e) => e.preventDefault());
    });

    let touchStartX = 0;
    let touchStartY = 0;
    let touchStartTime = 0;
    let isHorizDragging = false;
    let lastDx = 0;

    bookReader.addEventListener(
      "touchstart",
      (e) => {
        if (state.mode !== "book" || state.readerPaging !== "paged" || e.touches.length !== 1) return;
        touchStartX = e.touches[0].clientX;
        touchStartY = e.touches[0].clientY;
        touchStartTime = performance.now();
        isHorizDragging = false;
        lastDx = 0;
      },
      { passive: true }
    );

    bookReader.addEventListener(
      "touchmove",
      (e) => {
        if (state.mode !== "book" || state.readerPaging !== "paged" || e.touches.length !== 1) return;
        const dx = e.touches[0].clientX - touchStartX;
        const dy = e.touches[0].clientY - touchStartY;
        if (!isHorizDragging && Math.abs(dx) > 10 && Math.abs(dx) > Math.abs(dy) * 1.15) {
          isHorizDragging = true;
          if (state.hudVisible) setReaderHudVisible(false);
        }
        if (isHorizDragging) {
          e.preventDefault();
          lastDx = dx;
          const track = bookReader.querySelector(".book-page-track");
          if (track && state.bookPageStride > 0) {
            track.classList.remove("animated");
            let offset = dx;
            // 首尾页边缘柔和阻尼
            if ((state.bookPageIndex === 0 && dx > 0) || (state.bookPageIndex >= state.bookTotalPages - 1 && dx < 0)) {
              offset = dx * 0.25;
            }
            track.style.transform = `translate3d(${-state.bookPageIndex * state.bookPageStride + offset}px, 0, 0)`;
          }
        }
      },
      { passive: false }
    );

    bookReader.addEventListener("touchend", () => {
      if (!isHorizDragging) return;
      isHorizDragging = false;
      bookSwipeJustEnded = true;
      setTimeout(() => {
        bookSwipeJustEnded = false;
      }, 280);
      const dt = performance.now() - touchStartTime;
      const threshold = dt < 240 ? 22 : 44;
      if (lastDx <= -threshold && state.bookPageIndex < state.bookTotalPages - 1) {
        goToBookPage(state.bookPageIndex + 1, { animate: true });
      } else if (lastDx >= threshold && state.bookPageIndex > 0) {
        goToBookPage(state.bookPageIndex - 1, { animate: true });
      } else {
        goToBookPage(state.bookPageIndex, { animate: true, save: false });
      }
    });

    bookReader.addEventListener("click", (e) => {
      if (state.mode !== "book" || bookSwipeJustEnded) return;
      if (e.target.closest("#readerFloatingHud")) return;
      if (state.hudVisible) {
        setReaderHudVisible(false);
        return;
      }
      if (state.readerPaging === "paged") {
        const rect = bookReader.getBoundingClientRect();
        const relX = (e.clientX - rect.left) / Math.max(1, rect.width);
        if (relX < 0.3) {
          prevBookPage();
        } else if (relX > 0.7) {
          nextBookPage();
        } else {
          setReaderHudVisible(true);
        }
      } else {
        setReaderHudVisible(true);
      }
    });
  }

  // 窗口尺寸或旋转变化时，横向分页自动按当前进度重排
  let _bookResizeTimer = null;
  window.addEventListener("resize", () => {
    if (state.mode === "book" && state.readerPaging === "paged") {
      clearTimeout(_bookResizeTimer);
      _bookResizeTimer = setTimeout(() => layoutBookPages({ preserveRatio: true }), 140);
    }
  });

  // 沉浸态点击空白视口（阅读模式下）也可收起 HUD
  if ($("paperViewport")) {
    $("paperViewport").addEventListener("click", (e) => {
      if (state.mode !== "book" || !state.hudVisible) return;
      if (e.target.closest("#readerFloatingHud") || e.target.closest("#proseBookReader")) return;
      setReaderHudVisible(false);
    });
  }

  $("proseReader").addEventListener("mouseup", handleReaderSelection);
  $("selectionAnnBtn").addEventListener("click", () => {
    if (state.pendingAnnPara !== null) openAnnModal(state.pendingAnnPara, state.pendingAnnQuote);
  });

  $("undoBtn").addEventListener("click", performUndo);
  $("redoBtn").addEventListener("click", performRedo);
  $("rollbackSurgeryBtn").addEventListener("click", rollbackLastSurgery);

  $("copyBtn").addEventListener("click", async () => {
    const text = $("proseEditor").value;
    if (!text.trim()) return showToast("正文为空");
    await navigator.clipboard.writeText(text);
    showToast("已复制纯正文");
  });

  $("saveChapterBtn").addEventListener("click", saveChapter);
  $("exportTxtBtn").addEventListener("click", exportTxtLocal);
  $("lintBtn").addEventListener("click", () => runLint(false));
  $("surgeryBtn").addEventListener("click", runSurgery);
  if ($("surgeryFollowupBtn")) $("surgeryFollowupBtn").addEventListener("click", sendSurgeryFollowup);
  if ($("surgeryFollowupInput")) {
    $("surgeryFollowupInput").addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
        e.preventDefault();
        sendSurgeryFollowup();
      }
    });
  }
  $("diagnoseBtn").addEventListener("click", runDiagnose);
  if ($("panelDiagnoseBtn")) $("panelDiagnoseBtn").addEventListener("click", runDiagnose);

  $("confirmAnnBtn").addEventListener("click", () => {
    const comment = $("annCommentInput").value.trim();
    if (!comment) return showToast("请输入修改指令");
    state.annotations.push({
      para_index: state.pendingAnnPara,
      comment,
      selected_quote: state.pendingAnnQuote || "",
    });
    $("annModal").classList.add("hidden");
    renderAnnotationsList();
    if (state.mode === "read") renderReader();
    openRightRailIfMobile();
    activateTab("lint");
    showToast(`已为第 ${state.pendingAnnPara + 1} 段添加批注`);
  });

  $("clearAnnBtn").addEventListener("click", () => {
    state.annotations = [];
    renderAnnotationsList();
    if (state.mode === "read") renderReader();
  });

  document.querySelectorAll(".ins-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      activateTab(btn.dataset.tab);
      if (btn.dataset.tab === "diagnose" && !state.billing) loadBillingInfo(false);
    });
  });

  document.querySelectorAll("[data-close]").forEach((btn) => {
    btn.addEventListener("click", () => $(btn.dataset.close).classList.add("hidden"));
  });

  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
      e.preventDefault();
      saveChapter();
    } else if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === "l") {
      e.preventDefault();
      runLint(false);
    } else if (e.key === "Escape") {
      $("selectionAnnBtn").classList.add("hidden");
      $("modelPopover").classList.add("hidden");
      $("modelPopoverBackdrop")?.classList.add("hidden");
      closeMobileToolsMenu();
      setReaderHudVisible(false);
      closeMobileDrawers();
      document.querySelectorAll(".modal").forEach((m) => m.classList.add("hidden"));
    } else if (state.mode === "book" && state.activeView === "write") {
      const tag = (document.activeElement?.tagName || "").toLowerCase();
      if (tag === "input" || tag === "textarea" || tag === "select") return;
      if (
        e.key === "AudioVolumeDown" ||
        e.key === "VolumeDown" ||
        e.key === "ArrowRight" ||
        e.key === "PageDown" ||
        e.key === " "
      ) {
        e.preventDefault();
        if (state.hudVisible) setReaderHudVisible(false);
        nextBookPage();
      } else if (
        e.key === "AudioVolumeUp" ||
        e.key === "VolumeUp" ||
        e.key === "ArrowLeft" ||
        e.key === "PageUp"
      ) {
        e.preventDefault();
        if (state.hudVisible) setReaderHudVisible(false);
        prevBookPage();
      }
    }
  });
}

async function bootstrap() {
  applyTheme(localStorage.getItem(THEME_STORAGE_KEY) || "dark");
  restoreLeftRailState();
  restoreRightRailState();
  restoreBankPrefsLocal();
  restoreReaderPrefs();
  applyLeftRailUI();
  applyRightRailUI();
  syncDrawerBackdrop();
  bindEvents();

  // 先按上次缓存租户快速渲染本地暂存，避免首屏白屏；随后与 /api/bootstrap 的 auth.tenant_id 核对
  const cachedTenant = localStorage.getItem(LAST_TENANT_STORAGE_KEY) || "default";
  let hasRestoredDraft = restoreAutoDraftIfPresent(cachedTenant);
  switchMode(state.mode, { fromRestore: true });
  setChromeHidden(state.chromeHidden, { persist: false });
  autoResizeEditor();

  try {
    // 1 次聚合请求替代 4 次并发请求（带 GZip 压缩），大幅缩短手机端首屏加载
    const bundle = await apiJson("/api/bootstrap");
    if (bundle.config) applyConfigData(bundle.config);
    if (bundle.blocks_data) applyBlocksData(bundle.blocks_data);
    if (bundle.keyword_banks) applyKeywordBanksData(bundle.keyword_banks);
    state.chaptersCache = bundle.chapters || [];
    syncHistoryBadges(state.chaptersCache.length);
    renderSidebarChapters($("sidebarChapterSearch")?.value || "");

    const actualTenant = bundle.config?.auth?.tenant_id || "default";
    localStorage.setItem(LAST_TENANT_STORAGE_KEY, actualTenant);

    // 若同一浏览器切换了口令空间，彻底重置首帧渲染并切换到新空间的本地草稿，严防串空间
    if (actualTenant !== cachedTenant) {
      resetEditorWorkspaceState();
      hasRestoredDraft = restoreAutoDraftIfPresent(actualTenant);
    }

    if (hasRestoredDraft) {
      const alreadyArchived =
        state.currentChapterId && state.chaptersCache.some((ch) => ch.chapter_id === state.currentChapterId);
      if (!alreadyArchived) {
        autoArchiveCurrentChapter();
      }
    } else if (state.chaptersCache.length > 0) {
      // 新设备首次打开无本地暂存时，自动载入最近一篇历史章节（不上传全文做静态体检，秒开）
      await loadChapterById(state.chaptersCache[0].chapter_id, { runLintAfter: false, silentToast: true });
    }

    // 刷新后确保当前持久化模式（含阅读模式）与标题/正文同步渲染
    switchMode(state.mode, { fromRestore: true });
    setChromeHidden(state.chromeHidden, { persist: false });

    // 检查是否有正在电脑后台运行的写作/手术任务，自动无感接管（手机锁屏/切微信回来继续看进度）
    await checkAndReattachActiveWriteJob({ silent: false });
    await checkAndReattachActiveSurgeryJob({ silent: false });

    // 余额与模型列表按需懒加载：若用户当前已停留在诊断页再延迟拉余额，不阻塞首屏
    if (state.rightRailTab === "diagnose" && !state.rightRailCollapsed) {
      setTimeout(() => loadBillingInfo(false), 600);
    }
  } catch (err) {
    showToast(`初始化失败: ${err.message}`, 4000);
  }
}

bootstrap();
