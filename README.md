<p align="center">
  <img src="assets/icon-256.png" width="88" height="88" alt="雨课堂学习待办图标" />
</p>

<h1 align="center">雨课堂学习待办（Yuketang To-Do）</h1>

<p align="center">
  面向 Windows 的长江雨课堂桌面学习待办应用：自动读取课程章节与官方完成进度、提交后自动打勾完成、支持手动修改截止时间与添加校外任务，并实时维护 <code>todo.md</code>。
</p>

---

## 普通用户下载使用（免安装，无需 Python）

前往本仓库右侧的 **[Releases](https://github.com/sihaixian-pixel/yuketang-todo/releases/latest)** 页面，以下两个版本任选其一：

- **推荐（最省心，免解压单文件版）**：直接下载 **`YuketangTodo-Windows-x64.exe`**，放到桌面或任意文件夹直接双击运行即可（待办数据与登录态统一保存在 Windows 应用数据目录 `%LOCALAPPDATA%\YuketangTodo`，**不会在桌面生成 `data` 文件夹**）。
- **极速启动版（绿色文件夹压缩包）**：下载 **`YuketangTodo-Windows-x64.zip`**，**务必先右键「全部解压缩」**（不要在压缩软件里直接双击 `.exe`），再进入解压后的文件夹双击 **`雨课堂学习待办.exe`**。

首次打开说明：
- 如出现 Windows SmartScreen「已保护你的电脑」提示（开源未签名程序的常见提示），点击「更多信息」→「仍要运行」即可。
- **两步上手**：
  1. 点击右上角 **「登录雨课堂」**，在弹出的 Microsoft Edge 窗口中使用微信扫码登录（单文件版登录态保存在本机 `%LOCALAPPDATA%\YuketangTodo\data\browser_profile\`，不会弄乱桌面）。
  2. 点击 **「一键同步」**，先快速拉取课程名录（默认全不选），勾选本次需要同步的科目后再开始同步，只扫描你选中的课程。

### 运行环境要求
- Windows 10 / 11（64 位）
- 系统自带 Microsoft Edge（或 Google Chrome）

---

## 核心功能

- **自动转待办 + 实时 `data/todo.md`**：自动按「已逾期 / 24小时内紧急 / 3天内截止 / 后续待办 / 无明确截止时间」排序展示，每次同步或勾选都会自动更新本地标准 Markdown 待办文件（`- [ ]` / `- [x]`），支持一键复制及导出 Markdown / CSV / JSON。
- **读取官方课程完成情况 + 提交后自动打勾**：完整展开雨课堂折叠章节包、随堂试卷状态（含满分/得分与待批改状态）与官方 `leaf_schedules` 进度表（精确到做题数如 `已完成（2/2）`、`未完成（0/6）` 及图文/视频 `已读` / `未读`），在平台提交后再次同步会**自动打勾保留记录**，左侧栏实时展示每门课的完成率进度条。
- **点击一键同步先选科目（默认全不选）**：点击「一键同步」时先弹出选科窗口（首次自动 1~2 秒拉取课程名录，新课默认全不选），支持搜索与快捷筛选（全选 / 全不选 / 仅选有待办 / 仅选近 180 天活跃），严格只扫描你勾选的科目，未选课程绝不拖慢同步。
- **手动修改读取到的截止时间**：任意雨课堂任务均可手动修改或清空截止时间，后续再次同步**不会覆盖**你修改过的时间，并可随时一键「恢复平台原时间」。
- **自定义任务自动识别截止时间**：顶部快捷栏支持直接输入自然语言日期（如「明天下午5点交实验报告」「周五前交纸质作业」「下周三18:00交报告」「12.28晚10点前」「今晚11点」），自动识别并回填截止时间，回车立即加入待办清单。
- **版本更新推送与更新日志**：打开软件自动检测 GitHub Releases 新版；单文件版（`.exe`）支持一键自动下载替换并重启（保留 `data/` 数据与登录态）；首次打开自动展示一次使用说明，后续更新自动弹出本次更新日志。
- **静默同步 & 自定义学校域名**：支持静默无头同步（登录过期自动提醒）与可选定时刷新；在「设置」中可改为本校专属雨课堂域名（默认 `https://changjiang.yuketang.cn`）。

---

## 开发者从源码运行 / 本地打包

环境要求：Python 3.10–3.13、[`uv`](https://docs.astral.sh/uv/)。

```powershell
# 安装依赖（含 PyInstaller 和 pytest）
uv sync

# 运行全部自动化与 UI 冒烟测试
uv run pytest -v

# 启动本地看板
uv run yuketang-todo serve

# 仅在终端同步一次
uv run yuketang-todo sync

# 打包 Windows 免安装便携版 EXE 与 Release ZIP（输出在 dist/ 目录）
.\build.ps1
```

## 自动发布新版本（GitHub Actions）

仓库已配置 [`.github/workflows/release.yml`](.github/workflows/release.yml)。每次推送 `v*` 标签时会自动运行全部测试、打包 `YuketangTodo-Windows-x64.zip` 并发布到 GitHub Releases：

```powershell
git tag v0.1.0
git push origin v0.1.0
```

## 隐私与安全说明

- **数据仅存本机**：所有待办数据、浏览器登录态和配置均仅保存在本机（单文件版保存在 `%LOCALAPPDATA%\YuketangTodo\`，便携文件夹版保存在程序同级 `data/` 目录），不会上传任何第三方服务器。
- **仅限本地访问**：本地服务仅绑定 `127.0.0.1`（本机回环地址），并带有本地 `Host`/`Origin` CSRF 防护与单实例端口独占保护。
- **只读合规**：严格只读查询课程与任务状态，不自动答题、不自动提交、不绕过任何验证码或风控。
- **分享提醒**：请分享原始下载链接或未运行过的 `YuketangTodo-Windows-x64.zip`，**切勿把自己运行后生成的 `data/` 文件夹发给别人**，以免泄露个人登录态。

## 致谢与许可

设计灵感参考开源项目 [`DXY-5201314/homework-tracker`](https://github.com/DXY-5201314/homework-tracker)（MIT License）。本项目同样基于 [MIT License](LICENSE) 开源。
