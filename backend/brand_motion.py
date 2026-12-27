"""∇ 로고의 터미널 움직임(D124 후속) — 웹 `NablaLogo` 와 같은 장면을 글자 격자에 프레임마다 다시 그린다.

장면은 사진에서 잰 그대로다(`backend/brand_art.SCENE` = 웹 `nabla-logo.json`): 반전 글자 칸으로 된 ∇, 기울어진 궤도, 모서리에서
흩어지는 입자, 배경 별, 모서리의 커서 칸. 정지 그림(`backend/brand.logo_lines`)은 생성기가 미리 찍어 둔 판이고, 여기는 같은
장면을 시간 `t` 의 모습으로 찍는다 — 궤도의 점선이 타원을 따라 기어가고(앞쪽 호는 칸 위로 지나 회색 점으로 비친다), 입자는
모서리에서 멀어지며 흐려지고, 별은 반짝이고, 칸 글자 몇 개가 잠깐 바뀌었다 돌아오고, 모서리 칸이 깜빡인다.

시작 소개(`intro` 0 → 1)에서는 칸이 흩어진 순서로 켜지고 궤도가 한 바퀴 그려지며 입자·별이 떠오른다. 모두 `t`·`intro` 의 순수
함수라 같은 값이면 같은 그림이다(테스트가 잰다). 한 프레임은 1ms 안팎이다.

쓰는 법: `scene = LogoScene.fit(cols, rows)` → `scene.frame(t, intro)` 를 `FPS` 로. 움직임을 끄면 `scene.frame(STILL_T)` 한 장.
"""
from __future__ import annotations

import math
import random
from typing import Optional

from backend import brand_art

FPS = 12                    # 터미널에서 부드럽게 보이는 하한 — 궤도가 56초에 한 바퀴라 한 프레임에 0.5도
INTRO_SECONDS = 1.4         # 시작 소개의 길이(아무 키로 건너뛴다 — 부르는 쪽 몫)
STILL_T = 7.3               # 움직임을 끈 자리에 보일 한 장 — 커서가 켜지고 궤도 점이 칸 위를 지나는 순간
ORBIT_PERIOD_S = 56.0       # 웹과 같다
SCENE = brand_art.SCENE

# 사진 가장자리의 빈 여백을 뺀 그림 영역(보기 상자 단위) — 정지 판(`brand_art`)과 같은 자르기다
VIEW = (12.0, 22.0, 330.0, 236.0)
CELL_W = SCENE["cell"]["pitchX"]            # 사진의 글자 칸 = 터미널 글자 칸(5.8 × 11)
CELL_H = SCENE["cell"]["pitchY"]
SCALES = (1.0, 1.25, 1.5, 1.75, 2.0)        # 큰 것부터 — 들어가는 가장 큰 판을 쓴다
CORNER = (255.0, 68.0)                      # 입자가 흩어져 나오는 모서리

# 스타일(rich) — 칸은 반전(흰 바탕 어두운 글자). 색은 D124 팔레트와 같은 회색 계단만 쓴다.
ST_TILE = "bold #0a0a0a on #f2f2f2"
ST_TILE_FAINT = "#0a0a0a on #8c919c"
ST_TILE_DOT = "#5f6675 on #f2f2f2"          # 앞쪽 궤도가 칸 위를 지날 때 — 흰 칸에 비친 회색 점
ST_TILE_NEW = "bold #0a0a0a on #ffffff"     # 소개에서 막 켜진 칸
ST_ORBIT_FRONT = "#eef2f7"
ST_ORBIT_BACK = "#6f7687"
ST_PARTICLE = "#dfe6f0"
ST_PARTICLE_DIM = "#9aa3ba"
ST_STAR = "#5f6675"
ST_STAR_BRIGHT = "#8a91a6"

_RANK = {"": 0, "star": 1, "back": 2, "particle": 3, "tile": 4}


def _orbit_xy(deg: float) -> tuple[float, float]:
    o = SCENE["orbit"]
    th = math.radians(o["theta_deg"])
    t = math.radians(deg)
    X, Y = o["a"] * math.cos(t), o["b"] * math.sin(t)
    return o["cx"] + X * math.cos(th) - Y * math.sin(th), o["cy"] + X * math.sin(th) + Y * math.cos(th)


def _ease(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


class LogoScene:
    """글자 격자 하나에 맞춘 장면. `fit` 으로 만든다."""

    def __init__(self, scale: float) -> None:
        self.scale = scale
        self.cw = CELL_W * scale
        self.ch = CELL_H * scale
        x0, y0, x1, y1 = VIEW
        self.cols = int(math.ceil((x1 - x0) / self.cw))
        self.rows = int(math.ceil((y1 - y0) / self.ch))
        glyphs = SCENE["glyphs"]
        # 칸 — 한 글자 칸에 여러 칸이 떨어지면(작은 판) 가장 진한 것 하나
        tiles: dict[tuple[int, int], tuple[int, float]] = {}
        for i, (x, y, gi, op) in enumerate(SCENE["tiles"]):
            cell = self._cell(x + SCENE["cell"]["w"] / 2, y + SCENE["cell"]["h"] / 2)
            if cell is None:
                continue
            if cell not in tiles or op > tiles[cell][1]:
                tiles[cell] = (gi, op)
        self.tiles = tiles
        self.tile_cells = sorted(tiles)
        self.glyphs = glyphs
        # 소개 순서 — 칸이 켜지는 차례(결정적)
        order = list(self.tile_cells)
        random.Random(20260928).shuffle(order)
        self.tile_rank = {cell: k / max(1, len(order)) for k, cell in enumerate(order)}
        # 궤도 점선의 간격 — 글자 1.5 칸에 한 점쯤(사진의 앞쪽 호는 촘촘하다. 두 칸 간격은 고리가 성겨 보였다)
        o = SCENE["orbit"]
        perimeter_cells = 2 * math.pi * math.sqrt((o["a"] ** 2 + o["b"] ** 2) / 2) / self.cw
        self.ring_step = 360.0 / max(16, perimeter_cells / 1.5)
        self.particles = [d for d in SCENE["dots"] if d[4] == "p"]
        self.stars = [d for d in SCENE["dots"] if d[4] != "p"]

    # ── 크기 ──────────────────────────────────────────────────────────
    @classmethod
    def fit(cls, max_cols: int, max_rows: int) -> Optional["LogoScene"]:
        """들어가는 가장 큰 판. 가장 작은 판(글자 칸 두 개를 하나로)도 안 들어가면 None."""
        for s in SCALES:
            scene = cls(s)
            if scene.cols <= max_cols and scene.rows <= max_rows:
                return scene
        return None

    @property
    def size(self) -> tuple[int, int]:
        return self.cols, self.rows

    def _cell(self, x: float, y: float) -> Optional[tuple[int, int]]:
        c = int((x - VIEW[0]) / self.cw)
        r = int((y - VIEW[1]) / self.ch)
        if 0 <= r < self.rows and 0 <= c < self.cols:
            return r, c
        return None

    # ── 한 프레임 ─────────────────────────────────────────────────────
    def frame(self, t: float, intro: float = 1.0):
        """시간 `t`(초)의 그림 — rich `Text` 줄 `rows` 개, 각 줄은 정확히 `cols` 칸."""
        from rich.text import Text

        intro = min(1.0, max(0.0, intro))
        layer = [[""] * self.cols for _ in range(self.rows)]
        char = [[" "] * self.cols for _ in range(self.rows)]
        style = [[""] * self.cols for _ in range(self.rows)]

        def put(cell, kind: str, ch: str, st: str) -> None:
            if cell is None:
                return
            r, c = cell
            if _RANK[kind] >= _RANK[layer[r][c]]:
                layer[r][c], char[r][c], style[r][c] = kind, ch, st

        fade = _ease((intro - 0.35) / 0.65)          # 입자·별은 소개 후반에 떠오른다
        # 별 — 제자리에서 반짝인다
        for i, (x, y, rad, b, _k) in enumerate(self.stars):
            period = 3.0 + (i % 7) * 0.6
            v = b * (0.55 + 0.45 * math.sin(t / period * 2 * math.pi + i * 1.7)) * fade
            if v > 0.42:
                put(self._cell(x, y), "star", "•" if rad > 1.4 and v > 0.6 else "·", ST_STAR_BRIGHT if v > 0.6 else ST_STAR)
            elif v > 0.2:
                put(self._cell(x, y), "star", ".", ST_STAR)
        # 입자 — 모서리에서 멀어지며 흐려지고, 한 주기가 끝나면 투명한 채로 제자리로
        for i, (x, y, rad, b, _k) in enumerate(self.particles):
            dx, dy = x - CORNER[0], y - CORNER[1]
            n = math.hypot(dx, dy) or 1.0
            period = 5.0 + (i % 7)
            f = (t / period + (i * 0.618034) % 1) % 1
            px, py = x + dx / n * f * 9, y + dy / n * f * 9
            v = b * math.sin(math.pi * f) * fade
            if v > 0.55:
                put(self._cell(px, py), "particle", "•" if rad > 1.2 else "·", ST_PARTICLE)
            elif v > 0.25:
                put(self._cell(px, py), "particle", "·", ST_PARTICLE_DIM)
        # 궤도 — 점선이 타원을 따라 기어간다. 소개에서는 한 바퀴를 그려 나간다.
        turn = (t / ORBIT_PERIOD_S) * 360.0
        sweep = 360.0 * _ease(intro / 0.8)
        front_cells: list[tuple[tuple[int, int], str]] = []
        k = 0
        while k * self.ring_step < 360.0:
            base = k * self.ring_step
            k += 1
            if base > sweep:
                break
            deg = base + turn
            cell = self._cell(*_orbit_xy(deg))
            if math.sin(math.radians(deg)) > 0:
                front_cells.append((cell, "·"))
            else:
                put(cell, "back", "·", ST_ORBIT_BACK)
        for base, rad, _b in SCENE["orbit"]["dots"]:
            if rad <= 1.1 or base > sweep:
                continue
            deg = base + turn
            cell = self._cell(*_orbit_xy(deg))
            if math.sin(math.radians(deg)) > 0:
                front_cells.append((cell, "•"))
            else:
                put(cell, "back", "•", ST_ORBIT_BACK)
        # 칸 — 소개에서 흩어진 차례로 켜진다. 글자 몇 개가 잠깐 바뀌었다 돌아온다(지난 3초의 뽑기).
        glyph = self._flicker(t)
        for cell in self.tile_cells:
            rank = self.tile_rank[cell]
            if rank >= intro * 1.05:                 # 차례(0 ≤ rank < 1)가 오지 않은 칸 — intro 0 이면 하나도 없다
                continue
            gi, op = self.tiles[cell]
            g = glyph.get(cell, self.glyphs[gi])
            just_on = intro < 1.0 and rank > intro * 1.05 - 0.08
            put(cell, "tile", g, ST_TILE_NEW if just_on else (ST_TILE if op >= 0.8 else ST_TILE_FAINT))
        # 앞쪽 궤도 — 칸 위를 지나면 흰 칸에 비친 회색 점, 빈 자리면 밝은 점
        for cell, ch in front_cells:
            if cell is None:
                continue
            r, c = cell
            if layer[r][c] == "tile":
                char[r][c], style[r][c] = ch, ST_TILE_DOT
            elif _RANK[layer[r][c]] <= _RANK["particle"]:
                layer[r][c], char[r][c], style[r][c] = "particle", ch, ST_ORBIT_FRONT

        lines = []
        for r in range(self.rows):
            line = Text(no_wrap=True, overflow="crop")
            run_st, run = None, []
            for c in range(self.cols):
                st = style[r][c]
                if st != run_st and run:
                    line.append("".join(run), style=run_st or None)
                    run = []
                run_st = st
                run.append(char[r][c])
            if run:
                line.append("".join(run), style=run_st or None)
            lines.append(line)
        return lines

    def _flicker(self, t: float) -> dict[tuple[int, int], str]:
        """지난 3초 동안 뽑힌 칸의 글자 — 0.15초마다 세 칸, 뽑힌 칸은 3초 뒤 제 글자로 돌아온다."""
        if not self.tile_cells:
            return {}
        now = int(t / 0.15)
        out: dict[tuple[int, int], str] = {}
        for tick in range(max(0, now - 19), now + 1):
            rng = random.Random(tick * 7919 + 17)
            for _ in range(3):
                cell = self.tile_cells[rng.randrange(len(self.tile_cells))]
                out[cell] = self.glyphs[rng.randrange(len(self.glyphs))]
        return out
