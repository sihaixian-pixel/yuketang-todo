# 长江雨课堂学习待办看板（Yuketang To-Do）设计文档

> 日期：2026-12-24  
> 目标项目目录：`C:\Users\sinzhilin\.gemini\antigravity\scratch\yuketang-todo`  
> 说明：已通过内部工程评审并补全状态机、去重、往期课程过滤、进度口径与后台同步异常处理规则；文档中已区分「用户确认的需求」与「设计方默认决策」。

---

## 1. 背景与目标（Intent & Why）

参考开源项目 `DXY-5201314/homework-tracker`（MIT 协议），构建一个专精**长江雨课堂**（默认 `https://changjiang.yuketang.cn`）的 Windows 本地学习待办工具，补齐原项目的四个核心缺口：

1. **提取即待办**：同步出的课程任务直接转成统一的可勾选待办清单，按截止时间紧迫度分组，同时自动维护一份标准 Markdown 待办文件（`data/todo.md`，使用 `- [ ]` / `- [x]`）。
2. **读取课程完成情况**：同步每门课的完整任务状态（含已完成与未完成）及可选视频/章节进度，直观展示各门课的完成率。
3. **提交后自动打勾完成**：在雨课堂提交作业后，重新同步时自动将该待办勾选完成并保留记录与完成时间，不再像原项目那样直接丢弃已提交项。
4. **支持手动添加校外/线下任务**：随时手动新增雨课堂里没有的任务（如微信群/课堂布置的纸质作业、实验报告、复习计划），与雨课堂任务同屏管理、统一勾选和导出。

---

## 2. 范围界定（Goals / Non-Goals / Anti-Goals）

### Goals（本版本必须实现）
- **独立本地桌面/网页应用**：Python 本地服务 + Playwright 复用本机 Microsoft Edge 持久登录态；双击脚本或桌面快捷方式以 Edge 无黑窗独立应用窗口打开，也可直接在浏览器访问 `http://127.0.0.1:8770`。
- **长江雨课堂全量状态同步**：默认对接 `https://changjiang.yuketang.cn`（设置可修改域名），扫描所跟踪课程的作业、测验、考试（以及可选视频/课件）及其真实提交状态。
- **自动打勾 + 课程进度面板**：平台提交后同步自动打勾并标明「雨课堂已提交」；侧栏实时呈现各课程进度条与未完成数。
- **手动任务完整 CRUD**：支持顶部极速新建与完整弹窗编辑（标题、关联课程或自定义分类、类型、截止时间、链接、备注、勾选/删除）。
- **实时 Markdown 待办文件与多格式导出**：每次同步或任务改动后自动重写 `data/todo.md`，并提供一键复制 Markdown 及导出 `.md` / `.csv`（UTF-8 BOM）/ `.json`。

### Non-Goals（本版本不做）
- 不接入智慧树、超星学习通等其他平台（采集器保持模块化接口，便于未来扩展）。
- 不做云端账号、公网访问或跨设备同步（仅监听 `127.0.0.1`）。
- 不做自动答题、自动提交、刷课或绕过验证码/风控（对雨课堂严格只读）。
- 本阶段不强制打包 `.exe`（使用本机已有 Python 3.13 + `uv` + 无黑窗一键启动脚本与桌面快捷方式，路径结构保持兼容后续 PyInstaller 打包）。

### Anti-Goals（绝不可接受的失败行为）
- 重新同步雨课堂时清空、覆写手动任务，或抹掉用户对同步任务填写的备注。
- 平台已提交的任务在同步后静默消失，而非转为已勾选保留记录。
- 往期旧学期课程或单门课接口差异导致整次同步极慢、限流或崩溃。
- 在 `todo.md`、导出文件或诊断快照中泄露 Cookie / Token / Session 等凭据。

---

## 3. 约束条件（Constraints）

- **环境**：Windows 10/11（64 位），已安装 Python 3.13、`uv`、Microsoft Edge。
- **安全与合规**：所有雨课堂登录操作由用户在可见 Edge 窗口中本人扫码完成；只读采集，不绕过任何平台安全校验。
- **本地隔离**：HTTP 服务仅监听 `127.0.0.1`（默认端口 `8770`，可配置），全部数据保存在项目目录 `data/` 下。

---

## 4. 方案对比与选型（Approaches）

| 方案 | 形态 | 优点 | 缺点 | 结论 |
|---|---|---|---|---|
| **方案 A（已选）** | 独立本地桌面/网页待办应用（Python + Playwright Edge + 本地 Web UI + 自动维护 `todo.md`） | 与参考工具体验一致、独立干净、隐私全在本机、可视化课程进度与快捷加任务顺手、同时产出标准 Markdown 待办 | 仅电脑本地使用 | **采用** |
| 方案 B | 集成进现有 `study-hub` 并同步至平板 | 讲义与待办合一、平板可看 | 引入 Playwright 依赖和双端冲突合并复杂度，与讲义系统耦合 | 放弃 |
| 方案 C | 纯命令行脚本 + 本地 `todo.md` | 最轻、无界面成本 | 无课程进度条、倒计时筛选和快捷表单 | 放弃 |

---

## 5. 用户已确认项 vs 设计方默认决策（经工程评审补全）

### 用户明确确认的部分
1. **形态**：本地网页或独立应用均可 -> 采用方案 A。
2. **平台与域名**：只做雨课堂，默认 `https://changjiang.yuketang.cn`（设置中可改）。
3. **核心能力**：提取后自动转待办格式可打勾、读取课程完成情况、提交后自动打勾完成、支持手动添加雨课堂外任务。
4. **手动修改读取到的截止时间**：雨课堂同步下来的任务允许用户手动修改截止时间（或清空截止时间），且后续再次同步时**保留用户手动修改的时间不被平台数据覆盖**，同时在编辑弹窗中提供一键「恢复平台原时间」。

### 设计方默认决策（审阅时如有异议可直接提出调整）

1. **【采集与详情按需补全】**：优先通过课程列表 + 学习日志 + MOOC 章节/进度接口批量读取；仅当某条**尚未在本地标记 `platform_done=true`** 的任务缺少截止时间或完成状态不明确时，才按条目节流（间隔 0.2s、单次同步设上限 30 条）请求详情补全，已完成的旧条目直接跳过详情请求，避免大量重复请求触发限流。单条或单接口失败均优雅降级，并输出脱敏快照 `data/debug/yuketang_raw.json`，首次实测后即可按真实字段微调。
2. **【活动类型归类与跨层去重】**：
   - 默认纳入待办主列表：`作业`、`测验`（含带计分/题目信息的随堂测与互评）、`考试`、带习题的雨课件任务。
   - 默认归为 `视频/课件`：纯视频与普通课件（不进入默认作业待办，见第 6 条）。
   - 直接忽略：纯公告/通知、无作答属性的课堂记录。
   - **权威来源与去重主键**：`logs/learn` 作为作业/测验/考试主来源；`mooc-api` 的 `chapter`/`schedule` 作为视频/章节主来源，并对匹配到的作业节点（`leaf_type=6`）按 `(classroom_id, raw_id)` 或 `(classroom_id, normalized_title)` 合并补全进度而不重复建卡；DOM 兜底仅在某门课 API 返回 0 条数据时触发，且优先按 `(classroom_id, normalized_title)` 匹配已有本地任务，避免重复条目或误标缺失。
3. **【往期未归档课程管理】**：由于老师常不归档往期课程，每门课程记录 `tracked` 开关（新发现的平台未归档课默认 `true`）。侧栏/课程管理支持一键隐藏旧学期课程（`tracked=false`），并提供「一键隐藏 180 天内无活动的往期课」快捷操作；隐藏后的课程在后续同步时直接跳过，其历史任务从主列表和统计中隐藏但保留在本地，随时可重新开启。
4. **【课程进度与顶部统计口径（实时派生）】**：
   - 所有统计均由 `tasks` 实时派生（不在 `courses` 中存易过期的旧计数器）。
   - **侧栏单课进度条**：统计该课程所有未忽略的**雨课堂作业/测验/考试**完成率（`is_done / total`），且**包含已归档的已完成项**，确保归档旧任务不会让进度条倒退；若该课存在视频/MOOC 章节数据，在进度条下方以副行展示 `视频 X/Y (Z%)`；卡片右侧红/蓝角标展示该课当前**未完成待办总数（含关联到该课的手动任务）**。
   - 当单次 `logs/learn` 触及翻页上限时，历史已入库的已完成任务仍保留在本地并参与统计，不会丢失。
5. **【自动打勾状态机与手动覆盖】**：
   - 每条雨课堂任务同时维护 `platform_done`（平台真实状态）和 `manual_done`（用户手动覆盖，`null` 为跟随平台）。
   - 当同步观测到 `platform_done` 从 `false` 变为 `true` 时，自动清空 `manual_done` 覆盖，将任务置为已完成（`is_done=true`、`done_source="platform"`、`completed_at=同步时间`）。
   - 平台尚未提交时，用户可手动勾选（标为「手动勾选」）或取消；若平台已提交后用户特意手动取消勾选（如准备复习重做），则尊重该手动取消直到手动勾回。
   - 若某条先前记录的未完成任务在对应已跟踪课程正常扫完后不再出现，不删除也不武断标为已提交，而是置 `missing_on_platform=true` 显示「平台未再出现」提示，由用户勾选完成或归档/忽略。
6. **【视频/课件入待办开关的非破坏性过滤】**：采集阶段始终将同步到的视频/课件记录入库（用于课程视频进度统计），设置项 `include_video_tasks`（默认 `false`）仅作为视图、统计和 `todo.md` 渲染层的过滤器。开启/关闭立刻生效、无需重扫、绝不删除用户写过的备注，也不会触发「平台未再出现」误报；开启时未看视频进入待办，已看视频默认收纳在折叠的「已完成」区。
7. **【删除、归档与忽略的可逆语义】**：
   - **手动任务**：支持「归档」（可恢复）和「永久删除」。
   - **雨课堂任务**：不提供会导致下次同步复活的裸删除，而是提供「归档」（隐藏出主列表和 `todo.md`，保留历史并继续计入课程进度，可在「已归档」视图随时还原）和「忽略」（写入 `state.ignored_ids`，未来同步跳过且不计入进度，可在「设置 → 已忽略任务」中恢复）。
8. **【手动同步 vs 后台同步的登录失效策略】**：
   - **手动点击「一键同步」**：开启 `interactive_fallback=true`——若配置了无头同步（默认 `true`），先静默复用本地登录态；仅当登录失效时自动弹出可见 Edge 窗口引导微信扫码并继续完成同步。
   - **启动自动同步 / 后台定时刷新**（默认关闭，可在设置开启 15/30/60 分钟）：强制 `interactive_fallback=false`——登录失效时绝不突然弹窗打断工作，而是静默记为 `auth_expired=true`、在看板顶部显示醒目的「雨课堂登录已过期，请点击重新登录」提示条并自动暂停定时轮询，直至用户重新登录。
9. **【`data/todo.md` 单向自动生成】**：以 `data/state.json` 为唯一数据源，每次同步或界面增删改勾后自动重写 `data/todo.md`（标准 `- [ ]` / `- [x]` 按紧迫度分组），避免双向解析手改 Markdown 引起冲突。

---

## 6. 系统架构与核心设计

### 6.1 目录结构
```text
yuketang-todo/
├── pyproject.toml
├── config.json                     # 默认配置（端口 8770、长江雨课堂域名、同步选项等）
├── 启动雨课堂待办.bat               # 启动脚本（已有服务直接弹窗口，否则启动本地服务并开窗口）
├── 创建桌面快捷方式.ps1             # 一键在桌面创建无黑窗独立应用快捷方式
├── src/yuketang_todo/
│   ├── __init__.py
│   ├── cli.py                      # 入口：serve / sync / login / check-browser
│   ├── models.py                   # TaskItem / CourseMeta / 紧迫度排序 / 统计派生 / Markdown & CSV 渲染
│   ├── storage.py                  # state.json & config.json 原子读写、自动写 todo.md、脱敏 debug
│   ├── browser.py                  # Playwright 持久 Edge 上下文（浏览器互斥锁、headless + 失效回退）
│   ├── collector_yuketang.py       # 多层级采集器（课程列表 -> 学习日志 -> MOOC 章节进度 -> 按需详情 -> DOM 兜底）
│   ├── sync_engine.py              # 增量合并、状态机自动打勾、跨层去重、忽略/隐藏课程过滤
│   ├── server.py                   # 127.0.0.1 ThreadingHTTPServer + REST API + 定时刷新调度器
│   └── static/
│       ├── index.html
│       ├── styles.css
│       └── app.js
├── tests/
│   ├── test_models.py
│   ├── test_collector_yuketang.py
│   ├── test_sync_engine.py
│   └── test_server_api.py
└── data/                           # 本地运行时目录（.gitignore 排除）
    ├── state.json                  # 唯一数据源：courses / tasks / ignored_ids / meta
    ├── todo.md                     # 自动维护的标准 Markdown 待办
    ├── browser_profile/            # Edge 持久会话
    └── debug/
        └── yuketang_raw.json       # 已脱敏抓取诊断快照
```

### 6.2 雨课堂多层级采集链路
在复用同源 Cookie 的 Playwright Edge 上下文中（兼容 `xtbz: ykt` / `cloud` 请求头）：

1. **课程列表**：`GET /v2/api/web/courses/list?identity=2` -> 解析在修课程元数据；过滤掉用户标记 `tracked=false` 的隐藏课程。
2. **课程学习日志（主来源）**：对每门跟踪课程分页调用 `GET /v2/api/web/logs/learn/{classroom_id}?actype=-1&page={p}&offset=20&sort=-1`（按 `has_more` 翻页，上限 30 页），同时提取已完成与未完成活动。
3. **MOOC 章节树与进度补全（尽力增强）**：探测 `GET /v2/api/web/classrooms/{cid}?role=5` 获取 `course_sign` / `uv_id` / `course_id`；若存在 MOOC 章节，继续请求 `/mooc-api/v1/lms/learn/course/chapter` 与 `/mooc-api/v1/lms/learn/course/schedule` 读取 `leaf_schedules`，提取视频/课件完成数并与对应作业节点去重合并；无 MOOC 章节时静默跳过。
4. **按需条目详情补全**：仅针对未缓存为 `platform_done=true` 且状态/截止时间不明确的少数条目，按节流上限补查详情。
5. **DOM 兜底**：仅当某门跟踪课程 API 返回 0 条数据时访问 `/v2/web/studentLog/{cid}` 拦截响应并解析页面卡片。

### 6.3 核心数据 Schema（`data/state.json`）

```json
{
  "version": 1,
  "courses": {
    "123456": {
      "classroom_id": "123456",
      "course_name": "有机化学",
      "teacher_name": "张老师",
      "url": "https://changjiang.yuketang.cn/v2/web/studentLog/123456",
      "tracked": true,
      "platform_archived": false,
      "mooc_video_done": 9,
      "mooc_video_total": 12,
      "last_activity_ts": 1798300000,
      "last_synced_at": "2026-12-24T21:10:00+08:00"
    }
  },
  "tasks": [
    {
      "id": "ykt:a1b2c3d4e5f67890",
      "source": "yuketang",
      "course_id": "123456",
      "course_name": "有机化学",
      "raw_id": "998877",
      "title": "第 5 章课后作业",
      "category": "作业",
      "deadline_ts": 1798387140,
      "deadline_text": "2026-12-27 23:59",
      "platform_deadline_ts": 1798387140,
      "platform_deadline_text": "2026-12-27 23:59",
      "custom_deadline_ts": null,
      "custom_deadline_text": "",
      "custom_deadline_override": false,
      "url": "https://changjiang.yuketang.cn/v2/web/studentLog/123456",
      "platform_done": false,
      "platform_status": "未提交",
      "manual_done": null,
      "is_done": false,
      "done_source": "",
      "missing_on_platform": false,
      "note": "",
      "archived": false,
      "created_at": "2026-12-24T21:10:00+08:00",
      "updated_at": "2026-12-24T21:10:00+08:00",
      "completed_at": "",
      "last_synced_at": "2026-12-24T21:10:00+08:00"
    }
  ],
  "ignored_ids": [],
  "meta": {
    "auth_expired": false,
    "last_sync_ok": true,
    "last_sync_at": "2026-12-24T21:10:00+08:00",
    "last_sync_message": "同步完成：扫描 6 门课程，新增 2 项，自动打勾完成 1 项。",
    "warnings": [],
    "debug_file": "data/debug/yuketang_raw.json"
  }
}
```

### 6.4 REST API 列表（`127.0.0.1:8770`）
- `GET /` & `/static/*`：看板前端页面。
- `GET /api/state`：返回 `config`、含实时派生统计的 `courses`、`tasks`（含 `urgency`/`countdown`）、`ignored_tasks`、`stats`、`meta`、`sync_job`（运行态与实时日志）。
- `POST /api/login`：打开可见 Edge 窗口完成雨课堂扫码登录。
- `POST /api/sync`：触发手动同步（`interactive_fallback=true`，可选 `{"headless": false}` 强制可见排障）。
- `POST /api/tasks`：新建手动任务。
- `PATCH /api/tasks/{id}`：编辑任务（手动任务全字段可改；雨课堂任务可改 `deadline` / `reset_deadline`、`note`、`archived`、`manual_done`，其中手动修改的时间存入 `custom_deadline_*` 且后续同步不覆盖）。
- `POST /api/tasks/{id}/toggle`：勾选/取消勾选（`{"done": true|false}`）。
- `DELETE /api/tasks/{id}`：手动任务永久删除；雨课堂任务配合 `?mode=ignore` 写入 `ignored_ids`（或使用 `PATCH` 设为 `archived=true`）。
- `POST /api/tasks/archive-completed`：一键归档当前全部已完成项。
- `POST /api/ignored/{id}/restore`：从忽略列表恢复雨课堂任务。
- `PATCH /api/courses/{classroom_id}`：切换课程 `tracked` 状态（隐藏/显示往期课程）。
- `POST /api/courses/hide-inactive`：一键隐藏超过指定天数无活动的往期课程。
- `POST /api/config`：保存配置（域名、无头同步、视频入待办开关、启动同步、定时刷新间隔等）。
- `GET /api/export?format=markdown|csv|json&include_done=1`：下载导出文件。
- `POST /api/shutdown`：优雅退出本地后台服务。

### 6.5 界面布局草图

```text
+-----------------------------------------------------------------------------------+
| 雨课堂学习待办        上次同步 21:10 (6门课)   [登录雨课堂] [一键同步] [设置] [退出] |
+-----------------------------------------------------------------------------------+
| [!] 若后台检测到登录过期，此处显示提醒条：[雨课堂登录已过期，点击重新登录]          |
+-----------------------------------------------------------------------------------+
| 待完成: 7   | 24h内紧急: 2 | 已逾期: 1 | 已完成: 14 (自动打勾12) | 课程总完成率 67% |
+-----------------------+-----------------------------------------------------------+
| 课程完成情况   [管理]  | [ + 快速添加任务：输入标题... ] [课程▾] [截止时间] [添加]   |
|                       |-----------------------------------------------------------|
| [全部待办]        (7) | 视图:[待办▾/已完成/已归档/全部] 来源:[全部▾] 类型:[全部▾]   |
| [仅看自定义任务]  (2) | [关键词搜索...]                     [复制MD] [导出▾]      |
|                       |                                                           |
| ── 跟踪中的课程 ──     | ▼ 24小时内紧急 (2)                                        |
| 有机化学       8/10   | [ ] [雨课堂][有机化学][作业] 第5章课后习题                  |
| [████████░░] 80%  (2) |     截止 12-25 23:59 (剩余 26小时) · 未提交  [去雨课堂↗][✎] |
|  视频 9/12 (75%)      | [ ] [自定义][有机化学][线下] 实验报告纸质版提交             |
|                       |     截止 12-25 18:00 (剩余 21小时) · 备注:带封面    [✎][🗑] |
| 物理化学       5/5 ✓  |                                                           |
| [██████████] 100% (0) | ▼ 3天内截止 (3)                                           |
|                       | ...                                                       |
| 大学物理       4/7    |                                                           |
| [█████░░░░░] 57%  (3) | ▶ 已完成 (14)  [一键归档旧已完成]                           |
|                       |   [x] [雨课堂][物理化学][测验] 第3章小测 [✓ 雨课堂已提交]  |
+-----------------------+-----------------------------------------------------------+
```

---

## 7. 留给实现阶段的细节（What's Left to the Builder）

- 具体的 UI 视觉配色、排版细节与响应式布局（白底简洁清晰、状态标签易分辨）。
- `collector_yuketang.py` 中各接口字段名兼容解析与单元测试 Mock 数据构造。
- 浏览器互斥锁与后台定时线程协调细节（确保手动同步与定时同步不抢占同一 `browser_profile`）。
- Windows 无黑窗启动脚本与桌面快捷方式生成实现。
- 单元测试与 API 集成测试完整覆盖。
