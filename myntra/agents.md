# Add Agents Fast — Minimal Steps

This is the simple flow: copy once (if you want), and configure everything else in the Admin UI. No new Python code required for generic agents.

- Admin UI: http://localhost:8080/admin/
- Deploy script: `myntra\\deploy\\windows.bat`

---

## What you do (TL;DR)

- Pick a new agent id (e.g., `returns`, `warranty`).
- Add a 1-time YAML block in `agents.yaml` for the agent.
- Use the Admin UI to set routing metadata and write the prompt.
- Use the Admin UI to add the MCP server entry (if the agent needs tools).
- Start a new session and test.

---

## Step 1 — Choose an id and label

- `id`: lowercase, snake_case (examples: `returns`, `warranty_claims`).
- `ui_type`: label to show in the client (examples: `returns`, `warranty`).

## Step 2 — Create the agent from the UI (recommended)

- In the Admin UI sidebar, click “New Agent”.
- Enter:
  - id (snake_case)
  - UI label (defaults to id)
  - Display name and optional description
- The UI creates a minimal entry in `agents.yaml` with `class: agents.generic.agent.GenericMCPAgent` for you.

Notes:
- No Python code to copy. One generic class supports all ids.
- If you like a folder per agent for clarity, create only the prompt folder: `myntra/src/agents/<id>/templates/` (no code needed).

## Step 3 — Write the prompt (UI)

- Admin UI → select your new agent → Prompt tab → write/paste your template → Save.
- Saves to `myntra/src/agents/<id>/templates/prompt.j2` with backups in `logs/config_backups/`.

## Step 4 — Set routing metadata (UI)

- Admin UI → Metadata form → set `name`, `description`, `hints`, and `ui_type` if you want.
- Click “Save Metadata”.

## Step 5 — Configure tools (MCP) if needed (UI)

- Admin UI → MCP tab → add a new server with `agent_id` equal to your new id and a URL (e.g., `http://127.0.0.1:8795`).
- Save. Start your MCP server (stateless FastAPI). The agent auto-discovers tools for this id.

## Step 6 — Test

- Click “Reload Cache” (optional; new sessions auto-reload).
- Start a new call. The router sees your agent and can transfer to it (`route_to_agent(issue_type="returns")`).

---

## Optional: Copy a folder (organization only)

You do not need to copy Python code. If you prefer one folder per agent:
- Create: `myntra/src/agents/<id>/templates/prompt.j2`.
- Keep the class path in `agents.yaml` as `agents.generic.agent.GenericMCPAgent`.
- Do not duplicate/rename the Python class; the generic class already handles multiple ids.

---

## FAQ

- Do I ever write Python to add a generic agent?
  - No. Just add one YAML block and edit the prompt in the UI.
- Can I add tools later?
  - Yes. Add an MCP server for this agent id in the MCP editor (UI), start that server, and the tools auto-appear.
- Can I use UI only, without touching files?
  - Almost. Today you add the initial YAML entry once. Everything else (prompt, metadata, MCP) is via UI.
- Why don’t changes affect a live call?
  - For stability. Prompts/configs apply to new sessions. Start a new call to see changes.

---

## Example: Create two agents quickly

1) returns
- agents.yaml: block with `class: agents.generic.agent.GenericMCPAgent`
- Prompt (UI): create template
- MCP (UI): add server with `agent_id: returns` on port 8795

2) warranty
- agents.yaml: block with `class: agents.generic.agent.GenericMCPAgent`
- Prompt (UI): create template
- MCP (UI): add server with `agent_id: warranty` on port 8796

Start new sessions; route via `returns` or `warranty`.

---

## Troubleshooting (short)
- New agent not visible? Check `agents.yaml` id/ui_type and YAML syntax.
- Prompt not updating? Save in UI, then start a new session.
- Tools not showing? Confirm MCP server is running and `agent_id` matches.
- Rollback? Use backups in `logs/config_backups/`.
