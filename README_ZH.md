# W-cli

[![CI](https://github.com/Wloeve/w-cli/actions/workflows/ci.yml/badge.svg)](https://github.com/Wloeve/w-cli/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776ab.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-34d399.svg)](LICENSE)

[English](README.md) · **简体中文**

复刻 **Antigravity CLI** 视觉风格的极简本地大模型终端交互界面 —— 纯黑 `#000000` 画布、彩色像素方块 `W-cli` Logo、双极细横线多行输入框、可折叠思考过程、`@文件` 模糊引用，以及面向 16 GB 统一内存 Mac 与 Linux 的**单活进程防爆 Swap 托管机制**。

<p align="center">
  <img src="docs/assets/preview.svg" alt="W-cli 终端界面预览" width="880">
</p>

---

## 核心特性

- **极简 Antigravity 终端界面**
  - 纯黑 `#000000` 画布，无多余窗口外框；顶部彩色像素方块 `W-cli` Logo 与当前模型、工作目录一行对齐。
  - 底部双极细横线输入框（`Enter` 发送、`Shift+Enter` / `Ctrl+J` 换行），上方自动弹出 `/` 命令补全与 `@` 工作区文件模糊搜索。
  - 单行状态底栏实时显示生成速度（`t/s`）及系统空闲内存百分比 / Swap 占用（同时支持 macOS 与 Linux）。
- **单活进程生命周期托管**
  - 同一时刻最多仅驻留 1 个本地模型进程，切换模型或退出时先彻底释放旧进程内存，防止 16 GB 内存爆 Swap。
- **多引擎与远端 API 统一接入**
  - **`llama.cpp-omni`**（`~/Models/gguf-lco/`）：通过 PTY 持久化托管 `llama-omni-cli`，支持 `LES` 省内存流式与 `Fast` 全加载切换、思考标记自动拆分、`SIGINT` 随时中断单轮回复。
  - **`mlx-vlm`**（`~/Models/mlx/`）：托管 `mlx_vlm.server`，OpenAI SSE 流式输出与加载进度实时展示。
  - **标准 `llama.cpp`**（`~/Models/gguf/`）：托管 `llama-server`，默认开启 Flash Attention 与 `q8_0` 量化 KV 缓存。
  - **任意 OpenAI 兼容服务**：通过 `--base-url` 直连 Ollama、vLLM、LM Studio 或云端 OpenAI 兼容接口。
- **常用系统提示词预设与会话工具**
  - 内置 6 套对话场景预设（`/system` 弹窗切换：`default`、`coder`、`concise`、`translator`、`writer`、`tutor`），持久化保存至 `~/.config/w-cli/settings.json`。
  - 支持会话恢复（`/resume`）、回退上一轮（`/rewind`）、压缩历史上下文（`/compact`）、剪贴板复制（`/copy`）与 Markdown 导出（`/export`）。

---

## 快速开始

### 1. 安装

需要 **Python 3.12+** 与 [`uv`](https://docs.astral.sh/uv/)：

```bash
git clone https://github.com/Wloeve/w-cli.git
cd w-cli
uv sync --no-editable
```

配置全局 `wcli` 命令（推荐）：

```bash
mkdir -p ~/.local/bin
ln -sf "$(pwd)/.venv/bin/wcli" ~/.local/bin/wcli
```

### 2. 配合本地模型使用

按目录类型把模型放入 `~/Models`（或通过环境变量 `WCLI_MODELS_DIR` / `--models-dir` 指定）：

```text
~/Models/
├── gguf-lco/   # OpenBMB LCO/LES GGUF 模型（通过 llama-omni-cli 驱动）
├── mlx/        # 包含 config.json 的 MLX 模型目录（通过 mlx_vlm.server 驱动）
└── gguf/       # 标准 GGUF 模型（通过 llama-server 驱动）
```

在任意目录启动：

```bash
wcli
```

常用参数：

```bash
wcli --model minicpm5 --mode les --ctx 131072
wcli --model lfm2.5
wcli --models-dir /path/to/models
wcli --resume
wcli --no-autoload
```

### 3. 连接 Ollama / vLLM / OpenAI 接口

无需本地推理二进制，可直接作为轻量终端前端接入任意 HTTP 服务：

```bash
# 连接本机 Ollama
wcli --base-url http://127.0.0.1:11434/v1 --model qwen2.5-coder:7b

# 连接远端 OpenAI 兼容 API
OPENAI_API_KEY="sk-..." wcli --base-url https://api.openai.com/v1 --model gpt-4o-mini
```

---

## 快捷键与斜杠命令

| 快捷键 | 功能 |
| :--- | :--- |
| `Enter` | 发送消息 / 执行高亮命令 |
| `Shift+Enter` / `Ctrl+J` | 输入框内换行 |
| `Tab` | 接受 `/` 命令或 `@` 文件补全 |
| `Shift+Tab` | 快捷循环切换当前模型模式（如 `LES · 128K` ↔ `Fast · 32K` ↔ `Fast · 128K`） |
| `Ctrl+O` | 全局折叠 / 展开思考过程（Thought Block） |
| `Esc` | 关闭弹窗或立即中断生成 |
| `Ctrl+C` | 生成中中断回复（空闲时连按两次退出并释放模型） |
| `Ctrl+D` | 优雅退出并卸载模型 |
| `?`（空输入） | 打开快捷键与命令速查面板 |

| 斜杠命令 | 说明 |
| :--- | :--- |
| `/model [关键词]` | 打开模型与运行模式选择弹窗 |
| `/mode [les\|fast\|32k]` | 快速切换当前模型的运行模式与上下文大小 |
| `/system [预设名\|文本\|off]` | 打开系统提示词预设面板或设置自定义提示词 |
| `/read <文件>` | 挂载文件上下文（也支持在输入中直接 `@文件名`） |
| `/clear` / `/new` | 清空对话并重置底层 KV 上下文 |
| `/resume` / `/switch` | 恢复或删除历史会话 |
| `/rewind` | 撤回上一轮对话 |
| `/compact` | 总结并压缩当前长对话历史 |
| `/copy [code]` | 复制最后回复（加 `code` 仅复制最后一个代码块）到剪贴板 |
| `/export [路径]` | 导出当前会话为 Markdown 文件 |
| `/status` | 查看当前托管进程 PID、端口、上下文与内存/Swap 详情 |
| `/config` | 打开参数与开关设置面板 |
| `/help` / `/exit` | 查看帮助或优雅退出 |

---

## 配置与环境变量

- **配置文件**：`~/.config/w-cli/settings.json`
- **会话目录**：`~/.local/share/w-cli/sessions/`

| 环境变量 | 用途 |
| :--- | :--- |
| `WCLI_MODELS_DIR` | 覆盖本地模型根目录（默认回退 `MODELS_DIR` 或 `~/Models`） |
| `WCLI_OMNI_CLI_BIN` | 指定 `llama-omni-cli` 路径 |
| `WCLI_LLAMA_SERVER_BIN` | 指定 `llama-server` 路径 |
| `WCLI_MLX_PYTHON` | 指定安装有 `mlx_vlm` 的 Python 解释器路径 |
| `WCLI_API_BASE` | 默认 OpenAI 兼容接口地址 |
| `WCLI_API_KEY` / `OPENAI_API_KEY` | 远端 OpenAI 兼容接口密钥 |

---

## 本地开发与贡献

```bash
uv sync --extra dev --no-editable
.venv/bin/ruff check src tests
.venv/bin/pytest -v
```

欢迎提交 PR 或 Issue，规范见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 开源协议

[MIT](LICENSE) © 2026 Wloeve
