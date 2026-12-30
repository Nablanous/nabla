"""PC 소유자 전용 위임 승인과 변경안 검토. 이 명령은 원격 MCP에서 호출할 수 없다."""

from __future__ import annotations

import argparse
import hmac
import json
import re
import sys
import time
from pathlib import Path

import httpx

from backend import atomic_io, filelock
from backend import connect_protocol as cp
from backend import engine_delegation as ed
from backend.connect_store import ConnectStore


def _path(root: Path, identifier: str, kind: str = "grant") -> Path:
    if not ed.HEX.fullmatch(identifier):
        raise ValueError("Invalid link or proposal ID.")
    return root / f"{kind}-{identifier}.json"


def home_path(root: Path, identifier: str) -> Path:
    return _path(root, identifier, "home")


def _read(path: Path) -> dict:
    return json.loads(atomic_io.read_text(path))


def owner_id(owner: str) -> str:
    if not owner:
        raise ValueError("Sign in to Connect on this computer.")
    return ed.digest(owner.encode())


def active(root: Path, identifier: str, owner: str) -> dict:
    grant = _read(_path(root, identifier))
    if (grant["owner"] != owner_id(owner) or grant["expires"] <= time.time() or grant.get("revoked")
            or not ed.HEX.fullmatch(grant.get("accountClaim", ""))):
        raise ValueError("The PC grant is no longer active.")
    return grant


#: 짝 하나를 가리키는 칸. 하나라도 없거나 달라지면 그 짝이 아니다.
HOME_PAIR = ("device", "person", "tenant", "public")


def active_home(root: Path, identifier: str, owner: str) -> dict:
    """살아 있는 짝의 기록. 거뒀거나 다른 계정의 것이면 ValueError, 기록이 망가져 어느 쪽인지 알 수 없으면 TypeError 다."""
    doc = _read(home_path(root, identifier))
    if (doc.get("kind") != "pc_home" or doc.get("owner") != owner_id(owner) or doc.get("revoked")
            or not ed.HEX.fullmatch(doc.get("accountClaim", ""))):
        raise ValueError("The PC Home link is no longer active.")
    if doc.get("revoked", False) is not False or not all(isinstance(doc.get(key), str) for key in HOME_PAIR):
        raise TypeError("The PC Home record is damaged.")
    return doc


def can_run(connection: str | None) -> bool:
    from backend import tasks
    conn = tasks.get_connection(connection)
    return bool(tasks.START_APPROVAL and conn and conn.get("kind") == "local"
                and not conn.get("revoked_at") and conn.get("can", {}).get("delegate")
                and conn.get("allow", {}).get("agents"))


class _ConnectFailure(Exception):
    """CLI에 표시해도 되는 고정 문구만 담는다."""


_SIGN_IN = "Sign in to Connect again on this computer, then retry."
_BACKEND = "Start Nabla on this computer and check the local NABLA_API_URL and API authentication, then retry."
_RELAY = "Could not verify this computer with the Connect relay. Check the connection and retry."


def _renew(client: httpx.Client, store: ConnectStore) -> None:
    from backend import api_auth, cli_api

    # 소유자 전용 기기 조회는 상주 관리자의 만료·401 갱신 경로를 지난다. 응답을 신원 증명으로 쓰지 않는다.
    if store.get_settings()["relay_url"] != ed.RELAY:
        raise _ConnectFailure("Select the Nabla Connect relay on this computer and sign in again.")
    base = cli_api.api_url()
    local = re.fullmatch(r"http://(?:127\.0\.0\.1|localhost|\[::1\]):([0-9]{1,5})", base)
    if not local or not 1 <= int(local[1]) <= 65535:
        raise _ConnectFailure(_BACKEND)
    try:
        response = client.get(base + "/api/connect/devices", headers=api_auth.bearer_headers(), timeout=45)
        response.raise_for_status()
        result = response.json()
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, OSError):
        raise _ConnectFailure(_BACKEND) from None
    if not isinstance(result, dict) or not isinstance(result.get("devices"), list):
        raise _ConnectFailure(_BACKEND)
    if result.get("relay_error_code") == "relay_auth_failed":
        raise _ConnectFailure(_SIGN_IN)
    if result.get("relay_error_code"):
        raise _ConnectFailure(_RELAY)


def _account(client: httpx.Client, store: ConnectStore, device: str) -> dict:
    auth = store.load_auth(ed.RELAY) or {}
    owner = (auth.get("account") or {}).get("user_id")
    if not owner or not auth.get("access_token"):
        raise _ConnectFailure(_SIGN_IN)

    def verify(token: str) -> httpx.Response:
        # Connect 자격은 고정된 릴레이의 계정 확인에만 쓴다. 호스트 MCP로는 보내지 않는다.
        return client.get(ed.RELAY + "/v1/auth/me", headers={
            "Authorization": "Bearer " + token, cp.ENGINE_DEVICE_HEADER: device,
        })

    try:
        expires = auth.get("expires_at")
        response = None if expires and int(expires) <= time.time() else verify(auth["access_token"])
        if response is None or response.status_code == 401:
            _renew(client, store)
            current = store.load_auth(ed.RELAY) or {}
            if (not current.get("access_token") or (current.get("account") or {}).get("user_id") != owner
                    or store.get_or_create_device_key()[2] != device):
                raise _ConnectFailure(_SIGN_IN)
            response = verify(current["access_token"])
        if response.status_code == 401:
            raise _ConnectFailure(_SIGN_IN)
        if response.status_code == 403:
            raise _ConnectFailure("Check that this computer is registered to your verified Google account in Connect.")
        response.raise_for_status()
        verified = response.json()
    except (httpx.HTTPError, ValueError):
        raise _ConnectFailure(_RELAY) from None
    if not isinstance(verified, dict) or verified.get("user_id") != owner:
        raise _ConnectFailure(_SIGN_IN)
    return verified


def _check_account(account: dict, public: dict) -> None:
    claim = account.get("engine_account")
    if (not isinstance(claim, str) or not ed.HEX.fullmatch(claim) or not account.get("email")
            or not isinstance(public.get("accountClaim"), str)
            or not hmac.compare_digest(claim, public.get("accountClaim", ""))):
        raise ValueError("The host and Connect accounts must match.")


def grant(root: Path, identifier: str, account: dict, device: str, public: dict, operations: set[str],
          thread: str | None, connection: str | None) -> None:
    _check_account(account, public)
    if (ed.digest(ed.encode(public)) != identifier or public["device"] != device
            or not time.time() < public["expires"] <= time.time() + ed.MAX_AGE + 30
            or not operations or not operations <= ed.TOOLS.intersection(public["operations"])):
        raise ValueError("Check the PC, link expiration and requested operations.")
    if operations - ed.AGENTS and (not thread or not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,160}", thread)):
        raise ValueError("Choose a local project thread for engine actions.")
    if "engine_agent_run" in operations and not can_run(connection):
        raise ValueError("Choose a local connection with an allowed agent, delegation and start approval.")
    doc = {**public, "owner": owner_id(account["user_id"]), "thread": thread, "connection": connection,
           "operations": sorted(operations), "writes": [], "seen": {}}
    _confirm({"verifiedHostAndConnectAccount": account["email"], "app": public["app"],
              "link": identifier, "device": device, "allowed": sorted(operations),
              "thread": thread, "connection": connection, "expires": public["expires"]})
    if public["expires"] <= time.time():
        raise ValueError("The link expired during approval.")
    atomic_io.write_json(_path(root, identifier), doc, mode=0o600, create_only=True)


def revoke(root: Path, identifier: str) -> None:
    with filelock.exclusive(root / "lock"):
        path = _path(root, identifier)
        doc = _read(path)
        doc["revoked"] = True
        atomic_io.write_json(path, doc, mode=0o600)


def _validate_home_connection(connection: str | None) -> str:
    from backend import pc_home_forward, tasks

    chosen = connection or pc_home_forward.DEFAULT_LOCAL_CONNECTION
    existing = tasks.get_connection(chosen)
    if existing is not None:
        if existing.get("revoked_at") or existing.get("tenant") or existing.get("kind") != "local":
            raise ValueError("Choose an active local connection with no tenant for PC Home.")
        return chosen
    if connection is not None:
        raise ValueError("Local connection not found.")
    return chosen


def _ensure_home_connection(connection: str | None, *, sync_projects: bool = False) -> str:
    """PC Home 이 쓸 연결을 세운다. 새로 만든 것과 사람이 다시 짝지은 것(`sync_projects`)은 이 PC 의 에이전트 · 저장된 팀 · 등록된 프로젝트를 모두 쓴다(D813)."""
    from backend import connection_reach, tasks

    chosen = _validate_home_connection(connection)
    if tasks.get_connection(chosen) is not None:
        try:
            if sync_projects and chosen == connection_reach.HOME:
                tasks.set_connection_access(chosen, everything=True)
            _start_with_threads(chosen)
        except (tasks.TaskError, OSError):
            pass                                 # 짝짓기는 이어 간다 - 앱이 다시 뜰 때(`refresh_home`) 다시 켠다
        return chosen
    tasks.put_connection(
        chosen,
        {
            "kind": "local",
            "service": "other",
            "transport": "stdio",
            "can": {"chat_operate": True, "threads": True, "memory_read": True, "memory_write": True, "delegate": False},
            "allow": {"all": True, "max_permission": "plan"},
        },
        create_only=True,
        session=True,
        said="PC Home local connection created",
    )
    return chosen


def _start_with_threads(connection: str) -> None:
    """코딩 스레드가 생기기 전에 만든 PC Home 연결도 새로 만든 것처럼 켠 채 시작한다(D793) - 어느 앱이 쓰는지는 그 앱의 로그인 창에서 주인이 허락한다. 칸이 있으면 주인이 고른 값이라
    그대로 둔다. 짝짓기가 스스로 만드는 연결만이다: 주인이 골라 준 다른 연결은 이 PC 의 다른 에이전트도 쓴다."""
    from backend import pc_home_forward, tasks

    if connection != pc_home_forward.DEFAULT_LOCAL_CONNECTION:
        return
    conn = tasks.get_connection(connection)
    if conn is not None and not conn.get("revoked_at") and "threads" not in (conn.get("can") or {}):
        tasks.set_connection_access(connection, threads=True)


def _start_with_everything(connection: str) -> None:
    """목록을 적던 때에 만든 PC Home 연결도 새로 만든 것처럼 모두 쓴다(D813). 한 번만 정한다 - 주인이 프로젝트의 폴더를 덜어 냈으면 적힌 목록 그대로 두고, 그 앱의 화면이 얼마나
    좁은지 말한다. 에이전트 목록은 짝지을 때의 것이고 고르는 화면이 없었으므로 재지 않는다."""
    from backend import connection_reach, projects, tasks

    conn = tasks.get_connection(connection)
    if connection != connection_reach.HOME or conn is None or conn.get("revoked_at") or "all" in (conn.get("allow") or {}):
        return
    try:
        everything = connection_reach.covers_projects(conn)
    except (projects.ProjectError, OSError):
        return                                   # 모르는 채 정하지 않는다 - 다음 시작에 다시 잰다
    tasks.set_connection_access(connection, everything=everything)


def refresh_home(root: Path) -> None:
    """앱이 시작할 때 이미 짝지은 PC 를 지금 판에 맞춘다."""
    paired = active_home_summary(root)
    if paired.get("paired"):
        _start_with_threads(str(paired["connection"]))
        _start_with_everything(str(paired["connection"]))


def grant_home(root: Path, identifier: str, account: dict, device: str, public: dict, connection: str | None) -> str:
    from backend import pc_home

    _check_account(account, public)
    account_proof = account.get("engine_account_proof")
    if not isinstance(account_proof, str) or not account_proof.strip() or len(account_proof) > 8192:
        raise ValueError("Could not obtain a signed account proof from the Connect relay. Sign in to Connect again and retry.")
    if (public.get("kind") != pc_home.KIND or ed.digest(ed.encode(public)) != identifier
            or public.get("device") != device
            or not isinstance(public.get("person"), str) or not isinstance(public.get("tenant"), str)
            or not time.time() < float(public.get("expires") or 0) <= time.time() + pc_home.MAX_OFFER_AGE + 30):
        raise ValueError("Check the PC, offer expiration and account identity.")
    target_conn = _validate_home_connection(connection)
    from backend import connection_reach, tasks

    reach = connection_reach.allow(tasks.get_connection(target_conn) or {"id": target_conn, "allow": {"all": True}})
    _confirm({
        "verifiedHostAndConnectAccount": account["email"],
        "kind": "pc_home",
        "offer": identifier,
        "device": device,
        "person": public["person"],
        "tenant": public["tenant"],
        "localConnection": target_conn,
        "allowedAgents": list(reach.get("agents") or ()),
        "allowedTeams": list(reach.get("teams") or ()),
        "allowedWorkspaces": [root["name"] for root in reach.get("workspace_roots") or ()],
        "allowedOperations": sorted(pc_home.OPS - {"ping"}),
    })
    if float(public["expires"]) <= time.time():
        raise ValueError("The offer expired during approval.")
    conn_id = _ensure_home_connection(connection)
    doc = {
        **public,
        "owner": owner_id(account["user_id"]),
        "accountProof": account_proof.strip(),
        "connection": conn_id,
        "approved_at": int(time.time()),
        "seen": {},
        "writes": {},
    }
    atomic_io.write_json(home_path(root, identifier), doc, mode=0o600, create_only=True)
    return conn_id


def save_home(root: Path, identifier: str, *, owner: str, device: str, person: str, tenant: str, public: str, issuer: str, claim: str, proof: str, via: str) -> str:
    """사람이 화면에서 승인한 짝을 적고 그것이 쓸 연결의 id 를 준다 - 로그인 창(`oauth_consent`, D756)과 이 컴퓨터의 Settings(`settings`, D870). 부르는 쪽이 게이트웨이의 열쇠와 계정을 이미 쟀고
    `root/lock` 을 쥔다."""
    connection, now = _ensure_home_connection(None, sync_projects=True), int(time.time())
    atomic_io.write_json(home_path(root, identifier), {
        "kind": "pc_home", "device": device, "person": person, "tenant": tenant, "public": public, "issuer": issuer, "accountClaim": claim,
        "expires": now + 365 * 86400, "owner": owner_id(owner), "accountProof": proof.strip(), "connection": connection, "approved_at": now, "boundVia": via, "seen": {},
    }, mode=0o600)
    return connection


def revoke_replaced(root: Path, *, owner: str, person: str, issuer: str, keep: str) -> None:
    """같은 사람과 같은 게이트웨이의 앞 짝을 거둔다 - 새 짝(`keep`)이 대신한다. 부르는 쪽이 `root/lock` 을 쥔다."""
    for path in sorted(root.glob("home-*.json")):
        if path.name.startswith("home-writes-") or path == home_path(root, keep):
            continue
        try:
            doc = _read(path)
        except (OSError, ValueError):
            continue
        if (isinstance(doc, dict) and doc.get("kind") == "pc_home" and not doc.get("revoked") and doc.get("owner") == owner_id(owner)
                and doc.get("person") == person and str(doc.get("issuer") or ed.GATEWAY).rstrip("/") == issuer):
            doc["revoked"] = True
            atomic_io.write_json(path, doc, mode=0o600)


def revoke_home(root: Path, identifier: str) -> None:
    with filelock.exclusive(root / "lock"):
        path = home_path(root, identifier)
        doc = _read(path)
        doc["revoked"] = True
        atomic_io.write_json(path, doc, mode=0o600)


def active_home_summary(root: Path, owner: str | None = None) -> dict[str, object]:
    """Return non-secret PC Home pairing summary for local Connect status UI (D756)."""
    if not root.is_dir():
        return {"paired": False}
    owner_digest = owner_id(owner) if owner else None
    best: dict[str, object] | None = None
    best_ts = -1
    for path in sorted(root.glob("home-*.json")):
        if path.name.startswith("home-writes-"):
            continue
        try:
            doc = _read(path)
        except (OSError, ValueError):
            continue
        if (
            not isinstance(doc, dict)
            or doc.get("kind") != "pc_home"
            or doc.get("revoked")
            or (owner_digest is not None and doc.get("owner") != owner_digest)
        ):
            continue
        ts = int(doc.get("approved_at") or 0)
        if ts >= best_ts:
            best_ts = ts
            best = doc
    if best is None:
        return {"paired": False}
    from backend import connection_reach, tasks

    conn_id = str(best.get("connection") or connection_reach.HOME)
    conn = tasks.get_connection(conn_id)
    allow = connection_reach.allow(conn) if isinstance(conn, dict) and not conn.get("revoked_at") else {}
    return {
        "paired": True,
        "issuer": str(best.get("issuer") or ed.GATEWAY),
        "person": str(best.get("person") or ""),
        "tenant": str(best.get("tenant") or ""),
        "connection": conn_id,
        "agents_count": len(allow.get("agents") or ()),
        "workspaces_count": len(allow.get("workspace_roots") or ()),
        "max_permission": str(allow.get("max_permission") or "plan"),
        "approved_at": int(best.get("approved_at") or 0),
        "bound_via": str(best.get("boundVia") or "cli"),
    }


def revoke_all_homes(root: Path, owner: str | None = None) -> int:
    """Revoke every active PC Home grant on this PC (for Settings > Computers Disconnect, D756)."""
    if not root.is_dir():
        return 0
    owner_digest = owner_id(owner) if owner else None
    revoked = 0
    with filelock.exclusive(root / "lock", timeout=5):
        for path in sorted(root.glob("home-*.json")):
            if path.name.startswith("home-writes-"):
                continue
            try:
                doc = _read(path)
            except (OSError, ValueError):
                continue
            if (
                not isinstance(doc, dict)
                or doc.get("kind") != "pc_home"
                or doc.get("revoked")
                or (owner_digest is not None and doc.get("owner") != owner_digest)
            ):
                continue
            doc["revoked"] = True
            atomic_io.write_json(path, doc, mode=0o600)
            revoked += 1
    return revoked


PROPOSALS = {
    "engine_agent_create": ("Propose a new agent for local review. Only the PC owner can save it.",
                            {"name", "baseAgent", "modelId", "persona"}),
    "engine_agent_edit": ("Propose new instructions for a custom agent. The PC owner reviews the change.",
                          {"agentId", "persona"}),
    "engine_agent_run": ("Give an agent on the PC a plan-mode task. Without your person's yes it waits in Nabla Inbox.",
                         {"agentId", "task"}),
}


def agent_tool(name: str) -> dict:
    description, fields = PROPOSALS[name]
    keys = sorted(fields)
    return {"name": name, "description": description, "inputSchema": {
        "type": "object", "properties": {key: {"type": "string", "minLength": 1} for key in keys},
        "required": keys, "additionalProperties": False}}


def propose(root: Path, link: str, name: str, args: dict, request_id: str) -> dict:
    from backend import agent_prompts, roster
    proposal = {"link": link, "name": name, "args": args, "request": request_id}
    if name == "engine_agent_edit":
        current = agent_prompts.read(args["agentId"])
        agent = roster.get_agent(args["agentId"])
        if roster.agent_class(agent) != roster.CUSTOM or agent.get("platform_agent") or not current["editable"]:
            raise ValueError("Only custom agents support this edit.")
        proposal["revision"] = current["version"]
    identifier = ed.digest(ed.encode(proposal))
    atomic_io.write_json(_path(root, identifier, "proposal"), proposal, mode=0o600, create_only=True)
    return {"status": "pending_pc_review", "proposalId": identifier}


def _confirm(details: dict) -> None:
    # 외부 문구의 제어 문자를 이스케이프한다. 표준 입력 리다이렉션으로 승인할 수 없다.
    rendered = json.dumps(details, ensure_ascii=False, indent=2)
    print("".join(c if c.isprintable() or c == "\n" else ascii(c)[1:-1] for c in rendered))
    if not sys.stdin.isatty() or input("Type APPROVE to accept this request on this computer: ") != "APPROVE":
        raise ValueError("No change was approved.")


def review(root: Path, identifier: str, account: dict) -> str:
    from backend import agent_prompts, chat_engine, tasks
    path = _path(root, identifier, "proposal")
    doc = _read(path)
    if ed.digest(ed.encode(doc)) != identifier:
        raise ValueError("This proposal has changed or is already closed.")
    args = doc["args"]
    owner = account["user_id"]
    approved = active(root, doc["link"], owner)
    _check_account(account, approved)
    _confirm({"verifiedHostAndConnectAccount": account["email"], "app": approved["app"], **doc})
    with filelock.exclusive(root / "lock"):
        if _read(path) != doc or doc["name"] not in active(root, doc["link"], owner)["operations"]:
            raise ValueError("The proposal is no longer available.")
        try:
            if doc["name"] == "engine_agent_create":
                chat_engine.base_for(args["baseAgent"], args["modelId"])  # 꺼진 기반처럼 고칠 수 있는 까닭이면 제안을 닫기 전에 말한다.
            # 생성이 성공한 직후 프로세스가 끝나도 한 번 더 생성하지 않는다.
            atomic_io.write_json(path, {"closed": True}, mode=0o600)
            if doc["name"] == "engine_agent_create":
                return chat_engine.save_for_review({"name": args["name"], "persona": args["persona"],
                                                    "base_agent": args["baseAgent"], "model_id": args["modelId"]})[0]
            if doc["name"] == "engine_agent_edit":
                return agent_prompts.save(args["agentId"], args["persona"], doc["revision"])["agent_id"]
        except (chat_engine.EngineError, agent_prompts.PromptError) as exc:
            raise tasks.Invalid(str(exc)) from None
    raise ValueError("Unknown proposal.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Review a remote MCP link, PC Home offer or agent proposal on this computer.")
    parser.add_argument("action", choices=["grant", "revoke", "review", "device", "home", "revoke-home"])
    parser.add_argument("identifier", nargs="?")
    parser.add_argument("--allow", action="append", choices=sorted(ed.TOOLS))
    parser.add_argument("--thread")
    parser.add_argument("--connection")
    args = parser.parse_args()
    from backend import tasks
    store = ConnectStore()
    try:
        if args.action == "device":
            _, _, device = store.get_or_create_device_key()
            print(device)
            return
        if not args.identifier:
            parser.error("identifier is required for this action.")
        root = store.connect_dir / "engine-grants"
        root.mkdir(mode=0o700, exist_ok=True)
        _path(root, args.identifier, "home" if args.action in ("home", "revoke-home") else "grant")
        if args.action == "revoke":
            revoke(root, args.identifier)
            print("Link revoked.")
            return
        if args.action == "revoke-home":
            revoke_home(root, args.identifier)
            print("PC Home link revoked.")
            return
        _, _, device = store.get_or_create_device_key()
        with httpx.Client(trust_env=False, follow_redirects=False, timeout=5) as client:
            account = _account(client, store, device)
            if args.action == "review":
                print(f"Saved agent {review(root, args.identifier, account)}. A new agent is turned off until you turn it on in Agent Hub.")
                return
            response = client.get(ed.GATEWAY + "/health", headers={ed.LINK_HEADER: args.identifier})
            response.raise_for_status()
            public = json.loads(cp.b64url_decode(response.headers[ed.LINK_HEADER]))
        if args.action == "home":
            conn_id = grant_home(root, args.identifier, account, device, public, args.connection)
            print(f"PC Home approved on local connection '{conn_id}'.")
            return
        grant(root, args.identifier, account, device, public, set(args.allow or ()), args.thread, args.connection)
        print("Link approved. Refresh the app's tool list.")
    except (_ConnectFailure, tasks.TaskError) as exc:
        parser.error(str(exc))
    except (KeyError, ValueError, LookupError, OSError, httpx.HTTPError):
        parser.error("Verify that both accounts use the same Google identity and that the device, link, operations "
                     "and proposal revision are current. Closed links cannot be reused.")
    finally:
        store.close()


if __name__ == "__main__":
    main()
