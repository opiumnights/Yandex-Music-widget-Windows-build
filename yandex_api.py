"""Secure Yandex Music token storage (Windows Credential Manager) and real Like API."""

from typing import Dict, Optional, Set, Tuple

try:
    import keyring
    HAS_KEYRING = True
except ImportError:
    HAS_KEYRING = False

try:
    from yandex_music import Client
    HAS_YM = True
except ImportError:
    HAS_YM = False


KEYRING_SERVICE = "YandexMusicDesktopWidget"
KEYRING_USER = "oauth_token"


class YandexMusicService:
    def __init__(self) -> None:
        self._client: Optional["Client"] = None
        self._liked_ids: Set[str] = set()
        self._track_cache: Dict[str, Optional[object]] = {}
        self.init_from_keyring()

    def get_saved_token(self) -> Optional[str]:
        if not HAS_KEYRING:
            return None
        try:
            return keyring.get_password(KEYRING_SERVICE, KEYRING_USER)
        except Exception:
            return None

    def _init_verified_client(self, token: str) -> "Client":
        client = Client(token).init()
        if not client.me or not client.me.account or not client.me.account.uid:
            raise ValueError("Токен недействителен или сессия не авторизована")
        return client

    def save_token(self, token: str) -> Tuple[bool, str]:
        token = (token or "").strip()
        if not token:
            return False, "Токен пустой"
        if not HAS_YM:
            return False, "Библиотека yandex-music не установлена"
        try:
            client = self._init_verified_client(token)
            self._client = client
            self._track_cache.clear()
            self._refresh_likes()
            if HAS_KEYRING:
                keyring.set_password(KEYRING_SERVICE, KEYRING_USER, token)
            login = client.me.account.login or "аккаунт"
            return True, f"Подключён Яндекс ID: {login}"
        except Exception as exc:
            self._client = None
            return False, f"Ошибка входа: {exc}"

    def clear_token(self) -> None:
        self._client = None
        self._liked_ids.clear()
        self._track_cache.clear()
        if HAS_KEYRING:
            try:
                keyring.delete_password(KEYRING_SERVICE, KEYRING_USER)
            except Exception:
                pass

    def init_from_keyring(self) -> bool:
        token = self.get_saved_token()
        if not token or not HAS_YM:
            return False
        try:
            self._client = self._init_verified_client(token)
            self._refresh_likes()
            return True
        except Exception:
            self._client = None
            return False

    @property
    def is_authorized(self) -> bool:
        return self._client is not None

    def _refresh_likes(self) -> None:
        if not self._client:
            return
        try:
            likes = self._client.users_likes_tracks()
            if likes:
                self._liked_ids = {str(t.id) for t in likes}
        except Exception:
            pass

    def resolve_track(self, title: str, artist: str):
        if not self._client or not title:
            return None
        key = f"{artist}::{title}"
        if key in self._track_cache:
            return self._track_cache[key]
        found = None
        try:
            query = f"{artist} {title}".strip()
            search = self._client.search(query, type_="track")
            if search and search.tracks and search.tracks.results:
                found = search.tracks.results[0]
        except Exception:
            found = None
        self._track_cache[key] = found
        return found

    def _get_active_queue_source(self) -> str:
        if not self._client:
            return "Яндекс Музыка"
        try:
            queues = self._client.queues_list()
            if not queues:
                return "Яндекс Музыка"
            q = queues[0]
            ctx = getattr(q, "context", None)
            if ctx is None and getattr(q, "id", None):
                full_q = self._client.queue(q.id)
                ctx = getattr(full_q, "context", None)
            if not ctx:
                return "Яндекс Музыка"
            ctype = (getattr(ctx, "type", "") or "").lower()
            desc = (getattr(ctx, "description", "") or "").strip()
            if ctype == "radio":
                return f"Моя волна · {desc}" if desc and desc.lower() != "моя волна" else "Моя волна"
            if ctype == "playlist":
                return f"Плейлист · {desc}" if desc else "Плейлист"
            if ctype == "artist":
                return f"Исполнитель · {desc}" if desc else "Исполнитель"
            if ctype == "album":
                return f"Альбом · {desc}" if desc else "Альбом"
            if desc:
                return desc
        except Exception:
            pass
        return "Яндекс Музыка"

    def get_track_context(self, title: str, artist: str) -> Tuple[bool, str]:
        if not self._client:
            return False, "Яндекс Музыка"
        track = self.resolve_track(title, artist)
        liked = bool(track and str(track.id) in self._liked_ids)
        source = self._get_active_queue_source()
        return liked, source

    def toggle_like(self, title: str, artist: str) -> Tuple[bool, bool, str]:
        if not self._client:
            return False, False, "Сначала войдите: правый клик → Войти в Яндекс ID"
        track = self.resolve_track(title, artist)
        if not track:
            return False, False, "Трек не найден в Яндекс Музыке"
        tid = str(track.id)
        try:
            if tid in self._liked_ids:
                res = track.dislike()
                if res:
                    self._liked_ids.discard(tid)
                    return True, False, f"Убрано из «Мне нравится»: {title}"
                return False, True, "Яндекс не подтвердил снятие лайка"
            else:
                res = track.like()
                if res:
                    self._liked_ids.add(tid)
                    return True, True, f"Добавлено в «Мне нравится»: {title}"
                return False, False, "Яндекс не подтвердил добавление лайка"
        except Exception as exc:
            return False, tid in self._liked_ids, f"Ошибка API: {exc}"
