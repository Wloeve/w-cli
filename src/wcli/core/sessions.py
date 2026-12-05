"""Session persistence, rewind, and Markdown export."""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

SESSIONS_DIR = Path.home() / ".local" / "share" / "w-cli" / "sessions"


@dataclass(slots=True)
class SessionMessage:
    """Single conversation message stored in a session."""

    role: str  # "user" | "assistant" | "system_note"
    content: str
    thinking: str = ""
    attached_files: list[str] = field(default_factory=list)
    stats: str = ""
    timestamp: str = ""


@dataclass(slots=True)
class ChatSession:
    """Serializable conversation state."""

    id: str
    title: str
    created_at: str
    updated_at: str
    profile_id: str
    cwd: str
    messages: list[SessionMessage] = field(default_factory=list)

    @classmethod
    def new(cls, profile_id: str, cwd: str) -> ChatSession:
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        sid = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
        return cls(
            id=sid,
            title="New conversation",
            created_at=now,
            updated_at=now,
            profile_id=profile_id,
            cwd=cwd,
        )

    def refresh_title(self) -> None:
        """Derive a concise session title from the first user prompt."""
        for msg in self.messages:
            if msg.role == "user" and msg.content.strip():
                first_line = msg.content.strip().splitlines()[0]
                self.title = first_line[:60] + ("..." if len(first_line) > 60 else "")
                return
        self.title = "New conversation"

    def append_message(self, msg: SessionMessage) -> None:
        """Append a message and update session metadata."""
        if not msg.timestamp:
            msg.timestamp = datetime.now().strftime("%H:%M")
        self.messages.append(msg)
        self.updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        if self.title == "New conversation":
            self.refresh_title()

    def rewind_last_turn(self) -> int:
        """Remove the last assistant (and paired user) message. Returns removed count."""
        removed = 0
        while self.messages and self.messages[-1].role == "system_note":
            self.messages.pop()
            removed += 1
        if self.messages and self.messages[-1].role == "assistant":
            self.messages.pop()
            removed += 1
        if self.messages and self.messages[-1].role == "user":
            self.messages.pop()
            removed += 1
        self.refresh_title()
        self.updated_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        return removed

    def to_openai_messages(self, system_prompt: str = "") -> list[dict[str, str]]:
        """Convert stored chat history into OpenAI-compatible message dicts."""
        result: list[dict[str, str]] = []
        if system_prompt.strip():
            result.append({"role": "system", "content": system_prompt.strip()})
        for msg in self.messages:
            if msg.role in ("user", "assistant"):
                result.append({"role": msg.role, "content": msg.content})
        return result


class SessionStore:
    """Reads and writes ChatSession files on disk."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = base_dir or SESSIONS_DIR

    def path_for(self, session_id: str) -> Path:
        return self.base_dir / f"{session_id}.json"

    def save(self, session: ChatSession) -> Path:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        path = self.path_for(session.id)
        payload = asdict(session)
        path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return path

    def load(self, session_id: str) -> ChatSession:
        path = self.path_for(session_id)
        raw = json.loads(path.read_text(encoding="utf-8"))
        msgs = [SessionMessage(**m) for m in raw.get("messages", [])]
        return ChatSession(
            id=raw["id"],
            title=raw.get("title", "Untitled"),
            created_at=raw.get("created_at", ""),
            updated_at=raw.get("updated_at", ""),
            profile_id=raw.get("profile_id", ""),
            cwd=raw.get("cwd", ""),
            messages=msgs,
        )

    def list_sessions(self, limit: int = 30) -> list[ChatSession]:
        if not self.base_dir.is_dir():
            return []
        sessions: list[ChatSession] = []
        for path in sorted(self.base_dir.glob("*.json"), reverse=True):
            try:
                sessions.append(self.load(path.stem))
            except (OSError, ValueError, KeyError, TypeError):
                continue
            if len(sessions) >= limit:
                break
        return sessions

    def delete(self, session_id: str) -> bool:
        path = self.path_for(session_id)
        if path.exists():
            path.unlink()
            return True
        return False


def export_session_markdown(session: ChatSession, output_path: Path) -> Path:
    """Render a conversation session to a readable Markdown document."""
    lines = [
        f"# {session.title}",
        "",
        f"- **Session ID**: `{session.id}`",
        f"- **Model**: `{session.profile_id}`",
        f"- **Workspace**: `{session.cwd}`",
        f"- **Updated**: `{session.updated_at}`",
        "",
        "---",
        "",
    ]
    for msg in session.messages:
        if msg.role == "user":
            lines.append(f"## User ({msg.timestamp})")
            if msg.attached_files:
                files_str = ", ".join(f"`@{f}`" for f in msg.attached_files)
                lines.append(f"\n> Attached: {files_str}")
            lines.extend(["", msg.content, ""])
        elif msg.role == "assistant":
            lines.append(f"## Assistant ({msg.timestamp})")
            if msg.thinking.strip():
                lines.extend(["", "<details><summary>Thinking</summary>", "", msg.thinking.strip(), "", "</details>"])
            lines.extend(["", msg.content, ""])
            if msg.stats:
                lines.extend([f"*{msg.stats}*", ""])
        elif msg.role == "system_note":
            lines.extend([f"> {msg.content}", ""])

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return output_path
