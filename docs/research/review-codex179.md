# 독립 검토: 커밋 9219e14 (Codex 0.179 Code Mode 대응, Claude Opus 5.5, 읽기 전용, 2026-12-20)

## P0
없음. 코드 읽기로는 도구가 실제로 실행됐는데도 통과하는 스트림을 찾지 못했다.

## P1
### P1-1. 확인 기록이 실제 명령과 묶여 있지 않음 (예전부터 있던 결함)
- 근거: 기록 키는 `codex@2` + 버전·경로·해시뿐이다(`tool_checks.py`, `cli.py` `verification()`). `-m <모델>`, `model_reasoning_effort`, Fast(`service_tier`, `features.fast_mode`)는 키에 없다. 모델은 설정 화면에서 자유 입력.
- 재현: 기본 모델로 미끼 시험 통과 후 모델이나 speed를 바꾸면 `verified`가 유지되고 미끼 시험이 다시 돌지 않는다.
- 결과: 시험하지 않은 명령으로 회의 대화록이 나간다. 이벤트 검사는 item을 내지 않는 도구를 잡지 못한다.
- 고치는 방법: 키를 `codex@` + sha256(`-o` 값을 자리표시자로 바꾼 실제 인자)로. 시험은 실제로 돌린 인자로 기록하고, `verification()`은 현재 설정의 `command()`로 같은 값을 계산한다. 모델·speed·effort 변경 시 `unverified`와 자동 재시험을 시험으로 고정.

## P2
### P2-1. 새 명령에서 MCP 단독 실패의 즉시 재시험이 사라짐 (이번 커밋의 회귀)
- `only_mcp`가 `item.completed/error`를 허용하지 않는데, 새 명령은 매번 host-disabled 경고 item을 낸다. 경고 + `mcp_tool_call`은 재시험 없이 영구 실패한다(가용성 문제, 닫힌 쪽).
- 가짜 CLI가 경고를 내지 않아 시험이 놓쳤다.
- 고치는 방법: `codex_events`가 `mcp_only`를 직접 계산(도구 이유가 MCP뿐, error item은 모두 정확한 host 경고, tool_call 없음). 가짜 CLI는 모든 모드에서 경고를 낸다.

### P2-2. 하위 에이전트(`collaboration.*`) 경로가 실측된 적 없음
- 코드상 `tool_call`의 다른 tool 이름이나 모르는 item 타입은 실패한다. 그러나 하위 에이전트가 부모 스트림에 item을 남기지 않고 실행될 수 있는지는 미확인[가설]. 미끼 프롬프트도 하위 에이전트를 시키지 않는다.
- 고치는 방법: Mac mini 0.179에서 새 명령으로 하위 에이전트 생성을 시켜 item 모양과 카나리 노출을 실측하고 시험 고정값으로 넣는다. item 없이 실행되면 차단 수단을 찾을 때까지 `unverified`.

## P3
- P3-1. 실제 호출은 JSON이 아닌 줄이 하나라도 있으면 `ProviderError`로 판정 없이 재시도한다. 미끼 시험은 `invalid_event`. dict 이벤트를 먼저 판정해 도구 이유가 있으면 `ToolUseDetected`를 내도록.
- P3-2. `_blocked_exec`가 exec 쌍을 개수 제한 없이·중첩까지 허용. 실측 모양(쌍, 중첩 없음, 다른 item과 겹치지 않음)으로 좁힐 것.
- P3-3. 빠진 시험: exec가 `item.updated`로 오는 경우, 경고가 started/updated로 오거나 exec 뒤에 오는 경우, `collab_tool_call` 타입, 경고 + MCP 단독 재시험.

## 확인한 사실
- exec 무해 인정 조건: 인자에 `features.code_mode_host=false` 정확히 한 번, 경고 item이 `item.completed`·type error·message 정확 일치·severity 없음/warning, exec item 필드가 id·type·tool뿐, 같은 id로 started 다음 completed. 그 밖은 실패.
- 모델 출력은 `agent_message` 안의 JSON 문자열이라 별도 이벤트 줄로 경고를 위조할 수 없다[추정: CLI가 stdout에 JSONL만 쓴다는 전제].
- 실제 호출과 미끼 시험은 같은 `Codex.command`와 `events.codex_events`를 쓴다(차이는 P3-1, P1-1).
- 옛 `codex` 기록은 새 코드에서 쓰이지 않고, 0.163–0.167 고정 허용은 제거됐다.
