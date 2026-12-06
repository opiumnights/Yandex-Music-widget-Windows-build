# -*- mode: python ; coding: utf-8 -*-

from PyInstaller.utils.hooks import collect_all

datas = [('ui', 'ui'), ('app_icon.png', '.'), ('app_icon.ico', '.')]
binaries = []
hiddenimports = [
    'keyring.backends.Windows',
    'win32timezone',
    'pycaw',
    'comtypes',
    'winsdk',
    'winsdk.windows.media.control',
    'winsdk.windows.storage.streams',
    'pystray._win32',
    'yandex_music',
]

for pkg in ('webview', 'winsdk', 'pycaw'):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='YandexMusicWidget',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    icon='app_icon.ico',
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='YandexMusicWidget',
)
