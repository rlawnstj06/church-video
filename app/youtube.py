"""5단계: 유튜브 업로드."""
import json
import random
import time
from pathlib import Path

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

SCOPES = ["https://www.googleapis.com/auth/youtube.upload",
          "https://www.googleapis.com/auth/youtube"]


class QuotaError(Exception):
    pass


BUNDLED_CLIENT = Path(__file__).resolve().parent / "google_client.json"   # 프로그램에 같이 들어 있는 구글 앱 정보


class NeedLogin(RuntimeError):
    pass


def client_file(base: Path) -> Path | None:
    """구글 앱 정보: 직접 넣은 파일(고급)이 있으면 그것, 없으면 프로그램에 들어 있는 것."""
    for f in (base / "client_secret.json", BUNDLED_CLIENT):
        if f.exists():
            return f
    return None


def _token(base: Path) -> Path:
    return base / "youtube_token.json"


def connect(base: Path) -> str:
    """브라우저에서 구글 로그인 → 교회 채널 고르기 → 허용. 연결된 채널 이름을 돌려줌."""
    cf = client_file(base)
    if not cf:
        raise RuntimeError("프로그램에 구글 연결 정보(google_client.json)가 없어요. 프로그램을 만든 사람에게 알려 주세요.")
    flow = InstalledAppFlow.from_client_secrets_file(str(cf), SCOPES)
    _CURRENT["flow"] = flow
    # select_account: 계정·브랜드 채널 고르는 화면을 항상 보여 줌 / consent: 오래 유지되는 로그인 받기
    try:
        creds = flow.run_local_server(port=0, timeout_seconds=300, prompt=LOGIN_PROMPT,
                                      success_message="연결됐어요! 이 창을 닫고 예배 영상 사이트로 돌아가세요.")
    except Exception as e:  # noqa: BLE001
        if "access_denied" in str(e):
            raise RuntimeError("구글 화면에서 허용을 누르지 않아서 멈췄어요. 다시 눌러 주세요.") from None
        if "Timed out" in str(e):
            raise RuntimeError("5분 안에 허용하지 않아서 멈췄어요. 다시 눌러 주세요.") from None
        raise
    finally:
        _CURRENT["flow"] = None
    if not creds:
        raise RuntimeError("5분 안에 허용하지 않아서 연결을 멈췄어요. 다시 눌러 주세요.")
    base.mkdir(parents=True, exist_ok=True)
    _token(base).write_text(creds.to_json())
    return channel_name(build("youtube", "v3", credentials=creds))


LOGIN_PROMPT = "select_account consent"
_CURRENT = {"flow": None}   # 지금 허용을 기다리는 로그인


def reopen() -> bool:
    """로그인 창을 닫았거나 '되돌리기'를 눌렀을 때: 기다리던 로그인에 맞는 구글 창을 새로 띄움."""
    import webbrowser
    flow = _CURRENT["flow"]
    if not flow or not getattr(flow, "redirect_uri", None):
        return False
    url, _ = flow.authorization_url(prompt=LOGIN_PROMPT)   # 가장 최근 창 하나만 통함
    webbrowser.open(url, new=1, autoraise=True)
    return True


def channel_name(yt) -> str:
    try:
        items = yt.channels().list(part="snippet", mine=True).execute().get("items", [])
        return items[0]["snippet"]["title"] if items else "(채널 없음)"
    except Exception:  # noqa: BLE001
        return ""


def disconnect(base: Path):
    _token(base).unlink(missing_ok=True)


def service(base: Path):
    """업로드용. 로그인 창을 띄우지 않고, 로그인이 풀렸으면 NeedLogin을 냄."""
    token = _token(base)
    if not token.exists():
        raise NeedLogin("유튜브에 로그인되어 있지 않아요. [처음 설정]에서 '구글 계정으로 로그인'을 눌러 주세요.")
    try:
        creds = Credentials.from_authorized_user_file(str(token), SCOPES)
    except (ValueError, KeyError):  # 로그인 파일이 망가짐
        raise NeedLogin("유튜브 로그인 정보가 망가졌어요. [처음 설정]에서 '구글 계정으로 로그인'을 다시 눌러 주세요.") from None
    if not creds.valid:
        try:
            creds.refresh(Request())
        except RefreshError:
            raise NeedLogin("유튜브 로그인이 풀렸어요. [처음 설정]에서 '구글 계정으로 로그인'을 다시 눌러 주세요.") from None
        token.write_text(creds.to_json())
    return build("youtube", "v3", credentials=creds)


def _reason(e: HttpError) -> str:
    try:
        return json.loads(e.content)["error"]["errors"][0]["reason"]
    except Exception:
        return ""


def _check_quota(e: HttpError):
    if _reason(e) in ("quotaExceeded", "uploadLimitExceeded", "dailyLimitExceeded"):
        raise QuotaError(_reason(e))


def upload(yt, file: Path, title: str, desc: str, tags: list, privacy: str, category: str,
           thumb: Path | None = None, playlist: str = "", log=print) -> str:
    body = {
        "snippet": {"title": title[:100], "description": desc[:4900], "tags": tags,
                    "categoryId": category, "defaultLanguage": "ko", "defaultAudioLanguage": "ko"},
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False},
    }
    media = MediaFileUpload(str(file), mimetype="video/mp4", chunksize=16 * 1024 * 1024, resumable=True)
    req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
    resp, tries, shown = None, 0, 0
    while resp is None:
        try:
            status, resp = req.next_chunk()
            if status and int(status.progress() * 4) > shown:
                shown = int(status.progress() * 4)
                log(f"    올리는 중 {shown * 25}%")
        except HttpError as e:
            _check_quota(e)
            if e.resp.status not in (500, 502, 503, 504) or tries >= 8:
                raise
            tries += 1
            time.sleep(min(60, 2 ** tries) + random.random())
        except (ConnectionError, TimeoutError, OSError):
            if tries >= 8:
                raise
            tries += 1
            time.sleep(min(60, 2 ** tries) + random.random())
    vid = resp["id"]

    if thumb and thumb.exists():
        try:
            yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(thumb), mimetype="image/jpeg")).execute()
        except HttpError as e:
            _check_quota(e)
            log("    ⚠ 썸네일 등록 실패 (유튜브 채널 '전화번호 인증'이 필요할 수 있어요). 썸네일은 결과 폴더에 있어요.")
    if playlist:
        try:
            yt.playlistItems().insert(part="snippet", body={"snippet": {
                "playlistId": playlist, "resourceId": {"kind": "youtube#video", "videoId": vid}}}).execute()
        except HttpError as e:
            _check_quota(e)
            log("    ⚠ 재생목록 추가 실패 (재생목록 ID를 확인해 주세요)")
    return vid


def set_thumbnail(yt, vid: str, thumb: Path):
    """이미 올린 영상의 썸네일 바꾸기."""
    yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(thumb), mimetype="image/jpeg")).execute()
