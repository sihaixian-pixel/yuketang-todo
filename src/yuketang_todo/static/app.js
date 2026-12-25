(() => {
  "use strict";

  const URGENCY_ORDER = ["overdue", "urgent_24h", "soon_3d", "normal", "no_deadline"];
  const URGENCY_LABELS = {
    overdue: "已逾期",
    urgent_24h: "24小时内紧急",
    soon_3d: "3天内截止",
    normal: "后续待办",
    no_deadline: "无明确截止时间",
  };
  const VIDEO_CATEGORY = "视频/课件";

  let appState = null;
  let pollTimer = null;
  let toastTimer = null;
  let userOpenedLogs = false;
  let editInitialDeadline = "";
  let editDeadlineDirty = false;
  let coursePickSelection = new Set();
  let coursePickQuery = "";
  let courseModalMode = "manage"; // "manage" | "sync"
  let syncForceVisible = false;
  let courseFetchError = "";
  let initialVersionCheckHandled = false;
  let loadedAppVersion = "";
  let startupUpdatePollCount = 0;
  let currentUpgradeFrom = "";
  let updateBannerDismissed = false;
  let updateModalAutoShown = false;
  let awaitingUpdateRestart = false;
  let updateRestartTimer = null;
  let updateRestartAttempts = 0;
  let updateProgressTimer = null;
  let activeHelpTab = "guide";
  let quickDeadlineManual = false;
  let quickAutoMatched = false;
  let quickUserClearedAuto = false;

  const ui = {
    courseFilter: "all", // "all" | "custom_only" | classroom_id
    view: "pending", // "pending" | "done" | "archived" | "all"
    source: "all",
    category: "all",
    search: "",
    showOverdue: true,
  };

  const $ = (id) => document.getElementById(id);

  function el(tag, props = {}, children = []) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(props)) {
      if (v === undefined || v === null || v === false) continue;
      if (k === "className") node.className = v;
      else if (k === "text") node.textContent = String(v);
      else if (k === "dataset") {
        for (const [dk, dv] of Object.entries(v)) node.dataset[dk] = String(dv);
      } else if (k.startsWith("on") && typeof v === "function") {
        node.addEventListener(k.slice(2).toLowerCase(), v);
      } else {
        node.setAttribute(k, v === true ? "" : String(v));
      }
    }
    const list = Array.isArray(children) ? children : [children];
    for (const child of list) {
      if (child === null || child === undefined || child === false) continue;
      if (typeof child === "string" || typeof child === "number") {
        node.appendChild(document.createTextNode(String(child)));
      } else {
        node.appendChild(child);
      }
    }
    return node;
  }

  function showToast(message) {
    const t = $("toast");
    t.textContent = message;
    t.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.classList.add("hidden"), 2600);
  }

  async function api(path, options = {}) {
    const opts = { ...options };
    if (opts.body && typeof opts.body !== "string") {
      opts.headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
      opts.body = JSON.stringify(opts.body);
    }
    const resp = await fetch(path, opts);
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      const err = new Error(data.error || `请求失败 (${resp.status})`);
      err.status = resp.status;
      throw err;
    }
    return data;
  }

  function toDatetimeLocalValue(ts) {
    if (!ts) return "";
    const d = new Date(ts * 1000);
    const pad = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function formatIsoShort(iso) {
    if (!iso) return "";
    return iso.replace("T", " ").slice(0, 16);
  }

  function safeHttpUrl(raw) {
    if (!raw || typeof raw !== "string") return "";
    try {
      const u = new URL(raw.trim());
      if (u.protocol === "http:" || u.protocol === "https:") return u.href;
    } catch {
      return "";
    }
    return "";
  }

  const CN_WEEKDAY_MAP = { 一: 1, 二: 2, 三: 3, 四: 4, 五: 5, 六: 6, 日: 0, 天: 0 };
  const CN_HOUR_MAP = {
    零: 0, 一: 1, 二: 2, 两: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9, 十: 10, 十一: 11, 十二: 12,
  };
  const NAT_PERIOD = "(?:凌晨|早上|早晨|上午|中午|下午|午后|傍晚|晚上|夜里|早|晚)";
  const NAT_CLOCK =
    `(?:(${NAT_PERIOD})?\\s*(?:(\\d{1,2})\\s*[:：]\\s*(\\d{1,2})|(\\d{1,2}|十二|十一|[一二两三四五六七八九十零])\\s*[点時时]\\s*(半|一刻|三刻|\\d{1,2}\\s*分?)?))`;

  function parseNaturalClock(periodStr, ch, cm, zh, zm, implicitPeriod = "") {
    const period = (periodStr || implicitPeriod || "").trim();
    let hour = null;
    let minute = 0;
    if (ch !== undefined && cm !== undefined) {
      hour = Number(ch);
      minute = Number(cm);
    } else if (zh !== undefined) {
      hour = /^\d+$/.test(zh) ? Number(zh) : CN_HOUR_MAP[zh];
      if (hour === undefined) return null;
      if (zm && zm.trim()) {
        const zms = zm.trim().replace(/分$/, "");
        if (zms === "半") minute = 30;
        else if (zms === "一刻") minute = 15;
        else if (zms === "三刻") minute = 45;
        else if (/^\d+$/.test(zms)) minute = Number(zms);
        else return null;
      }
    } else {
      return null;
    }
    if (["下午", "午后", "傍晚", "晚上", "夜里", "晚"].includes(period)) {
      if (hour >= 1 && hour <= 11) hour += 12;
    } else if (period === "中午") {
      if (hour >= 1 && hour <= 5) hour += 12;
    } else if (period === "凌晨") {
      if (hour === 12) hour = 0;
    }
    if (hour < 0 || hour > 23 || minute < 0 || minute > 59) return null;
    return [hour, minute];
  }

  function extractNaturalDeadline(text, nowDate = new Date()) {
    const s = String(text || "").trim();
    if (!s) return null;
    const pad = (n) => String(n).padStart(2, "0");

    function buildRes(y, mo, dy, clock, implicitPeriod, matched) {
      let hour = 23;
      let minute = 59;
      if (clock) {
        [hour, minute] = clock;
      } else if (implicitPeriod === "早") {
        hour = 9;
        minute = 0;
      }
      const d = new Date(y, mo - 1, dy, hour, minute, 0, 0);
      if (d.getFullYear() !== y || d.getMonth() !== mo - 1 || d.getDate() !== dy) return null;
      const localVal = `${y}-${pad(mo)}-${pad(dy)}T${pad(hour)}:${pad(minute)}`;
      const displayText = `${y}-${pad(mo)}-${pad(dy)} ${pad(hour)}:${pad(minute)}`;
      return { localVal, displayText, matched: matched.trim() };
    }

    function rollYear(mo, dy) {
      let y = nowDate.getFullYear();
      const cand = new Date(y, mo - 1, dy);
      if (cand.getMonth() !== mo - 1 || cand.getDate() !== dy) return null;
      const diffDays = (nowDate.getTime() - cand.getTime()) / 86400000;
      if (diffDays > 180) y += 1;
      return y;
    }

    // 1. Full YYYY-MM-DD / YYYY年MM月DD日
    let re = new RegExp(`(20\\d{2})\\s*[-/.年]\\s*(\\d{1,2})\\s*[-/.月]\\s*(\\d{1,2})(?:\\s*[日号])?(?:\\s*${NAT_CLOCK})?`);
    let m = s.match(re);
    if (m) {
      const clock = parseNaturalClock(m[4], m[5], m[6], m[7], m[8]);
      const res = buildRes(Number(m[1]), Number(m[2]), Number(m[3]), clock, "", m[0]);
      if (res) return res;
    }

    // 2. Chinese M月D日 / M月D号
    re = new RegExp(`(\\d{1,2})\\s*月\\s*(\\d{1,2})\\s*[日号](?:\\s*${NAT_CLOCK})?`);
    m = s.match(re);
    if (m) {
      const mo = Number(m[1]);
      const dy = Number(m[2]);
      const y = rollYear(mo, dy);
      if (y) {
        const clock = parseNaturalClock(m[3], m[4], m[5], m[6], m[7]);
        const res = buildRes(y, mo, dy, clock, "", m[0]);
        if (res) return res;
      }
    }

    // 3. Relative days (今天/今晚/明天/明晚/后天/大后天)
    re = new RegExp(`(大后天|后天|后晚|明天|明日|明晚|明早|今天|今日|今晚|今早)(?:\\s*${NAT_CLOCK})?`);
    m = s.match(re);
    if (m) {
      const rel = m[1];
      let offset = 0;
      if (["明天", "明日", "明晚", "明早"].includes(rel)) offset = 1;
      else if (["后天", "后晚"].includes(rel)) offset = 2;
      else if (rel === "大后天") offset = 3;
      const implicit = rel.endsWith("晚") ? "晚" : rel.endsWith("早") ? "早" : "";
      const target = new Date(nowDate.getFullYear(), nowDate.getMonth(), nowDate.getDate() + offset);
      const clock = parseNaturalClock(m[2], m[3], m[4], m[5], m[6], implicit);
      const res = buildRes(target.getFullYear(), target.getMonth() + 1, target.getDate(), clock, implicit, m[0]);
      if (res) return res;
    }

    // 4. Weekday words (周五 / 本周五 / 下周三)
    re = new RegExp(`(?<!每)(下下|下|本|这)?(?:周|星期|礼拜)([一二三四五六日天])(?:\\s*${NAT_CLOCK})?`);
    m = s.match(re);
    if (m) {
      const prefix = m[1] || "";
      const jsWd = CN_WEEKDAY_MAP[m[2]];
      const targetMonIdx = jsWd === 0 ? 6 : jsWd - 1;
      const todayJs = nowDate.getDay();
      const todayMonIdx = todayJs === 0 ? 6 : todayJs - 1;
      const weekMonday = new Date(nowDate.getFullYear(), nowDate.getMonth(), nowDate.getDate() - todayMonIdx);
      let target;
      if (prefix === "下下") {
        target = new Date(weekMonday.getFullYear(), weekMonday.getMonth(), weekMonday.getDate() + 14 + targetMonIdx);
      } else if (prefix === "下") {
        target = new Date(weekMonday.getFullYear(), weekMonday.getMonth(), weekMonday.getDate() + 7 + targetMonIdx);
      } else if (prefix === "本" || prefix === "这") {
        target = new Date(weekMonday.getFullYear(), weekMonday.getMonth(), weekMonday.getDate() + targetMonIdx);
      } else {
        const delta = (targetMonIdx - todayMonIdx + 7) % 7;
        target = new Date(nowDate.getFullYear(), nowDate.getMonth(), nowDate.getDate() + delta);
      }
      const clock = parseNaturalClock(m[3], m[4], m[5], m[6], m[7]);
      const res = buildRes(target.getFullYear(), target.getMonth() + 1, target.getDate(), clock, "", m[0]);
      if (res) return res;
    }

    // 5. Numeric M.D / M/D
    re = new RegExp(`(?<![\\d.第vV])(1[0-2]|0?[1-9])\\s*[./-]\\s*([0-3]?\\d)(?![\\d.章节点题分%元])(?:\\s*${NAT_CLOCK})?`, "g");
    for (const match of s.matchAll(re)) {
      const mo = Number(match[1]);
      const dy = Number(match[2]);
      const y = rollYear(mo, dy);
      if (y) {
        const clock = parseNaturalClock(match[3], match[4], match[5], match[6], match[7]);
        const res = buildRes(y, mo, dy, clock, "", match[0]);
        if (res) return res;
      }
    }

    // 6. Standalone clock with explicit period (e.g., 下午5点交报告)
    re = new RegExp(`(${NAT_PERIOD})\\s*(?:(\\d{1,2})\\s*[:：]\\s*(\\d{1,2})|(\\d{1,2}|十二|十一|[一二两三四五六七八九十零])\\s*[点時时]\\s*(半|一刻|三刻|\\d{1,2}\\s*分?)?)`);
    m = s.match(re);
    if (m) {
      const clock = parseNaturalClock(m[1], m[2], m[3], m[4], m[5]);
      if (clock) {
        return buildRes(nowDate.getFullYear(), nowDate.getMonth() + 1, nowDate.getDate(), clock, "", m[0]);
      }
    }

    return null;
  }

  function updateQuickAutoDeadlinePreview() {
    const hintEl = $("quick-auto-deadline-hint");
    const textEl = $("quick-auto-deadline-text");
    const deadlineEl = $("quick-deadline");
    if (quickDeadlineManual) return;

    const title = $("quick-title").value;
    const parsed = extractNaturalDeadline(title);
    if (parsed) {
      deadlineEl.value = parsed.localVal;
      textEl.textContent = `已自动识别截止时间：${parsed.displayText}（来自「${parsed.matched}」）`;
      hintEl.classList.remove("hidden");
      quickAutoMatched = true;
      quickUserClearedAuto = false;
    } else if (quickAutoMatched) {
      deadlineEl.value = "";
      hintEl.classList.add("hidden");
      quickAutoMatched = false;
    }
  }

  function openModal(id) {
    const m = $(id);
    if (!m) return;
    m.classList.add("open");
    m.setAttribute("aria-hidden", "false");
  }

  function closeModal(id) {
    if (id === "update-modal" && (awaitingUpdateRestart || isSelfUpdateRunning())) {
      return;
    }
    const m = $(id);
    if (!m) return;
    const wasOpen = m.classList.contains("open");
    m.classList.remove("open");
    m.setAttribute("aria-hidden", "true");
    if (id === "help-modal" && wasOpen) {
      acknowledgeCurrentVersionIfNeeded();
      maybeAutoOpenUpdateModal();
    }
  }

  function acknowledgeCurrentVersionIfNeeded() {
    if (!appState || !appState.app_version) return;
    if (appState.meta.last_seen_version === appState.app_version) return;
    appState.meta.last_seen_version = appState.app_version;
    api("/api/meta/ack-version", { method: "POST", body: {} }).catch(() => {});
  }

  function switchHelpTab(tabName) {
    activeHelpTab = tabName === "changelog" ? "changelog" : "guide";
    document.querySelectorAll(".help-tab").forEach((btn) => {
      const active = btn.dataset.helpTab === activeHelpTab;
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
    $("help-panel-guide").classList.toggle("hidden", activeHelpTab !== "guide");
    $("help-panel-changelog").classList.toggle("hidden", activeHelpTab !== "changelog");
  }

  function setUpdateCheckStatus(text, tone = "") {
    const statusEl = $("update-check-status");
    if (!statusEl) return;
    statusEl.textContent = text || "";
    statusEl.className = "update-status-pill";
    if (!text) {
      statusEl.classList.add("hidden");
      return;
    }
    if (tone) statusEl.classList.add(`is-${tone}`);
  }

  function renderChangelogPanel(upgradeFromVersion = null) {
    if (upgradeFromVersion !== null) {
      currentUpgradeFrom = upgradeFromVersion;
    }
    const noticeEl = $("help-upgrade-notice");
    if (currentUpgradeFrom === "legacy" && appState?.app_version) {
      noticeEl.textContent = `欢迎升级至 v${appState.app_version}！以下是本版本的重点更新内容：`;
      noticeEl.classList.remove("hidden");
    } else if (currentUpgradeFrom && appState?.app_version) {
      noticeEl.textContent = `已从 v${currentUpgradeFrom} 更新至 v${appState.app_version}，以下是本版本的重点更新内容：`;
      noticeEl.classList.remove("hidden");
    } else {
      noticeEl.classList.add("hidden");
    }

    const remoteCard = $("help-remote-update-card");
    const u = appState?.update_info || {};
    remoteCard.textContent = "";
    if (u.has_update && u.latest_version) {
      const safeDlUrl = safeHttpUrl(u.exe_url || u.release_url);
      const actions = [];
      if (appState.can_self_update && u.exe_url) {
        actions.push(
          el("button", {
            type: "button",
            className: "btn btn-sm btn-primary",
            text: "一键自动更新",
            onClick: () => triggerSelfUpdate(),
          })
        );
      }
      if (safeDlUrl) {
        actions.push(
          el("a", {
            className: "btn btn-sm btn-secondary",
            href: safeDlUrl,
            target: "_blank",
            rel: "noopener noreferrer",
            text: "前往下载新版 ↗",
          })
        );
      }
      remoteCard.appendChild(
        el("div", { className: "remote-update-head" }, [
          el("strong", { text: `发现可用新版本：v${u.latest_version}${u.release_name && u.release_name !== `v${u.latest_version}` ? ` · ${u.release_name}` : ""}` }),
          el("div", { className: "update-banner-actions" }, actions),
        ])
      );
      if (u.release_notes) {
        remoteCard.appendChild(el("pre", { className: "remote-update-notes", text: u.release_notes }));
      }
      remoteCard.classList.remove("hidden");
    } else {
      remoteCard.classList.add("hidden");
    }

    const listEl = $("changelog-list");
    listEl.textContent = "";
    const entries = Array.isArray(appState?.changelog) ? appState.changelog : [];
    const curVer = appState?.app_version || "";
    if (entries.length === 0) {
      listEl.appendChild(
        el("div", {
          className: "changelog-empty",
          text: appState && !curVer
            ? "当前后台仍在运行旧版本服务，未能读取更新日志。请点击右上角「退出」后重新启动软件。"
            : "暂无更新日志记录。",
        })
      );
    } else {
      for (const entry of entries) {
        const isCur = entry.version === curVer;
        listEl.appendChild(
          el("article", { className: `changelog-item${isCur ? " is-current" : ""}` }, [
            el("div", { className: "changelog-head" }, [
              el("div", { className: "changelog-head-left" }, [
                el("span", { className: "changelog-ver", text: `v${entry.version}` }),
                isCur ? el("span", { className: "badge badge-platform-done", text: "当前版本" }) : null,
              ]),
              entry.date ? el("span", { className: "changelog-date", text: entry.date }) : null,
            ]),
            entry.title ? el("div", { className: "changelog-title", text: entry.title }) : null,
            el(
              "ul",
              { className: "changelog-bullets" },
              (entry.items || []).map((line) => el("li", { text: line }))
            ),
          ])
        );
      }
    }

    const verLink = $("help-version-link");
    if (verLink) {
      verLink.textContent = curVer ? `v${curVer} · GitHub 发布页 ↗` : "GitHub 发布页 ↗";
    }
  }

  function openHelpModal(tabName = "guide", upgradeFromVersion = "") {
    renderChangelogPanel(upgradeFromVersion);
    switchHelpTab(tabName);
    openModal("help-modal");
  }

  function isSelfUpdateRunning() {
    return (
      Boolean(appState?.update_info?.updating) ||
      Boolean(appState?.update_info?.restarting) ||
      (appState?.sync_job?.status === "running" && appState?.sync_job?.action === "update:apply")
    );
  }

  function renderUpdateModal() {
    const u = appState?.update_info || {};
    const curVer = appState?.app_version || u.current_version || "";
    const latestVer = u.latest_version || "";
    $("update-modal-title").textContent = latestVer ? `发现新版本 v${latestVer}` : "发现新版本";
    $("update-modal-ver-current").textContent = curVer ? `当前 v${curVer}` : "当前版本";
    $("update-modal-ver-latest").textContent = latestVer ? `新版 v${latestVer}` : "最新版本";

    const releaseTitle =
      u.release_name && u.release_name !== `v${latestVer}` ? u.release_name : "包含最新功能优化与问题修复";
    const pubDate = u.published_at ? ` · 发布于 ${String(u.published_at).slice(0, 10)}` : "";
    $("update-modal-release-name").textContent = `${releaseTitle}${pubDate}`;

    $("update-modal-notes").textContent =
      (u.release_notes || "").trim() || "请点击下方按钮更新，或前往 GitHub 发布页查看完整更新说明。";

    const safeDl =
      safeHttpUrl(u.exe_url || u.release_url) ||
      "https://github.com/sihaixian-pixel/yuketang-todo/releases";
    $("btn-update-modal-download").href = safeDl;

    const updatingNow = isSelfUpdateRunning() || awaitingUpdateRestart;
    const canAuto = Boolean(appState?.can_self_update && u.exe_url);
    const applyBtn = $("btn-update-modal-apply");
    applyBtn.classList.toggle("hidden", !canAuto);
    applyBtn.disabled = updatingNow || appState?.sync_job?.status === "running";
    applyBtn.textContent = awaitingUpdateRestart || u.restarting
      ? "正在重启并进入新版..."
      : updatingNow
        ? "正在下载新版..."
        : "一键自动更新";

    const laterBtn = $("btn-update-modal-later");
    laterBtn.disabled = updatingNow;
    $("btn-update-modal-close").disabled = updatingNow;

    const progBox = $("update-modal-progress");
    const progText = $("update-progress-text");
    const progPct = $("update-progress-pct");
    const progBar = $("update-progress-bar");
    const progErr = $("update-progress-error");

    const errMsg = String(u.update_error || "").trim();
    if (updatingNow || errMsg) {
      progBox.classList.remove("hidden");
      const pct = awaitingUpdateRestart || u.restarting ? 100 : Number(u.progress_pct || 0);
      progText.textContent = awaitingUpdateRestart || u.restarting
        ? "新版下载完成，正在自动替换并重启，请稍候（即将自动刷新页面）..."
        : u.progress_text || (errMsg ? "自动更新未能完成" : "正在下载新版本...");
      progPct.textContent = `${pct}%`;
      progBar.style.width = `${pct}%`;
      progBar.classList.toggle("is-restarting", Boolean(awaitingUpdateRestart || u.restarting));

      if (errMsg && !updatingNow) {
        progErr.textContent = errMsg;
        progErr.classList.remove("hidden");
      } else {
        progErr.classList.add("hidden");
      }
    } else {
      progBox.classList.add("hidden");
      progErr.classList.add("hidden");
    }
  }

  function openUpdateModal() {
    if (!appState) return;
    renderUpdateModal();
    openModal("update-modal");
  }

  function maybeAutoOpenUpdateModal() {
    if (!appState || updateModalAutoShown || updateBannerDismissed) return;
    const u = appState.update_info || {};
    if (!u.has_update || !u.latest_version) return;
    if (document.querySelector(".modal-backdrop.open")) return;
    updateModalAutoShown = true;
    openUpdateModal();
  }

  function stopUpdateProgressPolling() {
    if (updateProgressTimer) {
      clearInterval(updateProgressTimer);
      updateProgressTimer = null;
    }
  }

  function startWaitingForUpdateRestart() {
    if (awaitingUpdateRestart) return;
    awaitingUpdateRestart = true;
    updateRestartAttempts = 0;
    stopUpdateProgressPolling();
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
    openUpdateModal();
    renderUpdateBanner();

    const oldVersion = loadedAppVersion || appState?.app_version || "";
    updateRestartTimer = setInterval(async () => {
      updateRestartAttempts += 1;
      try {
        const resp = await fetch("/api/state", { cache: "no-store" });
        if (resp.ok) {
          const data = await resp.json().catch(() => null);
          if (data && typeof data === "object") {
            const newVer = String(data.app_version || "");
            const stillRestarting = Boolean(data.update_info?.restarting);
            // Reload once new version answers OR restarted server comes back cleanly
            if ((newVer && oldVersion && newVer !== oldVersion) || (!stillRestarting && updateRestartAttempts >= 2)) {
              clearInterval(updateRestartTimer);
              updateRestartTimer = null;
              $("update-progress-text").textContent = "新版本已启动，正在自动刷新页面...";
              setTimeout(() => window.location.reload(), 250);
              return;
            }
          }
        }
      } catch {
        // Expected while the old server exits and the new exe replaces & starts
      }

      if (updateRestartAttempts >= 45) {
        clearInterval(updateRestartTimer);
        updateRestartTimer = null;
        awaitingUpdateRestart = false;
        if (appState?.update_info) {
          appState.update_info.updating = false;
          appState.update_info.restarting = false;
          appState.update_info.update_error =
            "等待自动重启超时。如果程序已完成替换，请关闭此窗口后重新双击程序打开；或点击「前往下载新版」手动覆盖。";
        }
        renderUpdateModal();
        renderUpdateBanner();
      }
    }, 1000);
  }

  function renderUpdateBanner() {
    const banner = $("update-banner");
    const helpBtn = $("btn-help");
    const topUpdateBtn = $("btn-topbar-update");
    const changelogTab = document.querySelector('.help-tab[data-help-tab="changelog"]');
    const u = appState?.update_info || {};
    const hasUpdate = Boolean(u.has_update && u.latest_version);

    if (helpBtn) {
      helpBtn.classList.toggle("btn-has-update", false);
    }
    if (topUpdateBtn) {
      topUpdateBtn.classList.toggle("btn-has-update", hasUpdate);
      topUpdateBtn.title = hasUpdate
        ? `发现新版本 v${u.latest_version}，点击查看并更新`
        : "检查是否有新版本";
    }
    if (changelogTab) {
      changelogTab.classList.toggle("has-dot", hasUpdate);
    }

    if ($("update-modal")?.classList.contains("open")) {
      renderUpdateModal();
    }

    if (!hasUpdate || updateBannerDismissed) {
      banner.classList.add("hidden");
      return;
    }

    const titlePart = u.release_name && u.release_name !== `v${u.latest_version}` ? `（${u.release_name}）` : "";
    $("update-banner-text").textContent = "";
    $("update-banner-text").appendChild(el("strong", { text: `发现新版本 v${u.latest_version}` }));
    $("update-banner-text").appendChild(
      document.createTextNode(`${titlePart}，当前为 v${appState.app_version}。`)
    );

    const applyBtn = $("btn-update-apply");
    const canAuto = Boolean(appState.can_self_update && u.exe_url);
    const updatingNow = isSelfUpdateRunning() || awaitingUpdateRestart;
    applyBtn.classList.toggle("hidden", !canAuto);
    applyBtn.disabled = appState.sync_job.status === "running" || updatingNow;
    applyBtn.textContent = awaitingUpdateRestart || u.restarting
      ? "正在重启更新..."
      : updatingNow
        ? `正在下载 (${u.progress_pct || 0}%)...`
        : "一键自动更新";

    const dlLink = $("btn-update-download");
    const safeDl = safeHttpUrl(u.exe_url || u.release_url) || "https://github.com/sihaixian-pixel/yuketang-todo/releases";
    dlLink.href = safeDl;

    banner.classList.remove("hidden");
  }

  async function handleCheckUpdate(fromTopbar = false) {
    const helpCheckBtn = $("btn-check-update");
    const topBtn = $("btn-topbar-update");
    if (fromTopbar && appState?.update_info?.has_update && appState?.update_info?.latest_version) {
      updateBannerDismissed = false;
      renderUpdateBanner();
      openUpdateModal();
      return;
    }

    if (helpCheckBtn) {
      helpCheckBtn.disabled = true;
      helpCheckBtn.classList.add("is-loading");
    }
    if (topBtn) {
      topBtn.disabled = true;
      topBtn.classList.add("is-loading");
      const lbl = topBtn.querySelector(".btn-label");
      if (lbl) lbl.textContent = "检查中...";
    }
    setUpdateCheckStatus("正在检查更新...", "checking");
    try {
      const info = await api("/api/update-check");
      if (appState) {
        appState.update_info = info;
        renderUpdateBanner();
        renderChangelogPanel();
      }
      if (!info.ok) {
        const msg = info.error || "检查失败，请稍后重试";
        setUpdateCheckStatus(msg, "error");
        if (fromTopbar) showToast(msg);
      } else if (info.has_update) {
        updateBannerDismissed = false;
        updateModalAutoShown = true;
        setUpdateCheckStatus(`发现新版本 v${info.latest_version}`, "update");
        renderUpdateBanner();
        if (fromTopbar) {
          openUpdateModal();
        } else {
          switchHelpTab("changelog");
        }
      } else {
        const msg = `已是最新版本 v${appState?.app_version || info.current_version}`;
        setUpdateCheckStatus(msg, "ok");
        if (fromTopbar) showToast(msg);
      }
    } catch (err) {
      const msg =
        err && (err.status === 404 || /not found/i.test(String(err.message || "")))
          ? "后台仍在运行旧版本服务，请先点右上角「退出」再重开"
          : err?.message || "检查更新失败，请稍后重试";
      setUpdateCheckStatus(msg, "error");
      if (fromTopbar) showToast(msg);
    } finally {
      if (helpCheckBtn) {
        helpCheckBtn.disabled = false;
        helpCheckBtn.classList.remove("is-loading");
      }
      if (topBtn) {
        topBtn.disabled = false;
        topBtn.classList.remove("is-loading");
        const lbl = topBtn.querySelector(".btn-label");
        if (lbl) lbl.textContent = "检查更新";
      }
    }
  }

  async function triggerSelfUpdate() {
    const u = appState?.update_info || {};
    if (!u.exe_url) {
      showToast("未找到单文件安装包链接，请点击「前往下载新版」");
      return;
    }
    try {
      closeModal("help-modal");
      if (appState?.update_info) {
        appState.update_info.updating = true;
        appState.update_info.progress_pct = 0;
        appState.update_info.progress_text = "正在连接 GitHub 下载新版本...";
        appState.update_info.update_error = "";
        appState.update_info.restarting = false;
      }
      openUpdateModal();
      await api("/api/update/apply", { method: "POST", body: { exe_url: u.exe_url } });
      stopUpdateProgressPolling();
      updateProgressTimer = setInterval(() => {
        if (!awaitingUpdateRestart) refreshState();
      }, 500);
      await refreshState();
    } catch (err) {
      if (appState?.update_info) {
        appState.update_info.updating = false;
        appState.update_info.update_error = err.message;
      }
      renderUpdateModal();
      showToast(err.message);
    }
  }

  function isTaskVisibleBySettings(task) {
    if (!appState) return true;
    const includeVideo = Boolean(appState.config.include_video_tasks);
    if (task.course_id) {
      const course = appState.courses.find((c) => c.classroom_id === task.course_id);
      if (course && !course.tracked) return false;
    }
    if (task.source === "yuketang") {
      if (task.category === VIDEO_CATEGORY && !includeVideo) return false;
    }
    return true;
  }

  function renderHeaderAndStats() {
    const { meta, stats, sync_job } = appState;
    const statusLine = $("sync-status-line");
    if (sync_job.status === "running") {
      statusLine.textContent = "正在运行同步 / 登录任务...";
    } else if (meta.last_sync_at) {
      statusLine.textContent = `上次同步 ${formatIsoShort(meta.last_sync_at)} · ${meta.last_sync_message || ""}`;
    } else {
      statusLine.textContent = "尚未同步 · 点击右上角「登录雨课堂」后一键同步";
    }

    const busy = sync_job.status === "running";
    $("btn-login").disabled = busy;
    const syncBtn = $("btn-sync");
    syncBtn.disabled = busy;
    syncBtn.classList.toggle("is-busy", busy);
    const syncText =
      busy && sync_job.action === "fetch:courses"
        ? "获取课程中..."
        : busy
          ? "同步中..."
          : "一键同步";
    const syncLabel = syncBtn.querySelector(".btn-label");
    if (syncLabel) {
      syncLabel.textContent = syncText;
    } else {
      syncBtn.textContent = syncText;
    }

    $("auth-banner").classList.toggle("hidden", !meta.auth_expired);
    renderUpdateBanner();

    $("stat-pending").textContent = String(stats.pending);
    $("stat-urgent").textContent = String(stats.urgent_24h);
    $("stat-overdue").textContent = String(stats.overdue);
    $("stat-completed").textContent = String(stats.completed_total);
    $("stat-auto-done").textContent = stats.auto_completed > 0 ? `自动打勾 ${stats.auto_completed}` : "";
    $("stat-overall-ratio").textContent = `${stats.overall_hw_done}/${stats.overall_hw_total} · ${stats.overall_progress_pct}%`;
    $("stat-overall-bar").style.width = `${stats.overall_progress_pct}%`;

    $("scope-all-count").textContent = String(stats.pending);
    $("scope-custom-count").textContent = String(stats.custom_pending);

    const tabLabels = {
      pending: `待办 (${stats.pending})`,
      done: `已完成 (${stats.completed_active})`,
      archived: `已归档 (${stats.archived_count})`,
      all: "全部",
    };
    document.querySelectorAll(".view-tab").forEach((tab) => {
      if (tabLabels[tab.dataset.view]) tab.textContent = tabLabels[tab.dataset.view];
    });

    const showVideoEl = $("filter-show-video");
    if (showVideoEl) showVideoEl.checked = Boolean(appState.config.include_video_tasks);

    const warnStrip = $("warning-strip");
    const warnings = [];
    if (!appState.app_version) {
      warnings.push("检测到后台仍在运行旧版本服务，请点击右上角「退出」后重新启动软件以启用更新日志与检查更新功能");
    }
    if (Array.isArray(meta.warnings) && meta.warnings.length > 0) {
      warnings.push(...meta.warnings);
    }
    if (warnings.length > 0) {
      warnStrip.textContent = `提示：${warnings.join("；")}`;
      warnStrip.classList.remove("hidden");
    } else {
      warnStrip.classList.add("hidden");
    }
  }

  function renderCourseSidebar() {
    const list = $("course-list");
    list.textContent = "";

    document.querySelectorAll(".scope-item").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.courseFilter === ui.courseFilter);
    });

    const tracked = appState.courses.filter((c) => c.tracked);
    const totalCourses = appState.courses.length;
    const countEl = $("sidebar-tracked-count");
    if (countEl) {
      countEl.textContent = totalCourses > 0 ? `已选 ${tracked.length}/${totalCourses}` : "";
    }
    if (tracked.length === 0) {
      list.appendChild(
        el("div", {
          className: "sidebar-empty",
          text:
            totalCourses > 0
              ? "当前未勾选任何统计科目。点击右上角「选择科目」勾选本学期课程。"
              : "还没有跟踪中的雨课堂课程。点击右上角「登录雨课堂」并同步，即可自动读取每门课的完成进度。",
        })
      );
    } else {
      for (const c of tracked) {
        const badgeClass =
          c.overdue_count > 0
            ? "course-pending-badge overdue"
            : c.pending_count === 0
              ? "course-pending-badge done"
              : "course-pending-badge";
        const badgeText = c.pending_count === 0 ? "已清零" : `${c.pending_count} 待办`;
        const ratioText =
          c.hw_total > 0
            ? `${c.hw_done}/${c.hw_total} · ${c.progress_pct}%`
            : c.video_total > 0
              ? `视频 ${c.video_done}/${c.video_total}`
              : "暂无任务";

        const card = el(
          "button",
          {
            type: "button",
            className: `course-item${ui.courseFilter === c.classroom_id ? " active" : ""}`,
            onClick: () => {
              ui.courseFilter = c.classroom_id;
              renderAll();
            },
          },
          [
            el("div", { className: "course-item-top" }, [
              el("span", { className: "course-item-name", text: c.course_name, title: c.course_name }),
              el("span", { className: badgeClass, text: badgeText }),
            ]),
            el("div", { className: "course-progress-row" }, [
              el("div", { className: "progress-track" }, [
                el("div", { className: "progress-fill", style: `width: ${c.progress_pct}%` }),
              ]),
              el("span", { className: "course-progress-text", text: ratioText }),
            ]),
            c.video_total > 0 && c.hw_total > 0
              ? el("div", {
                  className: "course-video-sub",
                  text: `图文/视频 ${c.video_done}/${c.video_total} (${c.video_pct}%)`,
                })
              : null,
          ]
        );
        list.appendChild(card);
      }
    }

    // Update quick-add course selector & edit datalist
    const quickCourse = $("quick-course");
    const prevVal = quickCourse.value;
    quickCourse.textContent = "";
    quickCourse.appendChild(el("option", { value: "", text: "其他任务" }));
    const datalist = $("course-name-datalist");
    datalist.textContent = "";
    for (const c of tracked) {
      quickCourse.appendChild(el("option", { value: c.classroom_id, text: c.course_name }));
      datalist.appendChild(el("option", { value: c.course_name }));
    }
    if ([...quickCourse.options].some((o) => o.value === prevVal)) {
      quickCourse.value = prevVal;
    } else if (ui.courseFilter !== "all" && ui.courseFilter !== "custom_only") {
      quickCourse.value = ui.courseFilter;
    }
  }

  function buildTaskRow(task) {
    const checkBtn = el(
      "button",
      {
        type: "button",
        className: `task-check${task.is_done ? " checked" : ""}`,
        "aria-label": task.is_done ? "取消完成" : "勾选完成",
        onClick: () => handleToggleTask(task.id, !task.is_done),
      },
      task.is_done ? "✓" : ""
    );

    const badges = [
      el("span", {
        className: task.source === "yuketang" ? "badge badge-ykt" : "badge badge-custom",
        text: task.source === "yuketang" ? "雨课堂" : "自定义",
      }),
      el("span", { className: "badge badge-course", text: task.course_name }),
      el("span", { className: "badge badge-category", text: task.category }),
    ];

    if (task.is_done) {
      badges.push(
        el("span", {
          className: task.done_source === "platform" ? "badge badge-platform-done" : "badge badge-manual-done",
          text: task.done_source === "platform" ? "✓ 雨课堂已提交" : "手动勾选",
        })
      );
    } else if (task.missing_on_platform) {
      badges.push(el("span", { className: "badge badge-missing", text: "平台未再出现" }));
    }

    if (task.source === "yuketang" && task.custom_deadline_override) {
      badges.push(
        el("span", {
          className: "badge badge-custom-time",
          text: "已改时间",
          title: `平台原截止时间：${task.platform_deadline_text || "无"}`,
        })
      );
    }

    const metaParts = [el("span", { text: `截止：${task.deadline_text}` })];
    if (!task.is_done && task.deadline_ts) {
      metaParts.push(
        el("span", {
          className: `countdown-${task.urgency}`,
          text: task.countdown,
        })
      );
    }
    if (task.source === "yuketang" && task.platform_status && !task.is_done) {
      metaParts.push(el("span", { text: `状态：${task.platform_status}` }));
    }
    if (task.is_done && task.completed_at) {
      metaParts.push(el("span", { text: `完成于 ${formatIsoShort(task.completed_at)}` }));
    }

    const actions = [];
    const safeUrl = safeHttpUrl(task.url);
    if (safeUrl) {
      actions.push(
        el("a", {
          className: "task-action-btn primary-link",
          href: safeUrl,
          target: "_blank",
          rel: "noopener noreferrer",
          text: task.source === "yuketang" ? "去雨课堂 ↗" : "打开链接 ↗",
        })
      );
    }
    actions.push(
      el("button", {
        type: "button",
        className: "task-action-btn btn-edit",
        text: task.source === "yuketang" ? "改时间 / 备注" : "编辑",
        onClick: () => openEditModal(task),
      })
    );
    if (task.archived) {
      actions.push(
        el("button", {
          type: "button",
          className: "task-action-btn",
          text: "还原",
          onClick: () => handleArchiveTask(task.id, false),
        })
      );
    } else {
      actions.push(
        el("button", {
          type: "button",
          className: "task-action-btn",
          text: "归档",
          onClick: () => handleArchiveTask(task.id, true),
        })
      );
    }
    if (task.source === "custom") {
      actions.push(
        el("button", {
          type: "button",
          className: "task-action-btn danger",
          text: "删除",
          onClick: () => handleDeleteTask(task),
        })
      );
    }

    return el(
      "div",
      {
        className: `task-card${task.is_done ? " is-done" : ""}`,
        dataset: { id: task.id },
      },
      [
        checkBtn,
        el("div", { className: "task-body" }, [
          el("div", { className: "task-title-line" }, [
            el("span", { className: "task-title", text: task.title }),
            ...badges,
          ]),
          el("div", { className: "task-meta-line" }, metaParts),
          task.note && task.note.trim() ? el("div", { className: "task-note", text: task.note }) : null,
        ]),
        el("div", { className: "task-actions" }, actions),
      ]
    );
  }

  function renderTaskGroups() {
    const container = $("task-groups");
    container.textContent = "";

    document.querySelectorAll(".view-tab").forEach((tab) => {
      tab.classList.toggle("active", tab.dataset.view === ui.view);
    });

    const q = ui.search.trim().toLowerCase();
    const filtered = appState.tasks.filter((t) => {
      if (!isTaskVisibleBySettings(t)) return false;

      if (ui.view === "pending" && (t.archived || t.is_done)) return false;
      if (ui.view === "done" && (t.archived || !t.is_done)) return false;
      if (ui.view === "archived" && !t.archived) return false;

      if (ui.courseFilter === "custom_only" && t.source !== "custom") return false;
      if (ui.courseFilter !== "all" && ui.courseFilter !== "custom_only") {
        const course = appState.courses.find((c) => c.classroom_id === ui.courseFilter);
        const matchesId = t.course_id === ui.courseFilter;
        const matchesName = !t.course_id && course && t.course_name === course.course_name;
        if (!matchesId && !matchesName) return false;
      }

      if (ui.source !== "all" && t.source !== ui.source) return false;
      if (ui.category !== "all" && t.category !== ui.category) return false;
      if (!ui.showOverdue && !t.is_done && t.urgency === "overdue") return false;

      if (q) {
        const hay = `${t.course_name} ${t.title} ${t.note} ${t.category} ${t.platform_status}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    if (filtered.length === 0) {
      const emptyMsg =
        ui.view === "pending"
          ? "当前筛选条件下没有未完成的任务。你可以在上方直接添加线下任务，或点击「一键同步」刷新雨课堂。"
          : "当前筛选条件下没有记录。";
      container.appendChild(
        el("div", { className: "empty-state" }, [
          el("h3", { text: ui.view === "pending" ? "太棒了，待办已清零" : "暂无任务" }),
          el("p", { text: emptyMsg }),
        ])
      );
      return;
    }

    if (ui.view === "done" || ui.view === "archived") {
      const group = el("section", { className: "task-group" }, [
        el("div", { className: "task-group-header urgency-done" }, [
          el("span", { text: ui.view === "done" ? "已完成任务" : "已归档任务" }),
          el("span", { className: "task-group-count", text: `${filtered.length} 项` }),
        ]),
        ...filtered.map(buildTaskRow),
      ]);
      container.appendChild(group);
      return;
    }

    // Group pending tasks by urgency, then render done tasks at bottom when in "all" view
    const pendingList = filtered.filter((t) => !t.is_done);
    const doneList = filtered.filter((t) => t.is_done);

    for (const code of URGENCY_ORDER) {
      const bucket = pendingList.filter((t) => t.urgency === code);
      if (bucket.length === 0) continue;
      container.appendChild(
        el("section", { className: "task-group" }, [
          el("div", { className: `task-group-header urgency-${code}` }, [
            el("span", { text: URGENCY_LABELS[code] }),
            el("span", { className: "task-group-count", text: `${bucket.length} 项` }),
          ]),
          ...bucket.map(buildTaskRow),
        ])
      );
    }

    if (doneList.length > 0) {
      container.appendChild(
        el("section", { className: "task-group" }, [
          el("div", { className: "task-group-header urgency-done" }, [
            el("span", { text: "已完成" }),
            el("span", { className: "task-group-count", text: `${doneList.length} 项` }),
          ]),
          ...doneList.map(buildTaskRow),
        ])
      );
    }
  }

  function renderLogs() {
    const job = appState.sync_job;
    const drawer = $("log-drawer");
    const shouldShow =
      userOpenedLogs || (job.status === "running" && job.action !== "update:apply");
    drawer.classList.toggle("hidden", !shouldShow);
    $("log-status-dot").classList.toggle("running", job.status === "running");
    $("log-drawer-label").textContent =
      job.status === "running"
        ? `正在执行：${
            job.action === "login:yuketang"
              ? "雨课堂扫码登录"
              : job.action === "fetch:courses"
                ? "获取雨课堂课程列表"
                : job.action === "update:apply"
                  ? "下载并更新程序"
                  : "同步长江雨课堂"
          }`
        : "同步日志";
    const out = $("log-output");
    out.textContent = job.logs.length > 0 ? job.logs.join("\n") : "暂无运行日志。";
    out.scrollTop = out.scrollHeight;
  }

  function renderAll() {
    if (!appState) return;
    if (ui.courseFilter !== "all" && ui.courseFilter !== "custom_only") {
      const stillTracked = appState.courses.some(
        (c) => c.tracked && c.classroom_id === ui.courseFilter
      );
      if (!stillTracked) ui.courseFilter = "all";
    }
    renderHeaderAndStats();
    renderCourseSidebar();
    renderTaskGroups();
    renderLogs();
    if ($("courses-modal")?.classList.contains("open")) {
      renderCoursesModalStatus();
    }
  }

  async function refreshState() {
    try {
      const prevRunning = appState?.sync_job?.status === "running";
      const prevAction = appState?.sync_job?.action || "";
      const nextState = await api("/api/state");
      if (loadedAppVersion && nextState.app_version && loadedAppVersion !== nextState.app_version) {
        window.location.reload();
        return;
      }
      if (nextState.app_version) {
        loadedAppVersion = nextState.app_version;
      }
      appState = nextState;
      renderAll();

      if (!initialVersionCheckHandled && appState.app_version) {
        initialVersionCheckHandled = true;
        const lastSeen = String(appState.meta?.last_seen_version || "").trim();
        const hasExistingData =
          (Array.isArray(appState.courses) && appState.courses.length > 0) ||
          (Array.isArray(appState.tasks) && appState.tasks.length > 0) ||
          Boolean(appState.meta?.last_sync_at);
        if (!lastSeen) {
          if (hasExistingData) {
            openHelpModal("changelog", "legacy");
          } else {
            openHelpModal("guide", "");
          }
        } else if (lastSeen !== appState.app_version) {
          openHelpModal("changelog", lastSeen);
        }
      }

      if (
        startupUpdatePollCount < 2 &&
        appState.app_version &&
        !appState.update_info?.checked_at
      ) {
        startupUpdatePollCount += 1;
        const delayMs = startupUpdatePollCount === 1 ? 2200 : 3200;
        setTimeout(() => {
          if (appState && appState.sync_job.status === "idle" && !appState.update_info?.checked_at) {
            refreshState();
          }
        }, delayMs);
      }

      maybeAutoOpenUpdateModal();

      if (appState.update_info?.restarting) {
        startWaitingForUpdateRestart();
        return;
      }

      const nowRunning = appState.sync_job.status === "running";
      if (nowRunning && !pollTimer) {
        pollTimer = setInterval(refreshState, 1200);
      } else if (!nowRunning && pollTimer) {
        clearInterval(pollTimer);
        pollTimer = null;
        if (prevRunning) {
          const finishedAction = appState.sync_job.action || prevAction;
          if (finishedAction === "fetch:courses") {
            const validIds = new Set(appState.courses.map((c) => c.classroom_id));
            coursePickSelection = new Set(
              [...coursePickSelection].filter((cid) => validIds.has(cid))
            );
            if (appState.sync_job.last_error) {
              courseFetchError = appState.sync_job.last_error;
              showToast(appState.sync_job.last_error);
            } else {
              courseFetchError = "";
              showToast(`已获取 ${appState.courses.length} 门课程，请勾选需要同步的科目`);
            }
            if ($("courses-modal")?.classList.contains("open")) {
              renderCoursesModalList();
            }
          } else if (finishedAction === "update:apply") {
            stopUpdateProgressPolling();
            if (appState.sync_job.last_error) {
              renderUpdateModal();
              showToast(appState.sync_job.last_error);
            } else {
              startWaitingForUpdateRestart();
            }
          } else if (appState.sync_job.last_error) {
            showToast(appState.sync_job.last_error);
          } else if (finishedAction === "login:yuketang") {
            showToast("长江雨课堂登录成功，会话已保存");
          } else {
            showToast(appState.meta.last_sync_message || "同步已完成");
          }
        }
      }
    } catch (err) {
      if (isSelfUpdateRunning() && !awaitingUpdateRestart) {
        startWaitingForUpdateRestart();
        return;
      }
      console.error(err);
    }
  }

  async function handleToggleTask(taskId, done) {
    try {
      await api(`/api/tasks/${encodeURIComponent(taskId)}/toggle`, {
        method: "POST",
        body: { done },
      });
      await refreshState();
    } catch (err) {
      showToast(err.message);
    }
  }

  async function handleArchiveTask(taskId, archived) {
    try {
      await api(`/api/tasks/${encodeURIComponent(taskId)}`, {
        method: "PATCH",
        body: { archived },
      });
      showToast(archived ? "已移入已归档" : "已还原到待办");
      await refreshState();
    } catch (err) {
      showToast(err.message);
    }
  }

  async function handleDeleteTask(task) {
    const promptText =
      task.source === "custom"
        ? `确定永久删除自定义任务「${task.title}」吗？`
        : `确定忽略雨课堂任务「${task.title}」吗？（之后同步不会再出现，可在设置中恢复）`;
    if (!window.confirm(promptText)) return;
    try {
      const suffix = task.source === "yuketang" ? "?mode=ignore" : "";
      await api(`/api/tasks/${encodeURIComponent(task.id)}${suffix}`, { method: "DELETE" });
      showToast(task.source === "custom" ? "已删除任务" : "已忽略该任务，可在设置中恢复");
      closeModal("edit-modal");
      await refreshState();
    } catch (err) {
      showToast(err.message);
    }
  }

  function openEditModal(task) {
    const isYkt = task.source === "yuketang";
    $("edit-modal-title").textContent = isYkt ? "修改雨课堂任务时间 / 备注" : "编辑自定义任务";
    $("edit-task-id").value = task.id;
    $("edit-task-source").value = task.source;
    $("edit-title").value = task.title;
    $("edit-title").disabled = isYkt;
    $("edit-course-name").value = task.course_name;
    $("edit-course-name").disabled = isYkt;
    $("edit-category").value = task.category;
    $("edit-category").disabled = isYkt;
    editInitialDeadline = toDatetimeLocalValue(task.deadline_ts);
    editDeadlineDirty = false;
    $("edit-deadline").value = editInitialDeadline;
    $("edit-url").value = task.url || "";
    $("edit-url-field").classList.toggle("hidden", isYkt);
    $("edit-note").value = task.note || "";

    const resetBtn = $("edit-reset-deadline-btn");
    const hint = $("edit-platform-deadline-hint");
    if (isYkt) {
      resetBtn.classList.toggle("hidden", !task.custom_deadline_override);
      hint.textContent = `雨课堂原始截止时间：${task.platform_deadline_text || "无明确截止时间"}`;
      hint.classList.remove("hidden");
    } else {
      resetBtn.classList.add("hidden");
      hint.classList.add("hidden");
    }

    $("edit-archive-btn").textContent = task.archived ? "取消归档" : "归档";
    $("edit-delete-btn").textContent = isYkt ? "忽略此任务" : "永久删除";
    openModal("edit-modal");
  }

  function isFetchingCoursesNow() {
    return (
      appState?.sync_job?.status === "running" &&
      appState?.sync_job?.action === "fetch:courses"
    );
  }

  function renderCoursesModalStatus() {
    const statusBox = $("course-pick-status");
    const refreshBtn = $("btn-refresh-courses");
    const busy = appState?.sync_job?.status === "running";
    const fetching = isFetchingCoursesNow();

    if (refreshBtn) {
      refreshBtn.disabled = busy;
      refreshBtn.textContent = fetching ? "获取课程中..." : "刷新课程列表";
    }

    if (statusBox) {
      statusBox.textContent = "";
      if (fetching) {
        statusBox.className = "course-pick-status is-loading";
        statusBox.appendChild(
          el("span", {
            text: "正在从长江雨课堂获取课程列表（仅拉取课程名录，不扫描作业）... 若弹出 Edge 窗口请微信扫码登录。",
          })
        );
      } else if (courseFetchError) {
        statusBox.className = "course-pick-status is-error";
        statusBox.appendChild(el("span", { text: courseFetchError }));
        statusBox.appendChild(
          el("button", {
            type: "button",
            className: "btn btn-sm btn-secondary",
            text: "去登录雨课堂",
            onClick: () => {
              closeModal("courses-modal");
              triggerLogin();
            },
          })
        );
      } else {
        statusBox.className = "course-pick-status hidden";
      }
    }
    updateCoursePickSummary();
  }

  function updateCoursePickSummary() {
    const total = appState ? appState.courses.length : 0;
    const picked = appState
      ? appState.courses.filter((c) => coursePickSelection.has(c.classroom_id)).length
      : 0;
    $("course-pick-summary").textContent = `已选 ${picked} / ${total} 门科目`;
    const confirmBtn = $("btn-confirm-sync");
    if (confirmBtn) {
      const busy = appState?.sync_job?.status === "running";
      confirmBtn.disabled = busy || picked === 0;
      confirmBtn.textContent =
        picked > 0 ? `开始同步所选科目 (${picked} 门)` : "开始同步所选科目";
    }
  }

  function renderCoursesModalList() {
    renderCoursesModalStatus();
    const list = $("course-mgr-list");
    list.textContent = "";
    if (!appState.courses.length) {
      const emptyText = isFetchingCoursesNow()
        ? "正在读取雨课堂课程名录，请稍候..."
        : "还没有获取到雨课堂课程列表，请点击上方「刷新课程列表」获取（仅拉取名录，不会自动同步作业）。";
      list.appendChild(el("div", { className: "muted-text", text: emptyText }));
      updateCoursePickSummary();
      return;
    }
    const q = coursePickQuery.trim().toLowerCase();
    const visibleCourses = appState.courses.filter((c) => {
      if (!q) return true;
      return `${c.course_name} ${c.teacher_name || ""}`.toLowerCase().includes(q);
    });
    if (!visibleCourses.length) {
      list.appendChild(el("div", { className: "muted-text", text: "没有匹配搜索条件的科目。" }));
      updateCoursePickSummary();
      return;
    }
    for (const c of visibleCourses) {
      const checked = coursePickSelection.has(c.classroom_id);
      const neverSynced = !c.last_synced_at && c.hw_total === 0 && c.video_total === 0;
      const sub = [
        c.teacher_name ? `教师：${c.teacher_name}` : "",
        neverSynced
          ? "尚未同步"
          : `作业 ${c.hw_done}/${c.hw_total}`,
        neverSynced
          ? ""
          : c.pending_count > 0
            ? `未完成 ${c.pending_count}`
            : "无未完成",
        c.video_total > 0 ? `视频 ${c.video_done}/${c.video_total}` : "",
      ]
        .filter(Boolean)
        .join(" · ");

      const checkbox = el("input", {
        type: "checkbox",
        checked,
        onChange: (e) => {
          if (e.target.checked) coursePickSelection.add(c.classroom_id);
          else coursePickSelection.delete(c.classroom_id);
          row.classList.toggle("selected", e.target.checked);
          updateCoursePickSummary();
        },
      });
      const row = el(
        "label",
        {
          className: `course-pick-row${checked ? " selected" : ""}`,
          dataset: { cid: c.classroom_id },
        },
        [
          checkbox,
          el("div", { className: "mgr-row-info" }, [
            el("div", { className: "mgr-row-title", text: c.course_name }),
            el("div", { className: "mgr-row-sub", text: sub }),
          ]),
        ]
      );
      list.appendChild(row);
    }
    updateCoursePickSummary();
  }

  function openCoursesModal(mode = "manage", options = {}) {
    if (!appState) return;
    courseModalMode = mode === "sync" ? "sync" : "manage";
    syncForceVisible = Boolean(options.visible);
    courseFetchError = "";
    coursePickSelection = new Set(
      appState.courses.filter((c) => c.tracked).map((c) => c.classroom_id)
    );
    coursePickQuery = "";
    $("course-pick-search").value = "";

    const isSync = courseModalMode === "sync";
    $("courses-modal-title").textContent = isSync ? "选择要同步的科目" : "选择需要统计的科目";
    $("courses-modal-desc").textContent = isSync
      ? "勾选本次需要从雨课堂同步作业和进度的科目（新课程默认全不选）；未勾选的科目不会扫描，也不会拖慢同步。"
      : "勾选需要纳入待办清单、顶部统计、完成率与自动同步的科目；取消勾选的科目会暂时隐藏且不再拖慢同步，随时可重新勾回。";
    $("btn-save-courses").classList.toggle("hidden", isSync);
    $("btn-confirm-sync").classList.toggle("hidden", !isSync);
    $("sync-update-tracked-wrap").classList.toggle("hidden", !isSync);
    $("sync-update-tracked").checked = true;

    renderCoursesModalList();
    openModal("courses-modal");

    if (isSync && appState.courses.length === 0 && appState.sync_job.status !== "running") {
      triggerFetchCourses(syncForceVisible);
    }
  }

  function renderIgnoredList() {
    const ignList = $("ignored-list");
    ignList.textContent = "";
    if (!appState.ignored_tasks.length) {
      ignList.appendChild(el("div", { className: "muted-text", text: "当前没有已忽略的任务。" }));
    } else {
      for (const t of appState.ignored_tasks) {
        ignList.appendChild(
          el("div", { className: "mgr-row" }, [
            el("div", { className: "mgr-row-info" }, [
              el("div", { className: "mgr-row-title", text: t.title }),
              el("div", { className: "mgr-row-sub", text: `${t.course_name} · ${t.category}` }),
            ]),
            el("button", {
              type: "button",
              className: "btn btn-sm btn-secondary",
              text: "恢复",
              onClick: async () => {
                await api(`/api/ignored/${encodeURIComponent(t.id)}/restore`, { method: "POST" });
                showToast("已恢复任务");
                await refreshState();
                renderIgnoredList();
              },
            }),
          ])
        );
      }
    }
  }

  function openSettingsModal() {
    const cfg = appState.config;
    $("cfg-base-url").value = cfg.yuketang_base_url || "https://changjiang.yuketang.cn";
    $("cfg-headless-sync").checked = Boolean(cfg.headless_sync);
    $("cfg-include-video").checked = Boolean(cfg.include_video_tasks);
    $("cfg-include-exams").checked = Boolean(cfg.include_exams);
    $("cfg-include-archived-courses").checked = Boolean(cfg.include_archived_courses);
    $("cfg-auto-startup").checked = Boolean(cfg.auto_sync_on_startup);
    $("cfg-auto-interval").value = String(cfg.auto_sync_interval_minutes || 0);
    $("cfg-todo-path").textContent = appState.todo_md_path || "data/todo.md";
    renderIgnoredList();
    openModal("settings-modal");
  }

  async function triggerLogin() {
    try {
      userOpenedLogs = true;
      await api("/api/login", { method: "POST", body: {} });
      await refreshState();
    } catch (err) {
      showToast(err.message);
    }
  }

  async function triggerFetchCourses(visible = false) {
    try {
      courseFetchError = "";
      await api("/api/courses/fetch", { method: "POST", body: { visible } });
      await refreshState();
      if (
        appState?.sync_job?.status === "idle" &&
        appState?.sync_job?.action === "fetch:courses"
      ) {
        if (appState.sync_job.last_error) {
          courseFetchError = appState.sync_job.last_error;
        } else {
          const validIds = new Set(appState.courses.map((c) => c.classroom_id));
          coursePickSelection = new Set(
            [...coursePickSelection].filter((cid) => validIds.has(cid))
          );
          showToast(`已获取 ${appState.courses.length} 门课程，请勾选需要同步的科目`);
        }
      }
      if ($("courses-modal")?.classList.contains("open")) {
        renderCoursesModalList();
      }
    } catch (err) {
      courseFetchError = err.message;
      if ($("courses-modal")?.classList.contains("open")) {
        renderCoursesModalStatus();
      }
      showToast(err.message);
    }
  }

  async function triggerSync(visible = false, courseIds = null, updateTracked = true) {
    try {
      userOpenedLogs = true;
      const body = { visible };
      if (Array.isArray(courseIds)) {
        body.course_ids = courseIds;
        body.update_tracked = Boolean(updateTracked);
      }
      await api("/api/sync", { method: "POST", body });
      await refreshState();
    } catch (err) {
      showToast(err.message);
    }
  }

  function bindEvents() {
    $("btn-login").addEventListener("click", triggerLogin);
    $("btn-banner-relogin").addEventListener("click", triggerLogin);
    $("btn-sync").addEventListener("click", () => openCoursesModal("sync", { visible: false }));
    $("btn-sync-visible").addEventListener("click", () => openCoursesModal("sync", { visible: true }));
    $("btn-logs").addEventListener("click", () => {
      userOpenedLogs = !userOpenedLogs;
      renderLogs();
    });
    $("btn-close-logs").addEventListener("click", () => {
      userOpenedLogs = false;
      $("log-drawer").classList.add("hidden");
    });
    $("btn-topbar-update").addEventListener("click", () => handleCheckUpdate(true));
    $("btn-help").addEventListener("click", () => openHelpModal("guide", ""));
    document.querySelectorAll(".help-tab").forEach((btn) => {
      btn.addEventListener("click", () => switchHelpTab(btn.dataset.helpTab));
    });
    $("btn-check-update").addEventListener("click", () => handleCheckUpdate(false));
    $("btn-update-notes").addEventListener("click", openUpdateModal);
    $("btn-update-apply").addEventListener("click", triggerSelfUpdate);
    $("btn-update-modal-apply").addEventListener("click", triggerSelfUpdate);
    $("btn-update-modal-later").addEventListener("click", () => {
      updateModalAutoShown = true;
      closeModal("update-modal");
    });
    $("btn-update-dismiss").addEventListener("click", () => {
      updateBannerDismissed = true;
      renderUpdateBanner();
    });
    $("btn-settings").addEventListener("click", openSettingsModal);
    $("btn-manage-courses").addEventListener("click", () => openCoursesModal("manage"));
    $("btn-top-pick-courses").addEventListener("click", () => openCoursesModal("manage"));
    $("btn-refresh-courses").addEventListener("click", () => triggerFetchCourses(syncForceVisible));

    $("course-pick-search").addEventListener("input", (e) => {
      coursePickQuery = e.target.value;
      renderCoursesModalList();
    });
    $("btn-pick-all").addEventListener("click", () => {
      coursePickSelection = new Set(appState.courses.map((c) => c.classroom_id));
      renderCoursesModalList();
    });
    $("btn-pick-none").addEventListener("click", () => {
      coursePickSelection = new Set();
      renderCoursesModalList();
    });
    $("btn-pick-pending").addEventListener("click", () => {
      coursePickSelection = new Set(
        appState.courses.filter((c) => c.pending_count > 0).map((c) => c.classroom_id)
      );
      renderCoursesModalList();
    });
    $("btn-pick-recent").addEventListener("click", () => {
      const cutoff = Math.floor(Date.now() / 1000) - 180 * 86400;
      coursePickSelection = new Set(
        appState.courses
          .filter((c) => !c.last_activity_ts || c.last_activity_ts >= cutoff)
          .map((c) => c.classroom_id)
      );
      renderCoursesModalList();
    });
    $("btn-save-courses").addEventListener("click", async () => {
      try {
        const res = await api("/api/courses/tracked", {
          method: "POST",
          body: { tracked_ids: Array.from(coursePickSelection) },
        });
        await refreshState();
        closeModal("courses-modal");
        showToast(`已更新统计科目：已选 ${res.tracked_count} / ${res.total_count} 门`);
      } catch (err) {
        showToast(err.message);
      }
    });
    $("btn-confirm-sync").addEventListener("click", async () => {
      const selectedIds = Array.from(coursePickSelection);
      if (selectedIds.length === 0) {
        showToast("请至少勾选一门要同步的科目");
        return;
      }
      const updateTracked = $("sync-update-tracked").checked;
      closeModal("courses-modal");
      await triggerSync(syncForceVisible, selectedIds, updateTracked);
    });

    $("btn-shutdown").addEventListener("click", async () => {
      if (!window.confirm("确定关闭本地雨课堂待办后台服务吗？")) return;
      try {
        await api("/api/shutdown", { method: "POST", body: {} });
        document.body.textContent = "本地服务已安全关闭，现在可以关闭此窗口。";
        document.body.style.padding = "40px";
        document.body.style.textAlign = "center";
        window.close();
      } catch (err) {
        showToast(err.message);
      }
    });

    document.querySelectorAll(".scope-item").forEach((btn) => {
      btn.addEventListener("click", () => {
        ui.courseFilter = btn.dataset.courseFilter;
        renderAll();
      });
    });

    document.querySelectorAll(".view-tab").forEach((tab) => {
      tab.addEventListener("click", () => {
        ui.view = tab.dataset.view;
        renderTaskGroups();
      });
    });

    $("filter-source").addEventListener("change", (e) => {
      ui.source = e.target.value;
      renderTaskGroups();
    });
    $("filter-category").addEventListener("change", (e) => {
      ui.category = e.target.value;
      renderTaskGroups();
    });
    $("filter-search").addEventListener("input", (e) => {
      ui.search = e.target.value;
      renderTaskGroups();
    });
    $("filter-show-overdue").addEventListener("change", (e) => {
      ui.showOverdue = e.target.checked;
      renderTaskGroups();
    });
    $("filter-show-video").addEventListener("change", async (e) => {
      try {
        await api("/api/config", {
          method: "POST",
          body: { include_video_tasks: e.target.checked },
        });
        await refreshState();
      } catch (err) {
        showToast(err.message);
      }
    });

    $("quick-title").addEventListener("input", () => {
      updateQuickAutoDeadlinePreview();
    });
    $("quick-deadline").addEventListener("input", () => {
      quickDeadlineManual = true;
      quickAutoMatched = false;
      $("quick-auto-deadline-hint").classList.add("hidden");
    });
    $("quick-deadline").addEventListener("change", () => {
      quickDeadlineManual = true;
      quickAutoMatched = false;
      $("quick-auto-deadline-hint").classList.add("hidden");
    });
    $("btn-clear-auto-deadline").addEventListener("click", () => {
      $("quick-deadline").value = "";
      $("quick-auto-deadline-hint").classList.add("hidden");
      quickDeadlineManual = false;
      quickAutoMatched = false;
      quickUserClearedAuto = true;
    });

    $("quick-add-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const title = $("quick-title").value.trim();
      if (!title) return;
      const cid = $("quick-course").value;
      const category = $("quick-category").value;
      const deadline = $("quick-deadline").value;
      try {
        await api("/api/tasks", {
          method: "POST",
          body: {
            title,
            course_id: cid,
            course_name: cid ? "" : "其他任务",
            category,
            deadline,
            auto_parse_deadline: !quickUserClearedAuto,
          },
        });
        $("quick-title").value = "";
        $("quick-deadline").value = "";
        $("quick-auto-deadline-hint").classList.add("hidden");
        quickDeadlineManual = false;
        quickAutoMatched = false;
        quickUserClearedAuto = false;
        showToast("已添加自定义任务");
        await refreshState();
      } catch (err) {
        showToast(err.message);
      }
    });

    $("edit-deadline").addEventListener("input", () => {
      editDeadlineDirty = true;
    });
    $("edit-deadline").addEventListener("change", () => {
      editDeadlineDirty = true;
    });

    $("edit-clear-deadline-btn").addEventListener("click", () => {
      $("edit-deadline").value = "";
      editDeadlineDirty = true;
    });

    $("edit-reset-deadline-btn").addEventListener("click", async () => {
      const id = $("edit-task-id").value;
      try {
        await api(`/api/tasks/${encodeURIComponent(id)}`, {
          method: "PATCH",
          body: { reset_deadline: true },
        });
        await refreshState();
        closeModal("edit-modal");
        showToast("已恢复为雨课堂原始截止时间");
      } catch (err) {
        showToast(err.message);
      }
    });

    $("edit-archive-btn").addEventListener("click", async () => {
      const id = $("edit-task-id").value;
      const task = appState.tasks.find((t) => t.id === id);
      if (!task) return;
      await handleArchiveTask(id, !task.archived);
      closeModal("edit-modal");
    });

    $("edit-delete-btn").addEventListener("click", async () => {
      const id = $("edit-task-id").value;
      const task = appState.tasks.find((t) => t.id === id);
      if (task) await handleDeleteTask(task);
    });

    $("edit-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const id = $("edit-task-id").value;
      const source = $("edit-task-source").value;
      const currentDeadline = $("edit-deadline").value;
      const body = {
        note: $("edit-note").value,
      };
      if (source === "custom") {
        body.title = $("edit-title").value.trim();
        body.course_name = $("edit-course-name").value.trim() || "其他任务";
        body.category = $("edit-category").value;
        body.url = $("edit-url").value.trim();
        body.deadline = currentDeadline;
      } else if (editDeadlineDirty || currentDeadline !== editInitialDeadline) {
        body.deadline = currentDeadline;
      }
      try {
        await api(`/api/tasks/${encodeURIComponent(id)}`, { method: "PATCH", body });
        await refreshState();
        closeModal("edit-modal");
        showToast("修改已保存");
      } catch (err) {
        showToast(err.message);
      }
    });

    $("settings-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await api("/api/config", {
          method: "POST",
          body: {
            yuketang_base_url: $("cfg-base-url").value.trim(),
            headless_sync: $("cfg-headless-sync").checked,
            include_video_tasks: $("cfg-include-video").checked,
            include_exams: $("cfg-include-exams").checked,
            include_archived_courses: $("cfg-include-archived-courses").checked,
            auto_sync_on_startup: $("cfg-auto-startup").checked,
            auto_sync_interval_minutes: Number($("cfg-auto-interval").value || 0),
          },
        });
        await refreshState();
        closeModal("settings-modal");
        showToast("设置已保存");
      } catch (err) {
        showToast(err.message);
      }
    });

    $("btn-archive-done").addEventListener("click", async () => {
      try {
        const res = await api("/api/tasks/archive-completed", { method: "POST", body: {} });
        showToast(res.archived_count > 0 ? `已归档 ${res.archived_count} 项已完成任务` : "当前没有可归档的已完成任务");
        await refreshState();
      } catch (err) {
        showToast(err.message);
      }
    });

    $("btn-copy-md").addEventListener("click", async () => {
      try {
        const resp = await fetch("/api/export?format=markdown&include_done=1");
        const text = await resp.text();
        await navigator.clipboard.writeText(text);
        showToast("已复制 Markdown 待办清单到剪贴板");
      } catch {
        showToast("复制失败，请使用右侧导出按钮下载 .md 文件");
      }
    });

    $("btn-export-toggle").addEventListener("click", (e) => {
      e.stopPropagation();
      $("export-menu").classList.toggle("hidden");
    });
    document.addEventListener("click", () => $("export-menu").classList.add("hidden"));

    document.querySelectorAll(".modal-close").forEach((btn) => {
      btn.addEventListener("click", () => closeModal(btn.dataset.close));
    });
    document.querySelectorAll(".modal-backdrop").forEach((backdrop) => {
      backdrop.addEventListener("click", (e) => {
        if (e.target === backdrop) closeModal(backdrop.id);
      });
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        document.querySelectorAll(".modal-backdrop.open").forEach((m) => closeModal(m.id));
      }
    });
  }

  bindEvents();
  refreshState();
  // Live countdown refresh every 60 seconds
  setInterval(() => {
    if (appState && appState.sync_job.status === "idle") refreshState();
  }, 60000);
})();
