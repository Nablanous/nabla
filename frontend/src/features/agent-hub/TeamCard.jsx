// 조직도 카드가 쓰는 역할과 실행체의 접근 이름.
export function memberTitle(member) {
  const text = [member.role, member.label].filter(Boolean).join(' · ')
  return member.missing ? `${text} — not registered here` : text
}
