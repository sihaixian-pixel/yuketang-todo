"""Generate GitHub Release title and markdown notes from yuketang_todo.updater.CHANGELOG."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from yuketang_todo.updater import CHANGELOG


def build_release_meta(tag: str) -> tuple[str, str]:
    clean_tag = tag.strip()
    ver = clean_tag.lstrip("vV")
    entry = next((c for c in CHANGELOG if c.get("version") == ver), None)
    title = f"{clean_tag} · {entry['title']}" if entry and entry.get("title") else clean_tag

    lines: list[str] = [f"## {clean_tag} 更新内容", ""]
    if entry and entry.get("items"):
        for item in entry["items"]:
            lines.append(f"- {item}")
    else:
        lines.append(f"- 发布 {clean_tag}")

    lines.extend(
        [
            "",
            "---",
            "",
            "## 下载方式（二选一，免安装，无需 Python）",
            "",
            "1. **推荐（单文件绿色版，无需解压，不弄乱桌面）**：下载 **`YuketangTodo-Windows-x64.exe`**，放到桌面或任意文件夹双击即可使用（数据保存在 `%LOCALAPPDATA%\\YuketangTodo\\`）。",
            "2. **极速启动版（绿色文件夹压缩包）**：下载 **`YuketangTodo-Windows-x64.zip`**，先右键**全部解压缩**，再双击目录内的 **`雨课堂学习待办.exe`**。",
            "",
        ]
    )
    return title, "\n".join(lines)


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print("Usage: gen_release_notes.py <tag> <output_md_path>", file=sys.stderr)
        return 2
    tag = argv[1]
    out_path = Path(argv[2])
    title, body = build_release_meta(tag)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(body, encoding="utf-8")

    gh_output = os.environ.get("GITHUB_OUTPUT", "").strip()
    if gh_output:
        with open(gh_output, "a", encoding="utf-8") as fp:
            fp.write(f"title={title}\n")
    else:
        print(title)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
