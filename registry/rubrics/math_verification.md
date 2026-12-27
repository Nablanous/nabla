# Rubric: 수학·물리 풀이 검증 (Math Verification)

주어진 풀이를 아래 4개 항목으로 검증하라. 각 항목을 pass / fail 로 판정하고, fail 이면 근거를 한 줄로 쓴다.

| 항목 | 판정 기준 |
|------|-----------|
| **차원 분석 (dimensional analysis)** | 최종 식·중간 식의 차원이 SI 단위로 일관되는가? 더해지는 항들의 차원이 같은가? |
| **경계·극한 케이스 (boundary/limit)** | 변수를 0, ∞, 특수값으로 보낼 때 답이 알려진 물리적 극한과 일치하는가? |
| **수치 검산 (numerical check)** | 대표값을 대입한 결과가 물리적으로 타당한 크기인가? 계산 산술 오류는 없는가? |
| **논리 비약 (logical gap)** | 각 단계가 이전 단계로부터 정당하게 도출되는가? 근거 없는 도약이나 순환 논증은 없는가? |

## 출력 규칙
- 4개 항목 중 하나라도 fail 이면 전체 verdict = "fail".
- fail 항목명을 failed_items 리스트에 담고, feedback 에 무엇을 어떻게 고쳐야 하는지 구체적으로 쓴다.
- 모두 pass 이면 verdict = "pass", failed_items = [].
