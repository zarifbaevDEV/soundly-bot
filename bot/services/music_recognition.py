"""Music recognition service using AudD API, Shazam (shazamio), and ACRCloud."""

import base64
import hashlib
import hmac
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import aiohttp

try:
    from shazamio import Shazam
except ImportError:
    Shazam = None

from bot.config import config

logger = logging.getLogger(__name__)


@dataclass
class RecognitionResult:
    """Result of audio-fingerprinting music recognition."""
    success: bool = False
    provider: str = ""
    artist: str = ""
    title: str = ""
    album: str = ""
    release_date: str = ""
    duration_ms: int = 0
    confidence: float = 0.0
    genres: list = field(default_factory=list)
    external_ids: dict = field(default_factory=dict)
    song_link: Optional[str] = None
    spotify_id: Optional[str] = None
    spotify_url: Optional[str] = None
    apple_music_id: Optional[str] = None
    apple_music_url: Optional[str] = None
    youtube_id: Optional[str] = None
    youtube_url: Optional[str] = None
    deezer_id: Optional[str] = None
    shazam_url: Optional[str] = None
    api_error: Optional[str] = None  # 'limit_reached' | 'invalid_token' | 'network_error' | 'unavailable'
    error: Optional[str] = None


class MusicRecognition:
    """Recognizes music from audio using real audio fingerprinting (AudD, Shazam, ACRCloud)."""

    def __init__(self):
        self._acrcloud = config.acrcloud
        self._audd = config.audd

    async def recognize(self, audio_path: Path) -> RecognitionResult:
        """
        Recognize music from an audio file using real audio fingerprinting.

        Order:
        1. AudD API (if AUDD_API_TOKEN is configured)
        2. Shazam (shazamio — real audio fingerprinting, no API key required)
        3. ACRCloud (if configured)
        """
        result = RecognitionResult()
        audd_api_error: Optional[str] = None

        # 1. Try ACRCloud (Primary official audio fingerprinting)
        if self._acrcloud.access_key and self._acrcloud.access_secret:
            try:
                acr_res = await self._recognize_acrcloud(audio_path)
                if acr_res.success:
                    logger.info(
                        f"ACRCloud recognized: {acr_res.artist} - {acr_res.title} "
                        f"(confidence: {acr_res.confidence:.1f}%)"
                    )
                    return acr_res
            except Exception as e:
                logger.warning(f"ACRCloud recognition failed: {e}")

        # 2. Try AudD API if token is configured
        if self._audd.api_token:
            try:
                result = await self._recognize_audd(audio_path)
                if result.success:
                    logger.info(f"AudD recognized: {result.artist} - {result.title}")
                    return result
                audd_api_error = result.api_error
            except aiohttp.ClientError as e:
                logger.warning(f"AudD network error: {e}")
                audd_api_error = "network_error"
            except Exception as e:
                logger.warning(f"AudD recognition failed: {e}")

        # 3. Fallback: Shazam (shazamio)
        try:
            shazam_res = await self._recognize_shazam(audio_path)
            if shazam_res.success:
                logger.info(f"Shazam recognized: {shazam_res.artist} - {shazam_res.title}")
                return shazam_res
            if shazam_res.api_error and not audd_api_error:
                audd_api_error = shazam_res.api_error
        except Exception as e:
            logger.warning(f"Shazam recognition failed: {e}")

        if audd_api_error:
            result.api_error = audd_api_error
        if not result.error:
            result.error = "Music could not be recognized."

        return result

    async def _recognize_audd(self, audio_path: Path) -> RecognitionResult:
        """Recognize music using AudD Music Recognition API (https://docs.audd.io/)."""
        result = RecognitionResult(provider="AudD")

        with open(audio_path, "rb") as f:
            audio_data = f.read()

        form = aiohttp.FormData()
        form.add_field("file", audio_data, filename=audio_path.name, content_type="audio/wav")
        form.add_field("api_token", self._audd.api_token)
        form.add_field("return", "apple_music,spotify,deezer")

        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(
                    "https://api.audd.io/",
                    data=form,
                    timeout=aiohttp.ClientTimeout(total=25),
                ) as resp:
                    if resp.status == 429:
                        result.api_error = "limit_reached"
                        result.error = "AudD API rate limit reached."
                        return result
                    if resp.status >= 500:
                        result.api_error = "unavailable"
                        result.error = f"AudD API unavailable (status {resp.status})"
                        return result
                    if resp.status != 200:
                        result.error = f"AudD returned status {resp.status}"
                        return result

                    data = await resp.json()
        except aiohttp.ClientError as e:
            result.api_error = "network_error"
            result.error = f"Network error: {type(e).__name__}"
            return result

        if data.get("status") != "success":
            err = data.get("error", {})
            err_code = err.get("error_code")
            err_msg = err.get("error_message", "AudD error")
            if err_code in (901, 902):
                result.api_error = "limit_reached"
            elif err_code == 900:
                result.api_error = "invalid_token"
            result.error = err_msg
            logger.warning(f"AudD API error code={err_code}: {err_msg}")
            return result

        track = data.get("result")
        if not track:
            result.error = "No music recognized."
            return result

        result.success = True
        result.artist = track.get("artist") or ""
        result.title = track.get("title") or ""
        result.album = track.get("album") or ""
        result.release_date = track.get("release_date") or ""
        result.song_link = track.get("song_link")

        spotify = track.get("spotify") or {}
        if isinstance(spotify, dict) and spotify:
            result.spotify_id = spotify.get("id")
            result.spotify_url = (spotify.get("external_urls") or {}).get("spotify")
            result.duration_ms = int(spotify.get("duration_ms") or 0)
            isrc = (spotify.get("external_ids") or {}).get("isrc")
            if isrc:
                result.external_ids["isrc"] = isrc

        apple = track.get("apple_music") or {}
        if isinstance(apple, dict) and apple:
            result.apple_music_id = (apple.get("playParams") or {}).get("id")
            result.apple_music_url = apple.get("url")
            if not result.external_ids.get("isrc") and apple.get("isrc"):
                result.external_ids["isrc"] = apple.get("isrc")

        deezer = track.get("deezer") or {}
        if isinstance(deezer, dict) and deezer:
            result.deezer_id = str(deezer.get("id") or "")

        return result

    async def _recognize_shazam(self, audio_path: Path) -> RecognitionResult:
        """Recognize music using Shazam (shazamio)."""
        result = RecognitionResult(provider="Shazam")

        if Shazam is None:
            result.error = "shazamio kutubxonasi o'rnatilmagan."
            return result

        shazam = Shazam()
        out = await shazam.recognize(str(audio_path))

        track = out.get("track")
        if not track:
            result.error = "No music recognized by Shazam."
            return result

        result.success = True
        result.title = track.get("title", "")
        result.artist = track.get("subtitle", "")
        result.shazam_url = track.get("url")
        result.song_link = track.get("url")
        result.confidence = 95.0

        genres = track.get("genres", {})
        if isinstance(genres, dict) and genres.get("primary"):
            result.genres = [genres["primary"]]

        hub = track.get("hub", {})
        for action in hub.get("actions", []):
            if action.get("type") == "applemusicplay" and action.get("id"):
                result.apple_music_id = str(action["id"])
        for opt in hub.get("options", []):
            for action in opt.get("actions", []):
                uri = action.get("uri", "")
                if "music.apple.com" in uri and not result.apple_music_url:
                    result.apple_music_url = uri

        for section in track.get("sections", []):
            if section.get("type") == "SONG":
                for meta in section.get("metadata", []):
                    title_lower = meta.get("title", "").lower()
                    if title_lower == "album":
                        result.album = meta.get("text", "")
                    elif title_lower == "released":
                        result.release_date = meta.get("text", "")

        if track.get("isrc"):
            result.external_ids["isrc"] = track["isrc"]

        return result

    async def _recognize_acrcloud(self, audio_path: Path) -> RecognitionResult:
        """Recognize music using ACRCloud API."""
        result = RecognitionResult(provider="ACRCloud")

        with open(audio_path, "rb") as f:
            audio_data = f.read()

        timestamp = str(int(time.time()))
        string_to_sign = (
            f"POST\n/v1/identify\n{self._acrcloud.access_key}\naudio\n1\n{timestamp}"
        )
        sign = base64.b64encode(
            hmac.new(
                self._acrcloud.access_secret.encode("ascii"),
                string_to_sign.encode("ascii"),
                digestmod=hashlib.sha1,
            ).digest()
        ).decode("ascii")

        form = aiohttp.FormData()
        form.add_field("sample", audio_data, filename="audio.wav", content_type="audio/wav")
        form.add_field("access_key", self._acrcloud.access_key)
        form.add_field("data_type", "audio")
        form.add_field("signature_version", "1")
        form.add_field("signature", sign)
        form.add_field("sample_bytes", str(len(audio_data)))
        form.add_field("timestamp", timestamp)

        host = (self._acrcloud.host or "").replace("https://", "").replace("http://", "").strip("/")
        if not host:
            host = "identify-ap-southeast-1.acrcloud.com"
        url = f"https://{host}/v1/identify"

        async with aiohttp.ClientSession() as session:
            async with session.post(
                url, data=form, timeout=aiohttp.ClientTimeout(total=20)
            ) as resp:
                if resp.status != 200:
                    result.api_error = "unavailable"
                    result.error = f"ACRCloud returned status {resp.status}"
                    logger.warning(f"ACRCloud HTTP {resp.status}")
                    return result

                data = await resp.json()

        status_code = data.get("status", {}).get("code", -1)
        status_msg = data.get("status", {}).get("msg", "Unknown error")
        if status_code != 0:
            logger.info(f"ACRCloud status code={status_code}: {status_msg}")
            if status_code == 1001:
                result.error = "No music recognized in audio."
            else:
                result.error = f"ACRCloud error: {status_msg}"
            return result

        metadata = data.get("metadata", {})
        music_list = metadata.get("music", [])

        if not music_list:
            result.error = "No music metadata returned."
            return result

        track = music_list[0]

        result.success = True
        result.title = track.get("title", "")
        result.confidence = float(track.get("score", 0))
        result.duration_ms = int(track.get("duration_ms", 0))
        result.release_date = track.get("release_date", "")
        result.album = track.get("album", {}).get("name", "") if isinstance(track.get("album"), dict) else ""

        artists = track.get("artists", [])
        if artists:
            result.artist = ", ".join(a.get("name", "") for a in artists if a.get("name"))

        genres = track.get("genres", [])
        if genres:
            result.genres = [g.get("name", "") for g in genres if g.get("name")]

        external_ids = track.get("external_ids", {})
        if external_ids:
            result.external_ids = external_ids

        external_metadata = track.get("external_metadata", {})

        spotify = external_metadata.get("spotify", {})
        if spotify:
            track_info = spotify.get("track", {})
            result.spotify_id = track_info.get("id")
            if result.spotify_id:
                result.spotify_url = f"https://open.spotify.com/track/{result.spotify_id}"

        apple = external_metadata.get("apple_music", {})
        if apple:
            result.apple_music_id = apple.get("track", {}).get("id")

        youtube = external_metadata.get("youtube", {})
        if youtube:
            result.youtube_id = youtube.get("vid")
            if result.youtube_id:
                result.youtube_url = f"https://www.youtube.com/watch?v={result.youtube_id}"

        deezer = external_metadata.get("deezer", {})
        if deezer:
            result.deezer_id = str(deezer.get("track", {}).get("id", ""))

        return result


music_recognition = MusicRecognition()
