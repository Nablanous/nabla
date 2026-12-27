//! D124 팔레트(`backend/brand.py` · `backend/tui/widgets.py` 와 같은 값) — 거의 검은 바탕, 흰 제목, 하늘색 억양 하나, 푸른 회색 보조 글.
//! 초록 · 빨강 · 호박색은 상태(성공 · 실패 · 사람을 기다림)에만 쓴다.

pub type Rgb = (u8, u8, u8);

pub const INK: Rgb = (0xff, 0xff, 0xff);
pub const TEXT: Rgb = (0xee, 0xf0, 0xf4);
pub const ACCENT: Rgb = (0xa8, 0xc8, 0xf0);
pub const MUTED: Rgb = (0x9a, 0xa3, 0xba);
pub const DIM: Rgb = (0x8a, 0x91, 0xa6);
pub const FAINT: Rgb = (0x5f, 0x66, 0x75);
pub const LINE2: Rgb = (0x37, 0x37, 0x3d);
pub const BG: Rgb = (0x09, 0x09, 0x09);
pub const PANEL: Rgb = (0x0e, 0x0e, 0x10);
pub const OK: Rgb = (0x6f, 0xcf, 0x97);
pub const ERR: Rgb = (0xeb, 0x7a, 0x7a);
pub const WARN: Rgb = (0xe3, 0xb3, 0x41);

pub const TAGLINE: &str = "Your AI workspace, redefined.";
pub const MOTTO: &str = "Built for what's next.";

/// 진실 색(24비트) 글자 — 터미널 표에만 쓴다(파이프에는 쓰지 않는다).
pub fn paint(text: &str, color: Rgb) -> String {
    format!("\x1b[38;2;{};{};{}m{text}\x1b[0m", color.0, color.1, color.2)
}

/// 터미널 표 — 칸 사이 두 칸, 머리는 흐린 글(파이썬 rich `Table(box=None, pad_edge=False)` 의 모양).
pub struct Table {
    headers: Vec<&'static str>,
    rows: Vec<Vec<(String, Rgb)>>,
}

impl Table {
    pub fn new(headers: Vec<&'static str>) -> Table {
        Table { headers, rows: Vec::new() }
    }

    pub fn row(&mut self, cells: Vec<(String, Rgb)>) {
        self.rows.push(cells);
    }

    pub fn render(&self) -> String {
        use unicode_width::UnicodeWidthStr;
        let mut widths: Vec<usize> = self.headers.iter().map(|h| h.width()).collect();
        for row in &self.rows {
            for (i, (text, _)) in row.iter().enumerate() {
                if let Some(w) = widths.get_mut(i) {
                    *w = (*w).max(text.width());
                }
            }
        }
        let last = widths.len().saturating_sub(1);
        let cell = |text: &str, color: Rgb, i: usize| {
            let gap = if i == last { 0 } else { widths[i].saturating_sub(text.width()) + 2 };
            format!("{}{}", paint(text, color), " ".repeat(gap))
        };
        let mut lines = vec![self.headers.iter().enumerate().map(|(i, h)| cell(h, DIM, i)).collect::<String>()];
        for row in &self.rows {
            lines.push(row.iter().enumerate().map(|(i, (text, color))| cell(text, *color, i)).collect::<String>());
        }
        lines.join("\n")
    }
}
