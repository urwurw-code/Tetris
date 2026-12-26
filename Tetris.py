#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Тетрис на Python (tkinter, без сторонних библиотек).

Управление:
    ← / A        влево
    → / D        вправо
    ↓ / S        мягкое падение
    ↑ / W        поворот
    Пробел       мгновенное падение
    P            пауза
    R            новая игра
    T            автоигра
    N            число фигур предпросмотра (0..3)
    H            подсказка лучшего места
    G            тень (куда упадёт фигура) вкл/выкл
    F1           справка (ставит игру на паузу)
    F6           лёгкая подстройка очереди (Cheats on/off)
    F11          полный экран
    Esc          «Антибос»: пауза и скрытие в трей

Раскладка клавиатуры и Caps Lock не важны.
Все настройки, топ-10 рекордов и партия хранятся в ОДНОМ файле:
    %APPDATA%\\Tetris\\tetris_settings.json
Портативный режим: создайте пустой файл tetris_portable.txt рядом с exe —
настройки и сохранения будут лежать в соседней папке data.
"""

import ctypes
import json
import math
import os
import queue
import random
import re
import sys
import threading
import time
import tkinter as tk
from ctypes import wintypes
from tkinter import simpledialog


def _patch_pystray():
    """Не дать pystray потерять значок из-за ошибок в собранном EXE.

    pystray вызывает ChangeWindowMessageFilterEx при создании окна значка.
    В собранном EXE этот вызов может вернуть ACCESS_DENIED, например при
    низком уровне целостности процесса.
    Разрешение WM_TASKBARCREATED нужно только для перезапуска explorer.exe,
    поэтому при отказе достаточно продолжить создание значка без него.
    Дополнительно проверяем результат Shell_NotifyIcon:pystray сам его
    игнорирует, а без успешного NIM_ADD значка в трее не будет.
    """
    if os.name != "nt":
        return
    try:
        from pystray._util import win32 as pystray_win32
    except (ImportError, AttributeError):
        return
    original = getattr(pystray_win32, "ChangeWindowMessageFilterEx", None)
    if original is None:
        return

    def ignore_access_denied(hwnd, message, action, change_filter_struct):
        try:
            return original(hwnd, message, action, change_filter_struct)
        except OSError:
            return 0

    pystray_win32.ChangeWindowMessageFilterEx = ignore_access_denied
    shell_notify_icon = getattr(pystray_win32, "Shell_NotifyIcon", None)
    if shell_notify_icon is not None:
        nim_add = getattr(pystray_win32, "NIM_ADD", 0)

        def checked_shell_notify_icon(code, data):
            result = shell_notify_icon(code, data)
            if code == nim_add and not result:
                raise OSError("Shell_NotifyIcon could not add the tray icon")
            return result

        pystray_win32.Shell_NotifyIcon = checked_shell_notify_icon


try:
    import pystray
    from PIL import Image, ImageDraw
    _patch_pystray()
    HAS_TRAY = True
except ImportError:
    HAS_TRAY = False

TRAY_TITLE = "Тетрис"
SINGLE_INSTANCE_MUTEX = r"Local\Tetris.AntiBoss.Instance.v1"
SINGLE_INSTANCE_EVENT = r"Local\Tetris.AntiBoss.Activate.v1"
_INSTANCE_HANDLES = []

LEVEL_DECAY = 0.925
CHEAT_CHANCE = 1.0
CHEAT_DOT = True
CHEAT_MSG_TIME = 0.5
HINT_PERIOD = 1.6
AUTOSAVE_SEC = 10.0

LINE_BASE = 100
LINE_MULT = [0, 1, 2, 4, 16]

FLASH_DURATION = 0.22
FLASH_COLORS = {1: "#ffffff", 2: "#ffe066", 3: "#ff8c42", 4: "#ff4df0"}
ROW_COLORS_4 = ["#ff453a", "#ff9f0a", "#4cd964", "#00e5ff"]

MAX_RECORDS = 10
MEDAL_COLORS = [
    "#ffd600",  # 1 — золото
    "#c0c0c0",  # 2 — серебро
    "#cd7f32",  # 3 — бронза
    "#8a90b0",  # 4..10 — серо-синие
    "#8a90b0",
    "#7a80a0",
    "#6a7090",
    "#5a6080",
    "#4a5070",
    "#3a4060",
]

PORTABLE_MARKER = "tetris_portable.txt"


def resource_path(*parts):
    """Путь к ресурсу как в исходниках, так и внутри сборки PyInstaller."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, *parts)


def _default_save_dir():
    override = os.environ.get("TETRIS_DATA_DIR")
    if override:
        return override
    if getattr(sys, "frozen", False):
        app_dir = os.path.dirname(os.path.abspath(sys.executable))
    else:
        app_dir = os.path.dirname(os.path.abspath(__file__))
    if os.path.isfile(os.path.join(app_dir, PORTABLE_MARKER)):
        return os.path.join(app_dir, "data")
    return os.path.join(
        os.environ.get("APPDATA")
        or os.environ.get("XDG_CONFIG_HOME")
        or os.path.join(os.path.expanduser("~"), ".config"),
        "Tetris")


def claim_single_instance():
    """Вернуть (True, event) первому экземпляру; False — если игра уже запущена.

    Второй запуск не создаёт новое окно, а сигналит скрытому экземпляру
    показаться. Это резервный способ вернуть игру, даже если значок в трее
    спрятан Windows в переполненной области уведомлений.
    """
    if os.name != "nt":
        return True, None
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [
        ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateEventW.argtypes = [
        ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateEventW.restype = wintypes.HANDLE
    kernel32.OpenEventW.argtypes = [
        wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.OpenEventW.restype = wintypes.HANDLE
    kernel32.SetEvent.argtypes = [wintypes.HANDLE]
    kernel32.SetEvent.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    ctypes.set_last_error(0)
    mutex = kernel32.CreateMutexW(None, False, SINGLE_INSTANCE_MUTEX)
    already_running = ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS
    if not mutex:
        return True, None
    if already_running:
        event = kernel32.OpenEventW(0x0002, False, SINGLE_INSTANCE_EVENT)
        if event:
            kernel32.SetEvent(event)
            kernel32.CloseHandle(event)
        kernel32.CloseHandle(mutex)
        return False, None

    event = kernel32.CreateEventW(None, False, False, SINGLE_INSTANCE_EVENT)
    if not event:
        kernel32.CloseHandle(mutex)
        return True, None
    _INSTANCE_HANDLES.extend((mutex, event))
    return True, event


SAVE_DIR = _default_save_dir()
SETTINGS_FILE = os.path.join(SAVE_DIR, "tetris_settings.json")
OLD_SAVE_FILE = os.path.join(SAVE_DIR, "tetris_save.json")

COLS, ROWS = 10, 20

BASE = {
    "I": [[0, 0, 0, 0], [1, 1, 1, 1], [0, 0, 0, 0], [0, 0, 0, 0]],
    "O": [[1, 1], [1, 1]],
    "T": [[0, 1, 0], [1, 1, 1], [0, 0, 0]],
    "S": [[0, 1, 1], [1, 1, 0], [0, 0, 0]],
    "Z": [[1, 1, 0], [0, 1, 1], [0, 0, 0]],
    "J": [[1, 0, 0], [1, 1, 1], [0, 0, 0]],
    "L": [[0, 0, 1], [1, 1, 1], [0, 0, 0]],
}

COLORS = {
    "I": "#00e5ff", "O": "#ffd600", "T": "#b052ff", "S": "#4cd964",
    "Z": "#ff453a", "J": "#3b82f6", "L": "#ff9f0a",
}


def _rotations(matrix):
    result = []
    m = matrix
    for _ in range(4):
        result.append([(r, c) for r, row in enumerate(m)
                       for c, v in enumerate(row) if v])
        m = [list(row) for row in zip(*m[::-1])]
    return result


SHAPES = {k: _rotations(v) for k, v in BASE.items()}
SPAWN_Y = {"I": -1}


def shade(color, factor):
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return "#%02x%02x%02x" % tuple(min(255, int(v * factor)) for v in (r, g, b))


def valid(board, kind, rot, x, y):
    for r, c in SHAPES[kind][rot]:
        col, row = x + c, y + r
        if col < 0 or col >= COLS or row >= ROWS:
            return False
        if row >= 0 and board[row][col] is not None:
            return False
    return True


def fits(grid, cells, x, y):
    for r, c in cells:
        col, row = x + c, y + r
        if col < 0 or col >= COLS or row >= ROWS:
            return False
        if row >= 0 and grid[row][col]:
            return False
    return True


class Engine:
    def __init__(self):
        self.difficulty = 10
        self.cheat = False
        self.reset()

    def reset(self):
        self.board = [[None] * COLS for _ in range(ROWS)]
        self.bag = []
        self.queue = []
        self.score = 0
        self.lines = 0
        self.level = 1
        self.level_start_lines = 0
        self.over = False
        self.gravity_acc = 0.0
        self.plan = None
        self.hint = None
        self.piece = None
        self.flash = None
        self._refill()
        self.spawn()

    def _refill(self):
        while len(self.queue) < (10 if self.cheat else 6):
            if not self.bag:
                self.bag = list(BASE.keys())
                random.shuffle(self.bag)
            self.queue.append(self.bag.pop())

    def spawn(self):
        kind = self.queue.pop(0)
        self._refill()
        if self.cheat:
            self._cheat_reorder(kind)
        size = len(BASE[kind])
        self.piece = [kind, 0, (COLS - size) // 2, SPAWN_Y.get(kind, 0)]
        self.plan = None
        self.hint = None
        if not valid(self.board, *self.piece):
            self.over = True

    def move(self, dx):
        if self.piece is None or self.flash is not None:
            return False
        k, rot, x, y = self.piece
        if valid(self.board, k, rot, x + dx, y):
            self.piece[2] += dx
            return True
        return False

    def rotate(self):
        if self.piece is None or self.flash is not None:
            return False
        k, rot, x, y = self.piece
        new = (rot + 1) % 4
        for dx in (0, -1, 1, -2, 2):
            if valid(self.board, k, new, x + dx, y):
                self.piece[1] = new
                self.piece[2] = x + dx
                return True
        return False

    def soft_drop(self):
        if self.piece is None or self.flash is not None:
            return False
        k, rot, x, y = self.piece
        if valid(self.board, k, rot, x, y + 1):
            self.piece[3] += 1
            self.score += 1
            self.gravity_acc = 0.0
            return True
        return False

    def step_down(self):
        if self.piece is None or self.flash is not None:
            return
        k, rot, x, y = self.piece
        if valid(self.board, k, rot, x, y + 1):
            self.piece[3] += 1
        else:
            self.lock()

    def hard_drop(self):
        if self.piece is None or self.flash is not None:
            return
        k, rot, x, y = self.piece
        n = 0
        while valid(self.board, k, rot, x, y + n + 1):
            n += 1
        self.piece[3] += n
        self.score += 2 * n
        self.lock()

    def ghost_y(self):
        if self.piece is None:
            return 0
        k, rot, x, y = self.piece
        while valid(self.board, k, rot, x, y + 1):
            y += 1
        return y

    def lock(self):
        if self.piece is None:
            return
        k, rot, x, y = self.piece
        for r, c in SHAPES[k][rot]:
            if y + r < 0:
                self.over = True
                return
            self.board[y + r][x + c] = k
        full = [i for i, row in enumerate(self.board)
                if all(v is not None for v in row)]
        if full:
            self.flash = {"rows": full, "count": len(full), "t": 0.0}
            self.piece = None
        else:
            self.gravity_acc = 0.0
            self.spawn()

    def _recalc_level(self):
        self.level = 1 + max(0, self.lines - self.level_start_lines) // 10

    def _finish_clear(self):
        if self.flash is None:
            return
        rows = self.flash["rows"]
        n = self.flash["count"]
        self.flash = None
        rowset = set(rows)
        self.board = [row for i, row in enumerate(self.board) if i not in rowset]
        while len(self.board) < ROWS:
            self.board.insert(0, [None] * COLS)
        self.score += LINE_BASE * LINE_MULT[n] * self.level
        self.lines += n
        self._recalc_level()
        if all(v is None for row in self.board for v in row):
            self.level = 1
            self.level_start_lines = self.lines
        self.gravity_acc = 0.0
        self.spawn()

    def gravity_interval(self):
        base = max(0.05, 0.8 * (LEVEL_DECAY ** (self.level - 1)))
        return base * (1 + (10 - self.difficulty) * 0.5)

    def update(self, dt):
        if self.flash is not None:
            self.flash["t"] += dt
            if self.flash["t"] >= FLASH_DURATION:
                self._finish_clear()
            return
        self.gravity_acc += dt
        interval = self.gravity_interval()
        while (self.gravity_acc >= interval
               and not self.over
               and self.flash is None):
            self.gravity_acc -= interval
            self.step_down()

    @staticmethod
    def _settle(grid, cells, x, y):
        g = [row[:] for row in grid]
        for r, c in cells:
            g[y + r][x + c] = True
        cleared = 0
        rows = []
        for row in g:
            if all(row):
                cleared += 1
            else:
                rows.append(row)
        return [[False] * COLS for _ in range(cleared)] + rows, cleared

    @staticmethod
    def _score(g, cleared):
        heights = [0] * COLS
        holes = 0
        for c in range(COLS):
            seen = False
            for r in range(ROWS):
                if g[r][c]:
                    if not seen:
                        heights[c] = ROWS - r
                        seen = True
                elif seen:
                    holes += 1
        bump = sum(abs(heights[i] - heights[i + 1]) for i in range(COLS - 1))
        return (-0.510066 * sum(heights) + 0.760666 * cleared
                - 0.35663 * holes - 0.184483 * bump)

    @staticmethod
    def _evaluate(grid, cells, x, y):
        g, cleared = Engine._settle(grid, cells, x, y)
        return Engine._score(g, cleared)

    @staticmethod
    def _best_for(grid, kind):
        best, seen = None, set()
        for rot in range(4):
            cells = SHAPES[kind][rot]
            mr = min(r for r, _ in cells)
            mc = min(c for _, c in cells)
            key = tuple(sorted((r - mr, c - mc) for r, c in cells))
            if key in seen:
                continue
            seen.add(key)
            for x in range(-3, COLS):
                if not fits(grid, cells, x, -2):
                    continue
                y = -2
                while fits(grid, cells, x, y + 1):
                    y += 1
                if any(y + r < 0 for r, _ in cells):
                    continue
                g, cleared = Engine._settle(grid, cells, x, y)
                sc = Engine._score(g, cleared)
                if best is None or sc > best[0]:
                    best = (sc, g)
        return best

    def _cheat_reorder(self, current):
        if len(self.queue) < 10 or random.random() > CHEAT_CHANCE:
            return
        grid = [[v is not None for v in row] for row in self.board]
        res = self._best_for(grid, current)
        if res is None:
            return
        grid = res[1]
        max_pos = min(6, len(self.queue))
        for pos in range(max_pos):
            best_i, best_s, best_r, tried = None, None, None, set()
            for i in range(pos, len(self.queue)):
                kind = self.queue[i]
                if kind in tried:
                    continue
                tried.add(kind)
                r = self._best_for(grid, kind)
                if r is not None and (best_s is None or r[0] > best_s):
                    best_i, best_s, best_r = i, r[0], r
            if best_i is None:
                break
            if best_i != pos:
                q = self.queue
                q[pos], q[best_i] = q[best_i], q[pos]
            grid = best_r[1]

    def best_move(self):
        if self.piece is None or self.flash is not None:
            return None
        kind = self.piece[0]
        grid = [[v is not None for v in row] for row in self.board]
        best, best_score = None, -1e18
        seen = set()
        for rot in range(4):
            cells = SHAPES[kind][rot]
            mr = min(r for r, _ in cells)
            mc = min(c for _, c in cells)
            key = tuple(sorted((r - mr, c - mc) for r, c in cells))
            if key in seen:
                continue
            seen.add(key)
            for x in range(-3, COLS):
                y = -2
                if not valid(self.board, kind, rot, x, y):
                    continue
                while valid(self.board, kind, rot, x, y + 1):
                    y += 1
                if any(y + r < 0 for r, _ in cells):
                    continue
                s = self._evaluate(grid, cells, x, y)
                if s > best_score:
                    best_score, best = s, (rot, x)
        return best

    def to_dict(self):
        return {"board": self.board, "bag": self.bag, "queue": self.queue,
                "score": self.score, "lines": self.lines, "level": self.level,
                "level_start_lines": self.level_start_lines,
                "gravity_acc": self.gravity_acc, "piece": self.piece}

    def load_dict(self, d):
        board = d["board"]
        if (len(board) != ROWS or any(len(r) != COLS for r in board)
                or any(v is not None and v not in BASE for r in board for v in r)):
            raise ValueError("bad board")
        bag, q = list(d["bag"]), list(d["queue"])
        if any(k not in BASE for k in bag + q):
            raise ValueError("bad pieces")
        kind, rot, x, y = d["piece"]
        if kind not in BASE or rot not in (0, 1, 2, 3):
            raise ValueError("bad piece")
        piece = [kind, int(rot), int(x), int(y)]
        if not valid(board, *piece):
            raise ValueError("piece does not fit")
        score, lines = int(d["score"]), int(d["lines"])
        level, acc = int(d["level"]), float(d["gravity_acc"])
        lsl = int(d.get("level_start_lines", 0))
        if min(score, lines, level, lsl) < 0 or level < 1:
            raise ValueError("bad numbers")
        self.board, self.bag, self.queue = board, bag, q
        self.piece, self.score, self.lines = piece, score, lines
        self.level, self.gravity_acc = level, acc
        self.level_start_lines = lsl
        self.over = False
        self.plan = None
        self.hint = None
        self.flash = None
        self._refill()

    def get_hint(self):
        if self.over or self.piece is None or self.flash is not None:
            return None
        if self.hint is None:
            mv = self.best_move()
            if mv is None:
                self.hint = False
            else:
                rot, x = mv
                kind = self.piece[0]
                y = -2
                while valid(self.board, kind, rot, x, y + 1):
                    y += 1
                self.hint = (kind, rot, x, y)
        return self.hint or None

    def ai_step(self):
        if self.flash is not None or self.piece is None or self.over:
            return
        if self.plan is None:
            self.plan = self.best_move()
            if self.plan is None:
                self.hard_drop()
                return
        rot_t, x_t = self.plan
        _, rot, x, _ = self.piece
        if rot != rot_t:
            if not self.rotate():
                self.hard_drop()
        elif x < x_t:
            if not self.move(1):
                self.hard_drop()
        elif x > x_t:
            if not self.move(-1):
                self.hard_drop()
        else:
            self.hard_drop()


HELP_TEXT = """ТЕТРИС — СПРАВКА (F1)

===============================================
УПРАВЛЕНИЕ
===============================================
  Left / A          влево
  Right / D         вправо
  Down / S          мягкое падение (+1 очко за клетку)
  Up / W            поворот фигуры
  Пробел            мгновенное падение (+2 очка за клетку)
  P                 пауза / продолжить
  R                 новая игра
  T                 автоигра
  N                 число фигур предпросмотра (0..3)
  H                 подсказка лучшего места
  G                 тень (куда упадёт фигура) вкл/выкл
  F1                эта справка (ставит игру на паузу)
  F6                скрытый режим лёгкой подстройки очереди
  F11               полноэкранный режим
  Esc               «Антибос» (пауза + скрыть в трей)

Раскладка клавиатуры (EN/RU) и Caps Lock не важны.

После «Антибоса» значок в трее называется «Тетрис»;
он может быть скрыт под стрелкой ^. Повторный запуск Tetris.exe
вернёт игру на экран.

===============================================
ПРАВИЛА ИГРЫ
===============================================
Заполняйте горизонтальные ряды фигурами без пропусков.
Заполненный ряд исчезает, всё что выше — сдвигается вниз.
Игра заканчивается, когда новая фигура не помещается на поле.

===============================================
ПОДСЧЁТ ОЧКОВ
===============================================
За сокращение рядов (× уровень):
  1 ряд   = 100 x 1  = 100
  2 ряда  = 100 x 2  = 200
  3 ряда  = 100 x 4  = 400
  4 ряда  = 100 x 16 = 1600

Дополнительно:
  Мягкое падение (Down/S):    +1 очко за клетку
  Жёсткое падение (Пробел):   +2 очка за клетку

===============================================
УРОВНИ И СЛОЖНОСТЬ
===============================================
Каждые 10 сокращённых линий повышают уровень на 1.
Сложность (0..10) задаётся в меню «Настройки → Сложность».

===============================================
БОНУС ЗА ПОЛНУЮ ОЧИСТКУ ПОЛЯ
===============================================
Если после сокращения на поле не осталось ни одного кубика,
скорость падения возвращается к уровню 1.

===============================================
СВЕТОВЫЕ ЭФФЕКТЫ
===============================================
При сокращении рядов поле коротко вспыхивает:
  1 ряд  — белая,  2 ряда — жёлтая,
  3 ряда — оранжевая,  4 ряда — радужная.

===============================================
ТЕНЬ ФИГУРЫ (G)
===============================================
Опция показывает контуром, куда упадёт текущая фигура.
Включается/отключается клавишей G или в меню «Настройки».

===============================================
ТОП-10 РЕКОРДОВ
===============================================
Слева отображается таблица десяти лучших результатов.
При побитии результата, попадающего в топ-10, игра
попросит ввести имя (до 24 символов).
В автоигре результат записывается как «Компьютер»
(одна запись обновляется, без дубликатов).
Позиции подсвечены: 1 — золото, 2 — серебро, 3 — бронза.

===============================================
СОХРАНЕНИЕ
===============================================
ВСЁ (настройки, топ-10, партия) хранится в ОДНОМ файле:
  %APPDATA%\\Tetris\\tetris_settings.json
"""


RESOLUTIONS = [
    ("640x480", 640, 480),
    ("800x600", 800, 600),
    ("1024x768", 1024, 768),
    ("1280x720 (HD)", 1280, 720),
    ("1600x900", 1600, 900),
    ("1920x1080 (Full HD)", 1920, 1080),
    ("2048x1080 (2K DCI)", 2048, 1080),
    ("2560x1440 (2K QHD)", 2560, 1440),
]

AI_SPEEDS = [("Медленно", 0.20), ("Средне", 0.07), ("Быстро", 0.025),
             ("Максимально", 0.004)]

KEYMAP = {
    "left": "left", "a": "left", "ф": "left",
    "right": "right", "d": "right", "в": "right",
    "down": "down", "s": "down", "ы": "down",
    "up": "rotate", "w": "rotate", "ц": "rotate",
    "space": "drop",
}
ONESHOT = {"rotate", "drop", "pause", "restart", "auto", "preview",
           "hint", "ghost"}
META = {"p": "pause", "з": "pause", "r": "restart", "к": "restart",
        "t": "auto", "е": "auto", "n": "preview", "т": "preview",
        "h": "hint", "р": "hint", "g": "ghost", "п": "ghost"}

BG = "#10121a"
BOARD_BG = "#161926"
GRID = "#222639"
TEXT = "#e8eaf6"
DIM = "#8a90b0"


class App:
    def __init__(self, root, activation_event=None):
        self.root = root
        self.engine = Engine()
        self.paused = False
        self.fullscreen = False
        self.held = set()
        self.rel_jobs = {}
        self.over_time = 0.0
        self.ai_acc = 0.0
        self.tray = None
        self.tray_q = queue.Queue()
        self.activation_event = activation_event
        self.help_win = None
        self.record_checked = False
        self.high_scores = []      # [{"name": str, "score": int}, ...]
        self.cheat_msg = None
        self.cheat_msg_t = 0.0
        self._save_job = None

        root.title("Тетрис")
        self._set_window_icon(root)
        root.configure(bg=BG)
        root.minsize(480, 360)

        self.preview_var = tk.IntVar(value=3)
        self.auto_var = tk.BooleanVar(value=False)
        self.hint_var = tk.BooleanVar(value=True)
        self.ghost_var = tk.BooleanVar(value=True)
        self.diff_var = tk.IntVar(value=10)
        self.res_var = tk.StringVar(value=RESOLUTIONS[1][0])
        self.speed_var = tk.DoubleVar(value=AI_SPEEDS[1][1])
        self.save_acc = 0.0
        self.window = None
        self._geo_job = None

        self._load_data()

        self._build_menu()
        self.canvas = tk.Canvas(root, bg=BG, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.set_resolution()
        self._apply_window()

        self.engine.difficulty = self.diff_var.get()
        self.diff_var.trace_add(
            "write", lambda *a: setattr(self.engine, "difficulty",
                                        self.diff_var.get()))

        for var in (self.res_var, self.preview_var, self.hint_var,
                    self.ghost_var, self.auto_var, self.speed_var,
                    self.diff_var):
            var.trace_add("write", lambda *a: self.save_settings())
        root.bind("<Configure>", self._on_configure)

        root.bind("<KeyPress>", self.on_press)
        root.bind("<KeyRelease>", self.on_release)
        root.bind_all("<Escape>", lambda e: self.boss_hide())
        root.protocol("WM_DELETE_WINDOW", self.quit)
        root.focus_set()

        if self.activation_event:
            threading.Thread(
                target=self._watch_activation,
                daemon=True,
                name="tetris-activation",
            ).start()
        self.last = time.perf_counter()
        self.tick()

    # ---------- сохранение / загрузка (ОДИН файл) ----------
    @staticmethod
    def _read_json(path):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else None
        except (OSError, ValueError):
            return None

    @staticmethod
    def _write_json(path, data):
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, path)
        except OSError:
            pass

    def _load_data(self):
        data = self._read_json(SETTINGS_FILE)
        old_save = self._read_json(OLD_SAVE_FILE)
        if isinstance(data, dict) and "game" in data:
            self._restore_settings(data)
            self._restore_game(data.get("game"))
        else:
            settings = data if isinstance(data, dict) else None
            if settings is None:
                settings = (old_save or {}).get("settings")
            self._restore_settings(settings)
            self._restore_game((old_save or {}).get("game"))

    def _restore_settings(self, st):
        if not isinstance(st, dict):
            return
        if st.get("resolution") in [n for n, _, _ in RESOLUTIONS]:
            self.res_var.set(st["resolution"])
        if st.get("preview") in (0, 1, 2, 3):
            self.preview_var.set(st["preview"])
        if st.get("ai_speed") in [v for _, v in AI_SPEEDS]:
            self.speed_var.set(st["ai_speed"])
        d = st.get("difficulty")
        if isinstance(d, int) and not isinstance(d, bool) and 0 <= d <= 10:
            self.diff_var.set(d)
        if isinstance(st.get("hint"), bool):
            self.hint_var.set(st["hint"])
        if isinstance(st.get("ghost"), bool):
            self.ghost_var.set(st["ghost"])
        if isinstance(st.get("auto"), bool):
            self.auto_var.set(st["auto"])
        w = st.get("window")
        if (isinstance(w, list) and len(w) == 4
                and all(isinstance(v, int) for v in w)):
            self.window = tuple(w)
        # --- топ-10 (новый формат) ---
        hs_list = st.get("high_scores")
        if isinstance(hs_list, list):
            cleaned = []
            for item in hs_list:
                if not isinstance(item, dict):
                    continue
                sc = item.get("score")
                nm = item.get("name", "")
                if (isinstance(sc, int) and not isinstance(sc, bool)
                        and sc >= 0 and isinstance(nm, str)):
                    cleaned.append({"name": nm[:24], "score": sc})
            cleaned.sort(key=lambda x: x["score"], reverse=True)
            self.high_scores = cleaned[:MAX_RECORDS]
        else:
            # миграция со старого одиночного рекорда
            hs = st.get("high_score")
            if isinstance(hs, int) and not isinstance(hs, bool) and hs >= 0:
                hn = st.get("high_name")
                name = hn[:24] if isinstance(hn, str) else ""
                self.high_scores = [{"name": name, "score": hs}]

    def _restore_game(self, game):
        if isinstance(game, dict):
            try:
                self.engine.load_dict(game)
                self.paused = True
            except (KeyError, TypeError, ValueError):
                self.engine.reset()

    def _build_state(self):
        eng = self.engine
        game = None if (eng.over or eng.piece is None) else eng.to_dict()
        return {
            "version": 3,
            "resolution": self.res_var.get(),
            "preview": self.preview_var.get(),
            "hint": self.hint_var.get(),
            "ghost": self.ghost_var.get(),
            "difficulty": self.diff_var.get(),
            "auto": self.auto_var.get(),
            "ai_speed": self.speed_var.get(),
            "window": list(self.window) if self.window else None,
            "high_scores": self.high_scores,
            "game": game,
        }

    def _write_all(self):
        self._write_json(SETTINGS_FILE, self._build_state())
        try:
            if os.path.exists(OLD_SAVE_FILE):
                os.remove(OLD_SAVE_FILE)
        except OSError:
            pass

    def save_settings(self):
        if self._save_job:
            try:
                self.root.after_cancel(self._save_job)
            except Exception:
                pass
        self._save_job = self.root.after(120, self._do_save)

    def _do_save(self):
        self._save_job = None
        self._write_all()

    def save_state(self):
        if self.engine.flash is not None:
            self.engine._finish_clear()
        self._write_all()

    # ---------- окно ----------
    @staticmethod
    def _set_window_icon(root):
        icon_path = resource_path("assets", "tetris.ico")
        if not os.path.exists(icon_path):
            return
        try:
            root.iconbitmap(default=icon_path)
        except (OSError, tk.TclError):
            pass

    def _apply_window(self):
        if not self.window:
            return
        w, h, x, y = self.window
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w, h = min(max(w, 480), sw), min(max(h, 360), sh)
        if 0 <= x <= sw - 100 and 0 <= y <= sh - 100:
            self.root.geometry(f"{w}x{h}+{x}+{y}")
        else:
            self.root.geometry(f"{w}x{h}")

    def _on_configure(self, e):
        if e.widget is not self.root:
            return
        if self._geo_job:
            self.root.after_cancel(self._geo_job)
        self._geo_job = self.root.after(600, self._remember_geometry)

    def _remember_geometry(self):
        self._geo_job = None
        if self.fullscreen or self.root.state() != "normal":
            return
        m = re.match(r"^(\d+)x(\d+)([+-])(-?\d+)([+-])(-?\d+)$",
                     self.root.geometry())
        if not m:
            return
        w, h = int(m.group(1)), int(m.group(2))
        x = int(m.group(4)) if m.group(3) == "+" else -int(m.group(4))
        y = int(m.group(6)) if m.group(5) == "+" else -int(m.group(6))
        if (w, h, x, y) != self.window:
            self.window = (w, h, x, y)
            self.save_settings()

    # ---------- меню ----------
    def _build_menu(self):
        bar = tk.Menu(self.root)

        game = tk.Menu(bar, tearoff=0)
        game.add_command(label="Новая игра (R)", command=self.restart)
        game.add_command(label="Пауза (P)", command=self.toggle_pause)
        game.add_command(label="Антибос (Esc)", command=self.boss_hide)
        game.add_separator()
        game.add_command(label="Справка (F1)", command=self.show_help)
        game.add_separator()
        game.add_command(label="Выход", command=self.quit)
        bar.add_cascade(label="Игра", menu=game)

        st = tk.Menu(bar, tearoff=0)
        res = tk.Menu(st, tearoff=0)
        for name, _, _ in RESOLUTIONS:
            res.add_radiobutton(label=name, variable=self.res_var, value=name,
                                command=self.set_resolution)
        st.add_cascade(label="Разрешение", menu=res)

        prev = tk.Menu(st, tearoff=0)
        for n in range(4):
            label = "Выкл" if n == 0 else f"{n} фигур" + ("а" if n == 1 else "ы")
            prev.add_radiobutton(label=label, variable=self.preview_var, value=n,
                                 command=self.root.focus_set)
        st.add_cascade(label="Предпросмотр фигур (N)", menu=prev)

        dif = tk.Menu(st, tearoff=0)
        for n in range(10, -1, -1):
            label = (f"{n} — нормальная" if n == 10
                     else f"{n} — очень медленно" if n == 0 else str(n))
            dif.add_radiobutton(label=label, variable=self.diff_var, value=n,
                                command=self.root.focus_set)
        st.add_cascade(label="Сложность (скорость падения)", menu=dif)

        st.add_checkbutton(label="Подсказка лучшего хода (H)",
                           variable=self.hint_var, command=self.root.focus_set)
        st.add_checkbutton(label="Тень фигуры (G)", variable=self.ghost_var,
                           command=self.root.focus_set)
        st.add_checkbutton(label="Автоигра (T)", variable=self.auto_var,
                           command=self.on_auto_changed)
        spd = tk.Menu(st, tearoff=0)
        for name, val in AI_SPEEDS:
            spd.add_radiobutton(label=name, variable=self.speed_var, value=val,
                                command=self.root.focus_set)
        st.add_cascade(label="Скорость автоигры", menu=spd)
        st.add_separator()
        st.add_command(label="Полный экран (F11)",
                       command=self.toggle_fullscreen)
        bar.add_cascade(label="Настройки", menu=st)

        self.root.config(menu=bar)

    def set_resolution(self):
        if self.fullscreen:
            self.toggle_fullscreen()
        for name, w, h in RESOLUTIONS:
            if name == self.res_var.get():
                self.root.geometry(f"{w}x{h}")
                break
        self.root.focus_set()

    def toggle_fullscreen(self, force=None):
        self.fullscreen = (not self.fullscreen) if force is None else force
        self.root.attributes("-fullscreen", self.fullscreen)
        self.root.focus_set()

    def on_auto_changed(self):
        self.engine.plan = None
        self.ai_acc = 0.0
        self.over_time = 0.0
        self.root.focus_set()

    def toggle_pause(self):
        if not self.engine.over:
            self.paused = not self.paused

    # ---------- справка F1 (кэшируется) ----------
    def show_help(self):
        if self.help_win is None or not self.help_win.winfo_exists():
            self._create_help_window()
        else:
            self.help_win.deiconify()
        self.help_win.lift()
        self.help_win.focus_set()

    def _create_help_window(self):
        win = tk.Toplevel(self.root)
        win.title("Тетрис — справка")
        win.geometry("680x760")
        win.configure(bg=BG)
        win.transient(self.root)

        frame = tk.Frame(win, bg=BG)
        frame.pack(fill="both", expand=True, padx=8, pady=8)

        txt = tk.Text(frame, bg=BOARD_BG, fg=TEXT, wrap="word",
                      padx=14, pady=14, relief="flat", highlightthickness=0,
                      font=("Consolas", 10))
        sb = tk.Scrollbar(frame, command=txt.yview)
        txt.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        txt.pack(side="left", fill="both", expand=True)
        txt.insert("1.0", HELP_TEXT)
        txt.configure(state="disabled")

        def _close(_e=None):
            win.withdraw()
            self.root.focus_set()
            return "break"

        btn = tk.Button(win, text="Закрыть (Esc / F1)", command=_close,
                        bg="#2b3048", fg=TEXT, relief="flat",
                        activebackground="#3a4060", activeforeground=TEXT,
                        font=("Arial", 10, "bold"), padx=16, pady=6)
        btn.pack(pady=(0, 10))

        win.bind("<Escape>", _close)
        win.bind("<F1>", _close)
        win.protocol("WM_DELETE_WINDOW", _close)
        win.focus_set()
        self.help_win = win

    # ---------- «Антибос»: пауза и скрытие в трей ----------
    def boss_hide(self):
        if self.root.state() in ("withdrawn", "iconic"):
            return
        if self.help_win is not None and self.help_win.winfo_exists():
            self.help_win.withdraw()
        if not self.engine.over:
            self.paused = True
        if self.fullscreen:
            self.toggle_fullscreen(False)
            self.root.update_idletasks()
        self.held.clear()
        self.save_state()

        if HAS_TRAY and self.tray is None:
            try:
                icon_path = resource_path("assets", "tetris.png")
                if os.path.exists(icon_path):
                    with Image.open(icon_path) as source:
                        img = source.convert("RGBA").copy()
                else:
                    img = Image.new("RGB", (64, 64), "#3a3f4b")
                    ImageDraw.Draw(img).rectangle((14, 14, 50, 50),
                                                  outline="#9aa0b0", width=4)
                menu = pystray.Menu(
                    pystray.MenuItem("Показать игру",
                                     lambda i, it: self.tray_q.put("show"),
                                     default=True),
                    pystray.MenuItem("Выход",
                                     lambda i, it: self.tray_q.put("quit")))
                self.tray = pystray.Icon("tetris", img, TRAY_TITLE, menu)
                self.tray.run_detached()
                deadline = time.monotonic() + 1.5
                while time.monotonic() < deadline and not self.tray.visible:
                    time.sleep(0.02)
                if not self.tray.visible:
                    raise RuntimeError("Tray icon was not created")
                self.root.withdraw()
                return
            except Exception:
                import traceback
                traceback.print_exc()
                if self.tray is not None:
                    setup_queue = getattr(self.tray, "_Icon__queue", None)
                    if setup_queue is not None:
                        setup_queue.put(True)
                    try:
                        self.tray.stop()
                    except Exception:
                        pass
                self.tray = None
        self.root.iconify()

    def _watch_activation(self):
        if os.name != "nt" or not self.activation_event:
            return
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.WaitForSingleObject.argtypes = [
            wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        while True:
            result = kernel32.WaitForSingleObject(
                self.activation_event, 0xFFFFFFFF)
            if result != 0:
                return
            self.tray_q.put("show")

    def boss_show(self):
        if self.tray is not None:
            self.tray.stop()
            self.tray = None
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self.last = time.perf_counter()

    def quit(self):
        if self._geo_job:
            self._remember_geometry()
        if self._save_job:
            try:
                self.root.after_cancel(self._save_job)
            except Exception:
                pass
            self._save_job = None
        self.save_state()
        if self.tray is not None:
            self.tray.stop()
            self.tray = None
        self.root.destroy()

    def restart(self):
        self.engine.reset()
        self.paused = False
        self.over_time = 0.0
        self.ai_acc = 0.0
        self.record_checked = False

    # ---------- топ-10 ----------
    def _qualifies(self, score):
        if score <= 0:
            return False
        if len(self.high_scores) < MAX_RECORDS:
            return True
        return score > self.high_scores[-1]["score"]

    def _add_record(self, name, score):
        if name == "Компьютер":
            for rec in self.high_scores:
                if rec["name"] == "Компьютер":
                    if score > rec["score"]:
                        rec["score"] = score
                    break
            else:
                self.high_scores.append({"name": name, "score": score})
        else:
            self.high_scores.append({"name": name, "score": score})
        self.high_scores.sort(key=lambda x: x["score"], reverse=True)
        self.high_scores = self.high_scores[:MAX_RECORDS]
        self.save_state()

    def _check_record(self, auto_mode):
        eng = self.engine
        if not self._qualifies(eng.score):
            return
        if auto_mode:
            self._add_record("Компьютер", eng.score)
            return
        # подсказка: текущий худший результат в топ-10
        if len(self.high_scores) >= MAX_RECORDS:
            hint = (f"\nПорог топ-10: {self.high_scores[-1]['score']}")
        elif self.high_scores:
            hint = "\nВы вошли в топ-10!"
        else:
            hint = ""
        try:
            name = simpledialog.askstring(
                "Топ-10!",
                f"Ваш счёт: {eng.score}{hint}"
                + "\n\nВведите ваше имя:",
                initialvalue="",
                parent=self.root)
        except Exception:
            name = None
        if name and name.strip():
            self._add_record(name.strip()[:24], eng.score)

    @staticmethod
    def _key_name(e):
        ch = e.char
        if ch and len(ch) == 1 and ch != " ":
            return ch.lower()
        return e.keysym.lower()

    def on_press(self, e):
        k = self._key_name(e)
        repeat = k in self.held
        job = self.rel_jobs.pop(k, None)
        if job:
            self.root.after_cancel(job)
        self.held.add(k)

        if k == "f11":
            if not repeat:
                self.toggle_fullscreen()
            return
        if k == "escape":
            return
        if k == "f1":
            if not repeat:
                if not self.engine.over:
                    self.paused = True
                self.show_help()
            return
        if k == "f6":
            if not repeat:
                self.engine.cheat = not self.engine.cheat
                self.cheat_msg = ("Cheats on" if self.engine.cheat
                                  else "Cheats off")
                self.cheat_msg_t = CHEAT_MSG_TIME
            return

        action = KEYMAP.get(k) or META.get(k)
        if action is None or (repeat and action in ONESHOT):
            return

        if action == "pause":
            self.toggle_pause()
        elif action == "restart":
            self.restart()
        elif action == "auto":
            self.auto_var.set(not self.auto_var.get())
            self.on_auto_changed()
        elif action == "preview":
            self.preview_var.set((self.preview_var.get() + 1) % 4)
        elif action == "hint":
            self.hint_var.set(not self.hint_var.get())
        elif action == "ghost":
            self.ghost_var.set(not self.ghost_var.get())
        else:
            eng = self.engine
            if self.paused or eng.over or self.auto_var.get():
                return
            if action == "left":
                eng.move(-1)
            elif action == "right":
                eng.move(1)
            elif action == "down":
                eng.soft_drop()
            elif action == "rotate":
                eng.rotate()
            elif action == "drop":
                eng.hard_drop()

    def on_release(self, e):
        k = self._key_name(e)
        self.rel_jobs[k] = self.root.after(30, self._release, k)

    def _release(self, k):
        self.held.discard(k)
        self.rel_jobs.pop(k, None)

    # ---------- главный цикл ----------
    def tick(self):
        try:
            while True:
                cmd = self.tray_q.get_nowait()
                if cmd == "show":
                    self.boss_show()
                elif cmd == "quit":
                    self.quit()
                    return
        except queue.Empty:
            pass

        now = time.perf_counter()
        dt = min(now - self.last, 0.1)
        self.last = now
        eng = self.engine
        auto = self.auto_var.get()

        if not self.paused and not eng.over:
            if auto:
                delay = self.speed_var.get()
                self.ai_acc += dt
                guard = 0
                while self.ai_acc >= delay and not eng.over and guard < 200:
                    self.ai_acc -= delay
                    eng.ai_step()
                    guard += 1
            eng.update(dt)
        elif eng.over and auto:
            self.over_time += dt
            if self.over_time > 2.0:
                self.restart()

        if self.cheat_msg_t > 0:
            self.cheat_msg_t -= dt
            if self.cheat_msg_t <= 0:
                self.cheat_msg = None

        self.save_acc += dt
        if self.save_acc >= AUTOSAVE_SEC:
            self.save_acc = 0.0
            self.save_state()

        self.draw()

        if eng.over and not self.record_checked:
            self.record_checked = True
            self._check_record(auto)

        self.root.after(16, self.tick)

    # ---------- отрисовка ----------
    def block(self, x, y, s, color):
        c = self.canvas
        c.create_rectangle(x, y, x + s, y + s, fill=shade(color, 0.55),
                           outline="")
        pad = max(1, s * 0.07)
        c.create_rectangle(x + pad, y + pad, x + s - pad, y + s - pad,
                           fill=color, outline="")
        hl = max(2, s * 0.14)
        c.create_rectangle(x + pad, y + pad, x + s - pad, y + pad + hl * 0.6,
                           fill=shade(color, 1.35), outline="")

    def font(self, size, bold=True):
        return ("Arial", -max(8, int(size)), "bold" if bold else "normal")

    def _draw_flash(self, ox, oy, cell, bw):
        eng = self.engine
        n = eng.flash["count"]
        t = min(1.0, eng.flash["t"] / FLASH_DURATION)
        pulse = abs(math.sin(t * math.pi * 1.5))
        c = self.canvas
        for idx, r in enumerate(eng.flash["rows"]):
            if n >= 4:
                color = ROW_COLORS_4[idx % 4]
            else:
                color = FLASH_COLORS[n]
            y0 = oy + r * cell
            for col in range(COLS):
                x0 = ox + col * cell
                c.create_rectangle(x0, y0, x0 + cell, y0 + cell,
                                   fill=shade(color, 0.10 + 0.45 * pulse),
                                   outline="")
            y_mid = y0 + cell / 2
            beam = max(1, int(cell * (0.03 + 0.12 * pulse)))
            c.create_rectangle(ox, y_mid - beam, ox + bw, y_mid + beam,
                               fill=shade(color, 0.40 + 0.20 * pulse),
                               outline="")

    def draw(self):
        c = self.canvas
        c.delete("all")
        W, H = c.winfo_width(), c.winfo_height()
        if W < 100 or H < 100:
            return
        eng = self.engine
        if CHEAT_DOT and eng.cheat:
            c.create_oval(W - 9, H - 9, W - 5, H - 5, fill="#2b3048",
                          outline="")

        cell = max(8, int(min(H * 0.94 / ROWS, W * 0.96 / (COLS + 13.2))))
        bw, bh = COLS * cell, ROWS * cell
        gap = cell * 0.8
        pw = cell * 6.8
        lw = cell * 5.0
        total_w = lw + bw + gap + pw
        start_x = (W - total_w) / 2
        lx = start_x
        ox = start_x + lw
        oy = (H - bh) / 2
        px = ox + bw + gap

        c.create_rectangle(ox - 3, oy - 3, ox + bw + 3, oy + bh + 3,
                           fill=BOARD_BG, outline="#3a3f60", width=3)
        for i in range(1, COLS):
            c.create_line(ox + i * cell, oy, ox + i * cell, oy + bh, fill=GRID)
        for j in range(1, ROWS):
            c.create_line(ox, oy + j * cell, ox + bw, oy + j * cell, fill=GRID)

        for r in range(ROWS):
            for col in range(COLS):
                v = eng.board[r][col]
                if v:
                    self.block(ox + col * cell, oy + r * cell, cell, COLORS[v])

        if eng.flash is not None:
            self._draw_flash(ox, oy, cell, bw)

        if not eng.over and eng.piece is not None and eng.flash is None:
            k, rot, x, y = eng.piece
            hint = eng.get_hint() if self.hint_var.get() else None
            if hint:
                hk, hrot, hx, hy_ = hint
                ph = (time.perf_counter() % HINT_PERIOD) / HINT_PERIOD
                if ph < 0.35:
                    stip, edge = "gray25", shade(COLORS[hk], 0.9)
                elif ph < 0.50 or ph >= 0.85:
                    stip, edge = "gray12", ""
                else:
                    stip, edge = None, ""
                if stip:
                    for r, cc in SHAPES[hk][hrot]:
                        if hy_ + r >= 0:
                            x0 = ox + (hx + cc) * cell
                            y0 = oy + (hy_ + r) * cell
                            c.create_rectangle(x0 + 1, y0 + 1, x0 + cell - 1,
                                               y0 + cell - 1,
                                               fill=shade(COLORS[hk], 0.85),
                                               stipple=stip, outline=edge,
                                               width=1)
            if self.ghost_var.get():
                gy = eng.ghost_y()
                if gy != y:
                    for r, cc in SHAPES[k][rot]:
                        if gy + r >= 0:
                            gx0 = ox + (x + cc) * cell
                            gy0 = oy + (gy + r) * cell
                            c.create_rectangle(gx0 + 2, gy0 + 2,
                                               gx0 + cell - 2,
                                               gy0 + cell - 2,
                                               outline=COLORS[k],
                                               width=max(1, cell // 14))
            for r, cc in SHAPES[k][rot]:
                if y + r >= 0:
                    self.block(ox + (x + cc) * cell, oy + (y + r) * cell,
                               cell, COLORS[k])

        # --- ЛЕВАЯ ПАНЕЛЬ: топ-10 ---
        c.create_text(lx, oy, text="ТОП-10", anchor="nw", fill="#ffd600",
                      font=self.font(cell * 0.55))
        yy = oy + cell * 0.85
        for i in range(MAX_RECORDS):
            col = MEDAL_COLORS[i]
            if i < len(self.high_scores):
                rec = self.high_scores[i]
                name = rec["name"] or "—"
                if len(name) > 12:
                    name = name[:11] + "…"
                c.create_text(lx, yy, text=f"{i + 1}.",
                              anchor="nw", fill=col,
                              font=self.font(cell * 0.42, bold=False))
                c.create_text(lx + cell * 0.55, yy, text=name,
                              anchor="nw", fill=TEXT,
                              font=self.font(cell * 0.4, bold=False))
                c.create_text(lx + cell * 0.55, yy + cell * 0.5,
                              text=str(rec["score"]),
                              anchor="nw", fill=col,
                              font=self.font(cell * 0.5))
            else:
                c.create_text(lx, yy, text=f"{i + 1}. —",
                              anchor="nw", fill=DIM,
                              font=self.font(cell * 0.4, bold=False))
            yy += cell * 1.15

        # --- ПРАВАЯ ПАНЕЛЬ ---
        yy = oy
        c.create_text(px, yy, text="ТЕТРИС", anchor="nw", fill=TEXT,
                      font=self.font(cell * 1.1))
        yy += cell * 1.7
        for label, value in (("СЧЁТ", eng.score), ("УРОВЕНЬ", eng.level),
                             ("ЛИНИИ", eng.lines)):
            c.create_text(px, yy, text=label, anchor="nw", fill=DIM,
                          font=self.font(cell * 0.42))
            c.create_text(px, yy + cell * 0.42, text=str(value), anchor="nw",
                          fill=TEXT, font=self.font(cell * 0.78))
            yy += cell * 1.45

        n = self.preview_var.get()
        if n > 0:
            c.create_text(px, yy, text="ДАЛЕЕ", anchor="nw", fill=DIM,
                          font=self.font(cell * 0.42))
            yy += cell * 0.65
            mini = cell * 0.55
            box_h = cell * 2.4
            for i in range(n):
                kind = eng.queue[i]
                c.create_rectangle(px, yy, px + pw, yy + box_h, fill=BOARD_BG,
                                   outline="#3a3f60")
                cells = SHAPES[kind][0]
                rs = [r for r, _ in cells]
                cs = [cc for _, cc in cells]
                w = (max(cs) - min(cs) + 1) * mini
                h = (max(rs) - min(rs) + 1) * mini
                sx = px + (pw - w) / 2
                sy = yy + (box_h - h) / 2
                for r, cc in cells:
                    self.block(sx + (cc - min(cs)) * mini,
                               sy + (r - min(rs)) * mini, mini, COLORS[kind])
                yy += box_h + cell * 0.25
            yy += cell * 0.2

        auto = self.auto_var.get()
        c.create_text(px, yy, anchor="nw",
                      text="АВТОИГРА: " + ("ВКЛ" if auto else "выкл"),
                      fill="#4cd964" if auto else DIM,
                      font=self.font(cell * 0.45))

        help_lines = ["←→ / A D — движение",
                      "↓ / S — вниз   ↑ / W — поворот",
                      "Пробел — бросок",
                      "P — пауза   R — заново",
                      "T — автоигра   N — предпросмотр",
                      "H — подсказка   G — тень",
                      "F1 — справка   F11 — экран"]
        fs = cell * 0.36
        hy = oy + bh - len(help_lines) * fs * 1.5
        for line in help_lines:
            c.create_text(px, hy, text=line, anchor="nw", fill=DIM,
                          font=self.font(fs, bold=False))
            hy += fs * 1.5

        if self.paused or eng.over:
            c.create_rectangle(ox, oy, ox + bw, oy + bh, fill="black",
                               stipple="gray50", outline="")
            cx, cy = ox + bw / 2, oy + bh / 2
            if eng.over:
                c.create_text(cx, cy - cell, text="ИГРА ОКОНЧЕНА",
                              fill="#ff453a", font=self.font(cell * 0.95))
                sub = "Автоперезапуск..." if auto else "R — новая игра"
                c.create_text(cx, cy + cell * 0.4,
                              text=f"Счёт: {eng.score}",
                              fill=TEXT, font=self.font(cell * 0.7))
                c.create_text(cx, cy + cell * 1.4, text=sub, fill=DIM,
                              font=self.font(cell * 0.5))
            else:
                c.create_text(cx, cy, text="ПАУЗА", fill=TEXT,
                              font=self.font(cell * 1.2))
                c.create_text(cx, cy + cell * 1.1, text="P — продолжить",
                              fill=DIM, font=self.font(cell * 0.5))

        if self.cheat_msg and self.cheat_msg_t > 0:
            on = self.cheat_msg.endswith("on")
            fg = "#4cd964" if on else "#ff453a"
            bg = "#1a3a1a" if on else "#3a1a1a"
            box_w, box_h = cell * 7, cell * 1.8
            bx = W / 2 - box_w / 2
            by = oy + bh * 0.15
            c.create_rectangle(bx, by, bx + box_w, by + box_h,
                               fill=bg, outline=fg, width=2)
            c.create_text(W / 2, by + box_h / 2, text=self.cheat_msg,
                          fill=fg, font=self.font(cell * 1.0))


def main():
    is_primary, activation_event = claim_single_instance()
    if not is_primary:
        return
    root = tk.Tk()
    App(root, activation_event=activation_event)
    root.mainloop()


if __name__ == "__main__":
    main()
