# Admin UI + SaaS Readiness Plan (GenericMCPAgent)

This plan proposes a practical path to turn the Myntra multi‑agent system into a configurable B2B SaaS offering with an Admin UI, while keeping the system safe, maintainable, and flexible for varied customer needs.

## Executive Summary

- Ship a config‑first Admin UI to edit prompts, routing metadata, and MCP endpoints per tenant.
- Keep tenant logic outside our runtime via MCP/webhooks; avoid arbitrary code execution.
- Add a reusable GenericMCPAgent so new agents can be created “no‑code” (prompt + MCP tools) later.
- Use atomic writes, versioned backups, and soft reloads so running sessions continue gracefully.

## Scope (MVP → Next)

- MVP (Config‑first):
  - Admin UI: list agents, edit prompts (with preview/versioning), edit routing metadata (name/description/hints/ui mapping), configure MCP servers.
  - Safe config store: atomic writes, timestamped backups, validation, audit log.
  - Soft reload semantics: new sessions use latest config; no agent restarts needed.
- Next (No‑code agents):
  - Introduce GenericMCPAgent class once; tenants can add new agents by cloning a template (name + prompt + MCP bindings) with no new Python.
  - A/B testing of prompts/routing; staged rollouts per tenant.

## Architecture Overview

- Multi‑tenant configuration (phase 1: single‑tenant files; phase 2: per‑tenant storage):
  - Files (MVP): `myntra/config/agents.yaml`, `myntra/config/mcp.yaml`, and prompt overrides under `myntra/config/prompts/<agent_id>/prompt.j2`.
  - Backups: `logs/config_backups/<file>.<ISO>.bak` on every write; atomic replace.
  - Validation: pydantic schema + business rules (unique ids/ui_type, valid class path, safe template render).
- Runtime usage:
  - `AgentRegistry` reads `agents.yaml`; `template_loader` already supports override paths from registry specs.
  - `MCPManager` reads `mcp.yaml`; routing agent discovers tools dynamically.
  - Soft reload: After updates, new sessions pick up changes; current sessions continue.
- Extension boundary (safety):
  - Tenants host their business logic behind MCP endpoints/webhooks; we invoke tools over HTTP/SSE.
  - No untrusted code inside our worker processes.

## Data Model (conceptual)

- Tenant (later): id, name, envs (Dev/Stage/Prod), RBAC policy.
- AgentSpec: id, class_path, ui_type, routing meta (name/description/hints), template override path.
- PromptVersion: agent_id, template_text, created_at, created_by, version_id.
- MCPServer: id, agent_id, transport, url/command, headers (masked in UI), enabled, retry/timeouts.
- AuditLog: actor, action, target, before/after diff, timestamp.

## Admin API (FastAPI)

- Agents
  - GET `/admin/agents` (list)
  - GET `/admin/agents/{id}` (read)
  - PUT `/admin/agents/{id}` (update routing/ui/override path)
  - POST `/admin/agents` (create; optional scaffold)
  - DELETE `/admin/agents/{id}` (soft‑delete/disable or guarded remove)
- Prompts
  - GET `/admin/agents/{id}/prompt` (resolved: override if present, else default)
  - PUT `/admin/agents/{id}/prompt` (write override under `config/prompts/…` + set `spec.template`)
  - POST `/admin/agents/{id}/prompt/preview` (render with safe sample context)
- MCP Config
  - GET `/admin/mcp` (read)
  - PUT `/admin/mcp` (validate + write atomically)
- Validation
  - POST `/admin/validate/agents` (schema + ids/ui_type uniqueness + optional import checks)
  - POST `/admin/validate/mcp` (schema + URL/headers limits)
- Reload
  - POST `/admin/reload` (documented semantics: invalidate caches so new sessions use latest)

Security & Ops:
- Auth: `X-Admin-Key` for write endpoints; CORS allow `http://localhost:8080` for Admin UI origin.
- Size limits: prompt and YAML payload caps; reject over‑large content.
- Atomic writes: write temp → `os.replace`; capture backup path in response.

## Admin UI (client)

- Pages: Dashboard, Agents, Prompt Editor (with diff/preview), MCP Settings, Audit.
- Agents page: id, class, ui label, routing meta (name/description/hints), template override status.
- Prompt editor: syntax highlight, preview (calls preview endpoint), save → new version + backup.
- MCP page: list servers, enable/disable, url, headers (masked), retry/timeouts; validate before save.
- UX guardrails: confirm dialogs; show backup path and “revert” action.

## GenericMCPAgent (No‑Code Agent Template)

Intent: Allow tenants to create new agents without writing Python. One reusable class wraps MCP tools and renders agent‑specific prompts.

Design:
- Class: `agents/generic/agent.py` extends `AgentBase` (already the generic base).
- Tool discovery: uses `get_mcp_manager().get_tool_specs(<agent_id>)` and wraps tools like `RoutingAgent._create_mcp_tool` does.
- Prompting: render `agents/<agent_id>/templates/prompt.j2` or override set via registry (Admin UI will manage override path under `config/prompts/…`).
- Registry: multiple agent ids can point to `agents.generic.agent.GenericMCPAgent`; class receives its own id to locate prompt/tools.

Minimal registry support:
- Option A (no code change): For each new agent, set `class: agents.generic.agent.GenericMCPAgent`; the class introspects its id via registry when constructed.
- Option B (tiny enhancement): Extend `AgentRegistry.create` to pass `agent_id` to the constructor for explicitness.

## Config Reload Strategy

- After writes, new sessions use latest YAML/templates automatically.
- Cache invalidation: clear in‑process registry/MCP caches upon successful write (Admin API can import module and reset globals safely).
- Optional: later add a small control message to refresh prompts within a live session.

## Validation Rules

- Agents YAML: unique `id` and `ui_type`; valid `class` import; routing meta structure; optional template override path existance check.
- MCP YAML: supported transports; url/command presence; header size caps; retry/timeouts within bounds.
- Prompts: Jinja compilation test with a safe context; size limits.

## Deployment & Ops

- Dev: run Admin API on `127.0.0.1:8799`; serve Admin UI from existing static server at `:8080/myntra/admin/`.
- Windows deploy script: add admin server process (similar to MCP server) and capture PID/logs.
- Logging: write changes/audits to `logs/` and stdout; surface last N changes in Admin UI.

## Milestones

1) Read‑only UI (list agents, view prompts, view MCP) — 1–2 days
2) Prompt editor with preview, atomic write + backups, rollback — 2–3 days
3) Agents.yaml editor (routing meta, ui label, template override) — 2 days
4) MCP config editor (validation + save) — 1–2 days
5) Cache invalidation + documented soft reload — 1 day
6) GenericMCPAgent class + example registration — 1–2 days
7) Audit log + basic auth (X‑Admin‑Key) + CORS hardening — 1 day
8) (Optional) A/B prompts and staged rollout per tenant — later

## Risks & Mitigations

- “Match orders by text” tool is referenced but not implemented → either implement or remove reference to avoid confusion in Admin UI.
- Misconfigured class paths in `agents.yaml` → provide import check in validation; highlight in UI.
- Over‑long prompts or invalid Jinja → guard with size limits and compile test.
- Multi‑tenant leap: start single‑tenant; abstract storage so moving to DB/object store is a refactor, not a rewrite.

## Success Criteria

- PM can add/update prompts and routing metadata without Python changes.
- PM can configure MCP endpoints per (future) tenant and see tool discovery working.
- New agent created from a template (GenericMCPAgent) without writing Python.
- Changes are auditable, reversible, and picked up by new sessions without restarts.

---

This plan complements existing MCP integration; the Admin UI focuses on safe configurability and future no‑code agent creation.

