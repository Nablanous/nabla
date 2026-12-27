//! 파이썬 값의 뜻을 `serde_json::Value` 위에서 그대로 재는 도구 — 참 · 거짓, `str()`, `number()`, `math.fsum`, `round(x, 6)`,
//! `datetime.fromisoformat`. 비용 합계가 파이썬 판과 **비트까지** 같아야 해서 근사 대신 같은 결과를 내는 정확한 산수로 지었다. 파이썬의
//! 코드를 옮긴 것은 없다 — 결과의 뜻(올바른 반올림 · 짝수 쪽 동률)을 맞추고 파이썬이 낸 값과 맞대는 시험으로 잰다.

use chrono::{DateTime, FixedOffset, Local, NaiveDate, NaiveDateTime, NaiveTime, TimeZone, Utc};
use serde_json::Value;

/// 파이썬의 참 · 거짓 — `None` · `False` · `0` · `""` · `[]` · `{}` 가 거짓이다.
pub fn truthy(value: Option<&Value>) -> bool {
    match value {
        None | Some(Value::Null) => false,
        Some(Value::Bool(b)) => *b,
        Some(Value::Number(n)) => n.as_f64().is_some_and(|f| f != 0.0),
        Some(Value::String(s)) => !s.is_empty(),
        Some(Value::Array(a)) => !a.is_empty(),
        Some(Value::Object(o)) => !o.is_empty(),
    }
}

/// 파이썬의 `str(value)` — 기록에 든 값의 꼴은 시대마다 다르므로(불변식 5) 글이 아닌 값도 파이썬과 같은 글로 바꾼다.
pub fn py_str(value: &Value) -> String {
    match value {
        Value::Null => "None".to_owned(),
        Value::Bool(true) => "True".to_owned(),
        Value::Bool(false) => "False".to_owned(),
        Value::String(s) => s.clone(),
        Value::Number(n) => match (n.as_i64(), n.as_u64()) {
            (Some(i), _) => i.to_string(),
            (_, Some(u)) => u.to_string(),
            _ => py_float_repr(n.as_f64().unwrap_or(0.0)),
        },
        other => other.to_string(),
    }
}

/// 파이썬 `repr(float)` — 가장 짧은 왕복 자릿수, 지수는 `e-05` 꼴(10^16 이상 · 10^-4 미만), 정수 값은 `.0` 을 단다.
pub fn py_float_repr(x: f64) -> String {
    if x.is_nan() {
        return "nan".into();
    }
    if x.is_infinite() {
        return if x > 0.0 { "inf".into() } else { "-inf".into() };
    }
    if x == 0.0 {
        return if x.is_sign_negative() { "-0.0".into() } else { "0.0".into() };
    }
    let sci = format!("{x:e}");
    let (mantissa, exp) = sci.split_once('e').unwrap_or((&sci, "0"));
    let exp: i32 = exp.parse().unwrap_or(0);
    if !(-4..16).contains(&exp) {
        let sign = if exp < 0 { '-' } else { '+' };
        return format!("{mantissa}e{sign}{:02}", exp.abs());
    }
    let plain = format!("{x}");
    if plain.contains('.') { plain } else { format!("{plain}.0") }
}

/// `usage_ledger.number` — 없음 · 불리언 · 음수 · NaN 은 실제 0 과 구분한다(None).
pub fn number(value: Option<&Value>) -> Option<f64> {
    match value {
        Some(Value::Number(n)) => n.as_f64().filter(|f| f.is_finite() && *f >= 0.0),
        _ => None,
    }
}

/// `isinstance(v, (int, float)) and not isinstance(v, bool)`.
pub fn is_num(value: Option<&Value>) -> bool {
    matches!(value, Some(Value::Number(_)))
}

/// 파이썬 `int` 값인가 — JSON 의 정수 꼴(소수점 · 지수 없음)만이다. `True` 는 `int` 의 하위형이지만 부르는 쪽이 늘 따로 거른다.
pub fn as_py_int(value: Option<&Value>) -> Option<i64> {
    match value {
        Some(Value::Number(n)) if n.is_i64() || n.is_u64() => n.as_i64(),
        _ => None,
    }
}

/// 정수 변환 `int(x)` — 0 쪽으로 자른다.
pub fn trunc_int(x: f64) -> i64 {
    x.trunc() as i64
}

/// 긴 누산기의 칸 수 — 64비트 34칸(2,176비트)은 2^-1074(가장 작은 비정규 수)부터 2^1101 까지와 부호 비트를 담는다. 유한 f64 를 2^77 개
/// 넘게 더해도 넘치지 않는다.
const LIMBS: usize = 34;

/// `math.fsum` 과 같은 값 — 수학적으로 정확한 합을 짝수 쪽 동률 규칙으로 **한 번만** 반올림한 f64. 파이썬 3.12 의 `math.fsum` 이 내는 값이 바로
/// 그것이다(`tests/parity/fsum_vectors.py` 가 파이썬으로 지은 벡터와 비트까지 맞댄다).
///
/// 산법은 Kulisch 의 긴 누산기다. 유한 f64 는 모두 2^-1074 의 정수배라서, 그 단위의 고정 소수점 정수(2의 보수, `LIMBS` 칸)에 값마다 가수를
/// 자리 맞춰 더하면 반올림 없이 정확히 쌓인다. 끝에 그 정수를 f64 로 바꿀 때만 반올림한다. 파이썬과 다른 곳은 예외 자리뿐이다 — 파이썬은
/// `inf + -inf` 에서 `ValueError`, 중간 합이 넘치면 `OverflowError` 를 던지지만 이 판은 IEEE 의 답(NaN)과 정확한 합(넘치면 ±inf)을 낸다.
/// 비용 합계에는 그런 값이 오지 않는다. 0 인 합은 파이썬처럼 늘 `+0.0` 이다.
pub fn fsum(values: impl IntoIterator<Item = f64>) -> f64 {
    let mut acc = [0u64; LIMBS];
    let mut special: Option<f64> = None;
    for x in values {
        if !x.is_finite() {
            special = Some(special.map_or(x, |s| s + x));
            continue;
        }
        let bits = x.to_bits();
        let exp = ((bits >> 52) & 0x7ff) as u32;
        let frac = bits & ((1u64 << 52) - 1);
        // 정상 수는 (2^52 + frac) × 2^(exp-1075), 비정규 수는 frac × 2^-1074 — 2^-1074 단위로 가수를 `offset` 비트 올린 정수다
        let (mantissa, offset) = if exp == 0 { (frac, 0) } else { (frac | (1u64 << 52), exp - 1) };
        if mantissa != 0 {
            accumulate(&mut acc, mantissa, offset, bits >> 63 == 1);
        }
    }
    match special {
        Some(s) => s,
        None => rounded(&acc),
    }
}

/// `acc ± mantissa × 2^offset` — 2의 보수 그대로 받아올림 · 내림을 위 칸으로 넘긴다.
fn accumulate(acc: &mut [u64; LIMBS], mantissa: u64, offset: u32, negative: bool) {
    let part = u128::from(mantissa) << (offset % 64);
    let words = [part as u64, (part >> 64) as u64];
    let mut carry = 0u64;
    let mut i = (offset / 64) as usize;
    let mut k = 0;
    while i < LIMBS && (k < words.len() || carry != 0) {
        let w = words.get(k).copied().unwrap_or(0);
        let (first, c1) = if negative { acc[i].overflowing_sub(w) } else { acc[i].overflowing_add(w) };
        let (second, c2) = if negative { first.overflowing_sub(carry) } else { first.overflowing_add(carry) };
        acc[i] = second;
        carry = u64::from(c1 || c2);
        i += 1;
        k += 1;
    }
}

fn bit_at(mag: &[u64; LIMBS], index: u32) -> bool {
    (mag[(index / 64) as usize] >> (index % 64)) & 1 == 1
}

/// `index` 아래에 켜진 비트가 있는가.
fn any_below(mag: &[u64; LIMBS], index: u32) -> bool {
    let (limb, off) = ((index / 64) as usize, index % 64);
    mag[..limb].iter().any(|w| *w != 0) || (off > 0 && mag[limb] & ((1u64 << off) - 1) != 0)
}

/// 고정 소수점 정수 → f64, 짝수 쪽 동률 반올림.
fn rounded(acc: &[u64; LIMBS]) -> f64 {
    let negative = acc[LIMBS - 1] >> 63 == 1;
    let mut mag = *acc;
    if negative {
        let mut carry = true;
        for w in mag.iter_mut() {
            let (v, c) = (!*w).overflowing_add(u64::from(carry));
            *w = v;
            carry = c;
        }
    }
    let Some(top) = mag.iter().rposition(|w| *w != 0).map(|i| i as u32 * 64 + 63 - mag[i].leading_zeros()) else { return 0.0 };
    // 맨 위 비트에서 53비트가 가수다 — 그 아래는 반올림할 꼬리다(맨 위가 52 아래면 비정규 수이고 꼬리가 없다)
    let mut shift = top.saturating_sub(52);
    let (limb, off) = ((shift / 64) as usize, shift % 64);
    let window = u128::from(mag[limb]) | (u128::from(mag.get(limb + 1).copied().unwrap_or(0)) << 64);
    let mut mantissa = ((window >> off) as u64) & ((1u64 << 53) - 1);
    if shift > 0 && bit_at(&mag, shift - 1) && (any_below(&mag, shift - 1) || mantissa & 1 == 1) {
        mantissa += 1;
        if mantissa == 1u64 << 53 {
            mantissa >>= 1;
            shift += 1;
        }
    }
    let magnitude = if mantissa < 1u64 << 52 {
        f64::from_bits(mantissa)
    } else {
        let exp_field = u64::from(shift) + 1;
        if exp_field >= 0x7ff { f64::INFINITY } else { f64::from_bits((exp_field << 52) | (mantissa & ((1u64 << 52) - 1))) }
    };
    if negative { -magnitude } else { magnitude }
}

/// 파이썬 `round(x, 6)` — 이진 값 그대로를 소수 여섯째 자리에서 짝수 쪽 반올림(정확한 산수)하고, 그 십진 글을 다시 정확히 읽는다.
pub fn round6(x: f64) -> f64 {
    if !x.is_finite() || x == 0.0 {
        return x;
    }
    let bits = x.to_bits();
    let negative = bits >> 63 != 0;
    let exp = ((bits >> 52) & 0x7ff) as i32;
    let frac = bits & ((1u64 << 52) - 1);
    let (mantissa, e) = if exp == 0 { (frac, -1074) } else { (frac | (1u64 << 52), exp - 1075) };
    if e >= 0 {
        return x;
    }
    let shift = (-e) as u32;
    let scaled = u128::from(mantissa) * 1_000_000u128;
    let q = if shift >= 127 {
        0
    } else {
        let q = scaled >> shift;
        let r = scaled & ((1u128 << shift) - 1);
        let half = 1u128 << (shift - 1);
        if r > half || (r == half && q & 1 == 1) { q + 1 } else { q }
    };
    let text = format!("{}{q}e-6", if negative { "-" } else { "" });
    text.parse().unwrap_or(x)
}

/// 파이썬 3.11 `datetime.fromisoformat` 이 받는 흔한 꼴 — `YYYY-MM-DD[T| ]HH[:MM[:SS[.f…]]][Z|±HH[:MM[:SS]]]`.
/// 시간대가 없으면 `Naive`, 있으면 `Aware` 다. 날짜만 있는 글은 부르는 쪽이 먼저 거른다(`len <= 10`).
pub enum IsoMoment {
    Naive(NaiveDateTime),
    Aware(DateTime<FixedOffset>),
}

fn digits(text: &str, n: usize) -> Option<u32> {
    (text.len() == n && text.bytes().all(|b| b.is_ascii_digit())).then(|| text.parse().ok()).flatten()
}

pub fn parse_iso(text: &str) -> Option<IsoMoment> {
    let bytes = text.as_bytes();
    if bytes.len() < 10 || !text.is_char_boundary(10) {
        return None;
    }
    let date = {
        let (y, m, d) = (digits(&text[0..4], 4)?, digits(&text[5..7], 2)?, digits(&text[8..10], 2)?);
        if bytes[4] != b'-' || bytes[7] != b'-' {
            return None;
        }
        NaiveDate::from_ymd_opt(y as i32, m, d)?
    };
    if bytes.len() == 10 {
        return Some(IsoMoment::Naive(date.and_time(NaiveTime::MIN)));
    }
    if !text.is_char_boundary(11) {
        return None;
    }
    let rest = &text[11..];
    if !matches!(bytes[10], b'T' | b' ') {
        return None;
    }
    let tz_at = rest.find(['Z', 'z', '+', '-']);
    let (clock, tz) = match tz_at {
        Some(i) => (&rest[..i], Some(&rest[i..])),
        None => (rest, None),
    };
    let (hms, fraction) = match clock.split_once(['.', ',']) {
        Some((a, f)) => (a, Some(f)),
        None => (clock, None),
    };
    let parts: Vec<&str> = hms.split(':').collect();
    let hour = digits(parts.first()?, 2)?;
    let minute = parts.get(1).map(|m| digits(m, 2)).unwrap_or(Some(0))?;
    let second = parts.get(2).map(|s| digits(s, 2)).unwrap_or(Some(0))?;
    if parts.len() > 3 || (fraction.is_some() && parts.len() != 3) {
        return None;
    }
    let micros = match fraction {
        Some(f) if !f.is_empty() && f.len() <= 9 && f.bytes().all(|b| b.is_ascii_digit()) => {
            let padded = format!("{f:0<6}");
            padded[..6].parse::<u32>().ok()?
        }
        Some(_) => return None,
        None => 0,
    };
    let time = NaiveTime::from_hms_micro_opt(hour, minute, second, micros)?;
    let naive = date.and_time(time);
    let Some(tz) = tz else { return Some(IsoMoment::Naive(naive)) };
    if tz.eq_ignore_ascii_case("z") {
        return Some(IsoMoment::Aware(FixedOffset::east_opt(0)?.from_utc_datetime(&naive)));
    }
    let sign = if tz.starts_with('-') { -1 } else { 1 };
    let body = &tz[1..];
    let (oh, om, os) = if body.contains(':') {
        let p: Vec<&str> = body.split(':').collect();
        (digits(p.first()?, 2)?, p.get(1).map(|v| digits(v, 2)).unwrap_or(Some(0))?, p.get(2).map(|v| digits(v, 2)).unwrap_or(Some(0))?)
    } else {
        match body.len() {
            2 => (digits(body, 2)?, 0, 0),
            4 => (digits(&body[..2], 2)?, digits(&body[2..], 2)?, 0),
            6 => (digits(&body[..2], 2)?, digits(&body[2..4], 2)?, digits(&body[4..], 2)?),
            _ => return None,
        }
    };
    let offset = FixedOffset::east_opt(sign * (oh as i32 * 3600 + om as i32 * 60 + os as i32))?;
    offset.from_local_datetime(&naive).single().map(IsoMoment::Aware)
}

/// 시간대 없는 시각을 읽는 자리 — run.json 이 로컬 `datetime.now()` 로 적은 값이다. 시험은 시간대를 못 박는다.
#[derive(Clone, Copy, Debug, Default)]
pub enum LocalZone {
    #[default]
    System,
    Fixed(FixedOffset),
}

impl LocalZone {
    pub fn to_utc(self, naive: NaiveDateTime) -> Option<DateTime<Utc>> {
        match self {
            LocalZone::Fixed(offset) => offset.from_local_datetime(&naive).single().map(|d| d.with_timezone(&Utc)),
            LocalZone::System => Local.from_local_datetime(&naive).earliest().map(|d| d.with_timezone(&Utc)),
        }
    }

    pub fn today(self) -> NaiveDate {
        match self {
            LocalZone::Fixed(offset) => Utc::now().with_timezone(&offset).date_naive(),
            LocalZone::System => Local::now().date_naive(),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn fsum_is_exact_like_python() {
        assert_eq!(fsum([0.1; 10]), 1.0);
        assert_eq!(fsum([1e100, 1.0, -1e100, 1e-100, 1e50, -1.0, -1e50]), 1e-100);
        assert_eq!(fsum([1e-16, 1.0, 1e16]), 10000000000000002.0);
        assert_eq!(fsum([]).to_bits(), 0.0f64.to_bits());
        // 파이썬 3.12 에서 잰 값 — 0 인 합은 늘 +0.0 이고, 비정규 수 하나는 그대로다
        assert_eq!(fsum([-0.0, -0.0]).to_bits(), 0.0f64.to_bits());
        assert_eq!(fsum([1.0, -1.0]).to_bits(), 0.0f64.to_bits());
        assert_eq!(fsum([-5e-324]), -5e-324);
        assert_eq!(fsum([f64::INFINITY, 1.0]), f64::INFINITY);
        assert!(fsum([f64::NAN, 1.0]).is_nan());
        assert_eq!(fsum([f64::MAX, f64::MAX]), f64::INFINITY, "a sum past f64 is infinite (Python raises OverflowError)");
        assert_eq!(fsum([f64::MAX, f64::MAX, -f64::MAX]), f64::MAX, "the long accumulator does not overflow in between");
    }

    /// `tests/parity/fsum_vectors.py` 의 `Rng` 와 같은 splitmix64 수열.
    struct SplitMix(u64);

    impl SplitMix {
        fn next(&mut self) -> u64 {
            self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
            let mut z = self.0;
            z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
            z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
            z ^ (z >> 31)
        }
    }

    /// 생성기의 `value` 와 같은 순서로 수열을 쓴다.
    fn vector_value(rng: &mut SplitMix, previous: &[f64]) -> f64 {
        let mode = rng.next() % 6;
        if mode == 2 && !previous.is_empty() {
            return -previous[(rng.next() % previous.len() as u64) as usize];
        }
        if mode == 3 && !previous.is_empty() {
            return previous[(rng.next() % previous.len() as u64) as usize] * f64::from_bits(((1023 - 53) as u64) << 52);
        }
        let r = rng.next();
        let exp = match mode {
            4 => 0,
            1 => 23 + rng.next() % 1951,
            _ => 983 + rng.next() % 81,
        };
        f64::from_bits(((r >> 63) << 63) | (exp << 52) | (r & ((1u64 << 52) - 1)))
    }

    #[test]
    fn fsum_matches_python_bit_for_bit() {
        let doc: Value = serde_json::from_str(include_str!("../../tests/parity/fsum_vectors.json")).unwrap();
        let mut rng = SplitMix(doc["seed"].as_u64().unwrap());
        let sums = doc["sums"].as_array().unwrap();
        assert_eq!(sums.len() as u64, doc["cases"].as_u64().unwrap());
        for (case, want) in sums.iter().enumerate() {
            let mut values = Vec::new();
            for _ in 0..1 + rng.next() % 16 {
                let v = vector_value(&mut rng, &values);
                values.push(v);
            }
            let got = format!("{:016x}", fsum(values.iter().copied()).to_bits());
            assert_eq!(got, want.as_str().unwrap(), "case {case}: {values:?}");
        }
    }

    #[test]
    fn round6_ties_go_to_even_on_the_exact_binary_value() {
        assert_eq!(round6(0.0078125), 0.007812);
        assert_eq!(round6(0.0234375), 0.023438);
        assert_eq!(round6(1.0000005), 1.000001);
        assert_eq!(round6(2.675e-5), 2.7e-5);
        assert_eq!(round6(-0.0000004), -0.0);
        assert!(round6(-0.0000004).is_sign_negative());
        assert_eq!(round6(123_456_789.123_456_79), 123456789.123457);
        assert_eq!(round6(1e300), 1e300);
    }

    #[test]
    fn float_repr_matches_python() {
        assert_eq!(py_float_repr(1.0), "1.0");
        assert_eq!(py_float_repr(0.1), "0.1");
        assert_eq!(py_float_repr(1e-05), "1e-05");
        assert_eq!(py_float_repr(1e16), "1e+16");
        assert_eq!(py_float_repr(123.5), "123.5");
    }

    #[test]
    fn iso_moments_parse_like_fromisoformat() {
        assert!(matches!(parse_iso("2026-11-27T10:20:30.123456"), Some(IsoMoment::Naive(_))));
        assert!(matches!(parse_iso("2026-11-27 10:20"), Some(IsoMoment::Naive(_))));
        let Some(IsoMoment::Aware(at)) = parse_iso("2026-11-27T10:20:30+09:00") else { panic!() };
        assert_eq!(at.with_timezone(&Utc).to_rfc3339(), "2026-11-27T01:20:30+00:00");
        assert!(matches!(parse_iso("2026-11-27T10:20:30Z"), Some(IsoMoment::Aware(_))));
        assert!(parse_iso("2026-13-01T00:00:00").is_none());
        assert!(parse_iso("yesterday at noon").is_none());
    }
}
