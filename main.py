"""Desktop Yandex Music Widget for Windows 10/11 (Edge WebView2 + SMTC + WASAPI)."""

import ctypes
from ctypes import wintypes
import os
import sys
import threading
import time
import webview
from PIL import Image, ImageDraw
import pystray

from media_windows import WindowsMediaController
from yandex_api import YandexMusicService


WIDGET_W = 440
WIDGET_H = 182

SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    ctypes.c_uint,
]
user32.SetWindowPos.restype = wintypes.BOOL

user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL

user32.SetWindowRgn.argtypes = [wintypes.HWND, wintypes.HRGN, wintypes.BOOL]
user32.SetWindowRgn.restype = ctypes.c_int

gdi32.CreateRoundRectRgn.argtypes = [
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int,
]
gdi32.CreateRoundRectRgn.restype = wintypes.HRGN

user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD

user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL


def resource_path(rel_path: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel_path)


def find_own_hwnd() -> int:
    """Find the top-level visible window belonging to this process (64-bit safe)."""
    my_pid = os.getpid()
    found = [0]

    @WNDENUMPROC
    def _cb(hwnd, lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == my_pid:
            rect = wintypes.RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                w = rect.right - rect.left
                h = rect.bottom - rect.top
                if w >= 200 and h >= 100:
                    found[0] = hwnd
                    return False
        return True

    try:
        user32.EnumWindows(_cb, 0)
    except Exception:
        pass
    return found[0]


def apply_rounded_region(hwnd: int) -> None:
    """Clip window to rounded corners using actual physical DPI dimensions."""
    if not hwnd:
        return
    try:
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return
        phys_w = rect.right - rect.left
        phys_h = rect.bottom - rect.top
        scale = phys_w / float(WIDGET_W) if phys_w > 0 else 1.0
        r = max(16, int(round(20 * scale)))
        rgn = gdi32.CreateRoundRectRgn(0, 0, phys_w + 1, phys_h + 1, r * 2, r * 2)
        if rgn:
            user32.SetWindowRgn(hwnd, rgn, True)
    except Exception:
        pass


def set_window_topmost(hwnd: int, on_top: bool) -> bool:
    """Toggle Always-On-Top via 64-bit safe Win32 SetWindowPos."""
    if not hwnd:
        return False
    try:
        # HWND_TOPMOST = -1, HWND_NOTOPMOST = -2 (signed pointer values)
        insert_after = ctypes.c_void_p(-1 if on_top else -2)
        return bool(
            user32.SetWindowPos(
                hwnd, insert_after, 0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            )
        )
    except Exception:
        return False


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
            "artist": "Запустите трек в приложении или браузере",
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
            self.hwnd = find_own_hwnd()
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
    for _ in range(20):
        hwnd = find_own_hwnd()
        if hwnd:
            bridge.hwnd = hwnd
            apply_rounded_region(hwnd)
            set_window_topmost(hwnd, bridge.on_top)
            break
        time.sleep(0.15)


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
