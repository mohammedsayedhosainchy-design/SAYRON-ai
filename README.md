# SAYRON — Universal AI Agent & Automation Platform

**Current Status:** Stage 5 — Multi-Model AI Integration (complete; Stage 6 Intelligent Model Router not started)

SAYRON is a **native-installable Windows Desktop PC Application** built with **Tauri 2**, React + TypeScript, Python + FastAPI, and local SQLite—not a website or deployed web app.

---

## Completed Stages

- **Stage 1 — Project Foundation:** Tauri 2 Windows shell (`src-tauri`), local FastAPI supervisor, rotating logs, SQLite foundation, safe CORS/host handling, 18-module folder layout.
- **Stage 2 — Desktop UI:** Clean ChatGPT-style interface, toggleable sidebar, saved-only history, Projects, Media Library, My Files, Settings (7 sections), Light/Dark/System themes, keyboard shortcuts, voice dictation hook.
- **Stage 3 — Backend & Database:** Modular FastAPI routers/services, SQLite schema with relationships/indexes, managed local file storage with path confinement, automatic/manual SQLite backups and restore, per-launch session token (`X-SAYRON-Token`), secret-rejection guards.
- **Stage 4 — Core AI Brain:** Central SAYRON identity/system prompt, deterministic intent & task classification, isolated token-bounded context manager with older-turn summarization, provider-independent adapter layer, SSE streaming chat, Stop generation, Retry without duplicating user turns.
- **Stage 5 — Multi-Model AI Integration:** Full adapter & configuration support for 7 provider families, OS Credential Manager storage via `keyring` (with safe read-only env fallback), honest Model Registry (`unknown` capabilities never invented), live connection testing, custom OpenAI-compatible endpoints, and updated **Settings → AI Models** & **Settings → API Configuration** UI.

---

## Supported Providers (Stage 5)

| Provider | Type | Default Model | Credential Storage | Billing Gate |
| --- | --- | --- | --- | --- |
| **Ollama (Local Offline)** | Local (`ollama`) | `llama3.2` | None required | Free local |
| **Google Gemini** | Cloud (`gemini`) | `gemini-helium` | `env:GEMINI_API_KEY` / OS Keyring | Verify AI Studio quota/pricing |
| **Groq** | Cloud (`openai_compat`) | `llama-3.3-70b-versatile` | `env:GROQ_API_KEY` / OS Keyring | Verify Groq quota/pricing |
| **OpenRouter** | Cloud (`openai_compat`) | `meta-llama/llama-3.3-70b-instruct:free` | `env:OPENROUTER_API_KEY` / OS Keyring | Community `:free` route limits apply |
| **DeepSeek** | Cloud (`openai_compat`) | `deepseek-chat` | `env:DEEPSEEK_API_KEY` / OS Keyring | **Optional paid (blocked by default)** |
| **Qwen Cloud API** | Cloud (`openai_compat`) | `qwen-plus` | `env:QWEN_API_KEY` / OS Keyring | **Optional paid (blocked by default)** |
| **Custom OpenAI-Compatible** | Local or Cloud (`custom_openai_compat`) | User-configured | OS Keyring (`keyring:...`) | User-selected (defaults to blocked/paid) |

> **Important:** Do **not** assume any provider is free or connected without checking its current pricing/quota and running **Test** in Settings.

---

## Configuring API Keys, Ollama & Custom Endpoints

### 1. API Keys (Backend-Only & Encrypted by OS)
Open **Settings → API Configuration**:
- On **Windows** (with `keyring` installed from `backend/requirements.txt`), SAYRON uses **Windows Credential Manager**. You can add, update, and remove keys directly in Settings. Only masked previews (e.g. `••••••••ab12`) are ever shown—raw keys are never stored in SQLite, `localStorage`, logs, or activity history.
- If `keyring` is unavailable (for example in a headless container), SAYRON switches to a **read-only environment fallback** and refuses to save plaintext keys. In that case, set keys manually in `backend/.env` (copy from `backend/.env.example`) and restart SAYRON.

### 2. Local Ollama (Offline)
1. Install Ollama from https://ollama.com/ and pull a model (e.g. `ollama pull llama3.2`).
2. Confirm the endpoint in **Settings → AI Models → Ollama → Configure** (default: `http://127.0.0.1:11434`).
3. Click **Test**. SAYRON queries `/api/tags`, reports installed local models, and checks whether your configured default model is present.

### 3. Custom OpenAI-Compatible Endpoints (Llama / LM Studio / vLLM / Gateways)
1. Open **Settings → AI Models → Add endpoint**.
2. Enter a display name, an `http://` or `https://` Base URL (e.g. `http://127.0.0.1:1234/v1`), default model ID, optional extra comma-separated models, and billing tier (`optional-paid` stays blocked unless explicitly approved).
3. If the endpoint requires a bearer token, add it in **Settings → API Configuration**.
4. Click **Test** to verify `/models` connectivity.

---

## Provider Limitations & Stage Boundaries
- **No Intelligent Model Router yet:** Automatic task-based model selection belongs to **Stage 6**. Normal chat intentionally hides any model selector dropdown.
- **Unknown Capabilities:** Context windows and tool/function-calling flags not verified for a model are explicitly displayed as `unknown`.
- **Paid API Lock:** `SAYRON_ALLOW_PAID_APIS=false` by default and `requireApprovalForPaidApis=true` by default. Paid providers (`DeepSeek`, `Qwen Cloud API`, or paid custom endpoints) cannot be tested or called until explicitly approved.
- **Local-only Privacy Mode:** When enabled in **Settings → Permissions & Security**, all cloud provider calls and connection tests are blocked.
- **Connection Test ≠ Generation:** Testing connectivity calls `/api/tags` or `/models` so it does not spend generation tokens; an endpoint with an invalid model or quota exhaustion during generation will still return a clear error in chat.

---

## Windows Installation & Startup

### Prerequisites
1. **Node.js (LTS 20+)**
2. **Python (3.11+)** with `python.exe` on `PATH`
3. **Microsoft C++ Build Tools**, **WebView2 Runtime**, and **Rust (`rustup`)** for Tauri 2

### Setup
```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\setup-windows.ps1
```

### Launch Native Desktop App (Dev Mode)
```powershell
.\scripts\start-desktop.ps1
```

### Build Windows Installers (`.exe` / `.msi`)
```powershell
.\scripts\build-windows.ps1
```

---

## Verification & Testing Commands

### Backend Unit & Mock-HTTP Tests (from project root)
```powershell
$env:PYTHONPATH = "backend"
.\backend\.venv\Scripts\python.exe -m unittest `
  backend\tests\test_database.py `
  backend\tests\test_stage3_services.py `
  backend\tests\test_stage4_brain.py `
  backend\tests\test_stage5_multi_model.py -v
```

### Backend FastAPI Integration Tests (requires `pytest` + `httpx`)
```powershell
Set-Location backend
.\.venv\Scripts\python.exe -m pytest -v
```

### Frontend Type-Check & Production Build
```powershell
npm run lint
npm run build
```

---

## Security & Privacy Defaults
- Backend binds strictly to `127.0.0.1` with Host header allow-list and per-launch `X-SAYRON-Token`.
- Raw API keys are blocked from SQLite (`FORBIDDEN_SECRET_KEYS`), never returned by GET endpoints, never saved in browser storage, and scrubbed from error messages and logs.
- Custom provider URLs only accept `http://` or `https://` schemes.
- Raw tracebacks stay in local log files and are never shown in the desktop UI.
