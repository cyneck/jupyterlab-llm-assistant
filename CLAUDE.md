# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Pi Coding Agent is the only assistant in the JupyterLab 4 workspace. The distribution name remains `jupyterlab-llm-assistant` for upgrades. The old Python import forwards to the Pi service.

## Architecture

- `src/index.ts` exports the plugin. `src/pi/index.ts` registers the Launcher, command palette and workspace restoration.
- `src/pi/PiPanel.tsx` coordinates chat, files, sessions, teams and settings. `src/pi/api.ts` calls Jupyter Server under its configured base URL. Shared Markdown and code rendering live in `src/components`.
- `pi_rpc/serverextension.py` loads a single bridge. Register authenticated API handlers in `pi_rpc/handlers.py` and use `pi_rpc/bridge.py` for process lifecycle, JSONL commands and events.
- `pi_rpc/work.py` and `experts.py` manage the queue and teams. `guard.mjs` and `tool_channel.py` connect Pi tools to `safety.py`. Keep model review isolated in `reviewer.py` and preserve mandatory human approval rules.
- `pi_rpc/config.py` manages Pi settings. `PI_CODING_AGENT_DIR` defaults to `~/.pi/agent`. Keep credentials and user workspaces out of source control. `.llm-assistant/` is private legacy data.
- Build output goes to `lib/` and `jupyterlab_llm_assistant/labextension/`. Edit source files and regenerate assets.

## Development

Install Node.js 22.19+ and Pi CLI as described in README.md. Use `python -m pip install -e ".[test]"` and `jlpm install --immutable`. Run `python -m unittest discover -s tests -p 'test_*.py'` for the full suite. Use `npm run build:prod` before packaging. See docs/build-and-publish.md and docs/pi-safety.md for details.

## Pre-push Checklist

All items must pass before pushing:

1. **Backend tests**: `python tests/test_new_features.py` (0 failures)
2. **Workspace tests**: `python tests/test_v070_workspace.py` (0 failures)
3. **Frontend build**: `npm run build` (compiled with 0 errors, 1 highlight.js warning is expected)
4. **Extension registration**: `jupyter labextension list` shows `enabled OK`
5. **Server extension import**: `python -c "from jupyterlab_llm_assistant.serverextension import load_jupyter_server_extension"` must succeed
