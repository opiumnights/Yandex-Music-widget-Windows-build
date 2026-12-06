"""Desktop Yandex Music Widget for Windows 10/11 (Edge WebView2 + SMTC + WASAPI)."""

import ctypes
from ctypes import wintypes
import os
import re
import sys
import threading
import time
import webview
from PIL import Image, ImageDraw
import pystray

from media_windows import WindowsMediaController
from yandex_api import YandexMusicService


WIDGET_W = 428
WIDGET_H = 224

SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010

MF_STRING = 0x0000
MF_SEPARATOR = 0x0800
MF_CHECKED = 0x0008
MF_UNCHECKED = 0x0000
TPM_RETURNCMD = 0x0100
TPM_NONOTIFY = 0x0080
TPM_LEFTALIGN = 0x0000
TPM_TOPALIGN = 0x0000
VK_LBUTTON = 0x01
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
SW_HIDE = 0
SW_SHOWNOACTIVATE = 4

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

user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.GetCursorPos.restype = wintypes.BOOL

user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short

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

user32.CreatePopupMenu.argtypes = []
user32.CreatePopupMenu.restype = wintypes.HMENU

user32.AppendMenuW.argtypes = [wintypes.HMENU, ctypes.c_uint, ctypes.c_size_t, wintypes.LPCWSTR]
user32.AppendMenuW.restype = wintypes.BOOL

user32.TrackPopupMenu.argtypes = [
    wintypes.HMENU, ctypes.c_uint, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, wintypes.HWND, ctypes.c_void_p,
]
user32.TrackPopupMenu.restype = ctypes.c_int

user32.DestroyMenu.argtypes = [wintypes.HMENU]
user32.DestroyMenu.restype = wintypes.BOOL

user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
]
user32.CreateWindowExW.restype = wintypes.HWND

user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.DestroyWindow.restype = wintypes.BOOL

user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL

user32.PostMessageW.argtypes = [wintypes.HWND, ctypes.c_uint, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL

user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL

_get_wl = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
_set_wl = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
_get_wl.argtypes = [wintypes.HWND, ctypes.c_int]
_get_wl.restype = ctypes.c_ssize_t
_set_wl.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
_set_wl.restype = ctypes.c_ssize_t

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL


def find_own_hwnd() -> int:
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
                if (rect.right - rect.left) >= 200 and (rect.bottom - rect.top) >= 100:
                    found[0] = hwnd
                    return False
        return True

    try:
        user32.EnumWindows(_cb, 0)
    except Exception:
        pass
    return found[0]


def get_window_hwnd(window) -> int:
    if window is not None:
        try:
            native = getattr(window, "native", None)
            if native is not None and hasattr(native, "Handle"):
                return int(native.Handle.ToInt64())
        except Exception:
            pass
    return find_own_hwnd()


def apply_rounded_region(hwnd: int) -> None:
    if not hwnd:
        return
    try:
        dwmapi = ctypes.windll.dwmapi
        pref = ctypes.c_int(2)  # DWMWCP_ROUND (8px native antialiased corner on Win11)
        hr = dwmapi.DwmSetWindowAttribute(wintypes.HWND(hwnd), 33, ctypes.byref(pref), ctypes.sizeof(pref))
        if hr == 0:
            return
    except Exception:
        pass
    try:
        rect = wintypes.RECT()
        if user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            phys_w = rect.right - rect.left
            phys_h = rect.bottom - rect.top
            scale = phys_w / float(WIDGET_W) if phys_w > 0 else 1.0
            d = max(14, int(round(16 * scale)))
            rgn = gdi32.CreateRoundRectRgn(0, 0, phys_w + 1, phys_h + 1, d, d)
            if rgn:
                user32.SetWindowRgn(hwnd, rgn, True)
    except Exception:
        pass


def hide_from_taskbar(hwnd: int) -> None:
    """Remove window button from Windows Taskbar while keeping widget visible on desktop."""
    if not hwnd:
        return
    try:
        ex_style = _get_wl(hwnd, GWL_EXSTYLE)
        new_style = (ex_style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
        user32.ShowWindow(hwnd, SW_HIDE)
        _set_wl(hwnd, GWL_EXSTYLE, new_style)
        user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
    except Exception:
        pass


def set_window_topmost(hwnd: int, on_top: bool) -> bool:
    if not hwnd:
        return False
    try:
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
        self._dragging = False
        self._menu_open = False
        self._pending_hud = ""
        self._lock = threading.Lock()
        self._wake_event = threading.Event()
        self._cached_state = {
            "connected": False,
            "title": "Яндекс Музыка не играет",
            "artist": "Запустите трек в приложении или браузере",
            "is_playing": False,
            "position": 0.0,
            "position_ts": time.time(),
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

    def _refresh_once(self) -> None:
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

    def _poll_loop(self) -> None:
        while self._running:
            self._refresh_once()
            self._wake_event.wait(0.55)
            self._wake_event.clear()

    def get_state(self):
        with self._lock:
            st = dict(self._cached_state)
        if st.get("is_playing") and st.get("position_ts"):
            dt = max(0.0, time.time() - float(st["position_ts"]))
            dur = float(st.get("duration") or 0)
            live_pos = float(st.get("position") or 0) + dt
            if dur > 0:
                live_pos = min(dur, live_pos)
            st["position"] = live_pos
        with self._lock:
            if self._pending_hud:
                st["hud_message"] = self._pending_hud
                self._pending_hud = ""
        return st

    def start_drag(self):
        if self._dragging:
            return False
        if not self.hwnd:
            self.hwnd = get_window_hwnd(self.window)
        if not self.hwnd:
            return False

        pt0 = wintypes.POINT()
        rect0 = wintypes.RECT()
        if not user32.GetCursorPos(ctypes.byref(pt0)) or not user32.GetWindowRect(self.hwnd, ctypes.byref(rect0)):
            return False

        self._dragging = True

        def _drag_loop():
            try:
                cur = wintypes.POINT()
                while self._running and (user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000):
                    if user32.GetCursorPos(ctypes.byref(cur)):
                        nx = rect0.left + (cur.x - pt0.x)
                        ny = rect0.top + (cur.y - pt0.y)
                        user32.SetWindowPos(
                            self.hwnd, None, nx, ny, 0, 0,
                            SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE,
                        )
                    time.sleep(0.008)
            finally:
                self._dragging = False

        threading.Thread(target=_drag_loop, daemon=True).start()
        return True

    def _set_hud(self, text: str) -> None:
        with self._lock:
            self._pending_hud = text

    def show_context_menu(self):
        """Non-blocking native Windows popup menu at cursor (never stalls WebView2 JS bridge)."""
        if self._menu_open:
            return True
        self._menu_open = True
        threading.Thread(target=self._run_context_menu, daemon=True).start()
        return True

    def _run_context_menu(self) -> None:
        try:
            pt = wintypes.POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            hmenu = user32.CreatePopupMenu()
            if not hmenu:
                return
            dummy = user32.CreateWindowExW(0, "STATIC", "", 0, 0, 0, 0, 0, None, None, None, None)
            cmd = 0
            try:
                user32.AppendMenuW(hmenu, MF_STRING | (MF_CHECKED if self.on_top else MF_UNCHECKED), 1, "Поверх всех окон")
                user32.AppendMenuW(hmenu, MF_STRING | (MF_CHECKED if self.media.allow_browser else MF_UNCHECKED), 2, "Музыка из браузера")
                auth_text = "Яндекс ID: подключён (сменить)" if self.ym.is_authorized else "Войти в Яндекс ID"
                user32.AppendMenuW(hmenu, MF_STRING, 3, auth_text)
                user32.AppendMenuW(hmenu, MF_STRING, 4, "Копировать название трека")
                user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
                user32.AppendMenuW(hmenu, MF_STRING, 5, "Закрыть виджет")

                owner = dummy or self.hwnd
                if owner:
                    user32.SetForegroundWindow(owner)
                cmd = user32.TrackPopupMenu(
                    hmenu,
                    TPM_RETURNCMD | TPM_NONOTIFY | TPM_LEFTALIGN | TPM_TOPALIGN,
                    pt.x, pt.y, 0, owner, None,
                )
                if owner:
                    user32.PostMessageW(owner, 0, 0, 0)  # WM_NULL per Microsoft docs
            finally:
                user32.DestroyMenu(hmenu)
                if dummy:
                    user32.DestroyWindow(dummy)

            if cmd == 1:
                pinned = self.toggle_on_top()
                self._set_hud("Поверх всех окон" if pinned else "Обычное окно")
            elif cmd == 2:
                allowed = self.toggle_browser()
                self._set_hud("Браузер: Вкл" if allowed else "Только приложение")
            elif cmd == 3:
                res = self.start_oauth_login()
                if res and res.get("message"):
                    self._set_hud(res["message"])
            elif cmd == 4:
                with self._lock:
                    t = self._cached_state.get("title", "")
                    a = self._cached_state.get("artist", "")
                try:
                    import subprocess
                    subprocess.run(["clip"], input=f"{a} — {t}".encode("utf-16le"), check=False, creationflags=0x08000000)
                except Exception:
                    pass
                self._set_hud("Название скопировано")
            elif cmd == 5:
                self.quit_app()
        finally:
            self._menu_open = False

    def toggle_play(self):
        def _act():
            self.media.toggle_play_pause()
            time.sleep(0.15)
            self._wake_event.set()
        threading.Thread(target=_act, daemon=True).start()
        return True

    def next_track(self):
        def _act():
            self.media.next_track()
            time.sleep(0.2)
            self._wake_event.set()
        threading.Thread(target=_act, daemon=True).start()
        return True

    def prev_track(self):
        def _act():
            self.media.prev_track()
            time.sleep(0.2)
            self._wake_event.set()
        threading.Thread(target=_act, daemon=True).start()
        return True

    def seek(self, seconds: int):
        def _act():
            self.media.seek(seconds)
            time.sleep(0.15)
            self._wake_event.set()
        threading.Thread(target=_act, daemon=True).start()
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

    def start_oauth_login(self):
        oauth_url = "https://oauth.yandex.ru/authorize?response_type=token&client_id=23cabbbdc6cd418abb4b39c32c41195d"
        try:
            auth_win = webview.create_window(
                title="Вход в Яндекс ID",
                url=oauth_url,
                width=480,
                height=660,
                on_top=True,
                resizable=True,
            )
        except Exception as exc:
            return {"ok": False, "message": f"Не удалось открыть окно: {exc}"}

        def _watch():
            deadline = time.time() + 180
            while time.time() < deadline:
                try:
                    url = auth_win.get_current_url() or ""
                except Exception:
                    break
                match = re.search(r"access_token=([^&]+)", url)
                if match:
                    token = match.group(1)
                    self.ym.save_token(token)
                    with self._lock:
                        self._cached_state["authorized"] = self.ym.is_authorized
                    self._wake_event.set()
                    try:
                        auth_win.destroy()
                    except Exception:
                        pass
                    return
                time.sleep(0.1)

        threading.Thread(target=_watch, daemon=True).start()
        return {"ok": True, "message": "Войдите в открывшемся окне"}

    def toggle_browser(self):
        self.media.allow_browser = not self.media.allow_browser
        with self._lock:
            self._cached_state["allow_browser"] = self.media.allow_browser
        self._wake_event.set()
        return self.media.allow_browser

    def toggle_on_top(self):
        self.on_top = not self.on_top
        if not self.hwnd:
            self.hwnd = get_window_hwnd(self.window)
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
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    icon_file = os.path.join(base, "app_icon.png")
    if os.path.exists(icon_file):
        try:
            return Image.open(icon_file).convert("RGBA").resize((64, 64), Image.LANCZOS)
        except Exception:
            pass
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((4, 4, 60, 60), fill=(11, 16, 23, 255), outline=(192, 132, 252, 255), width=4)
    draw.polygon([(26, 20), (26, 44), (46, 32)], fill=(244, 114, 182, 255))
    return img


def start_tray(bridge: WidgetBridge) -> None:
    visible = [True]

    def on_toggle_visible(icon, item):
        if not bridge.hwnd:
            bridge.hwnd = get_window_hwnd(bridge.window)
        if bridge.hwnd:
            visible[0] = not visible[0]
            user32.ShowWindow(bridge.hwnd, SW_SHOWNOACTIVATE if visible[0] else SW_HIDE)

    def on_toggle_top(icon, item):
        bridge.toggle_on_top()

    def on_quit(icon, item):
        icon.stop()
        bridge.quit_app()

    menu = pystray.Menu(
        pystray.MenuItem("Показать / Скрыть виджет", on_toggle_visible),
        pystray.MenuItem("Поверх всех окон", on_toggle_top, checked=lambda item: bridge.on_top),
        pystray.MenuItem("Выход", on_quit),
    )
    icon = pystray.Icon("YandexMusicWidget", create_tray_image(), "Яндекс Музыка Виджет", menu)
    icon.run()


def on_window_shown(bridge: WidgetBridge) -> None:
    for _ in range(25):
        hwnd = get_window_hwnd(bridge.window)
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

    window = webview.create_window(
        title="Яндекс Музыка Виджет",
        html=EMBEDDED_HTML,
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


EMBEDDED_HTML = '<!DOCTYPE html>\n<html lang="ru">\n<head>\n  <meta charset="UTF-8" />\n  <meta name="viewport" content="width=device-width, initial-scale=1.0" />\n  <title>Яндекс Музыка Виджет</title>\n  <link rel="preconnect" href="https://fonts.googleapis.com" />\n  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />\n  <link href="https://fonts.googleapis.com/css2?family=Manrope:wght@400;500;600;700&family=Plus+Jakarta+Sans:wght@500;600;700&display=swap" rel="stylesheet" />\n  <style>\n    :root {\n      --accent-1: #c084fc;\n      --accent-2: #f472b6;\n      --accent-3: #fb923c;\n      --card-bg: #0b1017;\n      --text-main: #f8fafc;\n      --text-muted: #94a3b8;\n    }\n\n    * {\n      box-sizing: border-box;\n      user-select: none;\n    }\n\n    html, body {\n      margin: 0;\n      padding: 0;\n      width: 100vw;\n      height: 100vh;\n      overflow: hidden;\n      background: #0b1017;\n      font-family: \'Manrope\', \'Segoe UI\', sans-serif;\n      color: var(--text-main);\n    }\n\n    @keyframes floatGradient {\n      0%   { background-position: 0% 50%; }\n      50%  { background-position: 100% 50%; }\n      100% { background-position: 0% 50%; }\n    }\n\n    .widget-shell {\n      position: relative;\n      width: 100vw;\n      height: 100vh;\n      border-radius: 8px;\n      padding: 2px;\n      background: linear-gradient(125deg, var(--accent-1), var(--accent-2), var(--accent-3), var(--accent-1));\n      background-size: 300% 300%;\n      animation: floatGradient 7s ease infinite;\n      cursor: default;\n    }\n\n    .widget-inner {\n      position: relative;\n      width: 100%;\n      height: 100%;\n      background: var(--card-bg);\n      border-radius: 6px;\n      padding: 6px 18px 14px 18px;\n      overflow: hidden;\n      display: flex;\n      flex-direction: column;\n      gap: 8px;\n    }\n\n    .widget-ambient {\n      position: absolute;\n      inset: -16px;\n      background: linear-gradient(125deg, var(--accent-1), var(--accent-2), var(--accent-3), var(--accent-1));\n      background-size: 300% 300%;\n      opacity: 0.36;\n      pointer-events: none;\n      animation: floatGradient 6.5s ease infinite;\n    }\n\n    .widget-vignette {\n      position: absolute;\n      inset: 0;\n      background: radial-gradient(circle at 80% 15%, rgba(11, 16, 23, 0.18) 0%, rgba(11, 16, 23, 0.72) 85%);\n      pointer-events: none;\n    }\n\n    /* Compact dedicated top drag strip */\n    .drag-bar {\n      position: relative;\n      z-index: 4;\n      width: 100%;\n      height: 12px;\n      display: flex;\n      align-items: center;\n      justify-content: center;\n      cursor: grab;\n      flex-shrink: 0;\n    }\n\n    .drag-bar:active {\n      cursor: grabbing;\n    }\n\n    .drag-pill {\n      width: 38px;\n      height: 3.5px;\n      border-radius: 999px;\n      background: rgba(255, 255, 255, 0.22);\n      transition: background 0.18s ease, width 0.18s ease;\n    }\n\n    .drag-bar:hover .drag-pill {\n      width: 52px;\n      background: rgba(255, 255, 255, 0.45);\n    }\n\n    .top-row {\n      position: relative;\n      display: flex;\n      align-items: center;\n      gap: 14px;\n      z-index: 2;\n      flex-shrink: 0;\n    }\n\n    .cover-wrap {\n      position: relative;\n      width: 58px;\n      height: 58px;\n      flex-shrink: 0;\n      border-radius: 11px;\n      overflow: hidden;\n      cursor: pointer;\n      background: rgba(255, 255, 255, 0.06);\n      border: 1px solid rgba(255, 255, 255, 0.2);\n      box-shadow: 0 6px 16px rgba(0, 0, 0, 0.45);\n      transition: transform 0.18s ease;\n    }\n\n    .cover-wrap:hover {\n      transform: scale(1.04);\n    }\n\n    .cover-wrap img {\n      width: 100%;\n      height: 100%;\n      object-fit: cover;\n      display: block;\n    }\n\n    .cover-overlay {\n      position: absolute;\n      inset: 0;\n      display: flex;\n      align-items: center;\n      justify-content: center;\n      background: rgba(0, 0, 0, 0.48);\n      opacity: 0;\n      transition: opacity 0.18s ease;\n    }\n\n    .cover-wrap:hover .cover-overlay {\n      opacity: 1;\n    }\n\n    .track-meta {\n      flex: 1;\n      min-width: 0;\n    }\n\n    .wave-badge {\n      display: inline-flex;\n      align-items: center;\n      gap: 6px;\n      font-size: 10px;\n      font-weight: 600;\n      letter-spacing: 0.1em;\n      text-transform: uppercase;\n      color: var(--accent-1);\n      margin-bottom: 2px;\n    }\n\n    .wave-dot {\n      width: 6px;\n      height: 6px;\n      border-radius: 50%;\n      background: var(--accent-2);\n      animation: pulseDot 3.8s infinite ease-in-out;\n    }\n\n    .wave-dot.paused {\n      animation: none;\n      opacity: 0.35;\n    }\n\n    @keyframes pulseDot {\n      0%, 100% { opacity: 0.95; }\n      50% { opacity: 0.72; }\n    }\n\n    .track-title {\n      font-family: \'Plus Jakarta Sans\', \'Segoe UI\', sans-serif;\n      font-size: 17px;\n      font-weight: 600;\n      line-height: 1.22;\n      color: #f8fafc;\n      white-space: nowrap;\n      overflow: hidden;\n      text-overflow: ellipsis;\n      letter-spacing: -0.01em;\n      cursor: pointer;\n    }\n\n    .track-artist {\n      font-size: 12.5px;\n      color: var(--text-muted);\n      margin-top: 2px;\n      white-space: nowrap;\n      overflow: hidden;\n      text-overflow: ellipsis;\n    }\n\n    .progress-section {\n      position: relative;\n      z-index: 2;\n      flex-shrink: 0;\n      margin-top: 2px;\n    }\n\n    .progress-track {\n      position: relative;\n      width: 100%;\n      height: 5px;\n      border-radius: 999px;\n      background: rgba(255, 255, 255, 0.14);\n      cursor: pointer;\n      overflow: visible;\n      transition: background 0.2s ease;\n    }\n\n    .progress-track::before {\n      content: "";\n      position: absolute;\n      inset: -7px 0;\n    }\n\n    .progress-track:hover {\n      background: rgba(255, 255, 255, 0.24);\n    }\n\n    .progress-fill {\n      position: relative;\n      height: 100%;\n      width: 0%;\n      border-radius: 999px;\n      background: linear-gradient(90deg, var(--accent-1), var(--accent-2), var(--accent-3), var(--accent-1));\n      background-size: 260% 100%;\n      animation: floatGradient 3.4s linear infinite;\n      transition: width 0.22s linear;\n    }\n\n    .progress-fill::after {\n      content: "";\n      position: absolute;\n      right: -2px;\n      top: 50%;\n      transform: translateY(-50%);\n      width: 9px;\n      height: 9px;\n      border-radius: 50%;\n      background: #ffffff;\n      box-shadow: 0 0 10px 2px var(--accent-2);\n    }\n\n    .time-row {\n      display: flex;\n      justify-content: space-between;\n      font-size: 10.5px;\n      color: rgba(148, 163, 184, 0.85);\n      margin-top: 4px;\n      font-variant-numeric: tabular-nums;\n    }\n\n    .controls-row {\n      position: relative;\n      z-index: 2;\n      display: flex;\n      align-items: center;\n      justify-content: space-between;\n      gap: 8px;\n      margin-top: auto;\n    }\n\n    .btn-group {\n      display: flex;\n      align-items: center;\n      gap: 7px;\n    }\n\n    .icon-btn {\n      width: 36px;\n      height: 36px;\n      border-radius: 999px;\n      border: 1px solid rgba(255, 255, 255, 0.14);\n      background: rgba(255, 255, 255, 0.06);\n      color: #e2e8f0;\n      display: inline-flex;\n      align-items: center;\n      justify-content: center;\n      cursor: pointer;\n      transition: background 0.16s ease, border-color 0.16s ease;\n      padding: 0;\n    }\n\n    .icon-btn:hover {\n      background: rgba(255, 255, 255, 0.16);\n      border-color: rgba(255, 255, 255, 0.32);\n      color: #ffffff;\n    }\n\n    .play-pill-btn {\n      height: 36px;\n      padding: 0 16px;\n      border-radius: 999px;\n      border: 1px solid rgba(255, 255, 255, 0.25);\n      background: linear-gradient(125deg, var(--accent-1), var(--accent-2), var(--accent-3), var(--accent-1));\n      background-size: 260% 260%;\n      animation: floatGradient 5.5s ease infinite;\n      color: #05070b;\n      font-weight: 600;\n      font-size: 12.5px;\n      display: inline-flex;\n      align-items: center;\n      gap: 6px;\n      cursor: pointer;\n    }\n\n    .play-pill-btn:hover {\n      filter: brightness(1.08);\n    }\n\n    .icon-btn.liked {\n      color: #fb7185;\n      border-color: rgba(251, 113, 133, 0.55);\n      background: rgba(251, 113, 133, 0.2);\n    }\n\n    .volume-pill {\n      display: flex;\n      align-items: center;\n      gap: 8px;\n      padding: 6px 12px;\n      border-radius: 999px;\n      background: rgba(255, 255, 255, 0.06);\n      border: 1px solid rgba(255, 255, 255, 0.12);\n      cursor: ew-resize;\n    }\n\n    .volume-bar-bg {\n      width: 56px;\n      height: 4px;\n      border-radius: 999px;\n      background: rgba(255, 255, 255, 0.16);\n      overflow: hidden;\n      cursor: pointer;\n    }\n\n    .volume-bar-fill {\n      height: 100%;\n      width: 100%;\n      border-radius: 999px;\n      background: linear-gradient(90deg, var(--accent-1), var(--accent-2), var(--accent-3), var(--accent-1));\n      background-size: 240% 100%;\n      animation: floatGradient 4.2s linear infinite;\n    }\n\n    .volume-pct {\n      font-size: 11px;\n      font-weight: 600;\n      min-width: 28px;\n      text-align: right;\n      color: #e2e8f0;\n      font-variant-numeric: tabular-nums;\n    }\n\n    .wheel-hud {\n      position: absolute;\n      top: 18px;\n      right: 14px;\n      max-width: 280px;\n      white-space: nowrap;\n      overflow: hidden;\n      text-overflow: ellipsis;\n      padding: 4px 10px;\n      border-radius: 999px;\n      background: rgba(5, 8, 13, 0.94);\n      border: 1px solid var(--accent-1);\n      color: #ffffff;\n      font-size: 11px;\n      font-weight: 600;\n      opacity: 0;\n      pointer-events: none;\n      transition: opacity 0.18s ease;\n      z-index: 15;\n    }\n\n    .wheel-hud.visible {\n      opacity: 1;\n    }\n  </style>\n</head>\n<body>\n  <div class="widget-shell" id="widgetShell">\n    <div class="widget-inner" id="widgetInner">\n      <div class="widget-ambient"></div>\n      <div class="widget-vignette"></div>\n      <div class="wheel-hud" id="wheelHud">Громкость: 100%</div>\n\n      <div class="drag-bar" id="dragBar" title="Потяните, чтобы переместить виджет">\n        <div class="drag-pill"></div>\n      </div>\n\n      <div class="top-row">\n        <div class="cover-wrap" id="coverBtn" title="Пауза / Воспроизведение">\n          <img id="coverImg" alt="Обложка" style="display:none;" />\n          <div class="cover-overlay" id="coverOverlayIcon">\n            <svg width="24" height="24" viewBox="0 0 24 24" fill="white"><polygon points="7 5 19 12 7 19 7 5"/></svg>\n          </div>\n        </div>\n\n        <div class="track-meta">\n          <div class="wave-badge">\n            <span class="wave-dot paused" id="waveDot"></span>\n            <span id="sourceBadgeText">Яндекс Музыка</span>\n          </div>\n          <div class="track-title" id="trackTitle" title="Двойной клик — скопировать">Яндекс Музыка не играет</div>\n          <div class="track-artist" id="trackArtist">Запустите трек в приложении или браузере</div>\n        </div>\n      </div>\n\n      <div class="progress-section">\n        <div class="progress-track" id="progressTrack">\n          <div class="progress-fill" id="progressFill"></div>\n        </div>\n        <div class="time-row">\n          <span id="timeCurrent">0:00</span>\n          <span id="timeTotal">0:00</span>\n        </div>\n      </div>\n\n      <div class="controls-row">\n        <div class="btn-group">\n          <button class="icon-btn" id="prevBtn" title="Предыдущий трек">\n            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polygon points="19 20 9 12 19 4 19 20"/><line x1="5" y1="19" x2="5" y2="5"/></svg>\n          </button>\n\n          <button class="play-pill-btn" id="playBtn">\n            <span id="playBtnIcon"><svg width="13" height="13" viewBox="0 0 24 24" fill="currentColor"><polygon points="6 4 20 12 6 20 6 4"/></svg></span>\n            <span id="playBtnLabel">Играть</span>\n          </button>\n\n          <button class="icon-btn" id="nextBtn" title="Следующий трек">\n            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><polygon points="5 4 15 12 5 20 5 4"/><line x1="19" y1="5" x2="19" y2="19"/></svg>\n          </button>\n        </div>\n\n        <div class="btn-group">\n          <button class="icon-btn" id="likeBtn" title="Нравится">\n            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z"/></svg>\n          </button>\n\n          <div class="volume-pill" id="volumePill" title="Крутите колёсико мыши">\n            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/></svg>\n            <div class="volume-bar-bg" id="volumeBarBg">\n              <div class="volume-bar-fill" id="volumeBarFill"></div>\n            </div>\n            <span class="volume-pct" id="volumePct">100%</span>\n          </div>\n        </div>\n      </div>\n    </div>\n  </div>\n\n  <script>\n    let currentDuration = 0;\n    let currentPosition = 0;\n    let lastSyncMs = Date.now();\n    let currentIsPlaying = false;\n    let optimisticPlayUntil = 0;\n    let currentTrackKey = "";\n    let currentVolume = 100;\n    let lastCoverSrc = "";\n    let hudTimer = null;\n\n    const widgetShell = document.getElementById("widgetShell");\n    const dragBar = document.getElementById("dragBar");\n    const coverBtn = document.getElementById("coverBtn");\n    const coverImg = document.getElementById("coverImg");\n    const coverOverlayIcon = document.getElementById("coverOverlayIcon");\n    const waveDot = document.getElementById("waveDot");\n    const sourceBadgeText = document.getElementById("sourceBadgeText");\n    const trackTitle = document.getElementById("trackTitle");\n    const trackArtist = document.getElementById("trackArtist");\n    const progressTrack = document.getElementById("progressTrack");\n    const progressFill = document.getElementById("progressFill");\n    const timeCurrent = document.getElementById("timeCurrent");\n    const timeTotal = document.getElementById("timeTotal");\n    const prevBtn = document.getElementById("prevBtn");\n    const playBtn = document.getElementById("playBtn");\n    const playBtnIcon = document.getElementById("playBtnIcon");\n    const playBtnLabel = document.getElementById("playBtnLabel");\n    const nextBtn = document.getElementById("nextBtn");\n    const likeBtn = document.getElementById("likeBtn");\n    const volumeBarBg = document.getElementById("volumeBarBg");\n    const volumeBarFill = document.getElementById("volumeBarFill");\n    const volumePct = document.getElementById("volumePct");\n    const wheelHud = document.getElementById("wheelHud");\n\n    function formatTime(sec) {\n      const m = Math.floor(sec / 60);\n      const s = Math.floor(sec % 60);\n      return `${m}:${s < 10 ? "0" : ""}${s}`;\n    }\n\n    function showHud(text) {\n      wheelHud.textContent = text;\n      wheelHud.classList.add("visible");\n      clearTimeout(hudTimer);\n      hudTimer = setTimeout(() => wheelHud.classList.remove("visible"), 1800);\n    }\n\n    function renderPlayState(playing) {\n      if (playing) {\n        waveDot.classList.remove("paused");\n        playBtnLabel.textContent = "Пауза";\n        playBtnIcon.innerHTML = `<svg width="13" height="13" viewBox="0 0 24 24" fill="currentColor"><rect x="6" y="4" width="4" height="16" rx="1"/><rect x="14" y="4" width="4" height="16" rx="1"/></svg>`;\n        coverOverlayIcon.innerHTML = `<svg width="24" height="24" viewBox="0 0 24 24" fill="white"><rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/></svg>`;\n      } else {\n        waveDot.classList.add("paused");\n        playBtnLabel.textContent = "Играть";\n        playBtnIcon.innerHTML = `<svg width="13" height="13" viewBox="0 0 24 24" fill="currentColor"><polygon points="6 4 20 12 6 20 6 4"/></svg>`;\n        coverOverlayIcon.innerHTML = `<svg width="24" height="24" viewBox="0 0 24 24" fill="white"><polygon points="7 5 19 12 7 19 7 5"/></svg>`;\n      }\n    }\n\n    function rgbToHsl(r, g, b) {\n      r /= 255; g /= 255; b /= 255;\n      const max = Math.max(r, g, b), min = Math.min(r, g, b);\n      let h = 0, s = 0, l = (max + min) / 2;\n      if (max !== min) {\n        const d = max - min;\n        s = l > 0.5 ? d / (2 - max - min) : d / (max + min);\n        switch (max) {\n          case r: h = (g - b) / d + (g < b ? 6 : 0); break;\n          case g: h = (b - r) / d + 2; break;\n          case b: h = (r - g) / d + 4; break;\n        }\n        h /= 6;\n      }\n      return [h * 360, s * 100, l * 100];\n    }\n\n    function extractPaletteFromCover(src) {\n      const img = new Image();\n      img.onload = () => {\n        try {\n          const canvas = document.createElement("canvas");\n          canvas.width = 16;\n          canvas.height = 16;\n          const ctx = canvas.getContext("2d");\n          ctx.drawImage(img, 0, 0, 16, 16);\n          const data = ctx.getImageData(0, 0, 16, 16).data;\n          let bestHue = 275;\n          let bestScore = -1;\n          for (let i = 0; i < data.length; i += 8) {\n            const [h, s, l] = rgbToHsl(data[i], data[i + 1], data[i + 2]);\n            if (l > 15 && l < 85) {\n              const score = s * (1 - Math.abs(l - 50) / 50);\n              if (score > bestScore) {\n                bestScore = score;\n                bestHue = h;\n              }\n            }\n          }\n          const root = document.documentElement.style;\n          if (bestScore < 18) {\n            root.setProperty("--accent-1", "#c084fc");\n            root.setProperty("--accent-2", "#f472b6");\n            root.setProperty("--accent-3", "#fb923c");\n          } else {\n            const h1 = Math.round((bestHue - 34 + 360) % 360);\n            const h2 = Math.round(bestHue);\n            const h3 = Math.round((bestHue + 44) % 360);\n            root.setProperty("--accent-1", `hsl(${h1}, 84%, 68%)`);\n            root.setProperty("--accent-2", `hsl(${h2}, 88%, 64%)`);\n            root.setProperty("--accent-3", `hsl(${h3}, 84%, 66%)`);\n          }\n        } catch (_) {}\n      };\n      img.src = src;\n    }\n\n    function applyState(st) {\n      if (!st) return;\n      trackTitle.textContent = st.title || "Яндекс Музыка";\n      trackArtist.textContent = st.artist || "";\n      sourceBadgeText.textContent = st.source || "Яндекс Музыка";\n      currentDuration = st.duration || 0;\n\n      if (Date.now() >= optimisticPlayUntil) {\n        currentIsPlaying = Boolean(st.is_playing);\n        renderPlayState(currentIsPlaying);\n      }\n\n      const trackKey = `${st.artist || ""}::${st.title || ""}`;\n      const incomingPos = Number(st.position) || 0;\n      if (trackKey !== currentTrackKey || !currentIsPlaying || Math.abs(incomingPos - currentPosition) >= 0.8) {\n        currentTrackKey = trackKey;\n        currentPosition = incomingPos;\n        lastSyncMs = Date.now();\n      }\n      const pct = currentDuration > 0 ? Math.min(100, (currentPosition / currentDuration) * 100) : 0;\n      progressFill.style.width = pct + "%";\n      timeCurrent.textContent = formatTime(currentPosition);\n      timeTotal.textContent = formatTime(currentDuration);\n\n      if (st.cover && st.cover !== lastCoverSrc) {\n        lastCoverSrc = st.cover;\n        coverImg.src = st.cover;\n        coverImg.style.display = "block";\n        extractPaletteFromCover(st.cover);\n      } else if (!st.cover) {\n        coverImg.style.display = "none";\n        lastCoverSrc = "";\n      }\n\n      likeBtn.classList.toggle("liked", Boolean(st.liked));\n      likeBtn.innerHTML = st.liked\n        ? `<svg width="15" height="15" viewBox="0 0 24 24" fill="currentColor" stroke="currentColor" stroke-width="2"><path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z"/></svg>`\n        : `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z"/></svg>`;\n\n      currentVolume = typeof st.volume === "number" ? st.volume : currentVolume;\n      volumeBarFill.style.width = currentVolume + "%";\n      volumePct.textContent = currentVolume + "%";\n      if (st.hud_message) {\n        showHud(st.hud_message);\n      }\n    }\n\n    async function pollState() {\n      if (window.pywebview && window.pywebview.api) {\n        try {\n          const st = await window.pywebview.api.get_state();\n          applyState(st);\n        } catch (_) {}\n      }\n    }\n\n    window.addEventListener("pywebviewready", () => {\n      pollState();\n      setInterval(pollState, 600);\n      setInterval(() => {\n        if (currentIsPlaying && currentDuration > 0) {\n          const now = Date.now();\n          const dt = (now - lastSyncMs) / 1000;\n          lastSyncMs = now;\n          currentPosition = Math.min(currentDuration, currentPosition + dt);\n          const pct = Math.min(100, (currentPosition / currentDuration) * 100);\n          progressFill.style.width = pct + "%";\n          timeCurrent.textContent = formatTime(currentPosition);\n        } else {\n          lastSyncMs = Date.now();\n        }\n      }, 250);\n    });\n\n    // Dedicated top drag bar ONLY (120fps thread-safe Win32 drag)\n    dragBar.addEventListener("mousedown", (e) => {\n      if (e.button !== 0) return;\n      e.preventDefault();\n      window.pywebview?.api.start_drag();\n    });\n\n    // Instant 0ms optimistic Play/Pause toggle\n    function handlePlayPause() {\n      currentIsPlaying = !currentIsPlaying;\n      optimisticPlayUntil = Date.now() + 900;\n      lastSyncMs = Date.now();\n      renderPlayState(currentIsPlaying);\n      window.pywebview?.api.toggle_play();\n    }\n\n    playBtn.addEventListener("click", handlePlayPause);\n    coverBtn.addEventListener("click", handlePlayPause);\n    nextBtn.addEventListener("click", () => {\n      window.pywebview?.api.next_track();\n      setTimeout(pollState, 220);\n    });\n    prevBtn.addEventListener("click", () => {\n      window.pywebview?.api.prev_track();\n      setTimeout(pollState, 220);\n    });\n\n    likeBtn.addEventListener("click", async () => {\n      const res = await window.pywebview?.api.toggle_like();\n      if (res) {\n        likeBtn.classList.toggle("liked", Boolean(res.liked));\n        showHud(res.message);\n      }\n    });\n\n    progressTrack.addEventListener("click", (e) => {\n      if (!currentDuration) return;\n      const rect = progressTrack.getBoundingClientRect();\n      const ratio = Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width));\n      currentPosition = Math.floor(ratio * currentDuration);\n      lastSyncMs = Date.now();\n      progressFill.style.width = (ratio * 100) + "%";\n      timeCurrent.textContent = formatTime(currentPosition);\n      window.pywebview?.api.seek(currentPosition);\n    });\n\n    volumeBarBg.addEventListener("click", async (e) => {\n      const rect = volumeBarBg.getBoundingClientRect();\n      const ratio = Math.min(1, Math.max(0, (e.clientX - rect.left) / rect.width));\n      currentVolume = Math.round(ratio * 100);\n      volumeBarFill.style.width = currentVolume + "%";\n      volumePct.textContent = currentVolume + "%";\n      await window.pywebview?.api.set_volume(currentVolume);\n      showHud(`Громкость: ${currentVolume}%`);\n    });\n\n    widgetShell.addEventListener("wheel", async (e) => {\n      e.preventDefault();\n      const delta = e.deltaY < 0 ? 4 : -4;\n      currentVolume = Math.min(100, Math.max(0, currentVolume + delta));\n      volumeBarFill.style.width = currentVolume + "%";\n      volumePct.textContent = currentVolume + "%";\n      await window.pywebview?.api.set_volume(currentVolume);\n      showHud(`Громкость: ${currentVolume}%`);\n    }, { passive: false });\n\n    trackTitle.addEventListener("dblclick", () => {\n      const text = `${trackArtist.textContent} — ${trackTitle.textContent}`;\n      navigator.clipboard?.writeText(text);\n      showHud("Название скопировано");\n    });\n\n    // Native Windows popup menu at exact cursor position (freely extends outside widget bounds!)\n    widgetShell.addEventListener("contextmenu", (e) => {\n      e.preventDefault();\n      window.pywebview?.api.show_context_menu();\n    });\n  </script>\n</body>\n</html>\n'

if __name__ == "__main__":
    main()
