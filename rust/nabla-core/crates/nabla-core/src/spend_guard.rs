//! 종량 API 비용 문(D320)의 요청 층 — 보내기 전에 최악 비용을 예약하고, 응답 뒤 실제 사용량으로 정산한다(`spend_guard.py` ·
//! `spend_ledger.request_reserve` · `request_settle` 의 규칙).
//!
//! **검사와 증가는 잠금 하나 안에서 한 시각으로 끝난다**(불변식 2 의 뜻): 기한 · 날 · 상한을 잰 그 시각과 같은 임계 구역에서 예약이 적힌다.
//! 이 모듈에는 `async` 가 없다 — 부르는 쪽이 비동기여도 이 판정 사이에서 양보할 수 없다. 그래서 병렬 요청이 하루 상한을 넘지 못한다.
//!
//! 셈은 밀리달러 정수(`Milli`)다. 예약 `b` 는 승인의 남은 몫 `R` 이하이고 `S(d) + P(d) + b ≤ C`(그날 정산 + 진행 중 + 이 요청 ≤ 하루 상한)여야
//! 한다. 정산은 실제 비용 `c` 를 적는다 — 사용량을 모르면 예약액을 쓴 것으로 센다. 실제가 예약을 넘으면(벤더가 출력 상한을 어김) 그 짝(모델)을
//! 그날 닫는다. 보내기 전에 실패한 요청만 `release` 로 돌려준다. 이 판은 프로세스 안의 장부다 — 파이썬 판의 내구 장부(`runs/` 밖의 JSONL)를
//! 대신하지 않는다.
//!
//! **파이썬 판보다 엄격한 곳.** 파이썬의 `milli_ceil` 은 수가 아닌 값 · 음수를 0 으로 읽고 정산은 음수 비용을 0 으로 접는다. 이 판은 그런 금액을
//! 만들 수 없게 막는다 — 장부에 들어오는 금액은 모두 `Milli` 이고 그 타입은 0 이상의 범위 안 정수만 담는다. 0 으로 읽은 예약은 문을 연 채로
//! 보내는 것이라서다. 같은 요청 참조의 두 번째 예약과 합계의 넘침도 장부를 바꾸기 전에 거절한다.

use std::collections::{HashMap, HashSet};
use std::sync::Mutex;

use chrono::{DateTime, FixedOffset, NaiveDate, Utc};

use crate::usage_ledger::pricing::{Table, bound_rates};

/// 기본 하루 상한(USD) — `spend_ledger` 정책의 `daily_cap_usd` 기본값과 같다.
pub const DEFAULT_DAILY_CAP_USD: f64 = 5.0;
/// 메시지 하나 · 요청 하나가 본문 글자 밖에서 더하는 토큰의 여유.
pub const SLACK_PER_MESSAGE: u64 = 16;
pub const SLACK_FIXED: u64 = 64;

#[derive(Debug, Clone, Copy, PartialEq, Eq, thiserror::Error)]
pub enum Denied {
    #[error("api: spend limit reached (the approved budget is used up)")]
    ApprovalExhausted,
    #[error("api: spend limit reached (the daily spend cap is reached)")]
    DailyCap,
    #[error("api: spend limit reached (the cost approval is no longer active)")]
    ApprovalNotLive,
    #[error("api: spend limit reached (the cost approval has expired)")]
    ApprovalExpired,
    #[error("api: spend limit reached (this model is closed for today after a billing overrun)")]
    PairClosed,
    #[error("needs_cost_approval: day_changed")]
    DayChanged,
    #[error("api: spend refused (the amount is not a valid number of USD)")]
    InvalidAmount,
    #[error("api: spend refused (the amount is out of range)")]
    Overflow,
    #[error("api: spend refused (this request was already reserved)")]
    DuplicateRequest,
    #[error("api: spend refused (this request has no open reservation)")]
    NotReserved,
}

impl Denied {
    pub fn code(self) -> &'static str {
        match self {
            Denied::ApprovalExhausted => "approval_exhausted",
            Denied::DailyCap => "daily_cap",
            Denied::ApprovalNotLive => "approval_not_live",
            Denied::ApprovalExpired => "approval_expired",
            Denied::PairClosed => "pair_closed",
            Denied::DayChanged => "day_changed",
            Denied::InvalidAmount => "invalid_amount",
            Denied::Overflow => "overflow",
            Denied::DuplicateRequest => "duplicate_request",
            Denied::NotReserved => "not_reserved",
        }
    }
}

/// 숫자의 가장 짧은 십진 글(파이썬 `str(float)` 과 같은 자릿수) → (정수 가수, 10 의 지수). 가수는 많아야 17 자리다.
fn decimal_of(usd: f64) -> Option<(u128, i32)> {
    let sci = format!("{usd:e}");
    let (mantissa, exp) = sci.split_once('e')?;
    let exp: i32 = exp.parse().ok()?;
    let (int, frac) = mantissa.split_once('.').unwrap_or((mantissa, ""));
    let digits: u128 = format!("{int}{frac}").parse().ok()?;
    Some((digits, exp - frac.len() as i32))
}

fn pow10(n: u32) -> Option<u128> {
    10u128.checked_pow(n)
}

#[derive(Clone, Copy)]
enum Rounding {
    Ceil,
    Floor,
}

fn checked(value: Option<i64>) -> Result<i64, Denied> {
    value.ok_or(Denied::Overflow)
}

/// 밀리달러 금액 — 0 이상이고 `i64` 에 드는 정수. 음수 · NaN · 무한 · 범위 밖의 값은 이 타입이 될 수 없다(`new` · `ceil_usd` · `floor_usd`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Default, serde::Serialize)]
pub struct Milli(i64);

impl Milli {
    pub const ZERO: Milli = Milli(0);

    pub fn new(value: i64) -> Result<Milli, Denied> {
        if value < 0 { Err(Denied::InvalidAmount) } else { Ok(Milli(value)) }
    }

    pub fn get(self) -> i64 {
        self.0
    }

    /// USD → 밀리달러, 올림(비용은 더 세는 쪽으로 틀린다). `Decimal(str(usd))` 를 9 자리로 반올림(짝수 쪽)한 뒤 1000 배를 올린다
    /// (`spend_ledger.milli_ceil`). NaN · 음수는 `InvalidAmount`, 무한 · `i64` 밖은 `Overflow` 다.
    pub fn ceil_usd(usd: f64) -> Result<Milli, Denied> {
        Self::from_usd(usd, Rounding::Ceil)
    }

    /// USD → 밀리달러, 내림(상한은 덜 쓰는 쪽으로 틀린다) — `spend_ledger.milli_floor` 이고 하루 상한이 쓴다.
    pub fn floor_usd(usd: f64) -> Result<Milli, Denied> {
        Self::from_usd(usd, Rounding::Floor)
    }

    fn from_usd(usd: f64, rounding: Rounding) -> Result<Milli, Denied> {
        if usd.is_nan() || usd < 0.0 {
            return Err(Denied::InvalidAmount);
        }
        if usd.is_infinite() {
            return Err(Denied::Overflow);
        }
        if usd == 0.0 {
            return Ok(Milli::ZERO);
        }
        let (mut m, mut e) = decimal_of(usd).ok_or(Denied::InvalidAmount)?;
        if e < -9 {
            // 9 자리 아래를 짝수 쪽 반올림으로 접는다. 가수는 17 자리 이하라 18 자리 넘게 밀면 언제나 반보다 작아 0 이 된다
            let scale = (-9 - e) as u32;
            m = match (pow10(scale), pow10(scale - 1)) {
                (Some(unit), Some(tenth)) => {
                    let (q, r, half) = (m / unit, m % unit, 5 * tenth);
                    if r > half || (r == half && q % 2 == 1) { q + 1 } else { q }
                }
                _ => 0,
            };
            e = -9;
        }
        let shift = e + 3;
        let milli = if shift >= 0 {
            pow10(shift as u32).and_then(|p| m.checked_mul(p)).ok_or(Denied::Overflow)?
        } else {
            let unit = pow10((-shift) as u32).ok_or(Denied::Overflow)?;
            match rounding {
                Rounding::Ceil => m.div_ceil(unit),
                Rounding::Floor => m / unit,
            }
        };
        i64::try_from(milli).map(Milli).map_err(|_| Denied::Overflow)
    }
}

/// 보내기 전의 예약액 — (입력 토큰 상한 × 입력 단가 + 출력 토큰 상한 × 출력 단가) × max(1, 선언된 피크 배수). 단가는 정산이 고를 수 있는
/// 가장 비싼 값이다(`pricing::bound_rates`). 단가표가 없으면 0 이다(이 문을 지나는 길은 단가가 있는 종량 행뿐이다). 단가가 음수 · NaN 이면
/// 예약을 짓지 않는다(`InvalidAmount`).
pub fn reserve_estimate(table: Option<&Table>, input_cap: u64, output_cap: u64, at: Option<DateTime<Utc>>) -> Result<Milli, Denied> {
    let (rate_in, rate_out) = bound_rates(table, input_cap as f64, at);
    let declared = table.and_then(|t| t.get("peak")).and_then(|p| p.get("multiplier")).and_then(|m| m.as_f64()).unwrap_or(1.0);
    let usd = (input_cap as f64 * rate_in + output_cap as f64 * rate_out) / 1e6 * declared.max(1.0);
    Milli::ceil_usd(usd)
}

/// 본문 바이트 수로 잰 입력 토큰 상한 — 토큰은 최소 한 바이트이고, 메시지마다 · 요청마다 고정 여유를 더한다.
pub fn input_cap_of(body_bytes: usize, messages: usize) -> u64 {
    body_bytes as u64 + SLACK_PER_MESSAGE * messages as u64 + SLACK_FIXED
}

#[derive(Debug)]
struct Approval {
    remaining: i64,
    home: NaiveDate,
    deadline: Option<DateTime<Utc>>,
    live: bool,
}

#[derive(Debug, Default)]
struct Day {
    settled: i64,
    pending: i64,
    closed_pairs: HashSet<String>,
}

#[derive(Debug)]
struct Request {
    /// 이 예약의 번호 — 손잡이(`Reservation`)의 번호와 같아야 정산 · 반환을 받는다.
    id: u64,
    approval: String,
    day: NaiveDate,
    reserved: i64,
    pair: String,
}

#[derive(Debug, Default)]
struct Ledger {
    approvals: HashMap<String, Approval>,
    days: HashMap<NaiveDate, Day>,
    requests: HashMap<String, Request>,
    /// 마지막으로 낸 예약 번호 — 줄지 않는다.
    last_id: u64,
}

impl Ledger {
    /// 그날의 묶인 합계 `T(d) = S + P + 그날에 걸린 승인의 남은 몫`.
    fn total(&self, day: NaiveDate) -> Result<i64, Denied> {
        let base = match self.days.get(&day) {
            Some(d) => checked(d.settled.checked_add(d.pending))?,
            None => 0,
        };
        self.approvals.values().filter(|a| a.live && a.home == day).try_fold(base, |acc, a| checked(acc.checked_add(a.remaining)))
    }

    fn day_sums(&self, day: NaiveDate) -> (i64, i64) {
        self.days.get(&day).map_or((0, 0), |d| (d.settled, d.pending))
    }
}

/// 예약 한 건의 손잡이 — `settle` 이나 `release` 중 하나를 한 번 부른다(두 번째는 `NotReserved` 이고 아무것도 바꾸지 않는다). 손잡이는 `reserve` 만
/// 짓는다(번호 칸이 밖에 열려 있지 않다). 장부는 요청 참조와 예약 번호가 **둘 다** 맞을 때만 정산하므로, 같은 참조로 나중에 낸 예약을 옛 손잡이가
/// 정산하거나 돌려주지 못한다.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Reservation {
    pub request_ref: String,
    pub day: NaiveDate,
    pub usd_milli: i64,
    pub remaining_after: i64,
    reservation_id: u64,
}

impl Reservation {
    /// 이 예약의 번호 — 한 `SpendGuard` 안에서 늘 커지고 다시 쓰이지 않는다.
    pub fn reservation_id(&self) -> u64 {
        self.reservation_id
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Settlement {
    pub charged: i64,
    pub returned: i64,
    pub overrun: i64,
    pub unknown: bool,
}

#[derive(Debug, Clone, PartialEq, Eq, serde::Serialize)]
pub struct DayView {
    pub day: NaiveDate,
    pub cap: i64,
    pub settled: i64,
    pub pending: i64,
    pub committed: i64,
}

type Clock = Box<dyn Fn() -> DateTime<FixedOffset> + Send + Sync>;

/// 프로세스 안의 비용 문. 모든 판정이 `Mutex` 하나 안에서 끝난다.
pub struct SpendGuard {
    ledger: Mutex<Ledger>,
    cap_milli: i64,
    clock: Clock,
}

impl SpendGuard {
    /// 하루 상한 `cap` 의 문(시계는 이 PC 의 로컬 시각). 상한은 `Milli::floor_usd` 로 짓는다.
    pub fn new(cap: Milli) -> Self {
        Self::with_clock(cap, Box::new(|| chrono::Local::now().fixed_offset()))
    }

    /// 시계를 갈아 끼우는 판 — 날 경계 · 기한을 시험이 못 박는다. 날은 그 시계의 로컬 달력일이다.
    pub fn with_clock(cap: Milli, clock: Clock) -> Self {
        SpendGuard { ledger: Mutex::new(Ledger::default()), cap_milli: cap.get(), clock }
    }

    fn lock(&self) -> std::sync::MutexGuard<'_, Ledger> {
        self.ledger.lock().unwrap_or_else(|e| e.into_inner())
    }

    /// 승인 하나를 오늘에 건다 — 그날의 묶인 합계에 승인액을 더해도 상한 이하일 때만.
    pub fn approve(&self, approval_id: &str, budget: Milli, deadline: Option<DateTime<Utc>>) -> Result<(), Denied> {
        let mut ledger = self.lock();
        let today = (self.clock)().date_naive();
        if budget == Milli::ZERO {
            return Err(Denied::ApprovalExhausted);
        }
        if checked(ledger.total(today)?.checked_add(budget.get()))? > self.cap_milli {
            return Err(Denied::DailyCap);
        }
        ledger.approvals.insert(approval_id.to_owned(), Approval { remaining: budget.get(), home: today, deadline, live: true });
        Ok(())
    }

    /// 승인을 거둔다 — 진행 중인 예약은 그대로 정산된다.
    pub fn revoke(&self, approval_id: &str) {
        if let Some(a) = self.lock().approvals.get_mut(approval_id) {
            a.live = false;
        }
    }

    /// 요청 하나를 예약한다 — 기한 · 날 넘김 · 닫힌 짝 · 승인의 남은 몫 · 하루 상한을 한 시각에 재고 같은 잠금 안에서 적는다. 같은 요청 참조가 이미
    /// 열려 있으면 아무것도 바꾸지 않고 `DuplicateRequest` 다. 날 넘김은 파이썬 판처럼 그 검사를 지나는 순간 적힌다(뒤의 검사가 거절해도 남는다).
    ///
    /// 끝난(정산 · 반환한) 참조는 다시 받는다 — 끝난 참조를 모두 기억해 거절하면 장부가 데몬이 사는 동안 끝없이 자란다. 대신 예약마다 새 번호
    /// (`Reservation::reservation_id`)를 매기고 정산은 그 번호까지 맞댄다. 그래서 옛 손잡이로는 새 예약을 건드리지 못한다.
    pub fn reserve(&self, approval_id: &str, amount: Milli, request_ref: &str, pair_key: &str) -> Result<Reservation, Denied> {
        let mut ledger = self.lock();
        if ledger.requests.contains_key(request_ref) {
            return Err(Denied::DuplicateRequest);
        }
        let moment = (self.clock)();
        let today = moment.date_naive();
        let cap = self.cap_milli;
        let usd_milli = amount.get();
        let (remaining, home, deadline, live) = match ledger.approvals.get(approval_id) {
            Some(a) => (a.remaining, a.home, a.deadline, a.live),
            None => return Err(Denied::ApprovalNotLive),
        };
        if deadline.is_some_and(|d| moment.with_timezone(&Utc) >= d) {
            return Err(Denied::ApprovalExpired);
        }
        if !live {
            return Err(Denied::ApprovalNotLive);
        }
        if remaining <= 0 {
            return Err(Denied::ApprovalExhausted);
        }
        let mut day = home;
        if home < today {
            if checked(ledger.total(today)?.checked_add(remaining))? > cap {
                return Err(Denied::DayChanged);
            }
            ledger.approvals.get_mut(approval_id).expect("looked up above").home = today;
            day = today;
        }
        if !pair_key.is_empty() && ledger.days.get(&day).is_some_and(|d| d.closed_pairs.contains(pair_key)) {
            return Err(Denied::PairClosed);
        }
        if usd_milli > remaining {
            return Err(Denied::ApprovalExhausted);
        }
        let (settled, pending) = ledger.day_sums(day);
        let pending = checked(pending.checked_add(usd_milli))?;
        if checked(settled.checked_add(pending))? > cap {
            return Err(Denied::DailyCap);
        }
        let remaining_after = checked(remaining.checked_sub(usd_milli))?;
        let id = ledger.last_id.checked_add(1).ok_or(Denied::Overflow)?;
        ledger.last_id = id;
        ledger.days.entry(day).or_default().pending = pending;
        ledger.approvals.get_mut(approval_id).expect("looked up above").remaining = remaining_after;
        ledger.requests.insert(
            request_ref.to_owned(),
            Request { id, approval: approval_id.to_owned(), day, reserved: usd_milli, pair: pair_key.to_owned() },
        );
        Ok(Reservation { request_ref: request_ref.to_owned(), day, usd_milli, remaining_after, reservation_id: id })
    }

    /// 정산 · 반환 — 새 값을 모두 넘침 없이 셈한 뒤에만 장부에 적는다. 셈이 넘치면 예약은 진행 중으로 남는다(쓴 것으로 센다).
    fn finish(&self, reservation: &Reservation, actual: Option<Milli>, released: bool) -> Result<Settlement, Denied> {
        let mut ledger = self.lock();
        // 참조와 번호가 둘 다 맞아야 이 손잡이의 예약이다 — 같은 참조로 나중에 낸 예약은 번호가 다르다
        let req =
            ledger.requests.get(&reservation.request_ref).filter(|r| r.id == reservation.reservation_id).ok_or(Denied::NotReserved)?;
        let (approval_id, day, b, pair) = (req.approval.clone(), req.day, req.reserved, req.pair.clone());
        let unknown = actual.is_none() && !released;
        let c = if released { 0 } else { actual.map_or(b, Milli::get) };
        let hung_here = ledger.approvals.get(&approval_id).is_some_and(|a| a.live && a.home == day);
        let returned = if c <= b && hung_here {
            let r = b - c;
            let others = checked(ledger.total(day)?.checked_sub(r))?;
            r.min(checked(self.cap_milli.checked_sub(others))?.max(0))
        } else {
            0
        };
        let overrun = if unknown || released { 0 } else { checked(c.checked_sub(b))?.max(0) };
        let (settled, pending) = ledger.day_sums(day);
        let pending = checked(pending.checked_sub(b))?;
        let settled = checked(settled.checked_add(c))?;
        let remaining = match ledger.approvals.get(&approval_id) {
            Some(a) => Some(checked(a.remaining.checked_add(returned))?),
            None => None,
        };
        ledger.requests.remove(&reservation.request_ref);
        let state = ledger.days.entry(day).or_default();
        state.pending = pending;
        state.settled = settled;
        if overrun > 0 && !pair.is_empty() {
            state.closed_pairs.insert(pair);
        }
        if let (Some(a), Some(remaining)) = (ledger.approvals.get_mut(&approval_id), remaining) {
            a.remaining = remaining;
        }
        Ok(Settlement { charged: c, returned, overrun, unknown })
    }

    /// 응답이 왔다 — 실제 비용(모르면 None = 예약액을 쓴 것으로 센다)으로 정산한다. 두 번째 부름은 `NotReserved` 다.
    pub fn settle(&self, reservation: &Reservation, actual: Option<Milli>) -> Result<Settlement, Denied> {
        self.finish(reservation, actual, false)
    }

    /// 보내기 전에 실패했다 — 예약을 돌려준다.
    pub fn release(&self, reservation: &Reservation) -> Result<Settlement, Denied> {
        self.finish(reservation, None, true)
    }

    pub fn day_view(&self) -> Result<DayView, Denied> {
        let ledger = self.lock();
        let day = (self.clock)().date_naive();
        let (settled, pending) = ledger.day_sums(day);
        Ok(DayView { day, cap: self.cap_milli, settled, pending, committed: ledger.total(day)? })
    }

    pub fn remaining(&self, approval_id: &str) -> Option<i64> {
        self.lock().approvals.get(approval_id).map(|a| a.remaining)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::Arc;
    use std::sync::atomic::{AtomicI64, Ordering};

    fn fixed_clock(start: &str) -> (Clock, Arc<AtomicI64>) {
        let base = DateTime::parse_from_rfc3339(start).unwrap();
        let offset = Arc::new(AtomicI64::new(0));
        let o = offset.clone();
        (Box::new(move || base + chrono::Duration::seconds(o.load(Ordering::SeqCst))), offset)
    }

    fn m(value: i64) -> Milli {
        Milli::new(value).unwrap()
    }

    fn guard_at(cap: i64, start: &str) -> (SpendGuard, Arc<AtomicI64>) {
        let (clock, offset) = fixed_clock(start);
        (SpendGuard::with_clock(m(cap), clock), offset)
    }

    #[test]
    fn amounts_read_the_decimal_text_like_python() {
        let ceil = |usd: f64| Milli::ceil_usd(usd).map(Milli::get);
        assert_eq!(ceil(0.003), Ok(3), "Decimal('0.003') is exact, the float product is not");
        assert_eq!(ceil(0.0012), Ok(2));
        assert_eq!(ceil(1.0), Ok(1000));
        assert_eq!(ceil(0.0), Ok(0));
        assert_eq!(ceil(0.0000000004), Ok(0), "rounded to nine places first");
        assert_eq!(ceil(0.0000000006), Ok(1));
        assert_eq!(ceil(1e-50), Ok(0), "far below nine places rounds to zero like Decimal");
        assert_eq!(Milli::floor_usd(4.35).map(Milli::get), Ok(4350), "4.35 * 1000 is 4349.999… as a float");
        assert_eq!(Milli::floor_usd(0.0029).map(Milli::get), Ok(2));
        assert_eq!(Milli::floor_usd(5.0).map(Milli::get), Ok(5000));
    }

    #[test]
    fn invalid_amounts_cannot_become_milli() {
        assert_eq!(Milli::ceil_usd(-1.0), Err(Denied::InvalidAmount));
        assert_eq!(Milli::ceil_usd(-0.0000000001), Err(Denied::InvalidAmount));
        assert_eq!(Milli::ceil_usd(f64::NAN), Err(Denied::InvalidAmount));
        assert_eq!(Milli::ceil_usd(f64::INFINITY), Err(Denied::Overflow));
        assert_eq!(Milli::ceil_usd(1e300), Err(Denied::Overflow));
        assert_eq!(Milli::ceil_usd(1e16), Err(Denied::Overflow), "1e19 milli does not fit in i64");
        assert_eq!(Milli::new(-1), Err(Denied::InvalidAmount));
        let huge: Table = serde_json::from_value(serde_json::json!({"input_per_mtok": 1e300, "output_per_mtok": 1e300})).unwrap();
        assert_eq!(
            reserve_estimate(Some(&huge), 1_000_000, 1_000_000, None),
            Err(Denied::Overflow),
            "an estimate past i64 is refused, not clamped"
        );
    }

    #[test]
    fn reservations_respect_budget_cap_and_settle_back() {
        let (guard, _) = guard_at(5000, "2026-11-27T10:00:00+09:00");
        guard.approve("ap1", m(3000), None).unwrap();
        assert_eq!(guard.approve("ap2", m(2500), None), Err(Denied::DailyCap), "3.0 + 2.5 is over the 5.0 cap");
        assert_eq!(guard.approve("ap3", Milli::ZERO, None), Err(Denied::ApprovalExhausted));
        let r1 = guard.reserve("ap1", m(2000), "req1", "m").unwrap();
        assert_eq!(r1.remaining_after, 1000);
        assert_eq!(guard.reserve("ap1", m(1500), "req2", "m"), Err(Denied::ApprovalExhausted));
        let s = guard.settle(&r1, Some(m(500))).unwrap();
        assert_eq!((s.charged, s.returned, s.overrun), (500, 1500, 0));
        assert_eq!(guard.remaining("ap1"), Some(2500));
        assert_eq!(guard.settle(&r1, Some(m(1))), Err(Denied::NotReserved), "a second settle changes nothing");
        assert_eq!(guard.release(&r1), Err(Denied::NotReserved));
        let r2 = guard.reserve("ap1", m(100), "req3", "m").unwrap();
        let unknown = guard.settle(&r2, None).unwrap();
        assert!(unknown.unknown);
        assert_eq!(unknown.charged, 100, "unknown usage counts the reservation as spent");
        let r3 = guard.reserve("ap1", m(100), "req4", "m").unwrap();
        assert_eq!(guard.release(&r3).unwrap().charged, 0);
        assert_eq!(guard.day_view().unwrap().settled, 600);
    }

    #[test]
    fn a_second_reservation_under_the_same_reference_changes_nothing() {
        let (guard, _) = guard_at(5000, "2026-11-27T10:00:00+09:00");
        guard.approve("ap", m(3000), None).unwrap();
        let first = guard.reserve("ap", m(1000), "req", "m").unwrap();
        let before = (guard.day_view().unwrap(), guard.remaining("ap"));
        assert_eq!(guard.reserve("ap", m(500), "req", "m"), Err(Denied::DuplicateRequest));
        assert_eq!((guard.day_view().unwrap(), guard.remaining("ap")), before, "the refused duplicate wrote nothing");
        assert_eq!(guard.settle(&first, Some(m(1000))).unwrap().charged, 1000, "the first reservation still settles");
        assert!(guard.reserve("ap", m(500), "req", "m").is_ok(), "a settled reference may be reserved again");
    }

    #[test]
    fn a_stale_handle_cannot_settle_or_release_a_later_reservation_under_the_same_reference() {
        let (guard, _) = guard_at(5000, "2026-11-27T10:00:00+09:00");
        guard.approve("ap", m(3000), None).unwrap();
        let first = guard.reserve("ap", m(100), "req", "m").unwrap();
        guard.settle(&first, Some(m(100))).unwrap();
        let second = guard.reserve("ap", m(200), "req", "m").unwrap();
        assert!(second.reservation_id() > first.reservation_id(), "every reservation gets a new number");
        let before = (guard.day_view().unwrap(), guard.remaining("ap"));
        assert_eq!(guard.settle(&first, Some(m(1))), Err(Denied::NotReserved), "the old handle is not the new reservation");
        assert_eq!(guard.release(&first), Err(Denied::NotReserved));
        assert_eq!((guard.day_view().unwrap(), guard.remaining("ap")), before, "the stale handle changed nothing");
        assert_eq!(guard.day_view().unwrap().pending, 200, "the new reservation is still open");
        assert_eq!(guard.settle(&second, Some(m(150))).unwrap().charged, 150, "its own handle settles it");
        assert_eq!(guard.release(&second), Err(Denied::NotReserved));
    }

    #[test]
    fn sums_that_would_overflow_are_refused_before_the_ledger_changes() {
        let (guard, _) = guard_at(i64::MAX, "2026-11-27T10:00:00+09:00");
        let half = i64::MAX / 2 + 1;
        guard.approve("big", m(half), None).unwrap();
        assert_eq!(guard.approve("bigger", m(half), None), Err(Denied::Overflow), "half + half does not fit in i64");
        guard.revoke("big");
        guard.approve("ap", m(100), None).unwrap();
        let r1 = guard.reserve("ap", m(10), "r1", "").unwrap();
        let r2 = guard.reserve("ap", m(10), "r2", "").unwrap();
        guard.revoke("ap");
        guard.settle(&r1, Some(m(i64::MAX - 50))).unwrap();
        let before = guard.day_view().unwrap();
        assert_eq!(guard.settle(&r2, Some(m(i64::MAX))), Err(Denied::Overflow));
        assert_eq!(guard.day_view().unwrap(), before, "the overflowing settle wrote nothing");
        assert_eq!(guard.release(&r2).unwrap().charged, 0, "the reservation is still open");
    }

    #[test]
    fn an_overrun_closes_the_model_for_the_day() {
        let (guard, _) = guard_at(5000, "2026-11-27T10:00:00+09:00");
        guard.approve("ap", m(4000), None).unwrap();
        let r = guard.reserve("ap", m(100), "req", "deepseek/x").unwrap();
        assert_eq!(guard.settle(&r, Some(m(300))).unwrap().overrun, 200);
        assert_eq!(guard.reserve("ap", m(10), "next", "deepseek/x"), Err(Denied::PairClosed));
        assert!(guard.reserve("ap", m(10), "other", "openai/y").is_ok());
    }

    #[test]
    fn deadlines_and_day_changes_are_measured_inside_the_lock() {
        let (guard, offset) = guard_at(5000, "2026-11-27T23:59:00+09:00");
        let deadline = DateTime::parse_from_rfc3339("2026-11-28T00:30:00+09:00").unwrap().with_timezone(&Utc);
        guard.approve("ap", m(1000), Some(deadline)).unwrap();
        offset.store(120, Ordering::SeqCst);
        let r = guard.reserve("ap", m(100), "after-midnight", "m").unwrap();
        assert_eq!(r.day, NaiveDate::from_ymd_opt(2026, 11, 28).unwrap(), "the approval rolls into the new day");
        offset.store(3600, Ordering::SeqCst);
        assert_eq!(guard.reserve("ap", m(100), "late", "m"), Err(Denied::ApprovalExpired));
    }

    #[test]
    fn parallel_reservations_never_exceed_the_daily_cap() {
        let guard = Arc::new(SpendGuard::new(Milli::floor_usd(DEFAULT_DAILY_CAP_USD).unwrap()));
        for i in 0..4 {
            guard.approve(&format!("ap{i}"), m(1250), None).unwrap();
        }
        let granted = Arc::new(AtomicI64::new(0));
        let threads: Vec<_> = (0..32)
            .map(|t| {
                let (guard, granted) = (guard.clone(), granted.clone());
                std::thread::spawn(move || {
                    let mut mine = Vec::new();
                    for k in 0..200 {
                        let approval = format!("ap{}", (t + k) % 4);
                        if let Ok(r) = guard.reserve(&approval, m(7), &format!("t{t}-{k}"), "m") {
                            granted.fetch_add(r.usd_milli, Ordering::SeqCst);
                            mine.push(r);
                        }
                        let view = guard.day_view().unwrap();
                        assert!(view.settled + view.pending <= view.cap, "the cap holds at every instant");
                    }
                    for r in &mine {
                        guard.settle(r, Some(m(7))).unwrap();
                    }
                })
            })
            .collect();
        for t in threads {
            t.join().unwrap();
        }
        let view = guard.day_view().unwrap();
        assert_eq!(view.pending, 0);
        assert_eq!(view.settled, granted.load(Ordering::SeqCst));
        assert!(view.settled <= 5000 && view.settled > 4900, "the budget is spent close to, never over, the cap: {}", view.settled);
    }

    #[test]
    fn reserve_estimates_use_the_most_expensive_reachable_rate() {
        let table: Table = serde_json::from_value(serde_json::json!({
            "input_per_mtok": 1.0, "output_per_mtok": 4.0,
            "tiers": [{"prompt_tokens_over": 1000, "input_per_mtok": 2.0, "output_per_mtok": 8.0}],
            "peak": {"multiplier": 2.0, "utc_windows": [["00:00", "01:00"]]}}))
        .unwrap();
        let input = input_cap_of(4000, 3);
        assert_eq!(input, 4000 + 48 + 64);
        let want = Milli::ceil_usd((input as f64 * 2.0 + 1000.0 * 8.0) / 1e6 * 2.0);
        assert_eq!(reserve_estimate(Some(&table), input, 1000, None), want);
        assert_eq!(reserve_estimate(None, input, 1000, None), Ok(Milli::ZERO));
    }
}
