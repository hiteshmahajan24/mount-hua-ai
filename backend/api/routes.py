import os
from fastapi import APIRouter, HTTPException, Request, Body
from fastapi.responses import JSONResponse
from services.audiostudio_bridge import BridgeError, local_bridge
from services.private_archive import ArchiveError


from services.progress_service import (
    load_progress
)
from services.player_service import (

    get_current_time,
    get_duration,
    seek,
    set_volume,
    set_speed

)


from services.render_service import (
    ensure_rendered
)

from services.player_service import (
    start_audio,
    pause_audio
)

from config.settings import (
    DATA_DIR
)

from services.playback_state import (
    playback_state
)

router = APIRouter()

def _private_studio(request):
    """Explicit local opt-in; never enabled by public hosting."""
    if os.environ.get("MOUNT_HUA_ENABLE_AUDIOSTUDIO") != "1":
        raise HTTPException(404, "Private AudioStudio variant disabled")
    host = request.headers.get("host", "").split(":")[0].lower()
    origin = request.headers.get("origin")
    if (request.client is None or request.client.host not in {"127.0.0.1", "::1"}
        or host not in {"localhost", "127.0.0.1"}
        or origin not in {None, "http://localhost:5173", "http://127.0.0.1:5173",
                          "http://localhost:8000", "http://127.0.0.1:8000"}):
        raise HTTPException(403, "Private AudioStudio requires local access")
    # Reverse proxies should not reach this opt-in path.
    if request.headers.get("forwarded") or request.headers.get("x-forwarded-host") or request.headers.get("x-forwarded-for"):
        raise HTTPException(403, "Private AudioStudio cannot be proxied")


def _studio_call(fn, *args):
    try:
        return fn(*args)
    except BridgeError as exc:
        code = 503 if "unavailable" in str(exc).lower() and "state" not in str(exc).lower() else 409
        raise HTTPException(code, str(exc)) from None


def _studio_urls(chapter, status):
    if status.get("state") == "ready" and status.get("version"):
        base = f"/private/audio-studio/{chapter}/versions/{status['version']}"
        return {**status, "audio_url":base + "/audio.mp3",
                "timestamps_url":base + "/timestamps.json",
                "captions_url":base + "/captions.srt", "manifest_url":base + "/manifest.json",
                "video_direction_url":base + "/video-direction",**({"source_url":base+"/source.txt"} if status.get("source_text_authorized") else {})}
    return status





# ============================================
# STATUS
# ============================================

from fastapi.responses import FileResponse

@router.get("/audio/{chapter}")
def get_audio(chapter: int):

    audio_path = (
        DATA_DIR
        / "rendered"
        / str(chapter)
        / "audio.wav"
    )

    return FileResponse(
        audio_path,
        media_type="audio/wav"
    )


from fastapi.responses import FileResponse

@router.get("/timestamps/{chapter}")
def get_timestamps(chapter: int):

    timestamp_path = (
        DATA_DIR
        / "rendered"
        / str(chapter)
        / "timestamps.json"
    )

    return FileResponse(
        timestamp_path,
        media_type="application/json"
    )

@router.get("/status")
def get_status():

    progress = load_progress()

    return {

    "playing": playback_state["playing"],

    "paused": playback_state["paused"],

    "chapter": playback_state["chapter"],

    "current_time": get_current_time(),

    "duration": get_duration(),

    "volume": playback_state["volume"],

    "speed": playback_state["speed"],

    "saved_progress": progress

    }


@router.post("/prepare/{chapter}")
def prepare_chapter(chapter: int, request: Request, variant: str = "legacy", studio: dict | None = Body(default=None)):
    if variant == "studio":
        _private_studio(request)
        if chapter < 1 or studio is None:
            raise HTTPException(400, "Provide an authorized original chapter script")
        result = _studio_call(local_bridge().submit,chapter,studio)
        return JSONResponse({"state":"queued", **result,
                             "status_url":f"/render-status/{chapter}?variant=studio",
                             "legacy_unchanged":True}, status_code=202)
    if variant != "legacy":
        raise HTTPException(400, "Unknown audio variant")

    success = ensure_rendered(chapter)

    if not success:

        return {
            "error": "Render failed"
        }

    return {

        "audio_url":
        f"/audio/{chapter}",

        "timestamps_url":
        f"/timestamps/{chapter}"

    }

# ============================================
# PLAY
# ============================================


@router.post("/play/{chapter}")
def play_chapter(chapter: int):

    success = ensure_rendered(
        chapter
    )

    if not success:

        return {
            "error": "Render failed"
        }

    audio_path = (

        DATA_DIR
        / "rendered"
        / str(chapter)
        / "audio.wav"

    )

    playback_state["chapter"] = (
        chapter
    )

    start_audio(audio_path)

    return {

        "message": (
            f"Playing chapter "
            f"{chapter}"
        )

    }
# ============================================
# PAUSE
# ============================================

@router.post("/pause")
def pause():

    pause_audio()

    return {

        "paused": playback_state["paused"]

    }


# ============================================
# HEALTH
# ============================================

@router.get("/health")
def health():

    return {
        "healthy": True
    }


# ============================================
# SET VOLUME
# ============================================

@router.post("/volume/{volume}")
def change_volume(volume: int):

    set_volume(volume)

    playback_state["volume"] = volume

    return {

        "volume": volume

    }


# ============================================
# SET SPEED
# ============================================

@router.post("/speed/{speed}")
def change_speed(speed: float):

    set_speed(speed)

    playback_state["speed"] = speed

    return {

        "speed": speed

    }


# ============================================
# SEEK
# ============================================

@router.post("/seek/{seconds}")
def seek_audio(seconds: int):

    seek(seconds)

    return {

        "seeked_to": seconds

    }

@router.get("/render-status/{chapter}")
def studio_render_status(chapter:int, request:Request, variant:str="legacy"):
    if variant!="studio":
        raise HTTPException(400,"Only the private studio render status is available in this branch")
    _private_studio(request)
    status=_studio_call(local_bridge().poll,chapter)
    return _studio_urls(chapter,{**status,"legacy_unchanged":True})

# Explicit private companion routes; not used by the default player.
@router.post("/private/audio-studio/{chapter}/plan")
def preview_studio(chapter: int, request: Request, body: dict):
    _private_studio(request)
    if chapter < 1:
        raise HTTPException(400,"Chapter must be positive")
    return _studio_call(local_bridge().plan,body)


@router.get("/private/audio-studio/providers")
def studio_providers(request: Request):
    _private_studio(request)
    return _studio_call(local_bridge().providers)


@router.get("/private/audio-studio/voices")
def studio_voices(request: Request):
    _private_studio(request)
    return _studio_call(local_bridge().voices)


@router.post("/private/audio-studio/{chapter}/colab-auto", status_code=202)
def studio_colab(chapter: int, request: Request, body: dict):
    _private_studio(request)
    return _studio_call(local_bridge().colab_auto,chapter,body.get("colab_text_consent"))


@router.get("/private/audio-studio/{chapter}/versions/{version}/video-direction")
def studio_direction(chapter: int, version: str, request: Request):
    _private_studio(request)
    bridge=local_bridge()
    try:
        with bridge.media_lease(chapter,version):result=_studio_call(bridge.direction,chapter,version)
    except ArchiveError:raise HTTPException(503,"Private archived rendition unavailable") from None
    return JSONResponse(result,headers={"Cache-Control":"private, no-store","Content-Disposition":"attachment; filename=video-direction.json"})


@router.post("/private/audio-studio/{chapter}/cache-window", status_code=202)
def studio_cache_window(chapter:int,request:Request):
    _private_studio(request)
    return _studio_call(local_bridge().select_cache_window,chapter)

@router.get("/private/audio-studio/cache-status")
def studio_cache_status(request:Request):
    _private_studio(request)
    return _studio_call(local_bridge().cache_status)

class _LeasedFileResponse(FileResponse):
    def __init__(self,*args,lease,**kwargs):
        super().__init__(*args,**kwargs);self.lease=lease
    async def __call__(self, scope, receive, send):
        try:await super().__call__(scope,receive,send)
        finally:self.lease.__exit__(None,None,None)

@router.get("/private/audio-studio/{chapter}/external")
def studio_external(chapter: int, request: Request):
    _private_studio(request)
    return _studio_call(local_bridge().external,chapter)


@router.post("/private/audio-studio/{chapter}/resume", status_code=202)
def resume_studio(chapter: int, request: Request):
    _private_studio(request)
    return _studio_call(local_bridge().resume,chapter)


@router.post("/private/audio-studio/{chapter}/retry-import", status_code=202)
def retry_studio_import(chapter: int, request: Request):
    _private_studio(request)
    return _studio_call(local_bridge().retry_import,chapter)


@router.post("/private/audio-studio/{chapter}/adopt", status_code=202)
def adopt_studio(chapter: int, request: Request, body: dict):
    _private_studio(request)
    return _studio_call(local_bridge().adopt,chapter,body.get("job"),body.get("authorized_original_or_licensed"),body.get("noncommercial"))


@router.get("/private/audio-studio/{chapter}/versions/{version}/{name}")
def private_studio_file(chapter: int, version: str, name: str, request: Request):
    _private_studio(request)
    if name not in {"audio.mp3","timestamps.json","captions.srt","manifest.json","source.txt"}:raise HTTPException(404,"Private artifact not found")
    bridge=local_bridge()
    lease=bridge.media_lease(chapter,version)
    try:
        lease.__enter__()
    except ArchiveError:
        raise HTTPException(503,"Private archive unavailable; retry later") from None
    try:
        path=bridge.resolve(chapter,version,name)
        if name=="audio.mp3" and bridge.archive:
            bridge.select_cache_window(chapter)
    except (BridgeError,ArchiveError):
        lease.__exit__(None,None,None)
        raise HTTPException(404,"Private artifact not found") from None
    media = {"audio.mp3":"audio/mpeg","captions.srt":"application/x-subrip",
             "timestamps.json":"application/json","manifest.json":"application/json","source.txt":"text/plain; charset=utf-8"}
    return _LeasedFileResponse(path,lease=lease,media_type=media[name],headers={"Cache-Control":"private, no-store"})
