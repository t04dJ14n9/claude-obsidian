"""Agent setup as part of the knowledge base (design section 4.9, decision D14).

* `kb agent inventory` writes `<agent>/inventory.md`: the names of the skills,
  plugins, MCP servers and hooks the vault's agent setup uses, read from
  `.claude/settings.json`, `.claude/skills/`, `.claude/agents/` and `.mcp.json`.
  Only names and descriptions are written. `settings.local.json`, `.env`
  files, environment values and command arguments are never read into the note.
* `kb agent import DIR` copies one skill folder into `<agent>/skills/<name>/`
  so it is versioned with the knowledge. It copies, never moves; it refuses
  symbolic links and secret-looking files.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from . import yamlish
from .core import KbError, Plan, TOOL_ACTOR, Vault, slugify, utc_now
from .notes import relative_link

SECRET_NAMES = {".env", ".envrc", "settings.local.json", "credentials.json", ".netrc", "id_rsa", "id_ed25519"}
SECRET_SUFFIXES = (".pem", ".key", ".p12", ".pfx")
MAX_IMPORT_BYTES = 5 * 1024 * 1024


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _skill_description(skill_md: Path) -> str:
    try:
        front, _, _ = yamlish.split_frontmatter(skill_md.read_text(encoding="utf-8"))
        meta = yamlish.loads(front) if front else {}
    except (OSError, yamlish.YamlError):
        return ""
    value = (meta or {}).get("description") if isinstance(meta, dict) else ""
    return " ".join(str(value or "").split())[:200]


def inventory(vault: Vault) -> dict[str, list[dict[str, str]]]:
    root = vault.root
    claude = root / ".claude"
    result: dict[str, list[dict[str, str]]] = {"skills": [], "agents": [], "plugins": [], "mcp_servers": [], "hooks": []}
    for skill in sorted((claude / "skills").glob("*/SKILL.md")) if (claude / "skills").is_dir() else []:
        result["skills"].append({"name": skill.parent.name, "description": _skill_description(skill)})
    for agent in sorted((claude / "agents").glob("*.md")) if (claude / "agents").is_dir() else []:
        result["agents"].append({"name": agent.stem, "description": _skill_description(agent)})
    settings = _read_json(claude / "settings.json")
    for name, enabled in sorted((settings.get("enabledPlugins") or {}).items()):
        result["plugins"].append({"name": str(name), "description": "enabled" if enabled else "disabled"})
    for event in sorted((settings.get("hooks") or {}).keys()):
        result["hooks"].append({"name": str(event), "description": "hook event configured"})
    for name in sorted((_read_json(root / ".mcp.json").get("mcpServers") or {}).keys()):
        result["mcp_servers"].append({"name": str(name), "description": "project MCP server"})
    return result


def plan_inventory(vault: Vault) -> Plan:
    data = inventory(vault)
    path = vault.folder("agent") / "inventory.md"
    meta = {
        "type": "Agent Inventory",
        "title": "Agent setup",
        "description": "Skills, plugins, MCP servers and hooks this vault's agent uses, by name.",
        "generated": {"by": TOOL_ACTOR, "at": utc_now()},
    }
    lines = ["---", yamlish.dump_mapping(meta).rstrip("\n"), "---", "# Agent setup", ""]
    lines.append("Names only. Settings values, local settings and secrets are never copied here.")
    labels = {"skills": "Skills", "agents": "Subagents", "plugins": "Plugins", "mcp_servers": "MCP servers", "hooks": "Hooks"}
    imported = vault.folder("agent") / "skills"
    for key, label in labels.items():
        lines += ["", f"## {label}", ""]
        if not data[key]:
            lines.append("None.")
        for entry in data[key]:
            name = entry["name"]
            if key == "skills" and (imported / name / "SKILL.md").is_file():
                name = f"[{name}]({relative_link(path, imported / name / 'SKILL.md')})"
            lines.append(f"* {name}" + (f" - {entry['description']}" if entry["description"] else ""))
    text = "\n".join(lines) + "\n"
    plan = Plan("agent-inventory")
    if path.is_file():
        old = path.read_text(encoding="utf-8")
        # Keep generated.at when nothing but the timestamp would change.
        if old.split("---", 2)[-1] == text.split("---", 2)[-1]:
            return plan
    plan.add(vault, path, text)
    plan.log_entry = f"**Agent**: refreshed the [agent setup]({vault.rel(path)}) inventory"
    plan.reindex = [vault.folder("agent")]
    return plan


def plan_import(vault: Vault, source: Path, name: str | None = None) -> Plan:
    source = source.expanduser().resolve()
    if not (source / "SKILL.md").is_file():
        raise KbError("not_a_skill", f"{source} has no SKILL.md")
    slug = slugify(name or source.name)
    target = vault.folder("agent") / "skills" / slug
    if target.exists():
        raise KbError("exists", f"{vault.vault_rel(target)} already exists")
    plan = Plan("agent-import")
    total = 0
    for path in sorted(source.rglob("*")):
        rel = path.relative_to(source)
        if any(part.startswith(".git") for part in rel.parts):
            continue
        if path.is_symlink():
            raise KbError("symlink", f"{rel} is a symbolic link; copy the skill without links")
        if path.is_dir():
            continue
        lowered = path.name.lower()
        if lowered in SECRET_NAMES or lowered.startswith(".env") or lowered.endswith(SECRET_SUFFIXES):
            raise KbError("secret_file", f"{rel} looks like a secret; remove it before importing")
        total += path.stat().st_size
        if total > MAX_IMPORT_BYTES:
            raise KbError("too_large", f"the skill is larger than {MAX_IMPORT_BYTES} bytes")
        data = path.read_bytes()
        if rel.as_posix() == "SKILL.md":
            # `type: Skill` makes the skill an OKF concept; Claude Code ignores unknown keys.
            text = data.decode("utf-8")
            front, _, _ = yamlish.split_frontmatter(text)
            meta = yamlish.loads(front) if front else None
            if not isinstance(meta, dict) or not meta.get("type"):
                data = yamlish.set_key(text, "type", "Skill").encode("utf-8")
        plan.add_create(vault, target / rel, data)
    plan.log_entry = f"**Agent**: imported the skill [{slug}]({vault.rel(target / 'SKILL.md')})"
    plan.messages.append("SKILL.md gets `type: Skill` so it is also a knowledge note; Claude Code ignores the extra key")
    return plan
