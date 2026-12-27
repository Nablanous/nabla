//! 화면 파일(`frontend/dist`) — 미리 굽은 Brotli(`.br`)는 받는 클라이언트에 `Content-Encoding: br` 로, 받지 않으면 풀어서 보낸다(엔진 서버
//! `runtime/apps/server/src/http.ts` 와 같은 규칙). 없는 경로는 문서 요청(페이지 이동)이면 `index.html`(SPA fallback), 확장자가 자산인
//! 경로면 404 다 — 자바스크립트 자리에 HTML 을 내지 않는다.
//!
//! 보내는 파일은 원본이든 `.br` 짝이든 한 길(`open_asset` → `safepath::open_regular_file_inside`)로 연다 — 이름은 `join_inside` 의 규칙을 지나야 하고,
//! 링크 · 재해석 지점이 아닌 보통 파일만 링크를 따라가지 않게 열며, **연 핸들이 화면 폴더 안**이어야 한다(Windows 는 핸들의 최종 경로, Linux 는
//! 쥔 폴더 아래로 가두는 `openat2`). 이름을 잰 뒤 부모 폴더가 접합점으로 바뀌어도, `x.js.br` 이 폴더 밖을 가리켜도 밖의 파일을 내지 않는다.
//! 가두는 열기가 없는 시스템(그 밖의 POSIX · `openat2` 를 쓸 수 없는 Linux)에서는 어떤 화면 파일도 내지 않는다. 읽기는 그 핸들에서 한다.
//!
//! 응답의 꼴은 백엔드의 미리 압축 층(`backend/static_ui.py` 의 `_Precompressed`, D685 M3)과 같다. 크기 표(`PRECOMPRESS_META`)는 어떤 이름으로도
//! 내지 않는다. 머리는 연 파일의 크기 · 시각에서 낸다 — `HEAD` 와 조건부 요청(`If-None-Match` · `If-Modified-Since` → 304)은 파일을 읽지도 풀지도
//! 않고, 푼 크기는 크기 표에서 읽는다(표에 없거나 표의 `.br` 크기가 지금 파일과 다르면 `Content-Length` 없이 흘린다). 몸은 `CHUNK` 씩 흘리고 범위
//! 요청은 받지 않는다(`Accept-Ranges: none`). HTML 에는 검증자를 달지 않는다 — 판이 바뀌어도 크기 · 시각이 같을 수 있다(엔진 서버와 같다).

use std::collections::HashMap;
use std::fs::{File, Metadata};
use std::io::{self, Read};
use std::path::{Path, PathBuf};
use std::time::UNIX_EPOCH;

use axum::body::{Body, Bytes};
use axum::extract::{Request, State};
use axum::http::{HeaderMap, HeaderValue, Method, StatusCode, header};
use axum::response::{IntoResponse, Response};
use futures_util::{Stream, StreamExt};
use httpdate::HttpDate;
use nabla_core::safepath::{self, FileId};
use serde_json::Value;

use crate::AppState;

const ASSETS_CACHE: &str = "public, max-age=31536000, immutable";
const PAGE_CACHE: &str = "no-cache";
/// 미리 압축이 화면 뿌리에 쓰는 크기 표 — `{"schema": 1, "files": {"<원래 경로>": [<.br 바이트>, <푼 바이트>]}}`.
/// 이름은 `desktop/scripts/lib.mjs` · `backend/static_ui.py` 의 `PRECOMPRESS_META` 와 같다.
pub const PRECOMPRESS_META: &str = ".nabla-br-meta.json";
const CHUNK: usize = 128 * 1024;
/// 10000-01-01T00:00:00Z — httpdate 는 1970 앞과 이 뒤의 시각에서 panic 하므로, 그런 시각의 파일은 1970-01-01 로 적는다.
const HTTP_DATE_END_SECS: u64 = 253_402_300_800;
const ASSET_EXTENSIONS: [&str; 21] = [
    "js",
    "mjs",
    "cjs",
    "css",
    "map",
    "wasm",
    "json",
    "webmanifest",
    "png",
    "jpg",
    "jpeg",
    "gif",
    "webp",
    "avif",
    "svg",
    "ico",
    "woff",
    "woff2",
    "ttf",
    "otf",
    "br",
];

fn content_type(path: &str) -> &'static str {
    match path.rsplit('.').next().unwrap_or("").to_ascii_lowercase().as_str() {
        "html" | "htm" => "text/html; charset=utf-8",
        "js" | "mjs" | "cjs" => "text/javascript",
        "css" => "text/css",
        "json" | "map" => "application/json",
        "webmanifest" => "application/manifest+json",
        "svg" => "image/svg+xml",
        "png" => "image/png",
        "jpg" | "jpeg" => "image/jpeg",
        "gif" => "image/gif",
        "webp" => "image/webp",
        "avif" => "image/avif",
        "ico" => "image/x-icon",
        "woff" => "font/woff",
        "woff2" => "font/woff2",
        "ttf" => "font/ttf",
        "otf" => "font/otf",
        "wasm" => "application/wasm",
        "txt" => "text/plain; charset=utf-8",
        _ => "application/octet-stream",
    }
}

/// `Accept-Encoding` 이 `br` 을(이름으로든 `*` 로든) 양의 q 값으로 받는가.
pub fn accepts_brotli(header: Option<&str>) -> bool {
    let mut wildcard = false;
    for part in header.unwrap_or("").split(',') {
        let mut fields = part.split(';').map(|v| v.trim().to_ascii_lowercase());
        let name = fields.next().unwrap_or_default();
        let q = fields.find(|p| p.starts_with("q="));
        let accepted = q.is_none_or(|q| q[2..].parse::<f64>().is_ok_and(|v| v > 0.0));
        if name == "br" {
            return accepted;
        }
        if name == "*" {
            wildcard = accepted;
        }
    }
    wildcard
}

/// 페이지 이동인가 — 문서를 원하는 요청(스크립트 · 스타일 · fetch 가 아니다).
fn is_document_request(headers: &HeaderMap) -> bool {
    if let Some(dest) = headers.get("sec-fetch-dest").and_then(|v| v.to_str().ok()) {
        return dest.eq_ignore_ascii_case("document") || dest.eq_ignore_ascii_case("iframe");
    }
    headers.get(header::ACCEPT).and_then(|v| v.to_str().ok()).is_some_and(|a| a.to_ascii_lowercase().contains("text/html"))
}

/// 이미 압축된 꼴(그림 · `woff2`)이라 `.br` 짝을 먼저 찾을 까닭이 없는가 - 이 꼴은 원래 이름을 먼저 연다(없으면 그때 `.br` 을 본다).
fn already_compressed(rel: &str) -> bool {
    let last = rel.rsplit('/').next().unwrap_or("");
    last.rsplit_once('.').is_some_and(|(_, ext)| {
        matches!(ext.to_ascii_lowercase().as_str(), "woff2" | "png" | "ico" | "webp" | "jpg" | "jpeg" | "gif" | "avif")
    })
}

fn has_asset_extension(rel: &str) -> bool {
    let last = rel.rsplit('/').next().unwrap_or("");
    last.rsplit_once('.').is_some_and(|(_, ext)| ASSET_EXTENSIONS.contains(&ext.to_ascii_lowercase().as_str()))
}

fn percent_decode(path: &str) -> Option<String> {
    let bytes = path.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0;
    while i < bytes.len() {
        if bytes[i] == b'%' {
            let hex = std::str::from_utf8(bytes.get(i + 1..i + 3)?).ok()?;
            out.push(u8::from_str_radix(hex, 16).ok()?);
            i += 3;
        } else {
            out.push(bytes[i]);
            i += 1;
        }
    }
    String::from_utf8(out).ok()
}

/// 어떤 꼴로 적었든(대소문자 · `.` · `..` · 역슬래시 · 끝의 점이나 공백 · `:` 대체 스트림) 크기 표를 가리키는 경로인가 — `backend/static_ui.py` 의
/// `_names_the_size_table` 과 같은 규칙이다.
fn names_the_size_table(path: &str) -> bool {
    let mut kept = Vec::new();
    for part in path.split(['/', '\\']) {
        match part {
            "" | "." => {}
            ".." => {
                kept.pop();
            }
            name => kept.push(name),
        }
    }
    let last = kept.last().map_or("", |name| name.split_once(':').map_or(*name, |(stem, _)| stem));
    last.trim_end_matches(['.', ' ']).to_lowercase() == PRECOMPRESS_META
}

/// 화면 폴더 안의 보통 파일 하나를 연다 — 폴더 밖(연 핸들 기준) · 링크 · 재해석 지점 · 보통 파일이 아닌 것은 없는 것(None)이다.
fn open_asset(dist: &Path, rel: &str) -> Option<File> {
    safepath::open_regular_file_inside(dist, rel).ok()
}

/// 크기 표 — 원래 경로마다 (`.br` 바이트, 푼 바이트), 그 표가 있는 화면 폴더, 데몬이 설 때 읽은 표 파일의 정체. 없거나 꼴이 틀리면 빈 표다.
#[derive(Debug, Default)]
pub(crate) struct SizeTable {
    sizes: HashMap<String, (u64, u64)>,
    dist: Option<PathBuf>,
    file: Option<FileId>,
}

impl SizeTable {
    /// 화면 폴더의 크기 표를 다른 화면 파일과 같은 길(`open_asset`)로 연다 — 데몬이 설 때 한 번 읽는다.
    pub(crate) fn read(dist: &Path) -> SizeTable {
        let mut table = SizeTable { dist: Some(dist.to_path_buf()), ..SizeTable::default() };
        if let Some(mut opened) = open_asset(dist, PRECOMPRESS_META) {
            let mut text = String::new();
            if opened.read_to_string(&mut text).is_ok() {
                table.sizes = SizeTable::parse(&text);
            }
            table.file = safepath::file_id(&opened).ok();
        }
        table
    }

    fn parse(text: &str) -> HashMap<String, (u64, u64)> {
        let doc: Value = serde_json::from_str(text).unwrap_or(Value::Null);
        let files = if doc["schema"].as_u64() == Some(1) { doc["files"].as_object() } else { None };
        let entries = files.into_iter().flatten().filter_map(|(rel, pair)| match pair.as_array()?.as_slice() {
            [stored, raw] => Some((rel.clone(), (stored.as_u64()?, raw.as_u64()?))),
            _ => None,
        });
        entries.collect()
    }

    /// 연 파일이 크기 표인가 — 이름이 아니라 정체로 잰다. 이름 규칙(`names_the_size_table`)을 비켜 가는 별명(NTFS 의 8.3 짧은 이름 · 하드 링크)도
    /// 같은 파일이다. 데몬이 설 때 읽은 표와, 지금 그 이름에 있는 표(그 뒤에 새로 쓰거나 바꿔 넣었을 수 있다)를 둘 다 맞댄다. 파일 정체를 못 읽으면
    /// 닫힌 쪽(표로 간주 → 404)으로 처리한다.
    fn is_this_file(&self, opened: &File) -> bool {
        let Ok(id) = safepath::file_id(opened) else { return true };
        if self.file == Some(id) {
            return true;
        }
        let Some(now) = self.dist.as_deref().and_then(|dist| open_asset(dist, PRECOMPRESS_META)) else {
            return false;
        };
        match safepath::file_id(&now) {
            Ok(current) => current == id,
            Err(_) => true,
        }
    }

    /// `.br` 이 지금 `stored` 바이트일 때 푼 길이 — 표의 `.br` 크기가 다르면(다른 굽기의 표) 모른다.
    fn decoded_len(&self, rel: &str, stored: u64) -> Option<u64> {
        self.sizes.get(rel).and_then(|&(size, raw)| (size == stored).then_some(raw))
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Form {
    /// 파일의 바이트 그대로
    Plain,
    /// `.br` 의 바이트 그대로, `Content-Encoding: br`
    Brotli,
    /// `.br` 을 풀어 흘린 바이트
    Decoded,
}

/// 연 파일의 크기 · 시각에서 낸 약한 검증자 — `.br` 을 그대로 내는 표현은 `-br` 을 붙여 푼 표현과 가른다(`static_ui.py` 와 같은 꼴).
struct Validators {
    opaque: String,
    modified: HttpDate,
}

impl Validators {
    fn of(meta: &Metadata, form: Form) -> Validators {
        let since = meta
            .modified()
            .ok()
            .and_then(|at| at.duration_since(UNIX_EPOCH).ok())
            .filter(|since| since.as_secs() < HTTP_DATE_END_SECS)
            .unwrap_or_default();
        let suffix = if form == Form::Brotli { "-br" } else { "" };
        Validators { opaque: format!("{:x}-{:x}{suffix}", meta.len(), since.as_nanos()), modified: HttpDate::from(UNIX_EPOCH + since) }
    }

    /// 조건부 요청이 이 표현을 이미 가졌는가(RFC 9110 §13.1.2 · §13.1.3, `backend/gzip_middleware.py` 의 `_is_not_modified` 와 같은 판정) —
    /// `If-None-Match` 가 있으면 그것만 본다(`*` 또는 약한 비교). 없으면 하나뿐인 `If-Modified-Since` 가 파일 시각과 같거나 늦을 때다.
    fn unchanged(&self, req: &HeaderMap) -> bool {
        if req.contains_key(header::IF_NONE_MATCH) {
            return req.get_all(header::IF_NONE_MATCH).iter().any(|value| {
                let line = String::from_utf8_lossy(value.as_bytes());
                line.trim() == "*" || quoted(&line).contains(&self.opaque.as_str())
            });
        }
        let mut since = req.get_all(header::IF_MODIFIED_SINCE).iter();
        match (since.next(), since.next()) {
            (Some(date), None) => date.to_str().ok().and_then(|d| d.parse::<HttpDate>().ok()).is_some_and(|date| date >= self.modified),
            _ => false,
        }
    }
}

/// 머리 값의 따옴표 안 글들(`W/"a", "b"` → `a` · `b`) — 닫히지 않은 따옴표는 세지 않는다.
fn quoted(mut rest: &str) -> Vec<&str> {
    let mut out = Vec::new();
    while let Some((_, open)) = rest.split_once('"') {
        let Some((tag, after)) = open.split_once('"') else { break };
        out.push(tag);
        rest = after;
    }
    out
}

fn text_value(text: String) -> HeaderValue {
    HeaderValue::try_from(text).expect("hex digits, dashes and an HTTP date are a valid header value")
}

fn read_some(reader: &mut impl Read, buf: &mut [u8]) -> io::Result<usize> {
    loop {
        match reader.read(buf) {
            Err(err) if err.kind() == io::ErrorKind::Interrupted => {}
            read => return read,
        }
    }
}

/// 흘려 보내는 몸의 근원 — 끝이라고 보기 전에 정말 더 나올 바이트가 없는지 스스로 잰다.
trait Source: Read + Send + 'static {
    fn drained(&mut self) -> io::Result<bool>;
}

impl<R: Read + Send + 'static> Source for io::Take<R> {
    fn drained(&mut self) -> io::Result<bool> {
        Ok(read_some(self, &mut [0; 1])? == 0)
    }
}

/// `brotli_decompressor` 는 끝난 흐름 뒤의 바이트를 두 갈래로 놓친다. 버퍼에 남은 것은 그다음 읽기에서야 오류로 알리고, 흐름이 입력 버퍼의 경계에서
/// 끝나면 밑의 파일에 남은 것은 아예 읽지 않는다. 그래서 해독기를 두 번 읽고, 그 밑의 파일도 한 번 읽는다.
impl<R: Read + Send + 'static> Source for brotli_decompressor::Decompressor<R> {
    fn drained(&mut self) -> io::Result<bool> {
        let mut probe = [0; 1];
        Ok(read_some(self, &mut probe)? == 0 && read_some(self, &mut probe)? == 0 && read_some(self.get_mut(), &mut probe)? == 0)
    }
}

/// `source` 를 `CHUNK` 씩 블로킹 스레드에서 읽어 흘린다. 끝이라고 보기 전에는(0 바이트를 읽었거나 알린 `length` 에 닿은 조각이면) 그 조각을 내기 전에
/// 정말 끝인지 잰다(`Source::drained`) — hyper 는 `Content-Length` 에 닿으면 몸을 더 읽지 않고 응답을 완성된 것으로 끝내므로, 그 뒤의 바이트나
/// 뒤늦은 오류는 거기서만 잡힌다. `length` 와 다르게 끝나는 흐름은 오류로 끊는다. 끊긴 응답은 받는 쪽이 잘린 것으로 안다.
fn chunks<S: Source>(source: S, length: Option<u64>) -> impl Stream<Item = io::Result<Bytes>> + Send + 'static {
    futures_util::stream::try_unfold((source, 0u64), move |(mut source, sent)| async move {
        let (source, chunk, sent) = tokio::task::spawn_blocking(move || {
            let mut buf = vec![0; CHUNK];
            let n = read_some(&mut source, &mut buf)?;
            buf.truncate(n);
            let sent = sent + n as u64;
            let last = n == 0 || length == Some(sent);
            if length.is_some_and(|announced| sent > announced) || (last && !source.drained()?) {
                return Err(io::Error::new(io::ErrorKind::InvalidData, "the asset holds more bytes than its response announced"));
            }
            if n == 0 && length.is_some_and(|announced| sent < announced) {
                return Err(io::Error::new(io::ErrorKind::UnexpectedEof, "the asset holds fewer bytes than its response announced"));
            }
            Ok::<_, io::Error>((source, buf, sent))
        })
        .await
        .map_err(io::Error::other)??;
        Ok((!chunk.is_empty()).then(|| (Bytes::from(chunk), (source, sent))))
    })
}

/// 몸 없는 응답(HEAD · 304)의 몸 — 길이를 정하지 않은 빈 흐름이다. 길이가 0 으로 정해진 몸이면 axum 이 `content-length: 0` 을 붙이는데, 그 값은
/// 이 표현의 길이가 아니다(RFC 9110 §8.6).
fn no_body() -> Body {
    Body::from_stream(futures_util::stream::empty::<io::Result<Bytes>>())
}

/// 낼 파일 하나 - 연 핸들, 그 메타데이터, 응답이 말하는 경로(`.br` 짝이면 원래 경로), 꼴.
struct Picked {
    file: File,
    meta: Metadata,
    logical: String,
    form: Form,
}

/// 요청 경로의 파일을 고른다(블로킹 - `spawn_blocking` 안에서 부른다). `br` 을 받는 클라이언트는 압축이 되는 꼴이면 `.br` 짝을 먼저 연다(있으면 원래
/// 이름은 열지 않는다). 그 밖에는 원래 이름이 먼저이고 없을 때만 `.br` 짝이다(받지 않으면 풀어 낸다). 둘 다 없으면 문서 요청만 `index.html` 이다.
fn choose(dist: &Path, rel: &str, brotli: bool, document: bool) -> Option<(File, String, Form)> {
    let sidecar = format!("{rel}.br");
    if brotli && !already_compressed(rel) {
        if let Some(br) = open_asset(dist, &sidecar) {
            return Some((br, rel.to_owned(), Form::Brotli));
        }
        if let Some(file) = open_asset(dist, rel) {
            return Some((file, rel.to_owned(), Form::Plain));
        }
    } else {
        if let Some(file) = open_asset(dist, rel) {
            return Some((file, rel.to_owned(), Form::Plain));
        }
        if let Some(br) = open_asset(dist, &sidecar) {
            return Some((br, rel.to_owned(), if brotli { Form::Brotli } else { Form::Decoded }));
        }
    }
    if has_asset_extension(rel) || !document {
        return None;
    }
    open_asset(dist, "index.html").map(|index| (index, "index.html".to_owned(), Form::Plain))
}

/// 고른 파일이 크기 표의 별명이 아니면 그 메타데이터와 함께 돌려준다(블로킹). 별명 · 메타데이터를 못 읽은 파일은 없는 것이다(404).
fn pick(dist: &Path, rel: &str, brotli: bool, document: bool, table: &SizeTable) -> Option<Picked> {
    let (file, logical, form) = choose(dist, rel, brotli, document)?;
    if table.is_this_file(&file) {
        return None;
    }
    let meta = file.metadata().ok()?;
    Some(Picked { file, meta, logical, form })
}

/// 연 파일 하나의 응답. 304 의 머리는 앞의 다섯(Vary · nosniff · Cache-Control · 검증자 둘)뿐이다 — 백엔드의 `_filter_304_headers` 가 남기는
/// 꼴(RFC 9110 §15.4.5)에 nosniff 만 더했다. Accept-Ranges · Content-Type · Content-Length 는 백엔드처럼 304 에 싣지 않는다.
async fn respond(picked: Picked, req: &HeaderMap, head: bool, table: &SizeTable) -> Response {
    let Picked { file, meta, logical, form } = picked;
    let logical = logical.as_str();
    let kind = content_type(logical);
    let mut headers = HeaderMap::new();
    headers.insert(header::VARY, HeaderValue::from_static("Accept-Encoding"));
    headers.insert(header::X_CONTENT_TYPE_OPTIONS, HeaderValue::from_static("nosniff"));
    let cache = if logical.starts_with("assets/") { ASSETS_CACHE } else { PAGE_CACHE };
    headers.insert(header::CACHE_CONTROL, HeaderValue::from_static(cache));
    if !kind.starts_with("text/html") {
        let validators = Validators::of(&meta, form);
        headers.insert(header::ETAG, text_value(format!("W/\"{}\"", validators.opaque)));
        headers.insert(header::LAST_MODIFIED, text_value(validators.modified.to_string()));
        if validators.unchanged(req) {
            return (StatusCode::NOT_MODIFIED, headers, no_body()).into_response();
        }
    }
    headers.insert(header::CONTENT_TYPE, HeaderValue::from_static(kind));
    headers.insert(header::ACCEPT_RANGES, HeaderValue::from_static("none"));
    if form == Form::Brotli {
        headers.insert(header::CONTENT_ENCODING, HeaderValue::from_static("br"));
    }
    let length = if form == Form::Decoded { table.decoded_len(logical, meta.len()) } else { Some(meta.len()) };
    if let Some(n) = length {
        headers.insert(header::CONTENT_LENGTH, HeaderValue::from(n));
    }
    if head {
        return (headers, no_body()).into_response();
    }
    let body = if form == Form::Decoded {
        // 첫 조각이 나오기 전에는 머리를 보내지 않았다 — 풀리지 않는 `.br` 은 200 대신 500 이다
        let mut decoded = Box::pin(chunks(brotli_decompressor::Decompressor::new(file, CHUNK), length));
        let first = match decoded.next().await {
            Some(Err(_)) => {
                let nosniff = [(header::X_CONTENT_TYPE_OPTIONS, "nosniff")];
                return (StatusCode::INTERNAL_SERVER_ERROR, nosniff, "the precompressed asset is damaged").into_response();
            }
            first => first,
        };
        Body::from_stream(futures_util::stream::iter(first).chain(decoded))
    } else {
        Body::from_stream(chunks(file.take(meta.len()), length))
    };
    (headers, body).into_response()
}

pub async fn serve(State(state): State<AppState>, req: Request) -> Response {
    let Some(dist) = state.config().frontend_dist.clone() else { return StatusCode::NOT_FOUND.into_response() };
    let (parts, _) = req.into_parts();
    if !matches!(parts.method, Method::GET | Method::HEAD) {
        return StatusCode::METHOD_NOT_ALLOWED.into_response();
    }
    let head = parts.method == Method::HEAD;
    let Some(decoded) = percent_decode(parts.uri.path()) else { return StatusCode::NOT_FOUND.into_response() };
    if names_the_size_table(&decoded) {
        return StatusCode::NOT_FOUND.into_response();
    }
    let rel = decoded.trim_start_matches('/');
    let rel = if rel.is_empty() || rel.ends_with('/') { format!("{rel}index.html") } else { rel.to_owned() };
    let asked = &parts.headers;
    let brotli = accepts_brotli(asked.get(header::ACCEPT_ENCODING).and_then(|v| v.to_str().ok()));
    let document = is_document_request(asked);
    // 파일 열기 · 정체 확인은 블로킹 호출이다 - 비동기 일꾼을 막지 않게 블로킹 스레드에서 한다
    let lookup = state.clone();
    let picked = tokio::task::spawn_blocking(move || pick(&dist, &rel, brotli, document, &lookup.0.size_table)).await;
    match picked {
        Ok(Some(picked)) => respond(picked, asked, head, &state.0.size_table).await,
        _ => StatusCode::NOT_FOUND.into_response(),
    }
}

#[cfg(test)]
mod tests {
    use std::time::Duration;

    use axum::http::HeaderName;

    use super::*;

    #[test]
    fn brotli_acceptance_reads_q_values() {
        assert!(accepts_brotli(Some("gzip, deflate, br")));
        assert!(!accepts_brotli(Some("gzip, br;q=0")));
        assert!(accepts_brotli(Some("*")));
        assert!(!accepts_brotli(Some("*;q=0")));
        assert!(!accepts_brotli(None));
        assert!(accepts_brotli(Some("br;q=0.5, *;q=0")));
    }

    #[test]
    fn asset_paths_are_told_apart_from_routes() {
        assert!(has_asset_extension("assets/app.js"));
        assert!(has_asset_extension("favicon.ICO"));
        assert!(!has_asset_extension("settings/memory"));
        assert!(!has_asset_extension("v1.2/route"));
    }

    #[test]
    fn a_revalidation_follows_rfc_9110() {
        let at = UNIX_EPOCH + Duration::from_secs(1_700_000_000);
        let validators = Validators { opaque: "1f-abc".into(), modified: HttpDate::from(at) };
        let asks = |pairs: &[(&str, &str)]| {
            let mut req = HeaderMap::new();
            for (name, value) in pairs {
                req.append(HeaderName::from_bytes(name.as_bytes()).unwrap(), HeaderValue::from_str(value).unwrap());
            }
            validators.unchanged(&req)
        };
        let (same, later, earlier) = (
            httpdate::fmt_http_date(at),
            httpdate::fmt_http_date(at + Duration::from_secs(1)),
            httpdate::fmt_http_date(at - Duration::from_secs(1)),
        );
        assert!(asks(&[("if-none-match", "\"x\", W/\"1f-abc\"")]), "a weak match anywhere in the list");
        assert!(asks(&[("if-none-match", "W/\"x\""), ("if-none-match", "\"1f-abc\"")]), "every If-None-Match line counts");
        assert!(asks(&[("if-none-match", " * ")]));
        assert!(!asks(&[("if-none-match", "W/\"1f-abc-br\"")]), "another representation");
        assert!(!asks(&[("if-none-match", "W/\"1f-abc")]), "an unclosed tag");
        assert!(!asks(&[("if-none-match", "W/\"x\""), ("if-modified-since", &same)]), "If-None-Match decides alone");
        assert!(asks(&[("if-modified-since", &same)]) && asks(&[("if-modified-since", &later)]));
        assert!(!asks(&[("if-modified-since", &earlier)]));
        assert!(asks(&[("if-modified-since", "Tuesday, 14-Nov-23 22:13:20 GMT")]), "an RFC 850 date");
        assert!(!asks(&[("if-modified-since", "Mon, 14 Nov 2023 22:13:20 GMT")]), "a wrong weekday is not a date");
        assert!(!asks(&[("if-modified-since", &same), ("if-modified-since", &same)]), "a repeated date is ignored");
        assert!(!asks(&[]));
    }

    async fn drain(source: impl Source, length: Option<u64>) -> (Vec<usize>, Vec<u8>, bool) {
        let mut stream = std::pin::pin!(chunks(source, length));
        let (mut sizes, mut out) = (Vec::new(), Vec::new());
        while let Some(item) = stream.next().await {
            let Ok(chunk) = item else { return (sizes, out, true) };
            sizes.push(chunk.len());
            out.extend_from_slice(&chunk);
        }
        (sizes, out, false)
    }

    #[tokio::test]
    async fn bodies_flow_in_bounded_chunks_and_keep_to_the_announced_length() {
        let data: Vec<u8> = (0..(1u32 << 20)).map(|i| (i % 251) as u8).collect();
        let len = data.len() as u64;
        let raw = || io::Cursor::new(data.clone()).take(u64::MAX);
        let (sizes, out, failed) = drain(raw(), Some(len)).await;
        assert!(!failed && out == data);
        assert!(sizes.len() > 4 && sizes.iter().all(|&n| n <= CHUNK), "{sizes:?}");
        let (_, out, failed) = drain(raw(), None).await;
        assert!(!failed && out == data);
        let (_, out, failed) = drain(raw(), Some(len + 1)).await;
        assert!(failed && out == data, "a body shorter than announced ends in an error");
        // hyper 는 알린 길이에 닿은 뒤로 몸을 읽지 않는다 — 더 긴 몸은 그 길이를 다 내기 전에 끊겨야 한다
        for announced in [len - 1, 4 * CHUNK as u64] {
            let (_, out, failed) = drain(raw(), Some(announced)).await;
            assert!(failed && (out.len() as u64) < announced, "a longer body never fills {announced} announced bytes");
        }
    }

    #[tokio::test]
    async fn a_decoded_br_ends_only_at_a_clean_end_of_stream() {
        let raw = b"export const value = 1;\n".repeat(400);
        let mut stored = Vec::new();
        brotli::BrotliCompress(&mut &raw[..], &mut stored, &brotli::enc::BrotliEncoderParams::default()).unwrap();
        let decoder = |bytes: Vec<u8>, buffer: usize| brotli_decompressor::Decompressor::new(io::Cursor::new(bytes), buffer);
        let (_, out, failed) = drain(decoder(stored.clone(), CHUNK), Some(raw.len() as u64)).await;
        assert!(!failed && out == raw);
        let (_, out, failed) = drain(decoder(stored.clone(), stored.len()), None).await;
        assert!(!failed && out == raw, "a stream that fills the input buffer exactly ends cleanly");
        let trailing = [stored.as_slice(), b"junk"].concat();
        // 입력 버퍼가 흐름보다 크면 꼬리는 버퍼에 남고, 흐름 길이와 같으면 해독기는 꼬리를 아예 읽지 않는다
        for buffer in [CHUNK, stored.len()] {
            for length in [Some(raw.len() as u64), None] {
                let (_, _, failed) = drain(decoder(trailing.clone(), buffer), length).await;
                assert!(failed, "bytes after the end of the Brotli stream are damage ({buffer}-byte input buffer, {length:?})");
            }
        }
    }

    #[cfg(any(windows, target_os = "linux"))]
    #[test]
    fn a_sidecar_that_is_a_link_or_leaves_the_folder_is_not_opened() {
        let dist = tempfile::tempdir().unwrap();
        let outside = tempfile::tempdir().unwrap();
        std::fs::create_dir(dist.path().join("assets")).unwrap();
        std::fs::write(dist.path().join("assets/app.js"), b"plain").unwrap();
        std::fs::write(outside.path().join("secret.txt"), b"outside").unwrap();
        // `app.js.br` 자리에 폴더 밖을 가리키는 접합점(POSIX 는 심볼릭 링크)을 둔다
        let sidecar = dist.path().join("assets").join("app.js.br");
        #[cfg(windows)]
        {
            let status = std::process::Command::new("cmd")
                .args(["/C", "mklink", "/J"])
                .arg(&sidecar)
                .arg(outside.path())
                .stdout(std::process::Stdio::null())
                .status()
                .unwrap();
            assert!(status.success());
        }
        #[cfg(unix)]
        std::os::unix::fs::symlink(outside.path().join("secret.txt"), &sidecar).unwrap();
        assert!(open_asset(dist.path(), "assets/app.js.br").is_none(), "the linked sidecar is refused");
        assert!(open_asset(dist.path(), "assets/app.js").is_some());
        assert!(open_asset(dist.path(), "../secret.txt").is_none());
        assert!(open_asset(dist.path(), "assets").is_none(), "a folder is not an asset");
    }

    #[cfg(any(windows, target_os = "linux"))]
    #[test]
    fn a_hard_link_to_a_replaced_size_table_is_still_refused() {
        let dist = tempfile::tempdir().unwrap();
        let table_text = br#"{"schema": 1, "files": {}}"#;
        std::fs::write(dist.path().join(PRECOMPRESS_META), table_text).unwrap();
        std::fs::create_dir(dist.path().join("assets")).unwrap();
        std::fs::write(dist.path().join("assets/app.js"), b"plain").unwrap();
        let table = SizeTable::read(dist.path());
        let plain = open_asset(dist.path(), "assets/app.js").unwrap();
        assert!(!table.is_this_file(&plain));
        // 데몬이 선 뒤 바꿔 넣은 표(새 파일 번호)와 그 하드 링크도 지금의 표와 맞대 거절한다
        let replacement = dist.path().join("new-table");
        std::fs::write(&replacement, table_text).unwrap();
        std::fs::rename(&replacement, dist.path().join(PRECOMPRESS_META)).unwrap();
        std::fs::hard_link(dist.path().join(PRECOMPRESS_META), dist.path().join("assets/alias.json")).unwrap();
        let alias = open_asset(dist.path(), "assets/alias.json").unwrap();
        assert!(table.is_this_file(&alias));
        assert!(!table.is_this_file(&plain));
    }

    #[test]
    fn already_compressed_kinds_open_their_own_name_first() {
        for rel in ["assets/font.woff2", "favicon.ICO", "a/b.png", "x.webp"] {
            assert!(already_compressed(rel), "{rel}");
        }
        for rel in ["assets/app.js", "index.html", "big.wasm", "logo.svg", "fonts/a.woff2.map"] {
            assert!(!already_compressed(rel), "{rel}");
        }
    }

    #[cfg(not(any(windows, target_os = "linux")))]
    #[test]
    fn no_asset_is_opened_where_opens_cannot_be_confined() {
        let dist = tempfile::tempdir().unwrap();
        std::fs::create_dir(dist.path().join("assets")).unwrap();
        std::fs::write(dist.path().join("assets/app.js"), b"plain").unwrap();
        std::fs::write(dist.path().join("index.html"), b"<html>").unwrap();
        // 가두는 열기가 없으면 진짜 자산도 내지 않는다(닫힌 채로 실패)
        assert!(open_asset(dist.path(), "assets/app.js").is_none(), "a real asset is not served either");
        assert!(open_asset(dist.path(), "index.html").is_none());
    }
}
