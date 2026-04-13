# 闲鱼 Supabase + LangChain 客服 Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Implement a minimal long-term-memory闲鱼客服 that stores conversation history in Supabase and uses LangChain to generate replies.

**Architecture:** Keep `goofish_live.py` as the websocket worker, add a tiny Supabase message repository, and add one LangChain agent module that builds prompts from recent history. Keep the first version generic and small.

**Tech Stack:** Python 3.12, uv, Supabase Python client, LangChain, OpenAI-compatible chat model adapter, pytest.

---

### Task 1: Add storage and config plumbing

**Files:**
- Modify: `pyproject.toml`
- Modify: `.env.example`
- Create: `supabase/schema.sql`
- Modify: `README.md`

**Step 1: Write the failing check**

Add a tiny smoke test or config check that expects the new Supabase and LLM env vars to exist.

Run: `uv run python -c "from utils.goofish_utils import get_required_env; print(get_required_env('SUPABASE_URL'))"`
Expected: fail with a clear missing-variable error before env vars are added.

**Step 2: Add the minimal config**

Define `SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`, `LLM_BASE_URL`, `LLM_API_KEY`, and `LLM_MODEL`.

**Step 3: Add schema SQL**

Create a single `messages` table with indexes on `sender_user_id` and `created_at`.

**Step 4: Verify the config path**

Run: `uv sync`
Expected: dependency resolution succeeds with the new packages.

### Task 2: Implement message history persistence

**Files:**
- Create: `storage/messages.py`
- Create: `tests/test_messages.py`

**Step 1: Write the failing test**

Add a test that stores two messages and expects the latest history query to return them in chronological order.

Run: `uv run pytest tests/test_messages.py -v`
Expected: fail because the repository module does not exist yet.

**Step 2: Implement the repository**

Add `insert_message()` and `get_recent_messages()` with the smallest possible Supabase wrapper.

**Step 3: Verify the test passes**

Run: `uv run pytest tests/test_messages.py -v`
Expected: pass.

### Task 3: Implement LangChain reply generation

**Files:**
- Create: `agent.py`
- Create: `tests/test_agent.py`

**Step 1: Write the failing test**

Add a test that feeds history plus a current user message and expects a non-empty reply string.

Run: `uv run pytest tests/test_agent.py -v`
Expected: fail because the agent module does not exist yet.

**Step 2: Implement the agent**

Use LangChain to build a simple prompt chain that accepts recent history and returns plain text reply only.

**Step 3: Verify the test passes**

Run: `uv run pytest tests/test_agent.py -v`
Expected: pass.

### Task 4: Wire the agent into the websocket worker

**Files:**
- Modify: `goofish_live.py`

**Step 1: Write the failing smoke path**

Run the worker with a test account and confirm it still only echoes or fails to call the new agent path.

Run: `uv run python goofish_live.py`
Expected: no crash, but no LLM-powered reply yet.

**Step 2: Connect persistence + agent**

On inbound messages, save user messages, load history, call the agent, save assistant replies, then send the reply.

**Step 3: Verify end-to-end**

Run: `uv run python goofish_live.py`
Expected: the bot receives a message, looks up history, generates a reply, and sends it back successfully.

