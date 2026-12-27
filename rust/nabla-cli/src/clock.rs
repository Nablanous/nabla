//! UTC 시각 글 — 감사 기록의 `ts`(`2026-11-27T01:02:03.456Z`)와 날짜별 파일 이름(`2026-11-27`). 달력 계산은 Howard Hinnant 의
//! `civil_from_days` 다(그레고리력, 1970-01-01 기준 날 수 → 연 · 월 · 일).

use std::time::{SystemTime, UNIX_EPOCH};

pub struct Stamp {
    pub date: String,
    pub iso_ms: String,
}

fn civil_from_days(days: i64) -> (i64, u32, u32) {
    let z = days + 719_468;
    let era = z.div_euclid(146_097);
    let doe = z.rem_euclid(146_097);
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let day = (doy - (153 * mp + 2) / 5 + 1) as u32;
    let month = if mp < 10 { mp + 3 } else { mp - 9 } as u32;
    let year = yoe + era * 400 + i64::from(month <= 2);
    (year, month, day)
}

pub fn stamp_at(millis: i64) -> Stamp {
    let secs = millis.div_euclid(1000);
    let ms = millis.rem_euclid(1000);
    let (year, month, day) = civil_from_days(secs.div_euclid(86_400));
    let sod = secs.rem_euclid(86_400);
    let date = format!("{year:04}-{month:02}-{day:02}");
    let iso_ms = format!("{date}T{:02}:{:02}:{:02}.{ms:03}Z", sod / 3600, (sod % 3600) / 60, sod % 60);
    Stamp { date, iso_ms }
}

pub fn now() -> Stamp {
    let millis = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_millis() as i64).unwrap_or(0);
    stamp_at(millis)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn formats_known_instants() {
        let s = stamp_at(0);
        assert_eq!((s.date.as_str(), s.iso_ms.as_str()), ("1970-01-01", "1970-01-01T00:00:00.000Z"));
        let s = stamp_at(1_795_741_323_456);
        assert_eq!(s.iso_ms, "2026-11-27T01:02:03.456Z");
        let leap = stamp_at(951_782_400_000);
        assert_eq!(leap.date, "2000-02-29");
    }
}
