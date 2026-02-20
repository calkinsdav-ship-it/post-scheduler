"""
TikTok uploader for Social Media Manager.

Setup:
  Create .claude/skills/post/tiktok_credentials.json with:
    { "client_key": "...", "client_secret": "..." }
  Get these from https://developers.tiktok.com — create a desktop app with
  the video.publish and user.info.basic scopes.
"""

import base64
import hashlib
import json
import math
import secrets
import sys
import time
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import parse_qs, urlencode, urlparse

import requests
import streamlit as st

sys.path.insert(0, str(Path(__file__).parent))
from base_uploader import BasePlatformUploader

# ── TikTok API endpoints ──────────────────────────────────────────────────────
TIKTOK_AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
TIKTOK_TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"
TIKTOK_UPLOAD_INIT_URL = "https://open.tiktokapis.com/v2/post/publish/video/init/"
TIKTOK_PUBLISH_STATUS_URL = "https://open.tiktokapis.com/v2/post/publish/status/fetch/"

OAUTH_REDIRECT_URI = "http://localhost:8888/callback"
OAUTH_SCOPES = "user.info.basic,video.publish"
CHUNK_SIZE = 10 * 1024 * 1024  # 10 MB per chunk

# ── Privacy options ───────────────────────────────────────────────────────────
_PRIVACY_LABELS = ["Public", "Followers only", "Friends only", "Private (only me)"]

_PRIVACY_API_VALUE = {
    "Public": "PUBLIC_TO_EVERYONE",
    "Followers only": "FOLLOWER_OF_CREATOR",
    "Friends only": "MUTUAL_FOLLOW_FRIENDS",
    "Private (only me)": "SELF_ONLY",
}

_PRIVACY_SLUG = {
    "Public": "public",
    "Followers only": "followers_only",
    "Friends only": "friends_only",
    "Private (only me)": "private",
}


class TikTokUploader(BasePlatformUploader):
    platform_name = "TikTok"
    platform_id = "tiktok"

    def __init__(self, credentials_path: str, token_path: str):
        self.credentials_path = Path(credentials_path)
        self.token_path = Path(token_path)

    # ── Credential helpers ────────────────────────────────────────────────────

    def _load_creds(self) -> dict:
        if not self.credentials_path.exists():
            return {}
        return json.loads(self.credentials_path.read_text())

    def _load_token(self) -> dict:
        if not self.token_path.exists():
            return {}
        return json.loads(self.token_path.read_text())

    def _save_token(self, data: dict):
        self.token_path.write_text(json.dumps(data, indent=2))

    def _get_access_token(self) -> str:
        """Return a valid access token, refreshing if necessary."""
        token = self._load_token()
        if not token:
            raise ValueError("Not authenticated — connect TikTok in the sidebar.")

        # Token is still valid
        if time.time() < token.get("expires_at", 0) - 60:
            return token["access_token"]

        # Refresh expired token
        creds = self._load_creds()
        resp = requests.post(
            TIKTOK_TOKEN_URL,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            data={
                "client_key": creds["client_key"],
                "client_secret": creds["client_secret"],
                "grant_type": "refresh_token",
                "refresh_token": token["refresh_token"],
            },
        )
        resp.raise_for_status()
        new_token = resp.json()
        if new_token.get("error"):
            raise RuntimeError(f"Token refresh failed: {new_token}")
        new_token["expires_at"] = time.time() + new_token.get("expires_in", 86400)
        self._save_token(new_token)
        return new_token["access_token"]

    # ── PKCE helpers ──────────────────────────────────────────────────────────

    @staticmethod
    def _make_pkce() -> tuple:
        """Generate a PKCE code_verifier and code_challenge (S256)."""
        verifier = secrets.token_urlsafe(64)
        digest = hashlib.sha256(verifier.encode()).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        return verifier, challenge

    # ── BasePlatformUploader interface ────────────────────────────────────────

    @property
    def is_authenticated(self) -> bool:
        return bool(self._load_token().get("access_token"))

    def authenticate(self):
        """Open browser for TikTok OAuth, capture callback, exchange for token."""
        creds = self._load_creds()
        if not creds:
            raise FileNotFoundError(
                "tiktok_credentials.json not found in .claude/skills/post/."
            )

        verifier, challenge = self._make_pkce()
        state = secrets.token_hex(16)

        params = {
            "client_key": creds["client_key"],
            "scope": OAUTH_SCOPES,
            "response_type": "code",
            "redirect_uri": OAUTH_REDIRECT_URI,
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        auth_url = TIKTOK_AUTH_URL + "?" + urlencode(params)

        received: dict = {}

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                parsed = urlparse(self.path)
                qs = parse_qs(parsed.query)
                received["code"] = qs.get("code", [None])[0]
                received["state"] = qs.get("state", [None])[0]
                self.send_response(200)
                self.end_headers()
                self.wfile.write(
                    b"<h2>TikTok connected! You can close this tab.</h2>"
                )

            def log_message(self, *_):
                pass  # suppress server logs

        server = HTTPServer(("localhost", 8888), _Handler)
        webbrowser.open(auth_url)
        server.handle_request()

        code = received.get("code")
        returned_state = received.get("state")
        if not code:
            raise ValueError("Authorization cancelled — no code received.")
        if returned_state != state:
            raise ValueError("OAuth state mismatch — possible CSRF, try again.")

        resp = requests.post(
            TIKTOK_TOKEN_URL,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            data={
                "client_key": creds["client_key"],
                "client_secret": creds["client_secret"],
                "code": code,
                "grant_type": "authorization_code",
                "redirect_uri": OAUTH_REDIRECT_URI,
                "code_verifier": verifier,
            },
        )
        resp.raise_for_status()
        token_data = resp.json()
        if token_data.get("error"):
            raise RuntimeError(f"Token exchange failed: {token_data}")
        token_data["expires_at"] = time.time() + token_data.get("expires_in", 86400)
        self._save_token(token_data)

    def render_sidebar_auth(self):
        """Render TikTok connection status + auth button in the sidebar."""
        has_creds = self.credentials_path.exists()
        has_token = self.token_path.exists()

        st.write("🎵 TikTok:", "✅ Connected" if has_token else "❌ Not connected")

        if not has_creds:
            st.caption(
                "To connect TikTok, add `tiktok_credentials.json` to `.claude/skills/post/` "
                "with `client_key` and `client_secret` from developers.tiktok.com."
            )
        elif not has_token:
            if st.button("🔗 Connect TikTok", type="primary"):
                with st.spinner("Opening browser for TikTok authorization…"):
                    try:
                        self.authenticate()
                        st.success("TikTok connected!")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Authorization failed: {exc}")
        else:
            if st.button("🔄 Re-authorize TikTok"):
                self.token_path.unlink(missing_ok=True)
                st.rerun()

    def render_upload_settings(self) -> dict:
        """Render TikTok-specific privacy, schedule, and interaction settings."""
        col_privacy, col_sched = st.columns(2)

        with col_privacy:
            selected_label = st.selectbox(
                "Privacy",
                _PRIVACY_LABELS,
                index=0,
                key="tiktok_privacy",
            )

        with col_sched:
            schedule = st.checkbox("📅 Schedule for later", key="tiktok_schedule")

        publish_at = None
        if schedule:
            col_date, col_time = st.columns(2)
            with col_date:
                sched_date = st.date_input(
                    "Publish date",
                    min_value=datetime.now().date(),
                    key="tiktok_sched_date",
                )
            with col_time:
                sched_time = st.time_input(
                    "Publish time (your local time)",
                    key="tiktok_sched_time",
                )
            sched_dt = datetime.combine(sched_date, sched_time)
            publish_at = sched_dt.astimezone(timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%S.000Z"
            )
            st.info(
                f"Will publish: **{sched_dt.strftime('%A, %B %d %Y at %I:%M %p')}** "
                "(your local time) · TikTok requires at least 20 min in the future."
            )

        st.markdown("**Interaction settings**")
        c1, c2, c3 = st.columns(3)
        with c1:
            allow_comment = st.checkbox("Comments", value=True, key="tiktok_comment")
        with c2:
            allow_duet = st.checkbox("Duet", value=True, key="tiktok_duet")
        with c3:
            allow_stitch = st.checkbox("Stitch", value=True, key="tiktok_stitch")

        return {
            "privacy_status": _PRIVACY_SLUG[selected_label],
            "tiktok_privacy_level": _PRIVACY_API_VALUE[selected_label],
            "publish_at": publish_at,
            "disable_comment": not allow_comment,
            "disable_duet": not allow_duet,
            "disable_stitch": not allow_stitch,
        }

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
        """Upload a video to TikTok via the Content Posting API v2."""
        access_token = self._get_access_token()
        api_headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
        }

        video_file = Path(video_path)
        file_size = video_file.stat().st_size
        total_chunks = math.ceil(file_size / CHUNK_SIZE)
        chunk_size = CHUNK_SIZE if total_chunks > 1 else file_size

        privacy_level = platform_kwargs.get("tiktok_privacy_level", "PUBLIC_TO_EVERYONE")

        # TikTok caption = description (app.py already appended #hashtags)
        post_info: dict = {
            "title": description,
            "privacy_level": privacy_level,
            "disable_comment": platform_kwargs.get("disable_comment", False),
            "disable_duet": platform_kwargs.get("disable_duet", False),
            "disable_stitch": platform_kwargs.get("disable_stitch", False),
        }

        if publish_at:
            dt = datetime.fromisoformat(publish_at.replace("Z", "+00:00"))
            post_info["schedule_time"] = int(dt.timestamp())

        # ── 1. Initialize upload ──────────────────────────────────────────────
        if progress_callback:
            progress_callback(0.02)

        init_resp = requests.post(
            TIKTOK_UPLOAD_INIT_URL,
            headers=api_headers,
            json={
                "post_info": post_info,
                "source_info": {
                    "source": "FILE_UPLOAD",
                    "video_size": file_size,
                    "chunk_size": chunk_size,
                    "total_chunk_count": total_chunks,
                },
            },
        )
        init_resp.raise_for_status()
        init_data = init_resp.json()
        err = init_data.get("error", {})
        if err.get("code", "ok") != "ok":
            raise RuntimeError(f"TikTok upload init error: {err.get('message', err)}")

        publish_id = init_data["data"]["publish_id"]
        upload_url = init_data["data"]["upload_url"]

        # ── 2. Upload video in chunks ─────────────────────────────────────────
        with open(video_path, "rb") as f:
            for idx in range(total_chunks):
                chunk_data = f.read(CHUNK_SIZE)
                actual = len(chunk_data)
                start = idx * CHUNK_SIZE
                end = start + actual - 1

                up_resp = requests.put(
                    upload_url,
                    headers={
                        "Content-Range": f"bytes {start}-{end}/{file_size}",
                        "Content-Length": str(actual),
                        "Content-Type": "video/mp4",
                    },
                    data=chunk_data,
                    timeout=300,
                )
                up_resp.raise_for_status()

                if progress_callback:
                    progress_callback(0.05 + 0.80 * (idx + 1) / total_chunks)

        # ── 3. Poll publish status ────────────────────────────────────────────
        terminal = {"PUBLISH_COMPLETE", "FAILED", "PUBLISH_FAILED"}
        for _ in range(40):
            time.sleep(3)
            st_resp = requests.post(
                TIKTOK_PUBLISH_STATUS_URL,
                headers=api_headers,
                json={"publish_id": publish_id},
            )
            st_resp.raise_for_status()
            st_data = st_resp.json().get("data", {})
            pub_status = st_data.get("status", "")
            if pub_status == "PUBLISH_COMPLETE":
                break
            if pub_status in ("FAILED", "PUBLISH_FAILED"):
                raise RuntimeError(
                    f"TikTok publish failed: {st_data.get('fail_reason', 'unknown')}"
                )

        if progress_callback:
            progress_callback(1.0)

        final_status = "scheduled" if publish_at else privacy_status
        return {
            "platform": self.platform_id,
            "video_id": publish_id,
            "url": "https://www.tiktok.com",
            "title": title,
            "status": final_status,
        }
