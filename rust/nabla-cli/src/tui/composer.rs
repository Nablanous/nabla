//! 입력칸 — 여러 줄 글 · 커서 · 보낸 글 기록. Enter 는 보내기, Shift+Enter · Alt+Enter · Ctrl+J 는 줄바꿈(부르는 쪽이 가른다),
//! 비어 있거나 기록을 걷는 중일 때 ↑↓ 는 이전 입력이다. 커서는 글자(코드 포인트) 자리다.

use unicode_width::UnicodeWidthChar;

/// 보낸 글 기록의 상한 — 넘으면 가장 오래된 것부터 버린다
const HISTORY_MAX: usize = 500;

#[derive(Clone, Debug, Default)]
pub struct Composer {
    text: Vec<char>,
    cursor: usize,
    sent: Vec<String>,
    sent_pos: Option<usize>,
}

impl Composer {
    pub fn text(&self) -> String {
        self.text.iter().collect()
    }

    pub fn is_empty(&self) -> bool {
        self.text.is_empty()
    }

    pub fn set(&mut self, text: &str) {
        self.text = text.chars().collect();
        self.cursor = self.text.len();
    }

    pub fn insert_str(&mut self, text: &str) {
        let normalized = text.replace("\r\n", "\n").replace('\r', "\n");
        for c in normalized.chars().filter(|c| *c == '\n' || *c == '\t' || !c.is_control()) {
            self.text.insert(self.cursor, c);
            self.cursor += 1;
        }
        self.sent_pos = None;
    }

    pub fn insert(&mut self, c: char) {
        self.insert_str(&c.to_string());
    }

    pub fn backspace(&mut self) {
        if self.cursor > 0 {
            self.cursor -= 1;
            self.text.remove(self.cursor);
        }
    }

    pub fn delete(&mut self) {
        if self.cursor < self.text.len() {
            self.text.remove(self.cursor);
        }
    }

    pub fn left(&mut self) {
        self.cursor = self.cursor.saturating_sub(1);
    }

    pub fn right(&mut self) {
        self.cursor = (self.cursor + 1).min(self.text.len());
    }

    fn line_start(&self) -> usize {
        self.text[..self.cursor].iter().rposition(|c| *c == '\n').map_or(0, |i| i + 1)
    }

    fn line_end(&self) -> usize {
        self.text[self.cursor..].iter().position(|c| *c == '\n').map_or(self.text.len(), |i| self.cursor + i)
    }

    pub fn home(&mut self) {
        self.cursor = self.line_start();
    }

    pub fn end(&mut self) {
        self.cursor = self.line_end();
    }

    /// 앞 단어를 지운다(Ctrl+W · Ctrl+Backspace).
    pub fn delete_word(&mut self) {
        let mut at = self.cursor;
        while at > 0 && self.text[at - 1].is_whitespace() {
            at -= 1;
        }
        while at > 0 && !self.text[at - 1].is_whitespace() {
            at -= 1;
        }
        self.text.drain(at..self.cursor);
        self.cursor = at;
    }

    /// 줄 머리까지 지운다(Ctrl+U).
    pub fn delete_to_start(&mut self) {
        let start = self.line_start();
        self.text.drain(start..self.cursor);
        self.cursor = start;
    }

    pub fn multiline(&self) -> bool {
        self.text.contains(&'\n')
    }

    /// 여러 줄 글에서 ↑↓ — 위아래 줄의 같은 칸으로. 옮겼으면 참.
    pub fn vertical(&mut self, up: bool) -> bool {
        let start = self.line_start();
        let column = self.cursor - start;
        if up {
            if start == 0 {
                return false;
            }
            let prev_end = start - 1;
            let prev_start = self.text[..prev_end].iter().rposition(|c| *c == '\n').map_or(0, |i| i + 1);
            self.cursor = prev_start + column.min(prev_end - prev_start);
        } else {
            let end = self.line_end();
            if end == self.text.len() {
                return false;
            }
            let next_start = end + 1;
            let next_end = self.text[next_start..].iter().position(|c| *c == '\n').map_or(self.text.len(), |i| next_start + i);
            self.cursor = next_start + column.min(next_end - next_start);
        }
        true
    }

    /// 보낸 글 기록을 걷는가 — 기록이 있고, 칸이 비었거나 이미 걷는 중이고, 한 줄일 때.
    pub fn walks_history(&self) -> bool {
        !self.sent.is_empty() && (self.text.is_empty() || self.sent_pos.is_some()) && !self.multiline()
    }

    pub fn history(&mut self, step: isize) {
        let pos = self.sent_pos.unwrap_or(self.sent.len()) as isize + step;
        if pos >= self.sent.len() as isize {
            self.sent_pos = None;
            self.set("");
            return;
        }
        let pos = pos.max(0) as usize;
        self.sent_pos = Some(pos);
        let text = self.sent[pos].clone();
        self.set(&text);
    }

    /// 보낸다 — 빈 글이면 None. 기록에 남기고 칸을 비운다.
    pub fn submit(&mut self) -> Option<String> {
        let text = self.text();
        if text.trim().is_empty() {
            return None;
        }
        if self.sent.last() != Some(&text) {
            self.sent.push(text.clone());
            if self.sent.len() > HISTORY_MAX {
                self.sent.remove(0);
            }
        }
        self.sent_pos = None;
        self.set("");
        Some(text)
    }

    /// 칸 폭(`width` 칸)으로 접은 줄들과 커서의 (줄, 칸).
    pub fn layout(&self, width: usize) -> (Vec<String>, (usize, usize)) {
        let width = width.max(1);
        let mut lines = vec![String::new()];
        let mut col = 0usize;
        let mut cursor = (0, 0);
        for (i, c) in self.text.iter().enumerate() {
            if i == self.cursor {
                cursor = (lines.len() - 1, col);
            }
            if *c == '\n' {
                lines.push(String::new());
                col = 0;
                continue;
            }
            let w = if *c == '\t' { 4 } else { c.width().unwrap_or(0) };
            if col + w > width {
                lines.push(String::new());
                col = 0;
            }
            let last = lines.last_mut().expect("at least one line");
            if *c == '\t' {
                last.push_str("    ")
            } else {
                last.push(*c)
            }
            col += w;
        }
        if self.cursor >= self.text.len() {
            if col >= width {
                lines.push(String::new());
                col = 0;
            }
            cursor = (lines.len() - 1, col);
        }
        (lines, cursor)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn edits_and_submits() {
        let mut c = Composer::default();
        c.insert_str("hello");
        c.left();
        c.insert('X');
        assert_eq!(c.text(), "hellXo");
        c.end();
        c.backspace();
        assert_eq!(c.submit().as_deref(), Some("hellX"));
        assert!(c.is_empty());
        assert_eq!(c.submit(), None);
    }

    #[test]
    fn sent_history_keeps_only_the_newest_lines() {
        let mut c = Composer::default();
        for i in 0..(HISTORY_MAX + 20) {
            c.set(&format!("line {i}"));
            c.submit();
        }
        assert_eq!(c.sent.len(), HISTORY_MAX);
        assert_eq!(c.sent.first().map(String::as_str), Some("line 20"));
        assert_eq!(c.sent.last().map(String::as_str), Some(format!("line {}", HISTORY_MAX + 19).as_str()));
    }

    #[test]
    fn history_walks_when_empty() {
        let mut c = Composer::default();
        c.insert_str("one");
        c.submit();
        c.insert_str("two");
        c.submit();
        assert!(c.walks_history());
        c.history(-1);
        assert_eq!(c.text(), "two");
        c.history(-1);
        assert_eq!(c.text(), "one");
        c.history(1);
        c.history(1);
        assert_eq!(c.text(), "");
    }

    #[test]
    fn multiline_layout_and_vertical_moves() {
        let mut c = Composer::default();
        c.insert_str("ab\r\ncdef");
        assert!(c.multiline());
        assert!(c.vertical(true));
        let (lines, cursor) = c.layout(10);
        assert_eq!(lines, vec!["ab", "cdef"]);
        assert_eq!(cursor, (0, 2));
        let (wrapped, at) = Composer { text: "가나다".chars().collect(), cursor: 3, ..Default::default() }.layout(4);
        assert_eq!(wrapped, vec!["가나", "다"]);
        assert_eq!(at, (1, 2));
    }

    #[test]
    fn word_and_line_deletes() {
        let mut c = Composer::default();
        c.insert_str("run the team");
        c.delete_word();
        assert_eq!(c.text(), "run the ");
        c.delete_to_start();
        assert_eq!(c.text(), "");
    }
}
