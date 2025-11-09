"""
Template loader utility for agent prompts (Jinja2-only).

Adds support for optional template path override from the Agent Registry.
Defaults to in-repo templates when override is not provided or invalid.

Returns rendered string on success, or None if template is missing or rendering fails.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

from jinja2 import Environment, FileSystemLoader  # type: ignore

def render_agent_template(agent_key: str, template_name: str, context: Dict[str, Any]) -> Optional[str]:
    """Render an agent template using Jinja2; return None on failure.

    Behavior:
    - If a template override path is specified in the registry for this agent,
      resolve and use it (file path or directory containing the template).
    - Otherwise fall back to in-repo default: agents/<agent_key>/templates/<template_name>.
    """
    try:
        # Attempt to get override path from registry (if available)
        override_path: Optional[str] = None
        try:
            from core.agent_registry import get_registry

            reg = get_registry()
            spec = reg.get_by_id(agent_key)
            if spec and getattr(spec, "template", None):
                override_path = spec.template  # type: ignore[attr-defined]
        except Exception:
            # Registry failure shouldn't break default behavior
            override_path = None

        # Resolve default location
        # Resolve default location relative to src root
        src_root = Path(__file__).resolve().parents[1]  # .../src
        agents_dir = src_root / "agents"
        default_tpl_dir = agents_dir / agent_key / "templates"
        default_tpl_file = default_tpl_dir / template_name

        # Try override when provided
        candidate_file: Optional[Path] = None
        if override_path:
            p = Path(override_path)
            if not p.is_absolute():
                # Interpret relative to src root (myntra/src)
                p = (src_root / override_path).resolve()
            if p.is_dir():
                candidate = p / template_name
            else:
                candidate = p
            if candidate.exists():
                candidate_file = candidate

        # Choose file path
        tpl_file = candidate_file if candidate_file is not None else default_tpl_file
        if not tpl_file.exists():
            return None

        env = Environment(
            loader=FileSystemLoader(str(tpl_file.parent.resolve())),
            autoescape=False,
            trim_blocks=True,
            lstrip_blocks=True,
        )
        template = env.get_template(tpl_file.name)
        return template.render(**context)
    except Exception:
        return None
