# uv Package Management Migration Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Move the project to `uv` for dependency management and make configuration come from environment variables instead of hard-coded Cookie strings.

**Architecture:** Keep the runtime behavior the same, but define the project in `pyproject.toml`, generate a lockfile, and load `XIANYU_COOKIES` at startup. Keep the change small: no new service layers, no extra abstractions beyond a tiny env loader.

**Tech Stack:** Python 3.9+, `uv`, `requests`, `loguru`, `websockets`, `execjs`, `blackboxprotobuf`, `pydantic`, `typing_extensions`.

---

### Task 1: Add project metadata and dependency management

**Files:**
- Create: `pyproject.toml`
- Create: `.python-version`

**Step 1: Define the project**

Add the project name, Python version range, and runtime dependencies required by the existing code.

**Step 2: Generate a lockfile**

Run: `uv lock`
Expected: `uv.lock` is created with resolved versions.

**Step 3: Verify package install**

Run: `uv sync`
Expected: dependencies install into the local `.venv` without manual `pip install`.

### Task 2: Move Cookie config to environment variables

**Files:**
- Modify: `goofish_live.py`
- Modify: `goofish_apis.py`
- Create: `.env.example`

**Step 1: Read config from env**

Load `XIANYU_COOKIES` at startup and fail fast with a clear message if it is missing.

**Step 2: Keep a safe fallback path**

Support the existing `cookies_str` local override only as an explicit development fallback if needed.

**Step 3: Add example env file**

Document the expected variable names in `.env.example`.

### Task 3: Update docs and container workflow

**Files:**
- Modify: `README.md`
- Modify: `Dockerfile`

**Step 1: Update startup instructions**

Document `uv sync` and `uv run python goofish_live.py`.

**Step 2: Update Docker instructions**

Install `uv` in the image and run the app through `uv`.

### Task 4: Verify the new workflow

**Files:**
- No code changes; verification only

**Step 1: Run a syntax check**

Run: `uv run python -m compileall goofish_live.py goofish_apis.py utils message`
Expected: exit code 0.

**Step 2: Confirm startup path**

Run: `uv run python goofish_live.py`
Expected: the script starts, reads the env config, and reaches the WebSocket setup path.

