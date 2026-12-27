//! 릴리스 노트를 안전한 평문 항목으로(D148) — `update-core.js` 의 `parseReleaseNotes` · `sanitizePlainNotes` 와 `release-note-parser.js` 의 자리를
//! 옮겼다. 결과는 늘 평문 줄이고 화면은 그것을 글로만 그린다 — HTML 을 내보내지 않으므로 허용 목록 안의 태그도 남기지 않는다.
//!
//! Electron 판은 parse5(WHATWG 파서)로 나무를 짓고 걸었다. 여기서는 같은 규칙을 한 번 훑는 토크나이저로 따른다: 주석 · `<script>` · `<style>` ·
//! `<svg>` 는 글을 남기지 않고, 블록 태그와 `<br>` 는 줄을 가르며, 닫히지 않은 채 HTML 문법에도 맞지 않는 태그 꼴의 평문(`<max and …>`,
//! `<time when label=it's >`, 끝에서 잘린 `<max`)은 원문을 둔다.
use std::collections::HashSet;
use std::sync::LazyLock;

use regex::Regex;
use serde_json::Value;

use crate::text::{collapse_spaces, js_space, js_trim, js_trim_end, slice_utf16, utf16_len};

pub const MAX_RELEASE_NOTES: usize = 12;
pub const MAX_RELEASE_NOTE_CHARS: usize = 240;
pub const MAX_RELEASE_NOTES_INPUT_CHARS: usize = 64_000;
const MAX_RELEASE_NOTE_RAW_LINE_CHARS: usize = 2_048;

const BLOCK_OPEN: [&str; 11] = ["li", "p", "div", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "hr"];
const BLOCK_CLOSE: [&str; 17] = ["p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "ul", "ol", "section", "article", "hr"];
const HTML_TAGS: &[&str] = &[
    "a",
    "abbr",
    "address",
    "area",
    "article",
    "aside",
    "audio",
    "b",
    "base",
    "bdi",
    "bdo",
    "blockquote",
    "body",
    "br",
    "button",
    "canvas",
    "caption",
    "cite",
    "code",
    "col",
    "colgroup",
    "data",
    "datalist",
    "dd",
    "del",
    "details",
    "dfn",
    "dialog",
    "div",
    "dl",
    "dt",
    "em",
    "embed",
    "fieldset",
    "figcaption",
    "figure",
    "footer",
    "form",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "head",
    "header",
    "hgroup",
    "hr",
    "html",
    "i",
    "iframe",
    "img",
    "input",
    "ins",
    "kbd",
    "label",
    "legend",
    "li",
    "link",
    "main",
    "map",
    "mark",
    "math",
    "menu",
    "meta",
    "meter",
    "nav",
    "noscript",
    "object",
    "ol",
    "optgroup",
    "option",
    "output",
    "p",
    "param",
    "picture",
    "pre",
    "progress",
    "q",
    "rp",
    "rt",
    "ruby",
    "s",
    "samp",
    "script",
    "search",
    "section",
    "select",
    "slot",
    "small",
    "source",
    "span",
    "strong",
    "style",
    "sub",
    "summary",
    "sup",
    "table",
    "tbody",
    "td",
    "template",
    "textarea",
    "tfoot",
    "th",
    "thead",
    "time",
    "title",
    "tr",
    "track",
    "u",
    "ul",
    "var",
    "video",
    "wbr",
    "animate",
    "animatemotion",
    "animatetransform",
    "circle",
    "clippath",
    "defs",
    "desc",
    "discard",
    "ellipse",
    "feblend",
    "fecolormatrix",
    "fecomponenttransfer",
    "fecomposite",
    "feconvolvematrix",
    "fediffuselighting",
    "fedisplacementmap",
    "fedistantlight",
    "fedropshadow",
    "feflood",
    "fefunca",
    "fefuncb",
    "fefuncg",
    "fefuncr",
    "fegaussianblur",
    "feimage",
    "femerge",
    "femergenode",
    "femorphology",
    "feoffset",
    "fepointlight",
    "fespecularlighting",
    "fespotlight",
    "fetile",
    "feturbulence",
    "filter",
    "foreignobject",
    "g",
    "image",
    "line",
    "lineargradient",
    "marker",
    "mask",
    "metadata",
    "mpath",
    "path",
    "pattern",
    "polygon",
    "polyline",
    "radialgradient",
    "rect",
    "set",
    "stop",
    "svg",
    "switch",
    "symbol",
    "text",
    "textpath",
    "tspan",
    "use",
    "view",
];

static ENTITY: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"&(?:#x([0-9a-fA-F]{1,6})|#(\d{1,7})|(amp|lt|gt|quot|apos|nbsp));").unwrap());
static NAMED_TEXT_ENTITY: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"&([a-zA-Z]{2,8});").unwrap());

/// Electron 판의 `decodeEntities` — 이름 여섯과 숫자 참조. 제어 문자 · 대리 · 범위 밖은 빈칸이다.
pub fn decode_entities(text: &str) -> String {
    ENTITY
        .replace_all(text, |c: &regex::Captures| {
            if let Some(named) = c.get(3) {
                return match named.as_str() {
                    "amp" => "&",
                    "lt" => "<",
                    "gt" => ">",
                    "quot" => "\"",
                    "apos" => "'",
                    _ => " ",
                }
                .to_owned();
            }
            let code = match (c.get(1), c.get(2)) {
                (Some(h), _) => u32::from_str_radix(h.as_str(), 16).ok(),
                (_, Some(d)) => d.as_str().parse::<u32>().ok(),
                _ => None,
            };
            match code.filter(|n| *n >= 0x20).and_then(char::from_u32) {
                Some(ch) => ch.to_string(),
                None => " ".to_owned(),
            }
        })
        .into_owned()
}

/// 글 마디의 이름 참조 — 파서가 풀던 흔한 이름을 더 푼다(모르는 이름은 그대로 둔다).
fn decode_text(text: &str) -> String {
    let first = decode_entities(text);
    NAMED_TEXT_ENTITY
        .replace_all(&first, |c: &regex::Captures| {
            let ch = match &c[1] {
                "mdash" => '\u{2014}',
                "ndash" => '\u{2013}',
                "hellip" => '\u{2026}',
                "copy" => '\u{a9}',
                "reg" => '\u{ae}',
                "trade" => '\u{2122}',
                "laquo" => '\u{ab}',
                "raquo" => '\u{bb}',
                "lsquo" => '\u{2018}',
                "rsquo" => '\u{2019}',
                "ldquo" => '\u{201c}',
                "rdquo" => '\u{201d}',
                "bull" => '\u{2022}',
                "middot" => '\u{b7}',
                "times" => '\u{d7}',
                "rarr" => '\u{2192}',
                "larr" => '\u{2190}',
                "deg" => '\u{b0}',
                "euro" => '\u{20ac}',
                _ => return c[0].to_owned(),
            };
            ch.to_string()
        })
        .into_owned()
}

fn is_tag_char(b: u8) -> bool {
    b.is_ascii_alphanumeric() || b == b'-'
}

fn is_space_byte(b: u8) -> bool {
    matches!(b, b' ' | b'\t' | b'\n' | b'\r' | 0x0c)
}

/// 시작 태그 `<name …>` 의 이름 끝과 태그의 끝(`>` 다음 자리) — HTML 토크나이저처럼 따옴표는 `=` 바로 뒤에서만 값을 묶고, 그 안의 `>` 는
/// 태그를 끝내지 않는다. 끝나지 않으면 None(문서 끝까지 태그 안이다).
fn scan_start_tag(src: &[u8], at: usize) -> Option<(usize, usize)> {
    let mut j = at + 1;
    while j < src.len() && !is_space_byte(src[j]) && src[j] != b'/' && src[j] != b'>' {
        j += 1;
    }
    let name_end = j;
    loop {
        while j < src.len() && (is_space_byte(src[j]) || src[j] == b'/') {
            j += 1;
        }
        match src.get(j)? {
            b'>' => return Some((name_end, j + 1)),
            _ => {
                while j < src.len() && !is_space_byte(src[j]) && !matches!(src[j], b'/' | b'>' | b'=') {
                    j += 1;
                }
                while j < src.len() && is_space_byte(src[j]) {
                    j += 1;
                }
                if src.get(j) != Some(&b'=') {
                    continue;
                }
                j += 1;
                while j < src.len() && is_space_byte(src[j]) {
                    j += 1;
                }
                match src.get(j)? {
                    q @ (b'"' | b'\'') => {
                        let close = src[j + 1..].iter().position(|b| b == q)?;
                        j += close + 2;
                    }
                    _ => {
                        while j < src.len() && !is_space_byte(src[j]) && src[j] != b'>' {
                            j += 1;
                        }
                    }
                }
            }
        }
    }
}

/// 엄격한 단일 HTML 시작 태그 조각(`<name attr="val">`)인가 — 비HTML 평문(`<time when label=it's >`)을 가른다.
fn strict_known_start_tag(raw: &[u8]) -> bool {
    if raw.len() < 3 || raw[0] != b'<' || raw[raw.len() - 1] != b'>' || !raw[1].is_ascii_alphabetic() {
        return false;
    }
    let mut j = 2;
    while j < raw.len() && is_tag_char(raw[j]) {
        j += 1;
    }
    let name = String::from_utf8_lossy(&raw[1..j]).to_ascii_lowercase();
    if !HTML_TAGS.contains(&name.as_str()) {
        return false;
    }
    if j < raw.len() && !is_space_byte(raw[j]) && raw[j] != b'>' && raw[j] != b'/' {
        return false;
    }
    let attr_start = |b: u8| b.is_ascii_alphabetic() || b == b'_' || b == b':';
    let attr_char = |b: u8| is_tag_char(b) || b == b'_' || b == b':' || b == b'.';
    while j < raw.len() {
        while j < raw.len() && is_space_byte(raw[j]) {
            j += 1;
        }
        if j >= raw.len() {
            return false;
        }
        match raw[j] {
            b'>' => return j == raw.len() - 1,
            b'/' => {
                j += 1;
                while j < raw.len() && is_space_byte(raw[j]) {
                    j += 1;
                }
                return j == raw.len() - 1 && raw[j] == b'>';
            }
            c if !attr_start(c) => return false,
            _ => {}
        }
        j += 1;
        while j < raw.len() && attr_char(raw[j]) {
            j += 1;
        }
        let after_name = j;
        while j < raw.len() && is_space_byte(raw[j]) {
            j += 1;
        }
        if j < raw.len() && raw[j] == b'=' {
            j += 1;
            while j < raw.len() && is_space_byte(raw[j]) {
                j += 1;
            }
            if j >= raw.len() {
                return false;
            }
            let q = raw[j];
            if q == b'"' || q == b'\'' {
                j += 1;
                while j < raw.len() && raw[j] != q {
                    j += 1;
                }
                if j >= raw.len() {
                    return false;
                }
                j += 1;
            } else {
                let value_start = j;
                while j < raw.len() && !is_space_byte(raw[j]) && raw[j] != b'>' {
                    if matches!(raw[j], b'<' | b'"' | b'\'' | b'=' | b'`') {
                        return false;
                    }
                    j += 1;
                }
                if j == value_start {
                    return false;
                }
            }
        } else if j == after_name && j < raw.len() && raw[j] != b'>' && raw[j] != b'/' {
            return false;
        }
    }
    false
}

fn find_ci(haystack: &str, from: usize, needle: &str) -> Option<usize> {
    haystack.get(from..)?.to_ascii_lowercase().find(needle).map(|i| i + from)
}

/// 이름이 `name` 인 닫는 태그가 `from` 뒤에 있는가(대소문자 무시, 이름 경계까지).
fn has_end_tag(src: &str, from: usize, name: &str) -> bool {
    let needle = format!("</{name}");
    let mut at = from;
    while let Some(found) = find_ci(src, at, &needle) {
        let next = src.as_bytes().get(found + needle.len()).copied();
        if next.is_none_or(|b| !is_tag_char(b)) {
            return true;
        }
        at = found + needle.len();
    }
    false
}

/// HTML 조각 → 평문(줄바꿈은 블록 경계). 결과에는 태그가 하나도 남지 않거나, 남으면 원문 그대로의 평문이다.
pub fn strip_html_to_text(input: &str) -> String {
    let src = input.replace("\r\n", "\n").replace('\r', "\n");
    let bytes = src.as_bytes();
    let mut out = String::new();
    let mut text_from = 0usize;
    let mut i = 0usize;
    let flush = |out: &mut String, from: usize, to: usize| {
        if from < to {
            out.push_str(&decode_text(&src[from..to]));
        }
    };
    while i < bytes.len() {
        if bytes[i] != b'<' {
            i += 1;
            continue;
        }
        let rest = &src[i..];
        if rest.starts_with("<!--") {
            flush(&mut out, text_from, i);
            out.push('\n');
            i = src[i + 4..].find("-->").map_or(bytes.len(), |e| i + 4 + e + 3);
            text_from = i;
            continue;
        }
        if rest.starts_with("<!") || rest.starts_with("<?") {
            flush(&mut out, text_from, i);
            out.push('\n');
            i = src[i..].find('>').map_or(bytes.len(), |e| i + e + 1);
            text_from = i;
            continue;
        }
        if rest.starts_with("</") && bytes.get(i + 2).is_some_and(u8::is_ascii_alphabetic) {
            let Some(end) = src[i..].find('>').map(|e| i + e + 1) else { break };
            flush(&mut out, text_from, i);
            let mut name_end = i + 2;
            while name_end < bytes.len() && is_tag_char(bytes[name_end]) {
                name_end += 1;
            }
            if BLOCK_CLOSE.contains(&src[i + 2..name_end].to_ascii_lowercase().as_str()) {
                out.push('\n');
            }
            i = end;
            text_from = i;
            continue;
        }
        if !bytes.get(i + 1).is_some_and(u8::is_ascii_alphabetic) {
            i += 1;
            continue;
        }
        let Some((name_end, end)) = scan_start_tag(bytes, i) else { break };
        let name = src[i + 1..name_end].to_ascii_lowercase();
        let known = HTML_TAGS.contains(&name.as_str());
        let is_tag = (known && strict_known_start_tag(&bytes[i..end])) || has_end_tag(&src, end, &name);
        if !is_tag {
            i += 1;
            continue;
        }
        flush(&mut out, text_from, i);
        i = end;
        match name.as_str() {
            "script" | "style" => {
                out.push('\n');
                i = find_ci(&src, i, &format!("</{name}")).and_then(|at| src[at..].find('>').map(|e| at + e + 1)).unwrap_or(bytes.len());
            }
            "svg" => {
                out.push(' ');
                i = skip_svg(&src, i);
            }
            _ => {
                if name == "br" || BLOCK_OPEN.contains(&name.as_str()) {
                    out.push('\n');
                }
            }
        }
        text_from = i;
    }
    flush(&mut out, text_from, bytes.len());
    out
}

/// `<svg>` 안을 걷는다 — 겹친 svg 까지 세어 짝이 맞는 닫는 태그 뒤로(없으면 끝까지).
fn skip_svg(src: &str, from: usize) -> usize {
    let lower = src.to_ascii_lowercase();
    let mut depth = 1usize;
    let mut at = from;
    while depth > 0 {
        let open = lower[at..].find("<svg").map(|p| p + at);
        let close = lower[at..].find("</svg").map(|p| p + at);
        match (open, close) {
            (Some(o), Some(c)) if o < c => {
                depth += 1;
                at = o + 4;
            }
            (_, Some(c)) => {
                depth -= 1;
                at = lower[c..].find('>').map_or(src.len(), |e| c + e + 1);
            }
            _ => return src.len(),
        }
    }
    at
}

static SKIP_NOTE_PATTERNS: LazyLock<Vec<Regex>> = LazyLock::new(|| {
    [
        r"(?i)^the chat engine'?s pdf viewer ships liberation sans\b",
        r"(?i)fonts-liberation_[\d.]+\.orig\.tar\.gz",
        r"(?i)^\(additional v?\d+\.\d+\.\d+ release notes were truncated\b",
        r"(?i)^\[?v?\d+\.\d+\.\d+\]?(?:\s*[-\x{2013}\x{2014}(].*)?$",
        r"(?i)^(?:added|changed|changes|fixed|removed|deprecated|security|unreleased|changelog|release notes|what'?s new|highlights):?$",
    ]
    .iter()
    .map(|p| Regex::new(p).unwrap())
    .collect()
});
static RULE: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^[-*_]{3,}$").unwrap());
static HEADING: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^#{1,6}\s+").unwrap());
static QUOTE: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^>\s+").unwrap());
static BULLET: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^(?:[-*\x{2022}+]|\d+[.)])\s+").unwrap());
static LINK: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\[([^\[\]]+)\]\(([^()]+)\)").unwrap());
static CODE: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"`([^`]+)`").unwrap());
static BOLD_STARS: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\*\*([^*]+)\*\*").unwrap());
static BOLD_UNDERSCORES: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"__([^_]+)__").unwrap());

fn normalize_note_length(text: &str) -> String {
    let no_controls: String = text.chars().map(|c| if (c as u32) <= 0x1f || c == '\u{7f}' { ' ' } else { c }).collect();
    let clean = collapse_spaces(&no_controls);
    if utf16_len(&clean) > MAX_RELEASE_NOTE_CHARS {
        let cut = slice_utf16(&clean, MAX_RELEASE_NOTE_CHARS - 1);
        return format!("{}\u{2026}", js_trim_end(&cut));
    }
    clean
}

/// `(^|\s)\*([^*\s][^*\n]{0,240}?)\*(?=\s|[.,;:!?)]|$)` 를 `$1$2` 로 — 앞보기 없이 같은 결과를 낸다(내용에는 `*` 가 없어 닫는 별은 늘 첫 별이다).
fn strip_italics(line: &str) -> String {
    let chars: Vec<char> = line.chars().collect();
    let mut out = String::with_capacity(line.len());
    let mut i = 0usize;
    while i < chars.len() {
        let lead_ok = chars[i] == '*' && (i == 0 || js_space(chars[i - 1]));
        if lead_ok {
            if let Some(close) = italic_close(&chars, i) {
                out.extend(&chars[i + 1..close]);
                i = close + 1;
                continue;
            }
        }
        out.push(chars[i]);
        i += 1;
    }
    out
}

fn italic_close(chars: &[char], star: usize) -> Option<usize> {
    let first = *chars.get(star + 1)?;
    if first == '*' || js_space(first) {
        return None;
    }
    let mut j = star + 2;
    while j < chars.len() && j - (star + 2) <= 240 {
        match chars[j] {
            '*' => {
                let after = chars.get(j + 1).copied();
                let ok = after.is_none_or(|c| js_space(c) || ".,;:!?)".contains(c));
                return ok.then_some(j);
            }
            '\n' => return None,
            _ => j += 1,
        }
    }
    None
}

fn clean_note_line(raw: &str) -> String {
    let sliced = slice_utf16(raw, MAX_RELEASE_NOTE_RAW_LINE_CHARS);
    let line = js_trim(&sliced);
    if line.is_empty() || RULE.is_match(line) {
        return String::new();
    }
    let line = HEADING.replace(line, "");
    let line = QUOTE.replace(&line, "");
    let line = BULLET.replace(&line, "");
    let line = LINK.replace_all(&line, "$1");
    let line = CODE.replace_all(&line, "$1");
    let line = BOLD_STARS.replace_all(&line, "$1");
    let line = BOLD_UNDERSCORES.replace_all(&line, "$1");
    let line = normalize_note_length(&strip_italics(&line));
    if line.is_empty() || SKIP_NOTE_PATTERNS.iter().any(|rx| rx.is_match(&line)) {
        return String::new();
    }
    line
}

/// 피드의 릴리스 노트(글 하나 · 글의 배열 · `{note}` 의 배열)를 평문 항목으로 — 최대 12줄, 겹친 줄은 하나로.
pub fn parse_release_notes(raw: &Value) -> Vec<String> {
    let mut chunks: Vec<String> = Vec::new();
    let mut budget = MAX_RELEASE_NOTES_INPUT_CHARS;
    let mut push = |value: &str| {
        if value.is_empty() || budget == 0 {
            return;
        }
        let piece = slice_utf16(value, budget);
        budget -= utf16_len(&piece);
        chunks.push(piece);
    };
    match raw {
        Value::String(s) => push(s),
        Value::Array(entries) => {
            for entry in entries {
                match entry {
                    Value::String(s) => push(s),
                    Value::Object(o) => {
                        if let Some(Value::String(note)) = o.get("note") {
                            push(note);
                        }
                    }
                    _ => {}
                }
            }
        }
        _ => {}
    }
    let mut items = Vec::new();
    let mut seen = HashSet::new();
    for chunk in chunks {
        for raw_line in strip_html_to_text(&chunk).split('\n') {
            let cleaned = clean_note_line(raw_line);
            if cleaned.is_empty() || !seen.insert(cleaned.clone()) {
                continue;
            }
            items.push(cleaned);
            if items.len() >= MAX_RELEASE_NOTES {
                return items;
            }
        }
    }
    items
}

/// 이미 평문으로 정리돼 저장된 노트 배열의 검증(HTML · 엔티티 · 마크다운을 다시 해석하지 않는다).
pub fn sanitize_plain_notes(raw: &Value) -> Vec<String> {
    let Some(entries) = raw.as_array() else { return Vec::new() };
    let mut items = Vec::new();
    let mut seen = HashSet::new();
    for entry in entries.iter().filter_map(Value::as_str) {
        let clean = normalize_note_length(&slice_utf16(entry, MAX_RELEASE_NOTE_RAW_LINE_CHARS));
        if clean.is_empty() || !seen.insert(clean.clone()) {
            continue;
        }
        items.push(clean);
        if items.len() >= MAX_RELEASE_NOTES {
            break;
        }
    }
    items
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn notes(html: &str) -> Vec<String> {
        parse_release_notes(&json!(html))
    }

    #[test]
    fn markup_becomes_plain_lines() {
        let html = "<h2>v0.4.2</h2><ul><li>Faster <b>startup</b></li><li>Fix &amp; polish</li></ul><p>Thanks<br>all</p>";
        assert_eq!(notes(html), vec!["Faster startup", "Fix & polish", "Thanks", "all"]);
    }

    #[test]
    fn scripts_styles_comments_and_svg_leave_nothing() {
        let html = "<script>alert('x')</script><style>p{}</style><!-- hidden -->Keep<svg><text>svg text</text></svg> this";
        assert_eq!(notes(html), vec!["Keep this"]);
        assert_eq!(notes("<SCRIPT>bad()</SCRIPT>ok"), vec!["ok"]);
        assert_eq!(notes("before<!-- never closed"), vec!["before"]);
    }

    #[test]
    fn tag_shaped_prose_is_kept_as_written() {
        assert_eq!(notes("Use <max and there's a wait >"), vec!["Use <max and there's a wait >"]);
        assert_eq!(notes("<time when label=it's > now"), vec!["<time when label=it's > now"]);
        assert_eq!(notes("ends with <max"), vec!["ends with <max"]);
        assert_eq!(notes("a < b and c > d"), vec!["a < b and c > d"]);
        assert_eq!(notes("<custom>closed custom</custom>"), vec!["closed custom"]);
    }

    #[test]
    fn quoted_attributes_may_hold_angle_brackets() {
        assert_eq!(notes(r#"<a href="https://x" title="a>b">Docs</a> updated"#), vec!["Docs updated"]);
    }

    #[test]
    fn markdown_decoration_and_release_tails_are_dropped() {
        let md = "## What's new\n- **Bold** item with [link](https://x)\n* `code` item\n1. *em* item\n---\n[0.4.2] - 2026-11-20\nFixed:\n";
        assert_eq!(parse_release_notes(&json!(md)), vec!["Bold item with link", "code item", "em item"]);
        let liberation = "The chat engine's PDF viewer ships Liberation Sans fonts";
        assert!(parse_release_notes(&json!(liberation)).is_empty());
    }

    #[test]
    fn italics_need_a_word_boundary_after_the_closing_star() {
        assert_eq!(strip_italics("an *em* word"), "an em word");
        assert_eq!(strip_italics("*em*, then"), "em, then");
        assert_eq!(strip_italics("2*3*4"), "2*3*4");
        assert_eq!(strip_italics("*a*b"), "*a*b");
    }

    #[test]
    fn notes_are_deduplicated_capped_and_shortened() {
        let many: Vec<String> = (0..20).map(|i| format!("<li>item {i}</li>")).collect();
        assert_eq!(notes(&many.join("")).len(), MAX_RELEASE_NOTES);
        assert_eq!(notes("<li>same</li><li>same</li>"), vec!["same"]);
        let long = notes(&"x".repeat(500));
        assert_eq!(utf16_len(&long[0]), MAX_RELEASE_NOTE_CHARS);
        assert!(long[0].ends_with('\u{2026}'));
    }

    #[test]
    fn entities_decode_safely() {
        assert_eq!(decode_entities("&lt;b&gt; &#x41;&#66; &#1; &#xD800;"), "<b> AB    ");
        assert_eq!(notes("a&mdash;b &hellip; &unknown;"), vec!["a\u{2014}b \u{2026} &unknown;"]);
    }

    #[test]
    fn arrays_of_strings_or_note_objects_are_read() {
        let raw = json!([{"version": "0.4.2", "note": "<p>One</p>"}, "Two", 3, {"note": 4}]);
        assert_eq!(parse_release_notes(&raw), vec!["One", "Two"]);
        assert!(parse_release_notes(&json!(null)).is_empty());
    }

    #[test]
    fn stored_plain_notes_are_not_reparsed() {
        let raw = json!(["<b>kept literally</b>", "  spaced   out ", "spaced out", 5]);
        assert_eq!(sanitize_plain_notes(&raw), vec!["<b>kept literally</b>", "spaced out"]);
        assert!(sanitize_plain_notes(&json!("not an array")).is_empty());
    }
}
