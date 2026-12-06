"""Windows SMTC (media info & playback control) + WASAPI per-app volume for Yandex Music."""

import asyncio
from datetime import datetime, timezone
import base64
import threading
import time
from typing import Any, Dict, Optional, Tuple

try:
    from winsdk.windows.media.control import (
        GlobalSystemMediaTransportControlsSessionManager as MediaManager,
        GlobalSystemMediaTransportControlsSessionPlaybackStatus as PlaybackStatus,
    )
    from winsdk.windows.storage.streams import DataReader
    HAS_WINSDK = True
except ImportError:
    HAS_WINSDK = False

try:
    import comtypes
    from pycaw.pycaw import AudioUtilities, ISimpleAudioVolume
    HAS_PYCAW = True
except ImportError:
    HAS_PYCAW = False


YANDEX_PROCESS_NAMES = ("yandexmusic.exe", "yandex music.exe", "яндекс музыка.exe")
BROWSER_IDS = ("browser", "chrome", "msedge", "firefox", "opera", "vivaldi", "brave", "308046b0af4a39cb")
BROWSER_PROCESS_NAMES = ("chrome.exe", "msedge.exe", "browser.exe", "firefox.exe", "opera.exe", "vivaldi.exe", "brave.exe")


class WindowsMediaController:
    def __init__(self) -> None:
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        self._last_thumb_key: Optional[str] = None
        self._last_thumb_b64: Optional[str] = None
        self._manager = None
        self._com_init = False
        self.allow_browser: bool = True
        self._active_is_browser: bool = False

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def _run_coro(self, coro):
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return fut.result(timeout=2.5)

    async def _get_manager(self):
        if not HAS_WINSDK:
            return None
        if self._manager is None:
            self._manager = await MediaManager.request_async()
        return self._manager

    @staticmethod
    def _is_yandex_app(app_id: str) -> bool:
        return ("yandex" in app_id and "music" in app_id) or "yandexmusic" in app_id

    @staticmethod
    def _is_browser_app(app_id: str) -> bool:
        return any(b in app_id for b in BROWSER_IDS)

    @staticmethod
    def _is_playing(session) -> bool:
        if not HAS_WINSDK:
            return False
        pb = session.get_playback_info()
        return bool(pb and pb.playback_status == PlaybackStatus.PLAYING)

    async def _is_valid_browser_music(self, session) -> bool:
        try:
            props = await session.try_get_media_properties_async()
            title = (props.title or "").strip().lower()
            artist = (props.artist or "").strip().lower()
            if not title:
                return False
            # Filter out Twitch / live streams with no duration and stream-like titles
            timeline = session.get_timeline_properties()
            dur = int(timeline.end_time.total_seconds()) if timeline else 0
            if dur == 0 and (not artist or "twitch" in title or "twitch" in artist or "stream" in title):
                return False
            return True
        except Exception:
            return False

    async def _get_target_session(self) -> Tuple[Any, bool]:
        manager = await self._get_manager()
        if manager is None:
            return None, False
        sessions = list(manager.get_sessions())

        yandex_playing = None
        yandex_paused = None
        browser_playing = None
        browser_paused = None

        for s in sessions:
            app_id = (s.source_app_user_model_id or "").lower()
            playing = self._is_playing(s)
            if not self._is_browser_app(app_id) and self._is_yandex_app(app_id):
                if playing and yandex_playing is None:
                    yandex_playing = s
                elif yandex_paused is None:
                    yandex_paused = s
            elif self.allow_browser and self._is_browser_app(app_id):
                if await self._is_valid_browser_music(s):
                    if playing and browser_playing is None:
                        browser_playing = s
                    elif browser_paused is None:
                        browser_paused = s

        if yandex_playing is not None:
            return yandex_playing, False
        if browser_playing is not None:
            return browser_playing, True
        if yandex_paused is not None:
            return yandex_paused, False
        if browser_paused is not None:
            return browser_paused, True
        return None, False

    async def _read_thumbnail_b64(self, thumb_ref, cache_key: str) -> Optional[str]:
        if thumb_ref is None:
            return None
        if cache_key == self._last_thumb_key and self._last_thumb_b64:
            return self._last_thumb_b64
        try:
            stream = await thumb_ref.open_read_async()
            size = stream.size
            if size == 0:
                return None
            reader = DataReader(stream.get_input_stream_at(0))
            await reader.load_async(size)
            buf = bytearray(size)
            reader.read_bytes(buf)
            b64 = "data:image/jpeg;base64," + base64.b64encode(bytes(buf)).decode("ascii")
            self._last_thumb_key = cache_key
            self._last_thumb_b64 = b64
            return b64
        except Exception:
            return None

    async def _fetch_state_async(self) -> Dict[str, Any]:
        session, is_browser = await self._get_target_session()
        self._active_is_browser = is_browser
        if session is None:
            return {
                "connected": False,
                "from_browser": False,
                "title": "Яндекс Музыка не играет",
                "artist": "Запустите трек в приложении или браузере",
                "is_playing": False,
                "position": 0.0,
                "position_ts": time.time(),
                "duration": 0,
                "cover": None,
            }

        props = await session.try_get_media_properties_async()
        playback = session.get_playback_info()
        timeline = session.get_timeline_properties()

        title = (props.title or "Без названия").strip()
        artist = (props.artist or "Неизвестный исполнитель").strip()
        is_playing = (
            playback.playback_status == PlaybackStatus.PLAYING
            if HAS_WINSDK and playback
            else False
        )

        position = 0.0
        duration = 0
        if timeline:
            base_pos = timeline.position.total_seconds()
            duration = max(0, int(timeline.end_time.total_seconds()))
            if is_playing and getattr(timeline, "last_updated_time", None):
                try:
                    last_upd = timeline.last_updated_time
                    now_utc = datetime.now(timezone.utc)
                    elapsed = (now_utc - last_upd).total_seconds()
                    if 0 <= elapsed < 36000:
                        base_pos += elapsed
                except Exception:
                    pass
            position = max(0.0, min(float(duration) if duration > 0 else 1e9, float(base_pos)))

        cache_key = f"{artist}::{title}"
        cover = await self._read_thumbnail_b64(props.thumbnail, cache_key)

        return {
            "connected": True,
            "from_browser": is_browser,
            "title": title,
            "artist": artist,
            "is_playing": is_playing,
            "position": position,
            "position_ts": time.time(),
            "duration": duration,
            "cover": cover,
        }

    def get_state(self) -> Dict[str, Any]:
        try:
            state = self._run_coro(self._fetch_state_async())
        except Exception:
            self._manager = None
            state = {
                "connected": False,
                "from_browser": False,
                "title": "Яндекс Музыка не играет",
                "artist": "Запустите трек в приложении или браузере",
                "is_playing": False,
                "position": 0.0,
                "position_ts": time.time(),
                "duration": 0,
                "cover": None,
            }
        state["volume"] = self.get_volume()
        state["allow_browser"] = self.allow_browser
        return state

    def toggle_play_pause(self) -> bool:
        async def _act():
            s, _ = await self._get_target_session()
            if s:
                await s.try_toggle_play_pause_async()
                return True
            return False

        try:
            return bool(self._run_coro(_act()))
        except Exception:
            return False

    def next_track(self) -> bool:
        async def _act():
            s, _ = await self._get_target_session()
            if s:
                await s.try_skip_next_async()
                return True
            return False

        try:
            return bool(self._run_coro(_act()))
        except Exception:
            return False

    def prev_track(self) -> bool:
        async def _act():
            s, _ = await self._get_target_session()
            if s:
                await s.try_skip_previous_async()
                return True
            return False

        try:
            return bool(self._run_coro(_act()))
        except Exception:
            return False

    def seek(self, seconds: int) -> bool:
        async def _act():
            s, _ = await self._get_target_session()
            if s:
                await s.try_change_playback_position_async(int(seconds) * 10_000_000)
                return True
            return False

        try:
            return bool(self._run_coro(_act()))
        except Exception:
            return False

    def _find_audio_session(self):
        if not HAS_PYCAW:
            return None
        if not self._com_init:
            try:
                comtypes.CoInitialize()
                self._com_init = True
            except Exception:
                pass
        target_names = BROWSER_PROCESS_NAMES if self._active_is_browser else YANDEX_PROCESS_NAMES
        try:
            sessions = AudioUtilities.GetAllSessions()
            for session in sessions:
                if session.Process and session.Process.name().lower() in target_names:
                    return session._ctl.QueryInterface(ISimpleAudioVolume)
        except Exception:
            return None
        return None

    def get_volume(self) -> int:
        vol_ctl = self._find_audio_session()
        if vol_ctl is None:
            return 100
        try:
            return int(round(vol_ctl.GetMasterVolume() * 100))
        except Exception:
            return 100

    def set_volume(self, percent: int) -> int:
        clamped = max(0, min(100, int(percent)))
        vol_ctl = self._find_audio_session()
        if vol_ctl is not None:
            try:
                vol_ctl.SetMasterVolume(clamped / 100.0, None)
            except Exception:
                pass
        return clamped
