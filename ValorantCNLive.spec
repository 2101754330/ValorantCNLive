# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：在仓库根目录执行 `python -m PyInstaller --noconfirm ValorantCNLive.spec`。"""
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files
from PyInstaller.utils.hooks import collect_submodules
from PyInstaller.utils.hooks import collect_all
from PyInstaller.utils.hooks import copy_metadata

ROOT = Path(SPECPATH).resolve()

datas = [
    (str(ROOT / "bridge_addon.py"), "."),
    (str(ROOT / "shell"), "shell"),          # 无边框圆角窗口宿主 VacShell.exe + WebView2 运行库
]
binaries = []
hiddenimports = ["mitmproxy.tools.main", "mitmproxy.tools.dump"]
datas += collect_data_files("mitmproxy")
datas += copy_metadata("mitmproxy")
hiddenimports += collect_submodules("mitmproxy")
hiddenimports += collect_submodules("aioquic")

_tmp = collect_all("pydivert")
datas += _tmp[0]
binaries += _tmp[1]
hiddenimports += _tmp[2]
_tmp = collect_all("mitmproxy_rs")
datas += _tmp[0]
binaries += _tmp[1]
hiddenimports += _tmp[2]


a = Analysis(
    [str(ROOT / "ValorantCNLive.py")],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="ValorantCNLive",
    icon=str(ROOT / "host" / "app.ico"),
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
