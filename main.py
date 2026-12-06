"""Desktop Yandex Music Widget for Windows 10/11 (Edge WebView2 + SMTC + WASAPI)."""

import os
import sys
import threading
import webview
from PIL import Image, ImageDraw
import pystray

from media_windows import WindowsMediaController
from yandex_api import YandexMusicService


def resource_path(rel_path: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel_path)


class WidgetBridge:
    def __init__(self, media: WindowsMediaController, ym: YandexMusicService) -> None:
        self.media = media
        self.ym = ym
        self.window = None
        self.on_top = True
        self._last_title = ""
        self._last_artist = ""

    def attach_window(self, window) -> None:
        self.window = window

    def get_state(self):
        state = self.media.get_state()
        title = state.get("title", "")
        artist = state.get("artist", "")
        if state.get("connected"):
            liked, source = self.ym.get_track_context(title, artist)
        else:
            liked, source = False, "Ожидание"
        state["liked"] = liked
        state["source"] = source
        state["authorized"] = self.ym.is_authorized
        state["on_top"] = self.on_top
        self._last_title = title
        self._last_artist = artist
        return state

    def toggle_play(self):
        return self.media.toggle_play_pause()

    def next_track(self):
        return self.media.next_track()

    def prev_track(self):
        return self.media.prev_track()

    def seek(self, seconds: int):
        return self.media.seek(seconds)

    def set_volume(self, percent: int):
        return self.media.set_volume(percent)

    def toggle_like(self):
        ok, liked, msg = self.ym.toggle_like(self._last_title, self._last_artist)
        return {"ok": ok, "liked": liked, "message": msg}

    def dislike_track(self):
        ok, msg = self.ym.dislike(self._last_title, self._last_artist)
        if ok:
            self.media.next_track()
        return {"ok": ok, "message": msg}

    def save_token(self, token: str):
        ok, msg = self.ym.save_token(token)
        return {"ok": ok, "message": msg, "authorized": self.ym.is_authorized}

    def clear_token(self):
        self.ym.clear_token()
        return {"ok": True, "message": "Токен удалён"}

    def toggle_on_top(self):
        self.on_top = not self.on_top
        if self.window is not None:
            self.window.on_top = self.on_top
        return self.on_top

    def quit_app(self):
        if self.window is not None:
            self.window.destroy()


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


def main() -> None:
    media = WindowsMediaController()
    ym = YandexMusicService()
    bridge = WidgetBridge(media, ym)

    html_path = resource_path(os.path.join("ui", "widget.html"))
    window = webview.create_window(
        title="Яндекс Музыка Виджет",
        url=html_path,
        js_api=bridge,
        width=492,
        height=248,
        frameless=True,
        transparent=True,
        on_top=True,
        resizable=False,
        easy_drag=False,
    )
    bridge.attach_window(window)

    tray_thread = threading.Thread(target=start_tray, args=(bridge,), daemon=True)
    tray_thread.start()

    webview.start(debug=False)


if __name__ == "__main__":
    main()
