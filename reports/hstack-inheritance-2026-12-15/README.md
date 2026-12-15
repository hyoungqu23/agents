# #164 네이티브 워커 상속 검증 · 2026-12-15

기준 커밋 `55ebcfa`에서 분기한 구현을 임시 Git 저장소에서 검증했다. Claude Code 2.1.346과 Codex CLI 0.177.4에서 부모 세션을 하나씩 사용했다. 새 비포크 워커 8개 중 기본 좌석 6개는 부모의 모델과 강도가 모두 일치했고, 파일에 지정한 좌석 2개는 지정값이 일치했다. [관측 결과](evidence.json)의 부모와 워커 ID는 각각 SHA-256으로 치환했다.

| 호스트 | 순서 | 부모의 실제 모델과 강도 | 요청 | 워커의 실제 모델과 강도 |
| --- | --- | --- | --- | --- |
| Claude | 1 | Opus 5.5 low | 생략 | Opus 5.5 low |
| Claude | 2 | Opus 5.5 high | 생략 | Opus 5.5 high |
| Claude | 3 | Sonnet 5.5 high | 생략 | Sonnet 5.5 high |
| Claude | 4 | Sonnet 5.5 high | Opus 5.5 xhigh | Opus 5.5 xhigh |
| Codex | 1 | GPT-6.3-Astra low | 생략 | GPT-6.3-Astra low |
| Codex | 2 | GPT-6.3-Astra high | 생략 | GPT-6.3-Astra high |
| Codex | 3 | GPT-6.2-Astra high | 생략 | GPT-6.2-Astra high |
| Codex | 4 | GPT-6.2-Astra low | GPT-6.3-Astra high | GPT-6.3-Astra high |

## 방법과 근거

- 각 호스트의 임시 좌석 파일에 `judgment and prose`만 명시했다. 순서 1~3은 생략한 `bug-fix`, 4는 명시한 역할을 사용했다. 외부 테스트 프로그램이 워크트리의 `route`와 `native-reserve` 결과를 대조하고 조율자에게 독립된 단답 과제를 전달했다. 가용한 지정 필드만 반영하도록 지시하고 실제 호출 인자를 확인했다. 일반 스킬의 자동 위임이나 설치된 플러그인의 동작은 이 실험 범위에 포함하지 않았다.
- Claude Code의 저장값은 opus xhigh였다. `--model opus --effort low`로 시작하고 같은 비대화형 세션에서 `/effort high`, `/model sonnet`을 차례로 실행했다. Agent 호출은 모두 비포크 general-purpose였고 1~3에서 model과 effort가 없었다. 4에서는 opus 별칭과 xhigh를 전달했다. 도구 호출 ID와 워커 ID를 연결하고 결과의 resolvedModel 및 워커 메시지 모델을 대조했다. 강도는 이번 테스트의 부모·자식 assistant 기록에서 확인했다. 이 필드는 버전 의존적인 보조 근거이며 /tasks 표시에서 추론하지 않았다.
- Codex는 격리한 설정에 GPT-6.3-Astra medium을 저장하고 multi_agent_v2를 켰다. 동일 부모 스레드의 앱 서버 turn/start로 모델과 강도를 변경했다. 첫 워커 후 수집기가 subAgentActivity 이벤트를 인식하지 못해 같은 스레드를 재개했다. 명시 좌석 검사 때도 같은 ID를 재개했다. 모든 호출에서 fork_turns=none을 확인했다. 자식의 thread_spawn 부모 ID가 일치하고 forked_from_id가 없었으며 turn_context의 model·effort를 대조했다. 1~3에는 두 지정 인자가 없었고 4에서만 모델과 강도를 명시했다.
- 각 워커 완료 후 실행 기록에 ID를 먼저 확인하고 같은 attempt·worker로 모델, 강도 증거를 순서대로 보완했다. finish와 close-run이 성공했다. 기본 좌석은 요청 필드가 비어 있으므로 이 표의 상속 판정은 실제 부모와 자식 값을 별도 비교한 결과다.

## 한계와 후속 확인

Codex TUI의 /model 선택 화면은 조작하지 않았다. TUI 자체를 확인하려면 같은 대화에서 강도만 변경한 뒤 새 워커를 시작하고, 이어서 모델만 변경해 비포크 호출 인자와 부모·자식 turn_context를 다시 비교한다. 이전 워커는 종료한 뒤 다음 워커를 시작했으므로 실행 중인 워커에 대한 소급 변경은 관측하지 않았다. 지정 인자가 숨겨진 도구의 위임 차단은 자동 테스트로 확인했다. 비용과 Swarm 병렬 수에 따른 영향은 #155에서 확인한다.
