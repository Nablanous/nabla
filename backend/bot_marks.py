"""비서 앱의 기본 캐릭터(D873) - 그림 파일이 없는 봇이 제 모양과 색의 이름만 대면 여기서 그린다.

Grok Bot 은 봇마다 모양 하나와 색 하나를 고르게 하고, 앱이 그 자리에서 그린다. 그래서 봇에게는 보낼 파일이 없다. 이름은 앱이 쓰는 영어 낱말 그대로이고, 우리 화면에는 색을 채운 몸과 눈
두 개로 선다. 모르는 모양이나 색은 비슷한 것으로 그리지 않는다 - 틀린 얼굴보다 그림을 달라고 하는 편이 낫다.

그림은 저장하지 않고 이름(`mark:<모양>:<색>`)만 적는다. SVG 는 이 표에서만 나오고, 바깥에서 온 SVG 는 여전히 받지 않는다(`bot_identity.TYPES`).
"""
from __future__ import annotations

import base64
import math
import re
from functools import lru_cache
from typing import Any, Callable, Iterable, Optional

COLORS: dict[str, str] = {
    "black": "#000000", "brown": "#936439", "red": "#FF263C", "orange": "#FF6700", "yellow": "#FF9800", "green": "#00C972",
    "cyan": "#00BCA6", "blue": "#1084FE", "violet": "#9159FE", "magenta": "#FF309B", "gray": "#777777",
}
REF_PATTERN = r"mark:([a-z]{1,16}):([a-z]{1,16})"
_TILT = -15                          # 몸이 기운 각도. 눈은 기울지 않는다


# ── 도형 - 한가운데가 (0, 0) 이고 반지름이 42 쯤인 자리에 그린다 ─────────────────────────────
def _path(points: Iterable[tuple[float, float]]) -> str:
    return "<path d=\"M" + "L".join(f"{x:.1f} {y:.1f}" for x, y in points) + "Z\"/>"


def _round(size: Callable[[float], tuple[float, float]]) -> str:
    """각도 → 자리를 이은 매끈한 닫힌 선."""
    return _path(size(math.tau * step / 72) for step in range(72))


def _oval(width: float, height: float, power: float) -> str:
    """네모와 동그라미 사이의 몸 - `power` 가 2 면 타원, 크면 네모, 작으면 마름모에 가깝다."""
    def at(angle: float) -> tuple[float, float]:
        x, y = math.cos(angle), math.sin(angle)
        return width * math.copysign(abs(x) ** (2 / power), x), height * math.copysign(abs(y) ** (2 / power), y)

    return _round(at)


def _corners(points: list[tuple[float, float]], soft: float) -> str:
    """모서리를 `soft` 만큼 둥글린 다각형."""
    out = []
    for index, (x, y) in enumerate(points):
        ends = []
        for other_x, other_y in (points[index - 1], points[(index + 1) % len(points)]):
            length = math.hypot(other_x - x, other_y - y)
            part = min(soft, length / 2) / length
            ends.append(f"{x + (other_x - x) * part:.1f} {y + (other_y - y) * part:.1f}")
        out.append(f"{'L' if out else 'M'}{ends[0]}Q{x:.1f} {y:.1f} {ends[1]}")
    return f"<path d=\"{''.join(out)}Z\"/>"


def _ring(count: int, radius: float, *, start: float = -90) -> list[tuple[float, float]]:
    return [(radius * math.cos(math.radians(start + 360 * n / count)), radius * math.sin(math.radians(start + 360 * n / count))) for n in range(count)]


def _discs(*rows: tuple[float, float, float]) -> str:
    return "".join(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.1f}"/>' for x, y, r in rows)


def _box(width: float, height: float, rx: float, ry: Optional[float] = None) -> str:
    return f'<rect x="{-width / 2}" y="{-height / 2}" width="{width}" height="{height}" rx="{rx}" ry="{rx if ry is None else ry}"/>'


_BODIES: dict[str, str] = {
    "blob": _discs((0, 0, 42)),
    "pebble": _round(lambda a: ((40 + 2.6 * math.cos(2 * a + 0.5) + 1.4 * math.cos(3 * a)) * math.cos(a), (38 + 2.4 * math.cos(2 * a - 0.9)) * math.sin(a))),
    "bean": _round(lambda a: (32 * math.cos(a) + 11 * math.cos(math.pi * math.sin(a) / 2.2) - 8, 42 * math.sin(a))),
    "egg": _round(lambda a: (36 * math.cos(a) * (1 + 0.17 * math.sin(a)), 42 * math.sin(a))),
    "squircle": _oval(40, 40, 4.2),
    "tablet": _box(88, 60, 30),
    "capsule": _box(54, 84, 27),
    "cylinder": _box(70, 82, 35, 13),
    "hex": _corners(_ring(6, 44), 9),
    "gem": _oval(42, 42, 1.5),
    "crystal": _corners([(0, -43), (29, -20), (29, 20), (0, 43), (-29, 20), (-29, -20)], 10),
    "wedge": _corners([(0, -60), (54, 36), (-54, 36)], 38),
    "shield": '<path d="M-36 -30Q-36 -39 -27 -39H27Q36 -39 36 -30V2C36 22 18 34 0 42C-18 34 -36 22 -36 2Z"/>',
    "dome": '<path d="M-43 16C-43 -13 -24 -32 0 -32S43 -13 43 16V20Q43 30 33 30H-33Q-43 30 -43 20Z"/>',
    "arch": '<path d="M-29 -13A29 29 0 0 1 29 -13V34Q29 42 21 42H-21Q-29 42 -29 34Z"/>',
    "cloud": _discs((-23, 9, 20.5), (23, 9, 20), (0, 12.5, 23), (-9, -11, 23), (14, -9.5, 20)),
    "teardrop": '<path d="M-9 -37Q0 -47 9 -37L29 -16.5A37 37 0 1 1 -29 -16.5Z"/>',
    "leaf": _oval(33, 42, 1.5),
    "square": _box(76, 76, 11),
    "sparkle": '<ellipse rx="43" ry="20.5"/><ellipse rx="20.5" ry="43"/>',
    "clover": _discs((-15, -15, 22.5), (15, -15, 22.5), (-15, 15, 22.5), (15, 15, 22.5)),
    "flower": _discs((0, 0, 18), *((x, y, 15.5) for x, y in _ring(6, 25.5))),
    "heart": '<path d="M-6 37C-20 26 -42 10 -42 -11C-42 -25 -32 -34 -21 -34C-12 -34 -4 -30 0 -23C4 -30 12 -34 21 -34C32 -34 42 -25 42 -11C42 10 20 26 6 37Q0 41 -6 37Z"/>',
    "house": _corners([(0, -43), (38, -12), (38, 38), (-38, 38), (-38, -12)], 12),
    "star": _corners([point for tip, dent in zip(_ring(6, 50), _ring(6, 27, start=-60)) for point in (tip, dent)], 14),
}
SHAPES: tuple[str, ...] = tuple(_BODIES)

# 눈 둘 - (왼눈 x, y, 오른눈 x, y, 길이, 왼눈 너비, 오른눈 너비, 기운 각도)
_EYES = (0.0, -6.0, 19.5, -11.0, 20.0, 8.6, 7.4, -26)
_OWN_EYES: dict[str, tuple[float, ...]] = {
    "blob": (4, -13.5, 23.5, -22.5, 22.5, 10, 6.4, -35),
    "hex": (-3, 1, 19, -5.5, 22.5, 9, 9, -25),
    "wedge": (1, -9, 17, -14, 18, 8.8, 5.6, -48),
    "teardrop": (6, -7, 22, -12, 20, 8.8, 7, -26),
    "tablet": (1, -8.5, 22.5, -14.5, 20, 8.8, 7.8, -25),
    "sparkle": (-1.5, -4.5, 13.5, -8.5, 17.5, 6.9, 6.7, -25),
    "star": (-2, -3, 13.5, -7.5, 17, 7, 6.6, -25),
    "leaf": (-1, -5, 14, -10, 18.5, 7.8, 6.4, -26),
    "capsule": (-1, -14, 15, -19.5, 19, 8, 6.4, -28),
    "arch": (0, -13, 16, -18.5, 19, 8, 6.4, -28),
    "crystal": (-1, -7, 15.5, -12, 19, 8, 7, -26),
}


def reference(shape: Any, color: Any) -> Optional[str]:
    """모양과 색의 이름 → 적어 둘 이름. 둘 가운데 하나라도 아는 것이 아니면 None 이다."""
    return f"mark:{shape}:{color}" if isinstance(shape, str) and isinstance(color, str) and shape in _BODIES and color in COLORS else None


def valid(ref: Any) -> bool:
    found = re.fullmatch(REF_PATTERN, ref) if isinstance(ref, str) else None
    return found is not None and reference(*found.groups()) is not None


@lru_cache(maxsize=64)
def url(ref: str) -> Optional[str]:
    """적어 둔 이름 → 화면이 그리는 data: URL. 아는 이름이 아니면 None 이다."""
    if not valid(ref):
        return None
    _, shape, color = ref.split(":")
    left_x, left_y, right_x, right_y, length, left, right, lean = _OWN_EYES.get(shape, _EYES)
    eyes = "".join(f'<rect x="{-width / 2:.1f}" y="{-length / 2:.1f}" width="{width}" height="{length}" rx="{width / 2:.1f}" '
                   f'transform="translate({50 + x} {50 + y}) rotate({lean})"/>' for x, y, width in ((left_x, left_y, left), (right_x, right_y, right)))
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><g transform="translate(50 50) rotate({_TILT})" fill="{COLORS[color]}">{_BODIES[shape]}</g>'
           f'<g fill="#fff">{eyes}</g></svg>')
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode("ascii")).decode("ascii")
