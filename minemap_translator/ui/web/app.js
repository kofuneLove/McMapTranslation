(() => {
  "use strict";

  async function apiCall(method, kwargs = {}) {
    try {
      const resp = await fetch(`/api/${method}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(kwargs),
      });
      return await resp.json();
    } catch (err) {
      return { ok: false, error: String(err || "请求失败") };
    }
  }

  const $ = (id) => document.getElementById(id);

  const state = {
    config: null,
    languages: [],
    presets: {},
    categoryLabels: {},
    backgrounds: [],
    currentBg: "",
    world: null,
    hasScan: false,
    lastScanSummary: null,
    localSaves: [],
    builtinGlossaryCount: 41,
    uiLang: "zh-CN",
    filterCat: "all",
    search: "",
    page: 1,
    pollTimer: null,
    pollGen: 0,
    listReqId: 0,
    searchTimer: null,
    lastOutputDir: "",
    route: "home",
  };

  function showToast(msg) {
    const el = $("toastBox");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.add("hidden"), 2600);
  }

  function escapeHtml(s) {
    return String(s)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function applyBackground(url, instant = false) {
    const img = $("bgArtwork");
    if (!url || !img) return Promise.resolve();
    state.currentBg = url;
    try { localStorage.setItem("minemap-last-bg", url); } catch {}
    if (instant) img.classList.add("no-fade");
    img.classList.remove("is-ready");
    img.src = url;

    const finish = () => {
      img.classList.add("is-ready");
      if (instant) {
        void img.offsetWidth;
        img.classList.remove("no-fade");
      }
    };

    if (img.complete && img.naturalWidth > 0) {
      finish();
      return Promise.resolve();
    }

    const decodePromise = (async () => {
      try {
        if (typeof img.decode === "function") await img.decode();
        else await new Promise((res) => { img.onload = res; img.onerror = res; });
      } catch {
        // reveal window after bg image decodes
      }
      finish();
    })();

    if (!instant) return decodePromise;
    return Promise.race([
      decodePromise,
      new Promise((res) => setTimeout(() => { finish(); res(); }, 280)),
    ]);
  }

  function pickInitialBackground(list, instant = false) {
    if (!list || !list.length) return Promise.resolve();
    let pool = list;
    try {
      const last = localStorage.getItem("minemap-last-bg");
      if (last && list.length > 1) {
        const filtered = list.filter((u) => u !== last);
        if (filtered.length) pool = filtered;
      }
    } catch {}
    const chosen = pool[Math.floor(Math.random() * pool.length)];
    $("switchBgBtn").classList.toggle("hidden", list.length < 2);
    return applyBackground(chosen, instant);
  }

  function cycleBackground() {
    if (state.backgrounds.length < 2) return;
    const idx = state.backgrounds.indexOf(state.currentBg);
    const next = state.backgrounds[(idx + 1) % state.backgrounds.length];
    applyBackground(next, false);
  }

  const ROUTES = ["home", "results", "glossary", "settings"];

  function setRoute(route, animate = true) {
    if (!ROUTES.includes(route)) return;
    if (animate && route === state.route) return;
    state.route = route;

    const tabs = $("navTabs");
    const track = $("viewTrack");
    if (!animate) {
      tabs.classList.add("no-anim");
      track.classList.add("no-anim");
    }
    tabs.dataset.active = route;
    track.dataset.active = route;
    if (!animate) {
      void track.offsetWidth;
      tabs.classList.remove("no-anim");
      track.classList.remove("no-anim");
    }

    document.querySelectorAll(".nav-link[data-route]").forEach((btn) => {
      if (btn.dataset.route === route) btn.setAttribute("aria-current", "page");
      else btn.removeAttribute("aria-current");
    });
    for (const r of ROUTES) {
      const sec = $(`view-${r}`);
      if (!sec) continue;
      const active = r === route;
      sec.setAttribute("aria-hidden", String(!active));
      sec.inert = !active;
    }
  }

  function applyTheme(theme) {
    const t = theme === "light" ? "light" : "dark";
    document.documentElement.dataset.theme = t;
    if (state.config && state.config.ui) state.config.ui.theme = t;
  }

  function t(key, vars = {}) {
    const table = (window.I18N && window.I18N[state.uiLang]) || (window.I18N && window.I18N["zh-CN"]) || {};
    let str = table[key] ?? (window.I18N && window.I18N["zh-CN"] && window.I18N["zh-CN"][key]) ?? key;
    for (const [k, v] of Object.entries(vars)) {
      str = str.replaceAll(`{${k}}`, String(v));
    }
    return str;
  }

  function catLabel(cat) {
    const key = `cat_${cat}`;
    const localized = t(key);
    if (localized !== key) return localized;
    return (state.categoryLabels[cat] || cat).split("/")[0];
  }

  function applyUiLanguage(lang) {
    const valid = lang === "zh-TW" || lang === "en" ? lang : "zh-CN";
    state.uiLang = valid;
    document.documentElement.lang = valid;
    if (state.config && state.config.ui) state.config.ui.language = valid;
    if ($("uiLangSelect")) $("uiLangSelect").value = valid;

    document.querySelectorAll("[data-i18n]").forEach((el) => {
      el.textContent = t(el.dataset.i18n);
    });
    document.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
      el.placeholder = t(el.dataset.i18nPlaceholder);
    });
    document.querySelectorAll("[data-i18n-title]").forEach((el) => {
      el.title = t(el.dataset.i18nTitle);
    });

    if ($("toggleKeyBtn") && $("llmKeyInput")) {
      $("toggleKeyBtn").textContent = $("llmKeyInput").type === "password" ? t("btn_show") : t("btn_hide");
    }
    if ($("builtinGlossaryNote")) {
      $("builtinGlossaryNote").textContent = t("glossary_builtin", { n: state.builtinGlossaryCount });
    }
    if (state.hasScan && state.lastScanSummary) {
      if ($("resultsSummary")) {
        $("resultsSummary").textContent = t("results_summary", {
          u: state.lastScanSummary.unique_units,
          o: state.lastScanSummary.total_occurrences,
        });
      }
      renderCategoryChips(state.lastScanSummary.category_counts, state.lastScanSummary.unique_units);
      refreshUnitsList();
    } else if ($("resultsSummary")) {
      $("resultsSummary").textContent = t("results_not_scanned");
    }
    renderGlossary();
    if (state.localSaves.length) renderLocalSaves(state.localSaves);
  }

  function applyBorderRadius(val) {
    const r = Math.max(0, Math.min(20, Math.round(Number(val ?? 12))));
    document.documentElement.style.setProperty("--r", `${r}px`);
    if ($("radiusSlider")) $("radiusSlider").value = String(r);
    if ($("radiusValue")) $("radiusValue").textContent = `${r} px`;
    if (state.config && state.config.ui) state.config.ui.border_radius = r;
  }

  function updateEngineUI() {
    const engine = (state.config?.engine || "google") === "llm" ? "llm" : "google";
    const isGoogle = engine === "google";
    const seg = $("engineSegment");
    if (seg) seg.dataset.active = engine;
    document.querySelectorAll("#engineSegment .seg-item").forEach((b) => {
      b.classList.toggle("active", b.dataset.engine === engine);
    });
    $("googlePanel").classList.toggle("hidden", !isGoogle);
    $("llmPanel").classList.toggle("hidden", isGoogle);
    const label = isGoogle ? "Google" : (state.config?.llm?.model || "LLM");
    $("engineChipLabel").textContent = label.length > 16 ? label.slice(0, 14) + "…" : label;
  }

  function collectSettings() {
    const activeSeg = document.querySelector("#engineSegment .seg-item.active");
    return {
      engine: activeSeg ? activeSeg.dataset.engine : "google",
      source_lang: $("sourceLangSelect").value,
      target_lang: $("targetLangSelect").value,
      custom_prompt: $("customPromptInput").value.trim(),
      google: {
        proxy: $("googleProxyInput").value.trim(),
        concurrency: Number($("googleConcInput").value || 8),
        api_key: $("googleKeyInput").value.trim(),
      },
      llm: {
        preset: $("llmPresetSelect").value,
        base_url: $("llmUrlInput").value.trim(),
        api_key: $("llmKeyInput").value.trim(),
        model: $("llmModelInput").value.trim(),
        concurrency: Number($("llmConcInput").value || 4),
        batch_size: Number($("llmBatchInput").value || 30),
        proxy: $("llmProxyInput").value.trim(),
      },
      export: {
        auto_export_beside_source: $("autoExportBesideCheck").checked,
      },
      ui: {
        language: $("uiLangSelect") ? $("uiLangSelect").value : state.uiLang,
        border_radius: Math.max(0, Math.min(20, Math.round(Number($("radiusSlider").value || 12)))),
      },
    };
  }

  let saveTimer = null;
  function scheduleAutoSave() {
    clearTimeout(saveTimer);
    saveTimer = setTimeout(async () => {
      const patch = collectSettings();
      const res = await apiCall("save_settings", { new_config: patch });
      if (res.ok) {
        state.config = res.config;
        updateEngineUI();
      }
    }, 180);
  }

  function renderGlossary() {
    const wrap = $("customGlossaryWrap");
    wrap.innerHTML = "";
    const entries = Object.entries(state.config?.glossary || {});
    if (!entries.length) {
      wrap.innerHTML = `<span class="mono-note">${escapeHtml(t("glossary_empty"))}</span>`;
      return;
    }
    for (const [src, dst] of entries) {
      const pill = document.createElement("span");
      pill.className = "gloss-pill";
      pill.innerHTML = `<span>${escapeHtml(src)} → ${escapeHtml(dst)}</span>`;
      const del = document.createElement("button");
      del.className = "gloss-del";
      del.type = "button";
      del.textContent = "×";
      del.onclick = async () => {
        delete state.config.glossary[src];
        await apiCall("save_settings", { new_config: { glossary: state.config.glossary } });
        renderGlossary();
      };
      pill.appendChild(del);
      wrap.appendChild(pill);
    }
  }

  function renderLocalSaves(saves) {
    state.localSaves = Array.isArray(saves) ? saves : [];
    const wrap = $("savesListWrap");
    wrap.innerHTML = "";
    if (!state.localSaves.length) {
      wrap.innerHTML = `<div class="empty-state">${escapeHtml(t("saves_empty"))}</div>`;
      return;
    }
    const cap = document.createElement("div");
    cap.className = "list-caption";
    cap.textContent = t("saves_caption");
    wrap.appendChild(cap);

    for (const item of state.localSaves) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "glass-card save-card";
      const iconHtml = item.has_icon
        ? `<img class="save-icon-img" src="/world-icon?path=${encodeURIComponent(item.path)}" alt="" />`
        : `<span class="save-icon-fallback">MC</span>`;
      btn.innerHTML = `
        <div class="save-left">
          <div class="save-icon-frame">${iconHtml}</div>
          <div class="save-meta">
            <div class="save-title-row">
              <span class="save-name">${escapeHtml(item.name)}</span>
              <span class="save-ver">${escapeHtml(item.version)}</span>
            </div>
            <div class="save-path">${escapeHtml(item.path)}</div>
          </div>
        </div>
        <span class="save-arrow" aria-hidden="true">↗</span>
      `;
      btn.onclick = () => selectWorldPath(item.path);
      wrap.appendChild(btn);
    }
  }

  function showStatus(text, { isError = false, progress = null, running = false, outputDir = "" } = {}) {
    const banner = $("statusBanner");
    const st = $("statusText");
    banner.classList.remove("hidden");
    st.textContent = text;
    st.classList.toggle("is-error", isError);
    $("cancelBtn").classList.toggle("hidden", !running);
    $("openOutputBtn").classList.toggle("hidden", !outputDir);
    if (outputDir) state.lastOutputDir = outputDir;

    const track = $("progressTrack");
    if (progress === null) {
      track.classList.add("hidden");
    } else {
      track.classList.remove("hidden");
      $("progressFill").style.width = `${Math.max(2, Math.min(100, Math.round(progress * 100)))}%`;
    }
  }

  async function selectWorldPath(pathStr, autoScan = false) {
    if (!pathStr) return;
    const tgt = $("targetLangSelect").value;
    const res = await apiCall("inspect_world", { world_path: pathStr, target_lang: tgt });
    if (!res.ok) {
      showStatus(res.error || "无法读取该存档", { isError: true });
      return;
    }
    state.world = res.world;
    $("worldPathInput").value = res.world.path;
    if (autoScan) triggerScan();
  }

  function renderCategoryChips(counts, totalUnique) {
    const box = $("categoryChips");
    box.innerHTML = "";
    const makeChip = (cat, label) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = `cat-chip ${state.filterCat === cat ? "active" : ""}`;
      b.textContent = label;
      b.onclick = () => {
        state.filterCat = cat;
        state.page = 1;
        renderCategoryChips(counts, totalUnique);
        refreshUnitsList();
      };
      box.appendChild(b);
    };
    makeChip("all", `${t("cat_all")} ${totalUnique}`);
    for (const [cat, cnt] of Object.entries(counts || {}).sort()) {
      makeChip(cat, `${catLabel(cat)} ${cnt}`);
    }
  }

  async function refreshUnitsList() {
    const reqId = ++state.listReqId;
    const res = await apiCall("query_preview_units", {
      category: state.filterCat,
      search: state.search,
      page: state.page,
      page_size: 25,
    });
    if (reqId !== state.listReqId) return;
    $("filterBar").classList.remove("hidden");
    const wrap = $("unitsListWrap");
    wrap.innerHTML = "";

    if (!res.items || !res.items.length) {
      wrap.innerHTML = `<div class="empty-state">${escapeHtml(t("results_no_match"))}</div>`;
      $("pagerText").textContent = "0 / 0";
      $("prevPageBtn").disabled = true;
      $("nextPageBtn").disabled = true;
      return;
    }

    for (const item of res.items) {
      const card = document.createElement("div");
      card.className = `glass-card unit-card ${item.enabled ? "" : "is-disabled"}`;

      const loc = (item.samples && item.samples[0]) || "";
      const hasTrans = Boolean(item.translated_text && !item.manual_translation);
      const val = item.manual_translation || item.translated_text || "";

      card.innerHTML = `
        <div class="unit-top">
          <span class="unit-idx">${String(item.index).padStart(2, "0")}</span>
          <div class="unit-src">${escapeHtml(item.source_text)}</div>
          <span class="unit-cat">${escapeHtml(catLabel(item.category))}</span>
          <label class="toggle-row">
            <input type="checkbox" class="switch-input unit-chk" ${item.enabled ? "checked" : ""} />
            <span class="switch-track"></span>
          </label>
        </div>
        <div class="unit-bottom">
          <input
            type="text"
            class="unit-dst-input ${hasTrans ? "has-translation" : ""}"
            value="${escapeHtml(val)}"
            placeholder="${escapeHtml(t("ph_unit_dst"))}"
          />
          <span class="unit-loc" title="${escapeHtml(loc)}">${escapeHtml(t("unit_occ", { n: item.count }))}${loc ? " · " + escapeHtml(loc) : ""}</span>
        </div>
      `;

      const chk = card.querySelector(".unit-chk");
      chk.onchange = async () => {
        card.classList.toggle("is-disabled", !chk.checked);
        await apiCall("update_unit_override", {
          unit_id: item.unit_id,
          enabled: chk.checked,
          manual_translation: null,
        });
      };

      const inp = card.querySelector(".unit-dst-input");
      inp.oninput = () => inp.classList.remove("has-translation");
      inp.onchange = async () => {
        await apiCall("update_unit_override", {
          unit_id: item.unit_id,
          enabled: null,
          manual_translation: inp.value,
        });
      };

      wrap.appendChild(card);
    }

    const totalPages = Math.max(1, Math.ceil(res.total / res.page_size));
    $("pagerText").textContent = `${res.page} / ${totalPages}`;
    $("prevPageBtn").disabled = res.page <= 1;
    $("nextPageBtn").disabled = res.page >= totalPages;
    if ($("resultsScrollStage")) $("resultsScrollStage").scrollTop = 0;
  }

  function setButtonsDisabled(disabled) {
    $("scanBtn").disabled = disabled;
    $("exportBtn").disabled = disabled;
    $("browseWorldBtn").disabled = disabled;
  }

  function stopPolling() {
    state.pollGen += 1;
    clearTimeout(state.pollTimer);
    state.pollTimer = null;
  }

  function startPolling() {
    stopPolling();
    const myGen = state.pollGen;

    const tick = async () => {
      if (myGen !== state.pollGen) return;
      const task = await apiCall("get_task_status", {});
      if (myGen !== state.pollGen) return;
      const running = task.status === "scanning" || task.status === "exporting";
      setButtonsDisabled(running);

      if (running) {
        const pct = task.total > 0 ? task.done / task.total : 0.2;
        const suffix = task.total > 0 ? ` (${task.done}/${task.total} · 缓存 ${task.cache_hits})` : "";
        showStatus((task.message || "处理中…") + suffix, { progress: pct, running: true });
        state.pollTimer = setTimeout(tick, 220);
        return;
      }

      stopPolling();

      if (task.status === "scanned" && task.scan_summary) {
        state.hasScan = true;
        state.lastScanSummary = task.scan_summary;
        state.filterCat = "all";
        state.page = 1;
        showStatus(task.message, { progress: null, running: false });
        if ($("resultsSummary")) {
          $("resultsSummary").textContent = t("results_summary", {
            u: task.scan_summary.unique_units,
            o: task.scan_summary.total_occurrences,
          });
        }
        renderCategoryChips(task.scan_summary.category_counts, task.scan_summary.unique_units);
        await refreshUnitsList();
        setRoute("results", true);
      } else if (task.status === "done" && task.export_summary) {
        state.hasScan = true;
        showStatus(task.message, { progress: null, running: false, outputDir: task.export_summary.output_dir });
        if (task.scan_summary) {
          state.lastScanSummary = task.scan_summary;
          if ($("resultsSummary")) {
            $("resultsSummary").textContent = t("results_summary", {
              u: task.scan_summary.unique_units,
              o: task.scan_summary.total_occurrences,
            });
          }
          renderCategoryChips(task.scan_summary.category_counts, task.scan_summary.unique_units);
        }
        await refreshUnitsList();
      } else if (task.status === "cancelled") {
        showStatus(task.message || t("status_cancelled"), { progress: null, running: false });
      } else if (task.status === "error") {
        showStatus(task.error || task.message || t("status_failed"), { isError: true, progress: null, running: false });
      }
    };

    state.pollTimer = setTimeout(tick, 180);
  }

  async function triggerScan() {
    const wp = $("worldPathInput").value.trim().replace(/^["']|["']$/g, "");
    if (!wp) return showToast(t("toast_select_world"));
    if (!state.world || state.world.path !== wp) {
      await selectWorldPath(wp, false);
    }
    const res = await apiCall("start_scan", {
      world_path: wp,
      source_lang: $("sourceLangSelect").value,
      target_lang: $("targetLangSelect").value,
    });
    if (res.ok) {
      setButtonsDisabled(true);
      showStatus(t("status_scanning"), { progress: 0.2, running: true });
      startPolling();
    } else {
      showToast(res.error || t("err_scan_start"));
    }
  }

  async function triggerExport() {
    const wp = $("worldPathInput").value.trim().replace(/^["']|["']$/g, "");
    if (!wp) return showToast(t("toast_select_world"));
    if (!state.world || state.world.path !== wp) {
      await selectWorldPath(wp, false);
    }
    const patch = collectSettings();
    state.config = { ...state.config, ...patch };
    updateEngineUI();
    const res = await apiCall("start_export", {
      world_path: wp,
      output_dir: "",
      config_patch: patch,
    });
    if (res.ok) {
      setButtonsDisabled(true);
      showStatus(t("status_exporting"), { progress: 0.08, running: true });
      startPolling();
    } else {
      showToast(res.error || t("err_export_start"));
    }
  }

  window.__onNativeFolderDrop = (folderPath) => {
    setRoute("home");
    selectWorldPath(folderPath, true);
  };

  async function init() {
    const data = window.__INITIAL_STATE__ || (await apiCall("get_initial_state", {}));
    state.config = data.config;
    state.languages = data.languages;
    state.presets = data.provider_presets || {};
    state.categoryLabels = data.category_labels || {};
    state.backgrounds = data.backgrounds || [];

    const savedTheme = state.config?.ui?.theme || localStorage.getItem("minemap-theme") || "light";
    applyTheme(savedTheme === "dark" ? "dark" : "light");
    applyBorderRadius(state.config?.ui?.border_radius ?? 12);
    state.builtinGlossaryCount = data.builtin_glossary_count || 41;
    applyUiLanguage(state.config?.ui?.language || "zh-CN");
    setRoute("home", false);

    const bgReadyPromise = pickInitialBackground(state.backgrounds, true);

    const srcSel = $("sourceLangSelect");
    const tgtSel = $("targetLangSelect");
    srcSel.innerHTML = "";
    tgtSel.innerHTML = "";
    for (const lang of state.languages) {
      const o1 = document.createElement("option");
      o1.value = lang.code;
      o1.textContent = lang.label;
      srcSel.appendChild(o1);
      if (lang.code !== "auto") {
        const o2 = document.createElement("option");
        o2.value = lang.code;
        o2.textContent = lang.label;
        tgtSel.appendChild(o2);
      }
    }
    srcSel.value = state.config.source_lang || "en";
    tgtSel.value = state.config.target_lang || "zh-CN";

    const presetSel = $("llmPresetSelect");
    presetSel.innerHTML = "";
    for (const [k, v] of Object.entries(state.presets)) {
      const o = document.createElement("option");
      o.value = k;
      o.textContent = v.label;
      presetSel.appendChild(o);
    }
    presetSel.value = state.config.llm?.preset || "deepseek";

    $("googleProxyInput").value = state.config.google?.proxy || "";
    $("googleConcInput").value = state.config.google?.concurrency ?? 8;
    $("googleKeyInput").value = state.config.google?.api_key || "";
    $("llmModelInput").value = state.config.llm?.model || "deepseek-chat";
    $("llmUrlInput").value = state.config.llm?.base_url || "";
    $("llmKeyInput").value = state.config.llm?.api_key || "";
    $("llmConcInput").value = state.config.llm?.concurrency ?? 4;
    $("llmBatchInput").value = state.config.llm?.batch_size ?? 30;
    $("llmProxyInput").value = state.config.llm?.proxy || "";
    $("customPromptInput").value = state.config.custom_prompt || "";
    $("autoExportBesideCheck").checked = state.config.export?.auto_export_beside_source !== false;
    updateEngineUI();
    renderGlossary();

    apiCall("get_local_saves", {}).then((res) => {
      if (res && res.ok) {
        renderLocalSaves(res.detected_saves || []);
      }
    });

    if (state.config.ui?.last_world_dir) {
      selectWorldPath(state.config.ui.last_world_dir, false);
    }

    document.querySelectorAll(".nav-link[data-route]").forEach((btn) => {
      btn.onclick = () => setRoute(btn.dataset.route, true);
    });
    $("engineStatusChip").onclick = () => setRoute("settings", true);
    $("switchBgBtn").onclick = cycleBackground;
    $("githubBtn").onclick = () => apiCall("open_external_url", { url: "https://github.com/kofuneLove/McMapTranslation" });

    $("themeToggleBtn").onclick = async () => {
      const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
      applyTheme(next);
      try { localStorage.setItem("minemap-theme", next); } catch {}
      await apiCall("save_settings", { new_config: { ui: { theme: next } } });
    };

    $("pinBtn").onclick = async () => {
      const res = await apiCall("toggle_pin", {});
      $("pinBtn").classList.toggle("active", Boolean(res.pinned));
    };
    $("minBtn").onclick = () => apiCall("minimize_window", {});
    $("closeBtn").onclick = () => apiCall("close_window", {});

    $("browseWorldBtn").onclick = async () => {
      const res = await apiCall("browse_world_folder", {});
      if (res.ok && res.world) selectWorldPath(res.world.path, false);
      else if (res.error && !res.cancelled) showToast(res.error);
    };
    $("worldPathInput").onchange = () => selectWorldPath($("worldPathInput").value.trim(), false);
    $("scanBtn").onclick = triggerScan;
    $("exportBtn").onclick = triggerExport;
    $("cancelBtn").onclick = () => apiCall("cancel_task", {});
    $("openOutputBtn").onclick = () => apiCall("open_folder", { path_str: state.lastOutputDir });

    $("sourceLangSelect").onchange = scheduleAutoSave;
    $("targetLangSelect").onchange = scheduleAutoSave;
    $("swapLangBtn").onclick = () => {
      const s = $("sourceLangSelect").value;
      const tLang = $("targetLangSelect").value;
      if (s === "auto") return showToast(t("toast_no_swap_auto"));
      $("sourceLangSelect").value = tLang;
      $("targetLangSelect").value = s;
      scheduleAutoSave();
    };

    $("searchInput").oninput = () => {
      state.search = $("searchInput").value;
      if (state.hasScan) {
        clearTimeout(state.searchTimer);
        state.searchTimer = setTimeout(() => {
          state.page = 1;
          refreshUnitsList();
        }, 140);
      }
    };
    $("prevPageBtn").onclick = () => { state.page = Math.max(1, state.page - 1); refreshUnitsList(); };
    $("nextPageBtn").onclick = () => { state.page += 1; refreshUnitsList(); };

    document.querySelectorAll("#engineSegment .seg-item").forEach((btn) => {
      btn.onclick = () => {
        const nextEngine = btn.dataset.engine === "llm" ? "llm" : "google";
        if ((state.config?.engine || "google") === nextEngine) return;
        state.config.engine = nextEngine;
        $("testFeedback").classList.add("hidden");
        updateEngineUI();
        scheduleAutoSave();
      };
    });

    $("llmPresetSelect").onchange = () => {
      const p = state.presets[$("llmPresetSelect").value];
      if (p && $("llmPresetSelect").value !== "custom") {
        $("llmUrlInput").value = p.base_url;
        $("llmModelInput").value = p.model;
      }
      scheduleAutoSave();
    };

    $("toggleKeyBtn").onclick = () => {
      const inp = $("llmKeyInput");
      const show = inp.type === "password";
      inp.type = show ? "text" : "password";
      $("toggleKeyBtn").textContent = show ? t("btn_hide") : t("btn_show");
    };

    $("uiLangSelect").onchange = () => {
      applyUiLanguage($("uiLangSelect").value);
      scheduleAutoSave();
    };

    $("fetchModelsBtn").onclick = async () => {
      const btn = $("fetchModelsBtn");
      const fb = $("testFeedback");
      btn.disabled = true;
      btn.textContent = t("btn_fetching_models");
      fb.className = "test-feedback";
      fb.textContent = t("fetch_running");
      fb.classList.remove("hidden");
      try {
        const patch = collectSettings();
        const res = await apiCall("fetch_llm_models", { config_patch: patch });
        if (res.ok && Array.isArray(res.models) && res.models.length) {
          const dl = $("llmModelList");
          const sel = $("llmFetchedSelect");
          dl.innerHTML = "";
          sel.innerHTML = "";
          const curModel = $("llmModelInput").value.trim();
          for (const m of res.models) {
            const opt1 = document.createElement("option");
            opt1.value = m;
            dl.appendChild(opt1);
            const opt2 = document.createElement("option");
            opt2.value = m;
            opt2.textContent = m;
            sel.appendChild(opt2);
          }
          if (curModel && res.models.includes(curModel)) {
            sel.value = curModel;
          } else {
            sel.value = res.models[0];
            $("llmModelInput").value = res.models[0];
            scheduleAutoSave();
          }
          $("llmFetchedLabel").textContent = t("lbl_fetched_models", { n: res.models.length });
          $("llmFetchedWrap").classList.remove("hidden");
          fb.classList.add("ok");
          fb.textContent = t("fetch_ok", { n: res.models.length });
        } else {
          fb.classList.add("err");
          fb.textContent = t("fetch_fail", { err: res.error || t("fetch_empty") });
        }
      } finally {
        btn.disabled = false;
        btn.textContent = t("btn_fetch_models");
      }
    };

    $("llmFetchedSelect").onchange = () => {
      const chosen = $("llmFetchedSelect").value;
      if (chosen) {
        $("llmModelInput").value = chosen;
        scheduleAutoSave();
      }
    };

    $("radiusSlider").addEventListener("input", () => {
      applyBorderRadius($("radiusSlider").value);
      scheduleAutoSave();
    });
    $("radiusSlider").addEventListener("change", () => {
      applyBorderRadius($("radiusSlider").value);
      scheduleAutoSave();
    });

    [
      "googleProxyInput", "googleConcInput", "googleKeyInput",
      "llmModelInput", "llmUrlInput", "llmKeyInput", "llmConcInput",
      "llmBatchInput", "llmProxyInput", "customPromptInput",
      "autoExportBesideCheck"
    ].forEach((id) => {
      $(id).addEventListener("input", scheduleAutoSave);
      $(id).addEventListener("change", scheduleAutoSave);
    });

    $("testConnBtn").onclick = async () => {
      const btn = $("testConnBtn");
      const fb = $("testFeedback");
      btn.disabled = true;
      fb.className = "test-feedback";
      fb.textContent = t("test_running");
      fb.classList.remove("hidden");
      try {
        const patch = collectSettings();
        const res = await apiCall("test_engine_connection", { engine: patch.engine, config_patch: patch });
        if (res.ok) {
          fb.classList.add("ok");
          fb.textContent = t("test_ok", { sample: res.sample });
        } else {
          fb.classList.add("err");
          fb.textContent = t("test_fail", { err: res.error });
        }
      } finally {
        btn.disabled = false;
      }
    };

    $("addGlossBtn").onclick = async () => {
      const s = $("glossSrcInput").value.trim();
      const d = $("glossDstInput").value.trim();
      if (!s || !d) return showToast(t("toast_fill_gloss"));
      state.config.glossary = state.config.glossary || {};
      state.config.glossary[s] = d;
      await apiCall("save_settings", { new_config: { glossary: state.config.glossary } });
      $("glossSrcInput").value = "";
      $("glossDstInput").value = "";
      renderGlossary();
    };

    const zone = $("heroDropZone");
    document.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("drop-active"); });
    document.addEventListener("dragleave", () => zone.classList.remove("drop-active"));
    document.addEventListener("drop", (e) => { e.preventDefault(); zone.classList.remove("drop-active"); });

    // reveal window after bg image decodes
    await bgReadyPromise;
    setTimeout(() => { apiCall("reveal_window", {}); }, 16);
  }

  let booted = false;
  function bootOnce() {
    if (!booted) {
      booted = true;
      init();
    }
  }
  if (document.readyState === "loading") {
    window.addEventListener("DOMContentLoaded", bootOnce);
  } else {
    bootOnce();
  }
})();
