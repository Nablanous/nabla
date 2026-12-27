//! 셸의 판정이 Electron 판(JavaScript)과 같은 길이 · 공백 규칙으로 글을 다루게 하는 작은 도구 — 길이는 UTF-16 단위, 공백은 `\s` 의 집합이다.

/// JavaScript 의 `\s` 와 같은 공백 집합(`String.prototype.trim` 이 걷는 것).
pub fn js_space(c: char) -> bool {
    matches!(
        c,
        '\t' | '\n' | '\u{0b}' | '\u{0c}' | '\r' | ' ' | '\u{a0}' | '\u{1680}' | '\u{2028}' | '\u{2029}' | '\u{202f}' | '\u{205f}' | '\u{3000}' | '\u{feff}'
    ) || ('\u{2000}'..='\u{200a}').contains(&c)
}

pub fn js_trim(text: &str) -> &str {
    text.trim_matches(js_space)
}

pub fn js_trim_end(text: &str) -> &str {
    text.trim_end_matches(js_space)
}

pub fn utf16_len(text: &str) -> usize {
    text.encode_utf16().count()
}

/// `text.slice(0, max)` 와 같은 자르기 — UTF-16 단위로 세되 대리 쌍을 반으로 가르지 않는다.
pub fn slice_utf16(text: &str, max: usize) -> String {
    let mut units = 0usize;
    let mut out = String::new();
    for c in text.chars() {
        units += c.len_utf16();
        if units > max {
            break;
        }
        out.push(c);
    }
    out
}

/// 연속한 공백을 하나로 접고 앞뒤를 걷는다(`replace(/\s+/g, ' ').trim()`).
pub fn collapse_spaces(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut in_space = false;
    for c in text.chars() {
        if js_space(c) {
            in_space = true;
        } else {
            if in_space && !out.is_empty() {
                out.push(' ');
            }
            in_space = false;
            out.push(c);
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn lengths_and_slices_count_utf16_units() {
        assert_eq!(utf16_len("a😀"), 3);
        assert_eq!(slice_utf16("a😀b", 2), "a");
        assert_eq!(slice_utf16("a😀b", 3), "a😀");
        assert_eq!(slice_utf16("abc", 10), "abc");
    }

    #[test]
    fn whitespace_follows_the_javascript_set() {
        assert_eq!(js_trim("\u{feff}\u{3000} x \u{a0}"), "x");
        assert_eq!(collapse_spaces("  a \t\n b  "), "a b");
        assert!(!js_space('\u{85}'));
    }
}
