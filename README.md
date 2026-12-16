# MapTranslation

[中文](#中文) · [English](#english)

<table>
  <tr>
    <td><img src="assets/preview/preview-light.png" alt="Light Theme Preview" /></td>
    <td><img src="assets/preview/preview-dark.png" alt="Dark Theme Preview" /></td>
  </tr>
</table>

---

## 中文

Minecraft Java 版地图多语言转换桌面工具，支持 **1.7.10 – 26.3+**。

### 特性

- **全版本适配**：兼容 1.7.10 纯文本、1.8–1.21.4 JSON 文本组件、1.21.5+ 原生 NBT 文本组件及 26.x 目录结构（含告示牌、命令方块、书本、物品、悬浮字、计分板、Boss 栏、数据包与资源包语言文件）。
- **无损导出**：不修改原存档，自动在原存档旁（或手动指定目录）生成翻译后的新副本，同时保留格式代码（`§`）、宏变量（`$(...)`）与占位符（`%s`）。
- **双引擎支持**：内置免费免密钥 Google 翻译，也支持任意 OpenAI 兼容大模型 API（支持一键拉取模型列表与自定义翻译提示词）。
- **术语表与本地缓存**：支持自定义专有名词固定译名，已翻译句子自动存入本地 SQLite 缓存复用。
- **自定义外观**：支持深色 / 浅色毛玻璃切换、背景图轮换、界面圆角度数调节，以及简体中文 / 繁體中文 / English 三语界面。

### 运行方式

需要 **Python 3.11+**（推荐 Windows 环境）：

```bash
pip install -e .
```

安装完成后任选一种方式启动：

- 双击 `Run.vbs`（无黑框直接启动）
- 命令行运行：`python -m minemap_translator`

### 自定义背景与图标

- 将背景图（`.webp` / `.png` / `.jpg`）放入 `assets/backgrounds/` 即可在顶部栏切换或启动时随机展示。
- 替换 `assets/backgrounds/avatar.webp` 可自定义窗口与任务栏图标。

---

## English

A desktop language translator for Minecraft Java Edition maps, supporting **1.7.10 – 26.3+**.

### Features

- **Broad Version Support**: Handles 1.7.10 plain text, 1.8–1.21.4 JSON text components, 1.21.5+ native NBT components, and 26.x world layouts (signs, command blocks, written books, item names/lore, entities, scoreboards, bossbars, datapacks, and resource pack lang files).
- **Non-Destructive Export**: Never modifies your original save. Exports a translated copy next to the source world (or to a folder you pick after translation) while preserving formatting codes (`§`), macro variables (`$(...)`), and placeholders (`%s`).
- **Dual Translation Engines**: Free key-less Google Translate and any OpenAI-compatible LLM API (with one-click model fetching and custom translation prompts).
- **Glossary & Local Cache**: Enforce fixed translations for proper nouns and reuse previous translations via local SQLite caching.
- **Customizable UI**: Dark / light frosted glass themes, switchable background artwork, adjustable corner radius, and Simplified Chinese / Traditional Chinese / English UI.

### Quick Start

Requires **Python 3.11+** (Windows recommended):

```bash
pip install -e .
```

Launch with either:

- Double-click `Run.vbs` (no console window)
- Or run via terminal: `python -m minemap_translator`

### Customizing Artwork & Icon

- Drop `.webp`, `.png`, or `.jpg` images into `assets/backgrounds/` for random / switchable backgrounds.
- Replace `assets/backgrounds/avatar.webp` to change the window and taskbar icon.
