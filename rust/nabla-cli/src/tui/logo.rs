//! ∇ 로고의 터미널 움직임 — 파이썬 `backend/brand_motion.py` 의 장면을 같은 규칙으로 글자 격자에 프레임마다 다시 그린다.
//!
//! 장면은 웹과 같은 파일 하나다(`frontend/src/assets/brand/nabla-logo.json` — 사진에서 잰 칸 · 궤도 · 입자 · 별). 반전 글자 칸으로 된 ∇,
//! 기울어진 궤도(점선이 타원을 따라 기어가고 앞쪽 호는 칸 위로 지나 회색 점으로 비친다), 모서리에서 흩어지는 입자, 반짝이는 별.
//! 시작 소개(`intro` 0 → 1)에서는 칸이 흩어진 순서로 켜지고 궤도가 한 바퀴 그려지며 입자 · 별이 떠오른다. 모두 `t` · `intro` 의
//! 순수 함수다(같은 값이면 같은 그림). 칸이 켜지는 차례와 글자 깜빡임의 뽑기는 고정 씨앗의 난수다 — 파이썬 판과 그림 한 칸까지
//! 같지는 않지만 같은 움직임이다.

use std::f64::consts::PI;
use std::sync::OnceLock;

use ratatui::style::{Color, Modifier, Style};
use ratatui::text::{Line, Span};
use serde_json::Value;

pub const FPS: u64 = 12;
pub const INTRO_SECONDS: f64 = 1.4;
/// 움직임을 끈 자리에 보일 한 장 — 커서가 켜지고 궤도 점이 칸 위를 지나는 순간
pub const STILL_T: f64 = 7.3;
const ORBIT_PERIOD_S: f64 = 56.0;
/// 사진 가장자리의 빈 여백을 뺀 그림 영역(보기 상자 단위)
const VIEW: (f64, f64, f64, f64) = (12.0, 22.0, 330.0, 236.0);
const SCALES: [f64; 5] = [1.0, 1.25, 1.5, 1.75, 2.0];
const CORNER: (f64, f64) = (255.0, 68.0);

const SCENE_JSON: &str = include_str!("../../../../frontend/src/assets/brand/nabla-logo.json");

struct Scene {
    pitch_x: f64,
    pitch_y: f64,
    cell_w: f64,
    cell_h: f64,
    glyphs: Vec<char>,
    tiles: Vec<(f64, f64, usize, f64)>,
    orbit: (f64, f64, f64, f64, f64),
    orbit_dots: Vec<(f64, f64)>,
    particles: Vec<(f64, f64, f64, f64)>,
    stars: Vec<(f64, f64, f64, f64)>,
}

fn num(v: &Value) -> f64 {
    v.as_f64().unwrap_or(0.0)
}

fn scene() -> &'static Scene {
    static SCENE: OnceLock<Scene> = OnceLock::new();
    SCENE.get_or_init(|| {
        let doc: Value = serde_json::from_str(SCENE_JSON).unwrap_or(Value::Null);
        let list = |key: &str| doc.get(key).and_then(Value::as_array).cloned().unwrap_or_default();
        let cell = doc.get("cell").cloned().unwrap_or(Value::Null);
        let orbit = doc.get("orbit").cloned().unwrap_or(Value::Null);
        let dots = list("dots");
        let dot = |d: &Value| (num(&d[0]), num(&d[1]), num(&d[2]), num(&d[3]));
        Scene {
            pitch_x: cell.get("pitchX").map(num).unwrap_or(5.8),
            pitch_y: cell.get("pitchY").map(num).unwrap_or(11.0),
            cell_w: cell.get("w").map(num).unwrap_or(5.0),
            cell_h: cell.get("h").map(num).unwrap_or(10.0),
            glyphs: doc.get("glyphs").and_then(Value::as_str).unwrap_or("0123456789").chars().collect(),
            tiles: list("tiles").iter().map(|t| (num(&t[0]), num(&t[1]), t[2].as_u64().unwrap_or(0) as usize, num(&t[3]))).collect(),
            orbit: (num(&orbit["cx"]), num(&orbit["cy"]), num(&orbit["a"]), num(&orbit["b"]), num(&orbit["theta_deg"])),
            orbit_dots: orbit
                .get("dots")
                .and_then(Value::as_array)
                .map(|ds| ds.iter().map(|d| (num(&d[0]), num(&d[1]))).collect())
                .unwrap_or_default(),
            particles: dots.iter().filter(|d| d[4].as_str() == Some("p")).map(dot).collect(),
            stars: dots.iter().filter(|d| d[4].as_str() != Some("p")).map(dot).collect(),
        }
    })
}

/// 고정 씨앗 난수(SplitMix64) — 칸이 켜지는 차례와 깜빡임 뽑기가 실행마다 같다.
struct Rng(u64);

impl Rng {
    fn next(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^ (z >> 31)
    }

    fn below(&mut self, n: usize) -> usize {
        (self.next() % n.max(1) as u64) as usize
    }
}

fn ease(x: f64) -> f64 {
    let x = x.clamp(0.0, 1.0);
    x * x * (3.0 - 2.0 * x)
}

#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
enum Layer {
    Empty,
    Star,
    Back,
    Particle,
    Tile,
}

fn rgb(hex: u32) -> Color {
    Color::Rgb((hex >> 16) as u8, (hex >> 8) as u8, hex as u8)
}

fn st_tile() -> Style {
    Style::default().fg(rgb(0x0a0a0a)).bg(rgb(0xf2f2f2)).add_modifier(Modifier::BOLD)
}

/// 글자 격자 하나에 맞춘 장면. `fit` 으로 만든다.
pub struct LogoScene {
    cw: f64,
    ch: f64,
    pub cols: usize,
    pub rows: usize,
    tiles: Vec<((usize, usize), usize, f64)>,
    tile_rank: Vec<f64>,
    ring_step: f64,
}

impl LogoScene {
    fn new(scale: f64) -> LogoScene {
        let s = scene();
        let cw = s.pitch_x * scale;
        let ch = s.pitch_y * scale;
        let cols = ((VIEW.2 - VIEW.0) / cw).ceil() as usize;
        let rows = ((VIEW.3 - VIEW.1) / ch).ceil() as usize;
        let mut scene = LogoScene { cw, ch, cols, rows, tiles: Vec::new(), tile_rank: Vec::new(), ring_step: 0.0 };
        // 한 글자 칸에 여러 칸이 떨어지면(작은 판) 가장 진한 것 하나
        let mut cells: Vec<((usize, usize), usize, f64)> = Vec::new();
        for &(x, y, gi, op) in &s.tiles {
            let Some(cell) = scene.cell(x + s.cell_w / 2.0, y + s.cell_h / 2.0) else { continue };
            match cells.iter_mut().find(|(c, _, _)| *c == cell) {
                Some(existing) if op > existing.2 => *existing = (cell, gi, op),
                Some(_) => {}
                None => cells.push((cell, gi, op)),
            }
        }
        cells.sort_by_key(|(c, _, _)| *c);
        let mut order: Vec<usize> = (0..cells.len()).collect();
        let mut rng = Rng(20_260_928);
        for i in (1..order.len()).rev() {
            order.swap(i, rng.below(i + 1));
        }
        let mut rank = vec![0.0; cells.len()];
        for (k, &index) in order.iter().enumerate() {
            rank[index] = k as f64 / cells.len().max(1) as f64;
        }
        let (_, _, a, b, _) = s.orbit;
        let perimeter_cells = 2.0 * PI * ((a * a + b * b) / 2.0).sqrt() / cw;
        scene.ring_step = 360.0 / (perimeter_cells / 1.5).max(16.0);
        scene.tiles = cells;
        scene.tile_rank = rank;
        scene
    }

    /// 들어가는 가장 큰 판. 가장 작은 판(글자 칸 두 개를 하나로)도 안 들어가면 None.
    pub fn fit(max_cols: usize, max_rows: usize) -> Option<LogoScene> {
        SCALES.iter().map(|s| LogoScene::new(*s)).find(|scene| scene.cols <= max_cols && scene.rows <= max_rows)
    }

    /// 보기 상자 좌표 → (줄, 칸). 0 쪽으로 자른다(파이썬 `int()` 와 같다 — 왼쪽 · 위 가장자리 바로 밖의 점은 첫 칸에 든다).
    fn cell(&self, x: f64, y: f64) -> Option<(usize, usize)> {
        let c = ((x - VIEW.0) / self.cw) as i64;
        let r = ((y - VIEW.1) / self.ch) as i64;
        (r >= 0 && c >= 0 && (r as usize) < self.rows && (c as usize) < self.cols).then_some((r as usize, c as usize))
    }

    fn orbit_xy(deg: f64) -> (f64, f64) {
        let (cx, cy, a, b, theta) = scene().orbit;
        let th = theta.to_radians();
        let t = deg.to_radians();
        let (x, y) = (a * t.cos(), b * t.sin());
        (cx + x * th.cos() - y * th.sin(), cy + x * th.sin() + y * th.cos())
    }

    /// 지난 3초 동안 뽑힌 칸의 글자 — 0.15초마다 세 칸, 뽑힌 칸은 3초 뒤 제 글자로 돌아온다.
    fn flicker(&self, t: f64) -> Vec<(usize, char)> {
        let glyphs = &scene().glyphs;
        if self.tiles.is_empty() || glyphs.is_empty() {
            return Vec::new();
        }
        let now = (t / 0.15) as i64;
        let mut out = Vec::new();
        for tick in (now - 19).max(0)..=now {
            let mut rng = Rng((tick as u64).wrapping_mul(7919).wrapping_add(17));
            for _ in 0..3 {
                out.push((rng.below(self.tiles.len()), glyphs[rng.below(glyphs.len())]));
            }
        }
        out
    }

    /// 시간 `t`(초)의 그림 — `rows` 줄, 각 줄은 정확히 `cols` 칸.
    pub fn frame(&self, t: f64, intro: f64) -> Vec<Line<'static>> {
        let s = scene();
        let intro = intro.clamp(0.0, 1.0);
        let mut layer = vec![vec![Layer::Empty; self.cols]; self.rows];
        let mut chars = vec![vec![' '; self.cols]; self.rows];
        let mut styles = vec![vec![Style::default(); self.cols]; self.rows];
        let mut put = |cell: Option<(usize, usize)>, kind: Layer, ch: char, st: Style| {
            if let Some((r, c)) = cell
                && kind >= layer[r][c]
            {
                layer[r][c] = kind;
                chars[r][c] = ch;
                styles[r][c] = st;
            }
        };
        let fade = ease((intro - 0.35) / 0.65);
        for (i, &(x, y, rad, b)) in s.stars.iter().enumerate() {
            let period = 3.0 + (i % 7) as f64 * 0.6;
            let v = b * (0.55 + 0.45 * (t / period * 2.0 * PI + i as f64 * 1.7).sin()) * fade;
            if v > 0.42 {
                let ch = if rad > 1.4 && v > 0.6 { '•' } else { '·' };
                put(self.cell(x, y), Layer::Star, ch, Style::default().fg(rgb(if v > 0.6 { 0x8a91a6 } else { 0x5f6675 })));
            } else if v > 0.2 {
                put(self.cell(x, y), Layer::Star, '.', Style::default().fg(rgb(0x5f6675)));
            }
        }
        for (i, &(x, y, rad, b)) in s.particles.iter().enumerate() {
            let (dx, dy) = (x - CORNER.0, y - CORNER.1);
            let n = dx.hypot(dy).max(f64::MIN_POSITIVE);
            let period = 5.0 + (i % 7) as f64;
            let f = (t / period + (i as f64 * 0.618_034) % 1.0) % 1.0;
            let (px, py) = (x + dx / n * f * 9.0, y + dy / n * f * 9.0);
            let v = b * (PI * f).sin() * fade;
            if v > 0.55 {
                put(self.cell(px, py), Layer::Particle, if rad > 1.2 { '•' } else { '·' }, Style::default().fg(rgb(0xdfe6f0)));
            } else if v > 0.25 {
                put(self.cell(px, py), Layer::Particle, '·', Style::default().fg(rgb(0x9aa3ba)));
            }
        }
        let turn = (t / ORBIT_PERIOD_S) * 360.0;
        let sweep = 360.0 * ease(intro / 0.8);
        let mut front: Vec<((usize, usize), char)> = Vec::new();
        let back = Style::default().fg(rgb(0x6f7687));
        let mut k = 0usize;
        while (k as f64) * self.ring_step < 360.0 {
            let base = k as f64 * self.ring_step;
            k += 1;
            if base > sweep {
                break;
            }
            let deg = base + turn;
            let (x, y) = Self::orbit_xy(deg);
            let cell = self.cell(x, y);
            if deg.to_radians().sin() > 0.0 {
                if let Some(cell) = cell {
                    front.push((cell, '·'));
                }
            } else {
                put(cell, Layer::Back, '·', back);
            }
        }
        for &(base, rad) in &s.orbit_dots {
            if rad <= 1.1 || base > sweep {
                continue;
            }
            let deg = base + turn;
            let (x, y) = Self::orbit_xy(deg);
            let cell = self.cell(x, y);
            if deg.to_radians().sin() > 0.0 {
                if let Some(cell) = cell {
                    front.push((cell, '•'));
                }
            } else {
                put(cell, Layer::Back, '•', back);
            }
        }
        let flicker = self.flicker(t);
        for (index, &(cell, gi, op)) in self.tiles.iter().enumerate() {
            let rank = self.tile_rank[index];
            if rank >= intro * 1.05 {
                continue;
            }
            let glyph = flicker
                .iter()
                .rev()
                .find(|(i, _)| *i == index)
                .map(|(_, g)| *g)
                .unwrap_or_else(|| s.glyphs.get(gi).copied().unwrap_or('0'));
            let just_on = intro < 1.0 && rank > intro * 1.05 - 0.08;
            let style = if just_on {
                Style::default().fg(rgb(0x0a0a0a)).bg(rgb(0xffffff)).add_modifier(Modifier::BOLD)
            } else if op >= 0.8 {
                st_tile()
            } else {
                Style::default().fg(rgb(0x0a0a0a)).bg(rgb(0x8c919c))
            };
            put(Some(cell), Layer::Tile, glyph, style);
        }
        for ((r, c), ch) in front {
            if layer[r][c] == Layer::Tile {
                chars[r][c] = ch;
                styles[r][c] = Style::default().fg(rgb(0x5f6675)).bg(rgb(0xf2f2f2));
            } else if layer[r][c] <= Layer::Particle {
                layer[r][c] = Layer::Particle;
                chars[r][c] = ch;
                styles[r][c] = Style::default().fg(rgb(0xeef2f7));
            }
        }
        (0..self.rows)
            .map(|r| {
                let mut spans: Vec<Span<'static>> = Vec::new();
                let mut run = String::new();
                let mut run_style = styles[r][0];
                for c in 0..self.cols {
                    if styles[r][c] != run_style && !run.is_empty() {
                        spans.push(Span::styled(std::mem::take(&mut run), run_style));
                    }
                    run_style = styles[r][c];
                    run.push(chars[r][c]);
                }
                if !run.is_empty() {
                    spans.push(Span::styled(run, run_style));
                }
                Line::from(spans)
            })
            .collect()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::tui::text::line_text;

    #[test]
    fn scene_loads_from_the_web_logo_file() {
        let s = scene();
        assert!(s.tiles.len() > 100, "tiles: {}", s.tiles.len());
        assert!(!s.particles.is_empty() && !s.stars.is_empty() && !s.orbit_dots.is_empty());
        assert_eq!(s.glyphs.first(), Some(&'0'));
    }

    #[test]
    fn fit_picks_the_largest_scale_that_fits() {
        let large = LogoScene::fit(200, 40).unwrap();
        assert_eq!((large.cols, large.rows), (55, 20));
        let small = LogoScene::fit(30, 12).unwrap();
        assert!(small.cols <= 30 && small.rows <= 12);
        assert!(LogoScene::fit(10, 4).is_none());
    }

    #[test]
    fn frames_are_exact_size_and_pure() {
        let scene = LogoScene::fit(200, 40).unwrap();
        let a = scene.frame(2.0, 1.0);
        let b = scene.frame(2.0, 1.0);
        assert_eq!(a, b);
        assert_eq!(a.len(), scene.rows);
        assert!(a.iter().all(|l| line_text(l).chars().count() == scene.cols));
        let blank = scene.frame(0.0, 0.0);
        assert!(blank.iter().all(|l| line_text(l).chars().all(|c| c == ' ' || c == '·' || c == '•' || c == '.')), "no tiles at intro 0");
        let lit: usize =
            a.iter().map(|l| l.spans.iter().filter(|s| s.style.bg.is_some()).map(|s| s.content.chars().count()).sum::<usize>()).sum();
        assert!(lit > 50, "tiles shown: {lit}");
    }
}
