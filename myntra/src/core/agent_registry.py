"""
Agent Registry (core)

Loads agent specifications from YAML and provides dynamic creation of
agent instances. This is the single source for registry access in the
config-driven architecture.
"""

from __future__ import annotations

import importlib
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional


logger = logging.getLogger(__name__)


@dataclass
class AgentSpec:
    id: str
    class_path: str
    ui_type: str
    template: Optional[str] = None
    tools: Optional[List[str]] = None  # metadata only
    routing: Optional[Dict[str, Any]] = None  # name/description/hints for LLM routing


class AgentRegistry:
    def __init__(
        self,
        specs_by_id: Dict[str, AgentSpec],
        ui_to_id: Dict[str, str],
        routing_map: Dict[str, str],
        runtime: Optional[Dict[str, Any]] = None,
    ) -> None:
        self._specs_by_id = specs_by_id
        self._ui_to_id = ui_to_id
        self._routing_map = routing_map
        self._runtime = runtime or {}

    @classmethod
    def from_file(cls, path: Path) -> "AgentRegistry":
        data = _load_yaml(path)
        if not isinstance(data, dict):
            raise ValueError("Agent registry config is not a mapping")

        specs_by_id: Dict[str, AgentSpec] = {}
        ui_to_id: Dict[str, str] = {}
        routing_map: Dict[str, str] = {}
        runtime: Dict[str, Any] = {}

        agents = data.get("agents") or []
        if not isinstance(agents, list):
            raise ValueError("'agents' must be a list")
        for item in agents:
            if not isinstance(item, dict):
                continue
            aid = str(item.get("id") or "").strip()
            cls_path = str(item.get("class") or "").strip()
            ui_type = str(item.get("ui_type") or "").strip()
            template = item.get("template")
            tools = item.get("tools") if isinstance(item.get("tools"), list) else None
            routing_meta = item.get("routing") if isinstance(item.get("routing"), dict) else None
            if not aid or not cls_path or not ui_type:
                continue
            spec = AgentSpec(aid, cls_path, ui_type, template=template, tools=tools, routing=routing_meta)
            specs_by_id[aid] = spec
            ui_to_id[ui_type] = aid

        rm = data.get("routing_map") or {}
        if isinstance(rm, dict):
            for k, v in rm.items():
                routing_map[str(k)] = str(v)

        rt = data.get("runtime")
        if isinstance(rt, dict):
            runtime = rt

        if not specs_by_id:
            raise ValueError("No valid agents found in config")

        return cls(specs_by_id, ui_to_id, routing_map, runtime=runtime)

    def list_agents(self) -> List[AgentSpec]:
        return list(self._specs_by_id.values())

    def get_by_id(self, agent_id: str) -> Optional[AgentSpec]:
        return self._specs_by_id.get(agent_id)

    def get_by_ui(self, ui_type: str) -> Optional[AgentSpec]:
        aid = self._ui_to_id.get(ui_type)
        return self.get_by_id(aid) if aid else None

    def map_ui_to_id(self, ui_type: str) -> Optional[str]:
        return self._ui_to_id.get(ui_type)

    def resolve_routing_target(self, key: str) -> Optional[str]:
        return self._routing_map.get(key)

    def create(self, agent_id: str, context, *, chat_ctx=None):
        spec = self.get_by_id(agent_id)
        if not spec:
            raise KeyError(f"Unknown agent id: {agent_id}")
        module_name, cls_name = spec.class_path.rsplit(".", 1)
        module = importlib.import_module(module_name)
        cls = getattr(module, cls_name)
        # Try passing agent_id first (for GenericMCPAgent or similar),
        # fall back to legacy signature if unsupported.
        try:
            return cls(context, chat_ctx=chat_ctx, agent_id=agent_id)
        except TypeError:
            return cls(context, chat_ctx=chat_ctx)

    def get_runtime(self) -> Dict[str, Any]:
        return dict(self._runtime)

    def get_runtime_value(self, key: str, default: Any = None) -> Any:
        return self._runtime.get(key, default)


_REGISTRY: Optional[AgentRegistry] = None
_REGISTRY_MTIME: Optional[float] = None


def get_registry() -> AgentRegistry:
    global _REGISTRY, _REGISTRY_MTIME

    base = Path(__file__).resolve().parents[2]  # myntra/
    default_path = base / "config" / "agents.yaml"

    import os
    cfg_path = Path(os.getenv("MYNTRA_AGENT_CONFIG", str(default_path)))

    if not cfg_path.exists():
        raise FileNotFoundError(f"Agent registry file not found: {cfg_path}")

    # Auto-reload on file change: if we have a cached registry and the file mtime
    # hasn't changed, return the cached one. Otherwise, reload.
    try:
        mtime = cfg_path.stat().st_mtime
    except Exception:
        mtime = None

    if _REGISTRY is not None and _REGISTRY_MTIME is not None and mtime == _REGISTRY_MTIME:
        return _REGISTRY

    _REGISTRY = AgentRegistry.from_file(cfg_path)
    _REGISTRY_MTIME = mtime
    logger.info(
        f"Agent registry loaded from {cfg_path} with {len(_REGISTRY.list_agents())} agents"
    )
    try:
        for spec in _REGISTRY.list_agents():
            if spec.tools:
                logger.info(
                    f"Agent '{spec.id}' tools metadata: {len(spec.tools)} entries"
                )
                logger.debug(
                    f"Agent '{spec.id}' tools: {spec.tools}"
                )
    except Exception:
        pass
    try:
        rt = _REGISTRY.get_runtime()
        if rt:
            logger.info(f"Runtime defaults loaded with {len(rt.keys())} keys")
            logger.debug(f"Runtime defaults: {rt}")
    except Exception:
        pass

    return _REGISTRY


def _load_yaml(path: Path) -> Dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    import yaml  # type: ignore
    loaded = yaml.safe_load(text)
    if not isinstance(loaded, dict):
        raise ValueError("Agent registry YAML must be a mapping at the top-level")
    return loaded


__all__ = ["AgentSpec", "AgentRegistry", "get_registry"]
