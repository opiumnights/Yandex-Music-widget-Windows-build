"""Windows SMTC (media info & playback control) + WASAPI per-app volume for Yandex Music."""

import asyncio
import base64
import threading
from typing import Any, Dict, Optional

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


class WindowsMediaController:
    def __init__(self) -> None:
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()
        self._last_thumb_key: Optional[str] = None
        self._last_thumb_b64: Optional[str] = None

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def _run_coro(self, coro):
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return fut.result(timeout=3.0)

    async def _get_yandex_session(self):
        if not HAS_WINSDK:
            return None
        manager = await MediaManager.request_async()
        sessions = manager.get_sessions()
        fallback = None
        for s in sessions:
            app_id = (s.source_app_user_model_id or "").lower()
            if "yandex" in app_id:
                return s
            if fallback is None:
                fallback = s
        return fallback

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
        session = await self._get_yandex_session()
        if session is None:
            return {
                "connected": False,
                "title": "Яндекс Музыка не запущена",
                "artist": "Откройте приложение на ПК",
                "is_playing": False,
                "position": 0,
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

        position = 0
        duration = 0
        if timeline:
            position = max(0, int(timeline.position.total_seconds()))
            duration = max(0, int(timeline.end_time.total_seconds()))

        cache_key = f"{artist}::{title}"
        cover = await self._read_thumbnail_b64(props.thumbnail, cache_key)

        return {
            "connected": True,
            "title": title,
            "artist": artist,
            "is_playing": is_playing,
            "position": position,
            "duration": duration,
            "cover": cover,
        }

    def get_state(self) -> Dict[str, Any]:
        try:
            state = self._run_coro(self._fetch_state_async())
        except Exception:
            state = {
                "connected": False,
                "title": "Ожидание плеера...",
                "artist": "Яндекс Музыка",
                "is_playing": False,
                "position": 0,
                "duration": 0,
                "cover": None,
            }
        state["volume"] = self.get_volume()
        return state

    def toggle_play_pause(self) -> bool:
        async def _act():
            s = await self._get_yandex_session()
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
            s = await self._get_yandex_session()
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
            s = await self._get_yandex_session()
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
            s = await self._get_yandex_session()
            if s:
                # SMTC expects 100-nanosecond ticks
                await s.try_change_playback_position_async(int(seconds) * 10_000_000)
                return True
            return False

        try:
            return bool(self._run_coro(_act()))
        except Exception:
            return False

    def _find_yandex_audio_session(self):
        if not HAS_PYCAW:
            return None
        comtypes.CoInitialize()
        try:
            sessions = AudioUtilities.GetAllSessions()
            for session in sessions:
                if session.Process and session.Process.name().lower() in YANDEX_PROCESS_NAMES:
                    return session._ctl.QueryInterface(ISimpleAudioVolume)
        except Exception:
            return None
        return None

    def get_volume(self) -> int:
        vol_ctl = self._find_yandex_audio_session()
        if vol_ctl is None:
            return 100
        try:
            return int(round(vol_ctl.GetMasterVolume() * 100))
        except Exception:
            return 100

    def set_volume(self, percent: int) -> int:
        clamped = max(0, min(100, int(percent)))
        vol_ctl = self._find_yandex_audio_session()
        if vol_ctl is not None:
            try:
                vol_ctl.SetMasterVolume(clamped / 100.0, None)
            except Exception:
                pass
        return clamped
