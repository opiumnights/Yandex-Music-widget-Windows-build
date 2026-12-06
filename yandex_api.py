"""Secure Yandex Music token storage (Windows Credential Manager) and Like/Dislike API."""

from typing import Optional, Set, Tuple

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
        self._last_lookup_key: Optional[str] = None
        self._last_track_id: Optional[str] = None
        self.init_from_keyring()

    def get_saved_token(self) -> Optional[str]:
        if not HAS_KEYRING:
            return None
        try:
            return keyring.get_password(KEYRING_SERVICE, KEYRING_USER)
        except Exception:
            return None

    def save_token(self, token: str) -> Tuple[bool, str]:
        token = (token or "").strip()
        if not token:
            return False, "Токен пустой"
        if not HAS_YM:
            return False, "Библиотека yandex-music не установлена"
        try:
            client = Client(token).init()
            self._client = client
            self._refresh_likes()
            if HAS_KEYRING:
                keyring.set_password(KEYRING_SERVICE, KEYRING_USER, token)
            return True, "Токен сохранён в Диспетчер учётных данных Windows"
        except Exception as exc:
            return False, f"Ошибка авторизации: {exc}"

    def clear_token(self) -> None:
        self._client = None
        self._liked_ids.clear()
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
            self._client = Client(token).init()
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

    def resolve_track_id(self, title: str, artist: str) -> Optional[str]:
        if not self._client or not title:
            return None
        key = f"{artist}::{title}"
        if key == self._last_lookup_key and self._last_track_id:
            return self._last_track_id
        try:
            query = f"{artist} {title}".strip()
            search = self._client.search(query, type_="track")
            if search and search.tracks and search.tracks.results:
                track_id = str(search.tracks.results[0].id)
                self._last_lookup_key = key
                self._last_track_id = track_id
                return track_id
        except Exception:
            pass
        return None

    def get_track_context(self, title: str, artist: str) -> Tuple[bool, str]:
        """Returns (is_liked, source_label)."""
        if not self._client:
            return False, "Яндекс Музыка"
        track_id = self.resolve_track_id(title, artist)
        if not track_id:
            return False, "Яндекс Музыка"
        liked = track_id in self._liked_ids
        source = "Плейлист · Мне нравится" if liked else "Моя волна / Поток"
        return liked, source

    def toggle_like(self, title: str, artist: str) -> Tuple[bool, bool, str]:
        """Returns (ok, new_liked_state, message)."""
        if not self._client:
            return False, False, "Добавьте токен через правый клик → Авторизация"
        track_id = self.resolve_track_id(title, artist)
        if not track_id:
            return False, False, "Трек не найден в каталоге"
        try:
            if track_id in self._liked_ids:
                self._client.users_likes_tracks_remove(track_id)
                self._liked_ids.discard(track_id)
                return True, False, f"Лайк снят: {title}"
            else:
                self._client.users_likes_tracks_add(track_id)
                self._liked_ids.add(track_id)
                return True, True, f"Лайк отправлен: {title}"
        except Exception as exc:
            return False, False, f"Ошибка API: {exc}"

    def dislike(self, title: str, artist: str) -> Tuple[bool, str]:
        if not self._client:
            return False, "Добавьте токен через правый клик → Авторизация"
        track_id = self.resolve_track_id(title, artist)
        if not track_id:
            return False, "Трек не найден в каталоге"
        try:
            self._client.users_dislikes_tracks_add(track_id)
            self._liked_ids.discard(track_id)
            return True, f"Дизлайк «{title}» — переключаю"
        except Exception as exc:
            return False, f"Ошибка API: {exc}"
