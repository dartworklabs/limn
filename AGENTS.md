# Limn — 에이전트 안내

Limn은 LaTeX 원고 PDF에서 드래그한 영역을 `.tex` 파일·줄 범위로 되돌려 주고, 사람과 에이전트가 함께 처리하는 **핀**으로 관리하는 서버다. 이 파일은 이 저장소에서 일하는 에이전트의 입구다.

## 먼저 읽을 것

설계의 정본은 System Handbook [`docs/handbook/`](docs/handbook/index.md)이다. 작업과 관련된 topic만 골라 읽는다.

| 할 일 | 읽을 topic |
| --- | --- |
| 무엇이든 처음 | [purpose.md](docs/handbook/purpose.md) — 목적과 영역별 진실 소스 |
| 코드를 놓을 자리, 의존성·저장·보안 경계 | [architecture.md](docs/handbook/architecture.md) — 불변식과 멈춤 신호 |
| 코드를 쓰거나 리뷰 | [code-style-roadmap.md](docs/handbook/code-style-roadmap.md) — 코딩 스킬의 Limn 적용 경계와 검증 범위 |
| 핀 규칙·위치 계산 | [domain.md](docs/handbook/domain.md) |
| 뷰어 화면 | [viewer.md](docs/handbook/viewer.md) |
| 빌드·동기화 | [build-sync.md](docs/handbook/build-sync.md) |
| HTTP API·`pins.md` | [api.md](docs/handbook/api.md) — 에이전트 계약, 호환을 깨지 않는다 |
| 테스트·합격 기준 | [verification.md](docs/handbook/verification.md) |
| 변경 절차·ADR·릴리스 | [workflow.md](docs/handbook/workflow.md) |

전체 topic 목록은 [index.md](docs/handbook/index.md)의 목록이 정본이다. 현재 규칙의 이유는 각 topic 본문에 있고, [`docs/adr/`](docs/adr/index.md)는 결정의 경위와 출처를 담는다.

## 반드시 지킬 것

- 서버는 기본 `127.0.0.1`에 묶고, loopback 밖 바인드는 `--auth trusted-proxy`일 때만 허용한다. 신원·토큰·역할 코드는 보안 경계다. 서버 런타임은 표준 라이브러리만 쓴다 (`dependencies = []`).
- `pins.md` 형식과 HTTP API(경로·필드·상태 이름)는 다른 저장소의 에이전트가 읽는 계약이다. 더하기만 하고, 바꾸려면 먼저 설계 승인을 받는다.
- 핀 파일은 `transact()`의 잠금·순서를 거쳐서만 쓴다.
- 코딩 규칙은 팀 스킬(`code-implement`, `code-testing`, `code-security`)이 기존 코드 관례보다 우선한다.
- 커밋은 모두 `git commit -s` 로 만들고, 메시지 끝에 `I agree to the Limn CLA (CLA.md).` 줄을 둔다. 이 두 줄이 그 커밋에 대해 [CLA.md](CLA.md)에 동의한다는 표시다([CONTRIBUTING.md](CONTRIBUTING.md) §Contributor license agreement). 올린 커밋은 고쳐 쓸 수 없으므로 처음부터 단다.
- 코드·주석·docstring·커밋 메시지는 영어, Handbook은 한국어. `README`는 영어·한국어 두 벌을 함께 고치고, 에이전트 스킬(`skills/limn/`)은 영어 한 벌만 둔다.
- 앱 이름은 Limn 하나. 실제 이메일·홈 경로·호스트 이름을 넣지 않는다 (`alice@example.com` 형식을 쓴다).
- 뷰어의 모양이나 조작을 바꾸는 변경은 크기와 무관하게, `main`에 넣기 전에 네 기기군 PoC(전후 비교)를 소유자에게 보인다 ([workflow.md](docs/handbook/workflow.md) §화면 변경은 PoC를 먼저 보인다).
- [architecture.md](docs/handbook/architecture.md) §멈춤 신호에 걸리면 코드를 쓰기 전에 멈추고 묻는다.

## 검증

```bash
uv sync --group dev
uv run pytest -q -rs
bash src/limn/administration/tests/test_instances.sh
uv run ruff check
uv run ruff format --check
uv run shellcheck src/limn/administration/instances.sh src/limn/administration/instance_*.sh src/limn/administration/tests/test_instances.sh src/limn/builds/office_image/make.sh
uv run python tools/check_boundaries.py
uv run python tools/check_fitness.py
uv run python tools/check_types.py
npm ci --ignore-scripts && npm run typecheck
npm run build:check
uv run python tools/page_elements.py --check
npm run format:check
npm test
uv run python tools/strict_ratchet.py
```

현재 상태를 바꾼 변경은 해당 Handbook topic을 같은 변경에서 고친다. topic은 현재형으로 쓰고, 날짜·전후 수치·진행 기록·모듈별 줄 수는 PR·CHANGELOG에 둔다([workflow.md](docs/handbook/workflow.md) §문서 동기화).

## 스킬

이 저장소는 skm으로 프로젝트 스킬을 관리한다 (`.agents/skills.toml`). `.agents/skills/` 안의 심링크는 머신 전역 스킬이라 여기서 고치지 않는다.
