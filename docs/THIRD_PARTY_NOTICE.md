# Third-Party Open Source Notice

This project (`剧坊 Studio / ShortDrama Studio`) intentionally reuses the deterministic project management, cross-document markdown validation, and view parsing scripts from the MIT-licensed `short-drama` Agent skill suite under `vendor/short_drama/`:

- `vendor/short_drama/scripts/project_tool.py` (MIT License)
- `vendor/short_drama/scripts/creator_markdown_check.py` (MIT License)
- `vendor/short_drama/scripts/creator_views.py` (MIT License)
- `vendor/short_drama/assets/project-template/short-drama.json` (MIT License)

All visual pipeline state-machine orchestration (`app/skill_bridge.py`), multi-stage LLM execution & fallback (`app/llm_stage_runner.py`), pre-spend HITL Cost Gate with SHA-256 tamper invalidation (`app/hitl_cost_gate.py`), FastAPI REST API (`app/main.py`), Apple-style interactive studio console (`web/index.html`), sample episode seed, and automated test suite (`tests/test_studio.py`) are original engineering work built on top of that MIT foundation.
