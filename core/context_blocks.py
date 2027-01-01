"""预输入积木块管理器（保留 v1 返璞归真、按需勾选的设定块理念）。

从 `workspace/blocks/*.md` 加载设定积木块，支持可选 YAML frontmatter（title / enabled / priority），
提供按名称启用/禁用和实时 Token 估算。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import yaml

from core.llm_client import estimate_tokens

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?", flags=re.S)


@dataclass
class ContextBlock:
    name: str
    title: str
    content: str
    path: Path | None = None
    enabled: bool = True
    priority: int = 100
    token_estimate: int = 0

    def __post_init__(self) -> None:
        self.content = self.content.strip()
        if self.token_estimate <= 0:
            self.token_estimate = estimate_tokens(self.content)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "enabled": self.enabled,
            "priority": self.priority,
            "token_estimate": self.token_estimate,
            "path": str(self.path) if self.path else None,
        }


class ContextBlockManager:
    """管理可按需勾选的 Markdown 设定积木块。"""

    def __init__(self, blocks_dir: str | Path | None = None) -> None:
        self.blocks_dir = Path(blocks_dir) if blocks_dir is not None else None
        self._blocks: dict[str, ContextBlock] = {}
        if self.blocks_dir is not None and self.blocks_dir.exists():
            self.load_from_dir(self.blocks_dir)

    def load_from_dir(self, blocks_dir: str | Path) -> list[ContextBlock]:
        """从目录加载所有 *.md 和 *.txt 积木块。"""
        directory = Path(blocks_dir)
        self.blocks_dir = directory
        self._blocks.clear()
        if not directory.exists():
            return []

        loaded: list[ContextBlock] = []
        files = sorted(
            [p for p in directory.iterdir() if p.is_file() and p.suffix.lower() in {".md", ".txt"}],
            key=lambda p: p.name.lower(),
        )
        for fpath in files:
            raw = fpath.read_text(encoding="utf-8", errors="replace")
            block = self._parse_markdown_block(fpath, raw)
            self._blocks[block.name] = block
            loaded.append(block)
        return self.list_blocks()

    @staticmethod
    def _parse_markdown_block(path: Path, raw_text: str) -> ContextBlock:
        meta: dict[str, Any] = {}
        body = raw_text
        match = _FRONTMATTER_RE.match(raw_text)
        if match:
            try:
                parsed = yaml.safe_load(match.group(1))
                if isinstance(parsed, dict):
                    meta = parsed
            except yaml.YAMLError:
                meta = {}
            body = raw_text[match.end() :]

        name = str(meta.get("name") or path.stem)
        title = str(meta.get("title") or name)
        enabled = bool(meta.get("enabled", True))
        try:
            priority = int(meta.get("priority", 100))
        except (TypeError, ValueError):
            priority = 100

        return ContextBlock(
            name=name,
            title=title,
            content=body.strip(),
            path=path,
            enabled=enabled,
            priority=priority,
        )

    def add_block(
        self,
        name: str,
        content: str,
        *,
        title: str | None = None,
        enabled: bool = True,
        priority: int = 100,
        path: Path | None = None,
    ) -> ContextBlock:
        block = ContextBlock(
            name=name,
            title=title or name,
            content=content,
            path=path,
            enabled=enabled,
            priority=priority,
        )
        self._blocks[name] = block
        return block

    def enable(self, name: str) -> bool:
        if name not in self._blocks:
            return False
        self._blocks[name].enabled = True
        return True

    def disable(self, name: str) -> bool:
        if name not in self._blocks:
            return False
        self._blocks[name].enabled = False
        return True

    def set_enabled(self, names: Iterable[str]) -> None:
        """只启用指定名称的积木块，其余全部禁用。"""
        target = set(names)
        for name, block in self._blocks.items():
            block.enabled = name in target

    def list_blocks(self) -> list[ContextBlock]:
        return sorted(self._blocks.values(), key=lambda b: (b.priority, b.name))

    def get_enabled_blocks(self) -> list[ContextBlock]:
        return [b for b in self.list_blocks() if b.enabled and b.content]

    def estimate_tokens(self, only_enabled: bool = True) -> int:
        blocks = self.get_enabled_blocks() if only_enabled else self.list_blocks()
        if not blocks:
            return 0
        if only_enabled:
            return estimate_tokens(self.render_prompt())
        return sum(b.token_estimate for b in blocks)

    def render_prompt(self) -> str:
        """将当前已勾选的积木块拼装为透明、易读的设定上下文。"""
        enabled = self.get_enabled_blocks()
        if not enabled:
            return ""
        sections = [f"【{b.title}】\n{b.content}" for b in enabled]
        return "\n\n".join(sections)

    def get_summary(self) -> dict[str, Any]:
        enabled = self.get_enabled_blocks()
        return {
            "blocks_dir": str(self.blocks_dir) if self.blocks_dir else None,
            "total_blocks": len(self._blocks),
            "enabled_blocks": [b.name for b in enabled],
            "disabled_blocks": [b.name for b in self.list_blocks() if not b.enabled],
            "enabled_token_estimate": self.estimate_tokens(only_enabled=True),
            "blocks": [b.to_dict() for b in self.list_blocks()],
        }
