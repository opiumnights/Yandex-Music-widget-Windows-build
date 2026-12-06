"""Desktop Yandex Music Widget for Windows 10/11 (Edge WebView2 + SMTC + WASAPI)."""

import ctypes
import os
import sys
import threading
import time
import webview
from PIL import Image, ImageDraw
import pystray

from media_windows import WindowsMediaController
from yandex_api import YandexMusicService


WIDGET_W = 432
WIDGET_H = 166

HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010


def resource_path(rel_path: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel_path)


def _find_widget_hwnd() -> int:
    try:
        return ctypes.windll.user32.FindWindowW(None, "Яндекс Музыка Виджет")
    except Exception:
        return 0


def apply_rounded_region(hwnd: int, w: int, h: int, radius: int = 20) -> None:
    if not hwnd:
        return
    try:
        rgn = ctypes.windll.gdi32.CreateRoundRectRgn(0, 0, w + 1, h + 1, radius * 2, radius * 2)
        ctypes.windll.user32.SetWindowRgn(hwnd, rgn, True)
    except Exception:
        pass


def set_window_topmost(hwnd: int, on_top: bool) -> None:
    if not hwnd:
        return
    try:
        flag = HWND_TOPMOST if on_top else HWND_NOTOPMOST
        ctypes.windll.user32.SetWindowPos(
            hwnd, flag, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
        )
    except Exception:
        pass


class WidgetBridge:
    def __init__(self, media: WindowsMediaController, ym: YandexMusicService) -> None:
        self.media = media
        self.ym = ym
        self.window = None
        self.hwnd = 0
        self.on_top = True
        self._running = True
        self._lock = threading.Lock()
        self._cached_state = {
            "connected": False,
            "title": "Яндекс Музыка не играет",
            "artist": "Запустите трек в приложении на ПК",
            "is_playing": False,
            "position": 0,
            "duration": 0,
            "cover": None,
            "volume": 100,
            "liked": False,
            "source": "Яндекс Музыка",
            "authorized": self.ym.is_authorized,
            "on_top": True,
            "allow_browser": True,
        }
        self._poll_thread = threading.Thread(target=self._poll_loop, daemon=True)
        self._poll_thread.start()

    def attach_window(self, window) -> None:
        self.window = window

    def _poll_loop(self) -> None:
        while self._running:
            try:
                state = self.media.get_state()
                title = state.get("title", "")
                artist = state.get("artist", "")
                if state.get("connected"):
                    liked, source = self.ym.get_track_context(title, artist)
                else:
                    liked, source = False, "Яндекс Музыка"
                state["liked"] = liked
                state["source"] = source
                state["authorized"] = self.ym.is_authorized
                state["on_top"] = self.on_top
                with self._lock:
                    self._cached_state = state
            except Exception:
                pass
            time.sleep(1.0)

    def get_state(self):
        with self._lock:
            return dict(self._cached_state)

    def toggle_play(self):
        threading.Thread(target=self.media.toggle_play_pause, daemon=True).start()
        return True

    def next_track(self):
        threading.Thread(target=self.media.next_track, daemon=True).start()
        return True

    def prev_track(self):
        threading.Thread(target=self.media.prev_track, daemon=True).start()
        return True

    def seek(self, seconds: int):
        threading.Thread(target=self.media.seek, args=(seconds,), daemon=True).start()
        return True

    def set_volume(self, percent: int):
        vol = self.media.set_volume(percent)
        with self._lock:
            self._cached_state["volume"] = vol
        return vol

    def toggle_like(self):
        with self._lock:
            title = self._cached_state.get("title", "")
            artist = self._cached_state.get("artist", "")
        ok, liked, msg = self.ym.toggle_like(title, artist)
        if ok:
            with self._lock:
                self._cached_state["liked"] = liked
        return {"ok": ok, "liked": liked, "message": msg}

    def dislike_track(self):
        with self._lock:
            title = self._cached_state.get("title", "")
            artist = self._cached_state.get("artist", "")
        ok, msg = self.ym.dislike(title, artist)
        if ok:
            threading.Thread(target=self.media.next_track, daemon=True).start()
        return {"ok": ok, "message": msg}

    def save_token(self, token: str):
        ok, msg = self.ym.save_token(token)
        return {"ok": ok, "message": msg, "authorized": self.ym.is_authorized}

    def toggle_browser(self):
        self.media.allow_browser = not self.media.allow_browser
        with self._lock:
            self._cached_state["allow_browser"] = self.media.allow_browser
        return self.media.allow_browser

    def toggle_on_top(self):
        self.on_top = not self.on_top
        if not self.hwnd:
            self.hwnd = _find_widget_hwnd()
        set_window_topmost(self.hwnd, self.on_top)
        with self._lock:
            self._cached_state["on_top"] = self.on_top
        return self.on_top

    def quit_app(self):
        self._running = False
        if self.window is not None:
            try:
                self.window.destroy()
            except Exception:
                os._exit(0)


def create_tray_image() -> Image.Image:
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((4, 4, 60, 60), fill=(11, 16, 23, 255), outline=(192, 132, 252, 255), width=4)
    draw.polygon([(26, 20), (26, 44), (46, 32)], fill=(244, 114, 182, 255))
    return img


def start_tray(bridge: WidgetBridge) -> None:
    def on_toggle_top(icon, item):
        bridge.toggle_on_top()

    def on_quit(icon, item):
        icon.stop()
        bridge.quit_app()

    menu = pystray.Menu(
        pystray.MenuItem("Поверх всех окон", on_toggle_top, checked=lambda item: bridge.on_top),
        pystray.MenuItem("Выход", on_quit),
    )
    icon = pystray.Icon("YandexMusicWidget", create_tray_image(), "Яндекс Музыка Виджет", menu)
    icon.run()


def on_window_shown(bridge: WidgetBridge) -> None:
    time.sleep(0.25)
    hwnd = _find_widget_hwnd()
    bridge.hwnd = hwnd
    apply_rounded_region(hwnd, WIDGET_W, WIDGET_H, radius=20)
    set_window_topmost(hwnd, bridge.on_top)


def main() -> None:
    media = WindowsMediaController()
    ym = YandexMusicService()
    bridge = WidgetBridge(media, ym)

    html_path = resource_path(os.path.join("ui", "widget.html"))
    window = webview.create_window(
        title="Яндекс Музыка Виджет",
        url=html_path,
        js_api=bridge,
        width=WIDGET_W,
        height=WIDGET_H,
        frameless=True,
        transparent=False,
        background_color="#0b1017",
        on_top=True,
        resizable=False,
        easy_drag=False,
    )
    bridge.attach_window(window)

    threading.Thread(target=start_tray, args=(bridge,), daemon=True).start()
    webview.start(on_window_shown, bridge, debug=False)


if __name__ == "__main__":
    main()
