import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional


class PostLog:
    def __init__(self, log_path: str):
        self.log_path = Path(log_path)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.log_path.exists():
            self._write([])

    # ── Internal helpers ────────────────────────────────────────────────────

    def _read(self) -> list:
        data = json.loads(self.log_path.read_text())
        posts = data.get("posts", data) if isinstance(data, dict) else data
        # Backward-compat: migrate old YouTube-specific field names
        for post in posts:
            if "youtube_video_id" in post and "video_id" not in post:
                post["video_id"] = post.pop("youtube_video_id")
            if "youtube_url" in post and "url" not in post:
                post["url"] = post.pop("youtube_url")
        return posts

    def _write(self, posts: list):
        self.log_path.write_text(json.dumps({"posts": posts}, indent=2))

    # ── Public API ───────────────────────────────────────────────────────────

    def get_all(self) -> list:
        """Return all log entries, most recent first."""
        return list(reversed(self._read()))

    def get_uploaded_filenames(self) -> set:
        """Return filenames of all successfully uploaded or scheduled videos."""
        return {
            p["video_filename"]
            for p in self._read()
            if p.get("status") in ("uploaded", "scheduled", "public", "unlisted")
            and p.get("video_filename")
        }

    def add_post(
        self,
        platform: str,
        video_filename: str,
        video_path: str,
        title: str,
        description: str,
        tags: list,
        privacy_status: str,
        video_id: str,
        url: str,
        status: str,
        scheduled_at: Optional[str] = None,
        topic: Optional[str] = None,
        source_url: Optional[str] = None,
    ) -> dict:
        """Append a new entry and return it."""
        posts = self._read()

        entry = {
            "id": len(posts) + 1,
            "platform": platform,
            "video_filename": video_filename,
            "video_path": video_path,
            "title": title,
            "description": description,
            "tags": tags,
            "privacy_status": privacy_status,
            "scheduled_at": scheduled_at,
            "uploaded_at": datetime.now(timezone.utc).isoformat(),
            "video_id": video_id,
            "url": url,
            "status": status,
            "topic": topic,
            "source_url": source_url,
        }

        posts.append(entry)
        self._write(posts)
        return entry
