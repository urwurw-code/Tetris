#!/usr/bin/env python3
"""Дымовой тест собранного EXE в изолированной папке данных (Windows).

Запуск:
    python tools/smoke_test_exe.py
    python tools/smoke_test_exe.py --screenshot assets/screenshot.png
"""

import argparse
import ctypes
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from ctypes import wintypes

ROOT = Path(__file__).resolve().parents[1]
WINDOW_TITLE = "Тетрис"
WM_CLOSE = 0x0010


def find_window(title: str, timeout: float = 25.0) -> int | None:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def find_once() -> int | None:
        result: list[int] = []

        def callback(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buffer, length + 1)
            if buffer.value == title:
                result.append(hwnd)
                return False
            return True

        callback_ref = callback_type(callback)
        user32.EnumWindows(callback_ref, 0)
        return result[0] if result else None

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        hwnd = find_once()
        if hwnd:
            return hwnd
        time.sleep(0.2)
    return None


def close_window(hwnd: int) -> None:
    ctypes.WinDLL("user32", use_last_error=True).PostMessageW(hwnd, WM_CLOSE, 0, 0)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=ROOT / "dist" / "Tetris.exe")
    parser.add_argument("--screenshot", type=Path)
    parser.add_argument("--timeout", type=float, default=25.0)
    args = parser.parse_args()

    if sys.platform != "win32":
        print("Smoke test requires Windows.")
        return 2

    exe = args.exe.resolve()
    if not exe.is_file():
        print(f"Executable not found: {exe}")
        return 1

    test_tmp_root = ROOT / ".pytest_tmp"
    test_tmp_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="smoke-", dir=test_tmp_root) as data_dir:
        # Use an isolated folder inside the workspace so the smoke test does not
        # depend on the state of the system TEMP directory.
        runtime_temp = Path(data_dir) / "runtime-temp"
        runtime_temp.mkdir()
        env = os.environ.copy()
        env["TETRIS_DATA_DIR"] = data_dir
        env["TEMP"] = str(runtime_temp)
        env["TMP"] = str(runtime_temp)
        process = subprocess.Popen([str(exe)], env=env)
        hwnd = None
        try:
            hwnd = find_window(WINDOW_TITLE, args.timeout)
            if hwnd is None:
                raise RuntimeError("Tetris window did not appear")
            if process.poll() is not None:
                raise RuntimeError(f"Tetris exited early with code {process.returncode}")

            # Даём первому тику таймера отрисовать окно, затем снимаем его.
            time.sleep(1.5)
            if args.screenshot:
                from PIL import ImageGrab

                output = args.screenshot.resolve()
                output.parent.mkdir(parents=True, exist_ok=True)
                image = ImageGrab.grab(window=hwnd)
                image.save(output)
                print(f"Screenshot: {output} ({image.width}x{image.height})")

            close_window(hwnd)
            try:
                code = process.wait(timeout=15)
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError("Tetris did not exit after WM_CLOSE") from exc
            if code != 0:
                raise RuntimeError(f"Tetris exited with code {code}")

            settings_path = Path(data_dir) / "tetris_settings.json"
            if not settings_path.is_file():
                raise RuntimeError("Settings file was not written on exit")
            state = json.loads(settings_path.read_text(encoding="utf-8"))
            game = state.get("game")
            board = game.get("board") if isinstance(game, dict) else None
            if state.get("version") != 3 or not isinstance(board, list):
                raise RuntimeError("Unexpected settings structure")
            if len(board) != 20 or any(len(row) != 10 for row in board):
                raise RuntimeError("Saved board has unexpected dimensions")

            print(f"EXE: {exe}")
            print(f"Window: 0x{hwnd:X}; exit code: {code}")
            print("Settings saved and valid: tetris_settings.json")
            return 0
        finally:
            if hwnd is not None:
                # Если тест упал до штатного закрытия, всё равно закрываем окно.
                close_window(hwnd)
            if process.poll() is None:
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    subprocess.run(
                        ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                        check=False,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )


if __name__ == "__main__":
    raise SystemExit(main())
