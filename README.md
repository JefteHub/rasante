<div align="center">
  <h1>Rasante</h1>
  <p><strong>You type, it acts.</strong> A floating bar for Windows that watches the screen and drives the mouse and keyboard</p>
  <p>
    <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078d4?style=flat-square" alt="Windows 10 and 11" />
    <img src="https://img.shields.io/badge/Python-3.11-3776ab?style=flat-square&logo=python&logoColor=white" alt="Python 3.11" />
    <img src="https://img.shields.io/badge/Local-llama.cpp%20%2B%20Vulkan-7c3aed?style=flat-square" alt="Local inference with llama.cpp and Vulkan" />
    <img src="https://img.shields.io/badge/API-OpenAI--compatible-334155?style=flat-square" alt="OpenAI-compatible API" />
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-475569?style=flat-square" alt="MIT License" /></a>
  </p>
  <p><strong>English</strong> &nbsp;|&nbsp; <a href="README.pt-BR.md">Português</a></p>
</div>

<p align="center">
  <img src="docs/barra.png" width="100%" alt="The floating bar while idle, typing and acting, next to the settings panel" />
</p>

> **Status:** experimental. The interface, the prompts and the code comments are in Brazilian Portuguese.

## Method

```mermaid
flowchart LR
    U([You]) -->|request| B[Floating bar]
    B --> S
    C[Screen capture<br/>and scene memory] --> S[Session loop]
    A[Accessibility tree<br/>and OCR] --> S
    S -->|frames + screen changes| M[Vision model<br/>local or API]
    M -->|one command per line| S
    S --> H[Mouse and keyboard]
    H --> W[Active window]
    W --> C
    W --> A
    U -->|any physical input| I[Input hook]
    I -->|stop and release| S
```

- **Act while decoding.** The model writes a small line-based command language. Each line is parsed and executed as soon as it is complete, without waiting for the end of the response.
- **Image in, action out.** The model receives numbered frames of the active window, plus the names of visible controls, and picks the next action. There are no scripts for specific sites, apps or games.
- **Send only what changed.** After the first read, text updates are diffs (`+` appeared, `~` changed, `-` left). The local mode also crops small visual changes. The conversation only grows, so llama.cpp can reuse its prompt cache.
- **Short-term visual memory.** Up to 80 recent scenes stay in RAM, so the model can look back at something that has already left the screen.
- **You always win.** A low-level Windows hook separates your input from the agent's own signed events. Moving the mouse, clicking or typing in another program releases everything at once.

The two back ends point at things differently:

| | Local | API |
| :--- | :--- | :--- |
| Output | One command per inference, constrained by a GBNF grammar | Several commands per response, one per line |
| Pointing | By control name, or by picking letter labels drawn over detected shapes | Bounding boxes on the image, in 0–1000 coordinates |
| After an action | Waits for the window to settle | Waits only for the first screen reaction, 120 ms at most |

## Measurements

Small component checks on one machine: Radeon RX 5500 XT 8 GB, Xeon E5-2670 v3, 16 GB RAM. They are not benchmark scores, and a real task takes many steps.

| Check | Back end | Result |
| :--- | :--- | ---: |
| Text decision, model warm (n = 6, median) | GUI-Owl 1.5 4B, local | 0.97 s |
| Visual lookup on synthetic scenes (n = 6, median, 3 reused images) | GUI-Owl 1.5 4B, local | 1.05 s |
| Visual lookup, unseen image | GUI-Owl 1.5 4B, local | 1.73–2.19 s |
| Click the target on synthetic images (n = 20) | DeepSeek-V4.1-Flash, API | 20/20, median 0.55 s |
| Six queued clicks on a page that never stops moving, simulated, no model time | API execution path | 0.8 s |
| Screen capture (DXGI) | – | 12 ms |

## Quick Start

You need Windows 10 (2004 or later) or 11 and [Python 3.11](https://www.python.org/downloads/release/python-3119/).

1. Use **Code → Download ZIP** and extract it, or clone the repository:

   ```powershell
   git clone https://github.com/JefteHub/rasante.git
   cd rasante
   ```

2. Run `Rasante.bat`. The first run creates a virtual environment and installs the dependencies.
3. Choose a back end in the panel that opens. To change it later, hover over the bar and click the gear.

### Local models

Downloads resume after an interruption, are pinned to a fixed revision and are checked with SHA-256. The llama.cpp runtime is downloaded with the first model. The model loads on your first request, and the server closes with the bar.

| Model | Download | Notes |
| :--- | ---: | :--- |
| GUI-Owl 1.5 2B, Q4_K_M | 1.9 GB | Lightest |
| GUI-Owl 1.5 4B, Q4_K_M | 3.3 GB | Default |
| Qwen3.5 9B, Q4_K_M | 6.6 GB | Slow on 8 GB cards |

### API

Pick OpenRouter, SiliconFlow or any OpenAI-compatible `/v1/chat/completions` endpoint, then paste a key. The model must accept images.

The panel writes these settings to `.env`, which is git-ignored. You can also edit the file yourself:

| Variable | Values |
| :--- | :--- |
| `RASANTE_CEREBRO` | `local` or `nuvem` (API) |
| `RASANTE_LOCAL` | `2b`, `4b` or `9b` |
| `RASANTE_SERVICO` | `openrouter`, `siliconflow`, `cerebras` or `outro` (custom) |
| `RASANTE_MODELO` | Model name at the service |
| `RASANTE_URL` | Base URL for `outro`. HTTPS only, except on localhost |
| `OPENROUTER_API_KEY`, `SILICONFLOW_API_KEY`, `CEREBRAS_API_KEY`, `RASANTE_API_KEY` | Key for each service. The last one is for `outro` |
| `RASANTE_LIMITE_USD` | Spending cap per session, `0.50` by default. Estimated when the service does not report cost |

## Controls

| You | Rasante |
| :--- | :--- |
| Click the bar or press `Ctrl+Alt+Space`, then type | Starts. You can keep typing while it works |
| Move the mouse, click or type in a program | Lets go at once and resumes after you stop |
| Press `Esc` twice, or ■ | Stops and remembers the task. ▶ resumes it |
| Ask where something is | Circles it on screen and explains, without clicking |

## Safety and Privacy

- **Supervise it.** The model makes mistakes, and the local ones are small.
- **Confirmation is a heuristic.** Rasante asks before sending, publishing, deleting, paying or running a terminal command. It recognizes Portuguese and English button names, so an icon-only button can slip through. It does not type into password fields.
- **Prompt injection is possible.** Text on screen is treated as data, but a page can still mislead the model. Do not leave it alone on pages you do not trust.
- **Where images go.** With a local model, they stay on your computer. With an API, images of the active window go to the service you chose.
- **Keys are stored in plain text** in `.env`. Do not share that file.

## Project Layout

```text
rasante/
├── barra.py, ajustes.py, cursor.py         floating bar, settings panel, agent cursor
├── olhos.py, ocr.py, mapa.py               capture, OCR, window elements
├── memoria.py, fluxo.py, referencias.py    recent scenes, visual diffs, letter labels
├── cerebro.py, llm.py, nuvem.py, local.py  local model, HTTP client, API services, downloads
├── comandos.py, sessao.py                  command language, main loop
└── maos.py                                 mouse, keyboard, takeover detection
tests/                                      no real mouse or keyboard events
```

```powershell
.venv311\Scripts\python -m pip install pytest
.venv311\Scripts\python -m pytest tests
```

## Acknowledgements

The project was inspired by OpenAI's Skydive, and parts of the loop follow ideas from [MiniSkydive](https://github.com/MiG-NJU/MiniSkydive). It is not affiliated with either. Local inference runs on [llama.cpp](https://github.com/ggml-org/llama.cpp).

Model files are downloaded from their publishers under their own licenses: [GUI-Owl 1.5 2B](https://huggingface.co/mradermacher/GUI-Owl-1.5-2B-Instruct-GGUF) and [4B](https://huggingface.co/mradermacher/GUI-Owl-1.5-4B-Instruct-GGUF) (MIT), and [Qwen3.5 9B](https://huggingface.co/unsloth/Qwen3.5-9B-GGUF) (Apache 2.0).

## License

[MIT](LICENSE)
