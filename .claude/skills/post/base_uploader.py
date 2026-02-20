"""
Base class for all platform uploaders.

To add a new platform:
1. Create <platform>_uploader.py that subclasses BasePlatformUploader
2. Implement all abstract methods
3. Register it in app.py's get_platforms()
"""

from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Callable, Optional

import streamlit as st


class BasePlatformUploader(ABC):
    # Subclasses must set these as class attributes
    platform_name: str  # Display name, e.g. "YouTube"
    platform_id: str    # Slug used in post log, e.g. "youtube"

    # ── Required overrides ────────────────────────────────────────────────────

    @property
    @abstractmethod
    def is_authenticated(self) -> bool:
        """Return True if credentials exist and are usable."""
        ...

    @abstractmethod
    def authenticate(self):
        """Run the auth flow (OAuth, API key prompt, etc.)."""
        ...

    @abstractmethod
    def upload_video(
        self,
        video_path: str,
        title: str,
        description: str,
        tags: list,
        privacy_status: str = "public",
        publish_at: Optional[str] = None,
        thumbnail_path: Optional[str] = None,
        progress_callback: Optional[Callable[[float], None]] = None,
        **platform_kwargs,
    ) -> dict:
        """
        Upload the video and return a result dict with at minimum:
          {
            "platform": str,   # platform_id
            "video_id": str,   # platform's unique video identifier
            "url":     str,    # public URL to the video
            "status":  str,    # "public", "private", "scheduled", …
          }
        """
        ...

    # ── Optional overrides ────────────────────────────────────────────────────

    def render_sidebar_auth(self):
        """
        Render platform connection status + auth button inside st.sidebar.
        Called once per platform in the sidebar's Connections section.
        Default: nothing (useful for platforms with no explicit auth step).
        """
        pass

    def render_upload_settings(self) -> dict:
        """
        Render Streamlit widgets for the Upload Settings section of the platform tab.
        Returns a dict of kwargs that will be passed directly to upload_video().

        The base implementation renders Privacy and Schedule — fields that are
        universal across platforms. Subclasses should call super() first, then
        add their own platform-specific widgets, and return the merged dict.

        Example subclass pattern:
            def render_upload_settings(self) -> dict:
                kwargs = super().render_upload_settings()
                kwargs["category_id"] = st.selectbox("Category", ...)
                return kwargs
        """
        col_privacy, col_sched = st.columns(2)

        with col_privacy:
            privacy = st.selectbox(
                "Privacy",
                ["public", "unlisted", "private"],
                index=0,
                key=f"{self.platform_id}_privacy",
                help="Public = visible immediately. Unlisted = link-only. Private = only you.",
            )

        with col_sched:
            schedule = st.checkbox(
                "📅 Schedule for later",
                key=f"{self.platform_id}_schedule",
            )

        publish_at = None
        if schedule:
            col_date, col_time = st.columns(2)
            with col_date:
                sched_date = st.date_input(
                    "Publish date",
                    min_value=datetime.now().date(),
                    key=f"{self.platform_id}_sched_date",
                )
            with col_time:
                sched_time = st.time_input(
                    "Publish time (your local time)",
                    key=f"{self.platform_id}_sched_time",
                )

            sched_dt = datetime.combine(sched_date, sched_time)
            publish_at = sched_dt.astimezone(timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%S.000Z"
            )
            st.info(
                f"Will publish: **{sched_dt.strftime('%A, %B %d %Y at %I:%M %p')}** "
                f"(your local time)"
            )

        return {"privacy_status": privacy, "publish_at": publish_at}
