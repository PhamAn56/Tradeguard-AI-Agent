"""Skill discovery (S3-02). `app/skills/<name>/SKILL.md` is the single source.

A Skill = instructions + a tool allowlist + the obligations that activate it.
Only SKILL.md files with front matter `status: implemented` are loaded as
active; scaffolded templates are listed but never offered to the Agent.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

SKILLS_DIR = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Skill:
    skill_id: str
    name: str
    status: str
    version: str
    mode: str  # investigate | explain
    activates_on: tuple[str, ...]
    tools: tuple[str, ...]
    instructions: str
    path: str = field(default="", compare=False)

    @property
    def active(self) -> bool:
        return self.status == "implemented"

    def applies_to(self, open_obligations: list[str]) -> bool:
        return "ANY" in self.activates_on or bool(set(self.activates_on) & set(open_obligations))


def _split_list(v: str) -> tuple[str, ...]:
    return tuple(x.strip() for x in v.split(",") if x.strip())


def parse_skill(text: str, path: str = "") -> Skill:
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", text, re.S)
    if not m:
        sid = re.search(r"\*\*Skill ID\*\*:\s*`([^`]+)`", text)
        name = re.search(r"^#\s*[^:]+:\s*(.+)$", text, re.M)
        return Skill(sid.group(1) if sid else Path(path).parent.name, name.group(1).strip() if name else "",
                     "scaffolded", "0", "investigate", (), (), "", path)
    meta = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    body = m.group(2)
    ins = re.search(r"## Instructions\s*\n(.*?)(?:\n## |\Z)", body, re.S)
    return Skill(meta["id"], meta.get("name", ""), meta.get("status", "draft"), meta.get("version", "0"),
                 meta.get("mode", "investigate"), _split_list(meta.get("activates_on", "")),
                 _split_list(meta.get("tools", "")), (ins.group(1).strip() if ins else ""), path)


def load_skills(root: Path = SKILLS_DIR) -> dict[str, Skill]:
    out = {}
    for p in sorted(root.glob("*/SKILL.md")):
        s = parse_skill(p.read_text(encoding="utf-8"), str(p))
        out[s.skill_id] = s
    return out


def active_skills(open_obligations: list[str], mode: str = "investigate", root: Path = SKILLS_DIR) -> list[Skill]:
    return [s for s in load_skills(root).values() if s.active and s.mode == mode and s.applies_to(open_obligations)]
