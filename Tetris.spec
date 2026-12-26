# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller: один оконный Tetris.exe для Windows x64.

Стандартный one-file bootloader распаковывает приложение в системный %TEMP%.
На части Windows-конфигураций это заканчивается ошибкой
«Could not create temporary directory!». Поэтому runtime_tmpdir явно указывает
на пользовательский LocalLow, который доступен для записи обычному
пользователю и не зависит от системного TEMP. Временная папка _MEIxxxxxx
создаётся там при запуске и удаляется после выхода из игры.
"""

from pathlib import Path

project_dir = Path(SPECPATH)
assets_dir = project_dir / "assets"

a = Analysis(
    [str(project_dir / "Tetris.py")],
    pathex=[str(project_dir)],
    binaries=[],
    datas=[
        (str(assets_dir / "tetris.ico"), "assets"),
        (str(assets_dir / "tetris.png"), "assets"),
    ],
    hiddenimports=[],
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
    name="Tetris",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=r"%USERPROFILE%\AppData\LocalLow\Tetris\cache",
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(assets_dir / "tetris.ico"),
    version=str(project_dir / "packaging" / "version_info.txt"),
)
