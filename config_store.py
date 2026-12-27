"""Per-guild persistent configuration store for discord-vc-notify-bot."""

from __future__ import annotations

import copy
import base64
import json
import os
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

VALID_MENTION_MODES = ("none", "here", "everyone", "role")
MIN_COOLDOWN_SECONDS = 0
MAX_COOLDOWN_SECONDS = 3600

DEFAULT_GUILD_CONFIG: dict[str, Any] = {
    "enabled": True,
    "notify_channel_id": None,
    "mention_mode": "none",
    "mention_role_id": None,
    "excluded_vc_ids": [],
    "cooldown_seconds": 60,
}


def clamp_cooldown(seconds: int) -> int:
    """Clamp cooldown seconds into the allowed [0, 3600] range."""
    return max(MIN_COOLDOWN_SECONDS, min(MAX_COOLDOWN_SECONDS, int(seconds)))


class ConfigStore:
    """Stores per-guild bot settings in a JSON file with atomic writes."""

    def __init__(self, path: str | os.PathLike[str] | None = None) -> None:
        raw_path = path if path is not None else os.environ.get("CONFIG_PATH", "guild_settings.json")
        self.path = Path(raw_path)
        self.github_repo = os.environ.get("CONFIG_GITHUB_REPO")
        self.github_token = os.environ.get("CONFIG_GITHUB_TOKEN")
        self.github_branch = os.environ.get("CONFIG_GITHUB_BRANCH", "bot-config")
        if bool(self.github_repo) != bool(self.github_token):
            raise ValueError("CONFIG_GITHUB_REPO and CONFIG_GITHUB_TOKEN must be set together")
        self._github_sha: str | None = None
        self._data: dict[str, dict[str, Any]] = {}
        self._load()

    def _github_request(self, method: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        assert self.github_repo and self.github_token
        url = f"https://api.github.com/repos/{self.github_repo}/contents/guild_settings.json"
        if method == "GET":
            url += "?" + urllib.parse.urlencode({"ref": self.github_branch})
        body = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = urllib.request.Request(
            url, data=body, method=method,
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {self.github_token}",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "discord-vc-notify-bot",
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.load(response)

    def _load(self) -> None:
        if self.github_repo:
            try:
                item = self._github_request("GET")
            except urllib.error.HTTPError as exc:
                if exc.code != 404:
                    raise RuntimeError("Failed to load GitHub configuration") from exc
                exc.close()
                self._data = {}
                self._github_sha = None
                return
            self._github_sha = item["sha"]
            loaded = json.loads(base64.b64decode(item["content"]).decode("utf-8"))
            if not isinstance(loaded, dict):
                raise ValueError("GitHub configuration must be a JSON object")
            self._data = {str(k): v for k, v in loaded.items() if isinstance(v, dict)}
            return
        if not self.path.exists():
            self._data = {}
            return
        try:
            content = self.path.read_text(encoding="utf-8").strip()
            if not content:
                self._data = {}
                return
            loaded = json.loads(content)
            if isinstance(loaded, dict):
                self._data = {
                    str(k): v for k, v in loaded.items() if isinstance(v, dict)
                }
            else:
                self._data = {}
        except (OSError, json.JSONDecodeError):
            self._data = {}

    def _save(self) -> None:
        if self.github_repo:
            payload: dict[str, Any] = {
                "message": "Update VC notification settings",
                "branch": self.github_branch,
                "content": base64.b64encode(json.dumps(self._data, ensure_ascii=False, indent=2).encode("utf-8")).decode("ascii"),
            }
            if self._github_sha:
                payload["sha"] = self._github_sha
            result = self._github_request("PUT", payload)
            self._github_sha = result["content"]["sha"]
            return
        parent = self.path.parent
        parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".guild_settings_", suffix=".tmp", dir=str(parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(self._data, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, self.path)
        except Exception:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            raise

    def get_guild_config(self, guild_id: int) -> dict[str, Any]:
        """Return a fresh copy of a guild's config merged with defaults."""
        merged = copy.deepcopy(DEFAULT_GUILD_CONFIG)
        stored = self._data.get(str(guild_id), {})
        for key in DEFAULT_GUILD_CONFIG:
            if key in stored:
                merged[key] = copy.deepcopy(stored[key])

        if merged["mention_mode"] not in VALID_MENTION_MODES:
            merged["mention_mode"] = "none"
        merged["cooldown_seconds"] = clamp_cooldown(merged["cooldown_seconds"])
        if not isinstance(merged["excluded_vc_ids"], list):
            merged["excluded_vc_ids"] = []
        else:
            merged["excluded_vc_ids"] = [int(v) for v in merged["excluded_vc_ids"]]
        return merged

    def update_guild_config(self, guild_id: int, **kwargs: Any) -> dict[str, Any]:
        """Update one or more settings for a guild and persist atomically."""
        cfg = self.get_guild_config(guild_id)
        for key, value in kwargs.items():
            if key not in DEFAULT_GUILD_CONFIG:
                raise ValueError(f"Unknown config key: {key}")
            if key == "mention_mode":
                if value not in VALID_MENTION_MODES:
                    raise ValueError(f"Invalid mention_mode: {value}")
                cfg[key] = value
            elif key == "cooldown_seconds":
                cfg[key] = clamp_cooldown(value)
            elif key == "excluded_vc_ids":
                cfg[key] = [int(v) for v in value]
            elif key == "enabled":
                cfg[key] = bool(value)
            else:
                cfg[key] = int(value) if value is not None else None

        key = str(guild_id)
        previous = self._data.get(key)
        self._data[key] = cfg
        try:
            self._save()
        except Exception:
            if previous is None:
                self._data.pop(key, None)
            else:
                self._data[key] = previous
            raise
        return copy.deepcopy(cfg)

    def toggle_excluded_vc(self, guild_id: int, vc_id: int) -> bool:
        """Toggle a voice channel in the exclusion list.

        Returns True if the VC was added (now excluded), False if removed.
        """
        cfg = self.get_guild_config(guild_id)
        excluded: list[int] = cfg["excluded_vc_ids"]
        vc_id_int = int(vc_id)
        if vc_id_int in excluded:
            excluded.remove(vc_id_int)
            added = False
        else:
            excluded.append(vc_id_int)
            added = True
        self.update_guild_config(guild_id, excluded_vc_ids=excluded)
        return added

    @staticmethod
    def format_mention(config: dict[str, Any]) -> str:
        """Return the Discord mention text for the given guild config."""
        mode = config.get("mention_mode", "none")
        if mode == "here":
            return "@here"
        if mode == "everyone":
            return "@everyone"
        if mode == "role":
            role_id = config.get("mention_role_id")
            if role_id:
                return f"<@&{int(role_id)}>"
        return ""
