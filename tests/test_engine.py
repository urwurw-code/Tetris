"""Тесты игровой логики, не требующие графического интерфейса."""

from copy import deepcopy
from pathlib import Path

import pytest

import Tetris

ROOT = Path(__file__).resolve().parents[1]


def empty_board():
    return [[None] * Tetris.COLS for _ in range(Tetris.ROWS)]


def test_first_seven_pieces_form_a_bag():
    engine = Tetris.Engine()

    first_bag = [engine.piece[0], *engine.queue[:6]]

    assert sorted(first_bag) == sorted(Tetris.BASE)


def test_soft_drop_moves_piece_one_row_and_scores():
    engine = Tetris.Engine()
    engine.board = empty_board()
    engine.piece = ["O", 0, 4, 0]
    engine.score = 0
    engine.gravity_acc = 0.75

    assert engine.soft_drop() is True

    assert engine.piece[3] == 1
    assert engine.score == 1
    assert engine.gravity_acc == 0.0


def test_hard_drop_scores_each_cell_and_locks_piece():
    engine = Tetris.Engine()
    engine.board = empty_board()
    engine.piece = ["O", 0, 4, 0]
    engine.score = 0

    engine.hard_drop()

    assert engine.score == 36  # 18 клеток * 2 очка
    assert engine.board[Tetris.ROWS - 1][4:6] == ["O", "O"]
    assert engine.board[Tetris.ROWS - 2][4:6] == ["O", "O"]
    assert engine.piece is not None
    assert engine.piece[0] in Tetris.BASE


def test_completed_line_flashes_then_clears_and_scores():
    engine = Tetris.Engine()
    engine.board = empty_board()
    engine.board[Tetris.ROWS - 1][:8] = ["T"] * 8
    engine.piece = ["O", 0, 8, 0]
    engine.score = 0

    engine.hard_drop()

    assert engine.flash["rows"] == [Tetris.ROWS - 1]
    assert engine.flash["count"] == 1
    assert engine.piece is None
    assert engine.lines == 0

    engine.update(Tetris.FLASH_DURATION + 0.01)

    assert engine.flash is None
    assert engine.lines == 1
    assert engine.level == 1
    assert engine.score == 36 + 100
    assert engine.board[Tetris.ROWS - 1][8:10] == ["O", "O"]
    assert engine.board[0] == [None] * Tetris.COLS
    assert engine.piece is not None


def test_four_line_clear_uses_tetris_bonus():
    engine = Tetris.Engine()
    engine.board = empty_board()
    for row in range(Tetris.ROWS - 4, Tetris.ROWS):
        engine.board[row][:9] = ["J"] * 9
    engine.piece = ["I", 1, 7, -1]
    engine.score = 0

    engine.hard_drop()
    assert engine.flash["count"] == 4

    engine.update(Tetris.FLASH_DURATION + 0.01)

    assert engine.lines == 4
    assert engine.score == 34 + 1600  # 17 клеток * 2 + 100 * 16
    assert all(cell is None for row in engine.board for cell in row)


def test_game_state_round_trip():
    engine = Tetris.Engine()
    engine.hard_drop()
    engine.hard_drop()
    saved = deepcopy(engine.to_dict())

    restored = Tetris.Engine()
    restored.load_dict(saved)

    assert restored.to_dict() == saved


def test_corrupted_board_is_rejected():
    bad_state = Tetris.Engine().to_dict()
    bad_state["board"] = bad_state["board"][:-1]

    with pytest.raises(ValueError, match="bad board"):
        Tetris.Engine().load_dict(bad_state)


def test_portable_mode_uses_data_folder_next_to_executable(tmp_path, monkeypatch):
    game_dir = tmp_path / "Tetris"
    game_dir.mkdir()
    (game_dir / Tetris.PORTABLE_MARKER).write_text("", encoding="utf-8")
    monkeypatch.delenv("TETRIS_DATA_DIR", raising=False)
    monkeypatch.setattr(Tetris.sys, "frozen", True, raising=False)
    monkeypatch.setattr(Tetris.sys, "executable", str(game_dir / "Tetris.exe"))

    assert Tetris._default_save_dir() == str(game_dir / "data")


def test_data_directory_override(tmp_path, monkeypatch):
    custom_dir = tmp_path / "custom-save"
    monkeypatch.setenv("TETRIS_DATA_DIR", str(custom_dir))

    assert Tetris._default_save_dir() == str(custom_dir)


def test_window_icon_asset_is_packaged_in_source_tree():
    icon = ROOT / "assets" / "tetris.ico"

    assert icon.is_file()
    assert icon.read_bytes()[:4] == b"\x00\x00\x01\x00"  # ICO header


def test_antiboss_pauses_saves_and_minimizes(monkeypatch):
    class DummyRoot:
        iconic = False

        def state(self):
            return "normal"

        def iconify(self):
            self.iconic = True

    app = Tetris.App.__new__(Tetris.App)
    app.root = DummyRoot()
    app.engine = Tetris.Engine()
    app.paused = False
    app.fullscreen = False
    app.held = {"escape"}
    app.help_win = None
    app.tray = None
    saved = []
    app.save_state = lambda: saved.append(True)
    monkeypatch.setattr(Tetris, "HAS_TRAY", False)

    app.boss_hide()

    assert app.paused is True
    assert app.root.iconic is True
    assert saved == [True]
    assert app.held == set()


def test_antiboss_is_bound_to_escape_and_game_menu():
    source = (ROOT / "Tetris.py").read_text(encoding="utf-8")

    assert 'root.bind_all("<Escape>", lambda e: self.boss_hide())' in source
    assert 'label="Антибос (Esc)", command=self.boss_hide' in source


def test_antiboss_tray_icon_has_no_notifications():
    source = (ROOT / "Tetris.py").read_text(encoding="utf-8")

    assert Tetris.TRAY_TITLE == "Тетрис"
    assert not hasattr(Tetris.App, "_notify_antiboss")
    assert "tray.notify(" not in source
    assert "Антибос включён" not in source
    assert "Тетрис — Антибос" not in source
    assert 'pystray.MenuItem("Показать игру"' in source


def test_build_prevents_low_integrity_tray_failure():
    build = (ROOT / "build.ps1").read_text(encoding="utf-8")
    source = (ROOT / "Tetris.py").read_text(encoding="utf-8")

    assert "/setintegritylevel High" in build
    assert "ChangeWindowMessageFilterEx = ignore_access_denied" in source
    assert 'raise OSError("Shell_NotifyIcon could not add the tray icon")' in source


def test_pyinstaller_spec_builds_single_exe_with_safe_runtime_dir():
    spec = (ROOT / "Tetris.spec").read_text(encoding="utf-8")

    # Do not rely on system TEMP: the one-file bootloader can fail there with
    # "Could not create temporary directory!". Use the per-user LocalLow cache.
    assert "COLLECT(" not in spec
    assert "exclude_binaries=True" not in spec
    assert (
        r'runtime_tmpdir=r"%USERPROFILE%\AppData\LocalLow\Tetris\cache"' in spec
    )
