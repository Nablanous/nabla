"""승인형 스킬+평가 제안(PR C) 단위 · 모델 테스트 — 검증, 바인딩, 롤백, CLI(코어 OSS)."""
from __future__ import annotations

import json
import pytest

from backend import eval_store, skill_hub, skill_proposals, skill_store, storage


@pytest.fixture
def isolated_root(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "root", lambda: tmp_path)
    monkeypatch.setattr(storage, "registry_dir", lambda: tmp_path / "registry")
    (tmp_path / "config").mkdir(parents=True, exist_ok=True)
    (tmp_path / "registry" / "skills").mkdir(parents=True, exist_ok=True)
    (tmp_path / "registry" / "evals").mkdir(parents=True, exist_ok=True)
    return tmp_path


def _valid_skill(name: str = "pr_checklist_review", *, checks: str = "- 모든 변경 파일에 테스트 결과가 포함된다.") -> dict:
    return {
        "name": name,
        "title": "PR 체크리스트 검토",
        "description": "PR 제출 전 체크리스트와 회귀 위험을 검토하는 재사용 스킬",
        "when_to_use": "사용자가 PR 체크리스트 검토나 스킬 실행을 요청할 때",
        "tools": "git, pytest",
        "task": "변경된 파일과 테스트 결과를 체크리스트 기준으로 검토한다.",
        "procedure": "1. diff를 확인한다.\n2. 테스트 누락 여부를 점검한다.\n3. 체크리스트 결과를 요약한다.",
        "checks": checks,
        "tags": ["review", "pr"],
        "visibility": "public",
    }


def _valid_eval(eid: str = "pr_checklist_has_summary") -> dict:
    return {
        "schema_version": 1,
        "id": eid,
        "display_name": "PR checklist includes summary",
        "description": "Verifies the skill output contains a checklist summary section.",
        "kind": "assertion",
        "applies_to": "node_output",
        "version": 0,
        "checks": [
            {"op": "contains", "target": "output", "expected": "Checklist"},
        ],
        "tags": ["review"],
        "visibility": "public",
    }


@pytest.mark.parametrize("from_design", [False, True])
def test_propose_then_approve_registers_skill_and_eval_with_real_receipt(isolated_root, from_design):
    source = {"surface": "del", "agent_id": "del"}
    prop = skill_proposals.create_proposal(
        {"skill": _valid_skill(), "evals": [_valid_eval()], "source": source},
        source=source if from_design else None,
    )
    assert prop["status"] == "pending_approval"
    assert prop["validated"] is True
    assert prop["evals_defined"] == 1
    assert prop["evals_executed"] is False
    assert prop["receipt"] is None
    # 승인 전에는 정본 저장소에 아무 파일도 쓰지 않는다
    assert skill_store.load("pr_checklist_review") is None
    assert eval_store.load("pr_checklist_has_summary") is None

    approved = skill_proposals.approve_proposal(
        prop["id"],
        revision=prop["revision"],
        proposal_hash=prop["proposal_hash"],
        proof={"by": "local-owner", "method": "session"},
    )
    assert approved["status"] == "registered"
    assert approved["evals_executed"] is False
    receipt = approved["receipt"]
    assert receipt["skill"]["name"] == "pr_checklist_review"
    assert receipt["skill"]["file"] == "pr_checklist_review.md"
    assert len(receipt["skill"]["version"]) == 64
    assert receipt["evals"] == [
        {"id": "pr_checklist_has_summary", "version": 1, "kind": "assertion", "mode": "create"}
    ]

    saved_skill = skill_store.load("pr_checklist_review")
    saved_eval = eval_store.load("pr_checklist_has_summary")
    assert saved_skill is not None and not saved_skill.draft
    assert saved_eval is not None and saved_eval["version"] == 1
    creator = skill_hub.read("pr_checklist_review")["provenance"]["createdBy"]
    assert creator["kind"] == ("agent" if from_design else "user")
    assert creator["agentId"] == ("del" if from_design else None)


def test_validation_rejects_empty_evals_draft_skill_unknown_keys_and_unsafe_names(isolated_root):
    with pytest.raises(skill_proposals.SkillProposalError, match="At least one eval"):
        skill_proposals.create_proposal({"skill": _valid_skill(), "evals": []})

    with pytest.raises(skill_proposals.SkillProposalError, match="not a draft"):
        skill_proposals.create_proposal({"skill": _valid_skill(checks=""), "evals": [_valid_eval()]})

    with pytest.raises(skill_proposals.SkillProposalError, match="Unknown proposal fields"):
        skill_proposals.create_proposal({"skill": _valid_skill(), "evals": [_valid_eval()], "unexpected": 1})

    with pytest.raises(skill_proposals.SkillProposalError, match="Skill name"):
        skill_proposals.create_proposal({"skill": _valid_skill(name="con"), "evals": [_valid_eval()]})

    bad_eval = _valid_eval()
    bad_eval["checks"] = []
    with pytest.raises(skill_proposals.SkillProposalError, match="incomplete"):
        skill_proposals.create_proposal({"skill": _valid_skill(), "evals": [bad_eval]})

    with pytest.raises(skill_proposals.SkillProposalError, match="Duplicate eval id"):
        skill_proposals.create_proposal({"skill": _valid_skill(), "evals": [_valid_eval("dup_e"), _valid_eval("dup_e")]})


def test_reject_writes_nothing_and_blocks_later_approval(isolated_root):
    prop = skill_proposals.create_proposal({"skill": _valid_skill(), "evals": [_valid_eval()]})
    rejected = skill_proposals.reject_proposal(
        prop["id"],
        revision=prop["revision"],
        proposal_hash=prop["proposal_hash"],
        proof={"by": "local-owner", "method": "session"},
        reason="Need stricter checks",
    )
    assert rejected["status"] == "rejected"
    assert rejected["rejection_reason"] == "Need stricter checks"
    assert skill_store.load("pr_checklist_review") is None
    assert eval_store.load("pr_checklist_has_summary") is None

    with pytest.raises(skill_proposals.SkillProposalConflict):
        skill_proposals.approve_proposal(
            prop["id"],
            revision=prop["revision"],
            proposal_hash=prop["proposal_hash"],
            proof={"by": "local-owner", "method": "session"},
        )


def test_hash_and_revision_binding_and_partial_failure_rollback(isolated_root, monkeypatch):
    prop = skill_proposals.create_proposal({"skill": _valid_skill(), "evals": [_valid_eval()]})
    with pytest.raises(skill_proposals.SkillProposalConflict, match="revision"):
        skill_proposals.approve_proposal(
            prop["id"], revision=99, proposal_hash=prop["proposal_hash"], proof={"by": "owner"}
        )
    with pytest.raises(skill_proposals.SkillProposalConflict, match="hash"):
        skill_proposals.approve_proposal(
            prop["id"], revision=prop["revision"], proposal_hash="0" * 64, proof={"by": "owner"}
        )

    def boom(*args, **kwargs):
        raise eval_store.EvalConflict("simulated eval commit failure")

    monkeypatch.setattr(eval_store, "publish", boom)
    with pytest.raises(skill_proposals.SkillProposalConflict, match="simulated eval commit failure"):
        skill_proposals.approve_proposal(
            prop["id"], revision=prop["revision"], proposal_hash=prop["proposal_hash"], proof={"by": "owner"}
        )
    # 롤백되어 정본 스킬도 남지 않고 상태는 failed 다
    assert skill_store.load("pr_checklist_review") is None
    failed = skill_proposals.get_proposal(prop["id"])
    assert failed is not None and failed["status"] == "failed" and failed["failure"]["rolled_back"] is True


def test_update_mode_requires_matching_base_version(isolated_root):
    prop = skill_proposals.create_proposal({"skill": _valid_skill(), "evals": [_valid_eval()]})
    approved = skill_proposals.approve_proposal(
        prop["id"], revision=prop["revision"], proposal_hash=prop["proposal_hash"], proof={"by": "owner"}
    )
    saved_hash = approved["receipt"]["skill"]["version"]

    with pytest.raises(skill_proposals.SkillProposalConflict):
        skill_proposals.create_proposal({
            "mode": "update",
            "base_version": "0" * 64,
            "skill": _valid_skill(),
            "evals": [{**_valid_eval(), "mode": "update", "base_version": 1}],
        })

    upd = skill_proposals.create_proposal({
        "mode": "update",
        "base_version": saved_hash,
        "skill": _valid_skill(checks="- 모든 변경 파일과 스크린샷이 첨부된다."),
        "evals": [{**_valid_eval(), "mode": "update", "base_version": 1, "description": "Updated eval"}],
    })
    done = skill_proposals.approve_proposal(
        upd["id"], revision=upd["revision"], proposal_hash=upd["proposal_hash"], proof={"by": "owner"}
    )
    assert done["status"] == "registered"
    assert done["receipt"]["skill"]["mode"] == "update"
    assert done["receipt"]["evals"][0]["version"] == 2


def test_cli_skills_propose_and_proposals(isolated_root, tmp_path, capsys):
    from backend import cli

    payload_file = tmp_path / "proposal.json"
    payload_file.write_text(json.dumps({"skill": _valid_skill("cli_skill"), "evals": [_valid_eval("cli_eval")]}), encoding="utf-8")
    assert cli.main(["skills", "propose", str(payload_file), "--json"]) == 0
    created = json.loads(capsys.readouterr().out)
    assert created["status"] == "pending_approval"
    assert created["evals_executed"] is False

    assert cli.main(["skills", "proposals", "--json"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert [row["id"] for row in listed["proposals"]] == [created["id"]]


def test_final_proposal_write_failure_compensates_committed_registry(isolated_root, monkeypatch):
    prop = skill_proposals.create_proposal({
        "skill": _valid_skill("finalize_fail_skill"),
        "evals": [_valid_eval("finalize_fail_eval")],
    })
    orig_write = skill_proposals._write_unlocked
    calls = {"n": 0}

    def fail_on_finalize(doc):
        calls["n"] += 1
        if doc.get("status") == "registered":
            raise OSError("simulated disk full during receipt finalization")
        return orig_write(doc)

    monkeypatch.setattr(skill_proposals, "_write_unlocked", fail_on_finalize)
    with pytest.raises(skill_proposals.SkillProposalConflict, match="proposal_finalize"):
        skill_proposals.approve_proposal(
            prop["id"], revision=prop["revision"], proposal_hash=prop["proposal_hash"], proof={"by": "owner"}
        )
    # 최종 영수증 쓰기가 실패하면 방금 등록한 스킬과 평가가 모두 보상 삭제되고 제안은 failed 상태로 기록된다
    assert skill_store.load("finalize_fail_skill") is None
    assert eval_store.load("finalize_fail_eval") is None
    failed = skill_proposals.get_proposal(prop["id"])
    assert failed is not None and failed["status"] == "failed"
    assert failed["failure"]["stage"] == "proposal_finalize"
    assert failed["failure"]["rolled_back"] is True


def test_late_eval_failure_and_update_compensation_monotonic_eval_version(isolated_root, monkeypatch):
    # 1. Create 모드에서 2번째 평가 저장 실패 -> 스킬과 1번째 평가 모두 삭제된다
    prop_create = skill_proposals.create_proposal({
        "skill": _valid_skill("two_eval_skill"),
        "evals": [_valid_eval("eval_first"), _valid_eval("eval_second")],
    })
    orig_publish = eval_store.publish
    seen_ids: list[str] = []

    def fail_second(doc, **kwargs):
        seen_ids.append(doc["id"])
        if doc["id"] == "eval_second":
            raise eval_store.EvalConflict("simulated second eval failure")
        return orig_publish(doc, **kwargs)

    monkeypatch.setattr(eval_store, "publish", fail_second)
    with pytest.raises(skill_proposals.SkillProposalConflict, match="simulated second eval failure"):
        skill_proposals.approve_proposal(
            prop_create["id"],
            revision=prop_create["revision"],
            proposal_hash=prop_create["proposal_hash"],
            proof={"by": "owner"},
        )
    assert seen_ids == ["eval_first", "eval_second"]
    assert skill_store.load("two_eval_skill") is None
    assert eval_store.load("eval_first") is None
    assert eval_store.load("eval_second") is None
    monkeypatch.setattr(eval_store, "publish", orig_publish)

    # 2. Update 모드에서 2번째 평가 실패 -> 스킬은 원래 내용 복원, 1번째 평가는 단조 증가 버전(v3)으로 이전 본문 복원
    base_prop = skill_proposals.create_proposal({
        "skill": _valid_skill("upd_comp_skill", checks="- original check"),
        "evals": [_valid_eval("upd_eval_1"), _valid_eval("upd_eval_2")],
    })
    reg = skill_proposals.approve_proposal(
        base_prop["id"], revision=base_prop["revision"], proposal_hash=base_prop["proposal_hash"], proof={"by": "owner"}
    )
    orig_skill_text = skill_store.load("upd_comp_skill").text
    orig_eval_desc = eval_store.load("upd_eval_1")["description"]

    upd_prop = skill_proposals.create_proposal({
        "mode": "update",
        "base_version": reg["receipt"]["skill"]["version"],
        "skill": _valid_skill("upd_comp_skill", checks="- updated check"),
        "evals": [
            {**_valid_eval("upd_eval_1"), "mode": "update", "base_version": 1, "description": "Updated desc"},
            {**_valid_eval("upd_eval_2"), "mode": "update", "base_version": 1, "description": "Second desc"},
        ],
    })

    def fail_upd_second(doc, **kwargs):
        if doc["id"] == "upd_eval_2":
            raise eval_store.EvalConflict("simulated update second eval failure")
        return orig_publish(doc, **kwargs)

    monkeypatch.setattr(eval_store, "publish", fail_upd_second)
    with pytest.raises(skill_proposals.SkillProposalConflict, match="simulated update second eval failure"):
        skill_proposals.approve_proposal(
            upd_prop["id"], revision=upd_prop["revision"], proposal_hash=upd_prop["proposal_hash"], proof={"by": "owner"}
        )
    assert skill_store.load("upd_comp_skill").text == orig_skill_text
    restored_eval = eval_store.load("upd_eval_1")
    assert restored_eval is not None
    assert restored_eval["description"] == orig_eval_desc
    assert restored_eval["version"] == 3  # 단조 증가 버전 불변식: v1 -> v2(쓰기) -> v3(이전 본문 복원)
    failed = skill_proposals.get_proposal(upd_prop["id"])
    assert failed is not None and failed["status"] == "failed"
    assert failed["failure"]["rolled_back"] is True
    assert failed["failure"]["eval_version_monotonic"] is True
    assert failed["failure"]["compensation_mode"] == "content_restored_monotonic_eval_versions"


def test_tampered_persisted_proposal_fails_closed_at_approval(isolated_root):
    prop = skill_proposals.create_proposal({
        "skill": _valid_skill("tampered_skill"),
        "evals": [_valid_eval("tampered_eval")],
    })
    # 디스크의 제안 파일 본문만 변조하고 저장된 revision/proposal_hash 는 그대로 둔다
    path = isolated_root / "config" / "skill_proposals" / f"{prop['id']}.json"
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    on_disk["skill"]["content"] = on_disk["skill"]["content"] + "\nInjected line.\n"
    path.write_text(json.dumps(on_disk, ensure_ascii=False, indent=2), encoding="utf-8")

    with pytest.raises(skill_proposals.SkillProposalConflict, match="proposal_hash"):
        skill_proposals.approve_proposal(
            prop["id"], revision=prop["revision"], proposal_hash=prop["proposal_hash"], proof={"by": "owner"}
        )
    assert skill_store.load("tampered_skill") is None
    assert eval_store.load("tampered_eval") is None


def _composed_skill(name: str, *, checks: str = "- 모든 변경 파일에 테스트 결과가 포함된다.") -> str:
    fields = dict(_valid_skill(name, checks=checks))
    fields["tags"] = ", ".join(fields["tags"])
    return skill_store.compose(fields)


def test_approve_proposal_serializes_with_repository_edit_transaction(isolated_root, monkeypatch):
    import threading

    # 먼저 기존 스킬 하나를 등록해 두고, 승인 트랜잭션 도중 다른 스레드의 Repository 편집이 끼어들지 못함을 검증한다
    skill_store.create(_composed_skill("other_skill"))
    prop = skill_proposals.create_proposal({
        "skill": _valid_skill("tx_skill"),
        "evals": [_valid_eval("tx_eval")],
    })

    entered_commit = threading.Event()
    release_commit = threading.Event()
    events: list[str] = []
    orig_eval_publish = eval_store.publish

    def slow_eval_publish(doc, **kwargs):
        events.append("approval_in_tx")
        entered_commit.set()
        assert release_commit.wait(timeout=5.0)
        res = orig_eval_publish(doc, **kwargs)
        events.append("approval_eval_saved")
        return res

    monkeypatch.setattr(eval_store, "publish", slow_eval_publish)

    def run_approval():
        skill_proposals.approve_proposal(
            prop["id"], revision=prop["revision"], proposal_hash=prop["proposal_hash"], proof={"by": "owner"}
        )
        events.append("approval_done")

    t_approve = threading.Thread(target=run_approval)
    t_approve.start()
    assert entered_commit.wait(timeout=5.0)

    concurrent_done = threading.Event()

    def concurrent_studio_edit():
        skill_store.update("other_skill", _composed_skill("other_skill", checks="- edited concurrently"))
        events.append("studio_edit_done")
        concurrent_done.set()

    t_edit = threading.Thread(target=concurrent_studio_edit)
    t_edit.start()
    # Repository 트랜잭션이 잡혀 있으므로 동시 Studio 편집은 즉시 끝나지 못하고 대기한다
    assert not concurrent_done.wait(timeout=0.15)
    release_commit.set()
    t_approve.join(timeout=5.0)
    t_edit.join(timeout=5.0)
    assert concurrent_done.is_set()
    assert events.index("approval_eval_saved") < events.index("studio_edit_done")


def test_conditional_skill_rollback_refuses_to_clobber_newer_version(isolated_root):
    v1_text = _composed_skill("guarded_skill", checks="- v1 check")
    v2_text = _composed_skill("guarded_skill", checks="- v2 newer edit")
    skill_store.create(v1_text)
    v1_ver = skill_store.text_version(v1_text)
    skill_store.update("guarded_skill", v2_text, base_version=v1_ver)

    problems, eval_monotonic = skill_proposals._rollback_commit(
        skill_committed=True,
        skill_name="guarded_skill",
        skill_mode="create",
        written_skill_version=v1_ver,
        prev_skill_text=None,
        committed_evals=[],
    )
    assert eval_monotonic is False
    assert any("avoid clobbering" in msg for msg in problems)
    assert skill_store.load("guarded_skill").text == v2_text


def test_eval_detail_readback_failure_does_not_break_proposal_publish(isolated_root, monkeypatch):
    # eval_store.publish 는 사후 detail(eid) 재읽기와 분리되어 있으므로 detail() 의 stat/readback 실패가 승인 발행에 영향을 주지 않는다
    prop = skill_proposals.create_proposal({
        "skill": _valid_skill("detail_isolated_skill"),
        "evals": [_valid_eval("detail_isolated_eval")],
    })

    def fail_detail(eid):
        raise OSError(f"simulated detail stat failure for {eid}")

    monkeypatch.setattr(eval_store, "detail", fail_detail)
    done = skill_proposals.approve_proposal(
        prop["id"], revision=prop["revision"], proposal_hash=prop["proposal_hash"], proof={"by": "owner"}
    )
    assert done["status"] == "registered"
    assert done["receipt"]["evals"][0]["id"] == "detail_isolated_eval"
    assert done["receipt"]["evals"][0]["version"] == 1
    assert eval_store.load("detail_isolated_eval") is not None


def test_post_publication_eval_error_reconciles_and_never_overclaims_rollback(isolated_root, monkeypatch):
    orig_publish = eval_store.publish
    orig_load = eval_store.load

    # 1. Create 모드: 2번째 평가가 실제로 디스크에 발행된 직후 반환 오류 발생 -> in_flight_eval 대조로 2번째 평가까지 삭제 보상한다
    p_create = skill_proposals.create_proposal({
        "skill": _valid_skill("post_pub_create_skill"),
        "evals": [_valid_eval("post_pub_c1"), _valid_eval("post_pub_c2")],
    })

    def publish_then_fail_create(doc, **kwargs):
        published = orig_publish(doc, **kwargs)
        if doc["id"] == "post_pub_c2":
            raise OSError("simulated post-publication response construction error")
        return published

    monkeypatch.setattr(eval_store, "publish", publish_then_fail_create)
    with pytest.raises(skill_proposals.SkillProposalConflict, match="eval_commit"):
        skill_proposals.approve_proposal(
            p_create["id"], revision=p_create["revision"], proposal_hash=p_create["proposal_hash"], proof={"by": "owner"}
        )
    assert skill_store.load("post_pub_create_skill") is None
    assert eval_store.load("post_pub_c1") is None
    assert eval_store.load("post_pub_c2") is None
    failed_create = skill_proposals.get_proposal(p_create["id"])
    assert failed_create is not None and failed_create["status"] == "failed"
    assert failed_create["failure"]["rolled_back"] is True

    # 2. Update 모드: 2번째 평가가 v2로 발행된 직후 오류 발생 -> in_flight_eval 대조로 v2 를 감지해 단조 v3 로 이전 본문 복원
    monkeypatch.setattr(eval_store, "publish", orig_publish)
    base = skill_proposals.create_proposal({
        "skill": _valid_skill("post_pub_upd_skill", checks="- base check"),
        "evals": [_valid_eval("post_pub_u1"), _valid_eval("post_pub_u2")],
    })
    reg = skill_proposals.approve_proposal(
        base["id"], revision=base["revision"], proposal_hash=base["proposal_hash"], proof={"by": "owner"}
    )
    orig_u2_desc = eval_store.load("post_pub_u2")["description"]
    orig_skill_text = skill_store.load("post_pub_upd_skill").text

    p_upd = skill_proposals.create_proposal({
        "mode": "update",
        "base_version": reg["receipt"]["skill"]["version"],
        "skill": _valid_skill("post_pub_upd_skill", checks="- new check"),
        "evals": [
            {**_valid_eval("post_pub_u1"), "mode": "update", "base_version": 1, "description": "U1 v2"},
            {**_valid_eval("post_pub_u2"), "mode": "update", "base_version": 1, "description": "U2 v2"},
        ],
    })
    fail_once = {"armed": True}

    def publish_then_fail_update(doc, **kwargs):
        published = orig_publish(doc, **kwargs)
        if doc["id"] == "post_pub_u2" and fail_once["armed"]:
            fail_once["armed"] = False
            raise OSError("simulated post-publication update readback error")
        return published

    monkeypatch.setattr(eval_store, "publish", publish_then_fail_update)
    with pytest.raises(skill_proposals.SkillProposalConflict, match="eval_commit"):
        skill_proposals.approve_proposal(
            p_upd["id"], revision=p_upd["revision"], proposal_hash=p_upd["proposal_hash"], proof={"by": "owner"}
        )
    assert skill_store.load("post_pub_upd_skill").text == orig_skill_text
    u2_after = eval_store.load("post_pub_u2")
    assert u2_after is not None and u2_after["description"] == orig_u2_desc and u2_after["version"] == 3
    failed_upd = skill_proposals.get_proposal(p_upd["id"])
    assert failed_upd is not None and failed_upd["status"] == "failed"
    assert failed_upd["failure"]["rolled_back"] is True
    assert failed_upd["failure"]["eval_version_monotonic"] is True

    # 3. 사후 대조(load)마저 실패해 발행 여부를 확인할 수 없으면 rolled_back=False 로 정직하게 기록한다
    monkeypatch.setattr(eval_store, "publish", orig_publish)
    p_unverifiable = skill_proposals.create_proposal({
        "skill": _valid_skill("post_pub_unverifiable_skill"),
        "evals": [_valid_eval("post_pub_unverifiable_eval")],
    })
    probe_broken = {"on": False}

    def publish_then_break_load(doc, **kwargs):
        published = orig_publish(doc, **kwargs)
        probe_broken["on"] = True
        raise eval_store.EvalConflict("simulated post-write readback I/O error")

    def flaky_load(eid):
        if probe_broken["on"] and eid == "post_pub_unverifiable_eval":
            raise eval_store.EvalConflict("simulated unreadable eval during rollback probe")
        return orig_load(eid)

    monkeypatch.setattr(eval_store, "publish", publish_then_break_load)
    monkeypatch.setattr(eval_store, "load", flaky_load)
    with pytest.raises(skill_proposals.SkillProposalConflict, match="post-write readback"):
        skill_proposals.approve_proposal(
            p_unverifiable["id"],
            revision=p_unverifiable["revision"],
            proposal_hash=p_unverifiable["proposal_hash"],
            proof={"by": "owner"},
        )
    monkeypatch.setattr(eval_store, "load", orig_load)
    # 스킬은 보상 삭제됐지만 미확인 평가 때문에 rolled_back=True 를 거짓 주장하지 않는다
    assert skill_store.load("post_pub_unverifiable_skill") is None
    failed_unv = skill_proposals.get_proposal(p_unverifiable["id"])
    assert failed_unv is not None and failed_unv["status"] == "failed"
    assert failed_unv["failure"]["rolled_back"] is False
    assert any("cannot confirm rollback" in msg for msg in failed_unv["failure"]["rollback_problems"])


def test_in_flight_reconciliation_refuses_ambiguous_unrelated_eval_and_handles_version_gap(isolated_root, monkeypatch):
    orig_publish = eval_store.publish

    # 1. Create 실패 시 디스크에 다른 본문의 무관한 평가가 발견되면 삭제하지 않고 rolled_back=False 로 기록하며 스킬·앞선 평가는 보상한다
    p_amb_create = skill_proposals.create_proposal({
        "skill": _valid_skill("amb_create_skill"),
        "evals": [_valid_eval("amb_c1"), _valid_eval("amb_c2")],
    })
    unrelated_c2 = {**_valid_eval("amb_c2"), "description": "Unrelated external eval definition"}

    def write_unrelated_on_create(doc, **kwargs):
        if doc["id"] == "amb_c2":
            orig_publish(unrelated_c2, create=True)
            raise OSError("simulated ambiguous create failure")
        return orig_publish(doc, **kwargs)

    monkeypatch.setattr(eval_store, "publish", write_unrelated_on_create)
    with pytest.raises(skill_proposals.SkillProposalConflict, match="eval_commit"):
        skill_proposals.approve_proposal(
            p_amb_create["id"],
            revision=p_amb_create["revision"],
            proposal_hash=p_amb_create["proposal_hash"],
            proof={"by": "owner"},
        )
    assert skill_store.load("amb_create_skill") is None
    assert eval_store.load("amb_c1") is None
    still_there = eval_store.load("amb_c2")
    assert still_there is not None and still_there["description"] == "Unrelated external eval definition"
    f1 = skill_proposals.get_proposal(p_amb_create["id"])
    assert f1 is not None and f1["status"] == "failed" and f1["receipt"] is None
    assert f1["failure"]["rolled_back"] is False
    assert any("avoid clobbering" in msg for msg in f1["failure"]["rollback_problems"])

    # 2. Update 실패 시 예기치 않은 본문/버전이 디스크에 있으면 덮어쓰지 않고 rolled_back=False 로 기록한다
    monkeypatch.setattr(eval_store, "publish", orig_publish)
    base_u = skill_proposals.create_proposal({
        "skill": _valid_skill("amb_upd_skill", checks="- base"),
        "evals": [_valid_eval("amb_u1")],
    })
    reg_u = skill_proposals.approve_proposal(
        base_u["id"], revision=base_u["revision"], proposal_hash=base_u["proposal_hash"], proof={"by": "owner"}
    )
    orig_skill_text = skill_store.load("amb_upd_skill").text
    p_amb_upd = skill_proposals.create_proposal({
        "mode": "update",
        "base_version": reg_u["receipt"]["skill"]["version"],
        "skill": _valid_skill("amb_upd_skill", checks="- new"),
        "evals": [{**_valid_eval("amb_u1"), "mode": "update", "base_version": 1, "description": "Proposal v2"}],
    })

    def write_unrelated_on_update(doc, **kwargs):
        if doc["id"] == "amb_u1":
            other = {**_valid_eval("amb_u1"), "version": 1, "description": "External v2"}
            orig_publish(other, base_version=1, create=False)
            raise OSError("simulated ambiguous update failure")
        return orig_publish(doc, **kwargs)

    monkeypatch.setattr(eval_store, "publish", write_unrelated_on_update)
    with pytest.raises(skill_proposals.SkillProposalConflict, match="eval_commit"):
        skill_proposals.approve_proposal(
            p_amb_upd["id"],
            revision=p_amb_upd["revision"],
            proposal_hash=p_amb_upd["proposal_hash"],
            proof={"by": "owner"},
        )
    assert skill_store.load("amb_upd_skill").text == orig_skill_text
    u_after = eval_store.load("amb_u1")
    assert u_after is not None and u_after["description"] == "External v2" and u_after["version"] == 2
    f2 = skill_proposals.get_proposal(p_amb_upd["id"])
    assert f2 is not None and f2["status"] == "failed" and f2["failure"]["rolled_back"] is False

    # 3. Update 실패 시 같은 이전 버전(v1)이지만 본문이 변조되어 있으면 '미변경'으로 오판하지 않고 rolled_back=False 로 기록한다
    monkeypatch.setattr(eval_store, "publish", orig_publish)
    base_s = skill_proposals.create_proposal({
        "skill": _valid_skill("same_ver_skill", checks="- base"),
        "evals": [_valid_eval("same_ver_eval")],
    })
    reg_s = skill_proposals.approve_proposal(
        base_s["id"], revision=base_s["revision"], proposal_hash=base_s["proposal_hash"], proof={"by": "owner"}
    )
    orig_same_skill = skill_store.load("same_ver_skill").text
    p_same = skill_proposals.create_proposal({
        "mode": "update",
        "base_version": reg_s["receipt"]["skill"]["version"],
        "skill": _valid_skill("same_ver_skill", checks="- updated"),
        "evals": [{**_valid_eval("same_ver_eval"), "mode": "update", "base_version": 1, "description": "Proposal desc"}],
    })

    def tamper_same_version(doc, **kwargs):
        if doc["id"] == "same_ver_eval":
            p = eval_store.path_of("same_ver_eval")
            cur = json.loads(p.read_text(encoding="utf-8"))
            cur["description"] = "Tampered at same version 1"
            p.write_text(json.dumps(cur, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            raise OSError("simulated failure with same-version tampered body")
        return orig_publish(doc, **kwargs)

    monkeypatch.setattr(eval_store, "publish", tamper_same_version)
    with pytest.raises(skill_proposals.SkillProposalConflict, match="eval_commit"):
        skill_proposals.approve_proposal(
            p_same["id"],
            revision=p_same["revision"],
            proposal_hash=p_same["proposal_hash"],
            proof={"by": "owner"},
        )
    assert skill_store.load("same_ver_skill").text == orig_same_skill
    s_after = eval_store.load("same_ver_eval")
    assert s_after is not None and s_after["version"] == 1 and s_after["description"] == "Tampered at same version 1"
    f3 = skill_proposals.get_proposal(p_same["id"])
    assert f3 is not None and f3["status"] == "failed" and f3["failure"]["rolled_back"] is False

    # 4. 삭제 후 재생성(비연속 버전 이력: counter=1 -> 의도된 새 버전=2)에서 발행 직후 오류 발생 시 의도 버전(v2)과 일치해 안전히 삭제 보상한다
    monkeypatch.setattr(eval_store, "publish", orig_publish)
    orig_publish(_valid_eval("gap_eval"), create=True)
    eval_store.delete("gap_eval", base_version=1)
    p_gap = skill_proposals.create_proposal({
        "skill": _valid_skill("gap_skill"),
        "evals": [_valid_eval("gap_eval")],
    })

    def publish_gap_then_fail(doc, **kwargs):
        published = orig_publish(doc, **kwargs)
        assert published["version"] == 2
        raise OSError("simulated post-publication failure after version gap")

    monkeypatch.setattr(eval_store, "publish", publish_gap_then_fail)
    with pytest.raises(skill_proposals.SkillProposalConflict, match="eval_commit"):
        skill_proposals.approve_proposal(
            p_gap["id"],
            revision=p_gap["revision"],
            proposal_hash=p_gap["proposal_hash"],
            proof={"by": "owner"},
        )
    assert skill_store.load("gap_skill") is None
    assert eval_store.load("gap_eval") is None
    f4 = skill_proposals.get_proposal(p_gap["id"])
    assert f4 is not None and f4["status"] == "failed" and f4["failure"]["rolled_back"] is True
