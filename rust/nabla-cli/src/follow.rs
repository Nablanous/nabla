//! 서버에서 도는 팀 run 하나를 끝까지 따라간다 — `nabla run` · `nabla resume` 과 TUI 의 워크플로 카드가 같이 쓴다.
//!
//! 먼저 WebSocket(`/api/runs/{id}/stream`)으로 이벤트를 받는다. 서버는 메모리의 이벤트 목록을 0번부터 차례로 보내고 끝에
//! `{"event": "result", "run": …}` 를 보낸다. 스트림이 끊기거나 서버 메모리에 그 run 이 없으면(`{"event": "error"}`) 받은 개수를 커서로
//! `GET /api/runs/{id}?since=N` 폴링으로 잇는다 — 도는 동안에는 같은 목록의 같은 번호다.
//!
//! 끝난 run 의 폴링 답에는 이벤트가 없다(서버가 기록에서 읽는다). 그래서 스트림이 끊긴 뒤 끝난 run 은, 돌려주기 전에 이벤트 기록
//! (`GET /api/runs/{id}/events`)을 넘긴 개수의 조금 앞부터 읽어 아직 넘기지 않은 것만 넘긴다 — 마지막 노드의 `✓ … ok` 같은 동결 줄을
//! 잃지 않게. 기록의 줄 번호는 메모리 목록과 어긋날 수 있어(기록 실패 · `node_chat` 처럼 기록에만 있는 줄) 번호가 아니라 최근 이벤트의
//! 지문으로 가린다. 기록을 끝까지 못 읽으면(일시적인 실패는 다시 읽는다) 그 까닭을 `Followed::gap` 으로 돌려준다.
//!
//! 정지는 `StopFlag` 하나다. 서 있으면 `POST /api/runs/{id}/stop` 을 보내고(일시적으로 실패하면 다시 보낸다) 끝을 기다린다 — 잇기 ·
//! 읽기를 기다리는 동안에도 0.2초마다 본다. `give_up` 을 주면 정지 뒤 그만큼 지나도 끝나지 않을 때 `stopped` 로 놓는다(화면은 놓고, run 은
//! 서버가 스스로 끝낸다).

use std::collections::{HashMap, VecDeque};
use std::hash::{DefaultHasher, Hash, Hasher};
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::task::Poll;
use std::time::{Duration, Instant};

use futures_util::{SinkExt, StreamExt};
use hyper::Method;
use serde_json::{Value, json};
use tokio_tungstenite::tungstenite::Message;

use crate::api::{Api, ApiError, REQUEST_TIMEOUT, seg};

/// 끝난 run 의 status 낱말 — 파이썬 `cli_api.TERMINAL_STATUSES`
pub const TERMINAL: &[&str] = &["completed", "done", "failed", "error", "aborted_budget", "timeout", "stopped", "verification_failed"];
const CHECK_EVERY: Duration = Duration::from_millis(200);
const STOP_TIMEOUT: Duration = Duration::from_secs(5);
/// 이벤트 기록 한 쪽 — 서버의 기본값과 같다
const LOG_PAGE: usize = 2000;
/// 기록을 읽는 쪽 수의 상한(이벤트 4천만 개) — 서버가 `next` 를 잘못 돌려줘도 끝없이 돌지 않게
const LOG_PAGES_MAX: usize = 20_000;
/// 겹침을 가리려고 기억하는 최근 이벤트 지문 수 — run 이 길어도 기억이 늘지 않는다. 기록은 넘긴 개수에서 그 절반 앞부터 읽어,
/// 기록과 메모리 목록이 그만큼 어긋나도(기록에만 있는 줄 · 기록 실패) 빠지거나 겹치는 이벤트가 없다
const RECENT: usize = 4096;
/// 기록 한 쪽을 다시 읽는 횟수(일시적인 실패만)
const PAGE_RETRIES: u32 = 5;
/// 상태 폴링이 이만큼 한 번도 답하지 않으면 서버를 잃은 것으로 보고 놓는다 — 그동안 정지도 제 차례에 다시 보낸다. 끝이 있어야 답할 사람 없는
/// run(사람 게이트에서 멈추려는 `nabla run`)이 죽었거나 걸린 서버 앞에서 끝없이 기다리지 않는다
const OUTAGE_LIMIT: Duration = Duration::from_secs(300);

/// 다시 해 볼 만한 실패인가 — 닿지 않음, 서버 쪽 오류(5xx), 시간 초과(408), 너무 잦은 요청(429).
fn transient(err: &ApiError) -> bool {
    match err {
        ApiError::Unreachable(_) => true,
        ApiError::Status { status, .. } => *status >= 500 || *status == 408 || *status == 429,
        ApiError::Refused(_) => false,
    }
}

/// n 번째로 다시 하기 전의 쉼 — 0.25초에서 두 배씩, 2초까지.
fn backoff(attempt: u32) -> Duration {
    Duration::from_millis(250 << attempt.min(3))
}

#[derive(Clone, Default, Debug)]
pub struct StopFlag(Arc<AtomicBool>);

impl StopFlag {
    pub fn request(&self) {
        self.0.store(true, Ordering::SeqCst);
    }

    pub fn requested(&self) -> bool {
        self.0.load(Ordering::SeqCst)
    }
}

/// 일 하나를 기다리되 정지가 서면 놓는다(None) — 정지는 0.2초마다 본다.
pub async fn until_stop<T>(stop: &StopFlag, work: impl Future<Output = T>) -> Option<T> {
    tokio::pin!(work);
    let mut tick = tokio::time::interval(CHECK_EVERY);
    loop {
        tokio::select! {
            out = &mut work => return Some(out),
            _ = tick.tick() => {
                if stop.requested() {
                    return None;
                }
            }
        }
    }
}

/// 일 하나를 `deadline` 까지만 기다린다(None 이면 시한에 놓았다). 깰 때마다 시계를 먼저 보므로 시한이 지난 뒤에는 그 일을 다시 돌리지
/// 않는다. `timeout_at` 은 안의 future 를 먼저 돌리고, 잠든 타이머는 런타임이 그 시각을 처리한 뒤에야 끝났다고 답한다. 그래서 그 전에 온
/// 다른 깨움(이름 풀기의 일꾼 스레드 같은)에 안의 일이 시한 뒤에 한 번 더 돌 수 있다.
async fn within<T>(deadline: Instant, work: impl Future<Output = T>) -> Option<T> {
    let mut work = std::pin::pin!(work);
    let mut alarm = std::pin::pin!(tokio::time::sleep_until(deadline.into()));
    std::future::poll_fn(|cx| {
        if Instant::now() >= deadline || alarm.as_mut().poll(cx).is_ready() {
            return Poll::Ready(None);
        }
        work.as_mut().poll(cx).map(Some)
    })
    .await
}

pub fn is_terminal(doc: &Value) -> bool {
    doc.get("status").and_then(Value::as_str).is_some_and(|s| TERMINAL.contains(&s)) || doc.get("final_output").is_some()
}

/// 따라간 결과 — 끝난 run 문서와, 이벤트 기록을 다 읽지 못했으면 그 까닭(그 사이의 진행 줄이 빠졌을 수 있다).
#[derive(Debug)]
pub struct Followed {
    pub run: Value,
    pub gap: Option<String>,
}

impl Followed {
    fn whole(run: Value) -> Followed {
        Followed { run, gap: None }
    }
}

struct Stopper<'a> {
    api: &'a Api,
    run_id: &'a str,
    flag: &'a StopFlag,
    give_up: Option<Duration>,
    /// 처음 보낸 때(포기 기한은 여기서 잰다)
    sent_at: Option<Instant>,
    /// 서버가 정지에 답했다(받았거나, 멈출 것이 없다) — 더 보내지 않는다
    settled: bool,
    retry_at: Option<Instant>,
    attempts: u32,
}

impl Stopper<'_> {
    fn new<'a>(api: &'a Api, run_id: &'a str, flag: &'a StopFlag, give_up: Option<Duration>) -> Stopper<'a> {
        Stopper { api, run_id, flag, give_up, sent_at: None, settled: false, retry_at: None, attempts: 0 }
    }

    /// 정지가 섰고 서버가 아직 답하지 않았으면 보낸다 — 닿지 않았거나 서버 쪽 오류(5xx)면 잠시 뒤 다시 보낸다(사람 게이트에서 멈추려는 run 이
    /// 정지 한 번의 실패로 끝없이 기다리지 않게). → 포기할 때가 지났는가.
    async fn check(&mut self) -> bool {
        self.check_by(None).await
    }

    /// `check` 와 같되 `deadline` 을 넘기지 않는다 — 그때가 지났으면 정지를 보내지 않고, 보내는 중이면 그때 끊는다(끊긴 정지는 일시적 실패로
    /// 셈한다).
    async fn check_by(&mut self, deadline: Option<Instant>) -> bool {
        if self.sending_due() && deadline.is_none_or(|until| Instant::now() < until) {
            self.sent_at.get_or_insert_with(Instant::now);
            let path = format!("/api/runs/{}/stop", seg(self.run_id));
            let body = json!({});
            let request = self.api.call(Method::POST, &path, Some(&body), STOP_TIMEOUT, deadline);
            let answer = match deadline {
                Some(until) => within(until, request)
                    .await
                    .unwrap_or_else(|| Err(ApiError::Unreachable("the stop request ran into the outage deadline".into()))),
                None => request.await,
            };
            match answer {
                Err(err) if transient(&err) => {
                    self.retry_at = Some(Instant::now() + backoff(self.attempts));
                    self.attempts += 1;
                }
                // 받았거나 멈출 것이 없다(404 · 409 — 이미 끝났거나 서버가 다시 떴다) — 끝은 다음 읽기가 말해 준다
                _ => self.settled = true,
            }
        }
        self.expired()
    }

    fn sending_due(&self) -> bool {
        self.flag.requested() && !self.settled && self.retry_at.is_none_or(|at| Instant::now() >= at)
    }

    fn expired(&self) -> bool {
        matches!((self.sent_at, self.give_up), (Some(at), Some(limit)) if at.elapsed() > limit)
    }

    /// 지금 손볼 일이 있는가 — 보낼(다시 보낼) 정지, 또는 지난 포기 기한.
    fn due(&self) -> bool {
        self.sending_due() || self.expired()
    }

    /// 일 하나를 기다리되, 정지가 새로 섰거나 포기할 때가 되면 놓는다(None) — 부른 쪽은 `check` 로 정지를 보내고 다시 시작한다.
    async fn wait<T>(&self, work: impl Future<Output = T>) -> Option<T> {
        tokio::pin!(work);
        let mut tick = tokio::time::interval(CHECK_EVERY);
        loop {
            tokio::select! {
                out = &mut work => return Some(out),
                _ = tick.tick() => {
                    if self.due() {
                        return None;
                    }
                }
            }
        }
    }

    fn stopped(&self) -> Followed {
        Followed::whole(json!({"run_id": self.run_id, "status": "stopped"}))
    }
}

/// 같은 이벤트인가를 가리는 지문 — 서버가 이벤트를 기록할 때 박는 `ts` 와 종류 · 노드 · 회차 · 호출 · 글. 메모리 목록과 기록은 러너의 같은
/// dict 에서 나오므로 같은 이벤트는 같은 지문이다(`run_start` 의 큰 구조만 기록에서 빠지고, 그 칸은 지문에 넣지 않는다).
fn fingerprint(ev: &Value) -> u64 {
    let mut hasher = DefaultHasher::new();
    for key in ["event", "ts", "node", "iteration", "call_id", "kind", "status", "edge", "tool", "target", "text", "ask_id", "error"] {
        key.hash(&mut hasher);
        ev.get(key).map(Value::to_string).unwrap_or_default().hash(&mut hasher);
    }
    hasher.finish()
}

/// 넘긴 이벤트 가운데 최근 `RECENT` 개의 지문 수 — 기록을 다시 읽을 때 넘긴 만큼씩 지운다(같은 꼴의 이벤트가 여럿이어도 개수로 맞는다).
#[derive(Default)]
struct Delivered {
    order: VecDeque<u64>,
    counts: HashMap<u64, usize>,
}

impl Delivered {
    fn add(&mut self, ev: &Value) {
        let print = fingerprint(ev);
        self.order.push_back(print);
        *self.counts.entry(print).or_default() += 1;
        if self.order.len() > RECENT
            && let Some(old) = self.order.pop_front()
            && let Some(count) = self.counts.get_mut(&old)
        {
            *count = count.saturating_sub(1);
            if *count == 0 {
                self.counts.remove(&old);
            }
        }
    }

    /// 이미 넘긴 이벤트면 하나를 지우고 참.
    fn take(&mut self, ev: &Value) -> bool {
        match self.counts.get_mut(&fingerprint(ev)) {
            Some(count) if *count > 0 => {
                *count -= 1;
                true
            }
            _ => false,
        }
    }
}

/// 기록 한 쪽 — 일시적인 실패는 잠시 쉬고 다시 읽는다.
async fn log_page(api: &Api, path: &str) -> Result<Value, ApiError> {
    let mut attempt = 0;
    loop {
        match api.get(path).await {
            Err(err) if transient(&err) && attempt < PAGE_RETRIES => {
                tokio::time::sleep(backoff(attempt)).await;
                attempt += 1;
            }
            other => return other,
        }
    }
}

/// 끝난 run 의 이벤트 기록을 넘긴 개수(`seen`)의 조금 앞부터 읽어 아직 넘기지 않은 것을 넘긴다. 못 읽었으면 그 까닭.
async fn drain<F, Fut>(api: &Api, run_id: &str, seen: u64, delivered: &mut Delivered, on_event: &mut F) -> Option<String>
where
    F: FnMut(Value) -> Fut,
    Fut: Future<Output = ()>,
{
    let mut since: u64 = seen.saturating_sub(RECENT as u64 / 2);
    for _ in 0..LOG_PAGES_MAX {
        let path = format!("/api/runs/{}/events?since={since}&limit={LOG_PAGE}", seg(run_id));
        let page = match log_page(api, &path).await {
            Ok(page) => page,
            Err(err) => return Some(err.to_string()),
        };
        let events = page.get("events").and_then(Value::as_array).cloned().unwrap_or_default();
        let more = !events.is_empty();
        for ev in events.into_iter().filter(Value::is_object) {
            if !delivered.take(&ev) {
                on_event(ev).await;
            }
        }
        match page.get("next").and_then(Value::as_u64) {
            Some(next) if next > since && more => since = next,
            _ => return None,
        }
    }
    Some(format!("the event log of run_id={run_id} did not end after {LOG_PAGES_MAX} pages"))
}

/// run 이 끝날 때까지 이벤트를 `on_event` 로 흘리고 끝난 run 문서를 돌려준다. `on_event` 가 돌려준 일을 기다린 뒤 다음 이벤트로 간다 —
/// 받는 쪽이 늦으면(화면의 통로가 찼으면) 읽기도 늦춘다.
pub async fn follow_run<F, Fut>(
    api: &Api,
    run_id: &str,
    on_event: F,
    stop: &StopFlag,
    give_up: Option<Duration>,
    poll: Duration,
) -> Result<Followed, ApiError>
where
    F: FnMut(Value) -> Fut,
    Fut: Future<Output = ()>,
{
    follow_run_within(api, run_id, on_event, stop, give_up, poll, OUTAGE_LIMIT).await
}

/// 서버가 답하지 않은 채 `outage_limit` 이 지났을 때의 까닭 — 그 사이의 마지막 일시적 실패를 함께 싣는다.
fn no_answer(api: &Api, limit: Duration, last: Option<ApiError>) -> ApiError {
    let tail = last.map(|err| format!(" (last: {err})")).unwrap_or_default();
    ApiError::Unreachable(format!("{}: no answer to the status poll for {} s{tail}", api.base().display(), limit.as_secs()))
}

async fn follow_run_within<F, Fut>(
    api: &Api,
    run_id: &str,
    mut on_event: F,
    stop: &StopFlag,
    give_up: Option<Duration>,
    poll: Duration,
    outage_limit: Duration,
) -> Result<Followed, ApiError>
where
    F: FnMut(Value) -> Fut,
    Fut: Future<Output = ()>,
{
    let mut stopper = Stopper::new(api, run_id, stop, give_up);
    let mut seen: u64 = 0;
    let mut delivered = Delivered::default();
    let connected = match stopper.wait(api.websocket(&format!("/api/runs/{}/stream", seg(run_id)))).await {
        Some(connected) => connected,
        None => Err(ApiError::Unreachable("stopped while connecting".into())),
    };
    match connected {
        Ok(mut ws) => {
            let mut tick = tokio::time::interval(CHECK_EVERY);
            loop {
                tokio::select! {
                    message = ws.next() => {
                        let Some(Ok(message)) = message else { break };
                        let text = match message {
                            Message::Text(text) => text.to_string(),
                            Message::Close(_) => break,
                            _ => continue,
                        };
                        let Ok(doc) = serde_json::from_str::<Value>(&text) else { continue };
                        match doc.get("event").and_then(Value::as_str) {
                            Some("result") => {
                                let _ = ws.close(None).await;
                                if let Some(run) = doc.get("run").filter(|r| r.is_object()) {
                                    return Ok(Followed::whole(run.clone()));
                                }
                                break;
                            }
                            // 서버 메모리에 없는 run(끝난 지 오래 · 재시작) — 폴링이 run.json 을 읽는다
                            Some("error") => break,
                            _ => {
                                seen += 1;
                                delivered.add(&doc);
                                on_event(doc).await;
                            }
                        }
                    }
                    _ = tick.tick() => {
                        if stopper.check().await {
                            let _ = ws.close(None).await;
                            return Ok(stopper.stopped());
                        }
                    }
                }
            }
            let _ = ws.send(Message::Close(None)).await;
        }
        Err(err @ (ApiError::Status { status: 401 | 403, .. } | ApiError::Refused(_))) => return Err(err),
        Err(_) => {}
    }
    // 상태 폴링이 마지막으로 답한 때 — 답을 받을 때만 새로 잰다. 정지를 다시 보내느라 끊긴 폴링, 답 없이 걸린 폴링, 일시적인 실패는 이 시계를
    // 되돌리지 않으므로, 서버가 `outage_limit` 동안 한 번도 답하지 않으면 무엇이 그 사이를 채웠든 놓는다. 한 번의 503 으로는 놓지 않는다
    let mut answered = Instant::now();
    let mut last_error: Option<ApiError> = None;
    let mut retries: u32 = 0;
    loop {
        let deadline = answered + outage_limit;
        // 정지는 시한 안에서만 보내고 기다린다. 그 사이 시한이 지났으면 폴링을 열지 않고 놓는다
        if Instant::now() < deadline && stopper.check_by(Some(deadline)).await {
            return Ok(stopper.stopped());
        }
        if Instant::now() >= deadline {
            return Err(no_answer(api, outage_limit, last_error));
        }
        let path = format!("/api/runs/{}?since={seen}", seg(run_id));
        let asked = api.call(Method::GET, &path, None, REQUEST_TIMEOUT, Some(deadline));
        let Some(polled) = stopper.wait(within(deadline, asked)).await else { continue };
        // 시한에 닿은 폴링은 위의 검사가 놓는다
        let Some(result) = polled else { continue };
        let doc = match result {
            Ok(doc) => doc,
            Err(ApiError::Status { status: 404, .. }) if stopper.sent_at.is_some() => return Ok(stopper.stopped()),
            Err(err) if transient(&err) => {
                last_error = Some(err);
                // 쉬는 동안 정지를 다시 보낼 차례가 오면 `wait` 가 놓아 곧바로 `check` 로 간다. 쉼은 시한을 넘기지 않는다
                let wake = deadline.min(Instant::now() + backoff(retries));
                stopper.wait(tokio::time::sleep_until(wake.into())).await;
                retries += 1;
                continue;
            }
            Err(err) => return Err(err),
        };
        answered = Instant::now();
        last_error = None;
        retries = 0;
        let running = doc.get("status").and_then(Value::as_str) == Some("running");
        if running && doc.get("next").is_some() {
            if let Some(events) = doc.get("events").and_then(Value::as_array) {
                for ev in events.iter().filter(|e| e.is_object()) {
                    delivered.add(ev);
                    on_event(ev.clone()).await;
                }
            }
            seen = doc.get("next").and_then(Value::as_u64).unwrap_or(seen);
        } else if !running && is_terminal(&doc) {
            let gap = drain(api, run_id, seen, &mut delivered, &mut on_event).await;
            return Ok(Followed { run: doc, gap });
        }
        stopper.wait(tokio::time::sleep(poll)).await;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fingerprints_match_the_same_event_from_either_source() {
        let live = json!({"event": "node_end", "node": "a", "status": "ok", "ts": "2026-11-27T01:02:03.456Z", "model": "m"});
        let logged = json!({"ts": "2026-11-27T01:02:03.456Z", "event": "node_end", "status": "ok", "node": "a", "model": "m"});
        assert_eq!(fingerprint(&live), fingerprint(&logged), "key order does not matter");
        let later = json!({"event": "node_end", "node": "a", "status": "ok", "ts": "2026-11-27T01:02:04.000Z"});
        assert_ne!(fingerprint(&live), fingerprint(&later));
        let start = json!({"event": "run_start", "ts": "t", "structure": {"big": true}});
        assert_eq!(fingerprint(&start), fingerprint(&json!({"event": "run_start", "ts": "t"})), "the logged run_start drops the structure");
    }

    #[test]
    fn delivered_counts_cancel_one_copy_each() {
        let ev = json!({"event": "node_output", "node": "a", "kind": "write", "tool": "Edit", "target": "x"});
        let mut delivered = Delivered::default();
        delivered.add(&ev);
        assert!(delivered.take(&ev));
        assert!(!delivered.take(&ev), "a second copy in the log is new");
    }

    #[test]
    fn delivered_remembers_only_the_most_recent_events() {
        let event = |i: usize| json!({"event": "node_start", "node": format!("n{i}"), "ts": format!("t{i}")});
        let mut delivered = Delivered::default();
        for i in 0..(RECENT + 100) {
            delivered.add(&event(i));
        }
        assert_eq!(delivered.order.len(), RECENT);
        assert!(delivered.counts.len() <= RECENT, "memory does not grow with the run");
        assert!(!delivered.take(&event(0)), "the oldest fingerprints are forgotten");
        assert!(delivered.take(&event(RECENT + 99)), "the newest are kept");
    }

    const SILENT_LIMIT: Duration = Duration::from_secs(1);

    /// 따라가기 시작부터 잰 때들.
    struct Silent {
        elapsed: Duration,
        /// 서버가 연결을 받은 때(요청을 쓰기 전에 닫힌 연결도 든다)
        connected: Vec<Duration>,
        stops: Vec<Duration>,
        polls: Vec<Duration>,
        result: Result<Followed, ApiError>,
    }

    /// 스트림은 404, `/stop` 은 503(`stop_answers`)이거나 답하지 않고, 상태 폴링은 끝내 답하지 않는 서버를 시한 1초로 따라간다. 서버는 같은
    /// 스레드에서 돌므로 끝난 뒤 잠시 양보해, 따라가기가 돌아오기 직전에 연 연결까지 받는다.
    async fn follow_a_silent_server(stop_answers: bool) -> Silent {
        use std::sync::Mutex;
        use tokio::io::{AsyncReadExt, AsyncWriteExt};
        use tokio::net::TcpListener;

        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let url = format!("http://{}", listener.local_addr().unwrap());
        let seen: Arc<Mutex<Vec<(Instant, String)>>> = Arc::default();
        let accepted: Arc<Mutex<Vec<Instant>>> = Arc::default();
        let (log, accepts) = (seen.clone(), accepted.clone());
        tokio::spawn(async move {
            while let Ok((mut stream, _)) = listener.accept().await {
                accepts.lock().unwrap().push(Instant::now());
                let log = log.clone();
                tokio::spawn(async move {
                    let mut buf = vec![0u8; 8192];
                    let n = stream.read(&mut buf).await.unwrap_or(0);
                    let line = String::from_utf8_lossy(&buf[..n]).lines().next().unwrap_or_default().to_string();
                    log.lock().unwrap().push((Instant::now(), line.clone()));
                    let reply = |status: &str| format!("HTTP/1.1 {status}\r\ncontent-length: 2\r\nconnection: close\r\n\r\n{{}}");
                    if line.contains("/stream") {
                        let _ = stream.write_all(reply("404 Not Found").as_bytes()).await;
                    } else if line.contains("/stop") && stop_answers {
                        let _ = stream.write_all(reply("503 Service Unavailable").as_bytes()).await;
                    } else {
                        tokio::time::sleep(Duration::from_secs(3600)).await;
                    }
                });
            }
        });
        let root = std::env::temp_dir().join(format!("nabla-cli-follow-{}-{stop_answers}", std::process::id()));
        std::fs::create_dir_all(root.join("config")).unwrap();
        std::fs::write(root.join("config").join("api-token"), "follow-test-token-not-a-secret-05\n").unwrap();
        let api = Api::new(crate::api::Base::parse(&url).unwrap(), Some(root.clone()));
        let stop = StopFlag::default();
        stop.request();
        let started = Instant::now();
        let result = follow_run_within(&api, "r1", |_| std::future::ready(()), &stop, None, Duration::from_millis(50), SILENT_LIMIT).await;
        let elapsed = started.elapsed();
        tokio::time::sleep(Duration::from_millis(300)).await;
        let _ = std::fs::remove_dir_all(&root);
        let seen = seen.lock().unwrap();
        let arrivals = |path: &str| seen.iter().filter(|(_, l)| l.contains(path)).map(|(at, _)| at.duration_since(started)).collect();
        let connected = accepted.lock().unwrap().iter().map(|at| at.duration_since(started)).collect();
        Silent { elapsed, connected, stops: arrivals("/stop"), polls: arrivals("?since="), result }
    }

    fn gave_up_at_the_limit(run: Silent) -> Silent {
        let err = run.result.as_ref().expect_err("the loop gives up once nothing answered for the whole limit");
        assert!(err.to_string().contains("no answer to the status poll for 1 s"), "{err}");
        let elapsed = run.elapsed;
        assert!(
            elapsed >= SILENT_LIMIT && elapsed < SILENT_LIMIT + Duration::from_millis(250),
            "it gives up right at the limit: {elapsed:?}"
        );
        let late = |at: &Duration| *at >= SILENT_LIMIT + Duration::from_millis(50);
        assert!(!run.stops.iter().any(late), "no stop goes out after the limit: {:?}", run.stops);
        assert!(!run.polls.iter().any(late), "no status poll goes out after the limit: {:?}", run.polls);
        run
    }

    #[tokio::test(flavor = "current_thread")]
    async fn a_hung_poll_with_a_failing_stop_still_gives_up_at_the_deadline() {
        let run = gave_up_at_the_limit(follow_a_silent_server(true).await);
        assert!(run.stops.len() >= 2, "the stop kept being sent: {:?}", run.stops);
        assert!(!run.polls.is_empty(), "the status poll was asked");
    }

    #[tokio::test(flavor = "current_thread")]
    async fn a_stop_that_never_answers_is_cut_at_the_deadline() {
        let run = gave_up_at_the_limit(follow_a_silent_server(false).await);
        assert_eq!(run.stops.len(), 1, "the one stop in flight is cut at the limit, not resent after it: {:?}", run.stops);
        // 정지가 고리를 시한까지 붙들었으므로 그 뒤에 연결이 열렸다면 시한 뒤의 상태 폴링이다
        assert!(
            run.connected.iter().all(|at| *at < SILENT_LIMIT),
            "no status poll opens a connection after the limit: {:?}",
            run.connected
        );
    }

    #[tokio::test(flavor = "current_thread")]
    async fn work_woken_after_the_deadline_is_not_polled_again() {
        use std::sync::Mutex;
        use std::task::Waker;

        let deadline = Instant::now() + Duration::from_millis(100);
        let polls: Arc<Mutex<Vec<Instant>>> = Arc::default();
        let waker: Arc<Mutex<Option<Waker>>> = Arc::default();
        let (seen, slot) = (polls.clone(), waker.clone());
        let work = std::future::poll_fn(move |cx| {
            seen.lock().unwrap().push(Instant::now());
            *slot.lock().unwrap() = Some(cx.waker().clone());
            Poll::<()>::Pending
        });
        let waiting = tokio::spawn(within(deadline, work));
        // 시한을 사이에 두고 런타임을 붙든 채 그 일을 깨운다. 런타임은 타이머를 처리하기 전에 깨운 일부터 돌린다(이름 풀기가 시한 뒤에 돌아온 때)
        tokio::spawn(async move {
            tokio::time::sleep_until((deadline - Duration::from_millis(30)).into()).await;
            while Instant::now() < deadline + Duration::from_millis(30) {
                std::hint::spin_loop();
            }
            let woken = waker.lock().unwrap().take();
            woken.expect("the work registered a waker").wake();
        });
        assert_eq!(waiting.await.unwrap(), None, "the deadline wins");
        let late: Vec<Duration> =
            polls.lock().unwrap().iter().filter(|at| **at >= deadline).map(|at| at.duration_since(deadline)).collect();
        assert!(late.is_empty(), "the work is never polled at or after the deadline: {late:?}");
    }

    #[test]
    fn only_failures_worth_retrying_are_retried() {
        assert!(transient(&ApiError::Unreachable("down".into())));
        for status in [500, 502, 503, 408, 429] {
            assert!(transient(&ApiError::Status { status, detail: String::new() }), "{status}");
        }
        for status in [400, 401, 403, 404, 409] {
            assert!(!transient(&ApiError::Status { status, detail: String::new() }), "{status}");
        }
        assert!(!transient(&ApiError::Refused("not loopback".into())));
        let waits: Vec<u128> = (0..6).map(|n| backoff(n).as_millis()).collect();
        assert_eq!(waits, vec![250, 500, 1000, 2000, 2000, 2000]);
    }
}
