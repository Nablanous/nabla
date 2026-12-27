"""터미널의 ∇ 움직임(`backend/brand_motion.py`) — 크기 고르기, 같은 시간이면 같은 그림, 줄 폭 고정, 소개, 비용.

CLI 채팅 화면이 이 그림을 초당 `FPS` 번 다시 그린다. 줄 폭이 프레임마다 흔들리면 옆의 글이 밀리고, 같은 `t` 에서 그림이
다르면 스냅샷·화면 테스트가 흔들린다.
"""
from __future__ import annotations

import time

from backend import brand_art, brand_motion
from backend.brand_motion import LogoScene


def _plain(lines) -> list[str]:
    return [ln.plain for ln in lines]


def test_fit_picks_the_largest_scene_that_fits_or_none():
    big = LogoScene.fit(200, 60)
    assert big is not None and big.scale == 1.0 and big.size == (55, 20)
    mid = LogoScene.fit(40, 14)
    assert mid is not None and mid.size[0] <= 40 and mid.size[1] <= 14 and mid.scale > 1.0
    assert LogoScene.fit(10, 5) is None


def test_every_line_is_exactly_the_scene_width_on_every_frame():
    scene = LogoScene.fit(200, 60)
    cols, rows = scene.size
    for t, intro in ((0.0, 0.0), (0.4, 0.3), (1.0, 1.0), (7.3, 1.0), (33.3, 1.0)):
        lines = scene.frame(t, intro)
        assert len(lines) == rows
        assert all(ln.cell_len == cols for ln in lines), (t, intro)


def test_the_same_time_draws_the_same_picture_and_time_moves_it():
    scene = LogoScene.fit(200, 60)
    assert _plain(scene.frame(5.0)) == _plain(scene.frame(5.0))
    assert [ln.spans for ln in scene.frame(5.0)] == [ln.spans for ln in scene.frame(5.0)]
    assert _plain(scene.frame(5.0)) != _plain(scene.frame(9.0))          # 궤도·입자·칸 글자가 움직였다


def test_intro_starts_empty_and_ends_with_every_tile_lit():
    scene = LogoScene.fit(200, 60)
    # 켜진 칸의 **글자 수**(구간 수가 아니다 — 칸이 이웃하면 같은 스타일 구간으로 합쳐진다)
    tiles_at = lambda intro: sum(sp.end - sp.start for ln in scene.frame(0.5, intro) for sp in ln.spans
                                 if "on #f2f2f2" in str(sp.style) or "on #ffffff" in str(sp.style) or "on #8c919c" in str(sp.style))
    assert tiles_at(0.0) == 0
    assert 0 < tiles_at(0.5) < tiles_at(1.0)


def test_no_cell_blinks_and_frames_are_cheap():
    """사진 모서리의 커서 칸은 없다(D133) — 글자 없는 흰 칸이 어느 시각에도 나타나지 않는다(깜빡임은 0.6초 주기였다)."""
    scene = LogoScene.fit(200, 60)
    for t in (brand_motion.STILL_T, 0.0, 0.3, 0.6, 0.9, 1.2, 7.5):
        frame = scene.frame(t)
        blank = [(ln.plain[sp.start:sp.end], str(sp.style)) for ln in frame for sp in ln.spans
                 if " on #" in f" {sp.style}" and not ln.plain[sp.start:sp.end].strip()]
        assert blank == [], (t, blank)
    assert "cursor" not in brand_art.SCENE and not hasattr(brand_motion, "ST_CURSOR_ON")
    t0 = time.perf_counter()
    for k in range(60):
        scene.frame(k / brand_motion.FPS)
    assert (time.perf_counter() - t0) / 60 < 0.02                      # 한 프레임 20ms 미만(실측 ~1ms)


def test_scene_is_the_web_logo_data():
    import json
    from _paths import REPO_ROOT

    web = json.loads((REPO_ROOT / "frontend" / "src" / "assets" / "brand"
                      / "nabla-logo.json").read_text(encoding="utf-8"))
    assert brand_art.SCENE == web
