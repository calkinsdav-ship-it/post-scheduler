import sys
from pathlib import Path
from typing import Callable, Optional

import streamlit as st
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

sys.path.insert(0, str(Path(__file__).parent))
from base_uploader import BasePlatformUploader

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
API_SERVICE_NAME = "youtube"
API_VERSION = "v3"

YOUTUBE_CATEGORIES = {
    "Film & Animation": "1",
    "Autos & Vehicles": "2",
    "Music": "10",
    "Pets & Animals": "15",
    "Sports": "17",
    "Travel & Events": "19",
    "Gaming": "20",
    "People & Blogs": "22",
    "Comedy": "23",
    "Entertainment": "24",
    "News & Politics": "25",
    "Howto & Style": "26",
    "Education": "27",
    "Science & Technology": "28",
    "Nonprofits & Activism": "29",
}


class YouTubeUploader(BasePlatformUploader):
    platform_name = "YouTube"
    platform_id = "youtube"

    def __init__(self, client_secrets_path: str, token_path: str):
        self.client_secrets_path = client_secrets_path
        self.token_path = token_path
        self.service = None

    # ── BasePlatformUploader interface ────────────────────────────────────────

    @property
    def is_authenticated(self) -> bool:
        token_file = Path(self.token_path)
        if not token_file.exists():
            return False
        try:
            creds = Credentials.from_authorized_user_file(str(token_file), SCOPES)
            return creds.valid or (creds.expired and bool(creds.refresh_token))
        except Exception:
            return False

    def authenticate(self) -> Credentials:
        """Run full OAuth flow (opens browser) and save credentials."""
        flow = InstalledAppFlow.from_client_secrets_file(
            self.client_secrets_path, SCOPES
        )
        creds = flow.run_local_server(port=0)
        Path(self.token_path).write_text(creds.to_json())
        self.service = build(API_SERVICE_NAME, API_VERSION, credentials=creds)
        return creds

    def render_sidebar_auth(self):
        """Render YouTube connection status + auth button in the sidebar."""
        has_secrets = Path(self.client_secrets_path).exists()
        has_token = Path(self.token_path).exists()

        st.write("📺 YouTube OAuth:", "✅ Authorized" if has_token else "❌ Not connected")

        if not has_secrets:
            st.caption(
                "To connect YouTube, add `client_secrets.json` to `.claude/skills/post/`. "
                "See `setup_guide.md` for instructions."
            )
        elif not has_token:
            if st.button("🔗 Connect YouTube", type="primary"):
                with st.spinner("Opening browser for Google authorization…"):
                    try:
                        self.authenticate()
                        st.success("YouTube connected!")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Authorization failed: {exc}")
        else:
            if st.button("🔄 Re-authorize YouTube"):
                Path(self.token_path).unlink(missing_ok=True)
                st.rerun()

    def render_upload_settings(self) -> dict:
        """Render Privacy + Schedule (from base) plus YouTube-specific Category."""
        kwargs = super().render_upload_settings()

        cat_names = list(YOUTUBE_CATEGORIES.keys())
        category_name = st.selectbox(
            "Category",
            cat_names,
            index=cat_names.index("Comedy"),
            key="youtube_category",
        )
        kwargs["category_id"] = YOUTUBE_CATEGORIES[category_name]
        return kwargs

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
        """Upload a video to YouTube and optionally set a custom thumbnail."""
        category_id = platform_kwargs.get("category_id", "22")

        if not self.service:
            self.load_credentials()

        body = {
            "snippet": {
                "title": title,
                "description": description,
                "tags": tags,
                "categoryId": category_id,
            },
            "status": {
                "privacyStatus": "private" if publish_at else privacy_status,
                "selfDeclaredMadeForKids": False,
            },
        }

        if publish_at:
            body["status"]["publishAt"] = publish_at

        media = MediaFileUpload(video_path, chunksize=-1, resumable=True)

        request = self.service.videos().insert(
            part=",".join(body.keys()),
            body=body,
            media_body=media,
        )

        response = None
        while response is None:
            status, response = request.next_chunk()
            if status and progress_callback:
                progress_callback(status.progress())

        if progress_callback:
            progress_callback(1.0)

        video_id = response["id"]
        url = f"https://www.youtube.com/watch?v={video_id}"
        final_status = "scheduled" if publish_at else privacy_status

        if thumbnail_path:
            try:
                self.upload_thumbnail(video_id, thumbnail_path)
            except Exception:
                pass  # Thumbnail failure shouldn't abort the upload

        return {
            "platform": self.platform_id,
            "video_id": video_id,
            "url": url,
            "title": title,
            "status": final_status,
        }

    # ── Credentials helpers ───────────────────────────────────────────────────

    def load_credentials(self) -> Credentials:
        """Load saved credentials, refreshing if expired."""
        token_file = Path(self.token_path)
        if not token_file.exists():
            raise FileNotFoundError(
                "No saved credentials. Click 'Connect YouTube' in the sidebar."
            )

        creds = Credentials.from_authorized_user_file(str(token_file), SCOPES)

        if not creds.valid:
            if creds.expired and creds.refresh_token:
                creds.refresh(Request())
                token_file.write_text(creds.to_json())
            else:
                raise ValueError(
                    "Credentials invalid. Click 'Connect YouTube' to re-authorize."
                )

        self.service = build(API_SERVICE_NAME, API_VERSION, credentials=creds)
        return creds

    def upload_thumbnail(self, video_id: str, image_path: str) -> None:
        """Set a custom thumbnail for an already-uploaded video."""
        if not self.service:
            self.load_credentials()
        media = MediaFileUpload(image_path, mimetype="image/jpeg", resumable=False)
        self.service.thumbnails().set(videoId=video_id, media_body=media).execute()
