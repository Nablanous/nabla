"""Hermes 프로필 익명 라벨과 허용 잡 이름 규칙."""

from __future__ import annotations

from dataclasses import dataclass, field

from .redact import anon_tag


@dataclass
class Rules:
    hermes_profiles: dict[str, str] = field(default_factory=dict)
    # 그대로 보여도 되는 Hermes 잡 이름(운영자가 정한 것). Hermes 는 이름 없이 만든 잡에
    # 프롬프트 앞 50 자를 이름으로 저장하고 그 출처를 남기지 않아, 저장된 이름이 명시 이름인지
    # 증명할 길이 없다 — 이 목록에 없는 이름은 job-<id> 로 낸다
    hermes_job_names: frozenset[str] = field(default_factory=frozenset)

    def hermes_profile_label(self, profile: str) -> str:
        """프로필을 출력에 쓸 라벨. 규칙표에 선언된 프로필 이름(운영자가 공개하기로 한 이름)만
        그대로 쓰고, 디렉터리에서 발견된 미등록 프로필은 profile-<해시> 꼬리표로 바꾼다 —
        디렉터리 이름은 사람 이름일 수 있다."""
        return profile if profile in self.hermes_profiles else anon_tag("profile", profile)
