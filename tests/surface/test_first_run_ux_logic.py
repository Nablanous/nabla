"""계정 얼굴(D512)의 순수 판정 - `frontend/src/features/profile/profile.js` 를 node 로 불러 잰다.

화면(레일의 계정 항목 · 계정 메뉴의 머리)은 얼굴 · 이름 · 메일을 전부 이 모듈에서 받는다. 눈으로는 안 보이는 경계를 표로 잠근다.
옛 첫 실행 환영 창 · 둘러보기의 판정(`onboardingFlow.js`)은 그 창들과 함께 걷었다(D698 D12):

  · `initialsOf` - 머리글자(첫 낱말과 마지막 낱말의 첫 글자, 기호 · 이모지로 시작하면 그 다음 글자, 이름이 없으면 메일 앞부분).
  · `safePicture` - 믿을 수 있는 사진 주소(Google 사진 호스트의 https 만 - 평문 · 다른 호스트 · 사용자 정보 · 다른 포트 · 공백은 빈 글).
  · `profileOf` - 입구의 상태와 계정 세션의 내 정보 → 그릴 프로필(이름을 모르면 기본 이름 · 머리글자 없음, 메일은 계정 세션의 것만, 역할 · 자리).
  · `lib/connectAccountState.js` - 계정 메뉴의 Nabla Account 줄(`accountRow` · `runSignOut`)과 그 상태 읽기의 순서(`watchConnectAccount`).
  · `connectModel.rosterWithAdded` - 들인 계정이 로스터를 다시 읽기 전에도 그 구독 줄 아래에 서는 자리 문서.

Playwright 는 CI 에서 돌지 않으므로 이 판정들의 CI 그물은 이 파일이다. node 가 없으면 skip 이다(`NABLA_REQUIRE_FRONTEND_TOOLS` 가 있으면 실패).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

import pytest

from _paths import REPO_ROOT

PROFILE = REPO_ROOT / "frontend" / "src" / "features" / "profile" / "profile.js"
CONNECT_STATE = REPO_ROOT / "frontend" / "src" / "lib" / "connectAccountState.js"
CONNECT_MODEL = REPO_ROOT / "frontend" / "src" / "features" / "agent-hub" / "connect" / "connectModel.js"

PRELUDE = f"""
import {{ pathToFileURL }} from 'node:url'
const profile = await import(pathToFileURL({json.dumps(PROFILE.as_posix())}).href)
const connect = await import(pathToFileURL({json.dumps(CONNECT_STATE.as_posix())}).href)
const model = await import(pathToFileURL({json.dumps(CONNECT_MODEL.as_posix())}).href)
const out = (v) => process.stdout.write(JSON.stringify(v))
const settle = () => new Promise((resolve) => setTimeout(resolve, 0))
"""


def _node() -> str:
    node = shutil.which("node")
    if not node:
        stop = pytest.fail if os.environ.get("NABLA_REQUIRE_FRONTEND_TOOLS") else pytest.skip
        stop("node 가 PATH 에 없다 - 프런트 판정은 node 로 부른다")
    return node


def _run(tmp_path, body: str):
    script = tmp_path / "case.mjs"
    script.write_text(PRELUDE + body, encoding="utf-8")
    done = subprocess.run([_node(), str(script)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.mark.parametrize("name,email,expected", [
    ("Pat Owner", "", "PO"),
    ("Ada", "", "A"),
    ("ada lovelace byron", "", "AB"),
    ("김하늘", "", "김"),
    ("  ", "ada@example.com", "A"),
    ("", "", ""),
    ("\U0001F680 Rocket Team", "", "RT"),
    ("(test) user", "", "TU"),
    ("Eve\u202eevil", "", "EE"),                  # 방향 문자는 공백이 되어 낱말을 가른다 - 머리글자에 실리지 않는다
    ("", "  zed@example.com ", "Z"),
])
def test_initials_take_letters_only(tmp_path, name, email, expected):
    assert _run(tmp_path, f"out(profile.initialsOf({json.dumps(name)}, {json.dumps(email)}))") == expected


@pytest.mark.parametrize("value,ok", [
    ("https://lh3.googleusercontent.com/a/abc=s96-c", True),
    ("https://googleusercontent.com/a.png", True),
    ("http://lh3.googleusercontent.com/a/abc", False),
    ("https://lh3.googleusercontent.com.evil.example/a", False),
    ("https://evil.example/googleusercontent.com/a", False),
    ("https://user:pass@lh3.googleusercontent.com/a", False),
    ("https://lh3.googleusercontent.com:8443/a", False),
    ("javascript:alert(1)", False),
    ("data:image/png;base64,AAAA", False),
    ("https://lh3.googleusercontent.com/a b", False),
    ("https://lh3.googleusercontent.com/" + "a" * 2100, False),
    ("", False),
    (None, False),
    (42, False),
])
def test_only_google_picture_addresses_over_https_are_drawn(tmp_path, value, ok):
    got = _run(tmp_path, f"out(profile.safePicture({json.dumps(value)}))")
    assert bool(got) is ok and (not ok or got == value)


def test_profile_of_one_person_without_a_name_is_the_owner_with_a_glyph(tmp_path):
    got = _run(tmp_path, "out(profile.profileOf({ authenticated: true, via: 'session' }))")
    assert got == {"name": "Owner", "named": False, "email": "", "picture": "", "role": "owner", "roleLabel": "Owner",
                   "initials": "", "member": False, "where": "this_pc"}


def test_profile_of_the_owner_in_shared_mode_reads_the_status_person(tmp_path):
    got = _run(tmp_path, """out(profile.profileOf({ authenticated: true, via: 'session', remote: true,
      person: { id: 'usr_owner', name: 'Pat Owner', access_role: 'owner', picture: 'https://lh3.googleusercontent.com/a/p' } }))""")
    assert got["name"] == "Pat Owner" and got["named"] is True and got["initials"] == "PO"
    assert got["role"] == "owner" and got["where"] == "shared" and got["member"] is False
    assert got["picture"] == "https://lh3.googleusercontent.com/a/p"


def test_profile_of_a_member_takes_the_email_from_me_and_never_from_another_session(tmp_path):
    got = _run(tmp_path, """
const status = { authenticated: true, via: 'account', person: { id: 'usr_ada', name: 'Ada Lovelace', access_role: 'editor' } }
const me = { id: 'usr_ada', name: 'Ada Lovelace', email: 'ada@example.com', access_role: 'editor' }
out([profile.profileOf(status, me), profile.profileOf(status, null), profile.profileOf({ authenticated: true, via: 'session' }, me),
     profile.profileOf({ authenticated: true, via: 'account', person: { id: 'usr_x', access_role: 'admin' } }, null)])
""")
    with_me, without_me, owner_with_me, unknown_role = got
    assert with_me["email"] == "ada@example.com" and with_me["role"] == "editor" and with_me["roleLabel"] == "Editor" and with_me["member"] is True
    assert without_me["email"] == "" and without_me["initials"] == "AL"
    assert owner_with_me["email"] == "" and owner_with_me["name"] == "Owner"          # 내 정보는 계정 세션의 것만 읽는다
    assert unknown_role["role"] == "" and unknown_role["name"] == "Signed in" and unknown_role["initials"] == ""


def test_the_owner_shows_the_nabla_account_email_only_while_signed_in_to_it(tmp_path):
    """이 PC 주인이 Nabla Account(Nabla Connect)에 로그인했으면 그 메일이 머리에 선다 - 사람 정보의 메일이 먼저고, 계정 세션에는 주인의 계정을 쓰지 않는다."""
    got = _run(tmp_path, """
const owner = { authenticated: true, via: 'session' }
const linked = { signedIn: true, email: 'owner@example.com', tier: 'pro' }
out([profile.profileOf(owner, null, linked), profile.profileOf(owner, null, { ...linked, signedIn: false }), profile.profileOf(owner, null, null),
     profile.profileOf({ ...owner, person: { email: 'google@example.com' } }, null, linked),
     profile.profileOf({ authenticated: true, via: 'account', person: { name: 'Ada' } }, null, linked),
     profile.profileOf(owner, null, { signedIn: true, email: 'not an email' }),
     ['pro', 'PRO', ' free ', 'team', 'Enterprise', '', null, 42, 'team\\u202e plan', 'owner@example.com', 'constructor'].map(profile.tierLabel)])
""")
    signed, signed_out, none, google, member, bad, tiers = got
    assert signed["email"] == "owner@example.com" and signed["initials"] == "O" and signed["name"] == "Owner"
    assert signed_out["email"] == "" and none == _run(tmp_path, "out(profile.profileOf({ authenticated: true, via: 'session' }))")
    assert google["email"] == "google@example.com"
    assert member["email"] == "" and member["member"] is True
    assert bad["email"] == "" and bad["initials"] == ""
    # 등급은 relay 가 준 믿지 않는 글이다 - 아는 등급만 이름이 되고 나머지(메일 같은 글 · 프로토타입 이름)는 머리에 서지 않는다
    assert tiers == ["Pro", "Pro", "Free", "Team", "Enterprise", "", "", "", "", "", ""]


def test_connect_photo_belongs_only_to_the_matching_local_owner(tmp_path):
    got = _run(tmp_path, """
const owner = { authenticated: true, via: 'session' }
const picture = 'https://lh3.googleusercontent.com/a/pat=s96-c'
const account = { email: 'pat@example.com', picture }
const linked = connect.connectAccountOf({ signed_in: true, account })
const photo = (status, state = linked) => profile.profileOf(status, null, state).picture
out([photo(owner), photo({ ...owner, person: { email: 'PAT@example.com' } }),
     photo({ ...owner, person: { picture: 'https://lh3.googleusercontent.com/a/primary' } }),
     photo({ ...owner, person: { email: 'another@example.com' } }),
     photo({ ...owner, via: 'account' }), photo({ ...owner, remote: true }),
     photo(owner, connect.connectAccountOf({ signed_in: false, account })),
     photo(owner, { ...linked, picture: 'https://lh3.googleusercontent.com.example.org/a/pat' })])
""")
    picture = "https://lh3.googleusercontent.com/a/pat=s96-c"
    assert got == [picture, picture, "https://lh3.googleusercontent.com/a/primary", "", "", "", "", ""]


@pytest.mark.parametrize("connect_state, lockable, expected", [
    ("{ signedIn: true }", True, {"kind": "sign-out", "connect": True, "browser": True}),
    ("{ signedIn: false }", True, {"kind": "sign-out", "connect": False, "browser": True}),
    ("undefined", True, {"kind": "sign-out", "connect": False, "browser": True}),
    ("null", True, {"kind": "sign-out", "connect": False, "browser": True}),
    ("{ signedIn: true }", False, {"kind": "sign-out", "connect": True, "browser": False}),
    ("{ signedIn: false }", False, {"kind": "sign-in", "connect": False, "browser": False}),
    ("undefined", False, {"kind": "checking", "connect": False, "browser": False}),
    ("null", False, {"kind": "sign-in", "connect": False, "browser": False}),
])
def test_the_account_row_locks_only_a_session_that_can_come_back(tmp_path, connect_state, lockable, expected):
    """계정 메뉴의 Nabla Account 줄(`accountRow`) - 돌아올 문(멤버 · 공유 모드 · 다른 기기 · Google)이 있는 세션의 Sign out 은 늘 이 브라우저에서도 나간다. 그런 문이 없는
    한 사람 모드는 그 계정 상태를 읽는 중이거나 못 읽었어도 이 브라우저를 잠그지 않는다 - 잠그면 Continue offline 하나만 남아 곧바로 같은 자리로 돌아온다."""
    assert _run(tmp_path, f"out(connect.accountRow({connect_state}, {json.dumps(lockable)}))") == expected


def test_a_relay_failure_still_signs_this_browser_out(tmp_path):
    """Sign out(`runSignOut`)은 두 곳을 따로 시도한다 - relay 가 실패해도 이 브라우저 세션은 거두고, 그 계정이 먼저다(브라우저 세션을 거둔 뒤에는 relay 길이 인증을 잃는다)."""
    got = _run(tmp_path, """
const calls = []
const ok = (name) => async () => { calls.push(name) }
const bad = (name) => async () => { calls.push(name); throw new Error('Relay refused owner@example.com') }
const both = { connect: true, browser: true }
const results = [
  await connect.runSignOut(both, { connect: bad('connect'), browser: ok('browser') }),
  await connect.runSignOut(both, { connect: ok('connect'), browser: bad('browser') }),
  await connect.runSignOut({ connect: true, browser: false }, { connect: ok('connect'), browser: bad('browser') }),
  await connect.runSignOut({ connect: false, browser: false }, { connect: bad('connect'), browser: bad('browser') }),
]
out({ results, calls })
""")
    assert got["results"] == [["your Nabla Account"], ["this browser"], [], []]
    assert got["calls"] == ["connect", "browser", "connect", "browser", "connect"]


def test_an_older_account_read_never_overwrites_a_newer_one(tmp_path):
    """겹친 읽기(`watchConnectAccount`)는 마지막에 시작한 것의 답만 넘긴다 - 메뉴를 열 때 시작한 읽기가 로그아웃 알림의 읽기보다 늦게 끝나도 방금 나간 계정을
    다시 로그인으로 그리지 않는다. 못 읽은 답은 null 이고, 멈춘(`stop`) 뒤의 답은 버린다."""
    got = _run(tmp_path, """
const pending = []
const seen = []
const watch = connect.watchConnectAccount(() => new Promise((resolve, reject) => pending.push({ resolve, reject })), (v) => seen.push(v))
watch.read()
watch.read()
pending[1].resolve({ signed_in: false, account: null })
await settle()
pending[0].resolve({ signed_in: true, account: { email: 'owner@example.com', tier: 'pro' } })
await settle()
watch.read()
pending[2].reject(new Error('relay down'))
await settle()
watch.read()
watch.stop()
pending[3].resolve({ signed_in: true, account: { email: 'owner@example.com', tier: 'pro' } })
await settle()
out(seen)
""")
    assert got == [{"signedIn": False, "id": "", "email": "", "tier": "", "picture": ""}, None]


def test_an_added_account_stands_under_its_plan_before_the_roster_has_it(tmp_path):
    """들인 계정(`rosterWithAdded`)은 로스터를 다시 읽기 전(늦거나 실패해도)에도 그 구독 줄 아래 계정 줄로 선다 - 그 줄 안에 로그인 카드가 설 자리가 있다.
    로스터에 그 아이디가 서면 로스터의 것을 쓴다."""
    got = _run(tmp_path, """
const snapshot = { account_id: 'claude-2', available: [], installed: [{ id: 'claude', name: 'Claude', distro: null, accounts_supported: true,
  agents: [{ id: 'claude', name: 'Claude', account_explicit: false }, { id: 'claude-2', name: 'Claude · Account 2', account_explicit: true, account: { label: 'Account 2' } }] }] }
const roster = [{ id: 'claude', name: 'Claude', harness_id: 'claude', runtime: 'cli', enabled: true }]
const made = model.addedAccount(snapshot)
const shown = model.rosterWithAdded(roster, [{ ...made, harness: 'claude' }])
const accounts = (list) => model.subscriptionRows(snapshot, list).find((r) => r.harness === 'claude').lines.filter((one) => one.account)
  .map(({ id, name, title, enabled, removable }) => ({ id, name, title, enabled, removable }))
const later = [...roster, { id: 'claude-2', name: 'Claude · Work', harness_id: 'claude', runtime: 'cli', enabled: false, account: { label: 'Work' } }]
out({ made, before: accounts(roster), after: accounts(shown), same: model.rosterWithAdded(later, [{ ...made, harness: 'claude' }]) === later,
      none: model.rosterWithAdded(roster, []) === roster })
""")
    assert got["made"] == {"id": "claude-2", "name": "Claude · Account 2", "label": "Account 2"}
    assert got["before"] == []
    assert got["after"] == [{"id": "claude-2", "name": "Claude · Account 2", "title": "Account 2", "enabled": True, "removable": True}]
    assert got["same"] is True and got["none"] is True


def test_profile_text_is_cleaned_and_an_email_must_look_like_one(tmp_path):
    got = _run(tmp_path, """out(profile.profileOf({ authenticated: true, via: 'account',
      person: { name: 'Mal\\u202Elory\\u0007', email: 'not an email', access_role: 'viewer' } }, { email: 'still not' }))""")
    assert got["name"] == "Mal lory" and got["email"] == ""


@pytest.mark.parametrize("module", [PROFILE, CONNECT_STATE], ids=["profile", "connect-account-state"])
def test_the_module_stays_pure(module):
    """모듈이 가져오는 모듈이 없다 - React · api · 브라우저 전역 없이 node 가 그대로 부르고, 계정 항목은 공개판에서 빠지는 사람 여럿 모드의 폴더에 기대지 않는다."""
    prof = module.read_text(encoding="utf-8")
    assert len(prof) > 1000
    assert not re.findall(r"^\s*import\s", prof, re.M)
    for word in ("window.", "document.", "localStorage", "fetch(", "api."):
        assert word not in prof, word


def test_sign_in_attempt_reuses_only_pending_unconsumed_unexpired_attempts(tmp_path):
    """로그인 시도는 아직 대기 중이고 소비되지 않았으며 만료 전일 때만 기존 주소를 재사용하고, 1회용 `/v1/auth/go` · 만료 · 실패 · 취소는 새 시도를 권한다."""
    got = _run(tmp_path, """
const t0 = 1_700_000_000_000
const reusable = connect.createSignInAttempt(
  { login_id: 'l1', authorize_url: 'https://connect.nablanous.com/v1/auth/authorize?login_id=a', expires_in: 60 },
  { now: t0, opened: true },
)
const singleUseOpened = connect.createSignInAttempt(
  { login_id: 'l2', authorize_url: 'https://connect.nablanous.com/v1/auth/go?s=tok', expires_in: 300 },
  { now: t0, opened: true },
)
const singleUseUnopened = connect.createSignInAttempt(
  { login_id: 'l3', authorize_url: 'https://connect.nablanous.com/v1/auth/go?s=tok2', expires_in: 300 },
  { now: t0, opened: false },
)
const badScheme = connect.createSignInAttempt(
  { login_id: 'l4', authorize_url: 'javascript:alert(1)', expires_in: 300 },
  { now: t0 },
)
out({
  reusableBefore: connect.canReuseSignInAttempt(reusable, t0 + 30_000),
  reusableBeforeLabel: connect.signInReopenLabel(reusable, t0 + 30_000),
  reusableExpired: connect.canReuseSignInAttempt(reusable, t0 + 60_000),
  reusableExpiredLabel: connect.signInReopenLabel(reusable, t0 + 60_000),
  singleUseOpened: connect.canReuseSignInAttempt(singleUseOpened, t0 + 1_000),
  singleUseOpenedLabel: connect.signInReopenLabel(singleUseOpened, t0 + 1_000),
  singleUseUnopened: connect.canReuseSignInAttempt(singleUseUnopened, t0 + 1_000),
  failed: connect.canReuseSignInAttempt({ ...reusable, status: 'failed' }, t0 + 1_000),
  cancelled: connect.canReuseSignInAttempt({ ...reusable, status: 'cancelled' }, t0 + 1_000),
  used: connect.canReuseSignInAttempt({ ...reusable, status: 'used' }, t0 + 1_000),
  badScheme,
})
""")
    assert got == {
        "reusableBefore": True,
        "reusableBeforeLabel": "Open sign-in page",
        "reusableExpired": False,
        "reusableExpiredLabel": "Start new sign-in",
        "singleUseOpened": False,
        "singleUseOpenedLabel": "Start new sign-in",
        "singleUseUnopened": True,
        "failed": False,
        "cancelled": False,
        "used": False,
        "badScheme": None,
    }


def test_sign_in_url_is_bound_to_configured_https_relay_and_view_omits_address(tmp_path):
    got = _run(tmp_path, """
const relay = 'https://relay.example.invalid'
const accepted = `${relay}/v1/auth/authorize?login_id=fixture`
const attempt = connect.createSignInAttempt({ login_id: 'fixture', authorize_url: accepted }, { relayUrl: relay, now: 0 })
out({
  accepted: Boolean(attempt),
  view: connect.signInAttemptView(attempt),
  wrongOrigin: connect.safeSignInUrl('https://other.example.invalid/v1/auth/authorize?login_id=fixture', relay),
  wrongPath: connect.safeSignInUrl(`${relay}/unrelated`, relay),
  insecure: connect.safeSignInUrl('http://relay.example.invalid/v1/auth/authorize?login_id=fixture', relay),
  extraParameter: connect.safeSignInUrl(`${accepted}&extra=fixture`, relay),
})
""")
    assert got == {
        "accepted": True,
        "view": {"expiresAt": 300000, "status": "pending", "consumed": False},
        "wrongOrigin": None,
        "wrongPath": None,
        "insecure": None,
        "extraParameter": None,
    }
