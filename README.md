# W-cli

Antigravity CLI 风格的本地大模型终端交互界面（针对 Apple Silicon 16GB 统一内存优化）。

## 特性

- **极简暗黑终端美学**：纯黑 `#000000` 画布、彩色像素方块 `W-cli` Logo、双极细横线多行输入框与单行状态底栏。
- **单活进程托管（防 Swap 溢出）**：自动扫描本地模型目录并托管推理引擎，切换模型或退出时先释放旧进程：
  - `gguf-lco/` → `llama-omni-cli`（PTY 持久化驱动，支持 `LES` 省内存流式与 `Fast` 全加载切换）
  - `mlx/` → `mlx_vlm.server`（Apple Silicon 原生 MLX + OpenAI SSE 流式输出）
  - `gguf/` → `llama-server`（标准 `llama.cpp` + OpenAI SSE 流式输出）
- **开发对话效率**：`/` 斜杠命令补全、`@` 工作区文件模糊引用、`Ctrl+O` 折叠/展开思考过程、`Shift+Tab` 快捷切运行模式、`/system` 多场景提示词预设与实时 RAM/Swap 状态指示。

## 安装与运行

```bash
uv sync --extra dev --no-editable
wcli
```

常用参数：

```bash
wcli --model minicpm5 --mode les --ctx 131072
wcli --model lfm2.5
wcli --resume
wcli --no-autoload
```

## 常用快捷键

- `Enter`：发送消息 / 执行高亮命令
- `Shift+Enter` / `Ctrl+J`：输入框换行
- `Tab`：接受 `/` 命令或 `@` 文件补全
- `Shift+Tab`：切换当前模型运行模式（`LES` ↔ `Fast`）
- `Ctrl+O`：全局展开 / 折叠思考过程
- `Esc` / `Ctrl+C`：中断当前输出（空闲连按两次 `Ctrl+C` 退出）
- `Ctrl+D`：优雅退出并释放本地模型进程
- `?`：打开快捷键与斜杠命令帮助

## 测试

```bash
.venv/bin/pytest -v
```
