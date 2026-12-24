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
      throw new Error(data.error || `请求失败 (${resp.status})`);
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

  function openModal(id) {
    const m = $(id);
    if (!m) return;
    m.classList.add("open");
    m.setAttribute("aria-hidden", "false");
  }

  function closeModal(id) {
    const m = $(id);
    if (!m) return;
    m.classList.remove("open");
    m.setAttribute("aria-hidden", "true");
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
    $("btn-sync").disabled = busy;
    $("btn-sync").textContent = busy ? "同步中..." : "一键同步";

    $("auth-banner").classList.toggle("hidden", !meta.auth_expired);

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
    if (Array.isArray(meta.warnings) && meta.warnings.length > 0) {
      warnStrip.textContent = `同步提示：${meta.warnings.join("；")}`;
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
    const shouldShow = userOpenedLogs || job.status === "running";
    drawer.classList.toggle("hidden", !shouldShow);
    $("log-status-dot").classList.toggle("running", job.status === "running");
    $("log-drawer-label").textContent =
      job.status === "running"
        ? `正在执行：${job.action === "login:yuketang" ? "雨课堂扫码登录" : "同步长江雨课堂"}`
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
  }

  async function refreshState() {
    try {
      const prevRunning = appState?.sync_job?.status === "running";
      appState = await api("/api/state");
      renderAll();
      const nowRunning = appState.sync_job.status === "running";
      if (nowRunning && !pollTimer) {
        pollTimer = setInterval(refreshState, 1200);
      } else if (!nowRunning && pollTimer) {
        clearInterval(pollTimer);
        pollTimer = null;
        if (prevRunning) {
          if (appState.sync_job.last_error) {
            showToast(appState.sync_job.last_error);
          } else if (appState.sync_job.action === "login:yuketang") {
            showToast("长江雨课堂登录成功，会话已保存");
          } else {
            showToast(appState.meta.last_sync_message || "同步已完成");
          }
        }
      }
    } catch (err) {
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

  function updateCoursePickSummary() {
    const total = appState ? appState.courses.length : 0;
    const picked = appState
      ? appState.courses.filter((c) => coursePickSelection.has(c.classroom_id)).length
      : 0;
    $("course-pick-summary").textContent = `已选 ${picked} / ${total} 门科目`;
  }

  function renderCoursesModalList() {
    const list = $("course-mgr-list");
    list.textContent = "";
    if (!appState.courses.length) {
      list.appendChild(el("div", { className: "muted-text", text: "还没有同步到任何科目，请先点击「一键同步」。" }));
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
      const sub = [
        c.teacher_name ? `教师：${c.teacher_name}` : "",
        `作业 ${c.hw_done}/${c.hw_total}`,
        c.pending_count > 0 ? `未完成 ${c.pending_count}` : "无未完成",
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

  function openCoursesModal() {
    coursePickSelection = new Set(
      appState.courses.filter((c) => c.tracked).map((c) => c.classroom_id)
    );
    coursePickQuery = "";
    $("course-pick-search").value = "";
    renderCoursesModalList();
    openModal("courses-modal");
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

  async function triggerSync(visible = false) {
    try {
      userOpenedLogs = true;
      await api("/api/sync", { method: "POST", body: { visible } });
      await refreshState();
    } catch (err) {
      showToast(err.message);
    }
  }

  function bindEvents() {
    $("btn-login").addEventListener("click", triggerLogin);
    $("btn-banner-relogin").addEventListener("click", triggerLogin);
    $("btn-sync").addEventListener("click", () => triggerSync(false));
    $("btn-sync-visible").addEventListener("click", () => triggerSync(true));
    $("btn-logs").addEventListener("click", () => {
      userOpenedLogs = !userOpenedLogs;
      renderLogs();
    });
    $("btn-close-logs").addEventListener("click", () => {
      userOpenedLogs = false;
      $("log-drawer").classList.add("hidden");
    });
    $("btn-help").addEventListener("click", () => openModal("help-modal"));
    $("btn-settings").addEventListener("click", openSettingsModal);
    $("btn-manage-courses").addEventListener("click", openCoursesModal);
    $("btn-top-pick-courses").addEventListener("click", openCoursesModal);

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
        showToast(`已更新统计科目：已选 ${res.tracked_count} / ${res.total_count} 门`);
        closeModal("courses-modal");
        await refreshState();
      } catch (err) {
        showToast(err.message);
      }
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
          },
        });
        $("quick-title").value = "";
        $("quick-deadline").value = "";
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
        showToast("已恢复为雨课堂原始截止时间");
        closeModal("edit-modal");
        await refreshState();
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
        showToast("修改已保存");
        closeModal("edit-modal");
        await refreshState();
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
        showToast("设置已保存");
        closeModal("settings-modal");
        await refreshState();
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
