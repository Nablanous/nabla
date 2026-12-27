"""WSL 어댑터: `crontab -l`, `systemctl --user list-timers`, 사용자 서비스.

모든 명령은 `wsl -d <distro> --exec ...`(셸 없음)로 읽기 전용 러너를 지나 실행된다.
멈춰 있는 배포판을 조회하면 그 배포판이 부팅되고 부팅 명령·서비스가 돌기 때문에
**이미 실행 중인** 배포판만 조회한다. 명시적으로 지정한 배포판도 실행 중 목록
(`wsl -l --running -q`)에 없으면 거절하고, 그 조회 자체가 실패하면 어느 배포판에도
들어가지 않는다. 수집 도중 배포판이 멈출 수 있으므로 각 exec 직전에도 실행 중 목록을
다시 읽는다(_guard_running — 이 경쟁은 원자적 API 가 없어 좁힐 뿐 없애지는 못한다).

배포판 이름은 공식 배포판 이름(Ubuntu · Debian …)만 그대로 내고, `wsl --import` 로 사용자가
지은 이름은 사람 이름일 수 있어 distro-<해시> 로 바꾼다. 오류 항목에는 어느 배포판이든
꼬리표만 싣는다(줄의 details.distro_ref 와 같은 꼬리표다)."""

from __future__ import annotations

import json
import re
from datetime import datetime, tzinfo
from typing import Any, Callable

from ..classify import Rules
from ..errors import error
from ..model import Automation, last_result, stable_id
from ..redact import anon_tag
from ..runner import UNIT_RE, CommandResult, run_readonly, wsl_lines
from ..timeutil import CRON_MACROS, cron_display, cron_next, from_epoch_usec, iso, parse_systemd_text_ts

Run = Callable[[list[str]], CommandResult]

SHOW_PROPS = "Id,Description,FragmentPath,UnitFileState,ActiveState,SubState,Result,ExecMainStatus,ExecMainStartTimestamp,ExecMainExitTimestamp,TimersCalendar,TimersMonotonic,Triggers"
DEFAULT_EXCLUDE_DISTROS = re.compile(r"^docker-desktop", re.I)
_ENV_LINE = re.compile(r"^\s*[A-Za-z_][A-Za-z0-9_]*\s*=")
_CRON_TZ_LINE = re.compile(r"^\s*CRON_TZ\s*=\s*(.*?)\s*$")

# `wsl --install` · 스토어가 붙이는 공식 배포판 이름 — 사람이 지은 이름이 아니라 그대로 낸다
_PUBLIC_DISTRO = re.compile(
    r"Ubuntu(?:-\d{2}\.\d{2})?|Debian|kali-linux|archlinux"
    r"|openSUSE-(?:Tumbleweed|Leap-\d+(?:\.\d+)?)|SUSE-Linux-Enterprise-(?:Server-)?\d+(?:\.\d+)?(?:-SP\d+)?"
    r"|OracleLinux_\d+_\d+|AlmaLinux-(?:Kitten-)?\d+(?:\.\d+)?|FedoraLinux-\d+"
)


def distro_label(distro: str) -> str:
    """배포판을 출력에 쓸 라벨: 공식 이름은 그대로, 그 밖의 이름은 distro-<해시>."""
    return distro if _PUBLIC_DISTRO.fullmatch(distro) else anon_tag("distro", distro)


def _wsl(distro: str, *inner: str) -> list[str]:
    return ["wsl", "-d", distro, "--exec", *inner]


_lines = wsl_lines


class _DistroWentAway(Exception):
    """exec 직전 재확인에서 배포판이 실행 중 목록에 없거나 재확인 자체가 실패했을 때.

    오류 항목에 실을 고정 설명(phrase)과 정수 반환 코드(rc)만 든다 — stderr · 예외 본문은
    경로 · 개인 글이 들 수 있어 예외에 싣지 않는다."""

    def __init__(self, phrase: str, rc: int | None = None) -> None:
        super().__init__(phrase)
        self.phrase = phrase
        self.rc = rc


def _skip_err(source: str, distro: str, e: _DistroWentAway) -> dict[str, str]:
    return error(source, e.phrase, ref=anon_tag("distro", distro), rc=e.rc)


def _guard_running(distro: str, run: Run) -> Run:
    """배포판 하나를 위한 exec 가드 러너: 매 `wsl -d <distro> --exec ...` 직전에
    `wsl -l --running -q` 로 그 배포판이 여전히 실행 중인지 다시 확인한다.

    수집 시작 때 잡은 실행 중 목록은 조회 도중 낡을 수 있다 — 배포판이 중간에 멈춘 채로
    exec 하면 그 배포판이 다시 부팅된다. 목록에 없거나 재확인이 실패하면 exec 하지 않고
    _DistroWentAway 를 던진다. 확인과 exec 사이에 배포판이 멈출 틈은 원자적 API 가 없어
    남는다 — 이 가드는 경쟁을 없애지 못하고 좁힐 뿐이다."""

    def guarded(argv: list[str]) -> CommandResult:
        if getattr(run, "checks_running", False):
            try:
                return run(argv)
            except RuntimeError as exc:
                if "no longer running" in str(exc):
                    raise _DistroWentAway("distro stopped mid-collect, skipped") from exc
                raise
        res = run(["wsl", "-l", "--running", "-q"])
        if res.returncode != 0:
            raise _DistroWentAway("cannot re-check running distros, skipped", res.returncode)
        if distro not in _lines(res.stdout):
            raise _DistroWentAway("distro stopped mid-collect, skipped")
        return run(argv)

    return guarded


def list_distros(run: Run) -> tuple[list[str], dict[str, str] | None]:
    """실행 중인 배포판 목록과 오류를 함께 돌려준다.

    조회가 실패하면 ([], 오류) 다 — 멈춘 배포판을 깨우지 않으려면 호출부는 이 경우
    어느 배포판에도 들어가지 말아야 한다."""
    res = run(["wsl", "-l", "--running", "-q"])
    if res.returncode != 0:
        # stderr 본문은 개인 글이 될 수 있어 버리고 정수 반환 코드만 남긴다
        return [], error("wsl", "cannot list running distros", rc=res.returncode)
    return [d for d in _lines(res.stdout) if not DEFAULT_EXCLUDE_DISTROS.match(d)], None


# ---------------------------------------------------------------- crontab
def parse_crontab(text: str, distro: str, now: datetime) -> list[Automation]:
    items: list[Automation] = []
    label = distro_label(distro)
    cron_tz: str | None = None  # 그 지점까지의 CRON_TZ 값 — 빈 값(CRON_TZ=)은 해제다
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        cron_tz_line = _CRON_TZ_LINE.match(line)
        if cron_tz_line:
            # cronie: CRON_TZ 는 cron 표의 시간대, TZ 는 잡의 환경 변수다 —
            # TZ 줄은 이 상태를 건드리지 않고 아래의 일반 환경 줄로 건너뛴다
            val = cron_tz_line.group(1).strip("\"'")
            cron_tz = val or None
            continue
        if _ENV_LINE.match(line):
            continue
        if line.startswith("@"):
            parts = line.split(None, 1)
            expr, cmd = parts[0].lower(), (parts[1] if len(parts) > 1 else "")
            if expr != "@reboot" and expr not in CRON_MACROS:
                continue
        else:
            parts = line.split(None, 5)
            if len(parts) < 6:
                continue
            expr, cmd = " ".join(parts[:5]), parts[5]
        next_dt, note = None, None
        # note 는 고정 문구다 — CRON_TZ 값 · 파싱 예외 본문(식의 토큰)은 crontab 의 글이라 싣지 않는다
        # (식 자체는 schedule 에 있다)
        if cron_tz and expr != "@reboot":
            # 평가기가 CRON_TZ 시간대를 적용하지 못하므로, 몇 시간 어긋날 수 있는
            # 호스트 시간대 기준 next_run 을 내지 않는다 (조사 문서 규칙)
            note = "next_run not computed: CRON_TZ override is not applied"
        else:
            try:
                next_dt = cron_next(expr, now)
            except ValueError:
                note = "next_run not computed: unsupported cron expression"
        items.append(
            Automation(
                agent=None,
                kind="service" if expr == "@reboot" else "routine",
                # 식이 cron 모양이 아닌 줄(손으로 고친 스풀 파일의 깨진 줄)은 식 대신 고정 표지다
                schedule="at boot" if expr == "@reboot" else cron_display(expr),
                next_run=iso(next_dt),
                last_result=last_result("unknown", detail="cron keeps no run history"),
                source="wsl_crontab",
                enabled=True,
                # id 는 날 배포판 이름과 줄 내용에서 짓는다 — 줄이 움직여도 같은 줄은 같은 id 다
                id=stable_id("wsl_crontab", distro, f"{expr} {cmd}"),
                name=f"crontab entry {lineno}",
                status=None,
                source_ref=f"{label}:crontab:{lineno}",
                details={"distro": label, "distro_ref": anon_tag("distro", distro), **({"note": note} if note else {})},
                _match_text=cmd,
            )
        )
    return items


# ---------------------------------------------------------------- systemd
def parse_show(text: str) -> dict[str, dict[str, Any]]:
    """systemctl show의 빈 줄 구분 블록을 읽는다. 반복 키는 목록으로 모은다."""
    units: dict[str, dict[str, Any]] = {}
    for block in re.split(r"\n\s*\n", text.replace("\r", "")):
        props: dict[str, Any] = {}
        for ln in block.splitlines():
            if "=" not in ln:
                continue
            k, v = ln.split("=", 1)
            if k in props:
                props[k] = (props[k] if isinstance(props[k], list) else [props[k]]) + [v]
            else:
                props[k] = v
        if props.get("Id"):
            units[props["Id"]] = props
    return units


def _as_list(v: Any) -> list[str]:
    return v if isinstance(v, list) else ([v] if v else [])


def timer_schedule(props: dict[str, Any]) -> str | None:
    parts: list[str] = []
    for v in _as_list(props.get("TimersCalendar")):
        m = re.search(r"\{\s*(\w+)=([^;]+?)\s*;", v)
        if m:
            parts.append(f"{m.group(1)}={m.group(2).strip()}")
    for v in _as_list(props.get("TimersMonotonic")):
        m = re.search(r"\{\s*(\w+?)U?Sec=([^;]+?)\s*;", v)
        if m:
            parts.append(f"{m.group(1)}Sec={m.group(2).strip()}")
    return "; ".join(parts) or None


def parse_list_timers_json(text: str, tz: tzinfo) -> list[dict[str, Any]]:
    """`list-timers --output=json` 을 읽는다. 배열이 아니면 ValueError(호출부가 오류로 남긴다).

    행 하나가 깨져도(객체가 아님 · unit 이 글이 아님) 그 행만 버리고, 시각 하나가 범위 밖이면
    (2^64-1, 1e309 = inf) 그 시각만 None 이다 — 같은 배치의 건강한 타이머는 남는다."""
    data = json.loads(text or "[]")
    if not isinstance(data, list):
        raise ValueError("list-timers JSON is not an array")
    out = []
    for t in data:
        if not isinstance(t, dict) or not isinstance(t.get("unit"), str):
            continue
        activates = t.get("activates")
        out.append({
            "unit": t["unit"],
            "activates": activates if isinstance(activates, str) else None,
            "next": from_epoch_usec(t.get("next"), tz),
            "last": from_epoch_usec(t.get("last"), tz),
        })
    return out


def parse_list_units_json(text: str) -> list[str]:
    """`list-units --output=json` 에서 .service 유닛 이름만 뽑는다. 깨진 행은 그 행만 버린다."""
    data = json.loads(text)
    if not isinstance(data, list):
        raise ValueError("list-units JSON is not an array")
    return [u["unit"] for u in data if isinstance(u, dict) and isinstance(u.get("unit"), str) and u["unit"].endswith(".service")]


_TS_TOKEN = (
    re.compile(r"[A-Z][a-z]{2}"),       # 요일 (Mon)
    re.compile(r"\d{4}-\d{2}-\d{2}"),   # 날짜
    re.compile(r"\d{2}:\d{2}:\d{2}"),   # 시각 — 초까지 갖춰야 유효하다
    re.compile(r"[A-Za-z0-9+:-]+"),     # 시간대 토큰
)
_PLACEHOLDER = ("-", "n/a")


def _ts4(toks: list[str], i: int) -> str | None:
    """toks[i:i+4] 가 (요일 날짜 시각 시간대) 모양이면 합친 원문을, 아니면 None."""
    quad = toks[i : i + 4]
    if len(quad) == 4 and all(p.fullmatch(t) for p, t in zip(_TS_TOKEN, quad)):
        return " ".join(quad)
    return None


def _split_next_last(head: str) -> tuple[str | None, str | None, bool]:
    """list-timers 행의 UNIT 열 앞부분(head)을 왼쪽부터 걸으며 NEXT · LAST 를 위치대로 뽑는다.

    첫 유효 시각은 NEXT, 그 다음 유효 시각은 LAST 다. NEXT 자리가 자리 표시(-·n/a)이면 첫
    유효 시각은 LAST 가 된다. NEXT 자리에 자리 표시도 유효 시각도 아닌 글(예: 초가 빠진
    시각)이 있으면 next=None 에 세 번째 반환값 True — LAST 를 NEXT 로 승격하지 않는다."""
    toks = head.split()
    next_raw: str | None = None
    last_raw: str | None = None
    bad_next = False
    next_done = False  # NEXT 슬롯을 확정했는가
    i = 0
    while i < len(toks) and last_raw is None:
        if toks[i] in _PLACEHOLDER:
            next_done = True
            i += 1
            continue
        stamp = _ts4(toks, i)
        if stamp is not None:
            if not next_done:
                next_raw = stamp
                next_done = True
            else:
                last_raw = stamp
            i += 4
            continue
        if not next_done:
            bad_next = True
            next_done = True
        i += 1
    return next_raw, last_raw, bad_next


def parse_list_timers_text(text: str, tz: tzinfo) -> list[dict[str, Any]]:
    """JSON 출력이 없는 구형 systemd의 timer 표를 읽는다."""
    out = []
    for ln in text.splitlines():
        m = re.search(r"(\S+\.timer)\s+(\S+)\s*$", ln)
        if not m:
            continue
        head = ln[: m.start()]
        nxt, last, bad_next = _split_next_last(head)
        next_at = parse_systemd_text_ts(nxt, tz) if nxt else None
        entry = {
            "unit": m.group(1),
            "activates": m.group(2),
            "next": next_at,
            "last": parse_systemd_text_ts(last, tz) if last else None,
        }
        if (nxt and next_at is None) or bad_next:
            # NEXT 를 해석하지 못하면(모양이 다르거나 시간대가 낯설거나 모호하면 — PST 등) 어림한 시각 대신 null + 설명을 낸다
            entry["note"] = "next_run not computed: unsupported timestamp or timezone in list-timers text"
        out.append(entry)
    return out


def parse_list_units_text(text: str) -> list[str]:
    """--output=json 이 없는 구형(systemd < 251)을 위한 폴백: 첫 열이 유닛 이름이다."""
    units: list[str] = []
    for ln in text.splitlines():
        toks = ln.strip().lstrip("●").strip().split(None, 1)
        if toks and toks[0].endswith(".service"):
            units.append(toks[0])
    return units


def _service_result(svc: dict[str, Any], last_at: str | None) -> dict:
    active = svc.get("ActiveState")
    res = svc.get("Result")
    code = svc.get("ExecMainStatus")
    if active in ("active", "activating", "reloading") and svc.get("SubState") in ("running", "start", "auto-restart"):
        if svc.get("SubState") == "auto-restart":
            return last_result("error", last_at, code, f"restarting (result={res})")
        return last_result("running", last_at)
    if active == "failed" or (res and res != "success"):
        return last_result("error", last_at, code, f"result={res}")
    if last_at is None:
        return last_result("never")
    if code not in (None, "", "0"):
        return last_result("error", last_at, code, "non-zero exit")
    return last_result("ok", last_at, code or None)


def collect_systemd(distro: str, run: Run, tz: tzinfo) -> tuple[list[Automation], list[dict[str, str]]]:
    # 타이머 · 서비스 · show 조회는 서로 독립적이다 — 하나가 실패해도 나머지는 계속 모은다.
    # run 은 호출부가 _guard_running 으로 감싼 러너다 — 각 exec(list-timers 두 시도,
    # list-units 두 시도, show) 직전에 배포판이 여전히 실행 중인지 다시 확인한다.
    # 오류에는 배포판 이름 대신 꼬리표 · 고정 설명 · 예외 타입 이름이나 반환 코드만 싣는다
    ref = anon_tag("distro", distro)
    errors: list[dict[str, str]] = []
    timers: list[dict[str, Any]] = []
    try:
        res = run(_wsl(distro, "systemctl", "--user", "list-timers", "--all", "--no-pager", "--output=json"))
        if res.returncode == 0 and res.stdout.strip().startswith("["):
            timers = parse_list_timers_json(res.stdout, tz)
        else:
            res2 = run(_wsl(distro, "systemctl", "--user", "list-timers", "--all", "--no-pager"))
            if res2.returncode == 0:
                timers = parse_list_timers_text(res2.stdout, tz)
            else:
                errors.append(error("wsl_systemd_timer", "list-timers failed", ref=ref, rc=res2.returncode))
    except _DistroWentAway as e:
        errors.append(_skip_err("wsl_systemd_timer", distro, e))
    except Exception as e:  # noqa: BLE001
        errors.append(error("wsl_systemd_timer", "list-timers failed", ref=ref, exc=e))

    services: list[str] = []
    try:
        res3 = run(_wsl(distro, "systemctl", "--user", "list-units", "--type=service", "--all", "--no-pager", "--output=json"))
        if res3.returncode == 0 and res3.stdout.strip().startswith("["):
            services = parse_list_units_json(res3.stdout)
        else:
            res4 = run(_wsl(distro, "systemctl", "--user", "list-units", "--type=service", "--all", "--no-pager"))
            if res4.returncode == 0:
                services = parse_list_units_text(res4.stdout)
            else:
                errors.append(error("wsl_systemd_service", "list-units failed", ref=ref, rc=res4.returncode))
    except _DistroWentAway as e:
        errors.append(_skip_err("wsl_systemd_service", distro, e))
    except Exception as e:  # noqa: BLE001
        errors.append(error("wsl_systemd_service", "list-units failed", ref=ref, exc=e))

    activated = {t["activates"] for t in timers if t.get("activates")}
    # show 는 유닛을 한 명령에 몰아 묻는다 — 허용 목록(UNIT_RE)에 안 맞는 이름이 하나라도 섞이면
    # 명령 전체가 거절돼 모든 유닛의 속성을 잃으므로 그런 이름은 미리 뺀다(그 줄은 속성 없이 남는다)
    wanted = sorted(u for u in {t["unit"] for t in timers} | activated | set(services) if UNIT_RE.match(u))
    props: dict[str, dict[str, Any]] = {}
    if wanted:
        try:
            res5 = run(_wsl(distro, "systemctl", "--user", "show", "-p", SHOW_PROPS, "--no-pager", *wanted))
            if res5.returncode == 0:
                props = parse_show(res5.stdout)
            else:
                errors.append(error("wsl_systemd", "systemctl show failed", ref=ref, rc=res5.returncode))
        except _DistroWentAway as e:
            errors.append(_skip_err("wsl_systemd", distro, e))
        except Exception as e:  # noqa: BLE001
            errors.append(error("wsl_systemd", "systemctl show failed", ref=ref, exc=e))
    return build_systemd_items(distro, timers, services, props, tz), errors


def build_systemd_items(
    distro: str,
    timers: list[dict[str, Any]],
    services: list[str],
    props: dict[str, dict[str, Any]],
    tz: tzinfo,
) -> list[Automation]:
    # 보내는 name 은 언제나 유닛 id(안전한 라벨)다 — systemd 의 Description 은 사람 이름처럼
    # 비밀 패턴이 못 잡는 개인 정보가 든 자유 글이라 아예 보내지 않는다
    items: list[Automation] = []
    label = distro_label(distro)
    ref = anon_tag("distro", distro)
    activated = {t["activates"] for t in timers if t.get("activates")}
    for t in timers:
        unit = t["unit"]
        p = props.get(unit, {})
        svc = props.get(t.get("activates") or "", {})
        last_at = iso(t.get("last"))
        timer_details = {"distro": label, "distro_ref": ref, "activates": t.get("activates"), "unit_file_state": p.get("UnitFileState")}
        if t.get("note"):
            timer_details["note"] = t["note"]
        items.append(
            Automation(
                agent=None,
                kind="routine",
                schedule=timer_schedule(p),
                next_run=iso(t.get("next")),
                last_result=_service_result(svc, last_at) if svc else (last_result("unknown", last_at) if last_at else last_result("never")),
                source="wsl_systemd_timer",
                enabled=(p.get("ActiveState") == "active") if p else None,
                id=stable_id("wsl_systemd_timer", distro, unit),
                name=unit,
                status=p.get("SubState") or None,
                source_ref=f"{label}:{unit}",
                details=timer_details,
                _match_text=p.get("FragmentPath", ""),
            )
        )
    for unit in services:
        if unit in activated:
            continue  # 타이머 행이 이미 나타낸다
        p = props.get(unit, {})
        start = p.get("ExecMainStartTimestamp") or ""
        start_at = iso(parse_systemd_text_ts(start, tz)) if start else None
        ufs = p.get("UnitFileState")
        svc_details = {"distro": label, "distro_ref": ref, "unit": unit, "unit_file_state": ufs}
        if start and start_at is None:
            # 시작 시각 문자열은 있는데 해석에 실패한 경우 — 어림한 시각 대신 설명을 낸다
            svc_details["note"] = "last start time not computed: unsupported timestamp or timezone"
        items.append(
            Automation(
                agent=None,
                kind="service",
                schedule="always-on" if ufs == "enabled" else "manual",
                next_run=None,
                last_result=_service_result(p, start_at),
                source="wsl_systemd_service",
                enabled=(ufs == "enabled") if ufs else None,
                id=stable_id("wsl_systemd_service", distro, unit),
                name=unit,
                status=f"{p.get('ActiveState')}/{p.get('SubState')}" if p else None,
                source_ref=f"{label}:{unit}",
                details=svc_details,
                _match_text=p.get("FragmentPath", ""),
            )
        )
    return items


def collect(
    rules: Rules,
    tz: tzinfo,
    run: Run = run_readonly,
    distros: list[str] | None = None,
    now: datetime | None = None,
) -> tuple[list[Automation], list[dict[str, str]]]:
    items: list[Automation] = []
    errors: list[dict[str, str]] = []
    now = now or datetime.now(tz)
    try:
        running, list_error = list_distros(run)
    except FileNotFoundError:
        return [], [error("wsl", "wsl.exe not available on this host")]
    except Exception as e:  # noqa: BLE001
        # 예외 본문(str(e))은 경로 · 개인 글이 들 수 있어 싣지 않는다 — 타입 이름만 남긴다
        return [], [error("wsl", "cannot list running distros", exc=e)]
    if list_error is not None:
        # 실행 중 목록을 모르면 멈춘 배포판을 깨울 위험이 있으니 아무것도 실행하지 않는다
        return [], [list_error]
    if distros:
        targets = []
        for d in distros:
            if d in running:
                targets.append(d)
            else:
                # 거절한 배포판 이름(사용자가 준 글)은 싣지 않고 꼬리표만 낸다
                errors.append(error("wsl", "distro is not running, skipped", ref=anon_tag("distro", d)))
    else:
        targets = running
    for d in targets:
        ref = anon_tag("distro", d)
        # exec 마다 배포판이 여전히 실행 중인지 다시 확인하는 가드로 감싼다 —
        # 수집 도중 멈춘 배포판에 exec 하면 그 배포판이 다시 부팅된다 (TOCTOU 완화)
        guarded = _guard_running(d, run)
        # crontab 과 systemd 조회는 서로 독립적이다 — 한쪽 실패가 다른 쪽을 막지 않는다
        try:
            res = guarded(_wsl(d, "crontab", "-l"))
            if res.returncode == 0:
                items.extend(parse_crontab(res.stdout, d, now))
            elif "no crontab" not in (res.stderr + res.stdout).lower():
                # stderr 본문은 개인 글이 될 수 있어 버리고 정수 반환 코드만 남긴다
                errors.append(error("wsl_crontab", "crontab -l failed", ref=ref, rc=res.returncode))
        except _DistroWentAway as e:
            errors.append(_skip_err("wsl_crontab", d, e))
        except Exception as e:  # noqa: BLE001
            errors.append(error("wsl_crontab", "crontab -l failed", ref=ref, exc=e))
        try:
            sys_items, sys_errors = collect_systemd(d, guarded, tz)
            items.extend(sys_items)
            errors.extend(sys_errors)
        except Exception as e:  # noqa: BLE001
            errors.append(error("wsl_systemd", "systemd collect failed", ref=ref, exc=e))
    return items, errors
