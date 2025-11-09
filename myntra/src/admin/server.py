"""
Admin API for configuring agents, prompts, and MCP settings.

Endpoints are designed for a single-node dev/test setup and can be evolved to
multi-tenant storage later. Uses atomic writes and timestamped backups.
"""

from __future__ import annotations

import os
import io
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Request, Header, Depends
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
import yaml

# Load .env if present
try:
    from dotenv import load_dotenv
    env_path = Path(__file__).resolve().parents[3] / '.env'  # repo/.env
    if env_path.exists():
        load_dotenv(env_path)
except Exception:
    pass


APP_NAME = "Myntra Admin API"
DEFAULT_ADMIN_HOST = os.getenv("ADMIN_HOST", "127.0.0.1")
DEFAULT_ADMIN_PORT = int(os.getenv("ADMIN_PORT", "8799"))
ADMIN_API_KEY = os.getenv("ADMIN_API_KEY", os.getenv("ADMIN_KEY", ""))

REPO_ROOT = Path(__file__).resolve().parents[3]
SRC_ROOT = REPO_ROOT / "myntra" / "src"
CONFIG_ROOT = REPO_ROOT / "myntra" / "config"
PROMPTS_ROOT = CONFIG_ROOT / "prompts"
LOGS_ROOT = REPO_ROOT / "logs"
BACKUPS_ROOT = LOGS_ROOT / "config_backups"

AGENTS_YAML = CONFIG_ROOT / "agents.yaml"
MCP_YAML = CONFIG_ROOT / "mcp.yaml"


def ensure_dirs():
    for p in (LOGS_ROOT, BACKUPS_ROOT, PROMPTS_ROOT):
        try:
            p.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass


def iso_stamp() -> str:
    return datetime.now().strftime("%Y%m%dT%H%M%S")


def atomic_write(path: Path, data: str) -> str:
    """Write text atomically and return backup path if a prior file existed."""
    ensure_dirs()
    backup_path = ""
    if path.exists():
        backup_path = str((BACKUPS_ROOT / f"{path.name}.{iso_stamp()}.bak").resolve())
        try:
            path.replace(Path(backup_path))
        except Exception:
            # If replace fails (e.g., cross-device), copy content
            try:
                content = path.read_bytes()
                Path(backup_path).write_bytes(content)
            except Exception:
                backup_path = ""

    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(data, encoding="utf-8")
    os.replace(tmp_path, path)
    return backup_path


def load_yaml(path: Path) -> Dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(str(path))
    text = path.read_text(encoding="utf-8")
    data = yaml.safe_load(text) or {}
    if not isinstance(data, dict):
        raise ValueError("YAML root must be a mapping")
    return data


def dump_yaml(data: Dict[str, Any]) -> str:
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


class RoutingMeta(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    hints: Optional[List[str]] = None


class AgentEntry(BaseModel):
    id: str
    class_path: str = Field(alias="class")
    ui_type: str
    template: Optional[str] = None
    tools: Optional[List[str]] = None
    routing: Optional[RoutingMeta] = None


class AgentUpdate(BaseModel):
    ui_type: Optional[str] = None
    template: Optional[str] = None
    routing: Optional[RoutingMeta] = None


class AgentCreate(BaseModel):
    id: str
    ui_type: str
    class_path: Optional[str] = Field(default="agents.generic.agent.GenericMCPAgent", alias="class")
    routing: Optional[RoutingMeta] = None


class PromptUpdate(BaseModel):
    template_text: str


class MCPUpdate(BaseModel):
    yaml_text: str


def auth_guard(x_admin_key: Optional[str] = Header(default=None, alias="X-Admin-Key")):
    # Only enforce for write operations; dependency will be wired only there
    if not ADMIN_API_KEY:
        return True
    if not x_admin_key or x_admin_key != ADMIN_API_KEY:
        raise HTTPException(status_code=401, detail="Unauthorized: invalid admin key")
    return True


def _read_agents_yaml() -> Dict[str, Any]:
    return load_yaml(AGENTS_YAML)


def _write_agents_yaml(data: Dict[str, Any]) -> str:
    # Minimal validation: ensure 'agents' is a list and ids/ui_type unique
    agents = data.get("agents")
    if not isinstance(agents, list):
        raise HTTPException(status_code=400, detail="Invalid agents.yaml: 'agents' must be a list")
    ids = []
    ui = []
    for a in agents:
        if not isinstance(a, dict):
            continue
        aid = str(a.get("id") or "").strip()
        if not aid:
            raise HTTPException(status_code=400, detail="Agent missing id")
        if aid in ids:
            raise HTTPException(status_code=400, detail=f"Duplicate agent id: {aid}")
        ids.append(aid)
        label = str(a.get("ui_type") or "").strip()
        if label:
            if label in ui:
                raise HTTPException(status_code=400, detail=f"Duplicate ui_type: {label}")
            ui.append(label)
    yaml_text = dump_yaml(data)
    backup = atomic_write(AGENTS_YAML, yaml_text)
    # Invalidate registry cache in-process (if someone runs Admin API within same process)
    try:
        from core import agent_registry
        setattr(agent_registry, "_REGISTRY", None)
    except Exception:
        pass
    return backup


def _default_prompt_file(agent_id: str) -> Path:
    """Always resolve the in-repo default prompt path.

    Per product requirement, prompts are edited in-place at:
    myntra/src/agents/<agent_id>/templates/prompt.j2
    """
    return (SRC_ROOT / "agents" / agent_id / "templates" / "prompt.j2").resolve()


app = FastAPI(title=APP_NAME, version="0.1.0")

allowed_origins = [
    "http://localhost:8080",
    "http://127.0.0.1:8080",
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"]
)


@app.get("/health")
def health():
    return {"status": "ok", "app": APP_NAME, "host": DEFAULT_ADMIN_HOST, "port": DEFAULT_ADMIN_PORT}


@app.get("/admin/agents")
def list_agents():
    data = _read_agents_yaml()
    agents = data.get("agents") or []
    result: List[Dict[str, Any]] = []
    for a in agents:
        if not isinstance(a, dict):
            continue
        result.append({
            "id": a.get("id"),
            "class": a.get("class"),
            "ui_type": a.get("ui_type"),
            "template": a.get("template"),
            "routing": a.get("routing"),
            "has_override": bool(a.get("template")),
        })
    return {"agents": result}


@app.post("/admin/agents")
def create_agent(payload: AgentCreate, _: bool = Depends(auth_guard)):
    data = _read_agents_yaml()
    agents = data.get("agents")
    if not isinstance(agents, list):
        raise HTTPException(status_code=400, detail="Invalid agents.yaml: 'agents' must be a list")

    new_id = payload.id.strip()
    if not new_id:
        raise HTTPException(status_code=400, detail="Agent id is required")

    # Basic id validation
    import re
    if not re.match(r"^[a-z][a-z0-9_]*$", new_id):
        raise HTTPException(status_code=400, detail="Agent id must be snake_case and start with a letter")

    # Uniqueness checks
    if any(isinstance(a, dict) and a.get("id") == new_id for a in agents):
        raise HTTPException(status_code=400, detail=f"Agent id already exists: {new_id}")
    if any(isinstance(a, dict) and a.get("ui_type") == payload.ui_type for a in agents):
        raise HTTPException(status_code=400, detail=f"ui_type already in use: {payload.ui_type}")

    entry: Dict[str, Any] = {
        "id": new_id,
        "class": payload.class_path or "agents.generic.agent.GenericMCPAgent",
        "ui_type": payload.ui_type,
    }
    if payload.routing is not None:
        entry["routing"] = payload.routing.dict(exclude_none=True)

    agents.append(entry)
    data["agents"] = agents

    backup = _write_agents_yaml(data)

    # Do not create prompt file here; saving via PUT /prompt will create folders atomically
    return {"ok": True, "backup": backup, "agent": entry}


@app.get("/admin/agents/{agent_id}")
def get_agent(agent_id: str):
    data = _read_agents_yaml()
    for a in data.get("agents", []):
        if isinstance(a, dict) and a.get("id") == agent_id:
            return a
    raise HTTPException(status_code=404, detail="Agent not found")


@app.put("/admin/agents/{agent_id}")
def update_agent(agent_id: str, payload: AgentUpdate, _: bool = Depends(auth_guard)):
    data = _read_agents_yaml()
    found = False
    for idx, a in enumerate(data.get("agents", [])):
        if isinstance(a, dict) and a.get("id") == agent_id:
            found = True
            if payload.ui_type is not None:
                a["ui_type"] = payload.ui_type
            if payload.template is not None:
                a["template"] = payload.template
            if payload.routing is not None:
                # Merge routing fields
                routing = a.get("routing") if isinstance(a.get("routing"), dict) else {}
                for k, v in payload.routing.dict(exclude_none=True).items():
                    routing[k] = v
                a["routing"] = routing
            data["agents"][idx] = a
            break
    if not found:
        raise HTTPException(status_code=404, detail="Agent not found")
    backup = _write_agents_yaml(data)
    return {"ok": True, "backup": backup}


@app.get("/admin/agents/{agent_id}/prompt")
def get_prompt(agent_id: str):
    # Ignore any overrides; always read the in-repo default template
    prompt_file = _default_prompt_file(agent_id)
    if not prompt_file.exists():
        raise HTTPException(status_code=404, detail=f"Prompt file not found: {prompt_file}")
    text = prompt_file.read_text(encoding="utf-8")
    return {"path": str(prompt_file), "text": text}


@app.put("/admin/agents/{agent_id}/prompt")
def put_prompt(agent_id: str, payload: PromptUpdate, _: bool = Depends(auth_guard)):
    """Write prompt directly to in-repo template and remove any overrides.

    - Saves to myntra/src/agents/<id>/templates/prompt.j2
    - If agents.yaml has a 'template' override for this agent, remove it.
    - Returns backup info for the prompt file and agents.yaml (if modified).
    """
    target_file = _default_prompt_file(agent_id)
    target_file.parent.mkdir(parents=True, exist_ok=True)

    # Backup existing prompt if present
    backup = ""
    if target_file.exists():
        backup = str((BACKUPS_ROOT / f"{agent_id}.prompt.j2.{iso_stamp()}.bak").resolve())
        try:
            target_file.replace(Path(backup))
        except Exception:
            try:
                Path(backup).write_bytes(target_file.read_bytes())
            except Exception:
                backup = ""

    # Atomic write new prompt
    tmp = target_file.with_suffix(".j2.tmp")
    tmp.write_text(payload.template_text, encoding="utf-8")
    os.replace(tmp, target_file)

    # Remove any template override from agents.yaml for this agent
    agents_backup = ""
    data = _read_agents_yaml()
    changed = False
    for idx, a in enumerate(data.get("agents", [])):
        if isinstance(a, dict) and a.get("id") == agent_id:
            if "template" in a:
                try:
                    del a["template"]
                    changed = True
                except Exception:
                    pass
            data["agents"][idx] = a
            break
    if changed:
        agents_backup = _write_agents_yaml(data)

    return {"ok": True, "prompt_path": str(target_file), "prompt_backup": backup, "agents_backup": agents_backup}


@app.post("/admin/agents/{agent_id}/prompt/preview")
def preview_prompt(agent_id: str, payload: PromptUpdate):
    # Render with a safe sample context
    try:
        from jinja2 import Environment
        env = Environment(autoescape=False, trim_blocks=True, lstrip_blocks=True)
        template = env.from_string(payload.template_text)
        sample_ctx = {
            "current_date": datetime.now().strftime("%B %d, %Y"),
            "order_context": "(sample summary)",
            "specialists": [],
            "allowed_ids": [],
            "available_tools": [],
            "mcp_mode": True,
            "session_id": "preview-session",
        }
        rendered = template.render(**sample_ctx)
        return {"ok": True, "rendered": rendered}
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Render failed: {e}")


@app.get("/admin/mcp")
def get_mcp():
    text = MCP_YAML.read_text(encoding="utf-8") if MCP_YAML.exists() else ""
    return {"path": str(MCP_YAML), "text": text}


@app.put("/admin/mcp")
def put_mcp(payload: MCPUpdate, _: bool = Depends(auth_guard)):
    # Validate YAML loads
    try:
        data = yaml.safe_load(payload.yaml_text) or {}
        if not isinstance(data, dict):
            raise ValueError("YAML root must be a mapping")
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid YAML: {e}")
    backup = atomic_write(MCP_YAML, payload.yaml_text)
    # No live restart; new sessions will use updated config
    return {"ok": True, "backup": backup}


@app.post("/admin/reload")
def reload_configs(_: bool = Depends(auth_guard)):
    # Invalidate in-process caches
    try:
        from core import agent_registry
        setattr(agent_registry, "_REGISTRY", None)
    except Exception:
        pass
    # MCPManager singleton is set at runtime in multi_agent entry; nothing to do here
    return {"ok": True}


if __name__ == "__main__":
    # Allow direct invocation: python -m myntra.src.admin.server
    import uvicorn
    host = DEFAULT_ADMIN_HOST
    port = DEFAULT_ADMIN_PORT
    reload = os.getenv("ADMIN_RELOAD", "false").lower() == "true"
    uvicorn.run(
        app if not reload else "src.admin.server:app",
        host=host,
        port=port,
        reload=reload,
        log_level="info",
        access_log=True,
    )
