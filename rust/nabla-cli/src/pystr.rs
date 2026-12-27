//! 파이썬 CLI 가 f-string 으로 찍던 글자를 같은 글자로 찍는다 — `str(None)` 은 `None`, 불린은 `True`,
//! 실수는 `repr(float)`, 사전 · 목록은 `repr` 이다. stderr 의 진행 줄(불변식 6)과 요약 줄이 파이썬 판과 한 글자도 갈리지 않게 한다.

use serde_json::Value;

/// `d.get(key)` — 없거나 객체가 아니면 `Null`(파이썬의 `None`).
pub fn get<'a>(value: &'a Value, key: &str) -> &'a Value {
    static NULL: Value = Value::Null;
    match value {
        Value::Object(map) => map.get(key).unwrap_or(&NULL),
        _ => &NULL,
    }
}

/// 파이썬의 참거짓 — `None` · `False` · 0 · 빈 글 · 빈 목록 · 빈 사전은 거짓.
pub fn truthy(value: &Value) -> bool {
    match value {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().is_some_and(|f| f != 0.0),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}

/// `str(value)`.
pub fn py_str(value: &Value) -> String {
    match value {
        Value::String(s) => s.clone(),
        other => py_repr(other),
    }
}

/// `repr(value)` — 글은 따옴표로 싼다.
pub fn py_repr(value: &Value) -> String {
    match value {
        Value::Null => "None".to_string(),
        Value::Bool(true) => "True".to_string(),
        Value::Bool(false) => "False".to_string(),
        Value::Number(n) => {
            if n.is_f64() {
                n.as_f64().map(py_float).unwrap_or_else(|| n.to_string())
            } else {
                n.to_string()
            }
        }
        Value::String(s) => repr_text(s),
        Value::Array(items) => {
            let inner: Vec<String> = items.iter().map(py_repr).collect();
            format!("[{}]", inner.join(", "))
        }
        Value::Object(map) => {
            let inner: Vec<String> = map.iter().map(|(k, v)| format!("{}: {}", repr_text(k), py_repr(v))).collect();
            format!("{{{}}}", inner.join(", "))
        }
    }
}

/// `repr(float)` — 가장 짧은 왕복 표기, 지수는 파이썬처럼 1e16 이상 · 1e-4 미만에서만.
pub fn py_float(f: f64) -> String {
    if f.is_nan() {
        return "nan".to_string();
    }
    if f.is_infinite() {
        return if f > 0.0 { "inf" } else { "-inf" }.to_string();
    }
    if f == 0.0 {
        return if f.is_sign_negative() { "-0.0" } else { "0.0" }.to_string();
    }
    let abs = f.abs();
    if (1e-4..1e16).contains(&abs) {
        let text = format!("{f}");
        if text.contains('.') { text } else { format!("{text}.0") }
    } else {
        // Rust 의 `{:e}` 는 `1e20` · `1.5e-5` — 파이썬은 `1e+20` · `1.5e-05`
        let text = format!("{f:e}");
        let (mantissa, exponent) = text.split_once('e').unwrap_or((text.as_str(), "0"));
        let (sign, digits) = match exponent.strip_prefix('-') {
            Some(rest) => ('-', rest),
            None => ('+', exponent),
        };
        let digits = if digits.len() < 2 { format!("0{digits}") } else { digits.to_string() };
        format!("{mantissa}e{sign}{digits}")
    }
}

fn repr_text(s: &str) -> String {
    let quote = if s.contains('\'') && !s.contains('"') { '"' } else { '\'' };
    let mut out = String::with_capacity(s.len() + 2);
    out.push(quote);
    for c in s.chars() {
        match c {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c == quote => {
                out.push('\\');
                out.push(c);
            }
            c if (c as u32) < 0x20 || c as u32 == 0x7f => out.push_str(&format!("\\x{:02x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push(quote);
    out
}

/// 파이썬 `str.isspace` 의 낱자 — `str.split()` 이 끊는 자리.
fn py_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// `" ".join(text.split())` — 빈칸 · 줄바꿈 무리를 빈칸 하나로.
pub fn squash(text: &str) -> String {
    text.split(py_space).filter(|part| !part.is_empty()).collect::<Vec<_>>().join(" ")
}

/// `" ".join(text.splitlines())` — 줄 사이만 빈칸 하나로(줄 안의 빈칸은 그대로).
pub fn join_lines(text: &str) -> String {
    let mut lines: Vec<&str> = Vec::new();
    let mut start = 0;
    let bytes: Vec<(usize, char)> = text.char_indices().collect();
    let mut i = 0;
    while i < bytes.len() {
        let (at, c) = bytes[i];
        let breaks = matches!(c, '\n' | '\r' | '\u{0b}' | '\u{0c}' | '\u{1c}' | '\u{1d}' | '\u{1e}' | '\u{85}' | '\u{2028}' | '\u{2029}');
        if breaks {
            lines.push(&text[start..at]);
            let mut next = at + c.len_utf8();
            if c == '\r' && i + 1 < bytes.len() && bytes[i + 1].1 == '\n' {
                next += 1;
                i += 1;
            }
            start = next;
        }
        i += 1;
    }
    if start < text.len() {
        lines.push(&text[start..]);
    }
    lines.join(" ")
}

/// 앞에서 `n` 글자(코드 포인트) — 파이썬 `text[:n]`.
pub fn head(text: &str, n: usize) -> &str {
    match text.char_indices().nth(n) {
        Some((at, _)) => &text[..at],
        None => text,
    }
}

/// 글자 수(코드 포인트) — 파이썬 `len(text)`.
pub fn chars(text: &str) -> usize {
    text.chars().count()
}

/// `f"{text:width}"` — 왼쪽 정렬, 모자라면 빈칸을 채우고 넘치면 그대로.
pub fn pad(text: &str, width: usize) -> String {
    let n = chars(text);
    if n >= width { text.to_string() } else { format!("{text}{}", " ".repeat(width - n)) }
}

/// `f"{text:>width}"` — 오른쪽 정렬.
pub fn pad_left(text: &str, width: usize) -> String {
    let n = chars(text);
    if n >= width { text.to_string() } else { format!("{}{text}", " ".repeat(width - n)) }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn str_matches_python_for_scalars() {
        assert_eq!(py_str(&Value::Null), "None");
        assert_eq!(py_str(&json!(true)), "True");
        assert_eq!(py_str(&json!(3)), "3");
        assert_eq!(py_str(&json!(1.5)), "1.5");
        assert_eq!(py_str(&json!(2.0)), "2.0");
        assert_eq!(py_str(&json!("x y")), "x y");
    }

    #[test]
    fn float_repr_uses_python_exponent_rules() {
        assert_eq!(py_float(1e20), "1e+20");
        assert_eq!(py_float(1.5e-5), "1.5e-05");
        assert_eq!(py_float(0.0001), "0.0001");
        assert_eq!(py_float(12.3), "12.3");
        assert_eq!(py_float(1e16), "1e+16");
    }

    #[test]
    fn repr_of_containers_matches_python() {
        assert_eq!(py_repr(&json!({"a": 1, "b": [true, null, "it's"]})), "{'a': 1, 'b': [True, None, \"it's\"]}");
    }

    #[test]
    fn squash_and_join_lines_follow_python_split_rules() {
        assert_eq!(squash("  a \n\t b  "), "a b");
        assert_eq!(join_lines("a\r\nb\nc"), "a b c");
        assert_eq!(join_lines("one  line"), "one  line");
        assert_eq!(join_lines("x\n"), "x");
    }

    #[test]
    fn head_and_pad_count_code_points() {
        assert_eq!(head("가나다라", 2), "가나");
        assert_eq!(pad("ab", 4), "ab  ");
        assert_eq!(pad_left("7", 3), "  7");
        assert_eq!(pad("long", 2), "long");
    }
}
