//! 글 접기 — 색이 든 조각을 칸 폭에 맞춰 줄로 접는다(낱말 단위, 넘치는 낱말은 글자로 끊는다). 대화의 줄 수를 정확히 알아야
//! 스크롤이 맞으므로 위젯의 접기에 맡기지 않고 여기서 접은 줄을 그대로 그린다. 답 본문은 가벼운 마크다운으로 읽는다.

use ratatui::style::{Color, Modifier, Style};
use ratatui::text::{Line, Span};
use unicode_width::UnicodeWidthChar;

use crate::style::{ACCENT, DIM, FAINT, INK, MUTED, PANEL, Rgb, TEXT};

pub fn rgb(c: Rgb) -> Color {
    Color::Rgb(c.0, c.1, c.2)
}

pub fn fg(c: Rgb) -> Style {
    Style::default().fg(rgb(c))
}

pub fn bold(c: Rgb) -> Style {
    fg(c).add_modifier(Modifier::BOLD)
}

fn char_width(c: char) -> usize {
    if c == '\t' { 4 } else { c.width().unwrap_or(0) }
}

pub fn width_of(text: &str) -> usize {
    text.chars().map(char_width).sum()
}

type Cell = (char, Style);

fn runs_to_line(cells: &[Cell]) -> Line<'static> {
    let mut spans: Vec<Span<'static>> = Vec::new();
    let mut current = String::new();
    let mut style: Option<Style> = None;
    for (c, s) in cells {
        if style != Some(*s) && !current.is_empty() {
            spans.push(Span::styled(std::mem::take(&mut current), style.unwrap_or_default()));
        }
        style = Some(*s);
        if *c == '\t' { current.push_str("    ") } else { current.push(*c) }
    }
    if !current.is_empty() {
        spans.push(Span::styled(current, style.unwrap_or_default()));
    }
    Line::from(spans)
}

/// 조각들을 `width` 칸으로 접는다. 둘째 줄부터는 `hang` 칸 들여 쓴다(목록의 매달린 들여쓰기).
pub fn wrap(spans: &[(String, Style)], width: usize, hang: usize) -> Vec<Line<'static>> {
    let width = width.max(1);
    let hang = hang.min(width.saturating_sub(1));
    let cells: Vec<Cell> = spans.iter().flat_map(|(text, style)| text.chars().map(move |c| (c, *style))).collect();
    let mut out = Vec::new();
    for logical in cells.split(|(c, _)| *c == '\n') {
        out.extend(wrap_line(logical, width, hang));
    }
    out
}

fn wrap_line(cells: &[Cell], width: usize, hang: usize) -> Vec<Line<'static>> {
    let mut tokens: Vec<&[Cell]> = Vec::new();
    let mut start = 0;
    for i in 1..=cells.len() {
        let boundary = i == cells.len() || cells[i].0.is_whitespace() != cells[i - 1].0.is_whitespace();
        if boundary {
            tokens.push(&cells[start..i]);
            start = i;
        }
    }
    let mut lines: Vec<Line<'static>> = Vec::new();
    let mut current: Vec<Cell> = Vec::new();
    let mut used = 0usize;
    let mut first = true;
    let pad = |cells: &mut Vec<Cell>| cells.extend(std::iter::repeat_n((' ', Style::default()), hang));
    let flush = |current: &mut Vec<Cell>, used: &mut usize, first: &mut bool, lines: &mut Vec<Line<'static>>| {
        while current.last().is_some_and(|(c, _)| *c == ' ') && current.len() > hang {
            current.pop();
        }
        lines.push(runs_to_line(current));
        current.clear();
        *first = false;
        pad(current);
        *used = hang;
    };
    for token in tokens {
        let token_width: usize = token.iter().map(|(c, _)| char_width(*c)).sum();
        let space = token.first().is_some_and(|(c, _)| c.is_whitespace());
        if space {
            if !first && used == hang {
                continue;
            }
            if used + token_width <= width {
                current.extend_from_slice(token);
                used += token_width;
            } else {
                flush(&mut current, &mut used, &mut first, &mut lines);
            }
            continue;
        }
        if used + token_width <= width {
            current.extend_from_slice(token);
            used += token_width;
        } else if token_width <= width - hang && used > hang {
            flush(&mut current, &mut used, &mut first, &mut lines);
            current.extend_from_slice(token);
            used += token_width;
        } else {
            for cell in token {
                let w = char_width(cell.0);
                if used + w > width && used > hang {
                    flush(&mut current, &mut used, &mut first, &mut lines);
                }
                current.push(*cell);
                used += w;
            }
        }
    }
    if !current.is_empty() || lines.is_empty() {
        lines.push(runs_to_line(&current));
    }
    lines
}

/// 한 줄 글을 접는다(한 가지 색).
pub fn plain(text: &str, style: Style, width: usize) -> Vec<Line<'static>> {
    wrap(&[(text.to_string(), style)], width, 0)
}

/// 줄 안의 `**굵게**` · `` `코드` `` 를 조각으로.
fn inline(text: &str, base: Style) -> Vec<(String, Style)> {
    let code = fg(ACCENT);
    let mut out: Vec<(String, Style)> = Vec::new();
    let mut rest = text;
    while !rest.is_empty() {
        let next_code = rest.find('`');
        let next_bold = rest.find("**");
        match (next_code, next_bold) {
            (Some(c), b) if b.is_none_or(|b| c < b) => {
                if let Some(end) = rest[c + 1..].find('`') {
                    out.push((rest[..c].to_string(), base));
                    out.push((rest[c + 1..c + 1 + end].to_string(), code));
                    rest = &rest[c + 2 + end..];
                    continue;
                }
                out.push((rest.to_string(), base));
                break;
            }
            (_, Some(b)) => {
                if let Some(end) = rest[b + 2..].find("**") {
                    out.push((rest[..b].to_string(), base));
                    out.push((rest[b + 2..b + 2 + end].to_string(), base.add_modifier(Modifier::BOLD)));
                    rest = &rest[b + 4 + end..];
                    continue;
                }
                out.push((rest.to_string(), base));
                break;
            }
            _ => {
                out.push((rest.to_string(), base));
                break;
            }
        }
    }
    out.retain(|(t, _)| !t.is_empty());
    out
}

/// 답 본문(마크다운) → 줄들 — 머리글은 흰 굵은 글, 목록은 매달린 들여쓰기, 코드 울타리는 판 색, 인용은 흐린 막대.
pub fn markdown(text: &str, width: usize) -> Vec<Line<'static>> {
    let base = fg(TEXT);
    let mut out = Vec::new();
    let mut fenced = false;
    for raw in text.lines() {
        let trimmed = raw.trim_start();
        if trimmed.starts_with("```") || trimmed.starts_with("~~~") {
            fenced = !fenced;
            continue;
        }
        if fenced {
            let style = fg(MUTED).bg(rgb(PANEL));
            out.extend(wrap(&[(format!("  {raw}"), style)], width, 2));
            continue;
        }
        if trimmed.is_empty() {
            out.push(Line::from(""));
            continue;
        }
        let hashes = trimmed.chars().take_while(|c| *c == '#').count();
        if (1..=6).contains(&hashes) && trimmed[hashes..].starts_with(' ') {
            out.extend(wrap(&inline(trimmed[hashes..].trim(), bold(INK)), width, 0));
            continue;
        }
        if trimmed.chars().all(|c| c == '-' || c == '*' || c == '_') && trimmed.chars().count() >= 3 {
            out.push(Line::from(Span::styled("─".repeat(width.min(40)), fg(FAINT))));
            continue;
        }
        let indent = raw.chars().take_while(|c| *c == ' ').count().min(8);
        if let Some(rest) = trimmed.strip_prefix("> ").or_else(|| trimmed.strip_prefix('>')) {
            let mut spans = vec![("▎ ".to_string(), fg(FAINT))];
            spans.extend(inline(rest, fg(DIM)));
            out.extend(wrap(&spans, width, 2));
            continue;
        }
        let bullet = ["- ", "* ", "+ "].iter().find_map(|b| trimmed.strip_prefix(b));
        if let Some(rest) = bullet {
            let mut spans = vec![(format!("{}• ", " ".repeat(indent)), fg(ACCENT))];
            spans.extend(inline(rest, base));
            out.extend(wrap(&spans, width, indent + 2));
            continue;
        }
        let digits = trimmed.chars().take_while(char::is_ascii_digit).count();
        if digits > 0 && digits < 4 && trimmed[digits..].starts_with(". ") {
            let number = &trimmed[..digits + 2];
            let mut spans = vec![(format!("{}{number}", " ".repeat(indent)), fg(MUTED))];
            spans.extend(inline(&trimmed[digits + 2..], base));
            out.extend(wrap(&spans, width, indent + number.chars().count()));
            continue;
        }
        let mut spans = Vec::new();
        if indent > 0 {
            spans.push((" ".repeat(indent), base));
        }
        spans.extend(inline(trimmed, base));
        out.extend(wrap(&spans, width, indent));
    }
    out
}

/// 줄의 글자만(시험용).
#[cfg(test)]
pub fn line_text(line: &Line<'_>) -> String {
    line.spans.iter().map(|s| s.content.as_ref()).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn texts(lines: &[Line<'_>]) -> Vec<String> {
        lines.iter().map(line_text).collect()
    }

    #[test]
    fn wraps_words_and_breaks_long_ones() {
        let lines = plain("the quick brown fox", Style::default(), 10);
        assert_eq!(texts(&lines), vec!["the quick", "brown fox"]);
        let long = plain("abcdefghijkl", Style::default(), 5);
        assert_eq!(texts(&long), vec!["abcde", "fghij", "kl"]);
        assert_eq!(texts(&plain("a\nb", Style::default(), 5)), vec!["a", "b"]);
        assert_eq!(texts(&plain("", Style::default(), 5)), vec![""]);
    }

    #[test]
    fn hanging_indent_for_lists() {
        let lines = markdown("- one two three four", 10);
        assert_eq!(texts(&lines), vec!["• one two", "  three", "  four"]);
    }

    #[test]
    fn markdown_headings_code_and_inline() {
        let lines = markdown("# Title\nUse `cargo` **now**\n```\nfn x() {}\n```", 40);
        assert_eq!(texts(&lines), vec!["Title", "Use cargo now", "  fn x() {}"]);
        assert!(lines[0].spans[0].style.add_modifier.contains(Modifier::BOLD));
    }

    #[test]
    fn wide_characters_count_two_cells() {
        assert_eq!(width_of("가나"), 4);
        assert_eq!(texts(&plain("가나다라", Style::default(), 5)), vec!["가나", "다라"]);
    }
}
