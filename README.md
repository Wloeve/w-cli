# W-cli

[![CI](https://github.com/Wloeve/w-cli/actions/workflows/ci.yml/badge.svg)](https://github.com/Wloeve/w-cli/actions/workflows/ci.yml)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776ab.svg)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/license-MIT-34d399.svg)](LICENSE)

**English** · [简体中文](README_ZH.md)

An **Antigravity CLI-inspired** minimalist terminal UI for chatting with local LLMs and OpenAI-compatible endpoints — crafted with a pure `#000000` canvas, rainbow pixel-art `W-cli` banner, hairline multi-line composer, collapsible thinking blocks, `@file` context mentions, and single-active-process memory protection for 16 GB Apple Silicon & Linux machines.

<p align="center">
  <img src="docs/assets/preview.svg" alt="W-cli Terminal UI Preview" width="880">
</p>

---

## Features

- **Antigravity-Styled Minimalist TUI**
  - Pure `#000000` background with zero clunky outer frames.
  - Rainbow truecolor pixel-art `W-cli` logo alongside active model & workspace path.
  - Hairline top/bottom multi-line input bar (`Enter` send, `Shift+Enter` / `Ctrl+J` newline) with floating `/` command and `@` workspace-file autocomplete.
  - Single-line live footer displaying generation speed (`t/s`) and real-time RAM free % / Swap usage (macOS & Linux).
- **Single-Active-Process Lifecycle (Zero Swap Spikes)**
  - Automatically starts, monitors, and cleanly unloads local inference engines when switching models or exiting so weights never pile up in RAM.
- **Unified Multi-Backend Support**
  - **`llama.cpp-omni`** (`~/Models/gguf-lco/`): persistent PTY driver for LCO/LES MoE GGUF models with lossless `LES` low-memory streaming vs. `Fast` in-place `mmap` switching, `[Start thinking]` splitting, and `SIGINT` mid-turn cancellation.
  - **`mlx-vlm`** (`~/Models/mlx/`): managed `mlx_vlm.server` with SSE streaming & load-progress telemetry.
  - **Standard `llama.cpp`** (`~/Models/gguf/`): managed `llama-server` with Flash Attention & quantized KV cache (`q8_0`).
  - **Any OpenAI-Compatible Endpoint**: connect directly to Ollama, vLLM, LM Studio, or remote OpenAI APIs via `--base-url`.
- **Built-in Conversation Presets & Session Tools**
  - 6 ready-to-use system prompt presets (`/system` modal: `default`, `coder`, `concise`, `translator`, `writer`, `tutor`) persisted to `~/.config/w-cli/settings.json`.
  - Session persistence & resume (`/resume`), turn rewind (`/rewind`), context compaction (`/compact`), clipboard copy (`/copy`), and Markdown export (`/export`).

---

## Quick Start

### 1. Install

Requires **Python 3.12+** and [`uv`](https://docs.astral.sh/uv/) (or `pip`):

```bash
git clone https://github.com/Wloeve/w-cli.git
cd w-cli
uv sync --no-editable
```

Optionally expose `wcli` globally in `~/.local/bin/wcli`:

```bash
mkdir -p ~/.local/bin
ln -sf "$(pwd)/.venv/bin/wcli" ~/.local/bin/wcli
```

### 2. Run with Local Models

Organize local models under `~/Models` (or set `WCLI_MODELS_DIR` / `--models-dir`):

```text
~/Models/
├── gguf-lco/   # OpenBMB LCO/LES GGUF models (runs via llama-omni-cli)
├── mlx/        # Apple Silicon MLX directories containing config.json (runs via mlx_vlm.server)
└── gguf/       # Standard GGUF models (runs via llama-server)
```

Then launch from any project directory:

```bash
wcli
```

Useful startup flags:

```bash
wcli --model minicpm5 --mode les --ctx 131072
wcli --model lfm2.5
wcli --models-dir /path/to/models
wcli --resume
wcli --no-autoload
```

### 3. Run with Ollama / vLLM / OpenAI API

No local model binaries required when pointing to an HTTP server:

```bash
# Ollama
wcli --base-url http://127.0.0.1:11434/v1 --model qwen2.5-coder:7b

# Any OpenAI-compatible API
OPENAI_API_KEY="sk-..." wcli --base-url https://api.openai.com/v1 --model gpt-4o-mini
```

---

## Keybindings & Slash Commands

| Keybinding | Action |
| :--- | :--- |
| `Enter` | Send prompt / execute highlighted slash command |
| `Shift+Enter` / `Ctrl+J` | Insert newline in composer |
| `Tab` | Accept `/` command or `@` file completion |
| `Shift+Tab` | Cycle mode & context variants (`LES · 128K` ↔ `Fast · 32K` ↔ `Fast · 128K`) |
| `Ctrl+O` | Expand / collapse all thinking blocks |
| `Esc` | Close modal/popup or interrupt generation |
| `Ctrl+C` | Interrupt generation (press twice within 2s while idle to exit) |
| `Ctrl+D` | Exit cleanly and unload active model |
| `?` (empty input) | Open shortcuts & commands overlay |

| Command | Description |
| :--- | :--- |
| `/model [query]` | Open model & mode picker modal |
| `/mode [les\|fast\|32k]` | Switch runtime mode / context preset for current model |
| `/system [preset\|text\|off]` | Open preset picker or set custom system prompt |
| `/read <file>` | Attach file context (or type `@filename` inline) |
| `/clear` / `/new` | Clear conversation & reset backend KV context |
| `/resume` / `/switch` | Resume or delete saved sessions |
| `/rewind` | Undo the last conversation turn |
| `/compact` | Summarize conversation history to free context |
| `/copy [code]` | Copy last response or last code block to clipboard |
| `/export [path]` | Export conversation as Markdown |
| `/status` | Show engine PID, port, context, RAM & Swap stats |
| `/config` | Open interactive settings overlay |
| `/help` / `/exit` | Show help or quit cleanly |

---

## Configuration & Environment Variables

- **Settings file**: `~/.config/w-cli/settings.json`
- **Sessions directory**: `~/.local/share/w-cli/sessions/`

| Environment Variable | Purpose |
| :--- | :--- |
| `WCLI_MODELS_DIR` | Override local models root directory (fallback: `MODELS_DIR`, `~/Models`) |
| `WCLI_OMNI_CLI_BIN` | Custom path to `llama-omni-cli` binary |
| `WCLI_LLAMA_SERVER_BIN` | Custom path to `llama-server` binary |
| `WCLI_MLX_PYTHON` | Custom Python executable with `mlx_vlm` installed |
| `WCLI_API_BASE` | Default OpenAI-compatible base URL |
| `WCLI_API_KEY` / `OPENAI_API_KEY` | Bearer token for remote OpenAI-compatible endpoints |

---

## Development & Contributing

```bash
uv sync --extra dev --no-editable
.venv/bin/ruff check src tests
.venv/bin/pytest -v
```

Contributions are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE) © 2026 Wloeve
