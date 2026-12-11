"""Workspace-relative per-machine hook configuration each agent adapter owns.

Kept dependency-free so `init`'s plan can show these locations without loading the
adapters (which import subprocess and friends).
"""

CLAUDE_CODE_LOCAL_CONFIG = ".claude/settings.local.json"
CODEX_LOCAL_CONFIG = ".codex/hooks.json"
