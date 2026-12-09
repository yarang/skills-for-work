# 릴리스 계획: skills-for-work

- 모드: existing     명세: release-flow.toml     기준 커밋: bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb
- 판정: 경고 2

## 작업 분해
| 행 | 디렉터리 | 할 일 | 의존 행 | 병렬 가능 |
|---|---|---|---|---|
| 1 | shared | 버전 올림·CHANGELOG·태그 | — | 아니오 |
| 2 | developer | 버전 올림·CHANGELOG·태그; 범위 갱신: shared >=0.2.0 <0.3 | 1 | 아니오 |

## 버전
| 행 | 단위 | 종류 | 현재 → 제안 | 수준 | 근거 | 태그 / CHANGELOG |
|---|---|---|---|---|---|---|
| 1 | shared | 변경 | 0.2.2 → 0.3.0 | minor [추정] | SKILL.md 공개 절차 추가 | shared-v0.3.0 / shared/CHANGELOG.md |
| 2 | work-standards | 전이 | 0.6.0 → 0.6.1 | patch [사실] | shared 0.3.0가 범위 >=0.2.0 <0.3 밖 | work-standards-v0.6.1 / developer/CHANGELOG.md |

## 정합성 검사
| 불변식 | 결과 | 대상 | 내용 |
|---|---|---|---|
| 제공자 먼저 | 통과 | — | 순환이 없습니다 |
| 소비자 범위 | 경고 | work-standards→shared | 제안 0.3.0가 범위 밖 → 전이 |
| 버전 정본 한 곳 | 통과 | — | 미러 없음 |
| 한 커밋 한 단위 | 통과 | — | 경로가 서로 포함하지 않고 commit_scope에 {id}가 있습니다 |
| 변경 후 버전 그대로 | 경고 | shared | 코드가 바뀌었는데 버전이 그대로 |

## 불일치 (추정값 ≠ 저작값)
| 단위 | 필드 | 저작값 | 추정값 |
|---|---|---|---|

## 변경 없음
없음

## 열린 질문
없음
