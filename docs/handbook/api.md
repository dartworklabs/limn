# HTTP API·pins.md 계약

Limn 서버(`limn serve`, 구현은 [`src/limn/server.py`](../../src/limn/server.py))는 뷰어와 에이전트에게 같은 HTTP API를 연다. 여러 논문을 여는 홈에서는 논문마다 `/p/<id>` 아래에 같은 API가 있고, 홈 자신의 경로는 [home.md](home.md) §HTTP에 있다. 에이전트는 이 API와 `<state_dir>/pins.md` 표만 보고 핀을 읽고, 잡고, 고친 뒤 닫는다. 이 문서는 그 계약 전체를 다룬다. 요청 경계, 엔드포인트, 핀 수정·닫기·claim·겹침 규칙, 레코드 스키마, pins.md 형식이 여기에 있다.

스킬의 [references/api.md](../../skills/limn/references/api.md) 의 짧은 API 표로 모자랄 때 이 문서를 연다. 경로·필드·상태·pins.md 표시를 바꾸거나 새로 더할 때는 같은 diff에서 이 문서를 고친다. 재빌드·자동 동기화·위치 추정은 [build-sync.md](build-sync.md) 에 있다. Host·Origin 검사 규칙은 [operations.md](operations.md) §Host·Origin 검사에 있다.

> **핵심**
>
> 이 API와 pins.md 형식은 다른 저장소의 에이전트가 읽는 안정 계약이다. 경로, JSON 필드 이름, 상태 이름, pins.md 형식(열, 번호 칸 표시, 한국어 머리말 낱말)은 버전을 붙인 이관 계획 없이 바꾸지 않는다. 새 필드와 새 경로는 덧붙이기만 한다. HTTP 전송 입장을 통과한 API 오류 응답은 한국어 메시지와 이유 코드를 담은 `{"error": ..., "reason": ...}` JSON이다(§오류 응답). 이 원칙의 정본은 [CONTRIBUTING.md](../../CONTRIBUTING.md) 다. 필드나 경로 뒤의 `(0.3.4+)` 같은 표시는 그것이 처음 들어간 버전이다.

## Typst 원고

`GET /api/docs`와 `/api/meta`에서 `kind`는 `typst`, `view_only`는 거짓이다. `POST /api/rebuild`를 받으며 빌드 중 `phase`가 `typst`일 수 있다.
`POST /api/pick`은 요청의 `pdf_build`에서 찾은 줄을 현재 원문으로 옮겨 `via: "typst"`, `raw` 단계와 상자를 준다. 드래그한 글이 모두 답한 줄의 것이면 `score`는 `null`이다. 다른 파일의 글이 섞였으면 `score`가 답한 줄의 글자 몫(0–1)이고 `warn`이 대조가 약하다고 알린다. 같은 파일의 먼 줄이 섞였으면 `warn`이 그 줄을 알린다. `GET /api/snippet?levels=1&boxes=1`에서도 조정한 범위의 상자를 받는다.
줄을 확정하지 못하면 기존 `region` 응답이다. 이때 `pdf`는 원고의 메인 파일 경로이고 `pdf_build`는 그 화면의 발행본이다. `POST /api/pin`에 `file`·`lo`·`hi` 없이 쪽과 영역을 보낸다. 줄 핀에만 `suggest`를 붙인다. 핀 상태, 제안 원문 대조, 권한, `pins.md` 열은 같다.

## HWP·Word 문서

`GET /api/docs`와 `/api/meta`에서 `kind`는 `hwp`(`.hwp`·`.hwpx`)나 `word`(`.docx`)이고 `view_only`는 거짓이다. 재빌드, pick, 상자, 핀 생성은 §Typst 원고와 같다. 빌드 중 `phase`와 pick의 `via`는 `hwp`나 `word`다.
이 두 종류에서 `lo`·`hi`와 `L41-L43`은 줄이 아니라 문단 번호다. 제안 수정의 `base`·`text`도 한 줄이 문단 하나다.
Git 이력과 `/api/revision-diff`가 있고, diff의 줄 N은 문단 N이다(§두 커밋 사이의 'HWP·Word 문서의 변경'). 비교 PDF는 없다.
`pins.md`에서는 문서 소절 제목이 `— 번호는 문단 번호`로 끝나고, 안내 문단에 `limn para`로 읽고 고치라는 문장이 붙는다. 이런 문서가 있으면 문서가 하나인 인스턴스도 소절로 나눈다.

## 요청 형식과 경계

`--max-connections N`은 기본 비활성인 리스너별 선택형 TCP 입장 상한이다. 양의 N을 주면 pending·active·idle keep-alive의 소켓 수명을 모두 세고 물리적 정리 뒤 자리를 돌려준다. 상한에 찬 새 소켓은 HTTP·신원을 읽기 전에 EOF 또는 reset으로 닫는다. HTTP `503`·`429`나 JSON·`reason`을 추가하지 않으며 프록시의 오류 변환·재시도는 이 API 계약 밖이다. 생략하면 기존 무제한 동작이다. 입장한 연결의 요청은 매번 기존 본문·Host/Origin·신원·역할·오류와 30초 timeout 규칙을 지킨다. 실제 worker 시작의 불확실성은 입장을 막고 기존 runtime 정리 뒤 nonzero로 끝내며 다른 daemon 작업을 끊을 수 있다. 작업 완료·rollback·모든 파생 파일의 동시 완료나 전체 종료 SLA는 보장하지 않는다. 설정·운영 비용과 별도 활성화는 [operations.md](operations.md) §선택형 연결 입장 상한이 설명한다. 출처: [ADR-0016 D1–D5](../adr/0016-optional-connection-admission.md#결정).

요청 본문은 1 MiB 이하의 JSON 객체여야 하고 `Content-Type: application/json` 을 달아야 한다. 어기면 `400`·`413`·`415` 중 하나가 온다. 본문이 없는 POST는 헤더 없이도 통과한다. 에이전트의 `curl -X POST …/close` 가 이런 요청이다.

JSON 객체는 중첩된 객체까지 키가 한 번만 나와야 한다. 같은 키의 반복, `NaN`·`Infinity`와 유한수 범위를 넘는 실수, 단독 surrogate 문자는 `400 bad_json`이다. 쿼리 키도 URL 디코딩 뒤 한 번만 나와야 한다. 같은 값의 반복과 빈 값이 섞인 반복도 `400 bad_query`이며, 잘못된 퍼센트 escape나 UTF-8도 같은 코드로 거부한다. URL의 비ASCII 문자는 UTF-8로 퍼센트 인코딩해야 한다. 한 번만 나온 빈 쿼리 값은 기존처럼 생략으로 읽는다. 정상적인 단일값 요청의 경로·필드·성공 응답은 그대로다.

`Host`·`Origin`·`Content-Type`·Tailscale 신원 헤더와 trusted-proxy 방식의 설정된 신원 헤더는 같은 값이어도 중복이면 `400 duplicate_header`다. `Authorization` 중복은 `401 bad_bearer`, `Content-Length` 중복은 `400 bad_content_length`다. 목록형 전달·언어 협상 헤더에는 이 단일값 규칙을 적용하지 않는다. 본문·쿼리의 전송 형식 파싱이 거부된 요청은 사람 목록이나 핀을 기록하지 않는다. 기능별 필드 검사는 그 뒤에 수행한다.

HTTP 전송 입장을 통과한 API 오류 응답은 `{"error": "<한국어 메시지>", "reason": "<이유 코드>"}` JSON이다(§오류 응답). 입장한 요청의 예상 밖 예외도 연결을 끊지 않고 `500` JSON으로 돌려준다. 답을 보내기 시작한 뒤의 예외만 연결을 닫는다. 그때 `500` 을 보내면 같은 연결의 다음 요청에 대한 답으로 읽힌다.

- **본문을 먼저 끝까지 읽는다.** 서버는 어떤 응답보다 먼저 본문을 Content-Length 만큼 읽는다. 오류(`4xx`·`5xx`)를 보낸 뒤에는 연결을 닫는다. 읽지 않고 거절한 본문(1 MiB를 넘는 본문, `Transfer-Encoding`)은 거절을 보낸 뒤 클라이언트가 멈출 때까지, 길어도 30초 동안 받아서 버린다. 본문을 다 보낸 뒤에야 답을 읽는 클라이언트도 거절을 받게 하기 위해서다. 읽지 않은 본문이 남으면 같은 keep-alive 연결의 다음 요청으로 해석된다. 그러면 신원 확인, `--allow`·`--members-only` 입장 검사, 작성자 기록을 우회할 수 있다. `tailscale serve` 는 백엔드 연결을 재사용하므로 이 틈이 실제로 열린다.
- **형식이 깨진 요청은 `400`** 이다. HTTP 버전이 없는 요청 줄(HTTP/0.9), URL로 읽을 수 없는 요청 대상(짝이 맞지 않는 대괄호), 온전하지 않은 헤더 구역도 여기에 든다. 헤더 줄은 `이름:값` 이거나 앞 헤더를 잇는 줄(빈칸이나 탭으로 시작)이고, 구역은 빈 줄로 끝난다. 그래서 콜론이나 이름이 없는 줄, 콜론 앞에 빈칸이 있는 줄, 잇는 줄로 시작하는 구역, 줄 끝이 아닌 자리의 CR, 빈 줄 전에 연결이 끝난 구역은 모두 거절이다. 헤더 파서는 이런 줄을 버리거나 거기서 멈추므로, 받아들이면 본문 길이나 전달 헤더를 놓친 채 다른 요청으로 판단하게 된다. 요청을 읽기 전의 거절이라 답은 표준 라이브러리의 오류 쪽(HTML)이고 `reason` 이 없다.
- **`Transfer-Encoding` 요청은 `400`** 이다. Content-Length 가 여러 개이거나 음이 아닌 정수가 아니어도 `400` 이다.
- **잘린 본문은 실행하지 않는다.** 본문이 Content-Length 보다 짧게 끊기면 `400` 이고 아무 동작도 하지 않는다. `/api/clear` 도 예외가 아니다.
- **교차 출처 `Origin` 과 낯선 `Host` 는 `403`** 이다. 허용하는 Host는 루프백 이름, `*.ts.net`, 그리고 `--public-host` 로 준 이름이다. 루프백 Host 의 `Origin` 은 이름과 포트가 Host 와 같아야 한다. `Sec-Fetch-Site` 가 `same-origin`·`none` 이 아닌 POST 도 `403 bad_origin` 이다. 두 헤더를 보내지 않는 에이전트 요청에는 영향이 없다. 규칙과 이유는 [operations.md](operations.md) §Host·Origin 검사에 있다.
- **소켓 타임아웃은 30초**다. 요청을 보내다 멈춘 연결, 응답을 받다 멈춘 연결, 유휴 keep-alive 연결이 닫힌다. 응답은 64 KiB씩 보내고 30초는 그 한 조각에 걸린다. 30초가 되기 전마다 한 바이트씩 움직이는 연결이 끝없이 남지 않도록 전체 시간에도 한도가 있다. 요청 본문과 응답은 저마다 30초에 64 KiB마다 1초를 더한 시간 안에 끝나야 한다. 20 MB PDF라면 약 5분 30초다. 요청 줄과 헤더는 첫 바이트가 온 뒤 모두 합쳐 30초 안에 와야 한다. 이 시간을 넘긴 연결은 멈춘 연결처럼 답 없이 끊는다. 재빌드처럼 오래 걸리는 처리 시간과는 관계없다. 규칙은 `web/pace.py` 가 갖는다.
- **이 경계를 지난 요청은 신원 확인을 거친다.** 신원을 정하지 못하면 `401`, 들어올 수 없는 사람이면 `403`, 역할이 허락하지 않는 변경이면 `403` 이다. 순서와 규칙은 §인증에 있다.
- **원고 트리는 `--manuscript` 아래에서 점으로 시작하는 이름 아래를 뺀 곳이다.** `.git`·`.env`·`.ssh`·`.latexmkrc` 같은 이름은 저장소나 기기의 비밀이지 원고가 아니다. 파일 이름을 받는 경로(`/api/snippet`·`/api/overlaps`·새 핀·편집의 `loc`·닫기의 `changes`)는 심볼릭 링크를 푼 경로의 `--manuscript` 아래 부분에 점으로 시작하는 칸이 있으면 트리 밖으로 보고 거절한다. 이유 코드는 트리 밖 파일에 쓰던 `file_outside_manuscript`·`change_outside_manuscript` 그대로이고 문장도 같다. `a.b.tex` 처럼 이름 중간의 점, `~/.local/paper` 처럼 `--manuscript` 자신이 점 폴더 아래 있는 것은 상관없다. 상태 폴더도 원고 트리가 아니다. `--state-dir` 이 `--manuscript` 안(점이 아닌 이름 아래 포함)을 가리키면 그 폴더 아래(`people.json`·`tokens.json`·`audit.jsonl`·`events.jsonl`·핀 파일)는 같은 거절과 같은 문장으로 트리 밖이 된다. 상태 폴더는 이름의 표기가 아니라 디스크가 여는 폴더로 가리므로, 대소문자나 한글·악센트 조합이 다른 이름으로 불러도, Linux가 원고 안에 한 번 더 마운트한 자리로 불러도 같은 답이다. 상태 폴더의 파일이 커밋돼 있어도 변경 이력, 원문 diff, 비교 PDF의 두 쪽에는 들지 않는다. 커밋에는 디스크가 없어 이름으로 가린다. 한글·악센트의 조합은 구별하지 않고, 디스크가 대소문자를 구별하지 않으면 대소문자도 구별하지 않는다. 점 이름은 일부 디스크가 이름을 견줄 때 빼는 보이지 않는 글자를 앞에서 걷고 본다([architecture.md](architecture.md) 의 트리 규칙). 상태 폴더가 원고 옆이나 원고를 품은 위쪽에 있으면 트리에서 빠지는 것은 없다. 파일 이름의 한글·악센트는 합친 꼴로 보내도 풀린 꼴로 보내도 되고, 응답과 `pins.md` 는 디스크에 적힌 표기로 준다([domain.md](domain.md) §파일 이름을 가리는 법). 점 폴더나 상태 폴더를 가리키게 저장된 핀은 트리 밖 핀(`pin_outside_manuscript`)이다. 정본은 `src/limn/platform/files.py` 의 `tree_part` 다.
- **모든 응답은 다른 페이지의 프레임에 담기지 않는다.** 서버가 내는 모든 응답(표준 라이브러리가 직접 내는 `501` 같은 오류 쪽도)에 `X-Frame-Options: DENY` 와 `frame-ancestors 'none'` 이 든 `Content-Security-Policy` 가 붙는다. 다른 사이트가 뷰어를 투명한 틀에 넣어 클릭을 훔치는 일(클릭재킹)을 막는다. 에이전트가 받는 응답(JSON, `pins.md`, PDF, 쪽 이미지)의 CSP는 `frame-ancestors 'none'` 이 전부다. 원고 트리 그림 경로 `/api/asset` 만 거절까지 모든 응답이 그림 정책을 단다(아래 표). Limn이 조립하는 HTML 페이지 둘(뷰어 `GET /` 와 브라우저에게 보이는 거절 페이지)만 페이지 자신의 정책(같은 출처와 인라인 해시만 허용)을 싣는다. 정책의 값은 [architecture.md](architecture.md) 불변식 9에 있다.

### 오류 응답

`error` 가 있는 모든 거절은 같은 모양이다.

```json
{"error": "보기 권한(viewer)만 있는 계정입니다 — 핀·답글·닫기 같은 변경은 할 수 없습니다.", "reason": "viewer_only"}
```

- `error` 는 사람이 읽는 한국어 문장이고 계약이다. 글자 하나 바꾸지 않는다. `409` 의 `done`·`conflict`·`open`·`full`·`claimed` 처럼 `error` 가 이미 코드인 응답도 그대로다. 그 가운데 닫힌 핀의 `/edit`(`done`), 열린 핀의 `/confirm`(`open`), 스레드가 가득 찬 `/reply`(`full`)는 까닭을 말하는 한국어 문장 `detail` 을 함께 준다.
- 예상 밖 예외의 `500 internal` 만 받는 쪽에 따라 문장이 둘이다. `owner`·`editor`·`agent` 는 `서버 내부 오류: <예외 문장>` 을 받는다. 서버 로그 없이 원인을 바로 보라는 것이다. `viewer`(알 수 없는 `role` 값과 `people.json` 을 쓸 수 없는 동안의 사람 포함)는 고정 문장 `서버 내부 오류` 를 받는다. 예외 문장에는 상태 폴더 경로나 구현 세부가 들어갈 수 있고, 보기 권한에는 그것을 볼 이유가 없기 때문이다. 신원 판단·입장 검사를 마치기 전에 실패한 요청도 역할을 모르므로 닫힌 쪽인 고정 문장을 받는다. 예외 문장과 traceback은 역할과 관계없이 서버 stderr에 남는다. 문장을 고르는 곳은 HTTP 처리기(`src/limn/web/handler.py` 의 `internal_error_body`)이고, 역할 판단은 `Principal.sees_error_detail` 이다.
- `reason`(0.3.4+) 은 같은 거절의 안정 코드다(영문 소문자·숫자·`_`). 입장을 통과한 API 오류 본문에 붙고, 이 필드를 모르는 에이전트는 지나쳐도 된다. 있는 코드는 바꾸지 않고, 새 거절에는 새 코드를 더한다. `error` 가 이미 코드인 `409` 는 `reason` 도 같은 값이다.
- `4xx`·`5xx` 응답은 같은 코드를 `X-Limn-Reason` 헤더로도 싣는다(0.8.0+). 브라우저가 `/` 를 열다 받는 HTML 거절 쪽에는 본문에 코드가 없고, 뷰어의 서비스 워커는 거절된 쪽과 파일을 본문 없이 헤더로만 가린다([viewer.md](viewer.md) §끊긴 채 보기와 핀 쌓기).
- 한 코드가 뜻이 같은 여러 문장을 묶을 수 있다. 예를 들어 `bad_changes` 는 `changes` 모양이 틀린 네 경우다. 거절을 가르는 값(필드 이름, 한도, 줄 수)은 `error` 문장에만 있다.
- 비교 PDF 상태(`state:"error"`)의 `reason`(§상태와 캐시)과 `POST /api/pick` 이 `200` 으로 돌려주는 `{error, reason}` 도 같은 코드 집합이다.
- 뷰어는 영어 화면에서 이 코드로 메시지 표(`viewer/ui_en.json` 의 `reason:<코드>`)를 찾는다([viewer.md](viewer.md) §뷰어 규칙을 바꿀 때). 서버가 내는 코드마다 영어 문장이 있어야 하고, 서버가 내지 않는 코드의 문장은 없어야 한다(`src/limn/web/tests/test_errors.py`).

| 묶음 | 상태 | 코드 |
| --- | --- | --- |
| 요청 경계 | `400`·`403`·`413`·`415` | `transfer_encoding`·`bad_content_length`·`body_truncated`·`body_too_large`·`bad_content_type`·`bad_json`·`bad_query`·`duplicate_header`·`bad_host`·`bad_origin`·`invalid_authority` |
| 인증·입장·역할 | `401`·`403` | `unauthenticated`·`loopback_agent_off`(루프백 에이전트를 끈 인스턴스에 헤더 없는 로컬 요청)·`headerless`·`bad_bearer`·`bad_token`·`not_member`·`access_unreadable`(`access.json` 을 못 씀)·`people_unreadable`(관리 모드에서 `people.json` 을 못 씀)·`not_allowed`·`viewer_only`·`owner_only`·`confirm_by_human`·`verdict_human`(에이전트가 판정 핀을 만듦) |
| 멤버 관리(소유자 전용) | `400`·`409`·`500` | `bad_login`·`bad_access_request`(본문 모양)·`role_not_settable`(화면은 `viewer`·`editor` 만 줌)·`not_managed`(관리 모드가 아닌 인스턴스의 멤버 변경)·`always_managed`(여러 논문을 여는 서버에서 관리 모드를 끄려 함. [home.md](home.md) §들어오는 문)·`already_member`·`not_a_member`(멤버가 아닌 사람의 역할을 바꿈)·`last_owner`(마지막 `owner` 를 빼거나 내림)·`locks_out_owner`(이 누름이 만드는 상태가 요청한 소유자를 바로 거절하게 됨)·`flag_not_written`(`500`, 전환이 `people.json` 은 썼고 `access.json` 은 못 씀). |
| 경로 | `404` | `not_found`(없는 경로·vendor 파일), `no_such_paper`(여러 논문을 여는 홈에서 그 논문이 없거나 이 사람이 볼 수 없음. 둘을 구별하지 않는다, [home.md](home.md) §HTTP), `pdf_build_gone`(`?build=` 나 `/pages/<빌드>/` 의 빌드가 없음, pick 의 옛 빌드, `POST /api/hold` 의 빌드가 없음), `pdf_missing`(`?build=` 없이 지금 빌드의 PDF 가 없음) |
| 원고 자리 | `503` | `manuscript_strays`(홈의 논문에서 원고 폴더·빌드 폴더·주 파일이 등록한 원고 밖을 가리키는 링크로 바뀜. 되돌릴 때까지 모든 경로가 이 답이다, [home.md](home.md) §빌드 격리) |
| 문서 | `400`·`404` | `bad_doc`·`doc_mismatch`·`unknown_doc`·`no_source_lines`(보기 전용 문서나 영역 핀에 줄을 보냄. 판정 핀의 편집이면 `verdict_fixed`)·`view_only_no_rebuild`·`not_rendered_in_browser`(쪽으로 보이는 문서에 원문을 물음) |
| 원문 | `413`·`422` | `source_too_large`(본문에 `bytes`·`limit`)·`source_not_utf8`·`source_unreadable` — `GET /api/source`. `GET /api/revision-source` 는 같은 이름과 `not_a_file` 을 거절이 아니라 `200` 답의 한 쪽 `reason` 으로 준다(§변경 보기와 비교 PDF). HWP·Word 문서의 `GET /api/revision-diff` 도 `unread` 의 `reason` 으로 `source_too_large`·`source_unreadable`·`not_a_file` 과 `document_password`·`document_password_or_old`·`document_distribution`·`document_damaged` 를 준다(§두 커밋 사이) |
| 그림 | `400`·`413`·`415`·`422` | `bad_asset_path`·`asset_too_large`(본문에 `bytes`·`limit`)·`asset_too_many_pixels`(본문에 `width`·`height`·`limit`)·`asset_not_image`·`asset_unreadable` — `GET /api/asset` |
| 핀 | `404`·`409` | `pin_not_found`·`not_in_trash`·`pin_exists`, `409` 코드 `done`·`conflict`·`open`·`full`·`claimed`, 제안 수정의 원문 대조 `suggest_base_changed`(`409`, 본문에 `current`), 키만으로 묻기의 `idem_unknown`(`409`, §멱등 키 (`idem`)), 고른 글을 지금 원문에서 찾지 못한 줄 위치의 `source_changed`(`409`, §고른 판 (`src_mtime`)) |
| 핀 입력 | `400` | `not_integer`·`not_number`·`too_small`·`bad_note`·`note_too_long`·`bad_note_append`·`note_append_empty`·`note_append_too_long`·`bad_reply`·`reply_too_long`·`bad_ref`·`ref_too_long`·`bad_changes`·`too_many_changes`·`change_outside_manuscript`·`bad_pin`·`bad_assignee`·`unknown_assignee`·`bad_kind_req`·`bad_kind`·`bad_via`·`bad_scope`·`bad_el`·`bad_suggest`·`suggest_unsupported`·`suggest_too_long`·`suggest_noop`·`bad_idem`·`verdict_unsupported`·`verdict_unknown`(본문에 `choices`)·`verdict_conflict`·`verdict_page_target`·`verdict_fixed`·`bad_quote`·`bad_loc`·`bad_mentions`·`bad_event_cursor`·`bad_reopen`·`bad_review`·`text_required`·`bad_text`·`text_too_long`·`text_empty`·`base_rev_required`·`bad_done_at`·`bad_close_id`·`nothing_to_change`·`unknown_fields`·`confirm_required` |
| 위치 | `400`·`404`·`414` | `bad_file`(쿼리까지 합친 요청 주소가 4,096자를 넘으면 `414`)·`file_outside_manuscript`·`file_not_found`(`GET /api/revision-asset` 이 가리킨 그림이 그 판에 없으면 `404`)·`range_outside_file`·`pin_outside_manuscript`·`bad_page`·`page_out_of_range`·`bad_frac`·`bad_rival`·`frac_outside_page`·`bad_pdf_build`·`bad_holder`(`POST /api/hold` 의 `holder`) |
| pick(`200`) | `200` | `pdf_build_gone`·`generated_file`·`synctex_outside`·`source_unreadable`·`no_source_here` |
| 번역 짝 | `400`·`404`·`500`·`503` | `no_pair`(그 문서가 짝에 들지 않음)·`bad_pair_request`(짝 자리의 점 요청과 줄 요청을 섞었거나 어느 쪽도 다 채우지 않음)·`file_not_in_doc`(그 문서가 읽는 파일이 아님)·`bad_linked`·`bad_offset`·`pins_md_not_written`(`500`, 연결 값은 바뀌었고 `pins.md` 를 못 씀)·`pair_state_unreadable`(`503`, `pairs.json` 을 열 수 없음) — §번역 짝 문서. `GET /api/pair` 의 `limit` 은 변경 보기의 `bad_limit` 을 함께 쓴다 |
| 짝 자리(`200`) | `200` | `unlinked`·`pdf_build_gone`·`no_text_here`·`no_source_here`·`source_unreadable`·`pair_too_large` — `GET /api/pair-place` 의 `level: "none"` 답의 `reason`(§짝 자리 (`GET /api/pair-place`)) |
| 변경 보기 | `400`·`404`·`422`·`503` | `bad_commit`·`bad_limit`·`pin_with_base`·`no_history`·`too_many_files`·`commit_not_recent`·`base_too_old`·`diff_unreadable`·`not_in_repo`·`pin_not_in_doc`·`revision_not_ready`·`revision_pdf_missing`·`base_after_head`·`no_merge_base` |
| 비교 PDF | `409`·`422`·`503`, 상태 `error` | `no_parent`·`empty_range`·`tool_unavailable`·`timeout`·`size_limit`·`snapshot_failed`·`unsafe_snapshot`·`missing_main`·`diff_failed`·`compile_failed`·`invalid_pdf`·`unsafe_cache`·`busy`·`build_failed`·`scope_failed` |
| 업데이트 | `400` | `bad_update`(본문 모양이나 쿼리) — §정식 버전 확인과 설치 |
| 예상 밖 예외 | `500` | `internal` |

코드와 문장의 짝은 HTTP 층 `src/limn/web/`(공통 처리기·요청 파서)과 각 기능의 입력·응답(`SCOPE_REJECTIONS`·`RANGE_REJECTIONS`·`REVISION_FAILURES`는 `revisions/answer.py`, 빌드 실패 문구는 `builds/answer.py`)과 `src/limn/security/access.py`(신원·입장·역할 거절)가 정본이다. 비교 PDF 워커의 예상 밖 실패(`build_failed`)만 `src/limn/revisions/jobs.py` 에 있다. 번역 짝 경로의 문장은 `src/limn/pins/pairing/http.py`·`input.py` 에 있다. 문장마다 어느 코드인지는 `reason=` 을 찾으면 된다. 재빌드의 `409 {busy:true}`(§빌드)는 `error` 가 없는 상태 응답이라 이 모양이 아니다. 뷰어는 그 `409` 를 기다린 응답으로 받는다.

## 인증

모든 요청은 처리되기 전에 "이 요청은 누구인가"부터 정한다. 이 신원은 핀에 누가 했는지 적는 데 쓰고, 설정하면 들어올 수 있는 사람과 바꿀 수 있는 일도 가른다. 신원·역할의 뜻은 [domain.md](domain.md) §작성자 귀속에 있다. 서버 인자는 [operations.md](operations.md) §실행 인자, 인스턴스 설정 키와 `limn token`·`limn member` 명령은 [instances.md](instances.md) 에서 다룬다.

신뢰한 신원 헤더의 로그인은 전송 인코딩을 해독한 전체 값으로 검사한다. 200자를 넘거나 공백·제어 문자를 포함하거나 예약된 이름(`local`, `agent:` 접두사)이면 `401 unauthenticated`다. 잘라내거나 문자를 지워 다른 사람의 로그인으로 바꾸지 않으며, 잘못된 비어 있지 않은 로그인을 헤더 없는 요청으로 취급하지 않는다. 표시용 이름의 정리는 로그인·역할 판단에 영향을 주지 않는다.

> **핵심**
>
> 아무 설정도 하지 않은 테일넷 인스턴스(`--auth tailscale`, 허용 목록 없음)에서는 테일넷에서 닿는 사람은 누구나 들어와 첫 실제 변경 POST 뒤 역할 없이(`editor`) 기록되고, 헤더 없는 루프백 요청은 에이전트다. 역할, 허용 목록, 토큰 전용 운영은 모두 켜야만 적용된다.

### 신원을 정하는 순서

서버는 요청마다 아래 순서로 신원을 정한다. 앞 단계에서 정해지면 뒤 단계는 보지 않는다.

1. **`Authorization: Bearer <토큰>`** 이 있으면 에이전트 API 토큰으로 본다(§토큰). 유효한 토큰은 어떤 신원 헤더보다 앞선다. 요청자는 에이전트 `{"login": "agent:<토큰 이름>", "name": "<토큰 이름>"}` 이 된다. 이 규칙은 모든 신원 방식에 같다.
2. 토큰이 없으면 인스턴스의 **신원 방식**(`--auth`)이 정한다. 아래 표를 본다.
3. 신원 방식이 `tailscale` 일 때만, 헤더도 토큰도 없는 루프백 요청은 에이전트 `{"login":"local","name":"로컬/에이전트"}` 다. **폐지 예정**인 동작이다(§헤더 없는 루프백 에이전트). 이 기기를 부른 요청(`Host` 가 루프백 이름이거나 없고, `X-Forwarded-*`·`Forwarded` 헤더가 없는 요청)에만 해당한다. `tailscale serve` 를 거친 헤더 없는 요청(태그 장치 등)은 토큰을 쓰라는 메시지와 함께 `403` 이다.

어느 단계에서도 정해지지 않으면 `401 {"error": …}` 이고 응답 헤더 `WWW-Authenticate: Bearer realm="limn"` 이 붙는다. 오류 메시지는 에이전트에게 `limn token create <인스턴스>` 로 토큰을 받으라고 알려 준다. 헤더 없는 루프백 에이전트가 꺼진 `tailscale` 인스턴스에서, 이 기기가 보낸 헤더 없는 요청(프록시 표시 헤더 없음)의 `401` 메시지는 그 문구 뒤에 토큰 파일 안내를 더한다(0.3.3+): 서버가 아는 토큰 파일 경로로 쓴 `curl -H "Authorization: Bearer $(cat <파일>)" …` 형식, 그리고 파일이 아직 없으면 `limn token create <인스턴스> --save`. 기존 문구는 그대로 앞에 둔다.

| 신원 방식 | 신원을 읽는 곳 | 그 밖의 요청 |
| --- | --- | --- |
| `tailscale`(기본) | `Tailscale-User-Login`·`-Name`·`-Profile-Pic` 헤더. TCP 피어가 루프백일 때만 믿는다. `tailscale serve` 가 루프백에서 붙기 때문이다 | 헤더 없는 루프백 요청은 3단계로 간다. 루프백 밖 피어의 헤더는 무시하고 `401` |
| `local` | 루프백 요청은 모두 소유자(사람, 역할 `owner`)다. 로그인은 `--local-user`, 없으면 `$USER`, 그것도 없으면 `owner` 다. `$USER` 가 에이전트의 이름(`local`, `agent:…`)이거나 UTF-8이 아닐 때도 `owner` 다. Tailscale 헤더는 무시한다 | 루프백 밖은 `401`. 에이전트는 토큰을 써야 한다 |
| `trusted-proxy` | `--trusted-proxies`(기본 `127.0.0.1,::1`) 피어가 보낸 `--proxy-user-header`(기본 `X-Forwarded-User`) 헤더. 이름은 `--proxy-name-header`(기본 `X-Forwarded-Preferred-Username`)에서 읽는다. `--proxy-email-header` 를 주고 값이 오면 이메일이 로그인이다 | 그 밖의 피어나 사용자 헤더 없는 요청은 `401` |

헤더로 온 로그인이 `local` 이거나 `agent:` 로 시작하면 `401` 이다. 에이전트 신원은 토큰과 루프백 규칙으로만 생긴다. 사람이 헤더로 에이전트를 흉내 낼 수 없게 하려는 것이다.

```bash
export LIMN_TOKEN=limn_…            # limn token create <인스턴스> 가 한 번 보여 준 값
curl -s -H "Authorization: Bearer $LIMN_TOKEN" <base>/pins.md
curl -s -X POST -H "Authorization: Bearer $LIMN_TOKEN" -H 'Content-Type: application/json' \
  -d '{"reply": "…", "ref": "PR #12"}' <base>/api/pins/3/close
# 서버 머신의 에이전트: 소유자가 limn token create <인스턴스> --save 로 둔 토큰 파일을 요청 때마다 읽는다
curl -s --noproxy '*' -H "Authorization: Bearer $(cat ~/.config/limn/<인스턴스>.token)" http://127.0.0.1:<port>/pins.md
```

### 토큰

토큰은 사용자가 만들어 에이전트에게 건네는 비밀 값이다. 에이전트는 이것을 환경 변수(예: `LIMN_TOKEN`)에 두고 모든 요청에 붙인다.

- **발급**: `limn token create <인스턴스>` 다. 인스턴스 관리자 없이 `limn serve` 만 쓰면 `limn token create --state-dir <디렉토리>` 다. `--name` 으로 이름을 줄 수 있고, 없으면 `agent`, `agent-2` … 순으로 붙는다. 평문 토큰(`limn_…`)은 이때 한 번만 보여 준다.
- **저장**: 서버는 SHA-256 해시만 `<state_dir>/tokens.json`(권한 `0600`)에 둔다. 평문은 어디에도 남지 않는다.
- **읽을 수 없는 저장 파일**: JSON을 읽을 수 없거나 최상위 값이 객체가 아니거나 `tokens`가 목록이 아니면 서버는 토큰을 하나도 받지 않는다. Bearer 요청은 `401 bad_token`으로 거절하고 다른 신원으로 물러서지 않는다. CLI의 발급·폐기는 이 파일을 엄격하게 읽어 오류로 끝내며, 원본을 다시 쓰지 않는다.
- **폐기**: `limn token revoke <인스턴스> <id 또는 이름>` 이다. 서버는 `tokens.json` 이 바뀌면 다시 읽는다. 그래서 폐기는 재시작 없이 다음 요청부터 적용된다.
- **어디서나 같다**: 토큰은 루프백 밖에서 와도, 프록시 뒤에서 와도 같은 에이전트다.
- **물러서지 않는다**: 모르는 토큰, 폐기된 토큰, 빈 Bearer 헤더, Bearer 헤더가 두 번 온 요청은 `401` 이다. `Bearer` 와 토큰 사이에 빈칸이 아닌 것(탭, 붙여 넣다 섞인 줄바꿈 없는 공백·전각 공백·폭 없는 공백, 쌍점)이 끼어도 Bearer 헤더다. 큰따옴표로 시작하는 값처럼 방식 이름이 없는 `Authorization` 도, `Bearer` 를 빠뜨리거나 토큰에 붙여 쓰거나 다른 낱말 뒤에 두거나 통째로 작은따옴표에 넣어 Limn 토큰(`limn_…`)을 다르게 실은 `Authorization` 도 `401` 이다. 다른 신원으로 물러서지 않는다. 물러서면 폐기한 토큰을 든 에이전트가 사람이나 로컬 에이전트로 조용히 통과한다.
- **다른 방식은 무시한다**: `Basic` 처럼 `Bearer` 가 아닌 `Authorization` 방식은 Limn의 것이 아니므로, 그 값에 Limn 토큰이 그대로 들어 있지 않으면 없는 것으로 본다.
- **서버 머신의 에이전트는 토큰 파일**(0.3.3+): 소유자가 `limn token create <인스턴스> --save` 로 `~/.config/limn/<인스턴스>.token`(권한 `0600`, 저장소 밖)에 토큰을 둔다. 에이전트는 요청마다 `-H "Authorization: Bearer $(cat ~/.config/limn/<인스턴스>.token)"` 로 그 파일을 읽어 보낸다. 파일 내용을 화면에 찍거나 저장소에 옮기지 않는다. `$(cat …)` 로 펼친 값은 그 `curl` 이 도는 동안 명령줄(`ps`)에 보이므로, 여러 계정이 쓰는 머신에서는 `printf 'Authorization: Bearer %s\n' "$(cat <파일>)" | curl -H @- …` 처럼 표준 입력으로 넘긴다(`printf` 는 셸 내장이다). 원격 에이전트는 지금처럼 건네받은 토큰(`$LIMN_TOKEN`)을 쓴다. 파일 규칙과 CLI는 [instances.md](instances.md) §서버 머신의 에이전트: 토큰 파일에 있다.

### 입장 — `--allow` 와 `--members-only`

신원이 정해지면 들어올 수 있는지 본다. 이 검사는 헤더로 신원이 정해진 사람에게만 한다.

| 설정 | 들어오는 사람 |
| --- | --- |
| **관리 모드**(`access.json` 의 `managed` 가 참) | `people.json` 에 줄이 있는 로그인**만**. `--allow`·`--members-only` 는 무시된다. 명단이 비거나 파일이 없으면 아무도 아니다. `people.json` 을 쓸 수 없으면 전원 `403 people_unreadable` |
| `--members-only` | `people.json` 에 있거나 `--allow` 에 있는 로그인. `people.json` 을 쓸 수 없는 동안은 `--allow` 에 있는 로그인만(§역할) |
| `--allow` 만 | `--allow` 에 있는 로그인 |
| 둘 다 없음 | 신원 방식이 확인한 모든 사람. 첫 실제 변경 POST 뒤 `role` 필드 없이 `people.json` 에 기록된다 |

거부된 로그인은 `403` 이고 `people.json` 에 기록되지 않는다. 토큰과 `local` 방식의 소유자는 늘 들어온다. `*.ts.net` Host로 헤더 없이 온 요청(태그 장치 등)은 허용 목록이 없어도 `403` 이다. `--tailnet-agent` 로 이런 요청을 에이전트로 받게 해도 허용 목록이 있으면 `403` 이고, 관리 모드이거나 `access.json` 을 쓸 수 없을 때도 같다(목록이 있는지 알 수 없으면 있는 것으로 본다). `limn member add`·`remove` 로 바꾼 명단은 재시작 없이 다음 요청부터 적용된다.

**관리 모드와 `access.json`.** 상태 폴더의 `<state_dir>/access.json` 은 `{"version":1,"managed":<불린>,"managed_at":"<YYYY-MM-DD HH:MM:SS>","managed_by":"<로그인>"}` 모양이고, 권한 `0600` 으로 원자적으로 교체된다. 입장 판정이 읽는 것은 `managed` 뿐이고 `managed_at`·`managed_by` 는 마지막으로 전환을 누른 시각과 그 소유자로 화면이 보여 줄 내력이다. 요청마다 다시 읽으므로 전환과 멤버 변경이 재시작 없이 반영된다.

- **파일이 없으면** 관리하지 않는 것이고, 판정은 위 표의 나머지 세 줄 그대로다. 판올리기만으로는 생기지 않는다. 전환은 소유자가 `POST /api/access/managed` 로 켠다(§접근 관리 (소유자 전용)). 아예 `stat` 할 수 없는 경로 — 가장 흔하게는 끊어진 심볼릭 링크 — 도 "없음"으로 읽는다. 구멍이 아니라 일부러다. 그 파일을 만들 수 있는 사람은 지울 수도 있으니, 가리키는 곳이 사라진 링크를 "못 쓰는 파일"로 읽어 잠그면 막는 사람 없이 소유자만 잠긴다. 못 쓰는 파일은 **있는** 파일이 아래 조건을 어길 때다.
- **관리 모드에서 빈 명단은 "전원 허용"이 아니라 "아무도"다.** 명단 밖 로그인은 `403 not_member` 이고 그 안내 화면은 `--members-only` 의 것과 같다. 모르는 사람이 들어오지 못하므로 첫 변경 때의 자동 기록(`editor`)도 일어나지 않는다 — 관리 모드의 멤버는 소유자가 명시해서만 생긴다.
- **있는데 쓸 수 없으면 닫힌다(fail closed).** 읽을 수 없거나(권한), UTF-8 JSON이 아니거나, 객체가 아니거나, `version` 이 1이 아니거나, `managed` 가 불린이 아니면, 헤더로 신원이 정해진 사람은 전원 `403 access_unreadable` 이고 stderr에 경고가 한 번 간다. "관리하지 않음"으로 보면 그 순간 `--allow` 판정으로 조용히 내려앉아 명단 밖 사람이 들어오기 때문이다. 토큰과 `local` 방식의 소유자는 이 파일을 읽지 않아 영향이 없고, 그 길로 소유자가 파일을 고치거나 지울 수 있다. 고치면 재시작 없이 다음 요청부터 적용된다.
- **되돌리기.** 이 파일을 모르는 이전 버전으로 내려가면 그 서버는 파일을 읽지 않고 `--allow`·`--members-only` 로 돌아간다. **닫히는 쪽인 것은 `--allow` 가 있을 때뿐이다.** `--allow` 가 있으면 다시 그 목록으로 가리므로 전환 뒤에 더한 사람은 못 들어온다. `--members-only` 면 `people.json` 이 다시 입장을 정하므로 전환 뒤에 더한 사람도 그 줄로 계속 들어온다. 둘 다 없으면 신원 방식이 확인한 모든 사람에게 **다시 열린다** — 닫히는 것의 반대다. 어느 쪽이든 상태 파일을 고쳐 쓰지 않으므로 그 밖에 남는 것은 없다.

출처: [ADR-0055](../adr/0055-access-managed-from-the-viewer.md) D1·D4·D5. 운영 절차는 [operations.md](operations.md) §상태 파일 배치다.

### 역할

사람마다 `people.json` 의 선택 필드 `role` 이 바꿀 수 있는 범위를 정한다. 서버는 모든 POST에서 처리 직전에 한 번 역할을 검사한다(`check_role`).

| 역할 | 누가 이 역할인가 | 허용되는 POST |
| --- | --- | --- |
| `viewer` | `role` 이 `viewer` 인 사람, `role` 값을 알 수 없는 사람, 그리고 `people.json` 을 쓸 수 없는 동안 헤더로 들어온 모든 사람 | `/api/pick`, `/api/revision-build`, `/api/update/check` 만. 그 밖은 `/api/hold` 를 포함해 모두 `403` |
| `agent` | 모든 토큰, 헤더 없는 루프백 에이전트, `role` 이 `agent` 인 사람 | 업데이트, 소유자 전용 작업, `/api/pins/{id}/confirm`은 `403` 이다. 판정 핀(`verdict` 를 단 `POST /api/pin`)도 만들지 못하고, 판정 핀을 지우거나(`/drop`) 되살리지(`/restore`) 못한다(`403 verdict_human`). 본문에 `review` 없이 닫으면 검토 대기로 가고, 답글은 규칙으로 핀을 다시 열지 않는다(§스레드 (답글)) |
| `editor` | `role` 이 없거나 `editor` 인 사람 | 소유자 전용 작업을 제외한 전부 |
| `owner` | `role` 이 `owner` 인 사람, `local` 방식의 루프백 소유자 | 즉시 설치는 계정 운영자가 별도로 지정해야 한다. 나머지는 전부 허용한다 |

- `GET` 은 `GET /api/access`(`OWNER_READS`)와 지정 소유자의 `GET /api/update/status`를 뺀 모든 경로가 들어온 모든 역할에 열려 있다. `viewer` 도 핀 목록, `pins.md`, PDF를 읽는다. `GET /api/access` 는 `owner` 역할만 읽고 다른 역할과 토큰·루프백 에이전트는 `403 owner_only` 다.
- 알 수 없는 `role` 값을 `viewer` 로 보는 것은 일부러다. 오타 난 역할이 전권이 되지 않고 가장 좁은 권한으로 닫힌다.
- **`people.json` 을 쓸 수 없으면 닫힌다(fail closed).** 파일은 있는데 읽을 수 없거나(권한, 대상이 없는 심볼릭 링크), UTF-8 JSON이 아니거나(잘림, 빈 파일, 깨진 JSON), `{"people": [...]}` 모양이 아니면, 그동안 헤더로 들어온 사람은 명단에 있든 없든 모두 `viewer` 이고 `--members-only` 는 `people.json` 으로는 아무도 들이지 않는다. 서버는 그 파일을 다시 쓰지 않고(§사람 목록) stderr에 경고를 한 번 남긴다. 파일이 없을 때(아무도 적히지 않은 새 인스턴스)는 모두 `editor` 다. 전에 읽은 역할을 계속 쓰지 않는 것은 답이 프로세스의 이력에 따라 달라지기 때문이다(재시작하면 바뀐다). 같은 원리로 `tokens.json` 을 못 읽으면 토큰을 하나도 받지 않는다. 토큰과 `local` 방식의 소유자는 이 파일을 읽지 않으므로 그대로다. 파일을 고치면(내용이든 권한이든) 재시작 없이 다음 요청부터 원래 역할이 돌아온다.
- 역할은 `limn member role` 로 바꾸고, 관리 모드인 인스턴스에서는 소유자가 HTTP로도 바꾼다(§접근 관리 (소유자 전용)). 재시작 없이 다음 요청부터 적용된다. 서버가 사람 항목을 다시 쓸 때도 `role` 은 그대로 둔다.
- 번역 짝의 연결 스위치(`POST /api/pair-link`)는 `agent`·`editor`·`owner` 가 바꾸고, `viewer` 는 다른 변경 POST처럼 `403` 이다. 사용자가 에이전트에게 "연결 꺼 줘"라고 시킬 수 있어야 해서 `agent` 도 넣는다. 허용 목록에는 문서에 묶인 작업 `pair-link`(`DOCUMENT_OPERATIONS`)로 올라 있다(§번역 짝 문서).
- 판정 핀은 `editor`·`owner` 인 사람만 만든다(§판정 핀 (`verdict`)). 역할만이 아니라 사람인지도 본다. 그래서 `role` 이 `agent` 인 사람과 토큰·헤더 없는 루프백 에이전트는 `403 verdict_human` 이고, `local` 방식의 루프백 소유자는 사람이라 만든다. 판단은 `Principal.authors_verdicts` 다.
- 계정 업데이트 외에 소유자만 부를 수 있는 변경 HTTP 경로는 여섯이다. `POST /api/clear`(0.2.1+, `OWNER_POSTS`)는 모든 핀을 한꺼번에 지우는 유일한 경로라서 확인 본문도 요구한다. `POST /api/pins/{id}/purge`(0.2.2+, `OWNER_POST_RE`)는 휴지통의 핀 하나를 영구 삭제한다(§엔드포인트). 멤버 변경은 관리 모드인 인스턴스에서 소유자가 HTTP로도 할 수 있다(`POST /api/access/managed`, `/api/members/add`·`role`·`remove`, 읽기는 `GET /api/access` — §접근 관리 (소유자 전용)). 그 넷은 `MEMBER_OPERATIONS` 로 등재돼 있고 등재가 곧 허용이다. 화면이 줄 수 있는 역할은 `viewer`·`editor` 뿐이고 마지막 `owner` 는 어느 문으로도 빠지지 않는다. 토큰과 그 밖의 설정은 그대로 CLI와 파일 수준이다(`limn token`). 출처: [ADR-0055](../adr/0055-access-managed-from-the-viewer.md) D6–D9([ADR-0002](../adr/0002-access-control.md) 의 "소유자 전용 작업은 당분간 CLI 수준" 을 멤버 관리에 대해서만 부분 대체한다).

`/api/meta` 와 `/api/people` 의 `me`, 그리고 `/api/people` 의 각 항목에 `role` 필드가 덧붙는다. `people.json` 에 없는 사람(예: 옛 핀의 작성자)은 `editor` 로 나온다. `people.json` 을 쓸 수 없는 동안은 모두 `viewer` 로 나온다.

등록된 읽기 경로와 변경 작업은 `security/access.py`의 명시적 허용 목록을 거친다. 새 경로를 디스패처에 등록하는 것만으로 권한이 생기지 않는다. 알려지지 않은 경로는 실행하지 않고 `404 not_found`로 답한다(POST의 기존 역할 거부가 먼저 적용될 수 있다). 변경 서비스는 요청에서 발급된 작업·대상·인스턴스 범위가 맞지 않으면 `403 invalid_authority`로 거부한다. 정상 HTTP 클라이언트가 권한 핸들을 보내는 필드는 없으며 서버가 신원·입장·역할 검사 뒤 내부에서 만든다.

### 검사 순서

한 요청이 거치는 검사는 다음 순서다. 앞에서 걸리면 뒤는 보지 않는다.

1. 본문 경계: `Transfer-Encoding`, Content-Length, 잘린 본문(`400`·`413`) — §요청 형식과 경계
2. 단일값 보안 헤더 중복(`400`·`401`), Host·Origin(`403`)
3. 신원(`401`)
4. 입장(`403`)
5. 역할, POST만(`403`)
6. 본문 형식과 쿼리: `Content-Type`, JSON 객체, 중복·인코딩 검사(`415`·`400`)
7. 선택 대상에 묶인 변경 권한 발급·검사, 사람 기록과 기능 실행

역할 검사가 본문 형식보다 앞이다. 그래서 `viewer` 가 틀린 본문으로 핀을 만들려 해도 `400` 이 아니라 `403` 을 받는다.

5번은 POST의 역할 검사이고, **GET도 역할로 거절될 수 있다.** 등록된 읽기 경로 가운데 `OWNER_READS` 에 든 경로(`GET /api/access`)는 `owner` 역할만 읽고 다른 역할·토큰·루프백 에이전트는 `403 owner_only` 다. 들어온 사람이면 등록된 읽기 경로를 모두 읽는다는 규칙에 생긴 첫 예외이고, 다른 하나는 지정 소유자만 읽는 `GET /api/update/status`(§정식 버전 확인과 설치)다. 그 판단도 다른 역할 비교와 같은 자리(`security/access.py` 의 `check_read`)에 있고 그 경로의 응답이 만들어지기 전에 끝난다. 출처: [ADR-0055](../adr/0055-access-managed-from-the-viewer.md) D6.

### 헤더 없는 루프백 에이전트

`tailscale` 방식은 헤더 없이 루프백으로 온 요청을 기본으로 에이전트로 본다. 이 동작은 **폐지 예정**이다. 서버는 기동 로그와 처음 그런 요청이 왔을 때 경고를 한 번 남긴다.

- `--no-agent-loopback`(인스턴스 설정 `AGENT_LOOPBACK=0`)을 주면 이런 요청은 `401` 이다. 에이전트가 토큰을 쓰기 시작하면 끈다. 이 `401` 메시지는 서버 머신 에이전트의 토큰 파일을 알려 준다(0.3.3+, §신원을 정하는 순서). 끄는 순서는 [instances.md](instances.md) §서버 머신의 에이전트: 토큰 파일이다.
- `local`, `trusted-proxy` 방식이나 루프백이 아닌 `--bind` 에서는 늘 꺼져 있다. 거기서 `--agent-loopback` 을 요구하면 서버가 기동을 거부한다.
- 같은 머신의 로컬 프로세스는 헤더를 빼서 에이전트를, 헤더를 붙여 사람을 흉내 낼 수 있다. 여러 사람이 쓰는 머신이면 에이전트에게 토큰을 주고, 이 동작을 끄고, `--members-only` 나 역할로 좁힌다.
- **이 기기를 부른 요청에만 해당한다.** `tailscale serve` 도 루프백에서 붙으므로 TCP 피어만으로는 구별되지 않는다. `Host` 만으로도 구별되지 않는다. `tailscale serve` 는 TLS 이름으로 경로를 고르고 클라이언트가 보낸 `Host` 를 그대로 넘기므로, 태그 장치가 `Host: localhost` 를 보낼 수 있다. 대신 `tailscale serve` 는 `X-Forwarded-For`·`X-Forwarded-Host`·`X-Forwarded-Proto` 를 늘 스스로 채운다(클라이언트가 보낸 값은 덮어쓴다). 그래서 이런 전달 헤더(`X-Forwarded-Port`·`X-Real-IP`·`Forwarded`·`Via` 포함)가 하나라도 있거나 `Host` 가 루프백 이름이 아니면(`*.ts.net`, `--public-host`) 프록시를 거친 요청으로 보고, 신원 헤더가 없으면 에이전트로 받지 않는다(`came_through_proxy`). 로컬 에이전트의 curl 은 둘 다 보내지 않는다. `--auth local` 에서도 프록시를 거친 요청은 소유자가 아니라 `403` 이다. 헤더를 더하지 않는 원시 TCP 전달(`tailscale serve --tcp`, `ssh -L`/`-R`, 단순 포트 포워딩)은 로컬 요청과 구별되지 않는다. 그런 설정에서는 토큰을 쓰고 `AGENT_LOOPBACK=0` 을 둔다. 프록시를 거친 헤더 없는 요청은 `403` 이고 메시지가 토큰을 쓰라고 알려 준다. 에이전트로 받으면 태그 장치나 공용 CI 노드가 핀을 닫을 수 있기 때문이다.
- `--tailnet-agent`(인스턴스 설정 `TAILNET_AGENT=1`)는 이런 요청을 일부러 에이전트로 받는다. 헤더 없는 루프백 에이전트가 켜져 있어야 하고(`--no-agent-loopback`, `local`, `trusted-proxy`, 루프백이 아닌 `--bind` 와 함께 주면 기동을 거부한다), 기동 로그에 폐지 예정 경고가 남는다. 허용 목록(`--allow`, `--members-only`)은 여전히 이런 요청을 막는다.

### pins.md 요청자 줄

`pins.md` 머리말의 `갱신:` 줄 바로 다음 줄은 요청자 줄이다. 줄은 늘 한 번 나온다. 문서가 여럿이어도 같은 자리다. `GET /pins.md` 에서는 그 요청이 누구로 기록되는지 적는다. 토큰 없이 테일넷 주소로 오는 요청은 그 기기에 로그인한 테일넷 계정의 사람으로 기록되고, Limn은 기기 앞의 사람을 구별할 수 없다. 공용 기기에서 다른 사람의 에이전트가 그 이름으로 쓰지 않도록, 쓰기 전에 읽는 첫 응답에서 신원을 알리려는 것이다.

```text
요청자: <이름>(`<로그인>`) · 역할 <역할> · 신원 출처 <출처 이름표><꼬리>
```

- `<이름>` 은 요청자의 표시 이름이고, 없으면 로그인이다. `<로그인>` 은 핀에 기록되는 값이다(토큰이면 `agent:<토큰 이름>`). 이름은 겹칠 수 있어서 함께 적는다. 둘 다 한 줄로 만들어(줄바꿈은 공백) 넣고, 로그인은 코드 스팬으로 감싼다. 이름의 역슬래시·백틱·대괄호는 역슬래시로 이스케이프한다. 표시 이름이 로그인의 코드 스팬을 열거나 닫지 못하고, `[이름](…)` 링크로 로그인을 삼키지 못하게 하려는 것이다.
- `<역할>` 은 §역할의 `owner`·`editor`·`viewer`·`agent` 그대로다. `people.json` 을 쓸 수 없는 동안 헤더로 온 사람은 `viewer` 다.

| `identify()` 의 경로 | 신원 방식 | 출처 이름표 | 사람 신원 |
| --- | --- | --- | --- |
| 헤더 | `tailscale` | `테일넷 헤더(이 기기에 로그인한 테일넷 계정)` | 예 |
| 헤더 | `trusted-proxy` | `프록시 헤더(인증 프록시가 보낸 사용자)` | 예 |
| 루프백 소유자 | `local` | `로컬 소유자(--auth local 의 루프백 요청)` | 예 |
| 토큰 | 모두 | `토큰` | 아니요 |
| 헤더 없는 루프백 에이전트 | `tailscale` | `헤더 없는 루프백(폐지 예정)` | 아니요 |

`--tailnet-agent` 로 받은 헤더 없는 테일넷 요청도 서버가 헤더 없는 루프백 에이전트로 받으므로 마지막 행이다. `people.json` 역할이 `agent` 인 사람도 그 사람의 로그인으로 기록되므로 사람 신원이다.

꼬리는 둘이다.

```text
사람 신원:  — 이 요청으로 쓰면 이 사람으로 기록된다 · 내가 일하는 사용자가 아니면 쓰지 말고 사용자에게 토큰을 요청한다(`limn token create <인스턴스>`)
에이전트:   — 이 요청으로 쓰면 에이전트로 기록된다
```

디스크의 `<state_dir>/pins.md` 에는 요청자가 없다. 같은 자리에 다음 고정 줄이 온다. `<port>` 는 디스크 사본의 루프백 base 포트다.

```text
요청자: 없음(디스크 사본) — 쓰는 요청의 신원은 요청마다 정해진다 · 확인하려면 쓸 때와 같은 인증으로 `curl -s http://127.0.0.1:<port>/pins.md` 를 읽어 이 줄을 본다
```

- **요청자 값은 그 요청의 응답에만 나간다.** 디스크 사본은 그 기기의 모든 에이전트가 읽는 공용 파일이라, 디스크를 쓰는 렌더 경로는 요청자를 받지 않는다. 마지막으로 쓴 사람이 누구든 디스크 사본의 바이트는 같다. `GET /pins.md` 응답은 다른 응답처럼 `Cache-Control: no-store` 이고 서버는 렌더 결과를 요청 사이에 기억하지 않는다. `pins.md` 에 캐시나 ETag를 붙인다면 요청자별로 갈라야 한다.
- 이 줄은 안내다. 신원 판정·입장·역할 검사를 바꾸지 않고, 권한을 만들지 않는다.

토큰 없이 사람 신원으로 쓰는 일은 그 사람이 내가 일하는 사용자일 때만이다. 닫기 안내 문단(§닫기 안내 줄)과 답글 안내 줄(`REPLY_GUIDANCE`, §답글이 핀을 다시 여는 규칙 (0.2.2))이 이 줄을 가리켜 그렇게 말하고, SKILL도 같은 말을 한다. 출처: [ADR-0056](../adr/0056-pins-md-requester-line.md) D1–D3.

### pins.md 안내 줄

`<state_dir>/pins.md` 의 안내 문단 바로 뒤에 다음 두 줄이 늘 붙는다(§pins.md 형식). 앞 줄은 claim 안내이고, `<base>` 는 close 예시와 같은 base URL이다. 뒷줄은 인증 안내다. 에이전트가 표를 읽는 순간 핀을 잡는 법과 인증 방법을 알게 하려는 것이다. 그 뒤에 답글 안내 한 줄(`REPLY_GUIDANCE`)이 이어진다(§답글이 핀을 다시 여는 규칙 (0.2.2)).

```text
처리를 시작하는 핀은 먼저 잡는다 — `curl -X POST -H 'Content-Type: application/json' -d '{"eta_min":15}' <base>/api/pins/N/claim`(eta_min = 예상 분, 번호 칸에 '처리 중(이름, 약 N분)' 으로 보인다) · 고치기 직전에 그 핀 하나만 잡는다 · 409 면 다른 쪽이 잡은 핀이니 건너뛴다 · 포기하면 `<base>/api/pins/N/unclaim`
에이전트 인증: 모든 요청에 `Authorization: Bearer <토큰>` 헤더를 붙인다(`curl -H "Authorization: Bearer $LIMN_TOKEN" …`, 토큰은 사용자가 `limn token create <인스턴스>` 로 발급해 준다) · 헤더 없는 로컬 요청을 에이전트로 받는 방식은 폐지 예정이다 · 테일넷 주소(원격)로 오는 신원 헤더 없는 요청(태그 장치 등)은 403 이다 — 원격 에이전트는 반드시 토큰을 붙인다
```

인증 안내 줄 끝에는 구절 하나가 더 붙을 수 있다(0.3.3+). 서버가 이 인스턴스의 토큰 파일을 알고(`--agent-token-file`, `limn run` 이 `LIMN_AGENT_TOKEN_FILE` 로 넘긴다) 그 파일이 있을 때만이다. 서버는 파일이 있는지만 보고 읽지 않는다. 구절은 기존 줄 뒤에 ` · ` 로 이어 붙으므로 줄의 앞부분은 위와 같다. 토큰은 담지 않는다. 원격 base로 렌더하는 `GET /pins.md` 에는 붙지 않는다. 원격 에이전트는 그 파일에 닿지 못하기 때문이다(§원격 에이전트 진입점).

```text
… — 원격 에이전트는 반드시 토큰을 붙인다 · 이 기기의 에이전트는 토큰 파일을 붙인다: `curl -H "Authorization: Bearer $(cat ~/.config/limn/<인스턴스>.token)" …`(파일 내용은 출력하지도 저장소에 옮기지도 않는다)
```

경로는 홈 폴더 아래의 평범한 경로면 `~/…` 로, 아니면 셸 따옴표를 친 절대 경로로 쓴다(`shell_path`).

실행 정본은 [`src/limn/security/access.py`](../../src/limn/security/access.py) 의 `identify`, `identity_source`, `came_through_proxy`, `admit`, `check_read`, `check_role`, `OWNER_POSTS`, `OWNER_READS`, `MEMBER_OPERATIONS`, `bearer_of`, `token_lookup`, 닫힌 보안 값과 그 파서를 담은 [`src/limn/security/values.py`](../../src/limn/security/values.py), 접근 플래그 파일을 읽고 쓰는 [`src/limn/security/access_store.py`](../../src/limn/security/access_store.py), 멤버 변경과 전환의 연산 [`src/limn/security/access_service.py`](../../src/limn/security/access_service.py), 그 경로들의 요청·응답을 짓는 [`src/limn/security/http.py`](../../src/limn/security/http.py) 와 [`src/limn/security/routes.py`](../../src/limn/security/routes.py), 테일넷 후보 목록의 전송 [`src/limn/platform/tailnet.py`](../../src/limn/platform/tailnet.py), `pins.md` 의 안내 줄을 만드는 [`src/limn/pins/listing/render.py`](../../src/limn/pins/listing/render.py) 의 `claim_guidance`, `TOKEN_GUIDANCE`, `token_guidance_line`, 요청자 줄을 만드는 `Requester`, `requester_of`, `requester_line`, `REQUESTER_SOURCES`(신원 출처의 닫힌 값 `IdentitySource`·`PERSON_SOURCES` 는 `values.py`, 요청의 신원을 그 줄에 넘기는 곳은 [`src/limn/pins/listing/markdown.py`](../../src/limn/pins/listing/markdown.py) 의 `PinMarkdown.current_text`), 토큰 파일 문구를 만드는 [`src/limn/security/guidance.py`](../../src/limn/security/guidance.py) 의 `UNAUTHENTICATED`, `shell_path`, `token_file_curl`, `loopback_refused_text` 다. 실행 설정과 `tokens.json`·`people.json` 캐시는 `server.py`의 `access_settings`·`access_lookups`가 `security/access.py`에 넘긴다. 토큰 파일이 있는지와 홈 폴더는 `security/access.py`의 `file_present`·`home_or_none`으로 읽어 값으로 넘긴다.

## 문서 매개변수 (`doc=`)

한 인스턴스는 여러 문서를 함께 띄울 수 있다(`--doc`, [operations.md](operations.md) §여러 문서 (`--doc`)). 이때 문서가 걸리는 경로는 `doc=<키>` 로 대상 문서를 고른다.

| 방식 | 경로 |
| --- | --- |
| `GET` 쿼리 | `/api/meta`, `/api/build`, `/pdf`, `/pages/<쪽>`, `/pages/<빌드>/<쪽>`, `/api/snippet`, `/api/overlaps`, `/api/pins`(그 문서의 핀만 거른다), `/api/revisions`, `/api/revision-diff`, `/api/revision-source`, `/api/revision-asset`, `/api/source`, `/api/asset`, `/api/outline-labels`, `/api/revision-build`, `/api/revision-pdf`, `/api/pair`, `/api/pair-place` |
| `POST` 쿼리 또는 JSON 본문 | `/api/pick`, `/api/pin`, `/api/rebuild`, `/api/revision-build`, `/api/hold`, `/api/pair-link` |

규칙은 다음과 같다.

- `doc` 이 없으면 첫 문서다.
- POST는 쿼리와 JSON 본문의 `doc` 을 둘 다 받는다. 둘이 다르면 `400` 이다.
- `POST /api/pin` 에 `doc` 없이 `file` 만 오면 문서를 짐작한다. 에이전트의 `curl` 이 이런 요청을 보낸다. 브라우저가 그리는 문서(Markdown·텍스트 문서)는 자기 메인 파일을 먼저 갖는다. 그 밖의 파일이면 서버는 줄 핀을 받는 나머지 문서(LaTeX 문서와 그림 문서) 가운데 그 파일을 가장 깊게 감싸는 문서 폴더의 문서를 고른다. 깊이가 같으면 `.tex`·`.bib`·`.sty`·`.cls`·`.bst`(대소문자 무관)는 원고에서 빌드하는 문서로, 그 밖의 파일은 그림 문서로 간다. 깊이가 같으면, 그 파일을 화면 빌드가 읽은 문서가 먼저다(메인 `.tex` 포함). 둘 다 읽거나 아무도 안 읽으면 문서 목록에서 앞선 문서다. 이 마지막 규칙은 한 폴더를 함께 쓰는 LaTeX 문서들 사이에서 쓰인다. 어느 문서의 메인 `.tex` 는 빌드가 없어도 그 문서의 것이고, 그 밖의 파일은 화면 빌드의 latexmk 기록 파일(`.fls`)에 적힌 문서의 것이다([domain.md](domain.md) §그림 문서).
- 없는 키는 `404 {error, docs:[키…]}` 다. 조용히 첫 문서로 물러서지 않는다. 물러서면 핀이 다른 문서에 붙기 때문이다.
- 핀 id로 가는 경로(`/api/pins/{id}/…`)는 `doc` 이 필요 없다. 핀의 문서는 레코드에 들어 있다. 그 경로의 `POST` 는 실어 보낸 `doc` 을 읽지 않으므로 없는 키여도 거절하지 않는다. `GET /api/pins/{id}` 는 여느 `GET` 처럼 없는 키를 `404` 로 거절한다.
- 단일 문서 인스턴스는 `doc` 을 무시해도 된다. 그 문서의 키는 `main` 이다.

## 엔드포인트

경로를 성격별로 나눴다. 표의 "§" 참조는 이 문서 안의 절이다. 모든 경로는 먼저 §인증의 신원·입장 검사를 거친다. 그 뒤 POST는 모두 역할 검사를 거치고, GET 가운데 `OWNER_READS`에 든 경로(`GET /api/access`)와 `GET /api/update/status`(지정 소유자)도 역할로 가린다 — 그 둘을 뺀 읽기는 들어온 모든 역할에 열려 있다(§역할, §검사 순서).

### 버전·상태·사람

| 메서드 | 경로 | 설명 |
| --- | --- | --- |
| `GET` | `/api/version` | `{"name":"limn","version":<문자열>}`. 이 서버 프로세스가 시작할 때 읽어 올린 코드의 버전이고, `limn serve --version` 과 같은 값이다. 프로세스가 도는 동안 체크아웃을 당기거나 설치를 올려도 답은 바뀌지 않고, 재시작한 뒤에야 바뀐다. 그래서 `limn version`(지금 디스크에 설치된 판)과 다르면 그 인스턴스는 재시작하지 않은 옛 코드로 돈다. 쓰기 없음 |
| `GET` | `/api/meta` | `pages`(쪽 목록 `{name,pt_w,pt_h}`. Markdown 문서는 쪽이 없어 빈 목록이다. 그림 문서이고 그 빌드의 지도를 읽을 수 있으면 지도가 그 쪽에 대해 말하는 `figure`·`title`·`verdict`·`figure_top`·`figure_above` 가 이 순서로 더 붙는다 — §그림 요소 지도 (`limn-figure-map/1`)의 쪽 사실), `built_at`, `head`(원고 커밋. 빌드 기록이 없는 문서, 곧 Markdown·텍스트와 아직 빌드하지 않은 문서는 `built_at` 과 `head` 가 글자 `"?"` 다), `main`(최상위 `.tex` 이름. 보기 전용 PDF는 그 PDF 파일 이름, 그림 문서는 지도 파일 이름, Markdown 문서는 그 `.md` 이름), `label`·`accent`·`repo`(이 인스턴스의 이름표·강조색·사용자 정보(`사용자@`·`사용자:비밀번호@`)를 뺀 git origin URL, [operations.md](operations.md) §여러 논문 인스턴스를 동시에 띄울 때), `n_open`·`n_review`·`n_done`(§검토 대기. `doc` 과 관계없이 이 인스턴스의 모든 문서를 센다. 문서별 열린 핀 수는 `/api/docs` 의 `n_open` 이다), `pins_md`·`state_dir`(절대경로), `me`(지금 요청자와 그 `role` — §인증), `building`(재빌드 진행 중), `sync`(`--git-pull` 의 원격 확인 상태. 옵션이 없으면 `{state:"disabled"}` 뿐이다. 라이트 포함), `stale_build`(이 PDF 를 만든 원고가 바뀌었는가. PDF가 읽은 파일의 내용으로 가른다), `src_mtime`·`build_src_mtime`·`src_age_s`·`pins_rev`([build-sync.md](build-sync.md) §자동 동기화 (가벼운 meta 폴링)), `pages_build`(지금 화면의 빌드 id, `pages.cur` 값), `build_seq`(끝난 빌드 수)·`last_build:{state,errors,finished_at,seq,head?,pull?}`(`head`·`pull` 은 빌드가 끝난 적이 있을 때)·`build:{state,phase,started_at}`([build-sync.md](build-sync.md) §비동기 재빌드), `doc`·`doc_name`·`kind`·`view_only`·`multi`(§문서 매개변수), 그 문서의 판정 낱말 `verdicts` 또는 `verdicts_error`(핀 수 뒤, 낱말 파일이 있을 때만, §판정 낱말 파일 (`limn-verdicts/1`)), `ev_seq`(§브라우저 알림 커서), `pin_idem`(늘 `true`. 이 서버의 `POST /api/pin` 이 멱등 키를 받는다는 능력 표시다. 라이트 포함, §멱등 키 (`idem`)), `hold_holder`(늘 `true`. 이 서버의 `POST /api/hold` 가 붙잡기를 `holder` 별로 센다는 능력 표시다. 라이트 포함. 이 필드가 없는 옛 서버에서 놓기는 모든 기기의 붙잡기를 놓는다). 여러 문서면 `docs`(`/api/docs` 항목에서 `n_open`·`verdicts`·`verdicts_error` 를 뺀 것. 번역 짝에 든 문서의 `pair` 는 남는다)와 `src_sig` 가 붙는다(라이트 포함). `src_sig` 는 문서마다의 `src_mtime` 을 이은 문자열이다. 그래서 뷰어는 다른 문서의 원고가 바뀌어도 목록을 다시 읽는다. `src_mtime`·`stale_build`·`src_age_s`·`src_sig` 는 원고 감시가 재 둔 값에서 나오므로, 원고를 고친 뒤 감시의 한 바퀴(평소 1초 남짓)만큼 늦게 바뀔 수 있다. 감시가 밀려도 감시가 그 문서를 다 잰 지 10초가 지난 값은 답하지 않는다. `/api/docs` 의 `src_mtime`·`stale_build` 도 같다. 재빌드 응답의 `src_mtime` 은 그 자리에서 잰 값이고, pick 응답의 `stale` 은 2초 안에 잰 값으로 판정한다([build-sync.md](build-sync.md) §원고 변화 감지). 전체 meta도 사람을 기록하지 않는다(§@태그·사람·이벤트) |
| `GET` | `/api/meta?light=1` | 위와 같되 `n_open`·`n_review`·`n_done` 과 `verdicts`·`verdicts_error` 가 없고 핀 레코드 전체 조회도 생략한다. 모든 GET과 마찬가지로 쓰지 않으며 폴링 비용을 줄이는 경로다. [build-sync.md](build-sync.md) §자동 동기화 (가벼운 meta 폴링) |
| `GET` | `/api/meta?nopages=1` | 라이트와도, 전체와도 함께 쓴다. `pages` 만 빼고 답한다. 쪽 목록은 `pages_build` 가 바뀔 때까지 그대로이고 긴 문서에서는 답의 대부분이라, 이미 받은 쪽이 되풀이해 물을 때 쓴다. 이 값을 모르는 옛 서버는 `pages` 를 그대로 싣는다 |
| `GET` | `/api/meta?ev=<seq>` | 라이트와 함께 쓸 수 있다. 요청자에게 온 새 이벤트를 `events` 로 싣는다 — §브라우저 알림 커서 |
| `GET` | `/api/docs` | 문서 목록 `{docs:[{key,name,kind:"tex"\|"typst"\|"hwp"\|"word"\|"pdf"\|"figure"\|"markdown"\|"text",view_only,path,main,stale_build,src_mtime,building,build:{state,phase},build_seq,last_state,pages_build,n_pages,pair?,n_open,verdicts?,verdicts_error?}], default, multi, other_open}`. 핀은 읽기만 한다(sync 쓰기 없음). `other_open` 은 지금 설정에 없는 문서 키의 열린 핀 수다. `view_only` 는 그 문서의 핀이 쪽·영역뿐인가, 곧 줄 핀을 받지 못하는가를 나타내는 문서의 능력이다. 보기 전용 PDF에서만 `true` 이고, 그림 문서(§그림 요소 지도 (`limn-figure-map/1`))는 줄 핀을 받으므로 `false` 다. 그림 문서의 pick 이 줄을 주지 못해 돌려주는 영역 답의 `view_only: true` 는 그 답이 영역뿐이고 코드 줄이 없다는 뜻이며, 문서의 능력이 아니다(§그림 문서의 pick·핀). `path` 는 `--manuscript` 기준 메인 파일 경로이고 `main` 은 그 파일 이름이다. 그림 문서에서는 둘 다 지도 파일(`.limnmap.json`)을 가리킨다. `path` 는 서버가 기동할 때 링크를 풀어 정한 값이다. `pins.md` 머리말의 문서 경로와 보기 전용 PDF의 pick 응답 `pdf` 도 같은 값을 쓴다. 기동 뒤 그 파일이나 위 폴더를 다른 곳을 가리키는 링크로 바꿔도 재시작할 때까지 바뀌지 않는다. 항목 끝의 `verdicts`(`{page, choices:[{key,label,confirm}]}`)나 `verdicts_error`(`unreadable`·`too_large`·`invalid`)는 그 문서 옆에 판정 낱말 파일이 있을 때만 붙는다(§판정 낱말 파일 (`limn-verdicts/1`)). 번역 짝에 든 문서의 항목에만 `n_open` 앞에 `pair` 가 붙는다(§문서 항목의 `pair`). 짝을 선언하지 않은 인스턴스의 항목은 그대로다 |
| `GET` | `/api/people` | @태그 후보 `{people:[{login,name,pic?,last_seen?,role}], me}` — §@태그·사람·이벤트. `role` 과 `me.role` 은 §인증. 쓰기 없음 |

**관리용 `X-Limn-Readiness` 헤더.** 관리 서버에 직접 연결한 로컬 업데이트 관리자의 `GET /api/version`에만 허용한다. 양 끝과 Host가 IPv4 루프백이고 쿼리·전달 헤더·다른 인증 자료가 없어야 한다. 인스턴스·PID·포트·메서드·경로에 묶인 일회성 증명을 10초 동안 검사한다. 세션이나 문서 권한은 생기지 않는다. 일반 요청의 인증과 버전 응답은 그대로다.

### 정식 버전 확인과 설치

세 경로에 문서 선택자나 쿼리를 보내지 않는다. 토큰, 에이전트, 준비 검사 신원은 사용할 수 없다. POST는 기존 출처와 JSON 검사를 거친다. 잘못된 본문은 `400 bad_update`다.

| 요청 | 권한과 응답 |
| --- | --- |
| `POST /api/update/check` · `{}` | 사람만 호출한다. 공식 GitHub 최신 릴리스를 조회해 `current`, `latest`, `status`를 반환한다. 버전 상태는 `current`, `available`, `disabled`, `busy`다. 조회 실패는 `unavailable`, 빈도 제한은 `limited`로 표시하고 버전은 생략한다. 지정한 소유자에게만 설치 후보의 일회용 `ticket`과 재시작할 서버 수 `count`를 준다. |
| `POST /api/update/apply` · `{"ticket":"…"}` | 지정한 현재 소유자가 승인한다. 3분 동안 유효한 표는 해당 서버와 로그인, 현재 버전, 공식 릴리스와 태그 커밋, 실행 중인 서버 집합과 PID에 묶인다. 접수하면 `status: queued`, `version`, `ticket`을 반환한다. 만료·재사용은 `expired`, 보류는 `busy`, 실행 실패는 `failed`다. |
| `GET /api/update/status` | 지정 소유자만 계정의 마지막 설치 결과를 읽는다. 다른 사람과 지정받지 않은 소유자의 요청은 `403 owner_only` 다. 기록이 없으면 `idle`, 있으면 `status`(`queued`, `preparing`, `updated`, `busy`, `rolled_back`, `failed`), `ticket`, `version`, `at`(Unix 초)를 준다. 설치를 예약하지 않는다. |

다시 확인할 수 있는 시점을 알면 `retry`에 남은 초를 담는다. 서버마다 조회 결과를 45초간 재사용하고 같은 로그인은 5초마다 확인할 수 있다. 동시에 들어온 조회는 외부 요청을 중복하지 않는다. 허가 설정은 [인스턴스 관리](instances.md) §설정에서 바로 업데이트를 따른다.

### 접근 관리 (소유자 전용)

소유자는 이 경로 다섯으로 이 인스턴스에 들어올 사람을 보고 바꾼다. 다섯 모두 `owner` 역할만 부를 수 있다. 읽기 하나는 `OWNER_READS` 에 들어 있어 다른 역할·토큰·루프백 에이전트에게 `403 owner_only` 이고(§역할), POST 넷은 작업 표 `MEMBER_OPERATIONS` 에 등재돼 있어 작업 이름을 얻고(등재가 없으면 어떤 경로든 `404 not_found` 다) `OWNER_POSTS` 에 들어 있어 역할이 모자라면 `403 owner_only` 다. **POST 넷에서 역할이 `viewer` 인 사람만은 `403 viewer_only` 다** — 모든 변경을 막는 `viewer` 검사가 소유자 검사보다 먼저 돌기 때문이다. 멤버를 바꾸는 POST **셋**(`/api/members/add`·`/role`·`/remove`)은 관리 모드를 요구하고, 관리 모드가 아닌 인스턴스에서는 `409 not_managed` 다. 그 판정은 `people.json` 트랜잭션 **안에서** 플래그를 읽어 내리므로, 앞단 검사를 지나온 뒤 동시에 일어난 전환으로 플래그를 잃은 요청도 쓰이지 않고 거절된다. **전환(`/api/access/managed`)은 그 요구를 받지 않는다** — 관리 모드를 켜는 동작이 그 상태를 요구하면 아무도 켤 수 없기 때문이다. 이 다섯 가운데 관리 모드가 아닌 인스턴스에서 받는 쓰기는 전환 하나다(소유자 전용 쓰기 전부가 아니다 — `POST /api/clear` 와 `/api/pins/{id}/purge` 도 소유자 전용이고 관리 모드와 무관하게 돈다).

| 메서드 | 경로 | 설명 |
| --- | --- | --- |
| `GET` | `/api/access` | 이 인스턴스의 접근 상태. `{managed, managed_at?, managed_by?, unmanaged_admits_everyone, args:{allow:[…], members_only}, members:[{login,name,role,last_seen?}], transition?, off_preview?, tailnet:{users:[{login,name,pic?}], partial, reason?}}`. `managed_at`·`managed_by` 는 `access.json` 이 적어 둔 때만 붙는다. `unmanaged_admits_everyone` 은 관리를 끄면 신원 방식이 확인한 모든 사람이 들어오는가(`--allow` 도 `--members-only` 도 없음)다. `args` 는 그 실행이 받은 인자이고, 관리 모드에서는 무시되는 값이다(§입장). `transition` 은 **관리 모드가 아닐 때만** 붙고 전환 화면의 내용이다 — `{admitted_today:[로그인], settable:[멤버 행], fixed:[멤버 행 + admitted_today]}`. `settable` 은 소유자가 켜고 끌 수 있는 줄이다 — `viewer`·`editor` 줄과, **지금 들어오는데 `people.json` 에 줄이 없는 로그인**(`--allow` 만 아는 공저자) 하나씩이고 그 역할은 지금 `person_role` 이 그들에게 주는 값(`editor`)이다. 그 줄은 아직 파일에 없고 전환이 만든다. `fixed` 는 전환이 손대지 않는 `owner`·`agent` 줄이고 그 줄의 `admitted_today` 는 지금 입장이 그 로그인을 들이는가다. **`admitted_today` 의 모든 로그인은 `settable` 이나 `fixed` 에 있다** — 그래서 기본 체크 상태(지금 들어오는 사람 그대로)가 아무의 입장도 빼앗지 않는다. `off_preview` 는 **관리 모드일 때만** 붙고(홈에서는 관리를 끌 수 없으므로 붙지 않는다) 관리를 끄면 무엇이 달라지는지다 — `{admitted_now:[로그인], admitted_after:[로그인], after_everyone, newly_admitted:[로그인], no_longer_admitted:[로그인], locks_out_requester}`. `admitted_now` 는 멤버 목록이 들이는 사람, `admitted_after` 는 끈 뒤 그 실행의 `--allow`·`--members-only` 가 들이는 사람이다. `after_everyone` 이 참이면 끈 뒤는 신원 헤더가 확인한 **모두**라 목록으로 적을 수 없어 `admitted_after` 가 비는데, 그 빈 목록을 "아무도"로 읽어서는 안 된다(그때 `newly_admitted` 와 `no_longer_admitted` 도 빈다). `locks_out_requester` 는 **지금 읽는 소유자가 끈 뒤 못 들어오게 되는가**이고, 그 누름을 거절하는 규칙(`409 locks_out_owner`)과 같은 판단이라 화면이 누르기 전에 말한다. `tailnet` 은 이 서버가 보이는 테일넷 사람 가운데 아직 멤버가 아닌 사람들이다(§테일넷 후보 목록). `partial` 은 늘 `true` 이고, 목록을 얻지 못했으면 `users` 가 비고 `reason` 이 까닭을 적는다. `access.json` 이나 `people.json` 을 쓸 수 없으면 `403 access_unreadable`·`people_unreadable` 이다. 쓰기 없음 |
| `POST` | `/api/access/managed` | 전환. 본문 `{"managed": <불린>, "members": [{"login","role"}, …], "confirm": "manage access from the viewer"}`. 확인 문구가 없으면 `400 confirm_required` 다. `members` 는 **`viewer`·`editor` 줄의 목표 상태**다 — 목록에 없는 `viewer`·`editor` 줄은 빠지고, 줄이 없는 로그인은 생기고, 역할이 다른 줄은 바뀐다. `owner`·`agent` 줄은 본문이 말하지 않아도 보존되고, 본문이 그 줄을 이름으로 말하면 `400 role_not_settable` 로 거절한다(빠뜨려서 소유자가 지워지는 길을 없앤다). **켤 때는 `members` 가 필수다** — 없이 켜면 `400 bad_access_request` 다. 끌 때 생략하면 "지금 줄 그대로"이고, 화면의 끄기는 줄을 하나도 바꾸지 않으므로 `members` 를 보내지 않는다. 답은 `{ok, managed, added, removed, changed, kept, newly_admitted}` 이고 각 칸은 로그인 목록이다. `newly_admitted` 는 이 누름이 **새로 들이게 된** 로그인이라 비어 있지 않으면 입장이 넓어진 것이다. 새 `access.json` 을 디스크에 준비한 뒤 더하거나 바꾼 줄을 `people.json` 에 쓰고, `access.json` 을 제자리에 놓고, 빠질 줄을 마지막에 뺀다. 그래서 중간에 멈춰도 목록에 있던 사람이 모르는 사람으로 다뤄지지 않는다. 같은 목표 상태를 다시 보내면 아무것도 바뀌지 않는다(멱등). 거절: `400 confirm_required`·`bad_access_request`(본문 모양, `members` 없이 켜는 것을 포함)·`bad_login`·`role_not_settable`, `409 locks_out_owner`(이 누름이 만드는 상태가 요청한 소유자를 바로 거절하게 된다 — 목록에 없다고 늘 거절하는 것이 아니다. `owner`·`agent` 줄은 본문이 말하지 않아도 지켜지고, 끈 뒤의 `--allow`·`--members-only` 가 그 소유자를 들이면 그 줄이 빠져도 거절하지 않는다)·`last_owner`, `403 people_unreadable`, `500 flag_not_written`. 마지막은 더하거나 바꾼 줄은 썼고 `access.json` 은 제자리에 놓지 못한 경우다 — 그 줄은 그대로 서고, 빠질 줄은 아직 남아 있고, 접근 관리는 바뀌지 않았으니, 같은 목록으로 다시 눌러도 안전하다. 디스크가 가득 차 `access.json` 을 준비하지 못하면 두 파일 모두 그대로다. 아무것도 쓰지 못한 실패(`500 internal`)와 코드를 가르는 까닭은 이것이 무동작이 아니기 때문이다. `--members-only` 인 인스턴스는 관리 모드가 아니어도 `people.json` 으로 입장을 정하므로, 이 누름이 쓴 줄이 이미 그 사람을 들인다 |
| `POST` | `/api/members/add` | `{login, role, name?}` → `{ok, member}`. `role` 은 `viewer`·`editor` 만 받는다(`400 role_not_settable`). 이미 멤버면 `409 already_member` |
| `POST` | `/api/members/role` | `{login, role}` → `{ok, member}`. 멤버가 아니면 `409 not_a_member`, 마지막 `owner` 를 내리면 `409 last_owner` 다 |
| `POST` | `/api/members/remove` | `{login}` → `{ok, member}`. `member` 는 빠진 줄이고, 멤버가 아니었으면 `null` 에 `200` 이다(원하는 끝 상태가 이미 참이다). 마지막 `owner` 면 `409 last_owner` |

- **역할은 `viewer`·`editor` 만 준다.** `owner` 와 `agent` 는 HTTP 문으로 줄 수 없다(`400 role_not_settable`). 헤더로 들어온 사람에게 `owner` 줄을 만드는 길은 `limn member add <인스턴스> <로그인> --role owner` 하나이고, CLI는 네 역할을 그대로 받는다. 화면이 소유자를 만들 수 있으면 테일넷에 닿는 누구나 자기 권한을 올린다. `--auth local` 인스턴스에서는 루프백 소유자의 첫 실제 변경이 자기 줄을 `role: owner` 로 기록하지만(§사람 목록), 그 주체는 이미 소유자 권한을 가진 그 기기의 사용자라 아무의 권한도 올리지 않고 헤더로 온 요청은 그 길에 닿지 못한다. 관리 모드에서는 기록기가 줄을 아예 만들지 않으므로 그 길도 없다. 출처: [ADR-0055](../adr/0055-access-managed-from-the-viewer.md) D9.
- **마지막 `owner` 는 어느 문으로도 빼거나 내릴 수 없다.** HTTP는 `409 last_owner`, `limn member remove`·`limn member role` 은 한 줄 오류다. 소유자를 교체할 때는 새 소유자를 먼저 더한다([operations.md](operations.md) §상태 파일 배치). 출처: [ADR-0055](../adr/0055-access-managed-from-the-viewer.md) D8.
- 멤버 줄의 변경은 `audit.jsonl` 에 기존 행동 이름(`member_added`·`member_role`·`member_removed`)으로 남고, 전환은 그 전환이 한 줄 변경마다 한 줄씩 남긴다. **플래그 자체는 행동 이름이 따로 있다 — `access_managed`**, `details` 는 `{"managed": <쓴 값>, "by": "<소유자 로그인>"}` 이고 `via` 는 `http` 다. 성공한 누름마다 한 줄이고, 플래그를 쓴 **뒤에** 적으므로 같은 누름의 `member_*` 줄 다음에 오며, 플래그 쓰기가 실패하면(`500 flag_not_written`) 적히지 않는다. 줄을 하나도 바꾸지 않는 누름도 이 한 줄은 남는다(§감사 기록 (`audit.jsonl`)).
- 멤버 쓰기는 `people.json` 의 잠금(`.people.lock`) 아래에서만 일어나고 `limn member` 와 같은 연산을 쓴다. 발급된 작업 권한의 검사는 HTTP 경계에서만 하고(CLI는 OS 파일 권한으로 지킨다), 작업마다 people 저장소를 효과 범위로 받는다. 출처: [ADR-0055](../adr/0055-access-managed-from-the-viewer.md) D7.

#### 테일넷 후보 목록

`GET /api/access` 의 `tailnet` 은 그 기기의 `tailscaled` 를 LocalAPI로 읽어 만든 **부분 목록**이다. 응답의 사용자 맵은 그 노드의 네트워크 지도에 보이는 상대의 소유자만 담고 그 지도는 테일넷의 접근 규칙으로 걸러지므로, 장치가 없는 사용자·규칙으로 가려진 사용자·초대 대기 중인 사용자는 보이지 않는다. 테일넷 역할이나 계정 상태도 없다. 그래서 `partial` 은 늘 `true` 이고 화면이 그렇다고 적는다. 목록에 없는 사람은 로그인을 직접 적어 들인다.

- 읽기만 하고, 소유자 전용 GET에서만 부른다. 타임아웃과 응답 본문 상한을 두며 답을 몇 초 기억해 연타를 막고, 백그라운드 스레드를 만들지 않는다. 자격증명을 보관하지 않고 바깥 네트워크로 나가지 않는다.
- **목록을 얻지 못하는 것은 정상 상태다.** 데몬이 없거나, 아무도 듣지 않거나, 시간이 초과되거나, 거절하거나, 답이 JSON이 아니거나 너무 길거나 스스로 적은 `Content-Length` 보다 짧게 끊기거나, 노드가 돌고 있지 않으면 `users` 가 비고 `reason` 이 그 까닭을 코드로 적는다(`tailscaled_not_found`·`tailscaled_unreachable`·`tailscaled_timeout`·`tailscaled_refused`·`tailscaled_bad_response`·`tailscaled_too_large`·`tailscaled_truncated`·`tailscaled_not_running`). 예외를 올리지 않고 요청을 멈추지 않는다. `tailscaled` 는 설치·실행 조건이 아니다.
- **1초 예산은 멈춤의 상한이고 벽시계의 상한이 아니다.** 소켓 시간초과는 한 번의 읽기에 걸리므로, 한 줄씩 끊어서 오는 머리글은 각 간격이 그 안이면 예산을 넘겨 도착할 수 있다. 그래서 답을 손에 쥔 순간에도 예산을 보고, 넘겼으면 그 답이 무엇이든 `tailscaled_timeout` 이다. 벽시계 상한에는 스레드나 시그널이 필요해 두지 않는다.
- 투영은 로그인·표시 이름·사진(`https:` 만)만 꺼내고, 이미 멤버인 사람과 사람이 가질 수 없는 로그인은 뺀다. `--auth local`·`trusted-proxy` 인스턴스에서도 같은 목록을 보인다(그 기기가 테일넷에 있으면 보이고, 없으면 "목록 없음"이다).

출처: [ADR-0055](../adr/0055-access-managed-from-the-viewer.md) D10.

### 화면·PDF·정적 파일

| 메서드 | 경로 | 설명 |
| --- | --- | --- |
| `GET` | `/` | 뷰어 HTML. 사람을 기록하지 않는다. 사람 등록은 실제 변경 POST 뒤에만 한다(§@태그·사람·이벤트). 페이지의 머리 스크립트는 인스턴스의 화면 언어 기본값(`--ui-lang`, 없으면 빈 값)을 싣는다. 거부된 브라우저 요청이 받는 안내 쪽의 언어 규칙은 [viewer.md](viewer.md) §역할에 따른 화면에 있다 |
| `GET` | `/viewer.js` | 뷰어 페이지의 스크립트([viewer.md](viewer.md) §뷰어 규칙을 바꿀 때). 저장소가 둔 지은 파일(`viewer/dist/viewer.js`)에 아이콘 표·영어 메시지 표·PDF.js·KaTeX 판을 채운 고전 스크립트를 `text/javascript; charset=utf-8`, `Cache-Control: no-cache` 로 준다. 페이지는 채운 글의 SHA-256 앞 16자리를 `?v=` 로 붙여 부른다. `?v=` 가 없거나 그 키면 모든 실행에 같은 바이트다. 다른 키면 다른 판의 페이지가 물은 것이므로, 이 판의 스크립트 대신 페이지를 한 번 다시 여는 짧은 스크립트를 `200`, `Cache-Control: no-store`, `Vary: *` 로 준다([viewer.md](viewer.md) §새 소식). 사람을 기록하지 않고 아무것도 쓰지 않는다. CSP는 `frame-ancestors 'none'` 하나이고, Host·Origin·신원 검사는 다른 `GET` 과 같다. 에이전트 계약이 아니라 뷰어의 정적 파일이다 |
| `GET` | `/pages/<빌드>/<파일>` | 그 빌드(`pages_build` 값, 쪽 디렉토리 이름)의 쪽 이미지(`page-<번호>.png`)를 `image/png` 로 준다. 뷰어는 이 주소를 쓴다. 쪽 폴더는 공개된 뒤 다시 쓰지 않고 빌드 이름도 다시 쓰지 않으므로 같은 주소는 늘 같은 바이트다. 그래서 시각 빌드 이름(`pages-<14자리>[-<n>]`)이면 `Cache-Control: private, max-age=31536000, immutable` 이다. 옛 배치의 이름 `pages` 는 `private, max-age=600` 이다. 응답은 신원 검사 뒤에만 나가므로 `private` 이다. 그 빌드의 폴더가 지워졌으면 `/pdf?build=` 와 같은 `404 {error, pdf_build_gone, pages_build}`, 그 빌드에 그 쪽이 없거나 이름이 이 모양이 아니면 `404` |
| `GET` | `/pages/<파일>` | 지금 빌드의 쪽 이미지를 `image/png` 로 준다(`Cache-Control: private, max-age=600`, PDF처럼 공유 캐시에 남지 않는다). 빌드 이름이 없는 옛 주소다. 열려 있던 탭이 깨지지 않게 이 릴리스에서만 남기고 다음 릴리스에서 뺀다. `/pages/` 뒤에 빌드 이름이 아닌 조각이 끼어 있어도 마지막 조각을 지금 빌드에서 찾는다. 이름이 이 모양이 아니거나 파일이 없으면 `404` |
| `GET` | `/pdf?build=<pages_build>` | 그 빌드의 쪽 이미지와 짝인 PDF 사본(`pages-<build>/<main>.pdf`, 그림 문서는 지도 이름에서 `.limnmap.json` 을 뺀 `<이름>.pdf`)을 `application/pdf` 로 준다. `build` 가 시각 빌드 이름이면 `Cache-Control: private, max-age=31536000, immutable`, `build` 를 빼거나 옛 이름 `pages` 면 `private, max-age=600` 이다. 뷰어가 벡터로 그릴 때 쓴다([viewer.md](viewer.md) §벡터 렌더링). `build` 를 빼면 지금 빌드다. 이름이 틀렸거나, 이미 지워졌거나, 그 디렉토리에 PDF 가 없으면 `404 {error, pdf_build_gone, pages_build}` 다. `build/` 나 다른 빌드로 물러서지 않는다. 화면의 쪽 이미지와 어긋나면 좌표가 틀리기 때문이다. `Range` 는 받지 않고 통째로 준다. 서버는 PDF 를 메모리에 올리지 않고 파일에서 조금씩 읽어 보낸다(`web/reply.py` 의 `FileBody`). 큰 PDF 를 여럿이 함께 열어도 서버의 메모리는 늘지 않고, 보내는 사이 빌드가 지워져도 연 파일은 끝까지 나간다. Host·Origin 검사는 다른 `GET` 과 같다. 선택 `download=1` 을 더하면 같은 `200` 에 `Content-Disposition: attachment; filename="<ASCII 이름>"[; filename*=UTF-8''<퍼센트 인코딩>]` 한 줄만 더 붙는다. 본문·`Content-Type`·`Cache-Control`·`ETag`·`304` 와 404·403 거절은 `download` 가 없을 때와 같고(거절 응답에는 이 헤더가 없다), 신원·입장 검사도 같은 자리에서 먼저 한다. 파일 이름은 `<문서 이름>.pdf` 다(`/api/docs` 의 `name`, 그림 문서도 같다). 파일 시스템이 받지 않는 글자(`/ \ : * ? " < > |`, 제어 문자)는 `_` 로, 연속 공백은 한 칸으로 바꾸고 앞뒤의 점·공백을 떼며, 윈도 장치 이름(`CON`·`NUL`·`COM1` 등)은 앞에 `_` 를 붙인다. 남는 것이 없으면 `document.pdf` 다. 한글 같은 비ASCII 글자는 `filename*`(RFC 6266·8187)에 UTF-8로 남기고, `filename` 은 ASCII가 아닌 글자를 `_` 로 바꾼 대체 이름이다(ASCII 글자·숫자가 하나도 안 남으면 `document.pdf`). 이름이 ASCII뿐이면 `filename` 하나다. **`download` 의 값이 정확히 `1` 이 아니면(`0`·`true`·빈 값·그 밖) 거절하지 않고 무시한다.** 인라인 응답이 그대로 나간다. 다른 쿼리 스위치(`log`·`async`·`force`)와 같은 규칙이다. 뷰어의 [더보기] → `PDF 내려받기` 가 `/pdf?build=<지금 화면의 빌드>&download=1` 을 쓴다 |
| `GET` | `/vendor/pdfjs/<파일>.mjs` | 뷰어가 쓰는 PDF.js(`pdf.min.mjs`·`pdf.worker.min.mjs`)를 `text/javascript; charset=utf-8` 로 준다(`Cache-Control: public, max-age=86400`). 뷰어는 `?v=<버전>` 을 붙여 캐시를 가른다. 이름 한 칸의 `.mjs` 만 받는다. 하위 경로, `..`, 점으로 시작하는 이름, `%` 인코딩, 디렉토리 밖이나 다른 확장자를 가리키는 심볼릭 링크, `.mjs` 가 아닌 파일(`LICENSE`·`README.md`)은 모두 `404` 다. PDF.js는 패키지 안 `src/limn/vendor/pdfjs/` 에 들어 있고 기본으로 이것을 준다. `--pdfjs-dir`([operations.md](operations.md) §실행 인자)로 디렉토리를 바꿀 수 있다. 출처·버전은 [`src/limn/vendor/pdfjs/README.md`](../../src/limn/vendor/pdfjs/README.md). Host·Origin 검사는 다른 `GET` 과 같다 |
| `GET` | `/vendor/markdown-it/<파일>.mjs` | 뷰어의 Markdown 파싱 worker가 가져오는 markdown-it(ESM 브라우저 빌드 `markdown-it.esm.min.mjs`)을 `text/javascript; charset=utf-8` 로 준다(`Cache-Control: public, max-age=86400`). worker는 `?v=<버전>` 을 붙여 가져온다. 받는 이름과 거절은 `/vendor/pdfjs/` 와 같은 규칙이다. 이름 한 칸의 `.mjs` 만 받고, 하위 경로, `..`, 점으로 시작하는 이름, `%` 인코딩, 디렉토리 밖이나 다른 확장자를 가리키는 심볼릭 링크, `.mjs` 가 아닌 파일(`LICENSE`·`README.md`·`licenses/` 아래 고지)은 모두 `404` 다. 패키지 안 `src/limn/vendor/markdown-it/` 에서만 주고, 디렉토리를 바꾸는 실행 인자는 없다. 출처·버전과 번들에 든 의존성의 고지는 [`src/limn/vendor/markdown-it/README.md`](../../src/limn/vendor/markdown-it/README.md). Host·Origin·신원 검사는 다른 `GET` 과 같다 |
| `GET` | `/md-parse.mjs` | 뷰어의 Markdown 파싱 worker([viewer.md](viewer.md) §Markdown 화면). 같은 출처의 모듈 worker로 띄우는 Limn의 파일이고, 가져오는 markdown-it의 버전을 채워 `text/javascript; charset=utf-8`, `Cache-Control: no-cache` 로 준다. 받은 글을 파싱해 토큰만 돌려주고 DOM에 닿지 않는다. 다른 응답처럼 CSP는 `frame-ancestors 'none'` 하나다. Host·Origin·신원 검사는 다른 `GET` 과 같다 |
| `GET` | `/vendor/mermaid/worker.mjs` | Markdown의 흐름도와 시퀀스를 그리는 독립 모듈. 응답에 CSP `default-src 'none'; connect-src 'none'; frame-ancestors 'none'`과 CORP `same-origin`을 둔다. |
| `GET` | `/vendor/katex/<파일>` | 뷰어가 Markdown 문서의 수식을 그리는 KaTeX([viewer.md](viewer.md) §수식). 모듈 `katex.mjs` 는 `text/javascript; charset=utf-8`, 스타일시트 `katex.css` 는 `text/css; charset=utf-8`, 글꼴(`KaTeX_<이름>.woff2`)은 `font/woff2` 로 준다. `Cache-Control: public, max-age=31536000, immutable` 이다. 페이지와 스타일시트가 부르는 모든 주소에 판 `?v=<버전>` 이 붙어 있고, 파일은 패키지 안에만 있어 판이 같으면 바이트도 같기 때문이다. 받는 이름과 거절은 `/vendor/pdfjs/` 와 같은 규칙이다. 이름 한 칸의 `.mjs`·`.css`·`.woff2` 만 받고, 하위 경로(`fonts/…`), `..`, 점으로 시작하는 이름, `%` 인코딩, 디렉토리 밖이나 다른 확장자를 가리키는 심볼릭 링크, 그 밖의 파일(`LICENSE`·`README.md`·`SHA256SUMS`)은 모두 `404` 다. 디렉토리를 바꾸는 실행 인자는 없다. 수식이 있는 Markdown 문서를 열 때만 페이지가 모듈과 스타일시트를 한 번 가져온다. 출처·판은 [`src/limn/vendor/katex/README.md`](../../src/limn/vendor/katex/README.md). Host·Origin·신원 검사는 다른 `GET` 과 같다 |
| `GET` | `/vendor/pretendard/<파일>` | 뷰어의 인터페이스 글꼴 Pretendard Variable([viewer.md](viewer.md) §글꼴). 글꼴 조각(`PretendardVariable.subset.<n>.woff2`)은 `font/woff2`, 스타일시트 `pretendard.css` 는 `text/css; charset=utf-8` 로 준다. `Cache-Control: public, max-age=31536000, immutable` 이다. 뷰어의 링크와 스타일시트가 부르는 모든 주소에 글꼴 버전 `?v=<버전>` 이 붙어 있고, 파일은 패키지 안에만 있어 버전이 같으면 바이트도 같기 때문이다. 받는 이름과 거절은 `/vendor/pdfjs/` 와 같은 규칙이다. 이름 한 칸의 `.woff2`·`.css` 만 받고, 하위 경로, `..`, 점으로 시작하는 이름, `%` 인코딩, 디렉토리 밖이나 다른 확장자를 가리키는 심볼릭 링크, 그 밖의 파일(`LICENSE`·`README.md`·`SHA256SUMS`)은 모두 `404` 다. 디렉토리를 바꾸는 실행 인자는 없다. 출처·버전은 [`src/limn/vendor/pretendard/README.md`](../../src/limn/vendor/pretendard/README.md). Host·Origin·신원 검사는 다른 `GET` 과 같다 |
| `GET` | `/api/source?doc=<키>` | 브라우저가 원문을 그리는 문서(Markdown·텍스트, [ADR-0025](../adr/0025-html-document-surface.md)·[ADR-0029](../adr/0029-text-documents.md))의 원문 → `{doc,file,src_mtime,lines,line_ends}`. `lines` 는 서버가 줄을 세는 방식 그대로 나눈 줄 목록이다. 파일을 UTF-8로 읽어 LF·CRLF·외톨이 CR에서 나누며, 핀과 `/api/snippet` 도 그렇게 센다([domain.md](domain.md) §줄을 세는 법). 폼 피드·U+2028·U+0085 같은 문자는 줄을 끝내지 않고 그 줄의 글로 남는다. 줄 `n` 은 `lines[n-1]` 이다. `line_ends` 는 그 줄을 나눈 줄 끝 가운데 LF·CRLF가 아닌 것을 코드 포인트 이름별로 센 객체다. 그런 줄 끝은 외톨이 CR 하나뿐이다(`{"U+000D": 3}`, 없으면 `{}`). Limn과 TeX은 거기서 줄을 나누지만 git과 LF만 세는 편집기는 나누지 않으므로, 그 뒤의 줄 번호는 둘이 다르다. 뷰어는 이 값으로 텍스트 문서 머리에 알림을 띄운다. 더하기만 한 필드라 모르는 클라이언트는 무시하면 된다. `file` 은 그 파일에 줄 핀을 만들 때 저장되는 경로이고, `src_mtime` 은 줄을 읽기 전에 같은 파일 서술자에서 잰 mtime이다. `/api/meta` 의 `src_mtime` 과 같은 값이므로, 가벼운 폴링의 `src_mtime` 이 이 값과 다르면 원문이 바뀐 것이다. 원고 읽기 핸들의 제한 읽기로 1 MiB(1,048,576바이트)까지만 읽는다. 넘으면 줄 없이 `413 {error, reason:"source_too_large", bytes, limit}` 이다. UTF-8 이 아니면 `422 source_not_utf8`, 검사한 뒤 파일이 사라지거나 링크로 바뀌어 읽지 못하면 `422 source_unreadable` 이다. 파일이 원고 트리 밖(원고 밖, 점으로 시작하는 폴더 아래, 원고 안의 상태 폴더 아래, 밖으로 나가는 링크)이면 다른 파일 경로와 같은 `400 file_outside_manuscript`, 없으면 `400 file_not_found` 다. 쪽으로 보이는 문서(LaTeX·보기 전용 PDF·그림)는 `400 not_rendered_in_browser` 이고, 그 줄은 `/api/snippet` 으로 읽는다. 쓰기 없음. 뷰어의 Markdown 화면과 텍스트 화면이 이 줄로 문서를 그린다([viewer.md](viewer.md) §Markdown 화면, §텍스트 화면) |
| `GET` | `/api/asset?doc=<키>&path=<트리 경로>` | Markdown 문서가 보이는 원고 트리의 그림([ADR-0030](../adr/0030-markdown-tree-images-and-document-links.md), [viewer.md](viewer.md) §그림). `path` 는 원고 트리(`--manuscript`) 기준의 정규화된 상대 경로다. 뷰어가 문서 경로를 기준으로 풀어 보내고, 서버는 문서 기준 경로를 풀지 않으며 Markdown을 읽지 않는다. 고칠 것이 있는 경로는 고치지 않고 거절한다(`400 bad_asset_path`). 비었거나 1,024자를 넘는 것, `/` 로 시작하는 것, 백슬래시·제어 문자, 빈 부분·`.`·`..`·점으로 시작하는 부분이 있는 것, 그림 접미사(`.png`·`.jpg`·`.jpeg`·`.gif`·`.webp`·`.svg`, 대소문자 무관)가 아닌 것이다. 쿼리는 한 번만 디코드한다. 통과한 경로는 원문 경로와 같은 트리 검사로 연다. 트리 밖·점으로 시작하는 폴더 아래·상태 폴더 아래·밖으로 나가는 링크(파일이든 폴더든)는 `400 file_outside_manuscript`, 정규 파일이 없으면 `400 file_not_found` 다. 읽기는 no-follow 서술자 하나에서 한도까지의 제한 읽기 한 번이다. 8 MiB(8,388,608바이트)를 넘으면 읽지 않고 `413 {error, reason:"asset_too_large", bytes, limit}` 이다. 내용은 접미사 형식의 시그니처로 시작해야 한다(PNG·JPEG·GIF·WebP의 머리, SVG는 UTF-8 글이고 첫 요소가 `<svg>` 이며 내부 DTD가 없음). 아니면 `415 asset_not_image` 다. 래스터 그림은 머리가 말하는 가로·세로(PNG의 IHDR, GIF의 화면과 첫 장면, JPEG의 첫 SOFn, WebP의 VP8X·VP8·VP8L)를 읽고, 머리에 크기가 없으면 `415 asset_not_image`, 8192×8192(67,108,864화소)를 넘으면 `413 {error, reason:"asset_too_many_pixels", width, height, limit}` 이다. 작은 파일이 디코드하면 기가바이트가 되는 그림을 브라우저에 보내지 않으려는 것이다. 검사 뒤 파일이 사라지거나 바뀌어 핸들이 거절하면 `422 asset_unreadable` 이다. `200` 은 그 바이트를 접미사로만 정한 `Content-Type`(`image/png`·`image/jpeg`·`image/gif`·`image/webp`·`image/svg+xml`)으로 보내고, `Cache-Control: private, no-cache`, 내용 해시(BLAKE2b 96비트) `ETag` 를 단다. `If-None-Match` 가 맞으면 `304` 다. 이 경로의 모든 응답(`200`·`304`, 위의 모든 거절, 경로에 닿기 전의 `401`·`403`·`404 unknown_doc`·`414`, `500`)은 자기 CSP `default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox; frame-ancestors 'none'` 과 `Cross-Origin-Resource-Policy: same-origin` 을 단다. 그림 이름의 HTML을 거절한 JSON도 직접 열면 이 정책 아래의 문서다. 서버는 실행마다 보낸 그림의 내용 태그를 그 파일의 정체(해석한 경로와 `st_dev`·`st_ino`·크기·`st_mtime_ns`·`st_ctime_ns`)와 묻는 접미사로 메모리에 기억한다(`AssetTags`, 많아야 1,024개, 가장 오래 묻지 않은 것부터 버린다. 아무것도 쓰지 않는다). 그래서 바뀌지 않은 그림의 `If-None-Match` 는 파일을 열지 않는 no-follow stat 하나로 `304` 다. 파일을 다시 쓰면 크기가 같고 mtime을 되돌려도 ctime이 달라 다시 읽고 해시를 잰다. ctime을 믿을 수 없는 파일 시스템(일부 네트워크·FUSE 마운트)에서는 같은 정체로 다시 쓴 그림이 다음 변경 때까지 옛 태그의 `304` 를 받을 수 있다. 그 비용을 감수하고 이 규칙을 그대로 둔다. 바뀐 지 2초가 안 된 파일은 기억하지 않는다. 파일 시스템 시계의 한 눈금 안에서 두 번 쓴 파일이 같은 정체를 가질 수 있기 때문이다. 태그는 늘 내용 해시다. 이 stat `304` 는 [ADR-0034](../adr/0034-tree-image-revalidation.md) D2다([ADR-0030](../adr/0030-markdown-tree-images-and-document-links.md) §Trade-off의 "304도 파일을 읽는다"를 부분 대체). 쿼리는 `doc`·`path` 만 읽는다. 뷰어는 디스크에서 바뀐 그림을 새로 받으려고 주소에 `&v=<태그>` 를 덧붙인다([viewer.md](viewer.md) §그림). 역할은 원문 경로와 같다(owner·editor·viewer·agent). 쓰기 없음. 에이전트가 쓸 일은 없다. 그림 줄의 핀은 평범한 줄 핀이다 |
| `GET` | `/api/outline-labels?doc=<키>` | 현재 PDF와 함께 보존한 `.aux` 의 목차(`\include` 로 나눈 책은 모든 장의 것) → `{build,labels:[{number,title,page,level,anchor}]}`. 뷰어는 PDF outline의 자리 이름이 `anchor` 와 같은 항목에, 자리 이름이 없으면 제목·계층·순서가 일치하는 항목에 번호를 붙인다. `page` 는 인쇄 쪽번호 문자열(로마 숫자 가능)이며 물리 PDF 페이지 인덱스가 아니다. `.aux` 가 없는 기존 빌드는 빈 배열이다. 지원하지 않는 복잡한 TeX 제목은 빈 `number`·`title` 자리표시자가 된다 |
| `GET` | `/sw.js` | 뷰어의 서비스 워커(`text/javascript; charset=utf-8`, `Cache-Control: no-cache`, 범위 `/`). 브라우저 알림의 누름을 받고, 같은 출처의 `GET` 응답 사본을 두어 네트워크가 실패할 때 그것으로 답한다([viewer.md](viewer.md) §끊긴 채 보기와 핀 쌓기). `/api/*` 는 사본을 두지도 사본으로 답하지도 않으므로, 에이전트가 받는 API 응답은 그대로다 |
| `GET` | `/favicon.ico` | 탭 파비콘 `.ico`(`image/x-icon`). 먹 둥근 사각형 위 i의 16·32px 픽셀 그림 두 장이 들어 있다. 밝은 탭과 어두운 탭에 같은 그림이다. `Cache-Control: public, max-age=86400`. 뷰어의 링크는 `?v=<내용 키>` 를 붙여 그림이 바뀌면 캐시를 가른다. 브라우저가 링크 없이 스스로 묻는 `/favicon.ico` 는 쿼리가 없어 하루까지 캐시에 남을 수 있다. 0.3.5까지 `/favicon.ico` 는 빈 본문 `204` 였다 |
| `GET` | `/favicon-16.png`, `/favicon-32.png`, `/apple-touch-icon.png` | 탭 파비콘 PNG(16·32px, 먹 픽셀 그림)와 홈 화면 아이콘(180×180 뼈종이 네모, iOS가 모서리를 깎는다). `-16` 경로는 0.3.6+다. 모두 패키지에 든 브랜드 파일(`src/limn/viewer/brand/`)을 바이트 그대로 준다([viewer.md](viewer.md) §마크와 파비콘). 인스턴스의 `--accent` 와 무관하다. `image/png`, `Cache-Control: public, max-age=86400`. 뷰어는 `?v=<내용 키>` 를 붙여 그림이 바뀌면 캐시를 가른다. 쿼리 없는 주소(iOS가 스스로 묻는 `/apple-touch-icon.png` 등)는 하루까지 캐시에 남을 수 있다. 쿼리는 그 밖의 뜻이 없다. 아이콘 경로 목록에 없는 이름(`/favicon-64.png` 등)은 아이콘이 아니다. Host·Origin·신원 검사는 이 행과 위아래 행 모두 다른 `GET` 과 같다 |

쪽 이미지와 PDF(`/pages/…`, `/pdf`)의 `200` 응답에는 `ETag` 가 붙는다. 값은 따옴표 안의 쪽 디렉토리 이름과 파일의 mtime_ns·크기다. 그래서 두 빌드의 같은 바이트도 태그가 다르다. 요청의 `If-None-Match` 가 그 값을 담으면(`*`, 쉼표 목록, `W/` 접두사 포함) 본문 없는 `304` 에 같은 `ETag`·`Cache-Control` 을 준다.

뷰어가 싣는 글 파일(`/viewer.js`·`/md-parse.mjs`·`/sw.js` 와 `/vendor/` 의 `.mjs`·`.css`)의 `200` 에도 `ETag` 가 붙는다. 값은 내용의 SHA-256 앞 16자리인 약한 태그(`W/"…"`)이고, `If-None-Match` 를 읽는 규칙은 위와 같다. 그래서 `no-cache` 인 스크립트도 바뀌지 않았으면 다시 내려받지 않는다.

이 파일들과 `/` 는 요청의 `Accept-Encoding` 이 gzip을 받으면 `Content-Encoding: gzip` 으로 줄여 보낸다. 휴대폰의 느린 망에서 첫 화면이 이 파일들을 기다리기 때문이다. 헤더가 없거나 gzip을 거절하면(`gzip;q=0`) 그대로 보내고, 푼 내용은 어느 쪽이든 같다. 두 경우와 `304` 모두 `Vary: Accept-Encoding` 이 붙는다. 줄인 바이트는 실행마다 파일별로 한 번 만들어 둔다. 그림·글꼴·PDF는 이미 줄어 있어 그대로 보낸다. `/api/*` 와 `/pins.md`, 오류 응답은 줄이지 않는다. 사람의 글과 요청이 보낸 값이 한 본문에 들어가므로, 줄인 길이가 둘의 닮은 정도를 밖에 드러낼 수 있다.

### 빌드

| 메서드 | 경로 | 설명 |
| --- | --- | --- |
| `GET` | `/api/build` | `{state:"idle\|running\|ok\|ok_errors\|fail", phase:"pull\|copy\|latex\|render\|figure_build"\|null, progress:{done,total}\|null, started_at, finished_at, seq, last, elapsed_s, last_s, pages, errors:[{line,msg}], log_tail, built_at, head, pull}` — [build-sync.md](build-sync.md) §비동기 재빌드. `progress`(0.4.11+)는 더한 필드다. 도는 빌드가 쪽을 그리는 동안(`phase:"render"`) PDF의 쪽 수 `total` 가운데 다 그린 쪽 수 `done` 이고, 그 밖에는 `null` 이다. TeX 단계에는 숫자가 없다([build-sync.md](build-sync.md) §진행 폴링). 이 필드가 없는 옛 서버에 붙은 뷰어는 전과 같이 끝을 모르는 막대를 보인다. `phase:"figure_build"` 는 더한 값이다. 빌드 명령이 있는 그림 문서의 명령이 도는 동안이고, 이어지는 가져오기는 `render` 다([build-sync.md](build-sync.md) §그림 문서의 빌드 명령). 모르는 `phase` 는 도는 중이라는 뜻으로만 읽으면 된다. 마지막 재빌드가 변경 없음으로 끝났으면 `state:"ok"` 에 `unchanged:true` 가 더 붙고 `seq` 는 그대로다. 다음 빌드가 시작하면 빠진다([build-sync.md](build-sync.md) §따뜻한 LaTeX와 변경 없는 재빌드). 서버를 다시 띄워도 마지막 빌드 결과(`state`·`errors`·`log_tail`·`seq`·`head`·`pull`)는 `builds.json` 에서 되살린다. `log_tail` 은 [build-sync.md](build-sync.md) §에이전트 응답 다이어트를 따른다. `state=="ok"` 면 빠지고, 아니면 40줄이며, `?log=1` 이면 전체다. `errors` 의 `line` 은 고칠 줄이고 모르면 `null` 이다. `msg` 가 `<경로>: ` 로 시작하면 그 파일의 줄이고, 앞머리가 없으면 메인 파일의 줄이다([build-sync.md](build-sync.md) §오류의 자리) |
| `POST` | `/api/rebuild` | PDF 재빌드(동기) — [build-sync.md](build-sync.md) §재빌드 (동기). 응답에 `head`(빌드한 커밋의 짧은 해시, 성공 때만)와 `pull`(`--git-pull` 일 때만, [build-sync.md](build-sync.md) §재빌드 전 원격 main 당겨오기 (`--git-pull`))이 붙는다. `pull` 의 `reason` 은 [build-sync.md](build-sync.md) §pull 단계가 정한 코드이고, `/api/meta` 의 원격 확인 상태 `sync` 의 `reason` 도 같은 코드다. 코드는 더하기만 한다. merge가 실패한 까닭은 넷으로 가른다. `skipped:diverged` 는 HEAD가 업스트림의 조상이 아닐 때만이고, 시간 초과는 `error:merge_timeout`, 남은 잠금(`index.lock`, `HEAD` 나 브랜치 참조의 잠금)은 `error:locked`, 그 밖은 `error:merge_failed` 다([ADR-0063](../adr/0063-build-sync-hardening.md) D2). 모르는 코드는 그 `state` 로만 읽으면 된다. `log` 는 [build-sync.md](build-sync.md) §에이전트 응답 다이어트를 따른다. 원고 사본이 화면 빌드와 같으면(지문이 같고, 그 빌드의 `recipe.json` 이 적은 dpi·메인 파일·스위치와 그 빌드가 읽은 파일(사본 안은 내용, TeX 배포판 등 사본 밖은 mtime·크기), latexmkrc·도구·곁도구 스타일 파일이 그대로이고, 마지막 빌드가 `ok`) latexmk와 쪽 그리기를 하지 않고 `ok` 응답에 `unchanged: true` 를 붙여 바로 끝난다. `build` 는 화면에 남은 빌드이고 `build_seq` 는 늘지 않는다([build-sync.md](build-sync.md) §따뜻한 LaTeX와 변경 없는 재빌드). 보기 전용 문서와 빌드 명령이 없는 그림 문서면 `400` 이다(`view_only_no_rebuild`). `reason` 은 종류와 무관하게 같고, `error` 문장은 문서의 종류(PDF, 그림, Markdown, 텍스트)와 고친 것이 화면에 반영되는 길을 말한다. 인스턴스 소유자가 빌드 명령을 정한 그림 문서는 재빌드를 받는다(`200`, `?async=1` 이면 `202`). 그 명령을 돌린 뒤 지도와 PDF를 가져오고, 가져온 쌍이 화면 빌드와 같으면 `unchanged: true` 다. 실패의 종류는 `figure_build`(명령이 0이 아닌 코드로 끝났거나 돌릴 수 없다)·`figure_unready`(명령은 성공했지만 지도와 PDF가 맞지 않는다)·`timeout` 이고, 실패해도 화면은 그대로다([build-sync.md](build-sync.md) §그림 문서의 빌드 명령). 에이전트가 이 재빌드를 부를 일은 없다. 머지 뒤 당기기와 `ref` 닫기가 명령을 돌린다 |
| `POST` | `/api/rebuild?force=1` | 강제 재빌드. 남겨 둔 LaTeX 부산물을 지우고 처음부터 빌드하며, 변경 없음으로 끝나지 않는다. 빌드가 비교하지 않는 것(셸 탈출로 돈 프로그램이 읽은 파일, 조건부로 새로 읽게 된 파일)을 바꿨을 때 쓴다. 뷰어는 상태 줄에 뜬 변경 없음 답의 [그래도 빌드]로만 보낸다. `?async=1`·`?log=1` 과 함께 쓸 수 있다 |
| `POST` | `/api/rebuild?async=1` | PDF 재빌드(비동기). 잠금을 얻으면 데몬 스레드로 같은 빌드 함수를 돌리고 바로 `202 {"state":"running"}` 을 준다. 이미 도는 중이면 `409 {"state":"running","busy":true}`. 진행은 `GET /api/build` 로 폴링한다([build-sync.md](build-sync.md) §비동기 재빌드) |
| `POST` / `GET` | `/api/rebuild?log=1` / `/api/build?log=1` | [build-sync.md](build-sync.md) §에이전트 응답 다이어트를 끄고 전체 로그 꼬리(4000자)를 그대로 받는다. 뷰어는 오류 패널을 위해 이 플래그를 항상 붙인다 |
| `POST` | `/api/hold` | 한 빌드의 역변환 자료(PDF·SyncTeX)를 쪽 교체 뒤에도 남기게 붙잡는다([build-sync.md](build-sync.md) §쪽 폴더 보존과 빌드 붙잡기). 뷰어가 오프라인 캐시를 만들 때 그 빌드에 보낸다. 본문은 `{build, days?, holder?}` 다. `build` 는 `pages_build` 값(쪽 폴더 이름)이고, `days` 는 0 이상의 숫자(소수 가능)이며 빼면 7이다. 7을 넘으면 7로 줄여 붙잡고, 실제 끝은 응답의 `until` 이 알린다. `days: 0` 은 놓기다. `holder` 는 붙잡은 쪽(브라우저마다 하나)의 이름이고 `idem` 과 같은 모양(16~64자, 영문자·숫자·`_`·`-`)이다. 붙잡기는 빌드마다 `holder` 별로 센다. 붙잡기와 놓기는 그 `holder` 의 몫에만 닿고, 빌드는 살아 있는 몫이 하나라도 있는 동안 붙잡혀 있다. `holder` 를 빼면 이름 없는 몫이다. 응답은 `200 {build, until}` 이고 `until` 은 그 빌드의 끝, 곧 살아 있는 몫들의 끝 가운데 가장 늦은 것이다(오프셋이 붙은 ISO 8601). 놓은 뒤 남은 몫이 없으면 `null` 이다. 없는 몫을 놓는 것은 오류가 아니고 같은 모양으로 답한다. 같은 몫을 다시 보내면 그 몫의 끝을 지금부터 다시 잰다. 이름이 쪽 폴더 이름 모양이 아니면 `400 bad_pdf_build`, `days` 가 유한한 숫자가 아니면 `400 not_number`, 0보다 작으면 `400 too_small`, `holder` 가 문자열이 아니거나 모양이 다르면(`null` 도) `400 bad_holder`, 그 빌드 폴더가 없으면 `404 {error, reason:"pdf_build_gone", pdf_build_gone:true, pages_build}`(놓기도 같다)다. 폴더가 있는지는 쪽 교체와 같은 잠금 안에서 보므로, `200` 을 받은 빌드를 그 직후의 쪽 교체가 지우는 일은 없다. 붙잡은 빌드의 쪽 이미지는 지운다. 그 빌드를 이름으로 부른 `POST /api/pick`·`POST /api/pin` 은 그대로 되짚고, `/pages/<빌드>/<쪽>` 은 `404` 다. 역할은 핀을 쓸 수 있는 `owner`·`editor`·`agent` 이고 `viewer` 는 `403 viewer_only` 다. 다른 `POST` 와 같이 신원·입장·역할 검사를 거쳐 그 문서에 묶인 권한으로만 쓰고, 쓴 뒤에는 재빌드처럼 요청한 사람을 기록한다(§인증) |

### 변경 보기와 비교 PDF

| 메서드 | 경로 | 설명 |
| --- | --- | --- |
| `GET` | `/api/revisions?doc=<키>[&before=<전체 커밋 ID>][&limit=<1..50>]` | 선택한 메인 `.tex` 폴더의 `.tex`·`.bib`·`.sty`·`.cls`·`.bst` 파일(점으로 시작하는 이름 아래의 파일은 빌드 사본처럼 뺀다. 이름은 원고 폴더 `--manuscript` 기준으로 본다)을 바꾼 최근 Git 커밋 12개(이력 창의 첫 12행, §두 커밋 사이) → `{available,revisions:[{id,date,subject,author,time,parents}]}`. 빌드 루트가 같은 다른 LaTeX 문서의 메인 `.tex` 는, 이 문서의 화면 빌드가 읽지 않았으면 이 범위에서 뺀다. 그 파일만 바꾼 커밋은 이 문서의 이력·커밋 diff·두 커밋 사이 diff·비교 PDF 어디에도 나오지 않고(`404 commit_not_recent`), 두 문서가 함께 읽는 파일을 바꾼 커밋은 두 문서에 모두 나온다. 화면 빌드에 latexmk 기록 파일(`.fls`)이 없으면 빼지 않는다([build-sync.md](build-sync.md) §원고 변화 감지, [ADR-0065 D4](../adr/0065-latex-documents-sharing-a-build-root.md#결정)). `author`(작성자 이름)·`time`(ISO 8601 커밋 시각)·`parents`(전체 SHA, 첫 부모가 먼저, 첫 커밋은 `[]`)는 0.4.19+다. 선택 `before`·`limit`(0.4.19+)를 주면 이 문서의 이력 창(§두 커밋 사이) 안에서 `before` 커밋 다음부터 `limit` 개(없으면 12)를 주고 `more`(뒤에 더 있는지)를 더한다. 행은 쪽 답이든 아니든 이력 창의 조상 관계 순서(`git log --topo-order`)다. 위의 커밋은 아래 커밋의 조상이 아니고, 병합된 곁가지의 커밋은 그 병합 바로 아래에 모인다. `limit` 이 1–50 밖이거나 숫자가 아니면 `400 bad_limit`, `before` 가 전체 커밋 ID가 아니면 `400 bad_commit`, 창 밖이면 `404 commit_not_recent`. Git 저장소가 아니거나 보기 전용 PDF면 `available:false`. 저장소는 있는데 git이 이력을 내지 못했으면 `available:false` 에 `reason` 이 붙는다(아래 **읽지 못한 이력**). 끝이 잘린 클론(`git clone --depth`)의 목록이 그 끝까지 닿으면 `shallow:true` 가 붙는다. 더 오래된 커밋이 다른 곳에 있다는 뜻이고, `parents` 가 빈 행의 diff는 그 커밋이 만든 변경이 아니라 원고 전체를 새 줄로 보인다. 그림 문서는 화면 빌드의 지도에 나오는 `src.file`·`impl.file`(문서 폴더 기준)과 지도 파일, 지도가 가리키는 PDF를 바꾼 커밋이다. 지도가 가리키는 PDF는 지도를 등록한 폴더에서 지도의 경로대로 놓는다. 점으로 시작하는 이름 아래의 파일은 지도에 적혀 있어도 뺀다. 이 파일이 200개를 넘으면 범위를 문서 폴더로 넓히지 않고 이력을 주지 않는다. 답은 `{available:false,revisions:[],reason:"too_many_files",limit:200}` 이고, 뷰어는 그 까닭을 목록 자리에 한 줄로 보인다. 같은 문서의 `/api/revision-diff` 는 `404 too_many_files` 다. Markdown·텍스트·HWP·Word 문서의 기본 이력은 그 파일 하나를 바꾼 커밋이다. 그림 이력을 더하는 `images=1`은 아래에서 설명한다. 그림·Markdown·텍스트·HWP·Word 문서의 범위는 그 파일들 자체다. 옛 커밋에서 그 이름이 폴더였더라도 그 아래 파일(`notes/plan.md` 문서의 `notes/plan.md/old.txt`)은 이력·커밋 diff·두 커밋 사이 diff 어디에도 나오지 않는다. 문서 폴더나 메인 파일, 그 사이의 폴더가 원고 폴더 기준으로 점으로 시작하는 이름 아래인 문서는 이력이 없다(`available:false`). 기동이 그런 문서를 거부하므로([operations.md](operations.md) §여러 문서 (`--doc`)) 기동을 거치지 않고 만든 문서에만 해당한다. 이력의 파일과 폴더는 문서를 등록한 경로, 곧 시작할 때 심볼릭 링크를 푼 경로로 정하고 요청마다 다시 풀지 않는다. 시작한 뒤 문서 폴더나 그 안의 폴더가 다른 폴더(점으로 시작하는 폴더, 다른 저장소)를 가리키는 링크로 바뀌어도 이력·diff·비교 PDF는 등록한 경로의 것이고, 링크가 가리키는 곳의 커밋과 글은 나오지 않는다. 핀의 파일과 닫을 때 남긴 `changes` 는 시작할 때 등록한 원고 폴더 아래에 글자 그대로 놓는다. 옮기거나 클론한 체크아웃의 레코드는 그 레코드의 `file_rel` 로, 같은 원고를 가리키는 다른 경로로 쓴 레코드는 시작할 때 한 번 푼 폴더로 놓는다(§핀 파일의 위치). 그래서 그런 링크 뒤에도 핀의 `scope` 와 비교 PDF의 블록은 그대로다. 폴더 이름에 든 `[`·`]`·`*`·`?` 는 Git 패턴이 아니라 글자 그대로 맞춘다. `paper[1]/main.tex` 문서의 이력에 `paper1/` 의 커밋이 섞이지 않는다. 이력 파일을 문서의 능력으로 고르고 LaTeX의 확장자 범위에는 `.md` 가 없으므로, 한 폴더에 LaTeX 메인과 Markdown 문서가 함께 있어도 서로의 커밋이 섞이지 않는다. 그림 문서의 답에는 `overlay:{build,pages,prev_build,prev_pages}`(0.4.13+)가 더 붙는다(Git 이력이 없어도 붙는다). `build`·`pages` 는 화면 빌드와 그 쪽 목록(`/api/meta` 의 `pages_build`·`pages` 와 같은 모양), `prev_build`·`prev_pages` 는 그 바로 앞 빌드다. 앞 빌드의 쪽 폴더가 없으면 `null`·`[]` 이다. 쪽 그림은 `/pages/<빌드>/<파일>` 로 받는다. 뷰어의 겹쳐 보기가 이것을 쓴다([viewer.md](viewer.md) §변경 보기). 다른 문서의 답은 두 키 그대로다 |
| `GET` | `/api/revision-diff?doc=<키>&commit=<전체 커밋 ID>[&base=<전체 커밋 ID>]` | 이 문서의 이력 창에 있는 커밋(목록에 없는 병합도 된다, §두 커밋 사이)의 실제 unified diff(첫 부모 기준 — 합병 커밋도 비교 PDF처럼 첫 부모와 비교하고, 부모가 없는 첫 커밋은 빈 트리와 비교한다) → `{id,diff,truncated}`. 선택한 메인 파일 폴더 안의 같은 원고 확장자만 포함하고(이력에서 뺀 다른 LaTeX 문서의 메인 `.tex` 는 여기서도 뺀다) 최대 256 KiB를 보낸다. 잘못된 ID는 `400`, 이력 창 밖 ID와 보기 전용 PDF는 `404`. 선택 `&pin=<번호>`(0.3+)를 주면 `scope` 를 더한다(§핀 단위 변경 보기). 빈 `pin=` 은 없는 것과 같다. `pin` 이 양의 정수가 아니면 `400`, 이 문서의 핀이 아니면 `404`. `commit` 과 `base` 없이 `pin` 만 주면(빈 `commit=`·`base=` 를 적으면 `400 bad_commit`) 그 핀의 `close_ref` 가 가리키는 커밋을 서버가 찾아 같은 답을 주고, 찾은 커밋은 `id` 다. 찾지 못하면 `404 commit_not_recent`(§핀 단위 변경 보기). 선택 `&base=`(0.4.19+)를 주면 두 커밋 사이의 누적 diff다(§두 커밋 사이). `pin` 과 함께면 `400 pin_with_base`. HWP·Word 문서의 답에는 `format_only` 나 `unread` 가 붙을 수 있다(§두 커밋 사이) |
| `GET` | `/api/revision-asset?doc=<키>&commit=<커밋>[&base=<커밋>]&side=<old 또는 new>&ref=<번호>` | Markdown의 비교 한쪽이 참조하는 그림 하나. 아래 Markdown 그림 이력의 범위와 `/api/asset`의 형식·크기·응답 정책을 따른다. |
| `GET` | `/api/revision-source?doc=<키>&commit=<전체 커밋 ID>[&base=<전체 커밋 ID>]` | 브라우저가 그리는 문서(Markdown·텍스트)의 파일 하나를 소스 diff와 같은 두 쪽에서 준다 → `{id,base,merge_base?,path,old,new}`. 커밋 하나는 첫 부모 → 커밋이고(부모가 없는 첫 커밋은 `base`·`old` 가 `null`), 선택 `base` 를 주면 §두 커밋 사이의 옛 쪽 → 커밋이다(곁가지면 병합 기준이고 `merge_base` 가 붙는다). `base == commit` 이면 같은 쪽이 둘이다. `pin` 은 읽지 않는다. 경로 매개변수는 없다. `path` 는 문서를 등록한 저장소 기준 경로(시작할 때 링크를 푼 경로)이고 이력 창이 커밋을 고른 그 경로이며, 요청마다 다시 풀지 않는다. 그래서 시작한 뒤 문서 폴더가 다른 폴더(점으로 시작하는 폴더, 다른 저장소)를 가리키는 링크로 바뀌어도 다른 파일을 읽지 않는다. 쪽(`old`·`new`)은 `{lines, git_line_starts?}` 다. `lines` 는 `GET /api/source` 와 같은 규칙으로 나눈 줄이다. `git_line_starts` 는 git이 세는 줄(LF만)과 그 줄이 갈라지는 쪽(외톨이 CR이 있는 글)에만 붙는 `[git 줄, 화면 줄]` 쌍 목록이고 hunk 머리의 줄 번호를 `lines` 의 번호로 옮긴다. 첫 쌍은 `[1, 1]` 이다. 쌍 `[g0, s0]` 부터 다음 쌍까지 git 줄 `g` 는 화면 줄 `s0 + (g − g0)` 에서 시작하고, 다음 git 줄이 시작하기 앞 화면 줄에서 끝난다. 마지막 git 줄이 화면 줄 여럿을 품으면 끝 쌍 `[git 줄 수 + 1, 화면 줄 수 + 1]` 이 붙는다(마지막 줄바꿈이 있든 없든). 그 쪽에 파일이 없으면(그 커밋이 만들었거나 지웠다, 그 커밋에서 경로의 폴더가 링크다) `null` 이다. 그릴 수 없는 쪽은 줄 없이 `{reason}` 이다. `source_too_large`(`bytes`·`limit` 함께. 한도는 `GET /api/source` 와 같은 1 MiB이고 git이 알려 준 크기로 먼저 거른다), `source_not_utf8`, `not_a_file`(심링크·하위 저장소, 그 커밋에서 그 이름이 폴더), `source_unreadable`(git이 읽지 못했다. 부분 클론에 없는 blob은 받아 오지 않는다). git 호출마다 30초이고, 아무것도 쓰지 않으며 캐시도 없다(§GET의 영속 무효과). 잘못된 ID는 `400 bad_commit`, 이력 창 밖 커밋과 브라우저가 그리지 않는 문서(LaTeX·보기 전용 PDF·그림)는 `404 commit_not_recent`, Git 이력이 없는 문서는 `404 no_history`, 범위의 거절(`base_too_old`·`base_after_head`·`no_merge_base`)은 §두 커밋 사이 그대로다. 뷰어의 [그린 비교]가 쓴다([viewer.md](viewer.md) §변경 보기) |
| `POST` | `/api/revision-build` | 본문 `{commit,base?,doc?,pin?}`. 선택 커밋의 첫 부모 → 선택 커밋 비교 PDF를 비동기로 시작한다. `202 {state:"running",job_id,base,head,engine,warnings,error,reason}`, 성공 캐시가 있으면 `200 {state:"ready",…}`. `doc` 은 쿼리로도 받는다. 선택 `pin`(정수, 0.3+)을 주면 그 핀의 변경만 적용한 비교가 되고 상태에 `scope`·`pin`·`source`·`hunks`·`other` 가 더해진다(§핀 단위 변경 보기). 선택 `base`(0.4.19+)를 주면 두 커밋 사이의 비교다(§두 커밋 사이). 그 밖의 필드가 있거나 `pin` 이 정수가 아니면 `400` |
| `GET` | `/api/revision-build?doc=<키>&commit=<전체 커밋 ID>[&pin=<번호>\|&base=<전체 커밋 ID>]` | 같은 상태 스키마를 조회한다. `state` 는 `idle`(미실행·만료), `running`, `ready`, `error`. `error` 는 설명, `reason` 은 오류 분류다. 매번 현재 문서의 이력 창을 다시 확인한다 |
| `GET` | `/api/revision-pdf?doc=<키>&commit=<전체 커밋 ID>[&pin=<번호>\|&base=<전체 커밋 ID>]` | 성공한 같은 비교의 PDF(`Cache-Control: private, max-age=600`). 미완성·실패·만료는 `404` 이며 현재 원고 PDF로 대체하지 않는다. 현재 쪽·SyncTeX·핀 좌표와 무관한 열람 전용 결과다 |

실행 조건과 캐시는 아래 §비교 PDF 실행과 캐시에, 두 커밋 사이의 비교는 §두 커밋 사이에, 핀 하나의 변경만 가르는 규칙은 §핀 단위 변경 보기에 있다.

### 두 커밋 사이

변경 보기의 세 경로(`/api/revision-diff`, `/api/revision-build`, `/api/revision-pdf`)는 `commit` 옆에 선택 `base`(0.4.19+)를 받는다. `commit` 은 비교의 새 쪽, `base` 는 옛 쪽이다. 결정의 경위는 [ADR-0014](../adr/0014-two-commit-comparison.md)다. 두 쪽의 원문을 주는 `/api/revision-source` 도 같은 `base` 를 아래 규칙 그대로 받아, 소스 diff가 비교하는 그 두 쪽을 준다(§변경 보기와 비교 PDF).

`base` 가 없는 요청(쿼리의 빈 `base=` 포함)은 0.4.18에서 성공하던 요청이면 같은 답을 받는다. diff·상태·PDF 바이트는 그대로이고, `tests/data/revision_snapshot.json`(`base` 이전 코드 03c5b0e로 기록, 그 뒤 0.4.18까지 `revisions/` 는 바뀌지 않았다)이 대조한다. 바뀐 것은 아래뿐이며 더하기거나 거절이 답으로 바뀐 것이다. 병합이 섞인 이력에서 답이 달라질 수 있는 경우는 그 행에 적는다.

| 바뀐 것 | 0.4.18 | 지금 | 왜 호환인가 |
| --- | --- | --- | --- |
| `GET /api/revisions`(쪽 매개변수 없음)의 행 | 날짜 순서 최근 12개, `{id,date,subject}` | 이력 창의 첫 12행(조상 관계 순서), 행마다 `author`·`time`·`parents` 를 더한다 | 필드는 더하기만 했다. 선형 이력이나 날짜가 조상 관계를 따르는 이력에서는 같은 12개가 같은 순서다. 병합한 곁가지의 날짜가 앞뒤로 섞이면 12개와 그 순서가 달라질 수 있다. 이 순서를 계약으로 읽는 경로(SKILL·`pins.md`)는 없다 |
| 단일 커밋 요청이 이름 붙일 수 있는 커밋 | 최근 12개(그 밖은 `404 commit_not_recent`) | 이력 창 500개와 목록에 없는 병합(아래) | 13–500번째 커밋과 조건에 맞는 병합은 `404` 대신 `200`(첫 커밋의 비교 PDF는 `422 no_parent`)이다. 거절이 답으로 바뀌었을 뿐 이미 답하던 요청은 그대로다. 뷰어는 `404` 를 오류 문장으로만 보이고, 에이전트 흐름(SKILL)은 이 경로를 쓰지 않는다 |
| `commit` 없이 `pin` 만 보낸 `/api/revision-diff` | `400 bad_commit` | 핀의 `close_ref` 가 가리키는 커밋의 답, 찾지 못하면 `404 commit_not_recent` | 거절이 답으로 바뀌었다. 빈 `commit=` 을 적은 요청은 그대로 `400` 이다. 이전 서버에서 `400` 을 받은 뷰어는 읽어 온 행만으로 커밋을 고른다 |
| 핀의 `close_ref` 를 찾는 커밋 | 날짜 순서 최근 12개 | 해시는 이력 창 전체(500), 없으면 목록에 없는 병합. PR 번호는 창의 첫 12행과, 그 12행의 커밋을 가져온 목록에 없는 병합 | 목록·쪽 답·뷰어의 커밋 고르기와 한 집합이 되게 했다. 해시는 커밋 하나를 가리키므로 창 어디서든 찾는다. 오래된 날짜의 곁가지가 늦게 병합되어 첫 12행을 채워도 해시로 닫은 핀은 그 커밋을 찾는다. PR 번호(`#N`)는 더 깊은 곳에서는 다른 PR일 수 있어 첫 12행과 그 행을 가져온 병합에서만 찾는다. 0.4.18이 찾던 해시의 답은 그대로다. PR 번호의 답은 두 경우에 달라진다. 하나는 이 표의 첫 항목처럼 12개의 구성이나 순서가 다를 때이고, 다른 하나는 번호를 언급하기만 한 제목이 그 PR의 머지보다 새로울 때다. 뒤의 경우 지금은 그 PR의 머지를 고른다 |
| `POST /api/revision-build` 본문의 `base` | 어떤 값이든 `400 unknown_fields` | 전체 커밋 ID 문자열이면 범위, `null`·`""`·그 밖은 `400 bad_commit` | 전에 받던 본문은 없었다. 본문에 `base` 를 적으면 언제나 범위이고, 없는 것으로 읽지 않는다 |


- **이력 창.** 커밋을 이름 붙이는 모든 경로는 한 목록을 읽는다. 이 문서의 경로 한정 이력 가운데 최근 500개(`REVISION_HISTORY_MAX`)를 조상 관계 순서(`git log -500 --topo-order`)로 읽은 것이다(`revisions/window_service.py` 의 `revision_window`). 행 하나는 git이 커밋 하나에 대해 낸 출력으로만 만든다. 출력을 바이트로 읽어 커밋 메시지가 가질 수 없는 NUL에서 나누고, 커밋 ID가 온전한 것만 행이 된다. 전체 커밋 ID는 소문자 16진 40자리(SHA-1)이고, `--object-format=sha256` 으로 만든 저장소에서는 64자리다. 요청의 `commit`·`base`·`before` 도 같은 모양만 받는다. 제목이나 작성자 이름에 든 줄바꿈 문자는 행을 만들거나 끊지 않는다. UTF-8이 아닌 바이트는 `U+FFFD` 로 바꾸므로, 옛 인코딩의 커밋이 하나 있어도 목록이 열린다. 제목과 작성자 이름은 git이 먼저 정해진 폭으로 자른다. 폭이 없는 글자나 UTF-8이 아닌 바이트가 든 글은 git이 자르지 않아서, 그런 글이 읽기 한도(`HISTORY_ROWS_MAX`)를 넘기면 제목과 작성자 이름을 빼고 다시 읽는다. 이때 행의 `subject` 와 `author` 는 빈 문자열이고, 목록에 드는 커밋은 그대로다. `GET /api/revisions` 의 목록과 쪽 답은 이 목록의 행이고, 요청의 `commit` 은 이 목록의 커밋이어야 한다(병합 하나를 볼 때의 예외는 아래 **목록에 없는 병합**). `base` 는 이 목록의 커밋이거나 그 첫 부모다(그 커밋부터의 범위를 보내려면 첫 부모가 필요한데, 그 부모가 원고를 건드리지 않았으면 목록에 없다). 그 밖은 `404 commit_not_recent` 다. 다만 `base` 가 이 문서의 커밋(원고를 바꿨고 HEAD의 조상)인데 목록보다 오래됐으면 `404 base_too_old` 다. 커밋이 이 문서의 이력에 있는지만 말하고 그 내용은 읽지 않는다. 뷰어는 이것으로 오래된 기록과 사라진 기록을 가른다. 임의 SHA의 내용은 읽지 않는다. 핀의 `close_ref` 는 해시면 이 목록 전체에서, PR 번호면 첫 12행에서 찾는다(`ref_commit`). 목록이 답하지 못하면 목록에 없는 병합에서도 찾는다(`referenced_commit`). 뷰어도 같은 규칙으로 핀의 커밋을 고르고(`matchRevision`), 해시가 읽어 온 행에 없으면 다음 쪽을 더 읽으며, 그래도 없으면 서버에 묻는다(`/api/revision-diff?pin=`). 줄로 고르는 마지막 단계("이 줄을 바꾼 가장 최근 커밋")는 첫 12행에서만 고른다. 서버는 이 목록을 실행마다 HEAD별로 한 번 읽어 둔다(`WindowCache`). 비교 PDF 상태를 1초마다 물어도 HEAD가 그대로면 이력을 다시 걷지 않는다.
- **읽지 못한 이력.** git이 이력을 내지 못한 것을 커밋이 없는 것으로 답하지 않는다. `GET /api/revisions` 는 `{available:false,revisions:[],reason}` 이고, 커밋을 이름 붙인 `/api/revision-diff`·`/api/revision-source`·`/api/revision-asset` 과 비교 PDF의 경로는 `404 diff_unreadable` 로 거절하면서 `error` 문장으로 까닭을 말한다. git은 모르는 커밋과 읽지 못한 커밋을 같은 오류로 끝낸다. 그래서 git이 조용히 아니라고 답했거나 이력을 끝까지 읽었을 때만 없다고 답한다(`is_ancestor`). 읽지 못한 결과는 기억하지 않으므로 저장소를 고치면 다음 요청이 읽는다. 끝이 잘린 클론의 목록과 잘렸는지 확인하지 못한 목록도 기억하지 않아서, `git fetch --unshallow` 뒤의 요청은 온전한 이력을 준다. 커밋이 하나도 없는 저장소는 실패가 아니라서 `reason` 이 없다.

  | `reason` | 뜻 | 고치는 법 |
  | --- | --- | --- |
  | `repository_unreadable` | git이 저장소를 열지 않는다. 폴더의 소유자가 다르거나(`safe.directory`), 설정 파일이 깨졌거나, 연결된 워크트리·서브모듈의 본체가 없거나, git이 실행되지 않는다 | 서버의 계정으로 그 폴더에서 `git status` 를 돌리면 까닭이 나온다 |
  | `history_unreadable` | 이력의 커밋이나 폴더 객체가 없거나 깨졌다 | `git fsck` 로 찾고, 온전한 클론에서 다시 받는다 |
  | `history_not_fetched` | 부분 클론(`--filter=tree:0`)이라 지난 커밋의 폴더가 없다. HTTP 읽기는 객체를 받아 오지 않는다([build-sync.md](build-sync.md) §git 프로세스) | `git fetch --refetch --filter=blob:none` 이나 보통 클론 |
  | `history_timeout` | git이 30초 안에 이력을 다 걷지 못했다 | `git commit-graph write --reachable --changed-paths` |
- **목록에 없는 병합.** `git log -- <경로>` 는 이 문서의 파일이 한쪽 부모와 같은 병합을 빼고 병합된 커밋만 낸다. PR을 머지 커밋으로 합쳤고 그사이 `main` 이 이 문서를 건드리지 않았으면 늘 그렇다. 목록에는 이런 병합을 더하지 않는다. 다만 요청이 `base` 없이 그 병합 하나를 이름 붙이면 첫 부모와 비교해 답한다(`merged_source`; 커밋 diff·`/api/revision-source`·비교 PDF, [ADR-0084](../adr/0084-read-merges-the-list-leaves-out.md#결정)). 그러려면 병합이 HEAD의 조상이고, 이 문서의 파일이 첫 부모와 다르고, 이 문서의 글을 만든 커밋이 병합 쪽과 첫 부모 쪽 모두 이력 창에 있어야 한다(첫 부모에 문서가 없었으면 병합 쪽만 본다). `main` 의 수정을 버리고 토픽의 파일을 통째로 고른 병합은 그래서 거절한다. 버린 수정은 목록에 없는데 옛 쪽 글로 읽히기 때문이다. 둘째 이후 부모가 HEAD의 첫 부모 줄에 있는 병합(`main` 을 토픽 브랜치에 합친 병합)은 `main` 에 가져온 것이 없으므로 뺀다. `commit` 은 병합 커밋 자신의 전체 ID여야 한다. 그 커밋에 붙인 주석 태그의 해시는 받지 않는다. 이 조건에 맞지 않는 병합은 다른 커밋처럼 `404 commit_not_recent` 다. 비교 PDF에는 조건이 하나 더 있다(`folder_in_history`). PDF는 첫 부모와 병합의 빌드 루트 폴더를 통째로 빌드하고 원고는 그 안의 파일을 이름과 확장자에 상관없이 `\input` 할 수 있는데, 앞의 조건은 이력이 보는 확장자의 글만 본다. 그래서 두 폴더의 파일이 저마다 창의 커밋이나 그 첫 부모, 또는 HEAD의 같은 폴더에 같은 내용으로 있어야 한다. 하나라도 없으면 비교 PDF 요청만 `404 commit_not_recent` 이고 커밋 diff는 그대로 답한다. 그림 파일(`REVISION_NAMED_FILES`)은 목록의 커밋을 볼 때처럼 그대로 쓰고, 점으로 시작하는 이름 아래의 파일은 비교 스냅숏에 들지 않으므로 둘 다 이 조건에서 뺀다. 범위의 두 끝은 목록의 규칙 그대로다. 이 판정과 `close_ref` 로 찾은 커밋(못 찾았다는 답도)은 이력 창과 함께 HEAD마다 기억하므로 상태를 되풀이해 물어도 이력을 다시 걷지 않는다(`WindowCache.answer`). 판정은 그 창을 읽은 HEAD를 기준으로 한다. 판정하는 사이 HEAD가 다른 커밋으로 옮겨져도 그 커밋의 답이 이 창에 남지 않는다. git이 답하지 못한 것은 기억하지 않는다. 그때 커밋 diff(`pin` 만 보낸 것도)·`/api/revision-source`·비교 PDF 요청은 커밋이 이력에 없다고 하지 않고 `404 diff_unreadable` 로 답한다. 뒤의 둘은 목록의 커밋이라도 부모를 읽지 못하면 같다. 첫 부모 줄로 가리는 규칙에는 한계가 둘 있다. `main` 이 토픽 브랜치로 fast-forward 되어 앞선 PR의 토픽 커밋이 HEAD의 첫 부모 줄에 들면 그 PR의 정당한 병합을 거절한다. `main` 을 토픽에 합친 병합으로 `main` 이 fast-forward 되면 그 병합을 받아, 토픽이 아니라 옛 `main` 이 가져온 변경을 보인다.
- **옛 쪽.** `base` 가 `commit` 의 조상이면(같은 커밋 포함) `base` 를 쓴다. `base` 가 `commit` 의 자손이면 `422 base_after_head` 이고 서버는 두 끝을 뒤집지 않는다. 둘 다 아니면(곁가지) `git merge-base` 를 옛 쪽으로 쓰고 답에 `merge_base` 로 적는다(GitHub의 세 점 비교와 같다). 공통 조상이 없으면 `422 no_merge_base` 다. 병합 기준은 요청이 이름 붙이지 않은 커밋이므로, 그 글이 이 문서의 이력에 있을 때만 옛 쪽이 된다(`old_side_text`, [ADR-0089](../adr/0089-merge-base-text-in-history.md#결정)). 요청의 `base` 가 될 수 있는 커밋이거나, 이력에 있는 커밋이거나, 거기 있는 문서의 파일이 저마다 이력에 있는 커밋의 파일과 바이트까지 같아야 한다. 문서의 파일이 없는 커밋은 보일 글이 없으므로 그대로 쓴다. 여기서 이력은 최근 500개로 자르지 않은 전체다. 그래서 오래전에 갈라진 두 브랜치도 비교한다. 두 갈래가 저마다 병합하며 버린 수정은 `git log -- <경로>` 가 내지 않으므로, 병합 기준의 글이 그런 수정이면 `404 commit_not_recent` 다. 스쿼시 머지나 되돌림처럼 커밋은 이력에 없어도 글이 이력의 글과 같으면 비교한다. 비교 PDF는 앞의 두 조건에 맞지 않는 병합 기준이면 목록에 없는 병합처럼 폴더도 본다(`folder_in_history`). 병합 기준의 빌드 루트 폴더에 있는 파일이 저마다 창의 커밋이나 그 첫 부모, HEAD의 같은 폴더, 또는 그 폴더의 이력(`git log -- <폴더>`)에 있는 커밋에 같은 내용으로 있어야 하고, 아니면 PDF만 `404 commit_not_recent` 다. git이 답하지 못하면 `diff_unreadable` 이고 그 결과는 기억하지 않는다.
- **`pin` 과 함께 쓰지 않는다.** 핀 단위 보기(§핀 단위 변경 보기)는 한 커밋의 줄 번호에 묶여 있어 `pin` 과 `base` 를 함께 주면 `400 pin_with_base` 다.

소스 diff(`GET /api/revision-diff?…&base=`)의 답은 `{id,diff,truncated}` 에 아래를 더한다. 이름 바꾸기는 범위에서만 짝짓고(`git diff -M`), 단일 커밋 diff는 지금처럼 `--no-renames` 다. diff는 단일 커밋처럼 256 KiB에서 자른다.

| 필드 | 뜻 |
| --- | --- |
| `base` | 실제로 쓴 옛 쪽 SHA(병합 기준을 썼으면 그 SHA) |
| `merge_base` | 병합 기준을 썼을 때만. 그 SHA |
| `commits` | 옛 쪽 → `commit` 사이의 이 문서 커밋 수 |
| `commit_ids` | 그 커밋들(조상 관계 순서, 최대 500개). 뷰어는 목록에서 이 커밋을 칠한다 |
| `files` | `[{path,old_path?,add,del}]`. `git diff --numstat -z -M` 의 순서. `old_path` 는 이름 바꾸기에만, `add`·`del` 은 바뀐 줄 수(바이너리는 `null`). diff가 잘려도 다 실린다 |

`base == commit` 이면 빈 diff, `commits:0`, `commit_ids:[]`, `files:[]` 다.

비교 PDF는 옛 쪽 스냅숏과 `commit` 스냅숏을 비교한다(§비교 PDF 실행과 캐시의 같은 파이프라인). 상태 응답의 `base` 는 실제 옛 쪽이고, 병합 기준을 썼으면 `merge_base` 가 붙는다. `merge_base` 는 요청마다의 필드라 상태 파일에 저장하지 않는다. `base == commit` 이면 만들 것이 없으므로 `422 empty_range` 다. 첫 부모가 없는 `commit` 도 `base` 가 있으면 `no_parent` 가 아니다. 범위의 거절 넷(`base_after_head`·`no_merge_base`·`empty_range`·`base_too_old`)은 `revisions/answer.py` 의 표 `RANGE_REJECTIONS` 가 상태·문장·`reason` 을 정한다.

그림 문서는 `/api/revision-diff` 가 위 범위의 diff를 준다(스크립트·지도의 텍스트 diff, PDF는 바이너리 한 줄). 그림 문서에는 비교 PDF가 없다. 그래서 `/api/revision-build`·`/api/revision-pdf` 는 이력이 없는 문서처럼 `404 commit_not_recent` 이고, git이나 latexdiff를 부르지 않는다. 비교는 뷰어가 `overlay` 의 두 빌드를 겹쳐 보인다.

**Markdown 그림 이력.** `/api/revisions`, `/api/revision-source`, `/api/revision-diff`에 `images=1`을 붙이면 Markdown의 원문 이력에 최근 Git 커밋 100개에서 찾은 그림 변경을 합친다. 첫 부모와 원문이 같고 이 원고가 참조한 그림 파일을 고친 행에는 `images_only:true`가 붙는다. 그 커밋의 원문을 만든 커밋이 원문 이력 창에 있을 때만 행이 된다. 그림 변경을 열면 그 커밋의 원문도 보이기 때문이다. 병합이 버린 원문 곁에서 그림만 바꾼 커밋은 목록에 없고, `commit`이나 `base`로 이름 붙여도 `404`다. 범위와 양끝도 이 이력에서 검사한다. 소스 diff에는 계속 원문 한 파일만 들어간다. Git 읽기나 참조 한도 때문에 이력이 일부 빠질 수 있으면 목록에 `images_limited:true`를 준다. 까닭이 Git 읽기이면(실패했거나, 출력이나 시간 한도에서 끊겼으면) 목록에 없는 커밋이 그림 변경일 수 있다. 그래서 요청이 이름 붙인 커밋(`commit`·`base`·`before`)과 핀의 `close_ref` 를 찾지 못했을 때 `commit_not_recent` 가 아니라 `404 diff_unreadable` 로 답한다(`pictures_unread`).

`revision-source`의 각 판에는 `images:[{ref,line,path,oid,status}]`를 더한다. 순번과 원문 줄은 1부터 세고, 경로는 원고 트리 기준이며 객체 ID는 없으면 `null`이다. 상태는 `ok`·`file_not_found`·`asset_too_large`·`asset_unreadable`이다. `asset_unreadable` 은 그 판의 그림을 git이 읽지 못한 것이고, 부분 클론이라 내용을 받아 두지 않은 그림도 그렇다. 한 줄의 정적 상대 경로 그림 표기만 확인한다. 코드·주석·HTML·참조식 등 문맥이 모호하면 제외한다. 판마다 경로 64개와 등장 1,024곳까지이며 한도에 걸린 판은 `images_limited:true`로 표시한다.

`revision-asset`은 접근 권한과 이력 양끝을 확인하고 그 판의 원문에서 순번을 다시 푼다. 경로나 객체 ID를 받지 않는다. 잘못되거나 중복된 선택자는 400, 해당 판이나 참조가 없으면 404다. 판의 원문이나 그림을 git이 읽지 못했으면 `404 diff_unreadable` 이다. 등록 원고 트리와 같은 Git 저장소 안의 일반 파일만 받는다. 실제 바이트를 줄 때 형식·시그니처·용량·화소를 확인한다. 현재 파일로 대신하지 않는다.

Markdown 문서도 `/api/revision-diff` 가 그 파일의 diff를 주고, `&pin=` 의 핀 단위 hunk(§핀 단위 변경 보기)도 같다. 핀의 줄 번호와 git의 줄 번호가 외톨이 CR에서 갈라져도 맞춰 고른다. 비교 PDF는 LaTeX 문서에만 있으므로 `/api/revision-build`·`/api/revision-pdf` 는 그림 문서처럼 `404 commit_not_recent` 이다. 대신 `/api/revision-source` 가 그 파일의 두 쪽을 주고 뷰어가 두 판을 그려 비교한다. 이 경로는 텍스트 문서에도 답하지만 뷰어는 쓰지 않는다. 다른 문서에는 `404 commit_not_recent` 다.

**HWP·Word 문서의 변경.** Git에는 이 파일이 바이너리다. 그래서 `/api/revision-diff` 는 두 쪽의 파일을 Git에서 읽어 문단을 꺼내고, 문단 하나를 한 줄로 삼아 비교한다(`revisions/paragraph_service.py`·`platform/line_diff.py`, [ADR-0091](../adr/0091-paragraph-changes.md)). `diff` 는 git의 unified diff와 같은 모양이고 줄 N은 문단 N이다. 문단 안의 줄바꿈·탭·폼 피드·U+2028은 빈칸이 되어 있으므로 문단은 언제나 한 줄이다. 핀의 `scope`(§핀 단위 변경 보기), 범위, 256 KiB 한도, 거절은 텍스트 문서와 같다. 범위의 `files` 에서 `add`·`del` 은 문단 수다. `.gitattributes` 의 `textconv` 나 외부 diff는 실행하지 않는다. 임시 파일도 쓰지 않는다(§GET의 영속 무효과).

비교할 글이 없으면 `diff` 가 비고, 까닭이 한 필드로 붙는다. 다른 문서 종류의 답에는 없는 필드다.

| 필드 | 뜻 | 예 |
| --- | --- | --- |
| `format_only` | `true`. 두 쪽의 문단이 모두 같고 파일은 다르다. 서식, 그림, 표 모양처럼 문단에 없는 것만 바뀌었다 | `{"id":"9b19…","diff":"","truncated":false,"format_only":true}` |
| `unread` | 문단을 읽지 못한 쪽과 그 까닭. 읽은 쪽은 적지 않는다 | `{"id":"8f83…","diff":"","truncated":false,"unread":{"new":{"reason":"document_password"}}}` |

`unread` 의 `old`·`new` 는 `{reason}` 이고, `reason` 은 다음 가운데 하나다.

| `reason` | 뜻 |
| --- | --- |
| `document_password` | 암호가 걸린 HWP·HWPX·DOCX |
| `document_password_or_old` | 이름은 `.docx` 인데 암호가 걸렸거나 Word 97–2003 형식이다. 둘은 겉으로 가를 수 없다 |
| `document_distribution` | 배포용으로 저장한 HWP |
| `document_damaged` | 파일이 손상됐거나 그 형식이 아니다 |
| `source_too_large` | 파일이 256 MiB를 넘거나(`bytes`·`limit` 함께), 풀어낸 글이나 문단이 읽기 한도를 넘는다(`reason` 만) |
| `not_a_file` | 그 커밋에서 심링크나 하위 저장소, 폴더다 |
| `source_unreadable` | git이 읽지 못했다. 부분 클론에 없는 내용은 받아 오지 않는다 |

한쪽을 읽지 못한 범위의 `files` 는 `add`·`del` 이 `null` 이다. 읽지 못했거나 `format_only` 인 커밋에서 핀의 `scope` 는 `mode:"commit"`, `source:"none"` 이다. 커밋이 만들거나 지운 문서는 문단 모두가 더하거나 지운 줄이다. 두 파일을 읽는 일은 핀 범위 계산과 같은 자리 둘(`SCOPE_SLOTS`)에서 돌고, 60초 안에 자리가 나지 않으면 diff를 읽지 못했다는 답이다.

### 핀 읽기

| 메서드 | 경로 | 설명 |
| --- | --- | --- |
| `GET` | `/api/pins` | 열린 핀 목록(JSON). 레코드마다 `rev`, `rel`(§겹친 핀과 덧붙이기), `est`(불리언, [build-sync.md](build-sync.md) §위치 추정 (`est`)), `state`(§검토 대기)가 채워진다. `rel`·`est`·`state` 는 계산 필드라 저장하지 않는다. `el` 이 있는 그림 핀에는 `mark`·`mark_page`·`el_sync` 도 붙는다(§그림 문서의 pick·핀). 같은 대상에 더 새 판정 핀이 있는 판정 핀에는 `fyi` 다음에 `superseded_by` 가 붙는다(§판정 핀 읽기). LaTeX 빌드가 찍는 문서의 줄 핀에는 그 줄 범위가 화면 빌드의 PDF에서 차지하는 영역 `boxes` 가 그 뒤에 붙는다(§줄 핀의 상자 (`boxes`)). 상자를 구하지 못한 핀에는 그 필드가 없다. 연결이 켜진 번역 짝의 문서에 있는 줄 핀에는 `boxes` 다음에 짝 문서의 자리 `pair` 가 붙는다(§핀의 `pair`). 제안 수정이 있는 핀에는 맨 끝에 `suggest_state` 가 붙는다(§제안 수정 (`suggest`)). 저장된 숫자에 NaN·Infinity 가 있으면 응답에서 `null` 이다. `frac`·`el.frac` 은 필드 전체가 그렇다(§핀 레코드 스키마). `?all=1` 이면 닫힌 핀까지 준다. 위치와 `rev`는 저장된 값만 주며 재동기화하거나 저장하지 않는다 |
| `GET` | `/api/pins/{id}` | 핀 한 건 `{pin}`. `GET /api/pins?all=1` 의 한 항목과 같은 모양이다(스레드 전부와 계산 필드 포함). 없으면 `404` |
| `GET` | `/api/pins/dropped` | 휴지통 → `{dropped: [...]}`. 잠금 아래 원본과 휴지통을 함께 읽고, `dropped_at` 순으로 유효한 휴지통 항목만 낸다(쓰기 부작용 없음). 살아 있는 원본과 번호가 겹치거나 30일(`TRASH_DAYS`)이 지난 항목은 싣지 않는다(§휴지통). 계산 필드는 `expires_ts`(지워질 시각, epoch 초, 0.2.2+) 하나다. 뷰어의 휴지통이 이것을 쓴다. 열린 목록에서 사라진 핀이 완료인지 삭제인지 가르는 알림도 이것을 쓴다([build-sync.md](build-sync.md) §자동 동기화 (가벼운 meta 폴링)) |
| `GET` | `/pins.md` | 원격 에이전트 진입점. `<state_dir>/pins.md` 와 같은 내용을 `text/markdown; charset=utf-8` 로 낸다. `GET /api/pins`와 같은 저장 레코드에서 렌더한다. HTTP와 디스크 모두 원고 수정 뒤 검사 간격(2초) + 유지 실행 시간만큼 늦을 수 있다. 느린 실행·실패에는 더 늦는다. 안내 줄의 base URL만 요청 `Host` 에 맞춘다. `Host` 가 `*.ts.net` 이면 `https://<Host 그대로>`, `--public-host` 이름이면 `https://<이름>[:<포트>]`, 루프백이면 기존 `http://127.0.0.1:<port>` 다. 디스크의 `<state_dir>/pins.md` 는 항상 루프백 base다. Host·Origin 검사는 다른 `GET` 과 같다 — §원격 에이전트 진입점 (`GET /pins.md`) |
| `GET` | `/api/snippet?file=&lo=&hi=` | 원문 줄 스니펫(80줄 캡). `&levels=1` 이면 그 범위를 기준으로 한 범위 사다리도 준다(그림 문서에 대한 요청이거나 빌드하는 문서의 `.bib` 파일이면 `raw` 단계 하나. §그림 문서의 pick·핀). `&levels=1` 에 `&boxes=1` 을 함께 보내면 LaTeX 빌드가 찍는 문서의 단계마다 그 단계의 줄이 PDF에서 차지하는 영역 `boxes` 가 붙고, 답에 그 상자를 잰 빌드 `boxes_build` 가 붙는다. 상자는 **달라고 해야 온다** — 플래그가 없으면 서버가 재지 않고 `boxes_build` 도 없다(§줄 핀의 상자 (`boxes`)). `&text=1` 이면 범위가 80줄 이하일 때 번호 없는 원문 `text` 를 더한다. 제안 수정의 `base` 로 보낼 글이다(§제안 수정 (`suggest`)). 답의 마지막 필드 `src_mtime` 은 이 줄들을 읽은 파일의 판이다(§고른 판 (`src_mtime`)). 원고 트리 밖(점으로 시작하는 이름 아래와 원고 안에 둔 상태 폴더 포함, §요청 형식과 경계)이거나 범위가 틀리면 `400`. 보기 전용 문서면 `400` |
| `GET` | `/api/overlaps?file=&lo=&hi=` | 그 범위(저장 전 선택)와 열린 핀의 겹침 `{overlaps}`. 뷰어는 쓰지 않고(§겹친 핀과 덧붙이기), 에이전트 호환용으로 남긴다 |

### 핀 만들기와 상태 바꾸기

| 메서드 | 경로 | 설명 |
| --- | --- | --- |
| `POST` | `/api/pick` | 드래그 좌표를 원문 위치로 되짚는다. `score` 는 0~1 이고, 잴 낱말이 없으면(그림 위, 모두 흔한 낱말) `null` 이다. `levels` 의 단계마다 자기 범위의 `score` 가 있고, 답의 `score` 는 기본 단계의 값이다. 입력은 `page`, `x0`, `y0`, `x1`, `y1` 이다. 좌표는 쪽의 왼쪽 위에서 잰 PDF 포인트(1/72인치, `/api/meta` 의 `pt_w`·`pt_h` 와 같은 단위)다. 선택 `frac` 은 쪽 대비 비율 숫자 4개 목록 `[x, y, w, h]` 이고, 다른 모양이면 `400`. 선택 `pdf_build` 는 드래그할 때 화면의 빌드 id이며, 그 빌드의 PDF로 되짚는다. 그 빌드가 이미 지워졌으면 `200 {error, pdf_build_gone:true}`, 모양이 틀리면 `400`. 답의 줄 번호(`lo`·`hi`·`raw_lo`·`raw_hi`·`levels`)는 어느 빌드로 되짚었든 **지금 원문**의 줄이다. 그 빌드 뒤에 원고가 고쳐졌으면 서버가 SyncTeX의 범위를 지금 원문으로 옮기고, 드래그한 글이 원문에서 사라졌으면 `200 {error, reason:"no_source_here"}` 이거나 글자 경로의 답(`via:"text"`)이다. `warn` 의 낡은 PDF 문장은 옮긴 범위가 그대로 서 있지 않을 때만 붙는다([domain.md](domain.md) §낡은 PDF와 원고의 어긋남). 응답은 `{file, name, page, lo, hi, raw_lo, raw_hi, kind, via, score, warn, snippet, frac, levels, default_level, n_lines, quote, overlaps, pdf_build, src_mtime}`. `src_mtime` 은 줄 번호를 센 파일의 판이고, 줄이 없는 영역 답에는 없다(§고른 판 (`src_mtime`)). `quote` 는 선택 영역 글자를 공백 정규화해 160자까지 자른 것이다(넘으면 159자 + `…`, 보기 전용 PDF 의 영역 글자와 같은 길이). 뷰어가 이 글자를 한 줄로 보이고 툴팁과 펼침에 전부 보이므로 그 줄의 가장 넓은 폭보다 길게 둔다([viewer.md](viewer.md) §패널 정리). `overlaps` 는 같은 파일의 열린 핀과의 겹침이다(§겹친 핀과 덧붙이기). 입력 오류는 `400`, 되짚기 실패는 `200 {error}`. `levels` 의 기본 단계 하나에는 그 범위가 PDF에서 차지하는 영역 `boxes` 가 붙는다(§줄 핀의 상자 (`boxes`)). `levels`·`via`·`score` 의 뜻은 [domain.md](domain.md) §범위 사다리와 §역변환이 두 경로인 이유. 참고문헌 항목 하나로 가려진 드래그는 `via:"bib"` 로 `.bib` 의 줄을 답하고, `score` 는 `null`, `levels` 는 `raw` 하나이며 `boxes` 는 없다([domain.md](domain.md) §참고문헌 항목). 그림 문서의 답은 §그림 문서의 pick·핀 |
| `POST` | `/api/pin` | 새 핀 추가 → `{id}`. 선택 `src_mtime` 은 줄 번호를 센 파일의 판이다. 그 뒤에 파일이 바뀌었으면 고른 글이 옮겨 간 줄에 저장하고 `{id, moved:{lo,hi}}` 로 답하며, 그 글을 찾지 못하면 아무것도 쓰지 않고 `409 source_changed` 다(§고른 판 (`src_mtime`)). 같은 멱등 키(`idem`)를 가진 핀이 이미 있으면 아무것도 쓰지 않고 `{id, replay:true}` 다(§멱등 키 (`idem`)). 저장 필드 화이트리스트는 `file, name, page, lo, hi, raw_lo, raw_hi, kind, via, score, fill, rival, frac, note, scope, quote, pdf_build, el, suggest, verdict`. `el` 은 그림 문서에서만 저장한다(§그림 문서의 pick·핀). `suggest` 는 LaTeX·Typst·HWP·Word·Markdown·텍스트 문서의 줄 핀만 받고, 저장하기 전에 원문과 대조한다(§제안 수정 (`suggest`)). `verdict` 는 그 문서가 선언한 판정 낱말 하나이고, 사람만 보낸다(§판정 핀 (`verdict`)). 선택으로 `kind_req`(§스레드 (답글)), `mentions`(힌트), `assignee`(담당, §@태그·사람·이벤트)를 받는다. `pdf_build` 를 안 보내면(에이전트 `curl`) 지금 빌드로 찍는다. Markdown·텍스트 문서는 `page`·`frac`·`pdf_build` 를 저장하지 않는다(§Markdown 문서의 핀, §텍스트 문서의 핀). 선택 `idem` 은 다시 보내도 핀이 하나만 생기게 하는 멱등 키다. 형식이 틀리면 다른 필드보다 먼저 `400 bad_idem` 이다. `{idem, replay_only: true}` 는 아무것도 만들지 않고 그 키의 핀이 있는지만 답한다(`200 {id, replay:true}` 또는 `409 idem_unknown`, §멱등 키 (`idem`)) |
| `POST` | `/api/pins/{id}/edit` | 제자리 수정 — §핀 수정 (`/api/pins/{id}/edit`) |
| `POST` | `/api/pins/{id}/close` | 핀 한 건을 닫는다(`done: true`, `closed_by`). 에이전트가 닫으면 검토 대기(`review: true`), 사람이 닫으면 완료다 — §검토 대기. 선택 본문 `{"reply", "ref", "changes", "review", "base_rev"}` — §닫을 때 사유 남기기. 레코드는 남는다. `<state_dir>/pins.md` 에서는 열린 표에서 빠지고 머리줄 건수로만 남는다(§pins.md 형식). 응답은 `{ok, pin, state, publication?}`. 그 id가 없으면 `200 {"ok": false, "pin": null}` 이다(reopen도 같다). **이미 닫힌 핀을 다시 닫으면 `{ok: true, pin}` 을 그대로 돌려주고 아무 필드도 바꾸지 않는다.** `rev` 도 그대로다(규칙은 [domain.md](domain.md) §전이에 딸린 규칙) |
| `POST` | `/api/pins/{id}/reopen` | 닫은 핀을 되돌린다(`reopened_by`). `close_reply`·`close_ref`·`changes`·`review`·`confirmed_*` 가 있었으면 지운다. 다시 닫을 때 새로 남기기 위해서다. 선택 본문 `{"reason", "base_rev"}`을 받는다. `reason`은 스레드에 남고 `base_rev`가 달라졌으면 `409 conflict`로 답한다(§검토 대기). 성공 응답은 `{ok, pin, state}`다. 이미 열린 핀이면 같은 응답으로 지금 핀을 돌려주고 아무 필드도 바꾸지 않으며 `reason`은 버린다([domain.md](domain.md) §전이에 딸린 규칙). 뷰어에는 [다시 열기] 버튼이 없고 사람의 답글이 규칙으로 다시 연다(§스레드 (답글)). 이 경로는 에이전트와 뷰어의 [완료] 되돌리기가 쓴다 |
| `POST` | `/api/pins/{id}/confirm` | 검토 대기 → 완료. 사람만 누를 수 있다. 에이전트 역할(토큰 포함)이면 `403` 이다. 선택 본문의 `done_at`과 `close_id`는 사람이 본 닫기를 가리킨다. 지금 닫기가 아니면 `409 conflict` 이다 → `{ok, pin, state}` — §검토 대기, §인증 |
| `POST` | `/api/pins/{id}/reply` | 답글 `{"text", "mentions"?, "reopen"?}` → `{ok, pin, msg, state, reopened}`. 닫힌 핀에 사람이 단 답글은 규칙에 따라 핀을 다시 열 수 있다 — §스레드 (답글) |
| `POST` | `/api/pins/{id}/drop` | 핀을 목록에서 빼 휴지통(`pins.dropped.jsonl`)으로 옮긴다(`dropped_by`) → `{ok}`. 없는 id면 `200 {"ok": false}`. 작성자가 아닌 쪽이 지우면 작성자에게 `dropped` 이벤트가 간다(§이벤트). 같은 쓰기에서 30일이 지난 휴지통 항목을 뺀다. 에이전트가 판정 핀을 지우려 하면 `403 verdict_human` 이고 아무것도 쓰지 않는다(§판정 핀의 삭제와 되살리기) |
| `POST` | `/api/pins/{id}/restore` | 삭제한 핀을 같은 id로 되살린다. 서버를 다시 띄운 뒤에도 된다(`restored_by`). 응답은 `200 {ok, pin}`, 휴지통에 없으면(30일이 지난 항목, 지운 적 없거나 이미 되살린 핀 포함) `404`, 휴지통에 있는데 같은 id의 핀도 있으면(삭제나 되살리기를 쓰던 중에 서버가 꺼진 뒤) `409`, 에이전트가 판정 핀을 되살리려 하면 `403 verdict_human` |
| `POST` | `/api/pins/{id}/purge` | 휴지통의 핀을 영구 삭제한다(0.2.2+). **`owner` 역할만**(그 밖은 `403`). 휴지통에 없으면(열린·닫힌 핀 포함) `404` → `{ok, purged: <id>}`. `purged` 감사 이벤트와 서버 로그, `audit.jsonl` 한 줄(§감사 기록 (`audit.jsonl`))을 남긴다. 번호는 다시 쓰이지 않는다 — §휴지통 |
| `POST` | `/api/pins/{id}/claim` | 처리 중 표시를 걸거나, 같은 신원이면 연장한다 — §처리 중 표시 (claim). 선택 본문 `{"eta_min": 1..240, "ttl_min": 1..120, "base_rev": <rev>}`. 시간 값이 정수가 아니거나 1보다 작으면 `400`, 상한을 넘으면 상한으로 깎는다. 응답은 `{ok, pin, ttl_min_applied, eta_min_applied?}`. 다른 신원이 유효한 claim을 쥐고 있으면 `409 {"error":"claimed","claimed_by":{...},"claim_until":...,"eta_ts":...}`. 닫힌 핀이면 `409 {"error":"done","pin":...}`. 없는 id면 `200 {"ok": false}` |
| `POST` | `/api/pins/{id}/unclaim` | 처리 중 표시를 지운다. claim을 건 신원과 무관하다. claim은 잠금이 아니라 표시이기 때문이다 → `{ok, pin}`. 없는 id면 `200 {"ok": false}`. `viewer` 역할은 다른 변경처럼 `403` 이다 |
| `POST` | `/api/clear` | 전체를 아카이브하고 비우는 일괄 리셋이다. **`owner` 역할만** 부를 수 있고(0.2.1+, 그 밖은 `403`), 본문 `{"confirm": "clear all pins"}` 가 있어야 한다(없거나 다르면 `400`). 아카이브 이름은 `pins_<timestamp>.jsonl.bak` 이고, 같은 초에 또 비우면 `pins_<timestamp>-1.jsonl.bak` … 로 이어진다. id 발급 번호는 이어진다. 응답은 `{"ok": true, "cleared": <지운 핀 수>, "archive": "<보관본 이름>"}` 이고, 누가 했는지 `cleared` 이벤트와 서버 로그에 남고, 잘리지 않는 `audit.jsonl` 에도 남는다(§감사 기록 (`audit.jsonl`)). 뷰어는 이 경로를 쓰지 않는다. **에이전트는 쓰지 않는다** |


### 멱등 키 (`idem`)

끊긴 동안 쌓아 둔 핀을 나중에 보내는 뷰어는 답을 잃은 전송이 핀을 썼는지 알 수 없다. 그래서 핀마다 키를 지어 `POST /api/pin` 본문의 `idem` 으로 싣고, 답을 잃으면 같은 키로 다시 보낸다. 서버는 그 키를 가진 핀이 있으면 새로 만들지 않고 그 핀을 알린다.

- **형식.** 16~64자의 문자열이고 글자는 영문자·숫자·`_`·`-` 만 쓴다. 그 밖의 값(빈 글, 15자, 65자, 한글이 든 글, 숫자 같은 문자열 아닌 값)은 `400 {error, reason:"bad_idem"}` 이다. 이 검사는 본문의 다른 필드보다 먼저 하므로, 형식이 틀린 키는 파일을 읽기 전에 거절된다. `null` 과 키가 없는 것은 키 없는 요청이다.
- **다시 보냄.** 이 인스턴스의 핀 가운데 같은 키를 가진 것이 있으면 아무것도 쓰지 않고 `200 {id: <그 핀의 번호>, replay: true}` 로 답한다. 열림·검토 대기·완료와 휴지통에 있는 핀이 모두 해당하고, 문서가 달라도 같다. 번호를 새로 받지 않고, `pins.jsonl`·`pins.md`·`pins_rev`·이벤트·알림이 바뀌지 않는다. 그사이 원고가 바뀌었어도 줄 맞춤을 다시 써 두지 않는다. 저장 트랜잭션 자체를 열지 않기 때문이다. 그 줄 맞춤은 다음 쓰기가 한다. 다시 보낸 본문이 처음과 달라도(메모, 줄, 제안 수정, 판정, 문서) 처음 것이 이긴다. 다시 보낸 본문의 제안 수정·판정은 판단하지 않으므로 그 거절도 나오지 않는다. 다만 본문 필드의 형식 검사(`400`)와 역할 검사는 키를 찾기 전에 한다. 처음 보낸 뒤에 원고·빌드·사람 목록이 바뀌어 생기는 거절(`file_not_found`·`range_outside_file`·`page_out_of_range`·`unknown_assignee`)은 형식 검사가 아니다. 키를 가진 핀이 있으면 이 거절 대신 그 핀을 답한다.
- **처음 보냄.** 그 키를 가진 핀이 없으면 지금처럼 만들고 답도 지금처럼 `{id}` 다(`replay` 없음). 키는 만들 때 핀 레코드의 마지막 필드 `idem` 으로 적는다. 그 뒤의 수정·닫기·삭제·되살리기는 이 필드를 그대로 둔다.
- **동시에 두 번.** 키를 찾는 일과 핀을 만드는 일은 핀 잠금 하나를 쥔 채 잇달아 한다. 키는 저장된 레코드에서 찾고, 없을 때만 그 잠금 안에서 저장 트랜잭션을 연다. 같은 키의 요청 여럿이 한꺼번에 와도 핀은 하나이고, 나머지는 모두 그 핀의 번호를 `replay:true` 로 받는다.
- **키만으로 묻기.** 본문이 `{idem, replay_only: true}` 이면 서버는 아무것도 만들지 않고 그 키의 핀이 있는지만 답한다. 있으면 `200 {id, replay: true}`, 없으면 `409 {error, reason:"idem_unknown"}` 이다. 본문의 다른 필드는 읽지 않는다. 뷰어는 이미 한 번 보낸 레코드를, 자리를 다시 찾기 전에 이것으로 묻는다. 첫 전송이 핀을 만들고 답만 잃었는데 그사이 자리가 사라졌을 수 있기 때문이다(붙잡은 빌드의 만료, 그 줄의 수정). 키가 없거나 형식이 틀리면 `400 bad_idem` 이다 — 키 없이 묻는 것은 뜻이 없어 `null` 도 거절한다. `replay_only` 는 정확히 `true` 일 때만 묻는 요청이고, 그 밖의 값은 무시되어 평범한 핀 추가다. 권한은 핀 추가와 같다(`viewer` 는 `403`).
- **사라지는 키.** 휴지통에서 영구 삭제(`/purge`)한 핀, 30일이 지나 되살릴 수 없는 휴지통 항목, `/api/clear` 가 아카이브한 핀은 키를 갖지 않는다. 그 뒤 같은 키는 새 핀을 만든다.
- **보이지 않는다.** `idem` 은 저장 전용이다. `pins.md`, `GET /api/pins` 의 행, `GET /api/pins/{id}`, 휴지통 목록, 변경 요청의 응답 `pin` 어디에도 싣지 않는다.
- **능력 표시.** `GET /api/meta`(라이트 포함)의 `pin_idem: true` 가 이 규칙을 지키는 서버라는 표시다. 이 필드가 없는 옛 서버는 `idem` 을 모르는 본문 필드로 버리고 늘 새 핀을 만든다. 뷰어는 응답을 잃었을 때 원래 키로 조회해 확인된 핀만 저장과 되돌리기에 연결한다. 키를 지원하지 않거나 조회로 확인하지 못한 경우 초안을 보존하거나 기존 오프라인 전송 대기에 둔다.
- 키 없는 요청(에이전트의 `curl`, 옛 뷰어)은 이 규칙과 무관하게 전과 같다. 같은 본문을 두 번 보내면 핀이 둘이다.

### 번역 짝

| 메서드 | 경로 | 설명 |
| --- | --- | --- |
| `GET` | `/api/pair?doc=<키>&offset=0&limit=200` | 그 문서가 든 짝의 사실 `{pair, blocks, lag_state, lag_n, lag_error, lag, offset, next_offset}` — §`GET /api/pair`. 짝에 들지 않은 문서는 `404 no_pair`. 쓰기 없음, git 없음 |
| `GET` | `/api/pair-place?doc=<키>&page=&x=&y=[&pdf_build=]`, `/api/pair-place?doc=<키>&file=&lo=&hi=` | 그 문서의 한 점이나 줄 범위가 짝 문서에서 서는 자리 — §짝 자리 (`GET /api/pair-place`). 쓰기 없음 |
| `POST` | `/api/pair-link` | 짝의 연결을 켜거나 끈다. 본문 `{"doc":"<짝의 어느 한 키>","linked":true\|false}` — §연결 스위치 (`POST /api/pair-link`) |

## 비교 PDF 실행과 캐시

변경 보기의 비교 PDF는 선택 커밋이 원고를 어떻게 바꿨는지 PDF 위에 강조해 보여 준다. 비교 대상은 **선택 커밋의 첫 부모 → 선택 커밋**이다. 합병 커밋도 첫 부모를 쓴다. `base` 를 준 요청은 **옛 쪽 → 선택 커밋**이다(§두 커밋 사이).

- 저장소의 첫 커밋은 부모가 없으므로 `422 reason:no_parent` 다(`base` 없는 요청).
- Git 객체에서 빌드 루트의 두 스냅샷을 만든다. 커밋하지 않은 수정은 포함하지 않는다. 점으로 시작하는 이름 아래의 파일(`.private/notes.tex`·`a/.old/refs.bib`·`.draft.tex` 등)은 blob을 읽기 전에 빼므로, 어느 쪽 스냅샷에도, latexdiff·latexmk 실행에도 그 글이 없다. 이름은 원고 폴더 기준으로 본다. 빌드 루트나 메인 파일 자체가 그런 이름 아래이면 스냅샷을 만들지 않는다(`unsafe_snapshot`). 메인 파일이 그런 파일을 `\input` 하면 포함 파일이 없는 경우와 같다(§한도).
- 과거 커밋에 현재 메인 경로가 없으면 `missing_main` 으로 실패한다. 이름을 바꾸기 전 경로를 추측하지 않는다.

### 실행 환경과 격리

Linux의 `bwrap`, `latexdiff`, `latexmk` 가 필요하다. 실행 파일은 `/usr` 아래 시스템 설치본만 허용한다. 두 명령은 bwrap 격리 안에서 돈다. 이 격리는 홈 디렉토리, 원본 저장소, 네트워크, 서버의 환경 변수를 노출하지 않는다. `bwrap` 은 격리 안에서 첫 프로세스로 남으므로 그것부터 빈 환경으로 띄운다.

```text
latexdiff --flatten --math-markup=off
latexmk -norc -pdf -no-shell-escape -interaction=nonstopmode -halt-on-error
```

XeLaTeX로 조판할 때는 `-pdf` 자리에 `-pdfxe`가 선다(§비교에 쓰는 엔진). 나머지 스위치와 격리는 두 엔진이 같다.

latexdiff에는 두 스냅샷의 `.tex`·`.bbl` 파일을 UTF-8로 읽으라고 알린다. ASCII 밖의 글자가 있고 그 파일이 모두 UTF-8이 아니면 `latin1`로 알린다. Latin-1에서는 모든 바이트가 글자이고 그대로 다시 쓰이므로, cp1252 같은 다른 8비트 인코딩의 원고도 프리앰블이 선언한 대로 TeX가 읽는다. 두 인코딩이 섞인 원고는 UTF-8로 알리고, UTF-8이 아닌 바이트를 latexdiff가 읽는 동안만 저마다 다른 글자로 바꿔 둔다. TeX는 언제나 원고의 바이트를 읽는다.

latexdiff는 본문 글과, 자기가 아는 글 명령(`\textbf`·`\section`·`\footnote` 등)의 마지막 인자 안에서만 낱말 단위로 강조한다. 그 밖의 인자를 받는 명령은 통째로 한 토큰이다. 인자가 바뀌면 옛 호출은 주석으로 빠지고 새 호출은 아무것도 그리지 않는 표시 사이에 들어간다. 그래서 답변서처럼 글 대부분이 원고가 정의한 `\response{…}` 같은 명령 안에 있으면, 그대로는 평문 문단 밖에 강조가 없다. 이를 막으려고 새 판 메인 `.tex` 프리앰블에서 그런 명령을 골라 `--append-textcmd`로 넘긴다(`revisions/macros.py`). latexdiff가 새 판의 프리앰블을 쓰므로 새 판의 정의만 본다. 이름 목록은 작업 폴더의 `textcmd.txt`(두 스냅숏 밖)에 적어 넘긴다.

- 고르는 정의는 프리앰블(최대 1 MiB, 주석 제외)의 `\newcommand`·`\renewcommand`·`\providecommand` 가운데 인자가 있는 것이다.
- 마지막 인자를 어디에 쓰는지로 판정한다. 평문, 꾸밈 없는 묶음, 알려진 글 명령(`\textbf`·`\emph`·`\textcolor`·`\parbox` 등)의 글 인자에만 쓰면 넘긴다. 다른 명령의 인자(`\ref`·`\includegraphics`·`\color` 등), 선택 인자 `[…]`, 낱말에 붙은 묶음(`m{…}`), 수식에 쓰면 넘기지 않는다. 조건문·`\csname`·`\def`·`@` 이름처럼 TeX을 프로그래밍하는 본문도 넘기지 않는다. 레이블·파일 이름·길이 안에 강조를 넣으면 비교 PDF가 컴파일되지 않기 때문이다. 판정이 틀려 넘기지 않으면 latexdiff 기본 동작으로 남을 뿐이다.
- 같은 이름의 정의가 여럿이면 모두 위 조건을 지켜야 한다. `\def`·`\let`·`\NewDocumentCommand` 로 정의했거나 기본값·본문을 읽지 못한 이름은 넘기지 않는다.
- 판정이 틀려 글이 아닌 인자를 넘겨도 그 때문에 비교 PDF가 실패하지는 않는다. 목록을 넘긴 실행이 `diff_failed`·`compile_failed` 로 끝나면 목록 없이 한 번 더 만든다(전과 같은 latexdiff). 그 PDF에는 경고 `원고가 정의한 명령 안까지 강조한 비교가 만들어지지 않아, …` 가 붙고, `build.log` 는 다시 만든 실행의 것이며 첫 줄이 그렇게 적는다. 잃는 것은 명령 안의 강조뿐이다. 목록이 비었으면 다시 만들지 않는다. 다시 만든 결과도 다른 결과처럼 캐시되므로 다음 요청이 실패하는 실행을 되풀이하지 않는다. 다시 만든 실행도 실패하면 그 실패를 돌려준다. 그 실패가 커밋 전체 비교의 것이면 원래대로 다음 POST에 다시 만들고, 그때 두 실행을 되풀이한다.

글을 쓴 그대로 찍는 환경 안에 강조 명령이 들어가면 그 명령이 글자로 찍힌다. latexdiff는 `verbatim`·`lstlisting`·`comment`만 알므로, 두 스냅샷의 `.tex`·`.sty`·`.cls`에서 쓰는 그런 환경을 찾아 `VERBATIMENV` 설정으로 넘긴다(`revisions/listing_parse.py`). 널리 쓰는 환경(`Verbatim`·`minted`·`alltt`·`ffcode` 등)과, 원고가 `\lstnewenvironment`·`\DefineVerbatimEnvironment`·`\newminted`·`\newtcblisting` 등이나 `\newenvironment`로 정의한 환경이다. 줄 안의 목록(`\Verb`·`\mintinline`·`\MakeShortVerb`로 정한 글자)은 latexdiff가 읽는 동안만 한 덩어리로 가려 둔다. 이런 곳은 통째로 새 글로 바뀌고 강조가 없다.

`verbatim`·`lstlisting`에서 바뀐 줄 앞에 latexdiff가 붙이는 `%DIF >`는 목록의 꾸밈이 감춘다. 새로 더한 빈 줄에서는 감춰지지 않으므로 그 표시를 지운다.

latexdiff가 통째로 바꾼 명령과 환경은 새 글이 강조 없이 찍히고 옛 글은 보이지 않는다. latexdiff 출력에서 그런 이름을 찾아(`revisions/unmarked_parse.py`) 경고 `이 명령·환경 안의 변경은 강조되지 않았습니다. …` 에 최대 10개까지 적는다. beamer 덱에서는 오버레이를 적은 명령(`\only<2>{…}`)과 슬라이드·블록의 제목(`\begin{frame}{…}`)도 그렇게 바뀌므로 `\only`·`\begin{frame}`으로 적는다. 인자가 화면의 글이 아닌 명령(`\label`·`\cite`·`\vspace` 등)은 적지 않고, 수식과 표는 늘 붙는 안내가 말하므로 적지 않는다.

새로 쓰거나 지운 문장의 수식 안에 배열 환경이 있으면 latexdiff는 그 수식을 상자에 넣는다. `ulem`이 배열을 가를 수 없어 컴파일이 멈추기 때문이다. latexdiff가 모르는 `mathtools`·`nicematrix` 등의 환경(`psmallmatrix`·`dcases`·`pNiceMatrix`)과 원고가 `\newenvironment`로 배열을 감싸 정의한 환경을 `ARRENV` 설정으로 넘긴다(`revisions/array_parse.py`).

latexdiff의 프리앰블은 `ulem`을 `normalem` 옵션으로 부른다. 원고가 이미 이 패키지를 불렀으면 다시 부르지 않게 고쳐 적는다. 옵션이 다르면 LaTeX가 멈추기 때문이다.

비교 PDF는 첫 TeX 오류에서 멈춘다. 그때 새 쪽 원고만 같은 격리 안에서 한 번 조판해, 그 오류가 원고 자체에 있는지 본다. 새 쪽에 없으면 옛 쪽도 본다. 비교에는 지워진 옛 글도 찍히기 때문이다. 그래도 없으면 두 쪽을 두 번 조판해 본다. 참고문헌과 목차의 오류는 두 번째 조판에서야 나오기 때문이다. 있으면 `-halt-on-error` 없이 `-g -f`로 비교를 다시 만들고, 그 비교의 오류가 모두 원고 자신의 오류일 때만 내준다([ADR-0111](../adr/0111-comparison-past-own-errors.md)). 경고 `원고 자체에 LaTeX 오류가 있어 …` 가 오류를 최대 셋까지 적는다. 강조 때문에 생긴 오류가 하나라도 있으면 `compile_failed`다. 크기 한도 때문에 빈 자리 파일을 둔 스냅샷에서는 이렇게 하지 않는다. 조판할 때마다 쪽 번호나 참조가 달라져 latexmk가 그만둔 문서도 오류가 없으면 내주고 경고로 알린다. 이 실행들의 시간은 모두 합쳐 아래 `latexmk` 한도 안이다.

격리 실행이 불가능하면 실패한다. 격리 없이 다시 시도하지 않는다. Ubuntu 24.04처럼 AppArmor가 권한 없는 사용자 네임스페이스를 막는 호스트(`kernel.apparmor_restrict_unprivileged_userns=1`)에서는 `/usr/bin/bwrap`에 `userns`를 허용하는 AppArmor 프로필이 있어야 bwrap이 뜬다. CI `tex` 작업이 그 프로필을 설치한다([verification.md](verification.md) §1 파이썬 테스트). kotex 같은 원고 패키지를 임의로 제거하지 않는다.

### 비교에 쓰는 엔진

비교 PDF는 원고가 쓰는 엔진으로 조판한다. 엔진은 pdfLaTeX와 XeLaTeX 둘이다([ADR-0118](../adr/0118-comparison-engine.md)). 비교는 새 쪽의 프리앰블을 쓰므로 새 쪽이 정한다. 핀 하나의 변경만 적용한 비교는 옛 쪽에 그 핀의 블록만 넣은 것이라 옛 쪽이 정한다.

1. **원고가 말하는 엔진.** 그 커밋의 메인 파일에 있는 편집기 엔진 줄과, 메인 파일 옆의 `.latexmkrc`(없으면 `latexmkrc`)를 글로만 읽는다(`builds/engine_ask_parse.py`). 규칙은 화면의 빌드와 같다([build-sync.md](build-sync.md)). `latexmkrc`가 엔진 줄을 이기고, `$pdflatex`가 다른 엔진을 돌리면 그 엔진이다. Perl은 실행하지 않는다. 들여쓰지 않은 `$pdf_mode = 5;` 꼴만 알아듣고, 블록·조건·식에 `$pdf_mode`가 있으면 그 파일은 엔진을 말하지 않은 것으로 본다. 이때만 점으로 시작하는 `.latexmkrc`를 읽는다. 스냅샷에는 넣지 않고, 읽은 글도 보관하거나 내보내지 않는다.
2. **첫 오류.** 아무 말이 없으면 pdfLaTeX로 조판한다. 첫 오류가 XeLaTeX를 요구하면(`fontspec`·`xeCJK`·`polyglossia` 등이 멈추며 적는 글, `\XeTeX…` 명령) XeLaTeX로 다시 조판한다. 다른 오류에서는 엔진을 바꾸지 않는다. XeLaTeX는 `T1`·`T2A` 같은 옛 인코딩의 글자를 오류 없이 다른 글자로 찍기 때문이다.
3. XeLaTeX를 말한 원고가 XeLaTeX로 컴파일되지 않으면 pdfLaTeX로 한 번 더 조판한다.

LuaLaTeX는 쓰지 않는다. 원고의 Lua가 격리 안에서 보이는 파일을 읽을 수 있고, 지금의 `openin_any=p`에서는 뜨지도 않는다. LuaLaTeX를 말한 원고도 pdfLaTeX나 XeLaTeX로 조판되면 비교를 내주고, 안 되면 그 까닭을 적어 `compile_failed`로 끝낸다.

XeTeX는 중간에 그만둘 때 그때까지의 쪽을 PDF로 남긴다. pdfTeX는 남기지 않는다. 그래서 `Emergency stop`이나 오류 100개로 끝난 조판의 PDF는 내주지 않는다.

글꼴은 격리 안에 보이는 것만 쓴다. `/usr` 아래의 시스템 글꼴과 TeX의 글꼴이다. 홈 디렉토리에 설치한 글꼴은 보이지 않는다. 원고가 부른 글꼴이 없어 글자가 빠지면 비교를 내주지 않고 오류 문장에 글꼴 이름을 최대 셋까지 적는다(`compile_failed`). 빠진 글자가 없으면 비교를 내주고 경고에 적는다.

xeCJK를 쓰는 원고에는 latexdiff의 프리앰블 뒤에 `xeCJKfntef`를 부른다. 이것이 없으면 강조한 한글·한자 글이 한 줄로 이어져 종이 밖으로 나간다.

### 한도

`input`·`include`·`subfile` 등은 각 Git 스냅샷 안에서 펼친다. latexdiff가 읽지 못하는 꼴의 `\input`(중괄호 없는 `\input x`, 따옴표를 쓴 이름, 한 줄에 놓인 둘 이상)은 스냅샷에서 `\input{x}` 꼴로 한 줄에 하나씩 고쳐 적은 뒤 펼친다. `\import{폴더/}{x}`(`\inputfrom`·`\includefrom`도)의 폴더 앞에는 latexdiff가 읽는 동안만 그 스냅샷의 메인 파일 폴더를 적어 둔다. latexdiff가 이 폴더를 두 쪽 모두 새 쪽에서 찾아, 그대로 두면 옛 글 자리에 새 글이 들어가 바뀐 곳이 표시되지 않기 때문이다. 이름에 명령이나 인자가 든 `\import`(`\import{장/}{\이름}`)와 `\subfile`은 TeX만 풀 수 있으므로 그동안 가려 둔다. latexdiff는 파일을 찾지 못하면 `\import` 뒤에 주석을 붙여 그 줄의 나머지를 없애고, `\subfile`은 이름을 지워 그 글이 비교에서 말없이 빠지기 때문이다. `\url`·`\href`·`\nolinkurl`·`\path` 주소 안의 `%`도 그동안 다른 글자로 바꿔 둔다. latexdiff가 이것을 주석의 시작으로 읽어 그 줄의 나머지를 비교하지 않기 때문이다. 별행 수식의 시작(`$$`·`\[`·`\begin{equation}` 등) 바로 뒤에 `[`나 `{`가 오면 사이에 빈칸을 하나 넣는다. latexdiff가 이것을 환경의 인자로 읽어, 바뀌지 않은 수식의 일부를 빼거나 컴파일되지 않는 명령을 쓰기 때문이다. `tikzpicture`·`picture` 안에 든 같은 이름의 그림은 latexdiff가 읽는 동안만 다른 이름으로 둔다. latexdiff가 바깥 그림을 안쪽 그림의 `\end`에서 끝난 것으로 읽어 나머지를 찢어 쓰기 때문이다. `\vskip0.3cm`·`\kern-2pt`처럼 plain TeX 꼴로 쓴 길이는 그동안 한 덩어리로 가려 둔다. latexdiff가 숫자와 단위를 갈라 그 사이에 강조를 넣으면 컴파일되지 않기 때문이다. 프리앰블의 `\includeonly`는 한 줄에 빈칸과 주석 없이 적고 주석 안의 것은 가려 둔다. latexdiff가 이 꼴만 읽고 주석 안의 것도 읽어, 그대로 두면 문서에 없는 장이 비교에 들어가거나 바뀐 장이 강조 없이 찍히기 때문이다. 스냅샷에 없는 `\input`은 명령을 그대로 두고 TeX가 판단하게 한다. TeX가 제 트리에서 찾는 파일(`glyphtounicode`)이거나 TeX가 실행하지 않는 `\input`(`\iffalse` 안, verbatim 안)이면 비교를 만들고, TeX도 찾지 못하면 `diff_failed`로 끝난다. 옛 쪽에만 없는 `\input`은 그 글이 모두 새 글로 보이므로 바로 `diff_failed`다. 스냅샷에 없는 `\import`와 `\subfile`도 그렇다. latexdiff가 그 뒤의 글이나 이름을 없애기 때문이다. `\include`는 파일이 없어도 TeX가 경고만 하고 원고 자신의 PDF에도 그 글이 없다. 그래서 비교를 만들고 경고 `커밋에 없는 파일이라 비교에도 그 글이 없습니다: …` 가 파일 이름을 적는다([ADR-0111](../adr/0111-comparison-past-own-errors.md)). latexdiff가 펼치지 못했지만 TeX가 스냅샷에서 직접 읽은 파일(`\input{\dir/x}`, `\InputIfFileExists`)은 새 글이 강조 없이 찍힌다. 그 파일이 두 쪽에서 다르면 경고 `이 파일의 변경은 강조되지 않았습니다. …` 가 파일 이름을 적는다. 그림·스타일·서지 파일은 늘 붙는 안내가 말하므로 적지 않는다. 점으로 시작하는 이름 아래의 항목은 종류와 무관하게 빼고, 그 밖의 심링크, gitlink, 경로 이탈은 거부한다. 시간 초과나 출력 초과가 나면 프로세스 그룹을 통째로 종료한다.

| 대상 | 한도 |
| --- | --- |
| 파일 하나 | 64 MiB |
| 스냅샷 하나 | 256 MiB, 4,000개(아래 글) |
| 비교 PDF | 32 MiB |
| 두 프로세스 파이프 출력의 합 | 기본 8 MiB |
| Git 사본 만들기 | 각각 60초 |
| `latexdiff` | 60초 |
| `latexmk` | 엔진을 바꾼 조판까지 합쳐 서버 `--build-timeout` 과 180초 중 작은 값 |

빌드 루트 전체가 크기 한도를 넘으면 스냅샷은 PDF와 그림 파일(`.pdf`·`.png`·`.jpg`·`.eps` 등) 가운데 이름이나 확장자를 뺀 이름이 어디에도 나오지 않는 것을 내용 없는 빈 자리 파일로 둔다. 지난 비교 PDF를 쌓아 두는 원고 폴더가 이 경우다. 이름을 찾는 곳은 빌드 루트의 나머지 파일, 비교의 옛 쪽, 핀 비교라면 그 핀의 블록이다. 그래도 넘으면 `snapshot_size` 다. 파일 수 한도는 빈 자리 파일도 그대로 센다.

한도 안에 드는 빌드 루트는 언제나 통째로 쓴다. 이름 찾기는 어림이기 때문이다. 빈 자리 파일은 진짜 파일의 크기만큼 0으로 찬 희소 파일이라 디스크를 쓰지 않는다. `\IfFileExists` 와 `\pdffilesize` 에는 진짜 파일과 같게 답하고, 내용을 읽으면 빌드가 실패한다. 그림 판독기는 0을 받지 않고 TeX는 NUL을 거부한다. 그래서 매크로로 이름을 만드는 그림(`fig\thepage`)은 잘못된 PDF가 아니라 `compile_failed` 로 끝난다.

이력 창(§두 커밋 사이)은 HEAD가 움직일 때만 다시 읽는다. 그래서 HEAD를 그대로 둔 채 이력의 모양만 바꾸는 일(`git replace`, grafts) 뒤에는 목록·검증·`close_ref` 찾기가 다음 커밋(또는 서버 재시작)까지 옛 목록을 쓴다. 얕은 클론의 이력 창은 기억하지 않으므로, 깊게 하면(`git fetch --deepen`·`--unshallow`) 다음 요청부터 받아 온 커밋이 보인다.

### 상태와 캐시

비교 상태는 문서별 `<state>/revisions/` 에 보존한다. 캐시 키에는 저장소, 빌드 루트, 메인 경로, 두 전체 SHA, 원고가 말하는 엔진(말하지 않으면 pdfLaTeX), 구현 버전(`REVISION_CACHE_VERSION`)이 들어간다. 엔진은 두 커밋의 내용이 정하므로 한 키의 답은 하나다. 상태의 `engine`은 다 만든 PDF에서는 그것을 조판한 엔진(`pdflatex`·`xelatex`)이고, 그 밖에는 `pdflatex`다. 스냅샷에 무엇을 넣는지가 바뀌면 구현 버전을 올리므로, 바뀌기 전 규칙으로 만든 PDF는 내주지 않는다. 핀 하나의 변경만 적용한 비교는 여기에 고른 블록 목록이 더해진다. 핀 번호는 넣지 않는다. 그래서 (커밋, hunk 집합)마다 한 비교이고, 같은 블록을 가진 두 핀은 한 PDF를 함께 쓴다. 핀이 커밋 전체를 가지거나 하나도 없으면 커밋 전체 비교의 키를 그대로 쓴다. 핀 단위 비교는 캐시 폴더에 표시 파일(`scoped`)을 두고 따로 센다(최대 여섯, `REVISION_SCOPED_KEEP`). 그래서 핀 단위 비교가 많아도 커밋 전체 비교를 밀어내지 않는다. 두 커밋 사이의 비교는 키 모양이 같고 `base` 자리에 실제 옛 쪽 SHA가 들어간다. 그래서 옛 쪽이 선택 커밋의 첫 부모인 범위는 단일 커밋 비교와 같은 캐시를 쓴다. 그 밖의 범위는 표시 파일(`ranged`)을 두고 따로 센다(최대 넷, `REVISION_RANGED_KEEP`). 넓은 범위가 단일 커밋 비교를 밀어내지 않게 하려는 것이다. 성공 PDF와 상태는 작업이 끝난 뒤에 확정한다. 원고의 `pages.cur`, `builds.json`, 핀은 바꾸지 않는다.

- 프로세스 전체에서 동시에 최대 두 작업, 한 문서 상태 폴더에서 최대 한 작업을 허용한다.
- 같은 작업을 다시 요청하면 기존 상태를 돌려준다. 다른 작업이 자리를 차지했으면 `409 reason:busy` 다.
- 문서별 캐시는 최대 여섯 비교(핀 단위 여섯·범위 넷은 따로), 24시간이며 다음 요청 때 정리한다.
- 도중에 서버가 재시작된 작업은 다음 요청에서 다시 만든다. 실패한 작업은 POST로 다시 시도할 수 있다.
- 저장된 상태 파일을 읽을 수 없으면(JSON이 아니거나, 경고·문장·사유가 글이 아니거나, 답에 담을 수 없는 반쪽 서로게이트가 든 것) 없는 비교로 보고 `idle` 로 답한다. 다음 POST가 다시 만든다.

### 경고와 로그

경고는 실패와 구분한다. 다음 경우는 PDF가 나와도 강조가 불완전할 수 있다.

- 삭제된 문장이 옛 라벨을 참조하면 `??` 가 생길 수 있다.
- 수식 내부의 변경과, 같은 파일명인 그림 바이너리의 변경은 강조되지 않을 수 있다.
- 표(`tabular`·`tabularx`)는 통째로 한 덩어리로 다룬다. 프리앰블에서는 `\title`·`\author` 같은 제목 명령만 비교하고, 그것도 한 줄에 하나씩 있고 되풀이되지 않을 때만이다. 그래서 표의 칸이나 매크로의 정의가 바뀌면 옛 값은 보이지 않고 새 값이 표시 없이 찍힌다. 비교 PDF에 늘 붙는 안내가 이것을 말한다.
- 프리앰블·서지·스타일·주석만 바뀐 커밋은 본문에 강조가 없을 수 있다.
- 원고가 정의한 명령 가운데 위 §실행 환경과 격리의 판정에 들지 않는 것(다른 파일·`\NewDocumentCommand` 로 정의한 것 포함)은 인자 안의 변경이 강조되지 않는다. 옛 글은 보이지 않고 새 글은 표시 없이 나온다. 경고가 그 이름을 적는다.
- 원고가 정의한 명령 안까지 강조한 비교가 컴파일되지 않아 목록 없이 다시 만든 비교는 모든 명령 안의 변경이 강조되지 않는다(위와 같은 모양). 경고가 그렇게 알린다.

응답은 `warnings` 를 싣고, 원래 소스 diff 경로를 함께 제공한다. 서버 쪽 `build.log` 는 마지막 8,000자만 보존한다. HTTP 응답에는 로그 전체를 노출하지 않는다.

## 핀 단위 변경 보기

변경 보기의 세 경로(`/api/revision-diff`, `/api/revision-build`, `/api/revision-pdf`)는 선택 `pin`(0.3+)을 받는다. 한 커밋이 핀 여럿을 고쳤을 때 그 핀의 변경만 보이기 위해서다. `pin` 이 없는 요청은 커밋 전체를 다룬다.

### 핀의 hunk를 고르는 순서

커밋을 파일마다 `git diff -U0` 의 hunk(블록)로 나눈다. 이름 바꾸기는 찾아 짝짓는다(`-M`). 첫 부모와 비교한다.

| 순서 | 고르는 것 | `source` |
| --- | --- | --- |
| 1 | 핀의 `changes`(새 쪽 줄 범위)와 겹치는 블록. 단 요청한 커밋이 핀의 `close_ref` 가 가리키는 커밋일 때만 | `changes` |
| 2 | 1이 아무것도 못 고르면, 핀 범위를 커밋에 비춰 겹치는 블록 | `inferred` |
| 3 | 2도 못 고르면 없음. 커밋 전체를 보인다 | `none` |

- `changes` 가 있는 핀의 `close_ref` 가 가리키는 커밋을 읽지 못하면 2로 가지 않고 커밋 전체를 보인다(`none`). 요청한 커밋이 그 커밋인지 모르므로 핀 범위로 짐작하면 남의 변경을 보일 수 있다. 이 답은 기억하지 않는다.
- `changes` 는 기록한 커밋의 줄 번호다. 그래서 요청한 커밋이 `close_ref` 가 가리키는 커밋일 때만 쓴다. 가리키는 커밋은 뷰어의 `matchRevision` 과 같은 규칙으로 찾는다(`ref_commit`, 두 구현을 테스트가 대조한다): 이력 창 전체(§두 커밋 사이) 가운데 7–64자리 해시가 앞부분인 커밋, 없으면 PR 번호로 창의 첫 12행에서 찾는다. 제목이 `Merge pull request #N` 으로 시작하거나 `(#N)` 으로 끝나는 커밋(그 PR의 머지·스쿼시 커밋)이 먼저이고, `#N` 이 들기만 한 제목은 그다음이다. 브랜치 이름, 되돌림(`Revert "Merge pull request #N …"`), 뒤의 커밋도 같은 번호를 적기 때문이다. 창이 답하지 못하면 목록에 없는 병합(§두 커밋 사이)에서 찾는다. 해시가 가리키는 병합이 PR 번호보다 먼저이고, 번호는 두 제목 꼴마다 창 다음에 병합을 보며, 그 병합의 글을 만든 커밋이 창의 첫 12행에 있을 때만 찾는다(`referenced_commit`). 번호를 든 병합은 저장소의 최근 병합 500개(`REVISION_HISTORY_MAX`) 안에서 참조 하나에 새것부터 12개(`REVISION_MERGES_TRIED`)까지만 확인하고, 그 안에 없으면 찾지 못한 것으로 답한다. 병합 제목은 UTF-8이 아닌 바이트를 바꿔 읽는다. `pin` 만 준 `/api/revision-diff` 도 이 규칙으로 커밋을 고른다. 다른 커밋에서는 같은 줄이 다른 핀의 수정일 수 있으므로 2의 추정만 쓰고, `source` 도 `inferred` 로 말한다.
- 2의 핀 범위는 이렇게 정한다. 닫힌 핀은 마지막 줄 맞춤의 번호를 지니는데, 그 번호가 커밋의 새 쪽인지 옛 쪽인지는 기록이 없다. 그래서 anchor를 새 쪽과 옛 쪽 모두에서 찾는다. 머리는 기록된 줄에 가장 가까운 같은 줄이다. 정확히 같은 줄을 먼저 보고, 없으면 12자 이상인 머리의 첫 40자가 든 줄을 본다. 꼬리는 기록된 꼬리 자리를 머리가 옮긴 만큼 옮긴 곳에 가장 가까운 같은 줄이고, 머리 앞에 있거나 없으면 기록된 길이를 쓴다. 이 규칙은 열린 핀의 줄 맞춤과 다르다([domain.md](domain.md) §줄 번호 재동기화 (`anchor`)). 닫힌 핀에는 직전 판이 없고, 기록된 줄과의 거리가 두 쪽을 가르는 근거이기 때문이다. 기록된 줄에 더 가까운 쪽부터 쓴다(같으면 새 쪽). 거기서 블록이 안 겹치면 다음 후보로 간다. 마지막 후보는 날 범위다. `stale` 이면 옛 쪽, 아니면 새 쪽으로 읽는다.
- 핀 파일은 짝의 옛 이름이든 새 이름이든 맞으면 된다.
- 한쪽이 빈 블록(순수 삽입·삭제)은 그 자리 앞뒤 줄에 닿은 것으로 본다. 지운 줄 바로 앞이나 뒤를 가리켜도 그 삭제를 고른다.
- 원고 파일이 60개(`SCOPE_FILES_MAX`)를 넘게 바뀌었거나, 두 쪽 합계가 16 MiB(`SCOPE_BYTES_MAX`)를 넘거나, git 읽기가 모두 합쳐 60초(`SCOPE_SECONDS_MAX`)를 넘거나, 파일 이름이 UTF-8이 아니면 가르지 않는다(`none`).
- 심링크(모드 `120000`)나 하위 저장소(`160000`)가 된 쪽이 있는 파일은 줄로 읽지 않는다. 블록이 없는 '다른 변경' 한 자리로 보이고(머리에 `old mode`·`new mode`), 합성 판에도 적용하지 않는다. 커밋 전체 스냅숏도 이런 항목을 거절한다.
- 한 번 정한 답은 메모리에 32개까지 둔다(`ScopeCache`, 두 패치는 256 KiB + 1바이트에서 잘라 둔다). 커밋을 읽지 못한 답(시간 초과·크기 초과)은 두지 않아 다음 요청이 다시 시도한다. 캐시에 없어 git을 읽는 계산은 동시에 두 개까지다(`SCOPE_SLOTS`). 더 오면 기다리고, 60초 안에 자리가 나지 않으면 커밋 전체를 보인다(이것도 두지 않는다).
- 블록은 `git diff -U0 --inter-hunk-context=0` 으로 읽는다. 사용자의 `diff.interHunkContext` 설정이 가까운 두 핀의 블록을 하나로 붙이지 못하게 하려는 것이다.
- 핀의 줄은 홀로 쓴 CR에서도 끝나고(`tex_lines`) git의 줄은 줄바꿈 문자(`\n`)에서만 끝난다. 그런 CR이 있으면 둘이 어긋나므로, anchor 찾기와 날 범위는 핀의 번호로 하고 git 번호로 바꿔 블록과 견준다.
- `changes` 는 그것을 적은 닫기(`changes_at` = 그때의 `done_at`)일 때만 쓴다. `changes` 를 모르는 이전 버전 서버는 다시 열고 닫아도 `changes` 를 지우지도 새로 적지도 않으므로, 이전 닫기의 줄을 이번 커밋에 쓰지 않으려는 것이다.

### `GET /api/revision-diff?pin=`

응답에 `scope` 를 더한다. `diff`(커밋 전체)·`truncated` 는 그대로다.

| 필드 | 뜻 |
| --- | --- |
| `pin` | 요청한 핀 번호 |
| `mode` | `pin` = 핀이 커밋의 일부만 가진다. `commit` = 커밋 전체가 핀의 것이거나, 하나도 아니거나, 가를 수 없었다. 뷰어는 `commit` 이면 커밋 전체를 보인다 |
| `source` | `changes`·`inferred`·`none` (위 표) |
| `hunks` / `other` | 핀의 것 / 나머지 바뀐 자리(블록) 수. 이름만 바뀐 파일·바이너리 파일은 나머지 한 자리다 |
| `diff` / `other_diff` | `mode` 가 `pin` 일 때만. 핀의 블록 / 나머지 블록만 담은 unified diff(각각 UTF-8 최대 256 KiB, 잘렸으면 `truncated` / `other_truncated` 가 `true`). 앞뒤 3줄 맥락은 이웃 블록에서 멈추므로 다른 핀의 변경이 맥락 줄로 끼지 않는다. 새 쪽 줄 번호는 커밋의 실제 번호다 |

### 비교 PDF

`mode` 가 `pin` 이면 새 쪽을 **옛 판 + 핀의 블록만** 적용한 합성 판으로 만들어 옛 판과 latexdiff 한다. 옛 스냅숏을 한 번 더 떠서 블록을 적용하고, 파일은 옛 이름을 지킨다(핀의 것인 이름 바꾸기는 제자리 수정). 더한 파일은 쓰고 지운 파일은 지운다. 실행은 §비교 PDF 실행과 캐시의 격리 파이프라인과 한도를 그대로 쓴다.

상태 응답에 `scope`(`pin`|`commit`)·`pin`·`source`·`hunks`·`other` 가 더해진다. 합성 판이 컴파일되지 않으면 그 비교는 `state:"error"` 이고, 뷰어가 커밋 전체 비교로 넘어간다. 두 SHA-1과 파이프라인이 같으면 결과도 같으므로, 핀 비교의 컴파일·diff 실패(`compile_failed`·`diff_failed`·`scope_failed`)는 캐시가 살아 있는 동안 POST에 다시 빌드하지 않고 그 오류를 돌려준다. 커밋 전체 비교는 POST마다 다시 시도한다. 상태 파일(`status.json`)에는 요청마다 다른 `scope`·`pin`·`source`·`hunks`·`other` 를 저장하지 않는다.

이 절의 거부(이 문서의 핀이 아님, 핀의 블록을 다시 읽지 못함·찾지 못함·사본에 쓰지 못함, 허용되지 않는 경로)는 안쪽 코드(`limn/revisions/scope.py`·`revisions/commit_scope.py`·`execution.py`)가 경우마다 한 값(`ScopeRefusal`)으로 돌려준다. 상태 코드·한국어 문구·`reason` 은 한 표 `SCOPE_REJECTIONS` 가 정한다(요청은 `revisions/answer.py`의 `revision_answer`, 빌드 상태는 워커가 비교 조립 모듈에서 받은 `revision_failure_text`). 문구는 계약이라 `test_revisions.ScopedErrorBodies` 가 본문을 그대로 고정한다. 커밋 전체 비교를 여러 핀과 `pin` 없는 요청이 함께 쓰기 때문이다.

### 고른 판 (`src_mtime`)

줄을 고른 때와 저장하는 때 사이에 원고가 바뀌면 같은 줄 번호가 다른 글을 가리킨다. 그래서 줄 번호를 주는 답은 그 번호를 센 파일의 판을 `src_mtime`(파일의 mtime, 초 단위 숫자)으로 함께 주고, 저장 요청은 그 값을 돌려보낸다. 서버는 그 판의 글이 지금 파일의 어느 줄에 있는지 찾아 거기에 저장한다. 결정의 경위는 [ADR-0085](../adr/0085-save-names-the-version-picked.md)다.

- **주는 답.** 줄이 있는 `POST /api/pick`(그림 문서의 스크립트 줄 포함)·`GET /api/snippet`·`GET /api/source` 다. 영역 답과 `{error}` 답에는 없다.
- **받는 요청.** `POST /api/pin` 의 본문과 `/api/pins/{id}/edit` 의 `loc` 이다. 줄 위치(`lo`·`hi`)에만 뜻이 있고, 유한한 수가 아니면 `400 not_number` 다. `null` 은 보내지 않은 것과 같다. 핀 레코드에 적지 않으므로 핀을 읽는 어느 답에도 나오지 않는다.
- **보내지 않았거나 지금 판과 같으면** 번호를 받은 그대로 쓴다. 답도 저장되는 레코드도 이 필드가 없는 요청과 같다.
- **다른 판이면 글을 따라간다.** 서버가 그 판의 글을 가지고 있으면 저장된 핀을 따라가는 것과 같은 줄 diff로 `lo`..`hi` 의 글이 지금 선 자리를 찾는다([domain.md](domain.md) §고른 때부터 따라간다). `raw_lo`·`raw_hi` 도 같은 diff로 옮기고, 그 글만 찾지 못하거나 범위 안에 있던 것이 범위 밖으로 나가면 옮긴 `lo`·`hi` 를 쓴다. 답에 `moved: {"lo": …, "hi": …}` 가 붙고 값은 저장한 줄이다. 판만 다르고 번호가 그대로여도 붙는다.
- **글을 찾지 못하면 거절한다.** 고른 글이 지워졌거나, diff가 가리킨 줄의 글이 고른 글과 다른데 고른 글이 여러 곳에 있어 어느 것인지 가릴 수 없거나, 서버가 그 판의 글을 가지고 있지 않으면 아무것도 쓰지 않고 번호도 쓰지 않은 채 `409` 다. diff가 가리킨 줄의 글이 고른 글과 같으면 같은 글이 다른 곳에 더 있어도 저장한다. 본문은 아래와 같고, `/edit` 이어도 `pin` 이 없다. 핀 자신은 바뀌지 않았기 때문이다. 받은 쪽은 자리를 다시 고른다.

```json
{"error": "원고가 바뀌어 고른 글을 찾지 못했습니다 — 자리를 다시 골라 주세요", "reason": "source_changed"}
```

- **서버가 가진 판.** 서버는 위 답으로 번호를 준 판의 글을 메모리에만 둔다. 파일마다 최근 16판이고, 한 판 4 Mi 글자와 모두 합쳐 32 Mi 글자를 넘지 않는다. 서버를 다시 시작하면 비므로, 그 앞의 번호는 파일이 그대로일 때만 저장된다. 같은 mtime 에 다른 글이 두 번 읽힌 판은 어느 글인지 알 수 없으므로, 그 mtime 이 지금 파일의 것이어도 `409 source_changed` 다.
- **다른 검사와의 순서.** 이미 있는 멱등 키는 이 검사보다 먼저 `{id, replay:true}` 로 답한다. `/edit` 에서는 `done`·`conflict` 가 먼저다. 제안 수정의 `base` 는 옮긴 줄의 글과 견준다(§쓸 때의 원문 대조).

에이전트가 `lo`·`hi` 만 스스로 세어 보내는 핀은 이 필드 없이 전과 같이 저장된다.

## 핀 수정 (`/api/pins/{id}/edit`)

```json
{"note": "고친 메모", "lo": 185, "hi": 262, "scope": "env2", "kind": "env:minipage", "base_rev": 3}
```

- **`base_rev` 는 필수다.** 수정하려는 핀을 읽을 때 받은 `rev` 를 보낸다. 다르면 `409 {"error":"conflict","pin":<최신>}` 이고 아무것도 바뀌지 않는다. 다른 에이전트가 먼저 닫았거나 자동 줄 맞춤이 옮긴 핀을 옛 `lo`·`hi` 로 조용히 덮어쓰지 않기 위해서다. `409` 를 받으면 응답의 최신 `pin` 을 보고 다시 보낸다.
- **위치를 통째로 바꿀 때는 `loc` 을 보낸다.** 모양은 `loc: {file, page, lo, hi, raw_lo, raw_hi, kind, via, score, fill, rival, frac, scope, quote, pdf_build, el, src_mtime}` 이고, 이것을 "위치 다시 잡기"라 부른다. `src_mtime` 은 그 줄 번호를 센 판이고 저장하지 않는다. 그 판에서 옮겨 저장했으면 답에 `moved` 가 붙고, 고른 글을 찾지 못하면 `409 source_changed` 다(§고른 판 (`src_mtime`)). 필수는 `file`·`lo`·`hi` 다. `loc` 에 없는 `page`·`frac` 은 기존 값을 둔다. Markdown 문서의 핀은 예외다. 보낸 값도 기존 값도 남지 않는다(§Markdown 문서의 핀). `kind` 가 없으면 `lines` 가 되고, 나머지 위치 필드는 지워진다. id, 메모, 작성자는 그대로다. `el` 은 위치 필드다. 그림 문서에서만 받고(다른 문서에서는 모르는 필드처럼 버린다), 다른 위치 필드처럼 `loc` 에 없으면 핀의 `el` 이 지워진다. `lo`·`hi` 만 고치는 편집은 `el` 을 둔다. 영역 핀과 줄 핀은 위치 다시 잡기로 서로 바뀌지 않는다(§그림 문서의 pick·핀).
- **`pdf_build` 는 `loc` 에 `frac` 이 있을 때만 바뀐다.** 이때 값은 `loc` 에 담긴 `pdf_build` 다. 뷰어는 여기에 pick 응답 값을 넣는다. 둘 다 없으면 지금 빌드다. 메모, `note_append`, `lo`·`hi` 만 고치는 편집은 `pdf_build` 를 건드리지 않는다.
- **범위가 바뀌면 `anchor` 를 새로 뜨고 `stale`·`sync` 를 지운다.** 위치를 잃은(`stale`) 핀도 이 경로로 고친다.
- **닫힌 핀은 메모만 고칠 수 있다.** 범위나 위치, 제안 수정(`suggest`)을 보내면 `409 {"error":"done"}` 이다.
- **판정 핀은 판정과 대상을 바꾸지 않는다.** 판정 핀이거나 본문에 `verdict` 키가 있으면(값이 `null` 이어도) `verdict`·`loc`·`lo`·`hi`·`scope`·`kind`·`kind_req`·`suggest` 가운데 하나만 있어도 `400 verdict_fixed` 이고 아무것도 쓰지 않는다. 이 필드들은 값이 `null` 이어도 있는 것이다. 판정이 없는 핀에서는 `null` 인 `loc`·`lo`·`hi`·`scope`·`kind`·`kind_req` 가 보내지 않은 것과 같고, 그것만 보낸 편집은 `nothing_to_change` 다. 영역 핀(보기 전용 PDF의 핀, 그림 문서의 영역 pick)이어도 같다. `no_source_lines` 가 아니다. 메모·`note_append`·`assignee`·멘션 힌트는 그대로 고친다. 이 검사는 `done`·`conflict` 보다 먼저다(§판정 핀 (`verdict`)).
- **`suggest` 는 제안 수정을 넣고, 갈고, 지운다.** `{base, text}` 는 넣거나 갈고 `null` 은 지운다. 이 키가 없는 편집은 범위·위치를 고쳐도 저장된 제안을 그대로 둔다. 규칙과 거절은 §제안 수정 (`suggest`)에 있다.
- 성공하면 `edited_at`·`edited_by` 가 기록되고 `rev` 가 1 오른다.

### 메모 덧붙이기 (`note_append`)

`note_append` 는 `base_rev` 없이도 받는다. 같은 본문에 `suggest` 가 있으면 `base_rev` 가 필요하다. 겹친 핀에 "덧붙이기"를 할 때마다 최신 `rev` 를 먼저 조회하지 않아도 되게 하려는 것이다(§겹친 핀과 덧붙이기). 서버는 `note += "\n(추가 HH:MM) " + note_append` 로 붙인다.

- 빈 문자열이나 공백만 있으면 `400` 이다. 조각 하나는 2000자 이하여야 한다.
- 합친 길이가 메모 상한(`NOTE_MAX`, 4000자)을 넘으면 `400` 이고 아무것도 바뀌지 않는다. 조각이 2000자 이하여도 기존 메모와 합치면 넘을 수 있다.
- 되돌리려면 응답의 `pin.rev` 를 `base_rev` 로 삼아 `{"note": <이전 note>}` 를 다시 보낸다.

## 제안 수정 (`suggest`)

제안 수정은 작성자가 핀의 줄 범위를 바꿀 글을 직접 써 둔 것이다. 에이전트는 메모를 읽고 문장을 새로 짓지 않고, 그 글을 그 줄 범위에 넣는다. 넣기 전에 앞뒤 글과 대조해 명백한 오류(오타·문장 오류·논리 모순)만 본다. 오류가 없으면 글자 그대로 넣는다. 고칠 길이 하나이고 뜻이 그대로인 오타·문장 오류는 최소로 고쳐 넣고 고친 곳을 알린다. 고칠 길이 여럿이거나 뜻을 바꿔야 하면 넣지 않고 답글로 묻는다. 핀의 `suggest` 는 원안 그대로 남는다. Limn은 원고를 쓰지 않는다. 넣는 일은 평소처럼 에이전트의 편집·커밋·PR·닫기다. 출처: [ADR-0020 D1–D4](../adr/0020-suggested-edit-pins.md#결정), [ADR-0024 D1–D5](../adr/0024-suggested-edit-obvious-errors.md#결정).

```json
"suggest": {"base": "원래 줄들\n두 번째 줄", "text": "고친 줄들\n두 번째 줄"}
```

| 필드 | 뜻 |
| --- | --- |
| `suggest.base` | 작성자가 본 원문이다. 핀의 `lo..hi` 줄을 `\n` 으로 이었고 끝에 줄바꿈이 없다 |
| `suggest.text` | 그 줄들을 바꿀 글이고 모양이 같다. 빈 문자열이면 그 줄들을 지운다 |

### 받는 핀과 한도

- **제안을 받는 문서, 곧 LaTeX 문서(`kind:"tex"`), Typst 문서(`kind:"typst"`), HWP·Word 문서(`kind:"hwp"`·`"word"`), Markdown 문서(`kind:"markdown"`), 텍스트 문서(`kind:"text"`)의 줄 핀만 받는다.** 이 문서들의 줄은 사람이 쓰고 손으로 고치는 글과 코드다. 보기 전용 PDF 문서의 핀, 그림 문서의 핀, 영역 핀은 `400 suggest_unsupported` 다. 출처: [ADR-0025 D8](../adr/0025-html-document-surface.md#결정), [ADR-0029 D4](../adr/0029-text-documents.md#결정). 거절 문장은 여전히 `LaTeX·Markdown 문서의 줄 핀에만` 이라고 쓴다. 에이전트가 읽는 문구라 바꾸지 않았고, `reason` 이 정본이다. 영어 화면의 저장 실패 배너는 이 문장 대신 뷰어의 `reason:suggest_unsupported` 번역을 보이고, 그 번역은 받는 문서를 모두 말한다. 그림 스크립트에는 공통 부품과 다시 렌더하는 규칙이 따로 있다. 다른 문서의 `el` 처럼 조용히 버리지 않는다. 버리면 작성자는 자기 글이 저장되지 않은 것을 모른다.
- **줄 범위는 80줄(`SUGGEST_LINES_MAX`) 이하, `base`·`text` 는 각각 16,000자(`SUGGEST_MAX`) 이하다.** 80줄은 스니펫 상한과 같다. 넘으면 `400 suggest_too_long` 이고, 문장에 그 수와 상한이 있다. 범위를 먼저 보고 `base`, `text` 순으로 본다.
- **`text` 가 `base` 와 같으면 `400 suggest_noop` 이다.**
- **모양이 틀리면 `400 bad_suggest` 다.** 객체가 아니거나, `base`·`text` 가 빠졌거나, 다른 키가 있거나, 값이 문자열이 아닌 경우다. `POST /api/pin` 의 `null` 은 보내지 않은 것과 같다.
- 두 글의 `\r` 은 모두 지우고 비교·저장한다. 그 밖의 글자는 보낸 그대로 저장한다.
- 메모와 함께 둘 수 있다. 메모에는 왜 바꾸는지를 적는다.

### 쓸 때의 원문 대조

`POST /api/pin` 과 `/edit` 은 저장하기 전에 `base` 가 지금 파일의 그 줄과 같은지 본다. `/edit` 은 같은 요청이 범위를 바꾸면(`lo`·`hi`, `loc`) 바뀐 범위로 본다. 위치에 `src_mtime` 이 있으면 지금 파일로 옮긴 줄과 견준다(§고른 판 (`src_mtime`)). 다르면 아무것도 쓰지 않고 `409` 로 답한다. 작성자가 본 적 없는 글 위에 제안이 저장되지 않게 하려는 것이다. 출처: [ADR-0020 D2](../adr/0020-suggested-edit-pins.md#결정).

```json
{"error": "제안 수정의 base 가 지금 원문과 다릅니다 — 그사이 그 줄들이 바뀌었습니다. current 의 지금 글을 보고 다시 쓰세요.", "reason": "suggest_base_changed", "current": "<지금 그 줄들의 글>"}
```

- `current` 는 `base` 와 같은 방식(`\n` 으로 잇고 `\r` 은 없다)으로 읽은 지금 글이다. 파일이 비었거나 읽히지 않으면 빈 문자열이다.
- `/edit` 의 이 `409` 에는 다른 편집 `409` 처럼 최신 `pin` 도 붙는다.
- 제안 자체의 거절(`suggest_unsupported`·`suggest_too_long`·`suggest_noop`)이 이 대조보다 먼저다. `/edit` 에서는 `done`·`conflict`·메모·범위의 거절이 그보다도 먼저다. 모양 검사(`bad_suggest`)는 본문의 다른 필드 검사와 함께 가장 먼저 한다.
- 핀의 파일이 원고 트리 밖이면 대조할 수 없으므로 `400 pin_outside_manuscript` 다.
- 새 핀의 대조는 anchor 를 뜨는 것과 같은 원문 사본으로 한다. 거절된 새 핀은 번호도 받지 않는다.

### 편집

- `{base, text}` 는 제안을 넣거나 간다. 바뀐 제안은 레코드에서 옛 제안의 자리에 쓴다. `null` 은 지운다.
- `base_rev` 는 여기서도 필수다. `note_append` 와 함께 보내도 그렇다.
- 닫힌 핀은 제안을 넣지도 지우지도 못한다(`409 done`). 메모 수준의 편집만 받는다.
- `suggest` 키가 없는 편집은 저장된 제안을 그대로 둔다. 범위만 고치면(`lo`·`hi`, `loc`) 제안은 남고 상태가 `changed` 가 된다. 작성자의 글을 조용히 잃지 않기 위해서다.

### 읽을 때 계산하는 상태 (`suggest_state`)

제안이 있는 핀의 응답에는 그 제안을 지금 넣어도 되는지가 붙는다. 저장하지 않는다. 그래서 상태가 바뀌어도 그 때문에 레코드를 쓰거나 `rev` 를 올리지 않는다. 출처: [ADR-0020 D2·D4](../adr/0020-suggested-edit-pins.md#결정).

| `suggest_state` | 언제 | 에이전트 |
| --- | --- | --- |
| `ready` | 줄 맞춤 뒤 지금의 `lo..hi` 줄(`\r` 은 빼고)이 `base` 와 같다 | 앞뒤 글과 대조해 명백한 오류를 본 뒤 `text` 를 그 줄 범위에 넣는다. 오류가 없으면 글자 그대로다(§제안 수정 (`suggest`)) |
| `changed` | 다르다. 누가 그 문단을 고쳤거나 범위를 고쳤다 | 넣지 않는다. 답글로 알리고 핀을 열어 둔다 |
| `unknown` | 핀이 `stale` 이거나, 파일을 찾거나 읽지 못하거나, 범위가 파일 밖이거나, 원고 트리 밖이다 | 넣지 않는다. 답글로 알리고 보고한다 |

- `GET /api/pins`, `GET /api/pins/{id}`, 변경 요청 응답의 `pin` 에 붙는다. 늘 맨 끝 필드다. 휴지통 목록에는 없다.
- 닫힌 핀은 줄 맞춤을 하지 않으므로 저장된 범위를 그대로 비교한다. 제안을 넣고 닫은 핀은 보통 `changed` 다.
- 레코드에 `suggest_state` 가 적혀 있어도 응답은 그 값을 쓰지 않고 계산한 값을 쓴다.

### 원문 그대로 받기와 pins.md

- `GET /api/snippet?file=&lo=&hi=&text=1` 은 범위가 80줄 이하일 때 번호 없는 원문 `text` 를 응답 끝에 더한다. `\n` 으로 잇고 `\r` 은 없으므로 그대로 `base` 로 보낼 수 있다. 80줄을 넘으면 `text` 가 없다. 다른 필드는 `text=1` 이 없을 때와 같다.
- `pins.md` 의 번호 칸 표시와 `## 제안 문안` 절은 §제안 문안에 있다. 정확한 글자의 정본은 JSON, 곧 `GET /api/pins/{id}` 의 `suggest.text` 다. 표 칸은 `|` 와 줄바꿈을 바꿔 쓰므로 정확한 글을 담지 못한다. 출처: [ADR-0020 D3](../adr/0020-suggested-edit-pins.md#결정).

### 되돌리기

`suggest` 를 모르는 0.4.x 서버는 이 필드를 유효한 모르는 필드로 읽고 되쓴다. 그래서 되돌려도 제안을 잃지 않는다. `tests/contracts/test_suggest_rollback.py` 가 v0.4.23 에서 이를 확인한다. 그 서버의 응답에는 `suggest_state` 가 없고, 범위를 고쳐도 제안이 남는다.

## 판정 핀 (`verdict`)

판정 핀은 사람이 그 문서의 판정 낱말 하나를 골라 찍은 핀이다. 무엇을 실행할지(그림을 본문으로 옮기기, 후보로 두기, 지우기 같은)는 그 문서 저장소의 규칙이고, 실행은 그 저장소의 에이전트가 평소처럼 편집·커밋·PR·닫기로 한다. Limn은 낱말의 뜻을 모르고 판정을 실행하지 않는다. 판정은 새 레코드 종류나 상태가 아니라 핀의 선택 필드 하나라서 처리 중·닫기·검토 대기·답글은 다른 핀과 같다. 낱말을 선언하는 파일은 §판정 낱말 파일 (`limn-verdicts/1`)에, 규칙과 그 이유는 [domain.md](domain.md) §판정 핀에 있다. 출처: [ADR-0021 D1–D7](../adr/0021-verdict-pins.md#결정).

```json
{"id": 41, "doc": "fig", "file": "<절대경로>/src/B2.py", "lo": 12, "hi": 140, "scope": "fig", "page": 3,
 "el": {"id": "B2", "path": ["B2"]}, "note": "", "verdict": "채택"}
```

- `verdict` 는 만든 때의 낱말 `key` 를 그대로 담는다. 버튼 이름(`label`)은 저장하지 않는다. 레코드의 마지막 필드로 쓴다.
- 낱말 파일에서 그 `key` 가 빠지거나 파일이 사라져도 핀의 판정은 그대로다.
- 서버는 메모를 해석하지 않는다. 메모 첫 낱말로 판정을 적는 저장소 관례의 옛 핀에는 `verdict` 가 없다. 두 꼴을 함께 다루는 절차는 [verdict-pins.md](../../skills/limn/references/verdict-pins.md)에 있다.

### 만들기와 거절

`POST /api/pin` 의 `verdict` 는 낱말 `key` 문자열이다. 키가 없거나 `null` 이면 평범한 핀이다. 판정은 문서 종류와 무관하게 받는다. LaTeX 문서와 그림 문서의 줄 핀, 보기 전용 PDF와 그림 문서의 영역 핀이 모두 판정 핀이 될 수 있다.

요청은 이 순서로 본다. 앞에서 걸리면 뒤는 보지 않는다.

1. 역할 검사. `viewer` 는 `403 viewer_only` 다(§검사 순서).
2. 본문의 필드 검사. 다른 필드의 `400`(`bad_note`·`bad_loc`·`bad_el`·`bad_suggest` 등)이 판정 거절보다 먼저다.
3. 핀 잠금을 잡기 직전에 그 문서의 낱말을 읽고, 쪽 전체 그림이면 지도의 뿌리도 확인한다. 그다음 저장 트랜잭션 안에서 핀 번호를 받기 전에 그 값으로 아래 다섯을 위에서부터 본다. 거절된 핀은 번호를 받지 않는다.

| 경우 | 응답 |
| --- | --- |
| 에이전트(토큰, 헤더 없는 루프백, `agent` 역할) | `403 {"error": "판정은 사람이 정합니다 — 에이전트는 판정 핀을 만들지 않습니다.", "reason": "verdict_human"}` |
| 그 문서에 쓸 수 있는 낱말 파일이 없다 | `400 {"error": "이 문서에는 판정 낱말이 없습니다.", "reason": "verdict_unsupported"}` |
| 문자열이 아니거나 낱말에 없다 | `400 {"error": "이 문서의 판정 낱말이 아닙니다.", "reason": "verdict_unknown", "choices": ["채택", "보류", "삭제"]}` |
| `kind_req: "question"` 이나 `suggest` 와 함께 | `400 {"error": "판정 핀은 질문·제안 수정과 함께 쓰지 않습니다.", "reason": "verdict_conflict"}` |
| 그림 문서에서 `el.path` 가 `[el.id]` 인데, 핀의 빌드 지도에서 그 id가 핀의 `page` 쪽의 뿌리가 아니거나 지도를 읽지 못한다 | `400 {"error": "그 쪽의 그림을 확인하지 못했습니다 — 그림 위를 끌어 고른 뒤 판정합니다.", "reason": "verdict_page_target"}` |

- `choices` 는 그 문서가 지금 선언한 `key` 를 파일 순서대로 담는다.
- 판정 핀은 수정 요청(`kind_req: "fix"`, 보내지 않으면 기본값)이다. 질문이나 제안 수정과 섞으면 할 일이 두 갈래가 된다.
- `suggest` 를 함께 보낸 요청에는 제안을 받을지의 판단(`suggest_*` 거절과 원문 대조)을 하지 않는다. 모양 검사(`bad_suggest`)는 2에서 하고, 그 뒤의 답은 늘 판정 거절이다.
- 판정 핀은 사람만 만든다. 판정은 사람의 결정이고, 에이전트가 판정을 만들어 스스로 실행하면 확인(confirm)을 사람만 하는 것과 같은 이유로 기록의 뜻이 사라진다. 판단은 `Principal.authors_verdicts`(§역할)다.

### 쪽 전체 대상

`pins.md` 의 `(쪽 전체)` 와 에이전트의 대상 풀기는 저장된 위치에서 계산한다. 저장하지 않고 응답 필드도 없다.

| 문서 | 쪽 전체 대상인 핀 | 대상 |
| --- | --- | --- |
| 그림 문서 | `el.path` 가 `[el.id]` 인 핀(줄 핀이든 영역 핀이든) | 그 쪽의 그림. 그림 id는 `el.id` 다 |
| 보기 전용 PDF | `frac` 의 네 값이 `[0, 0, 1, 1]` 과 각각 `1e-6` 안인 영역 핀 | 그 쪽. `page`·`pdf_build` 가 증거다 |
| LaTeX 문서 | 없다 | — |

뷰어는 그림 문서의 판정을 그 핀의 그림 `el.path[0]` 에 대한 판정으로 센다. 그림 자체에 찍은 판정이든 그 안의 요소에 찍은 옛 판정이든 같은 그림이면 쪽 판정 줄의 한 대상이고, 작성 패널의 판정은 처음부터 이 표의 쪽 전체 대상으로 저장한다([viewer.md](viewer.md) §그림 문서의 판정 대상, [ADR-0022 D1–D2](../adr/0022-figure-verdict-target.md#결정)). 서버의 `(쪽 전체)` 와 아래 확인은 그대로다.

그림 문서의 쪽 전체 판정은 만들 때 서버가 확인한다. 핀이 보낸 `pdf_build`(없으면 지금 화면 빌드)의 지도 사본에서 `el.id` 가 핀의 `page` 쪽의 뿌리 요소여야 한다. 이 확인은 핀 잠금을 잡기 직전에 한다. `pdf_build` 가 없으면 화면 빌드를 그때 한 번만 읽어 확인과 기록에 함께 쓰므로, 핀의 `pdf_build` 로 남는 빌드가 확인한 그 빌드다. 그사이 새 빌드가 올라와도 확인하지 않은 빌드가 저장되지 않는다. 빌드의 지도 사본은 그 빌드를 들일 때 한 번 쓰고 고치지 않으므로, 잠금 안에서 다시 확인해도 답이 같다. `el` 은 요청이 보낸 값이라, 확인해야 `(쪽 전체)` 를 믿을 수 있다. 지도는 실행별 파싱 캐시로 읽고, 지도가 가리키는 다른 파일은 열지 않는다. 판정이 없는 핀에는 이 확인을 하지 않는다. LaTeX 문서의 쪽은 항목 하나가 아니다(목록 쪽, 빈 절, 절 머리, 다른 그림을 가리키는 줄이 섞인다). 그래서 LaTeX 핀의 판정 대상은 사람이 고른 줄이다.

### 판정 핀의 삭제와 되살리기

에이전트(토큰, 헤더 없는 루프백, `agent` 역할)는 판정 핀을 지우지도 되살리지도 않는다. 판정 없는 핀은 지우고 되살린다. 사람(`editor`·`owner`)의 권한은 그대로다.

| 요청 | 에이전트가 판정 핀에 보내면 |
| --- | --- |
| `POST /api/pins/{id}/drop` | `403 {"error": "판정은 사람이 정합니다 — 에이전트는 판정 핀을 지우지 않습니다.", "reason": "verdict_human"}` |
| `POST /api/pins/{id}/restore` | `403 {"error": "판정은 사람이 정합니다 — 에이전트는 판정 핀을 되살리지 않습니다.", "reason": "verdict_human"}` |

- 둘 다 아무것도 쓰지 않는다. 핀은 목록이나 휴지통에 그대로 있다. 검사는 핀 잠금 안에서 그 핀(휴지통이면 되살릴 사본)의 `verdict` 를 보고 한다.
- 같은 대상의 가장 새 판정을 지우면 앞선 판정이 알림 없이 다시 지금 판정이 되고, 되살리기도 어느 판정이 지금인지를 바꾼다. 둘 다 사실상 판정을 내리는 일이라 판정 핀을 만드는 일(§판정 핀 (`verdict`))처럼 사람만 한다. 판단은 `Principal.is_human` 이다.
- 영구 삭제(`/purge`)와 전체 비우기(`/api/clear`)는 이미 `owner` 만 한다(§역할).

### 판정 핀의 편집

- 판정 핀의 판정과 대상은 만들 때 고정된다(§핀 수정 (`/api/pins/{id}/edit`)). 검사는 편집이 남길 핀에 대해 한다. 판정 핀이거나 본문에 `verdict` 키가 있으면(값이 무엇이든), `verdict`·`loc`·`lo`·`hi`·`scope`·`kind`·`kind_req`·`suggest` 가운데 하나라도 있는 편집은 아래 응답이고 아무것도 쓰지 않는다. 값이 `null` 인 필드도 있는 것으로 센다. 그렇지 않으면 메모와 함께 보낸 `"lo": null` 이 거절되지 않고 판정 핀의 메모를 고친다.

  ```json
  {"error": "판정 핀은 판정과 대상을 바꾸지 않습니다 — 새 판정 핀을 찍거나 이 핀을 지웁니다.", "reason": "verdict_fixed"}
  ```

- 순서는 본문 검사(`base_rev_required`·`bad_loc` 등) → `verdict_fixed` → `409 done`·`409 conflict` → 나머지 편집 거절이다. 본문 검사는 필드의 모양만 본다(`loc` 이 객체인지, `lo`·`hi` 가 정수인지 등). 판정 핀에서는 핀이 가리키는 곳을 검사하지 않는다. `loc` 의 내용을 읽지 않고(이름 붙은 파일도 열지 않는다), 영역 핀의 줄 필드 거절(`no_source_lines`)도 하지 않는다. 위치 거절이나 `no_source_lines` 가 먼저 오면, 그 문구가 판정 핀에서 하지 못하는 위치 다시 잡기를 권하게 된다.
- 메모·`note_append`·`assignee`·멘션 힌트는 판정 핀에서도 평소처럼 고친다. 닫힌 판정 핀도 메모 수준은 고친다.
- 자동 줄 맞춤(anchor)은 편집이 아니다. 판정 핀도 다른 줄 핀처럼 따라간다.
- 대상이나 판정이 다르면 사람이 새 판정 핀을 찍는다. 에이전트도 핀을 편집할 수 있으므로, 막지 않으면 사람의 판정이 다른 대상이나 질문·제안으로 바뀔 수 있다.
- 닫기·다시 열기·답글·claim·삭제·되살리기는 바뀌지 않는다. 삭제는 요청 철회일 뿐 이미 시작했거나 끝난 실행을 되돌리지 않는다. 실행된 판정을 바꾸려면 새 판정을 찍는다.

### 판정 핀 읽기

- `GET /api/pins`, `GET /api/pins/{id}`, 변경 응답의 `pin` 은 저장된 `verdict` 를 그대로 싣는다.
- 저장된 값이 문자열이 아니거나 `key` 규칙(유니코드 글자·숫자·`-`·`_` 1–16자, 파이썬 `[\w-]`)에 맞지 않으면 판정으로 치지 않는다. 그 값은 레코드와 응답에 저장된 그대로 남고, 그 줄은 깨진 줄이 아니며, `pins.md` 에 판정 표시가 붙지 않는다.
- 한 대상의 지금 판정은 그 대상으로 풀리는 판정 핀(닫힌 것도, `GET /api/pins?all=1`) 가운데 번호가 가장 큰 핀이다. "같은 대상"은 그 저장소가 위치를 항목으로 푸는 규칙에 달려 있어 서버가 모두 알지 못한다([domain.md](domain.md) §판정 핀). 서버는 저장된 위치로 읽을 수 있는 만큼만 `superseded_by` 로 알린다.

#### `superseded_by`

같은 대상에 `verdict` 가 있는 더 새 판정 핀(명시 판정)이 있는 판정 핀은 `GET /api/pins`·`GET /api/pins?all=1`·`GET /api/pins/{id}` 의 핀 객체에 `superseded_by` 를 `fyi` 바로 뒤에 싣는다(그림 핀이면 `mark`·`mark_page`·`el_sync` 앞). 출처: [ADR-0023](../adr/0023-superseded-verdict-field.md).

```json
{"id": 41, "verdict": "보류", "state": "open", "fyi": [], "superseded_by": 43}
```

- **값.** 정수 하나, 서버가 읽은 그 대상의 **가장 새 명시 판정 핀의 번호**다. 바로 다음 새 판정이 아니다. 명시 판정이 셋(`#41`·`#42`·`#43`)이면 `#41` 과 `#42` 가 모두 `43` 을 말한다. 그 핀이 지금 판정이라는 보장은 아니다(아래 **명시 판정만 센다**).
- **명시 판정만 센다.** `verdict` 가 낱말 모양인 핀만 본다. 메모 첫 낱말로 판정을 적는 저장소 관례의 옛 판정 핀은 서버가 메모를 해석하지 않으므로([ADR-0021 D1](../adr/0021-verdict-pins.md#결정)) 대체하지도 대체되지도 않는다. 예를 들어 명시 판정 `#1`·`#2` 와 옛 꼴 `#3` 이면 서버는 `#1` 에만 `superseded_by: 2` 를 싣고 `#2`·`#3` 에는 필드가 없다. 옛 꼴까지 세는 에이전트의 순서 규칙은 `#3` 을 지금 판정으로 고른다.
- **있을 때.** `verdict` 가 낱말 모양인 핀에 같은 대상의 더 새 판정 핀이 있을 때만 있다. 지금 판정인 핀, 판정이 아닌 핀, 대상을 풀 수 없는 핀에는 필드가 없다(`null` 도 아니다). 저장하지 않고 읽을 때마다 계산한다. 변경 응답의 `pin`, `GET /api/pins/dropped`, 이벤트에는 없다.
- **세는 핀.** 지우지 않은 판정 핀 전부다(열림·검토 대기·완료). 상태, 작성자, 답글, 다시 열기는 순서에 들어가지 않고 번호가 순서다. 휴지통의 핀은 대체하지 않으며, 되살리면 다시 대체한다. 문서가 다르면 서로 세지 않는다.
- **대상.** 뷰어의 판정 순서와 같은 규칙으로 저장된 위치에서 읽는다([viewer.md](viewer.md) §판정 핀).

  | 문서 | 대상 | 대상이 없는 핀 |
  | --- | --- | --- |
  | 그림 문서 | `el.path[0]`. 그림 자체에 찍은 판정과 그 안의 요소에 찍은 옛 판정이 한 대상이다([ADR-0022 D1](../adr/0022-figure-verdict-target.md#결정)) | `el` 의 경로가 없다 |
  | 보기 전용 PDF | 쪽 전체 영역 핀의 `page`(§쪽 전체 대상) | 쪽 일부 영역, `est` 가 `true` 인 핀(표시가 이 PDF 위의 추정이다) |
  | LaTeX 문서 | 지금 위치로 푼 파일과 `lo`–`hi` | `stale` 인 핀, 영역 핀 |

  LaTeX 줄은 같은 줄이라도 같은 글에 대한 판정일 때만 센다. 두 핀이 모두 열려 있거나(서버가 지금 글에 줄을 맞춘다), 저장된 `anchor`(머리·꼬리 글과 오프셋)가 같아야 한다. 같다는 것은 JSON 값으로 같다는 뜻이다. 손으로 고친 오프셋이 객체면 키 순서는 보지 않고, 목록 `[0]` 과 문자열 `"[0]"`, `true` 와 `1` 은 다르다. 수는 뷰어가 읽는 대로 배정밀도 부동소수로 견준다. `1` 과 `1.0`, `2^53` 과 `2^53+1`, `10^21` 과 `1e21` 은 같고, 배정밀도에 담기지 않는 수(`1e400`)는 `null` 이다. 뷰어의 판정 순서도 같은 규칙으로 견준다. 닫힌 핀의 줄 번호는 옛 글의 것일 수 있어, 앵커가 다르면 대체되지 않는다. 같은 대상이어도 이 판단이 핀 쌍마다 달라서, 값이 가리키는 핀이 또 `superseded_by` 를 가질 수 있다. 그때도 이 핀은 대체됐다.
- **필드는 실행할 핀을 정하지 않는다.** 서버는 저장소의 대상 규칙(여러 줄 범위가 한 항목, 렌더를 건너 바뀌지 않는 대상 ID)도, 메모 첫 낱말 판정도 모른다. 그래서 값이 있는 핀은 더 새 명시 판정이 있으니 실행하지 않는다는 뜻일 뿐, 그 값 `N` 이 지금 판정이라는 뜻이 아니다. 에이전트는 값이 있어도 대상 풀기와 사람 담당·남이 처리 중인 핀 확인을 하고 닫기 직전에 다시 읽으며, 어느 핀을 실행할지는 옛 꼴까지 세는 순서 규칙(스킬의 `references/verdict-pins.md`)이 정한다. 필드가 없는 핀은 지금 판정이라는 뜻도 아니어서 이전처럼 센다. 서버는 어느 핀도 닫거나 합치지 않는다.
- **읽은 뒤에 바뀐다.** 사람이 더 새 판정을 지우거나 되살리면 값이 바뀐다. 에이전트가 pins.md 를 읽은 뒤 판정이 바뀌었을 수 있으므로, 실행을 내보내기(커밋·PR 머지) 직전에 다시 읽는다.

### 판정 핀과 이전 릴리스

`verdict` 를 모르는 0.4.x 서버는 이 필드를 유효한 모르는 필드로 읽고 되쓴다. 그래서 되돌려도 판정을 잃지 않는다. `tests/contracts/test_verdict_rollback.py` 가 v0.4.25 에서 이를 확인한다. 그 서버에는 `verdict_human`·`verdict_fixed` 거절과 `pins.md` 의 판정 표시가 없고, 판정 핀의 위치도 고칠 수 있다. 되돌린 동안에는 새 판정을 그 저장소의 첫 낱말 관례로 찍고 판정 핀의 위치를 고치지 않는다. `superseded_by` 와 `#N로 대체됨` 은 저장하지 않는 읽기 계산이라 되돌린 서버에서는 사라질 뿐 남는 것이 없다. 그동안에는 에이전트가 필드 없이 `?all=1` 로 순서를 센다.

## 닫을 때 사유 남기기

`POST /api/pins/{id}/close` 는 선택 본문으로 닫는 사유를 받는다.

```bash
curl -s -X POST http://127.0.0.1:<port>/api/pins/3/close \
  -H 'Content-Type: application/json' \
  -d '{"reply": "제목을 …로 바꿈", "ref": "PR #227 (abc1234)", "changes": [{"file": "main.tex", "lo": 12, "hi": 14}]}'
```

- **에이전트는 무엇을 고쳤는지와 커밋을 남긴다.** `reply` 에는 고친 내용(≤500자), `ref` 에는 참조(≤80자)를 적는다. 서버에는 둘 다 선택이다. 나중에 공저자가 닫힌 핀을 볼 때 원고를 다시 뒤지지 않고도 왜 닫혔는지 알 수 있다.
- **`base_rev`로 작업 기준을 확인한다.** 선택 정수이며 형식 검사는 `/edit`와 같다(`null` 등 잘못된 값은 `400 not_integer`). 보냈으면 열린 핀을 닫는 트랜잭션에서 지금 `rev`와 대조한다. 다르면 `409 {"error":"conflict","reason":"conflict","pin":<최신>}`로 답하고 핀과 알림을 바꾸지 않는다. 핀이 이미 닫혔으면 기존 응답을 돌려준다. 옛 서버는 이 선택 필드를 무시할 수 있으므로 에이전트는 쓰기 전에도 핀, 스레드, 담당·claim을 다시 읽는다. [ADR-0073](../adr/0073-pin-workflow-guards.md)
- **에이전트 규칙.** 에이전트는 닫을 때 늘 `changes` 를 보내고 `ref` 에 `PR #번호 (커밋 해시)` 를 적는다. 해시는 그 수정이 들어간 커밋이다. 원고 저장소가 PR을 스쿼시 머지하고 에이전트가 머지 뒤에 닫으면 `main` 의 머지 커밋이고, `changes` 의 번호도 그 커밋이 만든 판(머지된 `main`) 기준이다. 뷰어는 `ref` 의 해시로 커밋을 찾고, 그 커밋 안에서 `changes` 로 핀의 hunk를 고른다. 핀마다 커밋을 나누면 커밋이 곧 핀이라 더 좋지만 필수는 아니다. 서버가 강제하지는 않는다.
- **`changes`(0.3+, 서버에는 선택).** `[{file, lo, hi}]` 는 `ref` 의 커밋에서 **이 핀 때문에** 바꾼 줄 범위다. 줄 번호는 그 커밋 뒤(새 쪽) 기준이고, `file` 은 `pins.md` 위치 칸처럼 `--manuscript` 기준 상대 경로이거나 그 안의 절대 경로다. 목록이고 50개(`CLOSE_CHANGES_MAX`) 이하, 항목마다 `file`·`lo`·`hi` 세 필드만, `lo`·`hi` 는 `1 ≤ lo ≤ hi ≤ 1,000,000` 인 정수(불리언 아님), `file` 은 비어 있지 않고 1,024자 이하이며 NUL이 없고 풀어 쓴 경로가 원고 트리 안(원고 폴더 안이고 점으로 시작하는 이름 아래도, 원고 안에 둔 상태 폴더 아래도 아닌 곳, §요청 형식과 경계)이어야 한다. 어기면 `400` 이고 아무것도 바뀌지 않는다. 빈 목록은 없는 것과 같다. 첫 닫기에만 절대 경로로 풀어 `changes` 에 저장하고(그 닫기의 `done_at` 을 `changes_at` 에 함께), 다시 열기가 지운다. `GET /api/pins`·`/api/pins/{id}` 에 그대로 나오고 `pins.md` 에는 싣지 않는다.
- 본문이 없거나 비어 있으면(빈 문자열·공백만) 사유 없이 닫는다. 본문 없는 `curl -X POST …/close` 도 통과한다.
- 문자열이 아니거나 상한을 넘으면 `400` 이고 아무것도 바뀌지 않는다. 값은 다른 필드처럼 뷰어에서 `esc()` 로 이스케이프해 렌더한다.
- 성공하면 핀에 `close_reply`·`close_ref` 로 저장되고 닫힌 카드에 보인다. 같은 `ref` 를 가진 닫힌 핀은 UI가 묶어 보일 수 있다.
- 토큰 없는 에이전트의 `curl` 은 신원 헤더가 없으므로 `closed_by` 가 `{"login":"local","name":"로컬/에이전트"}` 로 남는다. 토큰을 붙이면 `{"login":"agent:<토큰 이름>","name":"<토큰 이름>"}` 이다(§인증).
- **파일을 감시하는 문서의 핀은 닫기 전에 고친 파일을 들여온다.** 대상은 정확히 이 세 조건을 모두 갖춘 닫기다. 검토 대기로 가고(에이전트의 닫기는 기본으로, 사람의 닫기는 `review: true` 를 보낼 때), 비어 있지 않은 `ref` 가 있고, 핀의 문서가 파일을 감시하는 문서(`watches_files`: 그림 문서와 보기 전용 PDF 문서)다. 보기 전용 PDF 문서의 핀도 여기에 든다. 서버는 이 닫기를 쓰기 전에 두 가지를 한다.
  - 먼저 `--git-pull` 인스턴스에서 원격 main을 한 번 당긴다. 60초 자동 확인과 같은 라운드이고 규칙도 같다. fast-forward만 하고, `main` 만, 깨끗한 트리에서만 당긴다([build-sync.md](build-sync.md) §자동 확인). 다만 다른 라운드(다른 닫기의 당기기, 자동 확인)가 당기는 중이거나 LaTeX 빌드가 도는 중이면, 미루지 않고 그것이 끝나기를 기다린 뒤 당긴다. 동시에 닫은 두 핀도 둘 다 머지된 그림으로 알린다.
  - 그다음 그 문서의 파일이 바뀌었으면 감시와 같은 가져오기(보기 전용 PDF는 다시 그리기)를 시작하고 끝나기를 기다린다. 감시 스레드가 이미 가져오는 중이면 그것을 기다린다.
  - 인스턴스 소유자가 빌드 명령을 정한 그림 문서([build-sync.md](build-sync.md) §그림 문서의 빌드 명령)는 그 당기기가 거절되지 않았으면 명령이 밀리지도 돌지도 않을 때까지 기다린다. 명령이 밀렸으면(마지막으로 돈 커밋이나 명령의 경로가 지금과 다르거나 실행이 끊겼으면) 명령을 돌리고 가져오는 빌드를 시작하고 그 빌드가 끝나기를 기다린다. 앞선 라운드나 LaTeX 재빌드가 이미 당겨 이 당기기가 새것을 찾지 못해도 그렇다.
  - 모두 합쳐 30초(`REFRESH_BUDGET_S`) 안에서만 기다린다. 빌드 명령이 있는 그림 문서는 여기에 `--build-timeout` 을 더한다. 에이전트는 `curl` 을 시간 제한 없이 부르고, 에이전트의 셸은 명령을 120초에 끊을 수 있기 때문이다. git 호출마다 남은 시간만 준다. 다만 시작한 merge는 끊지 않는다. 시간이 다 되면 그 자리에서 닫기를 쓰고 알린다. 하던 merge와 가져오기는 닫기와 상관없이 그대로 끝나고, 못 한 것은 감시가 뒤에 들여온다.
  - 당기기나 가져오기가 예외로 실패해도(디스크가 가득 찬 경우 등) 닫기는 막히지 않는다. 오류를 서버 로그(stderr)에 한 번 남기고 닫기를 쓰고 알린다.

  응답과 작성자의 알림(`review_requested`)은 갱신을 기다리는 만큼 늦어질 수 있다. 기다리는 동안 핀 잠금은 잡지 않는다. 그림 가져오기가 끝나지 않아 이전 판이 제공되는 동안에도 핀은 닫힐 수 있다. `--git-pull`이 꺼져 있으면 당기지 않는다. 세 조건 가운데 하나라도 빠진 닫기는 이 갱신을 하지 않는다.

- **그림 발행 상태.** 갱신 경로를 거친 그림 핀의 성공 응답에는 `publication`이 붙을 수 있다. `current`는 현재 로컬 PDF와 지도 쌍이 제공 중, `pending`은 쌍이 불일치하거나 아직 제공 전, `unknown`은 오류나 시간 초과 등으로 확인할 수 없다는 뜻이다. 새로 닫은 요청의 응답에만 싣고 핀에 저장하지 않는다. 원격 `ref`의 산출물임을 증명하지 않는다. 이전 정상 발행본은 새 결과를 가져오기 전까지 남는다. [ADR-0073](../adr/0073-pin-workflow-guards.md)

> **주의**
>
> 핀이 계속 닫혀 있는 동안 다시 닫으면 아무것도 바꾸지 않고 두 번째 호출의 `reply`·`ref`·`changes`는 버려진다. 그사이 핀이 다시 열리면 버전 없는 재전송으로 새 작업을 닫을 수 있다. 응답을 잃었으면 `GET /api/pins/{id}`에서 이전 스레드에 없던 닫기 기록과 현재 상태를 먼저 확인한다. 다시 보낼 때는 원래 요청이 반영 없이 끝났고 메모·스레드·담당·claim이 그대로인지 확인한다. 다시 연 뒤 새 사유로 닫는 규칙은 [domain.md](domain.md) §전이에 딸린 규칙에 있다.

## 스레드 (답글)

핀에는 고칠 곳만이 아니라 질문('구간이 0을 포함한다는 게 뭐지?')도 온다. 닫기 사유 한 칸으로는 되물을 수 없으므로, 핀마다 선택 필드 `thread` 를 두고 사람과 에이전트가 같은 경로(`POST /api/pins/{id}/reply`)로 글을 단다.

```bash
curl -s -X POST <base>/api/pins/12/reply -H 'Content-Type: application/json' -d '{"text": "95% 신뢰구간이다"}'
```

- `text` 는 앞뒤 공백을 걷은 뒤 1..1000자인 문자열이다. CRLF는 LF로 바꾸고, 줄바꿈·탭이 아닌 제어 문자는 뺀다.
- 틀린 입력은 `400`, 없는 id는 `200 {"ok": false}`, 답글이 이미 200건이면 `409 {"error":"full"}` 이다. 상태 전환 기록은 이 상한과 무관하게 붙는다.
- 메시지 모양은 `{id, by:{login,name,pic?}, at, text, mentions?, ev?, ref?}` 다. `id` 는 핀 안에서 1부터 오른다.
- 상태 전환도 스레드에 한 줄씩 남는다. `ev` 가 `close` 면 글은 닫기 사유이고 `ref` 가 붙는다. `reopen` 이면 글은 다시 연 이유다. 그 밖에 `confirm`, `assign`(§@태그·사람·이벤트)이 있다.
- 닫기 사유는 `close_reply`·`close_ref` 에도 그대로 적힌다. 스레드를 읽지 않는 클라이언트도 사유를 보게 하려는 것이다.
- 질문 핀은 답글을 단 뒤 따로 닫는다. 답글 응답을 잃으면 `GET /api/pins/{id}`에서 전송 전 스레드와 대조해 보낸 쪽과 본문이 같은 새 항목이 있는지 확인한다. 이미 반영됐거나 적용 여부가 모호하면 다시 보내지 않는다.

### 답글이 핀을 다시 여는 규칙 (0.2.2)

뷰어의 닫힌 핀에는 [답글] 하나만 있다. 답글이 핀을 다시 여는지는 서버의 순수 규칙이 정한다(`pins/lifecycle/rules.py`의 `reopens_on_reply`). 뷰어는 같은 규칙으로 답글 칸 아래 한 줄에 결과를 미리 보인다.

| 핀 상태 | 쓴 쪽 | 답글이 사람을 @태그하나 | 결과 |
| --- | --- | --- | --- |
| 검토 대기·완료 | 사람 | 아니오 | **다시 연다.** 답글은 `ev:reopen` 기록(다시 연 이유)이 되고, `POST /reopen` 과 똑같이 `review`·`confirmed_*`·`close_reply`·`close_ref` 를 지우고 `reopened_by`·`reopened_at` 을 남긴다. 이벤트도 같다(작성자에게 `reopened`) |
| 검토 대기·완료 | 사람 | 예 | 상태 그대로. 보통 답글이다(태그된 사람에게 `mention`) |
| 열림 | 누구나 | — | 상태 그대로 |
| 질문 핀 | 누구나 | — | 답으로 남는다. 상태 그대로 |

- **사람**은 에이전트가 아닌 신원이다. 토큰, 헤더 없는 루프백 요청, `agent` 역할인 사람은 에이전트라 규칙으로는 다시 열지 않는다.
- **토큰 없이 사람 신원으로 보내는 에이전트**(사람으로 로그인한 머신에서 테일넷 주소로 보내며 닫을 때 `"review": true` 를 넣는 에이전트, `--auth local` 인스턴스에 헤더 없는 `curl`)는 서버에게 사람이다. 그런 에이전트는 `pins.md` 요청자 줄의 사람이 내가 일하는 사용자일 때만 답글을 달고, 답글마다 `"reopen": false` 를 넣는다. 아니면 쓰지 말고 토큰을 요청한다(§pins.md 요청자 줄). `pins.md` 안내 줄(`REPLY_GUIDANCE`, 토큰 안내 줄 다음 줄)과 SKILL이 같은 말을 한다.
- **사람을 @태그한다**는 풀린 `mentions` 가 글쓴이 자신과 `agent` 역할인 계정을 빼고 하나라도 있다는 뜻이다. `@Codex 고쳐 주세요`처럼 에이전트 역할 계정을 부른 답글은 사람을 부른 것이 아니다.
- 본문의 선택 `reopen` 이 `true`/`false` 면 규칙보다 앞선다. 불리언이 아니면 `400` 이다. 열린 핀은 `reopen: true` 여도 바뀌지 않는다. 뷰어의 [상태 유지]가 `false` 를 보낸다.
- 응답은 `{ok, pin, msg, state, reopened}` 다(`state`·`reopened` 는 0.2.2+). `reopened` 가 참이면 `msg` 는 `ev:"reopen"` 기록이다.
- 다시 여는 답글에는 답글 200건 상한이 걸리지 않는다. 상태 전환 기록이기 때문이다.
- 다시 여는 답글도 보통 답글처럼 알린다. 작성자는 `reopened`, 이 글이 태그한 사람은 `mention`, 그 밖에 이 핀에서 불린 적 있는 사람은 `replied` 다. 한 사람이 둘을 받지 않는다.
- 다시 열린 핀은 `pins.md` 열린 표로 돌아온다. 번호 칸에 `다시 열림`, 메모 칸 뒤에 `다시 연 이유(<이름>): <답글>` 이 붙는다(§질문·다시 열림·사람에게 물은 핀).
- 핀 종류는 `kind_req`(`fix`|`question`, 없으면 `fix`)다. `POST /api/pin` 과 `/edit` 이 받고, `/edit` 은 닫힌 핀에서도 받는다. 범위 종류를 뜻하는 옛 `kind` 와는 다른 필드다.

## 검토 대기

흐름은 `close` → `review` → `confirm` 이다. 에이전트가 닫은 핀은 바로 완료가 아니라 검토 대기로 간다. 사람이 결과를 봤다는 기록을 남기기 위해서다. 상태와 전이의 규칙은 [domain.md](domain.md) §전이와 할 수 있는 쪽이 정본이고, 이 절은 요청과 응답이다.

| 전환 | 조건 | 결과 |
| --- | --- | --- |
| 닫기 | 에이전트: 토큰, 헤더 없는 루프백 요청(로컬 curl), `agent` 역할인 사람 | `done:true` + `review:true` = **검토 대기**. 헤더 없는 태그 장치는 거절된다(`403`. 헤더 없는 루프백 에이전트를 끈 인스턴스는 `401`, 허용 목록도 관리 모드도 없이 `--tailnet-agent` 를 켠 인스턴스는 헤더 없는 루프백 에이전트로 받는다 — §인증) |
| 닫기 | 사람(`editor`·`owner` 역할, `local` 방식의 소유자) | `done:true` = 완료(그 사람이 검토자다) |
| 닫기 | 본문 `"review": true`·`false` | 그 값을 따른다. 토큰 없이 테일넷 주소로 닫는 원격 에이전트는 그 기기 사람의 신원을 달고 가므로, 그 사람이 내가 일하는 사용자일 때만 닫고 `true` 를 보낸다(아니면 닫지 말고 토큰을 요청한다, §pins.md 요청자 줄). 같은 에이전트는 답글에 `"reopen": false` 를 넣는다(사람 신원의 답글은 닫힌 핀을 다시 연다, §답글이 핀을 다시 여는 규칙 (0.2.2)) |
| `POST /confirm` | 검토 대기 | `review` 를 지우고 `confirmed_by`·`confirmed_at` 을 남긴다(스레드 `ev:confirm`) |
| `POST /confirm` | 에이전트 역할의 요청(토큰, 헤더 없는 루프백 요청, `agent` 역할인 사람) | `403`, 메시지는 `확인은 사람이 합니다 — …` |
| `POST /confirm` | `viewer` 역할 | `403`(§인증의 역할 검사) |
| `POST /confirm` | 사람 신원으로 완료 / 열림 / 없음 | 멱등 `{ok:true}` / `409 {"error":"open"}` / `200 {"ok":false}` |
| `POST /confirm` 본문 `{"done_at": "<보여준 닫기의 done_at>"}` | 검토 대기·완료이고 그 값이 지금 닫기의 `done_at` 과 다름 | `409 {"error":"conflict","reason":"conflict","pin":<최신>}`. 아무것도 바꾸지 않는다. 같으면 본문이 없을 때와 같다. 문자열이 아니거나 비었거나 64자를 넘으면 `400 bad_done_at` |
| `POST /confirm` 본문 `{"close_id": <표시한 닫기 번호>}` | 검토 대기·완료이고 최신 `ev:close` 스레드 항목이 없거나 `id`가 다름 | `409 {"error":"conflict","reason":"conflict","pin":<최신>}`이고 아무것도 바뀌지 않는다. 양의 JSON 정수(예: `1`)가 아니면 `400 bad_close_id`다. `done_at`도 보냈으면 둘 다 맞아야 한다 |
| `POST /reopen` | 닫힌 핀(검토 대기·완료) | 열림. `review`·`confirmed_*`·`close_reply`·`close_ref` 를 지우고 스레드에 `ev:reopen` 을 남긴다. 선택 `{"reason"}`(≤1000자)이 그 글이다 |
| `POST /reply` | 닫힌 핀에 사람이, 사람을 @태그하지 않은 답글 | `POST /reopen` 과 같다. 답글이 그 글이다(§답글이 핀을 다시 여는 규칙 (0.2.2)) |

토큰은 늘 `agent` 역할이라 토큰으로는 확인할 수 없다.

> **핵심**
>
> 뷰어는 검토 카드나 변경 보기에 결과를 표시할 때의 `done_at`과 스레드의 닫기 번호를 기억해 보낸다. 스레드 번호는 같은 초에 다시 닫은 결과도 구별한다. `rev`는 원고 줄 맞춤에도 오르므로 확인 기준으로 쓰지 않는다. 닫기 번호가 없는 옛 기록은 `done_at`만 보낼 수 있다. 두 필드를 생략한 요청은 현재 닫기를 확인하고, 옛 서버는 `close_id`를 무시할 수 있다. `409 conflict` 뒤에는 최신 결과를 열어 다시 검토한다. [ADR-0073](../adr/0073-pin-workflow-guards.md)

- 검토 대기도 `done:true` 라서 `GET /api/pins`(열린 핀만)에 나오지 않고 `claim` 은 `409 done` 이다. `review` 가 없는 `done:true` 는 완료다([domain.md](domain.md) §전이에 딸린 규칙).
- **`/reopen`의 선택 `base_rev`.** 형식은 `/claim`과 같은 JSON 정수다. `null` 등 정수가 아닌 값은 `400 not_integer`다. 서버는 트랜잭션 안에서 재열기를 적용하기 전에 현재 `rev`와 대조한다. 다르면 `409 {"error":"conflict","reason":"conflict","pin":<최신>}`로 답하고 재열기나 스레드·알림 기록을 추가하지 않는다. `rev`가 오른 줄 위치 변경도 충돌할 수 있다. 값을 생략하면 기존 동작을 따르고, 옛 서버는 이 필드를 무시할 수 있다. [ADR-0074](../adr/0074-reopen-guards-completed-pin.md)
- 응답과 `GET /api/pins` 항목에는 계산 필드 `state`(`open`|`review`|`done`)가 붙는다. 저장하지 않는다. `/api/meta` 는 `n_open`·`n_review`·`n_done` 을 싣는다. `n_done` 은 완료만 센다.

## @태그·사람·이벤트

@태그는 뷰어 안에서만 사람을 부른다. GitHub, Telegram, 메일 같은 바깥 알림은 보내지 않는다. 대신 나중에 붙일 수 있게 `events.jsonl` 에 적어 둔다.

공통 사실은 세 모듈이 맡는다. [`src/limn/security/people_store.py`](../../src/limn/security/people_store.py) 가 `people.json` 의 항목 검사·저장 형식·기록(`record_person`)과 @태그 후보(`known_people`·`candidates`)를, [`src/limn/pins/mentions.py`](../../src/limn/pins/mentions.py) 가 `@이름` 풀기(`resolve_mentions`·`mention_hits`), 지금 차례(`thread_round`), `addressed`·`fyi`, 메모 태그와 재알림 간격(`tag_note`·`note_mention_targets`)을, [`src/limn/collaboration/events.py`](../../src/limn/collaboration/events.py) 가 이벤트 한 건과 받는 사람(`make_event`), 폴링이 고르는 이벤트(`events_since`), `events.jsonl` 쓰기·읽기(`EventLog`)를 맡는다. [`collaboration/`](../../src/limn/collaboration/directory.py)은 실행별 사람 파일·멘션 알림·이벤트 폴링과 `GET /api/people`의 역할·핀 스냅숏·응답을 연결한다. 파일 위치·잠금·시계는 `server.py` 가 넘긴다.

### 사람 목록

`<state_dir>/people.json` 은 `{"version":1,"people":[{login,name,pic?,first_seen,last_seen,role?}]}` 모양이다. @태그 후보이자 멤버 명단이다.

- 권한 검사를 통과하고 실제로 상태를 바꾼 POST의 사람만 적는다. `/`·전체 meta·폴링은 등록하지 않고, 위치를 고르기만 하는 POST나 실패·변경 없는 요청도 등록하지 않는다. `limn member add` 로 더한 사람도 있다. 에이전트(토큰 포함)는 적지 않는다.
- 선택 필드 `role` 은 `owner`·`editor`·`viewer`·`agent` 중 하나이고, 없으면 `editor` 다. `limn member` 로 정하며, 서버가 항목을 다시 써도 그대로 둔다(§인증). 처음 온 사람은 `role` 없이 적힌다. `local` 방식의 소유자만 `owner` 로 적힌다.
- 줄은 로그인만 읽을 수 있으면 그 사람의 줄이다. 이름·사진·시각이 글이 아니면(숫자·배열, 반쪽짜리 유니코드 문자) 그 필드만 없는 것으로 읽고 `role` 은 그대로 적용한다. 줄째로 버리면 `viewer` 로 적힌 사람이 명단 밖 사람, 곧 `editor` 가 되기 때문이다. 로그인이 없거나 글이 아닌 줄은 아무도 가리키지 않으므로 읽지 않고, 다음에 파일을 쓸 때 빠진다. 이 판이 모르는 필드는 그대로 다시 적는다.
- 한 로그인의 줄은 하나다. 파일을 손으로 고쳐 한 로그인의 줄이 여럿이면 그 사람의 역할은 마지막 줄이 정한다. 역할 변경과 제거(`limn member role`·`remove`, `POST /api/members/role`·`remove`, `/api/access/managed`)는 그 로그인의 줄 모두에 미치므로, 뺀 사람의 줄이 남아 계속 들어오는 일은 없다.
- 같은 이름·사진이면 실제 변경 때도 시각 기록을 10분에 한 번으로 묶는다. 줄이 없어도 들어오는 인스턴스(관리 모드도 `--members-only` 도 아닌 인스턴스)에서 그 10분 안에 명단에서 뺀 사람은, 마지막 기록에서 10분이 지난 뒤 처음 바꾼 때에 다시 적힌다. 마지막 기록이 지금보다 뒤의 시각이면(시계를 되돌린 때) 묶지 않고 적는다. `first_seen`·`last_seen`은 방문 시각이 아니라 기록된 실제 변경 시각이다. 이름·사진도 읽기만으로 갱신되지 않는다.
- 파일이 있는데 쓸 수 없으면(§역할) 사람을 기록하지 않고 파일도 건드리지 않는다. `limn member` 도 같은 판단으로 그런 파일을 거부한다. 그동안 @태그 후보는 핀에 나온 사람뿐이다.
- 관리 모드인 인스턴스에서는 이 파일이 **입장 명단**이기도 하다(§입장). 그래서 그런 인스턴스에서는 기록기가 줄을 아예 만들지 않는다 — 명단 밖 사람은 들어오지 못해 첫 변경을 할 수 없고, 들어온 사람의 요청으로도(그사이 소유자가 그 줄을 빼 버린, 아직 끝나지 않은 요청까지) 줄이 새로 생기지 않으며, 쓸 수 없는 `access.json` 과 `--auth local` 의 루프백 소유자도 마찬가지다. 있는 줄의 이름·사진·`last_seen` 은 그대로 갱신된다. 줄은 소유자가 `limn member add` 나 `POST /api/members/add`·`/api/access/managed` 로 명시해서만 생긴다. "줄을 만들지 않았다"는 결과도 위의 10분 묶음에 들어가므로(그러지 않으면 `--auth local` 소유자의 모든 변경이 아무것도 쓰지 않고 사람 잠금을 잡는다), 관리 모드를 끈 직후에는 그 사람의 줄이 바로 다음 변경이 아니라 묶음이 풀린 뒤의 변경에서 생길 수 있다. 멤버가 곧 입장이라 "기록은 남기고 입장만 끈다"는 필드는 두지 않는다 — 빠진 사람의 기록은 `audit.jsonl` 의 `member_removed` 줄과 핀에 남은 작성자로 남는다. 출처: [ADR-0055](../adr/0055-access-managed-from-the-viewer.md) D3·D4.
- `--members-only` 인스턴스에서도 줄이 곧 입장이므로 같은 규칙이다. 기록기는 `--allow` 에 없는 사람의 줄을 만들지 않고 있는 줄만 갱신한다. 그래서 요청이 도는 동안 소유자가 뺀 사람은 그 요청이 끝나도 명단에 돌아오지 않는다. 줄이 없어도 들어오는 사람(`--allow` 에 있는 로그인, `local` 방식의 소유자)은 첫 변경 뒤 적힌다. 줄이 입장을 정하는지는 `security/access.py` 의 `row_admits` 하나가 답한다.
- `GET /api/people` 은 이 파일과 핀의 작성자·행위자·스레드 글쓴이를 합쳐 준다. 여러 논문을 여는 홈에서는 그 가운데 이 논문을 볼 수 있는 사람만 준다([home.md](home.md) §논문을 볼 수 있는 사람). `@이름`과 `assignee`도 그 사람에게만 통한다.

저장된 기록도 핀 참여 이력도 없는 새 독자는 열기만 해서는 `/api/people`·`limn member list`·멘션 후보에 나타나지 않는다. 그 사람의 이름이나 전체 login을 `@`로 적어도 알림 대상으로 풀리지 않는다. 편집자는 첫 실제 변경 뒤 등록되고, 변경할 수 없는 `viewer`는 소유자가 `limn member add`로 명시 등록해야 한다. 기존 사람 행과 역할은 유지한다.

### @이름 풀기

서버가 글 속 `@이름` 을 로그인으로 푼다. 맞추는 대상은 다음 넷이다.

1. 이름 전체
2. 로그인
3. 로그인의 `@` 앞부분
4. 다른 사람과 겹치지 않는 이름 첫 단어

대소문자는 가리지 않는다. 한글 조사가 붙어도 된다(`@Bob님`). 자모나 악센트가 풀린 꼴(NFD, macOS의 파일 이름 등)과 합친 꼴(NFC)도 가리지 않는다. 서버는 이름을 합친 꼴로 내주고 글도 합친 꼴로 읽으며, 저장된 글은 바꾸지 않는다. 반면 다음은 태그가 아니다.

- `@` 앞이 글자인 경우. 메일 주소다.
- 영문 이름 뒤에 영문이 바로 이어지는 경우(`@Alicex`). 다른 말이다.

뷰어가 고른 로그인은 본문 `mentions`(≤10개)로 온다. 이것은 첫 단어가 여러 사람과 겹칠 때 가르는 힌트일 뿐이다. 글은 `@이름` 그대로 두고, 풀린 로그인은 핀(메모)의 `mentions` 와 메시지의 `mentions` 에 둔다. 글쓴이가 자기 자신을 태그하면 항상 뺀다. 자기 자신을 '부른 핀'으로 만들지 않기 위해서다. 메모가 이미 부른 사람은 그 `@이름` 이 메모에 남아 있는 동안 그대로 부른 사람이다. 메모의 다른 곳을 고치거나 덧붙인 쪽이 그 사람 자신이어도, 첫 단어가 겹쳐 힌트로 고른 이름인데 이번 편집이 힌트를 싣지 않았어도, 그 사람이 그사이 명단에서 빠져 아무도 그 이름을 모르게 됐어도 빠지지 않는다. 명단에서 빠진 사람을 부른 `@이름` 은 이름 첫 단어가 같은 다른 사람을 부르는 말로 바뀌지 않는다. 그 곁에 있던, 아직 아는 사람의 `@이름` 은 그 사람을 부르는 말 그대로다. 빠진 사람이 여럿이어도 지운 `@이름` 의 사람만 빠진다. 빠지면 그 사람에게 물은 질문 핀을 에이전트가 가져가고, 뒤의 답글이 그 사람에게 가지 않는다. 겹치는 이름을 이번 편집의 힌트가 다른 사람으로 고르면 그 사람으로 바뀌고 그 사람이 알림을 받는다. 그 힌트가 같은 글의 다른 `@이름` 이 부르는 사람이면 그 태그를 고른 것으로 보고, 겹치는 이름은 바꾸지 않는다.

### 사람에게 물은 핀 (옛 핀의 추론)

담당(`assignee`)이 없는 옛 핀은 태그로 누구에게 물었는지 추론한다. 계산 필드 `addressed` 는 메모의 `mentions` 와 지금 차례 스레드 글의 `mentions` 를 합친 것이다. "지금 차례"는 마지막 닫기 뒤, 다시 열렸으면 그 다시 엶부터다([viewer.md](viewer.md) §스레드와 검토).

- `addressed` 는 **질문(`kind_req=question`) 핀에서만** 채워진다. pins.md 번호 칸의 `→ @이름` 이 이것이고, 에이전트는 건너뛴다.
- 수정 요청(`fix`) 핀의 같은 재료는 `fyi` 필드에 담긴다. pins.md 에는 `참고 @이름` 으로만 보이고, 건너뛰지 않는다. 수정 요청 핀의 태그까지 `→ @이름` 으로 잡으면 FYI로 사람을 태그한 핀을 에이전트가 영영 건너뛰기 때문이다.
- 번호 칸 표시 우선순위는 `다시 열림` > `→ @이름` > `질문` 이다.

### 담당 (`assignee`)

`assignee` 는 누가 이 핀을 처리하는지 적은 값이다. `"agent"` 또는 사람 로그인이다. 글에서 짐작하는 건너뛰기 규칙은 모호하기 때문이다. 사람에게 맡긴 수정 요청(`… @Bob Park 확인 부탁합니다`)도 글만 보면 `참고 @Bob Park` 로 떠서 에이전트가 자기 일로 읽는다.

- `POST /api/pin` 과 `/edit` 이 받는다. `"agent"` 이거나 이 뷰어가 아는 사람(`GET /api/people`)의 로그인이 아니면 `400`(한국어 메시지)이다.
- `/edit` 은 닫힌 핀에서도 받는다. 담당이 바뀌면 스레드에 `ev:"assign"` 을 남긴다. 글은 `담당: @이름` 또는 `담당: 에이전트` 다. 만들 때의 담당은 스레드에 기록하지 않는다.
- 뷰어는 새 핀에 늘 담당을 적는다. @태그가 없으면 `agent` 다.

| 담당 | `addressed` | pins.md | 에이전트 | 알림 |
| --- | --- | --- | --- | --- |
| 사람 | `[그 사람]` | `→ @이름` | 건너뛴다 | 그 사람의 [나를 부른 핀]·`나를 부름`에 뜬다. 담당이 된 사람에게 `assigned` 이벤트 |
| `agent` | `[]` | 메모·지금 차례의 @태그가 모두 `fyi` → `참고 @이름` | 처리한다 | @태그된 사람에게 `mention` |
| 없음(옛 핀) | 위 추론(질문 핀의 @태그) | 질문 핀 `→ @이름`, 수정 요청 핀 `참고 @이름` | 추론대로 | @태그된 사람에게 `mention` |

옛 핀은 읽을 때 이관 쓰기를 하지 않는다. 어느 경우든 @태그된 사람에게는 `mention` 알림이 간다.

### 이벤트 (`events.jsonl`)

`<state_dir>/events.jsonl` 은 한 줄에 한 건인 추가 전용 기록이다. 레코드 모양은 `{seq, type, pin, doc, to:[login], by:{login,name}, at, ts, kind_req?, msg?, excerpt?}` 다.

| `type` | 언제 | `to` |
| --- | --- | --- |
| `mention` | 답글이나 다시 연 이유가 누군가를 @태그함. 전에 불린 사람이어도 **매번** 간다. 메모 저장·수정은 @태그 횟수가 전보다 늘어난 사람에게 간다(새 핀은 태그된 모두). 그래서 `@이름` 옆의 오타만 고치면 아무도 받지 않고, `note_append` 로 `@이름` 을 다시 쓰면 받는다. 단 메모에서 온 mention 은 (행위자, 받는 사람, 핀)마다 10분에 한 번이다(아래) | 태그된 사람(글쓴이 자신은 빠진다) |
| `review_requested` | 핀이 검토 대기로 감 | 작성자 |
| `replied` | 답글 | 작성자 + 이 핀에서 불린 적 있는 사람. 단 이 답글이 @태그한 사람은 빠진다. 그 사람은 `mention` 하나만 받는다. 한 글로 한 사람이 두 알림을 받지 않는다 |
| `reopened` | 닫힌 핀을 다시 엶 | 작성자. 다시 연 이유가 작성자를 @태그하면 `mention` 하나만 받는다 |
| `assigned` | 핀을 만들거나 고치며 담당을 사람으로 정함(바뀔 때만) | 새 담당 |
| `cleared` | 소유자가 `/api/clear` 로 모든 핀을 지움 | 아무도 아님(`to` 는 `[]`). 알림이 아니라 감사 기록이다. `pin`·`doc` 대신 `n`(보관한 핀 수)과 `archive`(보관본 이름)를 싣는다. 이 기록은 5000건 회전에 밀려날 수 있어서 `audit.jsonl` 에도 남긴다 |
| `dropped` | 핀을 휴지통으로 보냄 | 작성자(작성자 자신이 지웠으면 기록하지 않는다). `excerpt` 는 메모다. 뷰어는 [되살리기]를 단 알림으로 보인다 |
| `purged` | 소유자가 휴지통에서 영구 삭제함 | 아무도 아님(`to` 는 `[]`). `cleared` 처럼 감사 기록이다. `pin` 과 `by` 만 싣는다 |

- `to` 에서 행위자 자신과 `local` 은 빠진다. `to` 가 비면 기록하지 않는다. `cleared`·`purged` 만 예외로 `to` 가 비어도 남긴다.
- `doc` 은 그 핀이 속한 문서의 키다(§문서 매개변수). `doc` 이 없는 옛 핀은 첫 문서로 읽는다. 0.3.5 이하가 쓴 기록에서는 새 줄 핀의 `mention`·`assigned` 가 핀의 문서 대신 첫 문서의 키를 싣고 있을 수 있다. 이미 쓰인 기록은 고치지 않는다.
- 핀 쓰기가 커밋된 뒤, 잠금 아래에서 파일 전체를 원자적으로 바꿔 쓴다. 앞부분은 그대로 두므로 추가 전용이 유지된다.
- **읽을 때.** `seq` 가 정수인 JSON 객체 한 줄이 한 건이다. 응답에 실을 수 없는 줄(NaN·무한대, 반쪽짜리 유니코드 문자, 지나치게 깊은 중첩)은 건너뛴다. `to` 는 목록일 때만 사람을 가리키고, 객체가 아닌 `by` 와 글이 아닌 `doc` 은 없는 것으로 읽는다. 손으로 고친 한 줄이 모두의 폴링을 막거나 엉뚱한 사람에게 가지 않게 하기 위해서다.
- 최근 5000건만 남긴다. 그래도 `seq` 는 계속 오른다. 소비자는 바이트 위치가 아니라 `seq` 로 따라온다. 오래 남아야 하는 감사 기록은 §감사 기록 (`audit.jsonl`)에 따로 쓴다.
- **메모 mention 의 재알림 간격.** 메모 저장·수정·`note_append` 가 보내는 `mention` 은 (행위자 로그인, 받는 사람 로그인, 핀 번호)마다 10분(`NOTE_MENTION_COOLDOWN_S`)에 한 번만 기록한다. 편집할 수 있는 사람이 메모의 `@Bob` 을 지웠다 다시 쓰기를 되풀이하면 편집마다 Bob 에게 알림이 가고, 메모 수정은 `edited_at` 말고는 흔적을 남기지 않기 때문이다. 판단은 `events.jsonl` 에 남은 기록으로 한다. 메모에서 온 `mention` 은 `msg` 가 없고, 답글·다시 연 이유의 `mention` 은 스레드 글 번호 `msg` 를 싣는다. 걸러진 알림은 쓰지 않으므로 10분은 마지막으로 보낸 알림부터 잰다. 시계를 되돌려 그 기록이 지금보다 뒤의 시각이 됐어도 10분 안이면 같게 거르고, 더 멀면 거르지 않는다. 핀의 `mentions` 필드(메모가 부른 사람)는 그대로 갱신된다. 답글과 다시 연 이유는 보이는 스레드 글을 남기므로 매번 간다.

## 감사 기록 (`audit.jsonl`)

`<state_dir>/audit.jsonl`(0.3.1+) 은 되돌릴 수 없는 일과 소유자·운영자의 일을 적는 추가 전용 기록이다. 실행 정본은 [`src/limn/security/audit.py`](../../src/limn/security/audit.py) 의 `audit_entry`·`append_audit`·`os_actor` 다. `events.jsonl` 은 최근 5000건만 남겨 알림이 쌓이면 누가 모든 핀을 지웠는지(`cleared`)가 밀려나므로, 이 파일은 Limn이 자르거나 다시 쓰지 않는다. 한 줄에 JSON 하나다.

```json
{"at": "2026-09-26 10:12:03", "ts": 1790392323.412, "action": "cleared", "by": {"login": "alice@example.com", "name": "Alice Kim"}, "via": "http", "details": {"n": 42, "archive": "pins_260926_101203.jsonl.bak"}}
```

| `action` | 언제 | `via` | `by` | `details` |
| --- | --- | --- | --- | --- |
| `cleared` | 소유자가 `/api/clear` 로 모든 핀을 지움 | `http` | 요청한 사람 | `{n, archive}` |
| `purged` | 소유자가 휴지통에서 영구 삭제함 | `http` | 요청한 사람 | `{pin}` |
| `token_created` · `token_revoked` | `limn token create` · `revoke` | `cli` | 명령을 돌린 OS 계정 | `{id, name}`. 토큰 원문과 해시는 적지 않는다 |
| `member_added` | `limn member add`, 또는 소유자가 화면에서 더함(`/api/members/add`·전환) | `cli`·`http` | OS 계정 또는 요청한 소유자 | `{login, role}` |
| `member_role` | `limn member role` 또는 소유자의 화면이 실제 역할을 바꿈(`/api/members/role`·전환) | `cli`·`http` | OS 계정 또는 요청한 소유자 | `{login, role, previous_role}`. 같은 역할로 다시 정하면 적지 않는다 |
| `member_removed` | `limn member remove`, 또는 소유자가 화면에서 뺌(`/api/members/remove`·전환) | `cli`·`http` | OS 계정 또는 요청한 소유자 | `{login, previous_role}` |
| `access_managed` | 소유자가 `/api/access/managed` 로 접근 관리를 켜거나 끔 | `http` | 요청한 사람 | `{managed, by}` — 쓴 플래그 값과 그 소유자의 로그인. 플래그를 쓴 뒤에 적으므로 같은 누름의 `member_*` 줄 다음이고, 플래그 쓰기가 실패하면 없다 |

- `at` 은 서버 현지 시각 문자열(`now_str` 모양), `ts` 는 같은 순간의 epoch 초다. `by` 는 `{login, name}` 만 싣는다. `cli` 의 `by` 는 `$USER` 가 아니라 프로세스 uid 의 계정 이름이다.
- 일이 끝난 뒤에 적는다. 거부된 요청(`400`·`403`·`404`), 없는 토큰·멤버를 고른 명령은 적지 않는다.
- 쓰기는 `.audit.lock` 프로세스 간 잠금 아래에서 `O_APPEND` 로 줄을 덧붙이고 `fsync` 한다. 앞의 바이트는 읽지 못하는 줄이어도 고치지 않는다. 디스크가 차거나 전원이 끊겨 끝나지 않은 줄이 남았으면 다음 기록은 새 줄에서 시작한다. 파일은 권한 `0600` 으로 만들고, 이미 있으면 `0600` 으로 좁힌다. 심볼릭 링크를 따라가지 않는다.
- 쓰기가 실패하면 서버 로그(stderr)에 경고만 남기고 일은 그대로 끝난다. 이미 일어난 일을 되돌리지 않는다.
- `cleared`·`purged` 는 `events.jsonl` 에도 이벤트로 쓴다. 뷰어와 API는 이 파일을 읽지 않는다. 회전이 없으므로 오래 쓰면 운영자가 옮겨 보관한다(드문 일만 적어서 크게 늘지 않는다).
- 0.3.0 이하로 되돌려도 된다. 그 서버와 `limn` 명령은 이 파일을 모르고 열지 않으며, 되돌린 동안의 일은 적히지 않는다.

## 브라우저 알림 커서

`/api/meta` 는 라이트 여부와 관계없이 늘 `ev_seq`(`events.jsonl` 의 마지막 `seq`)를 싣는다. `ev=<마지막으로 본 seq>` 를 붙이면 그 뒤의 이벤트 가운데 다음 조건을 모두 만족하는 것을 `events` 로 싣는다.

- `type` 이 `mention`, `review_requested`, `replied`, `reopened`, `assigned`, `dropped` 중 하나다.
- `to` 에 **지금 요청자**(사람의 로그인)가 들어 있다.
- 행위자가 요청자 자신이 아니다.

최대 20건(가장 최근 것부터 20건)을 싣고, 항목마다 `doc_name` 을 더한다. 에이전트 요청(토큰 포함)은 늘 빈 목록이다. `ev` 가 정수가 아니면 `400` 이다. 이 조회는 읽기만 하므로 라이트 폴링의 쓰기 없음 계약이 그대로 선다. 뷰어 쪽 규칙은 [viewer.md](viewer.md) §브라우저 알림에 있다.

## 원격 에이전트 진입점 (`GET /pins.md`)

공저자의 에이전트는 서버 머신에 로그인하지 않고 테일넷 주소나 공개 이름(`--public-host`)으로만 닿는다. 그래서 디스크의 `<state_dir>/pins.md` 를 파일로 열 수 없다. `GET /pins.md` 는 같은 내용을 HTTP로 내고, 안내 줄을 요청이 도착한 `Host` 에 맞춘다.

```bash
curl -s -H "Authorization: Bearer $LIMN_TOKEN" https://<기기>.<tailnet>.ts.net:<port>/pins.md
```

원격 에이전트도 토큰을 붙인다(§인증). 토큰을 붙이면 어디서 붙든 에이전트로 기록되고, 닫기가 검토 대기로 간다. 토큰 없이 테일넷 주소로 오면 `tailscale serve` 가 그 기기의 테일넷 사용자 신원을 붙인다. 사람 계정으로 로그인한 기기라면 그 사람의 신원이 붙는다. 그 신원은 그 기기에 로그인한 테일넷 계정이지 기기 앞의 사람이 아니다. 그래서 그 사람이 내가 일하는 사용자일 때만 그 신원으로 쓰고, 닫을 때 본문에 `"review": true` 를 넣는다(§검토 대기). 누구로 기록되는지는 응답 머리말의 요청자 줄이 알려 준다(§pins.md 요청자 줄). 그 사람이 내가 일하는 사용자가 아니면 쓰지 말고 토큰을 요청한다. **태그 장치**(서버, CI 러너)에는 신원이 없어서, 토큰 없는 요청은 거절된다(`403`. 헤더 없는 루프백 에이전트를 끈 인스턴스는 `401` 이고, 허용 목록도 관리 모드도 없이 `--tailnet-agent` 를 켠 인스턴스만 헤더 없는 루프백 에이전트로 받는다 — §인증, §헤더 없는 루프백 에이전트). 그러니 원격 에이전트는 토큰을 쓰는 것이 기본이다.

- `GET /api/pins` 처럼 저장된 핀(`snapshot_pins()`)으로 렌더하고 줄을 다시 맞추지 않는다. 그래서 원고를 고친 직후에는 유지 실행이 줄을 맞추기 전의 번호일 수 있다(§GET의 영속 무효과).
- 바뀌는 것은 base URL과 요청자 줄이다. 요청자 줄은 그 요청의 신원을 적는다(§pins.md 요청자 줄). base URL은 close 예시와 다른 안내 줄과 `## 제안 문안` 절의 정본 안내도 같은 base URL을 쓴다. `Host` 가 `*.ts.net` 이면 포트까지 `Host` 그대로 쓴 `https://<Host>` 다. `--public-host` 로 준 이름이면 `https://<이름>` 이고, 설정한 포트가 443이 아니면 `:<포트>` 가 붙는다. 루프백이면 `http://127.0.0.1:<port>` 다.
- 원격일 때는 안내 문단에 `원격: curl -s <base>/pins.md` 한 줄이 더 붙는다. 루프백에는 없다. 루프백 쪽은 이미 그 파일을 직접 읽고 있기 때문이다.
- 원격일 때는 인증 안내 줄에 토큰 파일 구절(§pins.md 안내 줄)이 붙지 않는다. 그 파일은 서버 머신에만 있다.
- 디스크의 `<state_dir>/pins.md` 는 이 요청과 무관하게 항상 루프백 base로 쓰고, 요청자 줄 자리에는 요청자 없음 줄을 둔다. 다른 세션이 그 파일을 직접 읽어도 안내가 바뀌지 않고, 어느 요청의 신원도 그 파일에 들어가지 않는다.
- Host·Origin 검사는 다른 `GET` 과 같다([operations.md](operations.md) §Host·Origin 검사). 낯선 Host는 `403` 이다.

## 처리 중 표시 (claim)

작성자 쪽과 공저자 쪽의 두 에이전트가 같은 핀을 동시에 고칠 수 있다. `POST /api/pins/{id}/claim` 은 이 충돌을 줄이는 표시다. **잠금이 아니라 TTL이 있는 낙관적 표시**라서 다른 쪽이 그 핀을 닫거나 강제로 다시 잡는 것을 막지 않는다. 이 규칙과 "고치기 직전에 그 핀만 claim, `처리 중(…)` 은 건너뛰기" 관례는 [domain.md](domain.md) §전이에 딸린 규칙에 있다. 이 절은 요청과 응답의 계약이다.

```bash
curl -s -X POST http://127.0.0.1:<port>/api/pins/3/claim -H 'Content-Type: application/json' -d '{"eta_min": 15}'
curl -s -X POST http://127.0.0.1:<port>/api/pins/3/unclaim
```

### claim 요청 본문

| 칸 | 범위 | 뜻 |
| --- | --- | --- |
| `eta_min` | 1..240 | **처리 예상 시간(견적)**. 레코드에 `eta_ts = 지금 + eta_min×60`(epoch 초)으로 저장한다. 견적 기준은 [SKILL.md](../../skills/limn/SKILL.md) §Processing pins 4단계 |
| `base_rev` | 정수 | 선택. claim을 바꾸는 트랜잭션이 현재 `rev`와 대조한다. 다르면 기존 상태와 claim을 판정하기 전에 `409 {"error":"conflict","reason":"conflict","pin":<최신>}`로 답한다. 형식 검사는 `/edit`와 같다 |
| `ttl_min` | 1..120 | **잠금 자동 해제**까지의 시간(안전장치). 생략하면 `eta_min` 이 있을 때 `min(120, max(30, eta_min×2))`, 없으면 120. 상한 120은 멈춘 에이전트가 한나절 동안 핀을 쥐지 않게 하려는 것이다 |

세 칸 모두 선택이다. 시간 값이 정수가 아니거나 1보다 작으면 `400` 이고 아무것도 바뀌지 않는다. **상한을 넘는 값은 거부하지 않고 상한으로 깎는다.** 예를 들어 `ttl_min` 480은 120, `eta_min` 300은 240이 된다. 큰 값으로 잡던 에이전트가 같은 값으로 연장하다 `400` 을 받아 작업이 깨지지 않게 하려는 것이다. 응답의 `ttl_min_applied`(늘)와 `eta_min_applied`(`eta_min` 을 보냈을 때)가 실제로 적용한 값이다.

### 신원·연장·충돌

- 신원은 §인증과 같은 방식으로 정한다. 토큰이면 `agent:<토큰 이름>`, 헤더로 온 사람이면 그 사람, 헤더 없는 루프백 요청이면 `로컬/에이전트` 다. 토큰 이름이 다르면 다른 신원이라서, 두 에이전트에게 토큰을 따로 주면 서로의 claim이 `409` 로 갈린다.
- **같은 신원이 다시 걸면 연장**이다. 같은 토큰을 쓰는 세션끼리는 구별하지 않으므로, 세션마다 맡을 핀을 나누거나 토큰 이름을 다르게 쓴다. 에이전트는 스스로 잡은 claim만 연장한다. `claim_until` 을 지금부터 다시 잰다. `eta_min` 을 주면 `eta_ts` 도 지금부터 새 견적으로 바꾸고, 안 주면 앞 견적을 둔다. 시작 시각(`claimed_at`·`claim_ts`)은 그대로이고 `rev` 가 1 오른다.
- **다른 신원이 유효한(만료 안 된) claim을 쥐고 있으면 `409`** 다. 본문은 `{"error":"claimed","claimed_by":{...},"claim_until":...,"eta_ts":...}` 다.
- 새로 잡으면 옛 `eta_ts` 는 지운다. 만료된 남의 claim을 새로 잡는 경우도 같다.
- 닫힌 핀에 claim을 걸면 `409 {"error":"done","pin":...}`. 없는 id는 다른 경로처럼 `200 {"ok": false}` 다.
- `unclaim` 은 claim을 건 신원과 무관하게 지운다. 막는 것은 역할 검사뿐이라 `viewer` 역할의 `unclaim` 은 `403` 이다.
- `close` 와 `drop` 은 claim 필드를 함께 지운다. 그래서 에이전트는 처리를 포기하거나 사용자에게 넘길 때만 `unclaim` 을 부른다.

### 시각 필드

`claim_until`·`claim_ts`·`eta_ts` 는 epoch 초다. 브라우저 시간대와 무관하게 비교하기 위해서다([build-sync.md](build-sync.md) §위치 추정 (`est`)과 같은 이유).

이름이 `*_at` 이 아닌 것은 일부러다. 레코드 검증(`pins/record.py` 의 `fits_record`)은 `*_at` 을 문자열 시각으로 본다. 숫자인 `*_at` 필드를 쓰면, 이 필드를 모르는 이전 버전 서버가 그 레코드를 깨진 줄로 버린다.

- 가장 긴 claim의 두 배(4시간)보다 더 먼 `claim_until` 은 만료된 것으로 본다. 앞서 가던 서버 시계로 잡은 뒤 시계가 바로잡힌 claim이라, 그대로 믿으면 그 시계가 앞섰던 만큼 아무도 핀을 잡지 못한다. `limn wait` 도 같은 규칙으로 판정한다. 저장값은 그대로라서, `claim_until` 만 보는 뷰어 카드는 다음에 누가 핀을 잡거나 풀 때까지 처리 중으로 보인다.
- 만료된 claim은 모든 표시에서 없는 것으로 본다. `<state_dir>/pins.md`, 뷰어 카드, 충돌 판정이 모두 그렇다. 저장값 자체는 다음 쓰기 때 정리될 뿐이다.
- 저장된 `claim_until` 이 유한하지 않은 값(예: Infinity)이면 응답이 그 값을 `null` 로 주므로, 뷰어는 그 claim을 없는 것으로 보여 주지만 서버는 저장값을 그대로 쥐고 있다.
- `claim_ts` 가 없는 옛 claim은 `GET /api/pins` 가 `claimed_at`(서버 현지 시각 문자열)을 epoch로 풀어 계산 필드 `claim_ts` 로 싣는다. 저장하지 않는다.

### 표시

`<state_dir>/pins.md` 번호 칸에는 유효한 claim이 있으면 `처리 중(<이름>, 약 15분)` 이 붙는다(§pins.md 형식). 분은 남은 견적을 5분 단위로 올린 값이다. 견적은 대략이기 때문이다. 견적을 넘겼으면 `예상 초과` 가 붙고, 견적 없이 잡았거나 저장된 견적이 유한한 시각이 아니면 `처리 중(<이름>)` 이다.

뷰어 카드의 호박색 점과 배지(`처리 중 · 약 15분 · 20:40쯤` 등)는 [viewer.md](viewer.md) §상태 표현에 있다. **뷰어에는 claim을 거는 버튼이 없다.** claim은 에이전트 전용 동작이고, 뷰어는 표시를 지우는 [풀기] 버튼(unclaim)만 보인다.

## 겹친 핀과 덧붙이기

같은 파일의 열린 핀 두 개가 겹칠 수 있다. 한쪽이 다른 쪽 범위 안에 통째로 들거나, 일부만 걸치는 경우다. 이때 `GET /api/pins` 와 `POST /api/pick` 응답에 계산 필드 `rel`·`overlaps` 가 붙는다. 이 값은 **저장하지 않고** 요청마다 다시 계산한다. 서버는 겹친 핀을 자동으로 합치지 않는다.

- `rel: [{"id", "rel": "inside"|"contains"|"partial"}]` 은 저장된 핀끼리의 관계다. 그 핀을 기준으로 다른 핀과의 관계를 적는다. 범위가 완전히 같으면 id가 작은 쪽을 `contains`(바깥)로 본다.
- `overlaps` 는 pick과 `/api/overlaps` 응답에 붙는다. 모양은 `[{"id","lo","hi","rel": "equal"|"inside"|"contains"|"partial"}]` 이고, 저장 전 선택을 기준으로 한 관계(`selection_rel`)다.

| `rel` | 뜻 |
| --- | --- |
| `equal` | 범위가 같다. 같은 문단·환경을 다시 찍는 가장 흔한 중복이다 |
| `inside` | 선택이 기존 핀 안에 든다 |
| `contains` | 선택이 기존 핀을 감싼다 |
| `partial` | 일부만 걸친다 |

### 뷰어의 배너

- **범위가 바뀔 때마다 다시 센다.** 뷰어는 드래그, 단계 전환, 원문 발췌에서 줄을 바꿀 때마다 이 탭의 열린 핀 목록으로 같은 규칙(`overlapsFor`·`rangeRelation`)을 돌린다. 회귀 테스트가 이 규칙을 서버 구현과 대조한다. pick 순간에만 세면 [문단] 단계로 바꿔 기존 핀과 똑같은 범위를 만들어도 배너가 안 떠 중복 핀이 저장되기 때문이다.
- 서버가 본 겹친 핀이 이 탭 목록에 없으면 목록을 다시 받는다. 다른 사람이 방금 저장한 경우다.
- 네 관계 모두 배너 대상이다. 대표 하나를 이 순서로 고른다: 같은 범위 > 안(가장 좁은 바깥 핀) > 감쌈(가장 넓은 안쪽 핀) > 걸침(id가 가장 작은 것).
- 문구가 관계를 밝힌다: `열린 핀 #4와 같은 범위입니다 (L405-L406)` / `… #4 범위 안입니다` / `… #4를 감쌉니다` / `… #4와 일부 겹칩니다`. 조사는 숫자 읽기로 가린다. 버튼은 `[#4 메모에 덧붙이기] [별도 핀으로 저장]` 이다.
- "덧붙이기"는 `note_append` 로 기존 핀에 붙이고(§핀 수정 (`/api/pins/{id}/edit`)), 지금 선택은 새 핀으로 만들지 않는다.
- [별도 핀으로 저장]은 **그 핀과의 그 관계**만 끈다. 범위를 바꿔 관계가 달라지면 다시 알리고, 다음 드래그에서는 초기화한다.

`<state_dir>/pins.md` 번호 칸의 `#N과 같은 범위`, `#N 범위 안`, `#N과 일부 겹침` 이 이 계산의 대표값이다(§pins.md 형식). 뷰어 카드 배지도 같은 말과 같은 규칙을 쓴다.

## 줄 핀의 상자 (`boxes`)

LaTeX·Typst 원고의 줄 핀은 그 줄 범위가 PDF에서 차지하는 영역을 함께 받는다. 뷰어가 쪽 위에 그리는 상자이고, 규칙과 근거는 [domain.md](domain.md) §줄 핀의 상자 — 범위가 차지하는 영역, 결정은 [ADR-0049](../adr/0049-pin-marks-follow-the-range.md)에 있다. 계약은 **더하기만** 한다. 기존 필드의 뜻과 모양은 그대로다.

**모양.** `boxes` 는 조각 목록이고, 조각마다 쪽(1부터)과 **그 쪽 대비** 비율 상자다.

```json
"boxes": [{"page": 3, "frac": [0.09, 0.42, 0.81, 0.08]}, {"page": 4, "frac": [0.09, 0.08, 0.81, 0.05]}]
```

`frac` 은 `[x, y, w, h]` 이고 쪽 왼쪽 위를 원점으로 한다. 조각은 `(쪽, y, x)` 순서다 — 첫 조각은 가장 앞 쪽의 가장 위 조각이고, 단 하나로 조판한 문서에서는 그것이 범위의 머리다. 두 단에서는 아니다. 단 1 아래에서 단 2 위로 이어지는 문단은 단 2 조각이 쪽에서 더 위에 있어 먼저 온다. 쪽마다 그 쪽의 크기로 나눈 값이라, 쪽 크기가 다른 문서에서도 조각이 제 쪽에 맞는다.

**구하지 못하면 필드가 없다. 빈 목록이 아니다.** 클라이언트는 그 없음을 보고 제 폴백으로 간다. `[]` 를 보내면 "조각이 없는 상자"로 읽혀 폴백할 때인지 알 수 없다. 빈 목록은 어디에도 싣지 않는다.

**핀 목록에서는 아직 재지 못한 상자도 없다.** 새 빌드나 서버 시작 뒤의 목록은 모르는 상자를 5초까지만 재고, 남은 핀은 `boxes` 없이 답한다. 남은 상자를 모두 재면 `GET /api/meta?light=1` 의 `pins_rev` 가 핀 파일의 변경 없이도 바뀐다. 그때 목록을 다시 읽으면 상자가 있다. `GET /api/pins/{id}` 는 기다렸다가 상자와 함께 답한다.

**snippet 의 상자는 `&boxes=1` 로 달라고 해야 온다.** 재는 비용이 호출 하나당 프로세스 하나라 그렇다. 단계마다 그 범위의 글줄 수만큼 `synctex view` 를 돌리므로(35쪽 문서에서 호출 하나 13ms) 40줄 환경 안의 핀이면 사다리 한 벌이 0.5초다. 사다리만 필요한 클라이언트가 있다 — 뷰어의 편집 카드는 카드를 열 때와 저장·위치 다시 잡기 뒤마다 `levels=1` 로 원문과 사다리를 읽지만 상자는 쓰지 않는다(저장된 핀의 마크는 핀 목록이 답한다). 플래그가 없으면 그 카드는 쓰지 않을 상자를 사다리마다 재지 않는다. 플래그를 모르는 클라이언트는 상자 없는 사다리를 받는다 — 상자는 구하지 못하면 없는 필드이고, 그 없음이 이미 폴백 신호다(바로 위).

**snippet 의 답은 어느 빌드로 쟀는지를 적는다 (`boxes_build`).** 서버가 답할 때 화면에 올라 있던 쪽 폴더 이름(`/api/meta` 의 `pages_build` 와 같은 값)이고, 사다리 다음 `text` 앞에 온다. 상자를 달라고 했고(`levels=1&boxes=1`) 잴 쪽이 있는 빌드가 있었을 때만 붙는다 — 사다리만 묻는 요청은 이 필드가 없던 때와 같은 바이트를 받는다. 상자는 그 빌드가 찍은 쪽 위의 자리인데, 요청이 오가는 사이에 빌드가 끝나면 서버는 **답할 때의 화면 빌드**로 재고 클라이언트는 아직 앞 빌드를 보이고 있다. 그래서 클라이언트가 물을 때 믿던 빌드로 적어 두면 그 조각을 제 것이 아닌 쪽 위에 그린다. 답이 빌드를 적으므로 클라이언트는 그 이름을 지금 보이는 빌드와 견주어 쓸지 기다릴지 정한다([viewer.md](viewer.md) §패널 정리). **이 필드가 없을 때는 두 가지다.** 상자를 달라고 하지 않은 요청(`boxes=1` 이 없거나 `levels=1` 이 없는 요청)과, 잴 쪽이 있는 빌드가 없었던 요청(쪽이 없는 Markdown·텍스트 문서, 쪽을 남기지 않은 빌드)이다. 그 둘뿐이다 — **상자를 하나도 재지 못한 답에는 붙는다.** 그 빌드가 읽은 줄이 없거나 범위가 한도를 넘어 "상자 없음" 인 것도 그 빌드에 대한 답이기 때문이다. 그래서 폴백 신호는 여전히 `boxes` 의 없음이고(바로 위 **구하지 못하면 필드가 없다**), `boxes_build` 는 그 답이 어느 빌드에 대한 것인지만 말한다. `boxes_build` 는 있고 `boxes` 는 없는 답은 "이 빌드로 재 보니 상자가 없다" 이고, 둘 다 없는 답은 "잴 빌드가 없었다" 다.

**세 답에 붙는다.**

| 답 | 어디에 |
| --- | --- |
| `POST /api/pick` | `levels` 의 **기본 단계**(`default_level` 인 칸) 하나. 다른 단계에는 싣지 않는다 — 호출 하나가 프로세스 하나라 드래그의 임계 경로에서 사다리 전체를 재면 사람이 기다린다 |
| `GET /api/snippet?levels=1&boxes=1` | **모든 단계**. 작성 중인 선택이 범위를 정할 때마다 부르는 경로다. `levels=1` 이 없으면 단계가 없으므로 상자도 없고, 그림 문서와 `.bib` 파일의 `raw` 단계 하나에도 싣지 않는다 — TeX이 찍은 줄이 아니라 그림을 그린 스크립트나 서지 파일의 줄이다 |
| `GET /api/pins`·`/api/pins/{id}` | LaTeX·Typst 줄 핀의 레코드. 계산 필드 자리이고 `fyi`·`superseded_by` 다음에 온다(§핀 읽기) |

**저장하지 않는다.** `POST /api/pin` 의 저장 필드 화이트리스트는 바뀌지 않았고, `boxes` 를 보내면 모르는 필드처럼 버린다. 읽을 때마다 계산하므로 재빌드로 쪽 배치가 바뀌어도 핀 파일은 쓰이지 않고 `rev` 도 오르지 않는다. 휴지통 목록과 변경 요청의 응답 `pin` 에는 붙지 않는다(`est` 와 같다).

**상자가 없는 핀.**

- 그림 핀은 `mark`·`mark_page`·`el_sync` 를 그대로 받고 `boxes` 를 받지 않는다(§그림 문서의 pick·핀). 그림의 마크는 요소 지도에서 오므로 출처가 다르고, 모양도 달라서 이름을 나눴다.
- 영역 핀(`lo`·`hi` 가 없는 핀)에는 줄 범위가 없다.
- `.bib` 항목의 핀은 자리가 추정(`est`)일 때만 항목이 찍힌 줄의 상자를 받는다. 고른 빌드가 화면에 있으면 드래그한 `frac` 이 마크다. 새 빌드에서 그 항목을 확실히 찾지 못해도 없다([domain.md](domain.md) §참고문헌 항목).
- 쪽이 없는 문서(Markdown·텍스트)와 쪽을 남기지 않은 빌드는 잴 상자가 없다. 쪽 하나의 크기만 알 수 없으면 그 쪽의 조각만 빠지고 나머지 쪽의 조각은 그대로 온다([domain.md](domain.md) §줄 핀의 상자 — 범위가 차지하는 영역).
- 그 빌드가 읽은 줄을 남기지 않았거나 범위가 그 줄에 그대로 서 있지 않으면 상자를 내지 않는다([domain.md](domain.md) §줄 핀의 상자 — 범위가 차지하는 영역의 표).
- **핀 목록은 핀의 `anchor` 가 저장된 줄에 서 있지 않으면 상자를 내지 않는다.** 머리 줄이 `lo + head_off` 에, 꼬리 줄이 `hi − tail_off` 에 있어야 한다. 줄 맞춤은 열린 핀만 하므로, 원고가 고쳐진 뒤 닫힌 핀(검토 대기·완료)과 위치 잃은 핀(`stale`)의 `lo`/`hi` 는 다른 글을 가리킬 수 있다. 그 번호의 상자는 핀이 쥐지 않은 글을 덮으므로 싣지 않는다. `anchor` 가 없거나 비었거나 핀의 파일을 찾거나 읽지 못해도 같다. 상태를 가리지 않는 한 규칙이고, 응답의 `lo`/`hi` 는 여전히 저장값이다 — 닫힌 핀의 줄은 닫은 때의 기록이다([domain.md](domain.md) §줄 핀의 상자 — 범위가 차지하는 영역, [ADR-0057](../adr/0057-line-boxes-where-the-anchor-stands.md)). 클라이언트는 다른 "상자 없음"과 같이 폴백한다. 뷰어는 `est` 가 참인 그런 핀을 쪽 위에 그리지 않고 카드에 '과거 위치'를 보인다([viewer.md](viewer.md) §핀 마크의 조각).

## 보기 전용 PDF 문서의 pick·핀

`kind:"pdf"` 문서는 LaTeX 원고가 없는 PDF라 SyncTeX이 없다. 그래서 줄 범위 대신 쪽과 영역으로 핀을 찍는다.

**pick.** `doc` 이 보기 전용인 `POST /api/pick` 은 좌표를 받아 `{doc, kind:"region", view_only:true, page, frac, pdf, name, quote, n_chars, warn, overlaps:[], pdf_build}` 를 돌려준다. `quote` 는 영역 글자다(pdftotext, 공백 정규화, 160자). `frac` 을 안 보냈으면 좌표로 만든다. 줄 범위(`lo`·`hi`·`levels`)는 없다.

**핀 만들기.** `POST /api/pin` 은 `{doc, page, frac, note?, quote?, pdf_build?}` 를 받는다.

- `frac` 은 필수이고 LaTeX 핀보다 엄하다. 숫자 4개, 쪽 안 0..1, 넓이 > 0 이어야 한다.
- `page` 는 1..쪽 수다.
- `file`·`lo`·`hi`·`scope` 를 보내면 `400` 이다.
- 저장 레코드는 `{id, doc, pdf:<절대경로>, name, kind:"region", page, frac, quote?, note, at, author, rev, pdf_build}` 다. `file`·`lo`·`hi`·`anchor` 가 없다.

**그 밖의 경로.**

- `/edit` 은 메모(`note`·`note_append`)와 영역 다시 잡기(`loc:{page, frac, quote?}`)만 받는다. `lo`·`hi`·`scope`·`kind` 는 `400` 이다.
- 닫기, claim, drop은 LaTeX 핀과 같다.
- `POST /api/rebuild` 는 `400` 이다. 재빌드가 없고, 파일이 바뀌면 쪽을 저절로 다시 그린다([build-sync.md](build-sync.md) §보기 전용 PDF 문서).
- `/api/snippet` 도 `400` 이다.

**그림 문서.** `kind:"figure"` 문서는 줄 핀을 받는다. 이 절의 영역 답과 영역 핀은 그림 문서에서 줄을 줄 수 없을 때만 나온다(§그림 문서의 pick·핀).

## 그림 문서의 pick·핀

`kind:"figure"` 문서는 그림 저장소가 낸 PDF와 요소 지도(`limn-figure-map/1`)를 가져온 문서다. 핀은 그림을 그린 코드의 줄 핀이고, 선택 필드 `el` 로 어느 요소인지 적는다. 되짚는 규칙은 [domain.md](domain.md) §그림 문서의 요소 pick 에 있다.

**pick.** 요청 형식은 원고와 같다. 그 빌드(`pdf_build`)의 지도로 줄을 찾으면 원고 pick 과 같은 키를 같은 순서로 주고(`page` 는 드래그한 쪽), 끝에 `el`·`path_names`(0.4.13+)·`fill`·`rival`(0.4.33+)과 그 줄을 센 스크립트의 판 `src_mtime`(§고른 판 (`src_mtime`))을 이 순서로 더한다.

| 필드 | 값 |
| --- | --- |
| `file`·`name` | 고른 요소의 `src.file` 을 이 서버 머신에서 읽은 절대경로와 그 파일 이름. 그림 스크립트다 |
| `lo`·`hi`·`raw_lo`·`raw_hi` | 기본 단계의 `src` 줄, 곧 그 스크립트에서 고른 요소를 부른 줄. `raw_*` 도 같은 값이다. 원고 pick처럼 **지금 스크립트**의 줄이다. 그 빌드를 가져온 뒤 스크립트가 고쳐졌으면 서버가 지도의 범위를 지금 스크립트로 옮긴다(`levels` 의 단계마다 같다, [domain.md](domain.md) §그림 문서의 요소 pick) |
| `via` | `map` |
| `score` | 고른 요소가 드래그를 품은 몫(`cover`, `\|드래그 ∩ 요소\| / \|드래그\|`). 소수 둘째 자리로 준다 |
| `kind` | `el:<부품>`(`el:MonthCell`, 부품 이름이 없으면 `el:?`, 부품 이름은 77자에서 자른다). 그림 전체를 골랐으면 `figure` |
| `levels` | 사다리 단계마다 `{level, lo, hi, n, label, snippet, el, merged?}`. `level` 은 `el`·`el2`…`el8`·`fig` |
| `default_level` | `el`. 그림 전체를 골랐으면 `fig` |
| `quote` | 고른 요소의 `label`, 없으면 `""` |
| `overlaps` | 기본 단계의 줄과 겹치는 같은 파일의 열린 핀(§겹친 핀과 덧붙이기) |
| `el` | `{id, path, label?, part?, impl?: {file, lo, hi}, frac}`. `path` 는 뿌리부터 그 요소까지의 id, `impl` 은 공통 부품(구현)의 줄이고 `impl.file` 은 문서 폴더 기준 상대 경로, `frac` 은 이 빌드에서 그 요소의 영역 `[x, y, w, h]` 다 |
| `path_names` | (0.4.13+) `el.path` 의 id마다 하나씩, 지도가 그 요소에 준 사람이 읽을 이름. 그 요소의 `label`, 없으면 `part`, 둘 다 없으면 `""` 다(그림의 뿌리는 보통 `""`). 뷰어의 위치 줄이 단계가 없는 상위 요소까지 이름으로 적을 때 쓴다(`B2 › 달력 › 7월`). 저장하는 `el` 의 필드가 아니다. pick 의 `el` 을 그대로 `POST /api/pin` 에 보내도 되고, 모르는 키처럼 버려진다 |
| `fill` | (0.4.33+) 드래그가 고른 요소를 덮은 몫(`\|드래그 ∩ 요소\| / \|요소\|`, 요소 쪽에서 잰 비율). 소수 둘째 자리로 준다. 작은 요소(범례·축 이름·눈금)를 여유 있게 둘러 끌면 `score` 는 낮아도 `fill` 은 1이다 |
| `rival` | (0.4.33+) 불리언. 고른 요소와 다투는 요소가 있다. 고른 요소의 조상도 자손도 아닌 요소 가운데, 후보(`COVER_MIN` 이상을 가진 요소, 얇은 요소는 선택 판정용 상자로 잰다)이면서 드래그를 `score` 에서 0.1 이내로 품거나, 드래그에 90% 이상 덮인 요소가 있으면 `true` 다. 겹친 두 형제가 각각 드래그를 품어 하나가 말없이 이긴 경우, 드래그 안에 통째로 든 작은 요소 옆의 큰 상자를 고른 경우가 그렇다. 에이전트는 `true` 인 답의 고른 요소를 확정으로 읽지 않는다 |
| `warn` | 고른 요소의 `score`(줄이기 전 값)가 0.3 미만이면 약한 일치 문장이고, 쪽을 다시 그리는 중이면 그 문장이 이어진다. 원고 pick 의 오래된 PDF·두 경로 불일치 문장은 없다. 아무것도 없으면 `""` |

**줄을 줄 수 없으면 영역 답을 준다.** 보기 전용 PDF 의 답(`{doc, kind:"region", view_only:true, page, frac, pdf, name, quote, n_chars, warn, overlaps:[], pdf_build}`)과 같은 모양이다. 이 답의 `view_only: true` 는 그 답이 영역뿐이고 코드 줄이 없다는 뜻이다. `/api/docs` 의 `view_only` 는 문서의 능력이고 그림 문서에서는 `false` 다. 줄을 줄 수 없는 경우는 둘이다.

- 지도를 읽지 못한다: 그 빌드에 지도 사본이 없거나, 지도가 검사를 어겼거나, 그 쪽이 지도에 없다. 이때 답에 `el` 이 없다.
- 고른 요소의 코드 줄을 줄 수 없다: 요소에 `src` 가 없거나, 그 파일을 문서 폴더 안에서 읽지 못하거나, 그 줄이 지금 스크립트에 서 있지 않다(그 코드가 지워졌거나 줄 범위가 파일을 넘는다). 이때 답에 그 요소의 `el` 과 `path_names` 가 붙는다.

두 경우 `warn` 은 이유 문장으로 시작한다. 이유는 그 한국어 문장으로만 드러나고, 답에 이유 코드 필드는 없다(`figure_map_unavailable`·`element_without_source` 는 서버 안의 이름이다). 두 경우를 기계가 가르려면 답에 `el` 이 있는지 본다. `quote` 는 그 빌드의 PDF 사본에서 pdftotext 로 뽑은 영역 글자다. 영역 답과 영역 핀의 PDF 는 다음과 같다.

- pick의 `pdf` 는 드래그한 빌드(`pdf_build`)의 지도가 가리키는 PDF의 원고 폴더 기준 경로이고, `name` 은 그 파일 이름이다. 영역 글자는 그 빌드의 PDF 사본에서 뽑는다.
- 저장 레코드의 `pdf` 는 화면 빌드의 지도가 가리키는 PDF의 절대경로이고, `name` 은 그 파일 이름이다.
- 그 빌드에 읽을 수 있는 지도가 없거나 지도의 `pdf` 가 문서 폴더 밖이면, 두 값 모두 지도 파일을 적는다. 문서 폴더 밖의 경로는 적지 않는다.

**핀 만들기.** `POST /api/pin` 은 두 모양을 받는다.

- 줄 핀: 원고 핀과 같은 필드에 `el` 을 더한다. `via` 는 `map` 도 받고, `scope` 는 `el`…`el8`·`fig` 도 받는다.
- 영역 핀: `file`·`lo`·`hi` 가 모두 없으면 영역 핀이고, 보기 전용 핀과 같은 필드(`page`·`frac`·`note`·`quote`·`pdf_build`)에 `el` 을 더한다. `scope` 를 함께 보내면 `400 no_source_lines` 다. 이 셋 가운데 일부만 보내면 줄 핀으로 본다.

`fill`·`rival` 은 `score` 처럼 pick 답을 그대로 `POST /api/pin`·`/edit` 의 `loc` 에 보내면 핀에 저장되고, 뷰어가 카드의 `위치 불확실` 배지를 판정하는 데 쓴다(없는 옛 핀은 `score` 만 본다). `fill` 은 유한수, `rival` 은 불리언이고 어기면 `400`(`not_number`·`bad_rival`)이다. 줄 범위를 고치는 편집은 `via`·`score` 와 함께 둘도 지운다. 에이전트는 보내지 않아도 된다.

`el` 은 그림 문서에서만 저장하고, 다른 문서에서는 모르는 필드처럼 버린다. `el` 은 pick 이 준 모양이어야 하고, 어기면 `400 bad_el` 이다.

- `id` 는 비어 있지 않은 문자열이다.
- `path` 는 `id` 로 끝나는 비어 있지 않은 문자열의 목록이고 1개 이상 64개 이하다.
- `label`·`part` 는 문자열이다. 빈 문자열은 보내지 않은 것으로 친다.
- `impl` 은 `{file, lo, hi}` 이다. `file` 은 정규 상대 경로(`/` 로 시작하지 않고, 빈 조각·`.`·`..`·역슬래시·NUL 이 없다)이고 1024자 이하이며, `1 ≤ lo ≤ hi ≤ 1000000` 이다.
- `frac` 은 있으면 쪽 안의 유한수 4개다(넓이 > 0).
- `id`·`path` 의 각 항목·`label`·`part` 는 200자 이하다.

`el` 안의 모르는 키는 버린다. `el` 없이 `file`·`lo`·`hi` 만 보낸 에이전트의 핀도 받는다. 그 핀은 요소 없는 줄 핀이다. `doc` 없이 `file` 만 보내면 문서를 가리는 규칙은 §문서 매개변수 (`doc=`) 에 있다. 줄 핀의 anchor 는 그 파일 종류의 주석 줄을 건너뛰고 뜬다(`.py` 는 `#`, 그 밖은 `%`).

**수정.** `el` 은 위치 필드다. `/edit` 의 `loc` 도 `el` 을 받고, 다른 위치 필드처럼 `loc` 에 `el` 이 없으면 핀의 `el` 이 지워진다. `lo`·`hi` 만 고치는 편집은 `el` 을 그대로 둔다. `/edit` 는 영역 핀을 줄 핀으로, 줄 핀을 영역 핀으로 바꾸지 않는다. 코드가 생기거나 사라졌으면 새로 찍는다(§핀 수정 (`/api/pins/{id}/edit`)).

**읽을 때 계산하는 필드.** `GET /api/pins` 와 `/api/pins/{id}` 는 `el` 이 있는 핀에 그 문서의 지금 화면 빌드의 지도로 계산한 필드를 붙인다. `rel`·`est`·`doc`·`state`·`addressed`·`fyi` 다음에 이 순서로 온다. 이 필드는 저장하지 않고, 다시 렌더해도 `rev` 가 오르지 않는다.

| 필드 | 뜻 |
| --- | --- |
| `mark` | 그 요소의 지금 영역 `[x, y, w, h]` |
| `mark_page` | 그 요소가 지금 있는 쪽 |
| `el_sync` | `ok`(핀의 쪽과 같은 쪽, 찍은 때 영역), `moved`(옮김), `lost`(지도에 없음. 이때 `mark`·`mark_page` 는 없다) |

지도를 읽지 못하는 핀과 `el` 이 없는 핀에는 세 필드가 모두 없다. 휴지통 목록과 변경 요청의 응답 `pin` 에는 붙지 않는다(`est` 와 같다). `ok` 와 `moved` 를 가르는 규칙은 [domain.md](domain.md) §그림 핀의 요소 위치 — 읽을 때 계산한다 에 있다.

**편집 카드의 사다리.** `GET /api/snippet?levels=1` 은 그림 문서의 파일에 대해 `raw` 단계 하나만 준다(`default_level` 도 `raw`). 문단·환경 단계는 LaTeX 원고의 규칙이라 그림 스크립트에 뜻이 없고, 요소 사다리는 pick 답에만 있다. 이 사다리로 줄을 조정해도 핀의 `el` 은 그대로다.

**그 밖의 경로.** 닫기·claim·drop 은 원고 핀과 같다. `POST /api/rebuild` 는 `400` 이다. 그림은 그림 저장소에서 다시 렌더하고, Limn 이 새 PDF와 지도를 가져와 쪽을 다시 그린다. 인스턴스 소유자가 그 문서에 빌드 명령을 정했으면 `POST /api/rebuild` 는 그 명령을 돌리고 가져온다. 머지 뒤 당기기와 `ref` 닫기도 그 명령을 돌리므로 에이전트는 재빌드를 부르지 않아도 된다([build-sync.md](build-sync.md) §그림 문서의 빌드 명령).

## 그림 요소 지도 (`limn-figure-map/1`)

그림 문서([domain.md](domain.md) §그림 문서)의 요소 지도는 그림 저장소가 쓰고 Limn이 읽는 생산자 계약이다. Limn은 지도를 만든 도구를 모른다. 형식은 더하기만 한다. 이 판이 모르는 키는 무시하고, 뜻을 바꾸는 변경은 `format` 의 판 번호를 올린다. 서버는 지도를 가져와 빌드마다 보관하고, pick이 요소를 고르고 핀의 요소가 어디로 옮겼는지 따라가는 데 쓴다([build-sync.md](build-sync.md) §그림 문서, §그림 문서의 pick·핀).

```json
{
  "format": "limn-figure-map/1",
  "pdf": "figures.pdf",
  "pdf_sha256": "<PDF 바이트의 SHA-256, 소문자 16진 64자>",
  "pages": [
    {
      "page": 1,
      "figure": "B2",
      "title": "Deployment calendar",
      "elements": [
        {"id": "B2", "frac": [0, 0, 1, 1],
         "src": {"file": "src/B2_calendar.py", "lo": 12, "hi": 140}},
        {"id": "B2/calendar", "parent": "B2", "part": "CalendarStrip", "label": "달력",
         "frac": [0.06, 0.18, 0.88, 0.12],
         "src": {"file": "src/B2_calendar.py", "lo": 80, "hi": 97}},
        {"id": "B2/calendar/m07", "parent": "B2/calendar", "part": "MonthCell", "label": "7월",
         "frac": [0.47, 0.18, 0.07, 0.12],
         "src": {"file": "src/B2_calendar.py", "lo": 88, "hi": 95},
         "impl": {"file": "lib/components.py", "lo": 410, "hi": 470}}
      ]
    }
  ]
}
```

| 필드 | 규칙 |
| --- | --- |
| `format` | `"limn-figure-map/1"` |
| `pdf` | 지도 파일이 있는 폴더 기준 상대 경로, 1024자 이하. `..` 로 지도 폴더를 벗어나도 되지만 문서 폴더 안이어야 한다 |
| `pdf_sha256` | 지도가 설명하는 PDF 바이트의 SHA-256. 소문자 16진 64자 |
| `pages[].page` | 1부터 세는 쪽 번호. 지도 안에서 겹치지 않는다 |
| `pages[].figure` | 그림 id. 그 쪽의 뿌리 요소 id와 같다. 200자 이하 |
| `pages[].title` | 선택. 그림 제목. 200자 이하 |
| `pages[].verdict` | 선택. JSON `false` 면 그 쪽은 판정을 받지 않는다(목록·연구 질문·지운 그림 쪽). 다른 값이나 없음은 판정을 받는다. 화면용 신호라 검사하지 않고, 서버는 그 쪽의 판정 핀도 거르지 않는다 |
| `elements[].id` | 비어 있지 않은 문자열, 200자 이하. 지도 전체에서 유일하다. 다시 렌더해도 같은 뜻의 요소는 같은 id를 받는다 |
| `elements[].parent` | 같은 쪽 요소의 id. 뿌리만 없다(또는 `null`). 순환이 없고, 뿌리부터 그 요소까지의 id는 둘 다 세어 64개(`MAP_MAX_DEPTH`) 이하다 |
| `elements[].frac` | `[x, y, w, h]`. 쪽 폭·높이에 대한 비율이고 원점은 왼쪽 위다. 뿌리는 `[0, 0, 1, 1]` 이다 |
| `elements[].src` | 선택. 그 요소를 부른 코드 `{file, lo, hi}`. `file` 은 문서 폴더 기준 상대 경로(`/` 구분)이고 1024자 이하다. `lo`·`hi` 는 `1 ≤ lo ≤ hi ≤ 1000000` 이다. 코드 줄이 없는 벡터 그래픽의 요소는 뺀다 |
| `elements[].impl` | 선택. 공통 부품을 구현한 코드. `src` 와 같은 모양이다 |
| `elements[].part`, `elements[].label` | 선택. 사람에게 보이는 이름. 200자 이하 |
| 그림 몸체 `<figure>/@figure` | 선택. id가 그 쪽의 그림 id 뒤에 `/@figure` 를 붙인 요소는 머리·글 칸·캡션을 뺀 그림 자체다. 있으면 뷰어가 그 쪽으로 이동할 때 그 위끝에 도착한다([viewer.md](viewer.md) §그림 쪽 도착). 다른 요소와 같은 규칙으로 검사하고, 없어도 지도는 그대로 유효하다 |

**검사.** 서버는 지도를 읽을 때 아래를 이 순서로 본다. 쪽과 요소는 지도에 적힌 순서대로 본다. 처음 어긴 규칙 하나로 지도 전체를 받지 않는다. 괄호 안은 서버 로그에 남는 이유 코드다. 로그의 설명은 어긴 곳(`pages[0].elements[7].frac`)과 그 요소의 id를 함께 적는다.

1. 파일이 16 MiB 이하다(`too_large`). 크기는 해석 전에 본다.
2. UTF-8 JSON이고 같은 키가 두 번 나오지 않는다(`not_json`). 맨 위는 객체다(`bad_shape`).
3. `format` 이 맞다(`bad_format`).
4. `pdf` 는 비어 있지 않은 1024자(`MAP_MAX_PATH`) 이하 문자열이고, `pdf_sha256` 은 소문자 16진 64자이고, `pages` 는 목록이다(`bad_shape`).
5. 쪽마다: 쪽은 객체다(`bad_shape`). 쪽 번호는 1 이상의 정수이고 앞 쪽과 겹치지 않는다(`bad_page`). `figure` 는 비어 있지 않은 문자열이고 `title` 은 없거나 문자열이며, 둘 다 200자(`MAP_MAX_TEXT`, 바이트가 아니라 글자 수) 이하다(`bad_shape`). `elements` 는 목록이다(`bad_shape`). 요소는 5000개까지다(`too_many_elements`). 개수는 요소를 읽기 전에 센다.
6. 그 쪽의 요소마다: 요소는 객체이고 `id` 는 비어 있지 않은 200자 이하 문자열이다(`bad_shape`). id가 지도 전체에서 유일하다(`duplicate_id`). `parent` 는 없거나 `null` 이거나 비어 있지 않은 문자열이다(`bad_shape`). `frac` 은 유한수 넷이고 `x ≥ -1e-6`, `y ≥ -1e-6`, `w ≥ 0`, `h ≥ 0`, `x + w ≤ 1 + 1e-6`, `y + h ≤ 1 + 1e-6` 이다(`bad_frac`). 쪽 가장자리에 닿은 상자를 `1 - y1 / H` 로 계산하면 `-2.2e-16` 이 자주 나온다. 0보다 작은 `x`·`y` 는 반대쪽 변을 그대로 두고 0으로 맞춰 받는다. `w` 와 `h` 가 둘 다 0일 수는 없다. 하나만 0인 상자는 곧은 선(축, 눈금선, 기준선)이다. 그리는 도구가 재는 상자에는 선의 굵기가 없으므로, 그 축으로 쪽 길이의 0.1%(`LINE_THICKNESS`)를 선 둘레에 주어 받는다. 이 규칙 이전의 Limn은 폭이나 높이가 0인 상자가 있는 지도를 받지 않는다. `src` 를 보고 `impl` 을 같은 규칙으로 본다. 각각 없거나 `null` 이거나 `{file, lo, hi}` 이고, `file` 은 1024자 이하 문자열, `lo`·`hi` 는 `1 ≤ lo ≤ hi ≤ 1000000`(`MAP_MAX_LINE`)인 정수다(`bad_shape`). 그 `file` 은 정규 상대 경로다. `/` 로 시작하거나 끝나지 않고, 빈 조각·`.`·`..` 조각·역슬래시·NUL이 없다(`path_outside`). 지도를 받을 때 보는 것은 이 모양뿐이다. 그 경로가 문서 폴더 안을 가리키는지, 파일이 있는지는 보지 않는다. 끝으로 `part`·`label` 은 없거나 200자 이하 문자열이다(`bad_shape`).
7. 그 쪽의 요소를 다 읽은 뒤: `parent` 없는 요소가 정확히 하나이고, 그 id가 `figure`, `frac` 이 `[0, 0, 1, 1]` 이다(`no_root`). 모든 `parent` 가 같은 쪽 요소를 가리키고 순환이 없다. 뿌리부터 어느 요소까지든 id는 둘 다 세어 64개(`MAP_MAX_DEPTH`) 이하다(`bad_parent`).

글자 수 200자 상한은 핀이 그 이름을 저장하기 때문이다. 경로 길이·줄 번호·깊이의 상한도 같은 이유로 둔다. 받은 지도의 어느 요소든 핀에 그대로 담을 수 있어야 하기 때문이다. `pdf` 는 이 검사에서 모양만 본다. 그 PDF가 문서 폴더 밖이면 지도는 받되 가져오기가 미룬다([build-sync.md](build-sync.md) §그림 문서). `src.file` 은 이 검사에서 모양만 보고, 문서 폴더 안에서 읽을 수 있는지는 pick이 그 스크립트를 읽을 때 정한다. 문서 폴더 안이고 점으로 시작하는 이름 아래가 아니어야 하며, 심볼릭 링크는 푼 뒤에 본다. 폴더 밖으로 이어지거나 없는 스크립트는 그 스크립트가 그린 요소만 줄을 주지 못하고(pick이 영역으로 답한다), 지도 전체는 그대로 받는다. `impl.file` 은 데이터다. 핀에 저장되고 pins.md에 글자로 적힐 뿐 열리지 않으므로 모양만 본다. 그래서 같은 지도 바이트는 언제 읽어도 같은 판정이다.

**쓰는 순서.** 생산자는 PDF를 먼저 쓰고, 지도는 마지막에 원자적으로 바꾼다(임시 파일에 쓰고 이름 바꾸기). 순서가 달라도 `pdf_sha256` 이 맞을 때만 가져오므로, 어긋난 짝이 화면에 오르지는 않는다. 이 순서로 쓰는 코드와 id·상자를 짓는 법은 스킬의 [figure-map.md](../../skills/limn/references/figure-map.md)에 있고, 그 코드가 쓴 지도를 이 판이 받는지는 [`test_figure_map.py`](../../src/limn/builds/tests/test_figure_map.py)의 `WrittenGuide`가 본다.

**쪽 사실.** `GET /api/meta`(라이트 폴링 포함)의 `pages[i]` 는 그 빌드의 지도에 `i + 1` 쪽이 있으면 `{name, pt_w, pt_h}` 뒤에 그 쪽의 사실을 더 싣는다. 지도를 읽지 못하는 빌드, 지도에 없는 쪽, 다른 종류의 문서는 세 키 그대로다. 지도 사본은 실행별 파싱 캐시로 읽고, 지도가 가리키는 다른 파일은 열지 않는다. 출처: [ADR-0022 D3](../adr/0022-figure-verdict-target.md#결정).

| 필드 | 값 |
| --- | --- |
| `figure` | 그 쪽의 그림 id(뿌리 요소 id). 늘 붙는다 |
| `title` | 지도의 `title`. 지도에 있을 때만 붙는다 |
| `verdict` | `false`. 지도가 그 쪽에 `"verdict": false` 를 적었을 때만 붙는다. 뷰어는 그 쪽의 판정 줄과 작성 패널의 판정 낱말을 내지 않는다([viewer.md](viewer.md) §판정 핀) |
| `figure_top` | 그 쪽의 그림 몸체(`<figure>/@figure`) 위끝, 쪽 높이에 대한 비율. 몸체가 있을 때만 붙는다. 뷰어는 그 쪽에 이 위끝으로 도착한다([viewer.md](viewer.md) §그림 쪽 도착) |
| `figure_above` | 그 쪽의 다른 요소 가운데 `figure_top` 이하에서 끝나는 요소들의 가장 낮은 아래끝, 같은 비율. `figure_top` 이 있고 그런 요소가 있을 때만 붙는다. 그림 위에 남길 자리가 그 아래까지다 |

## Markdown 문서의 핀

Markdown 문서는 뷰어가 원문을 그리는 문서다. `--doc` 경로가 `.md`(대소문자 무관)인 문서이고([operations.md](operations.md) §여러 문서 (`--doc`)), 문서 `kind` 는 `markdown` 이며, 쪽이 없고 빌드하지 않는다. 뷰어는 `GET /api/source` 의 줄로 그린다([viewer.md](viewer.md) §Markdown 화면). 아래는 그 문서의 핀이 지키는 계약이다. 출처: [ADR-0025 D2·D3·D8](../adr/0025-html-document-surface.md#결정).

**줄 핀에 쪽 필드가 없다.** Markdown 문서의 핀은 늘 줄 핀이다. 위치 필드는 `file`·`name`·`lo`·`hi`·`kind`·`scope`·`quote`(와 `raw_lo`·`raw_hi`)뿐이고, `page`·`frac`·`pdf_build` 는 저장하지 않는다.

- `POST /api/pin` 의 본문이나 `/edit` 의 `loc` 이 `page`·`frac`·`pdf_build` 를 보내도 검사하지 않고 버린다. 다른 문서가 `el` 을 버리는 것과 같다. 습관처럼 `page: 1` 을 보내도 거절하지 않는다.
- `pdf_build` 를 보내지 않아도 지금 빌드로 찍지 않는다. `null` 로도 쓰지 않는다.
- 레코드에 이 값이나 옛 이름 `frac_build` 가 남아 있으면 그 핀을 쓸 때 지운다. 손으로 고친 레코드나 생성 `.tex` 탭에서 옮겨 온 핀이 그런 값을 가질 수 있다. 핀을 쓰는 일은 모두 같다. 편집(위치 다시 잡기든 메모만 고치든), 처리 중 표시와 해제, 답글, 닫기(에이전트가 `changes` 를 붙여 닫을 때도), 검토 확인, 다시 열기, 휴지통으로 보내기와 되살리기, 줄 번호 재동기화가 그렇다. 휴지통 사본에도 남지 않는다. 인스턴스가 띄우지 않는 문서의 핀은 종류를 모르므로 어느 쓰기에서도 쪽 필드를 그대로 둔다. 첫 문서가 Markdown 이어도 같다.
- `GET /api/pins` 의 핀 객체에도 이 필드가 없다. `pins.md` 의 쪽 칸은 `—` 다(§Markdown 핀의 행).

**값 목록이 는다.** `scope` 에 `block`(그린 블록)과 `section`(제목부터 같은 수준이나 더 높은 다음 제목 앞까지)이 더해진다. 핀 `kind` 는 블록이면 `md:paragraph`·`md:item`·`md:table`·`md:code`·`md:quote`·`md:html`·`md:front`·`md:math`, 절이면 `md:section` 이다. 옛 `kind` 값 `block`(LaTeX 환경 블록)과 겹치지 않게 `md:` 를 붙인다. `md:front` 는 문서 맨 앞의 YAML 머리 정보(두 `---` 줄까지)이고, 그 핀은 원고의 메타데이터(제목, 날짜, 태그 같은 YAML 줄)를 고치라는 뜻이다. `md:math` 는 따로 선 TeX 수식(`$$` 나 `\[` 로 시작하는 줄부터 닫는 기호의 줄까지)이고, 그 핀은 그 TeX를 고치라는 뜻이다. 뷰어는 수식을 번들한 KaTeX로 그리지만 핀의 `quote` 는 그린 글리프가 아니라 구분 기호까지 **TeX 원문**이다(공백을 하나로 접고 160자에서 자르는 것은 다른 핀과 같다, [ADR-0036](../adr/0036-markdown-drawn-math.md) D4). 문단 안의 인라인 수식은 따로 블록이 없어 `md:paragraph` 다. 출처: [ADR-0032](../adr/0032-markdown-front-matter.md) D4·D9. 이 사다리는 뷰어가 그린 블록의 줄 범위로 만든다. 서버는 Markdown을 파싱하지 않고, 저장할 때 `lo..hi` 가 파일 안인지만 본다. 에이전트는 pick 없이 `file`·`lo`·`hi` 로 핀을 만든다.

**제안 수정을 받는다.** Markdown 문서의 줄 핀은 LaTeX 줄 핀처럼 `suggest` 를 받는다. 한도, 쓸 때의 원문 대조, `suggest_state`, `## 제안 문안` 이 같다(§제안 수정 (`suggest`)). 보기 전용 PDF와 그림 문서는 계속 `400 suggest_unsupported` 다.

**재빌드할 것이 없다.** 원문 `.md` 를 고치면 끝이다. 뷰어는 가벼운 폴링의 `src_mtime` 으로 바뀐 것을 알고 다시 그린다. 에이전트는 `kind:"tex"` 문서만 재빌드한다. `POST /api/rebuild` 는 보기 전용 문서나 빌드 명령이 없는 그림 문서처럼 `400 view_only_no_rebuild` 다.

**되돌리기.** `.md` 등록이 없는 서버(0.4.47 이하)는 Markdown 문서가 있는 설정으로 시작하지 않는다. 그래서 되돌리려면 먼저 그 문서를 설정에서 뺀다. 상태 폴더는 그대로 읽힌다. 레코드 검사가 줄 핀의 `page` 를 있을 때만 보고 `scope`·`kind` 는 문자열인지만 보기 때문이다. 그 핀들은 `## 설정에 없는 문서` 소절로 가고, 그 서버의 쪽 칸은 `0` 이다. `tests/contracts/test_markdown_rollback.py` 가 v0.4.46 에서 살아 있는 핀과 휴지통 사본을 깨진 줄 없이 읽고 두 파일을 바이트 그대로 되쓰는지 확인한다.

**`md:front`·`md:math` 의 되돌리기.** 두 값을 모르는 서버(0.4.48–0.4.51)도 같은 설정으로 시작하고 이 핀을 지우지 않는다. 레코드 검사가 `kind` 를 문자열인지만 보고, `pins.md` 범위 칸은 `md:` 로 시작하는 `kind` 를 그대로 적기 때문이다. 그 서버의 뷰어는 머리 정보를 구분선과 문단으로, 수식을 강조가 섞인 글로 그리지만 핀의 줄은 같다. `tests/contracts/test_markdown_dialect_rollback.py` 가 v0.4.51 에서 두 값의 살아 있는 핀과 휴지통 사본을 깨진 줄 없이 읽고, 두 파일을 바이트 그대로 되쓰며, 범위 칸에 그 `kind` 를 적는지 확인한다.

## 텍스트 문서의 핀

텍스트 문서는 뷰어가 원문 줄을 그대로 보이는 문서다. `--doc` 경로의 확장자가 닫힌 목록(대소문자 무관, [instances.md](instances.md) §여러 문서 (`DOCS=`))에 드는 일반 텍스트·소스 코드 파일이고, 문서 `kind` 는 `text` 이며, 쪽이 없고 빌드하지 않는다. 뷰어는 `GET /api/source` 의 줄을 파싱하지 않고 줄마다 그대로 보인다([viewer.md](viewer.md) §텍스트 화면). 능력은 Markdown 문서와 같아서(`renders_in_browser`·`takes_line_pins`·`takes_suggestions`·`shows_revisions`) §Markdown 문서의 핀의 쪽 필드 규칙, 제안 수정, 재빌드 없음이 그대로 걸린다. 뷰어만 두 종류를 가른다. 출처: [ADR-0029 D1–D4·D7·D8](../adr/0029-text-documents.md#결정).

**값이 셋 는다.** 문서 `kind` 의 `text`, `scope` 의 `indent`, 핀 `kind` 의 `indent` 다. 사다리는 고른 줄(`raw`, 핀 `kind` `lines`) → 빈 줄 사이의 문단(`para`, LaTeX와 같은 값, 핀 `kind` `paragraph`) → 들여쓰기 블록(`indent`)이다. 고른 줄이 문단 둘 이상에 걸치면 줄(`scope` `lines`)로 저장한다. 사다리는 뷰어가 줄만 보고 만들고, 서버는 저장할 때 `lo..hi` 가 파일 안인지만 본다. 에이전트는 pick 없이 `file`·`lo`·`hi` 로 핀을 만든다.

**`pins.md`.** 문서 소절 제목 끝에 `— 텍스트(쪽 없음)` 이 붙고, 쪽 칸은 `—`, 범위 칸은 들여쓰기 블록이면 `indent` 다(§텍스트 핀의 행).

**판정.** 판정 핀의 대상은 그 줄이다. 같은 줄의 더 새 판정이 옛 판정을 대체한다(§판정 핀 (`verdict`)). 낱말 파일은 메인 파일의 이름 + `.limnverdicts.json` 이다(§판정 낱말 파일 (`limn-verdicts/1`)).

**파일만 준 요청.** 텍스트 문서는 자기 메인 파일만 갖는다. 그 파일은 폴더 규칙보다 먼저 텍스트 문서로 간다(§문서 매개변수 (`doc=`)). `.bib` 를 텍스트 문서로 등록하면 그 `.bib` 만 준 요청도 LaTeX 문서가 아니라 텍스트 문서로 간다.

**변경 보기.** 그 파일 하나의 Git 이력과 소스 diff다. 비교 PDF는 없다. 같은 폴더의 LaTeX·Markdown 문서와 이력이 섞이지 않는다. 다만 LaTeX 문서의 이력은 그 폴더의 `.bib`·`.sty`·`.cls`·`.bst` 도 원고 파일로 넣으므로, 그 파일을 텍스트 문서로 등록하면 그 커밋은 두 이력에 다 나온다.

**되돌리기.** 텍스트 문서 등록이 없는 서버(0.4.50 이하)는 텍스트 문서가 있는 설정으로 시작하지 않는다. 그래서 되돌리려면 먼저 그 문서를 설정에서 뺀다. 상태 폴더는 그대로 읽힌다. 레코드 검사가 `scope`·`kind` 를 문자열인지만 보기 때문이다. `tests/contracts/test_text_rollback.py` 가 v0.4.50 에서 살아 있는 텍스트 핀과 휴지통 사본을 깨진 줄 없이 읽고 두 파일을 바이트 그대로 되쓰는지 확인한다.

## 판정 낱말 파일 (`limn-verdicts/1`)

판정 낱말 파일은 그 문서의 저장소가 쓰고 Limn이 읽는 생산자 계약이다. 사람이 핀에 고를 수 있는 판정 낱말(§판정 핀 (`verdict`))을 문서마다 선언한다. 낱말의 뜻(무엇을 실행하나)은 그 저장소의 에이전트 규칙에 있으므로, 낱말과 규칙을 같은 커밋에서 고칠 수 있게 파일을 문서 옆에 둔다. 인스턴스 설정 키나 서버 인자는 없다. 형식은 더하기만 한다. 이 판이 모르는 키는 무시하고, 뜻을 바꾸는 변경은 `format` 의 판 번호를 올린다. 출처: [ADR-0021 D2](../adr/0021-verdict-pins.md#결정).

**자리.** 등록한 문서의 메인 파일에서 종류 접미사(`.tex`·`.pdf`·`.limnmap.json`·`.md`, 텍스트 문서는 그 확장자)를 떼고 `.limnverdicts.json` 을 붙인 파일이다. `::` 가 있으면 그 뒤의 경로가 메인 파일이다. 단일 문서 인스턴스도 같다. 그래서 같은 폴더에서 이름이 같은 두 문서(`notes/plan.md` 와 `notes/plan.txt`)는 낱말 파일 하나를 함께 쓴다. 자리 규칙에 예외를 두지 않으려는 것이다([ADR-0029](../adr/0029-text-documents.md) D4).

| 문서 경로 | 낱말 파일 |
| --- | --- |
| `paper::sub/main.tex` | `paper/sub/main.limnverdicts.json` |
| `figures/out/figures.limnmap.json` | `figures/out/figures.limnverdicts.json` |
| `submission/manuscript.pdf` | `submission/manuscript.limnverdicts.json` |
| `notes/plan.md` | `notes/plan.limnverdicts.json` |
| `figs/plot.py` | `figs/plot.limnverdicts.json` |

```json
{
  "format": "limn-verdicts/1",
  "page": true,
  "verdicts": [
    {"key": "채택"},
    {"key": "보류"},
    {"key": "삭제", "confirm": true}
  ]
}
```

| 필드 | 규칙 |
| --- | --- |
| `format` | 필수. 정확히 `limn-verdicts/1` |
| `page` | 선택 불리언, 기본 `false`. 그림 문서와 보기 전용 PDF에서 쪽마다 판정을 고르는 자리를 내 달라는 클라이언트용 요청이고, 문서 응답의 `verdicts.page` 로 전한다. LaTeX 문서에서는 무시한다(늘 `false`). 서버가 받는 판정 핀은 거르지 않는다. 그림 전체나 PDF 쪽 전체를 가리키는 판정 핀은 `page` 와 상관없이 쪽 전체 대상이고 `pins.md` 에 `(쪽 전체)` 로 나온다(§쪽 전체 대상) |
| `verdicts` | 필수. 1–5개, 이 순서로 고를 수 있다 |
| `verdicts[].key` | 필수. 1–16자, 유니코드 글자·숫자·`-`·`_` 만(파이썬 `[\w-]`). 목록 안에서 유일하다. 레코드·API·`pins.md` 에 이 글자 그대로 간다. 그래서 `\|`·공백·줄바꿈이 없다 |
| `verdicts[].label` | 선택. 버튼 이름, 1–12자. 제어·서식 문자(유니코드 범주 `Cc`·`Cf`·`Cs`, 양방향 덮어쓰기 포함)와 줄·문단 구분 문자(`Zl`·`Zp`)는 받지 않는다. 없으면 `key` 이고, 그때는 16자까지 된다 |
| `verdicts[].confirm` | 선택 불리언, 기본 `false`. 두 번 눌러야 고르는 낱말이다 |
| 그 밖의 키 | 맨 위에서도 항목 안에서도 무시한다. 다음 판을 위한 자리다 |
| 같은 객체 안의 같은 이름 키 | 거절한다. 파이썬 `json` 은 뒤의 값으로 조용히 덮으므로 검토한 사람이 본 낱말과 서버가 읽은 낱말이 달라질 수 있다 |
| 파일 | UTF-8 JSON(바이트 순서 표시 없음), 4,096바이트 이하. `NaN`·`Infinity` 는 JSON이 아니다 |

**읽기.** 낱말 파일은 그 문서 저장소에 커밋할 수 있는 누구나 고칠 수 있으므로 믿지 않는 입력이다. 서버는 다음을 지킨다.

- 원고와 같은 검사된 핸들(`file_in_tree` 가 발급한 `ManuscriptFile`)로만 연다. 심볼릭 링크를 푼 경로도 원고 트리 안이어야 하고(점으로 시작하는 이름 아래와 원고 안에 둔 상태 폴더 아래가 아닌 곳), 연 뒤의 링크 교체는 거부한다. 원시 경로를 열지 않는다.
- 연 서술자의 크기를 먼저 보고, 한도를 넘으면 한 바이트도 읽지 않는다. 읽을 때도 한도 + 1바이트까지만 읽으므로 읽는 동안 커진 파일도 거기서 멈춘다.
- 파일 서명(`mtime_ns`·크기·inode)이 바뀔 때만 다시 읽고 파싱한다. 고친 파일은 재시작 없이 다음 읽기부터 쓴다. 파싱은 순수해서 어떤 바이트든 낱말이나 아래 이유 코드 하나가 되고 예외를 내지 않는다.
- 파일에는 경로나 URL 필드가 없어 다른 파일로 이어지는 길이 없다. 파일을 고쳐도 이미 저장된 판정은 바뀌지 않는다.
- 이 파일은 원고 확장자가 아니라 빌드 지문과 `src_mtime` 에 들지 않는다. 고쳐도 재빌드나 원고 수정 표시가 생기지 않는다.

**응답.** 파일이 없으면 그 문서에는 판정이 없고 아무 필드도 붙지 않는다. 있고 쓸 수 있으면 `/api/docs` 의 문서 항목 끝(`n_open` 뒤)과 전체 `GET /api/meta`(핀 수 뒤)에 아래가 붙는다.

```json
"verdicts": {"page": true, "choices": [{"key": "채택", "label": "채택", "confirm": false}, {"key": "보류", "label": "보류", "confirm": false}, {"key": "삭제", "label": "삭제", "confirm": true}]}
```

- `page` 는 파일의 `page` 이면서 그 문서가 그림 문서나 보기 전용 PDF일 때만 `true` 다. LaTeX 문서는 늘 `false` 다. 쪽 전체 대상이 위치에서 결정적으로 나오는 문서만이라서다(§쪽 전체 대상). 클라이언트가 쪽마다 판정을 고르는 자리를 낼지 정하는 값이고, `false` 여도 서버는 쪽 전체 대상인 판정 핀을 받는다.
- `label` 은 파일에 없으면 `key` 다. 파일의 글자 그대로이므로, 화면에 넣을 때는 HTML이 아니라 글자로 넣는다.
- `?light=1` 과 두 meta의 `docs` 사본에는 싣지 않는다. 클라이언트는 문서를 열거나 바꿀 때 전체 meta나 `/api/docs` 로 낱말을 읽는다.

파일이 있는데 쓸 수 없으면 판정이 없는 것으로 다루고, 같은 자리에 `verdicts` 대신 `verdicts_error` 가 붙는다. 서버 로그(stderr)에는 쓸 수 없는 판마다 한 번 `warning: verdict words of document <키> are not used (<이유>): <원고 폴더 기준 경로>` 가 남는다. 같은 판이 계속 깨져 있으면 다시 남기지 않는다. 여러 요청이 동시에 같은 판을 처음 읽어도 경고는 한 번이다. 파일의 서명 확인·읽기·파싱은 잠금 밖에서 하고, 잠금 안에서는 결과를 기억하는 일만 한다. 같은 판을 먼저 기억한 요청이 경고를 맡고, 늦은 요청은 기억된 답을 쓴다. 잠금은 모든 문서의 읽기가 함께 쓰므로, 그 안에서 파일을 읽으면 한 문서의 파일이 멈출 때 다른 문서의 읽기와 그 읽기를 기다리는 핀 만들기까지 함께 멈춘다.

| `verdicts_error` | 언제 |
| --- | --- |
| `unreadable` | 원고 트리 밖이나 점 폴더로 이어지는 링크, 끊긴 링크, 폴더, 읽기 권한 없음 |
| `too_large` | 4,096바이트를 넘는다. 읽는 동안 넘게 커진 경우도 같다 |
| `invalid` | 위 규칙 가운데 하나라도 어긴다. UTF-8이 아니거나 바이트 순서 표시로 시작하는 파일도 여기다 |

`POST /api/pin` 의 판정은 요청마다 핀 잠금을 잡기 직전에 읽은 낱말과 저장 트랜잭션 안에서 대조한다. 그래서 파일을 고친 직후의 판정도 고친 낱말로 판단한다. 읽기를 잠금 밖에서 하므로 한 문서의 낱말 파일 읽기가 멈춰도 그 파일을 읽는 요청만 기다리고, 다른 문서나 같은 문서의 다른 핀 작업은 잠금에서 막히지 않는다. 대신 읽은 순간과 대조하는 순간 사이에 파일이 바뀌면 그 요청은 읽은 낱말로 판단하고, 바뀐 낱말은 다음 요청부터 쓴다.

## 문서 담당 선언 (`limn-claims/1`)

문서 담당 선언은 원고 저장소가 쓰고 Limn이 읽는 생산자 계약이다. 어느 인스턴스(주소)가 어느 문서를 띄우는지 저장소 하나에 한 번 적는다. 공동 저자 모두가 같은 답을 보게 하려고 원고와 함께 버전 관리되는 자리에 둔다. HTTP API·`pins.md`·뷰어에는 아무것도 붙지 않는다. 읽는 쪽은 서버 기동과 인스턴스 관리자(`limn add`·`doc add`·`start`·`status`·`snippet`)와 에이전트(스킬)다. 형식은 더하기만 한다. 이 판이 모르는 키는 무시하고, 뜻을 바꾸는 변경은 `format` 의 판 번호를 올린다. 출처: [ADR-0058](../adr/0058-document-claims.md).

**자리.** 문서를 담은 저장소 뿌리의 `.limn/claims.json`. 저장소 뿌리는 문서마다, 문서 파일을 링크까지 푼 뒤 그 폴더에서 위로 올라가 처음 만나는 `.git`(`HEAD` 가 있는 폴더, 또는 `gitdir:` 로 시작하는 일반 파일)의 폴더다. 권한이 없어 안을 볼 수 없는 `.git` 폴더와 파일도 저장소로 본다. git을 부르지 않는다. 그런 폴더가 없거나 파일이 없으면 그 문서에는 선언이 없다. 한 인스턴스의 문서들이 여러 저장소(상위 저장소와 submodule 등)에 있으면 저장소마다 제 파일을 읽는다.

```json
{
  "format": "limn-claims/1",
  "instances": [
    {
      "url": "https://host.example.ts.net:18011/",
      "label": "Heat pump paper",
      "documents": ["paper/main.tex", "figures/out/figures.limnmap.json"]
    }
  ]
}
```

| 필드 | 규칙 |
| --- | --- |
| `format` | 필수. 정확히 `limn-claims/1` |
| `instances` | 필수 배열. 항목 하나가 인스턴스 하나다. 같은 출처가 두 항목에 나오면 쓸 수 없는 파일이다 |
| `instances[].url` | 필수. `http`·`https` URL. 출처(scheme, 소문자 host, port — 생략하면 443·80)로 비교하고 경로와 끝 `/` 는 무시한다. 사용자 정보(`user@`), 질의(`?`), 조각(`#`), DNS 이름도 IP 주소도 아닌 host(`<device>` 같은 자리표시자)는 받지 않는다 |
| `instances[].label` | 선택. 1–80자. 제어·서식 문자와 줄·문단 구분 문자는 받지 않는다. 거절 메시지에 주소와 함께 나온다 |
| `instances[].documents` | 필수 배열. 저장소 뿌리 기준 상대 경로, `/` 로 나눈다. 앞의 `/`, 빈 조각, `.`·`..` 조각, 역슬래시, 제어 문자는 받지 않는다. 한 문서가 두 항목에 나오면 쓸 수 없는 파일이다 |
| 그 밖의 키 | 맨 위에서도 항목 안에서도 무시한다 |
| 같은 객체 안의 같은 이름 키 | 거절한다(§판정 낱말 파일과 같은 이유) |
| 파일 | UTF-8 JSON(바이트 순서 표시 없음), 65,536바이트 이하. `NaN`·`Infinity` 는 JSON이 아니다 |

**문서의 이름.** 문서는 그 파일(링크를 푼 것)을 담은 저장소와, 그 저장소 뿌리 기준 상대 경로로 가린다. 상위 저장소의 선언 파일은 submodule 안의 문서를 맡지 못한다. LaTeX 문서는 메인 `.tex`(`root::main` 이면 root에 main을 이은 파일), 그림 문서는 `.limnmap.json`, PDF·Markdown·텍스트 문서는 그 파일이다. 글자 그대로(대소문자 구분) 비교한다. 어느 저장소에도 들지 않는 문서는 선언될 수 없다.

**이 인스턴스.** 서버의 주소는 `--instance-url`(기본 `$LIMN_INSTANCE_URL`. `limn run` 이 테일넷에 공개되는 인스턴스, 곧 `AUTH` 가 `tailscale`(기본)인 인스턴스에만 `limn url <이름>` 의 테일넷 주소로 채운다. tailscale이 답하지 않으면 마지막으로 답한 이름으로 채운다)과 `--public-host` 이름마다의 `https://이름[:포트]` 다. 인스턴스 관리자도 설정이 서버에 넘길 인자 전체(`DOCS`·`MAIN`, `PUBLIC_HOSTS`, `EXTRA_ARGS`)를 서버의 인자 파서와 문서 선택 규칙으로 읽어 같은 문서와 주소를 본다. `limn snippet` 이 내는 항목의 `url` 은 테일넷 주소가 있으면 그것, 없으면 첫 공개 이름이다. 문서의 `url` 이 그중 하나와 출처가 같으면 이 인스턴스가 맡은 문서다. host가 이 서버 주소의 host(이 기기의 테일넷 이름)와 같고 포트만 다르면 이 기기의 다른 인스턴스가 맡은 것이다. 주소가 하나도 없는 서버는 선언된 문서를 맡을 수 없다.

**따름.** 기동은 띄울 문서마다 담당을 보고, 다른 인스턴스가 맡은 문서가 하나라도 있으면 전체를 거절한다. 거절 메시지(stderr 첫 줄 `limn: refusing to start: ...`)는 문서마다 경로·키·담당 주소·라벨을 대고, 그 인스턴스에 핀을 꽂거나 `limn doc add` 하라, 닿지 않으면 소유자에게 물어라, 담당을 옮기려면 PR로 이 파일을 고쳐라, `--ignore-claims` 면 뜬다고 말한다. 문서들이 서로 다른 선언 파일에서 왔으면 문서 줄마다 ` in <파일>` 이 붙는다. `--ignore-claims` 는 같은 목록을 `limn: WARNING: --ignore-claims: ...` 로 남기고 뜬다. 선언은 기동과 `limn doc add` 에서만 읽는다.

**읽기.** 이 파일은 저장소에 커밋할 수 있는 누구나 고칠 수 있으므로 믿지 않는 입력이다. 원고 트리 밖일 수 있는 유일한 읽기라서 원고 파일과 같은 방식으로 읽는다(`limn.platform.files.read_file_bounded`). 파일 시스템 뿌리부터 no-follow로 한 단계씩 걷고, 파일도 no-follow·nonblocking으로 열어 일반 파일인지 보고, 크기를 먼저 본 뒤 한도 + 1바이트까지만 읽는다. `.limn` 이나 `claims.json` 이 링크이면 따라가지 않고 쓸 수 없는 파일로 다룬다. 파싱은 순수해서 어떤 바이트든 선언이나 이유 하나가 된다.

**쓸 수 없는 파일.** 형식 위반, 크기 초과, 읽기 실패(링크, 일반 파일 아님, 권한 없음)는 이유를 담아 알린다. 인스턴스 관리자의 `limn add`·`doc add`·`start` 는 멈추고(고치거나 `--ignore-claims`), 서버는 stderr에 `limn: WARNING: <파일> cannot be used: <이유>. Starting as if it claimed no document ...` 를 남기고 그 파일이 아무것도 맡지 않은 것처럼 뜬다. 담당 인스턴스가 오타 하나로 내려가지 않게 하려는 것이다.

**에이전트.** 인스턴스를 다시 쓰거나 띄우기 전에 저장소 뿌리의 `.limn/claims.json` 을 읽는다. 문서를 맡은 주소가 있으면 그 주소를 쓰고, 선언된 문서에는 새 인스턴스를 띄우지 않는다. 그 주소가 답하지 않으면 소유자에게 묻는다([serving.md](../../skills/limn/references/serving.md)).

## 번역 짝 문서

한 원고의 두 언어판을 문서 둘로 띄운 인스턴스는 둘을 **번역 짝**으로 선언할 수 있다. 짝은 설정이고(`--pair <원문 키>=<번역문 키>`, 인스턴스 설정 키 `PAIRS` — [operations.md](operations.md) §실행 인자, [instances.md](instances.md) §번역 짝 (`PAIRS=`)), 연결은 실행 중에 사람이 바꾸는 상태다. 연결이 켜진 짝의 핀에는 짝 문서의 자리가 붙고 `pins.md` 가 두 문서를 함께 고칠 때의 규칙을 싣는다(§번역 짝의 줄과 절). 두 문서의 블록을 묶는 규칙과 한도는 [domain.md](domain.md) §번역 짝 이 정본이다. 짝을 선언하지 않은 인스턴스의 응답·`pins.md`·핀 레코드는 바이트까지 그대로다. 출처: [ADR-0067](../adr/0067-translation-pair-documents.md).

### 연결 상태 파일 (`limn-pairs/1`)

```json
{"format": "limn-pairs/1",
 "links": {"ms=en": {"linked": false, "at": "<YYYY-MM-DD HH:MM:SS>", "ts": 1797556323.4,
                     "by": {"login": "alice@example.com", "name": "Alice Kim"}}}}
```

- 자리는 `<state_dir>/pairs.json` 이고, 핀 저장소만 핀 잠금 아래에서 쓴다([architecture.md](architecture.md) §4).
- 열쇠는 선언과 같은 `<원문 키>=<번역문 키>` 다. `at` 은 서버의 지역 시각 글자, `ts` 는 epoch 초, `by` 는 누른 사람의 `login`·`name` 이다.
- 지금 선언에 없는 열쇠의 항목도 파일의 모양 검사에는 든다. 그 항목의 `linked` 가 불리언이 아니면 파일 전체가 모양이 다르다. 그 값은 어느 짝의 값으로도 쓰지 않고, 평소의 쓰기는 그 항목을 그대로 둔다. 그래서 다시 선언하면 그 값이 이어진다. 모양이 다른 파일을 새로 쓸 때만 선언한 짝의 항목만 남고, 원래 바이트는 `.bak` 에 남는다(아래 표).

파일의 상태는 넷이고 서로 다르게 다룬다.

| 파일 | 읽는 값 | 다음 쓰기 |
| --- | --- | --- |
| 없다 | 선언한 모든 짝이 켜짐 | 켜는 요청은 쓸 것이 없다. 끄는 요청이 그 짝 하나를 적은 파일을 만든다 |
| 읽힌다 | 항목이 있으면 그 `linked`, 없으면 켜짐 | 요청한 항목만 바꾸고 다른 항목·필드는 그대로 둔다 |
| 모양이 다르다 | 선언한 모든 짝이 꺼짐, `link_error: "damaged"` | 원래 바이트를 `pairs.json.corrupt-<때>.bak` 으로 남기고, 선언한 **모든** 짝을 명시해 새로 쓴다. 요청한 짝은 요청한 값, 나머지는 꺼짐이다 |
| 열 수 없다 | 선언한 모든 짝이 꺼짐, `link_error: "unreadable"` | 쓰지 않는다. 요청은 `503 pair_state_unreadable` 이다 |

- **모양이 다르다**는 UTF-8 JSON 객체가 아니거나, `format` 이 `limn-pairs/1` 이 아니거나, `links` 가 객체가 아니거나, `links` 의 어느 항목이 `linked` 를 JSON 불리언으로 가진 객체가 아닌 것이다. 항목의 `at`·`ts`·`by` 가 틀린 값이면 파일을 깨진 것으로 보지 않고 그 필드만 없는 것으로 읽는다.
- **열 수 없다**는 권한·입출력 오류, 1 MiB를 넘는 파일, 그 자리의 링크나 폴더다. 서버가 쓰는 파일은 수백 바이트라 1 MiB를 넘는 파일은 서버의 것이 아니다.
- 파일이나 항목이 없을 때 켜짐인 까닭은 짝을 선언했다는 것이 잇겠다는 뜻이기 때문이다. 읽지 못할 때 꺼짐인 까닭은 꺼짐이 이 기능이 생기기 전의 동작이기 때문이다. 깨진 파일을 고쳐 쓸 때 나머지 짝을 꺼짐으로 적는 까닭은, 항목이 없는 짝은 켜짐이라는 규칙 때문에 그 짝들이 저절로 켜지지 않게 하려는 것이다.
- 서버는 읽는 동안 파일을 고치거나 만들지 않는다. 모양이 다른 파일은 그 내용마다 stderr에 한 번 경고한다.
- 읽은 결과는 파일의 경로·장치·inode·크기·수정 시각(ns)·모드·상태 변경 시각(ns)이 같은 동안 다시 쓴다. 핀 저장소는 파일을 통째로 바꾸므로(새 inode) 서버의 쓰기를 놓치지 않는다. 열지 못한 결과는 기억하지 않는다.

### 연결 스위치 (`POST /api/pair-link`)

본문은 `{"doc": "<짝의 어느 한 키>", "linked": true|false}` 이고, 문서는 다른 POST와 같은 규칙으로 고른다(§문서 매개변수 (`doc=`)). 답은 바뀐 짝의 `pair`(§문서 항목의 `pair`)를 요청한 문서 쪽에서 본 것이다.

- `agent`·`editor`·`owner` 가 부르고 `viewer` 는 `403` 이다(§역할). 신원과 역할 검사는 다른 변경 POST와 같은 자리에서 한다.
- `linked` 가 JSON 불리언이 아니면(글자, 수, `null`, 없음) `400 bad_linked` 다.
- 파일이 읽히고(또는 없고) 값이 이미 같으면 쓰지 않고 `200` 이다. 파일의 모양이 다르면 값이 같아도 위 표대로 새로 쓴다.
- 켜는 요청은 핀 잠금을 잡기 전에 그 짝을 맞춰 둔다. 그래서 켠 직후의 `pins.md` 에 짝 자리가 실린다. 잠금 안에서는 맞추지 않는다.
- 핀 잠금 아래에서 파일을 다시 읽고, 핀 저장소가 `pairs.json` 과 `pins.md` 의 새 바이트를 준비한 뒤 `pairs.json`, `pins.md` 순서로 바꾼다. 준비에 실패하면 아무것도 바뀌지 않는다.
- `pins.md` 교체가 실패하면 값은 이미 바뀌어 있고 요청은 `500 pins_md_not_written` 이다. HTTP `/pins.md` 와 문서 항목의 `pair` 는 새 값을 보이고, 디스크의 `pins.md` 는 다음 유지 실행이 고친다. 두 파일 가운데 하나만 쓰인 경우를 이름 있는 `500` 으로 답하는 것은 멤버 전환의 `flag_not_written` 이 선례다.
- 값을 바꾼 요청은 누른 사람을 `by` 로, 그때를 `at`·`ts` 로 남긴다. 두 사람이 동시에 누르면 핀 잠금 아래에서 차례로 쓰이고 마지막 값이 남는다.

### 문서 항목의 `pair`

짝에 든 문서의 `/api/docs` 항목에는 `n_open` 바로 앞에 붙는다. `/api/meta` 의 `docs` 항목(가벼운 판 포함)에는 `n_open` 이 없어서 항목의 끝에 붙는다.

```json
"pair": {"doc": "en", "role": "source", "linked": true, "lag_state": "ready", "lag_n": 3, "pair_rev": "3f9c0a1b2d4e"}
```

| 필드 | 뜻 |
| --- | --- |
| `doc` | 짝의 다른 문서 키 |
| `role` | 이 문서가 `source`(원문)인가 `translation`(번역문)인가 |
| `linked` | 연결이 켜졌는가 |
| `link_error` | 꺼짐이 파일 때문일 때만. `damaged`(모양이 다르다)·`unreadable`(열 수 없다) |
| `at`·`by` | 파일이 마지막 전환을 기록하고 있을 때만. `by` 는 `{login, name}` |
| `lag_state` | 원문이 앞선 문단 목록의 상태. `ready`·`pending`·`off`·`unavailable`(§원문이 앞선 문단 목록) |
| `lag_n` | 그 목록의 행 수. `lag_state` 가 `ready` 일 때만 수이고 아니면 `null` |
| `pair_rev` | 짝의 사실이 바뀌면 바뀌는 16진수 12자 |

- `pair_rev` 는 연결 값, `link_error`, 실행이 기억한 맞춤이 읽은 파일들의 신원(경로, 장치, inode, 크기, 수정 시각, 상태 변경 시각), 그 맞춤이 따라간 입력 이름마다 그 이름이 가리킨 파일, 목록의 상태·까닭(`lag_error`)·행 가운데 하나라도 달라지면 달라진다. 행 수가 같고 행만 바뀌어도 달라진다. 가벼운 폴링은 `pins_rev` 와 원고 서명이 바뀔 때만 핀을 다시 읽으므로, 이 값은 뷰어가 스위치나 목록만 바뀐 경우를 알아보고 짝의 사실을 다시 읽는 데 쓰라고 둔 값이다([viewer.md](viewer.md)).
- `pairs.json` 을 한 번 읽고 실행의 기억만 본다. 맞추지 않고 원고 파일을 읽지 않고 git을 부르지 않으므로 폴링이 실어도 된다. 기억한 목록이 지금 맞춤과 저장소의 `HEAD` 에 대한 것인지는 stat으로만 확인하고, 아니면 `lag_state` 가 `pending` 이다.

### `GET /api/pair`

```json
{"pair": {"doc": "en", "role": "source", "linked": true, "lag_state": "ready", "lag_n": 1, "pair_rev": "3f9c0a1b2d4e"},
 "blocks": {"block": 121, "group": 15, "section": 0},
 "lag_state": "ready", "lag_n": 1, "lag_error": null,
 "lag": [{"why": "changed", "level": "block",
          "source": {"ranges": [{"file": "paper_kr.tex", "lo": 48, "hi": 48}], "head": "응답계수를 이용한 …"},
          "translation": {"ranges": [{"file": "paper_en.tex", "lo": 47, "hi": 47}]},
          "since": {"commit": "a1b2c3d", "at": "2026-12-11T09:30:12+09:00"}}],
 "offset": 0, "next_offset": null}
```

- `pair` 는 문서 항목의 `pair` 와 같다. `blocks` 는 그 짝의 맞춤이 가진 묶음 수를 수준별로 센 것이다([domain.md](domain.md) §번역 짝). 한도를 넘거나 원고를 읽지 못해 맞추지 못한 짝은 모두 0이다.
- 기억한 맞춤이 지금 파일에 대한 것이 아니면 그 자리에서 맞춘다. 연결이 꺼져 있어도 답한다. 목록은 계산하지 않고 유지 실행이 기억한 것만 읽는다(§원문이 앞선 문단 목록). `pair` 의 `pair_rev`, 묶음 수, 목록은 모두 한 맞춤에 대한 것이다.
- `lag_state`·`lag_n` 은 `pair` 의 것과 같다. `lag_error` 는 `lag_state` 가 `unavailable` 일 때 그 까닭이고 아니면 `null` 이다.
- `lag` 는 목록의 행을 원문의 읽는 차례로 `offset` 부터 `limit` 개까지 담는다. `ready` 가 아니면 빈 목록이다. 더 있으면 `next_offset` 이 다음 요청의 `offset` 이고, 없으면 `null` 이다.
- 행의 `why` 는 `changed`(원문 바뀜)·`untranslated`(번역 없음)·`source_removed`(원문에서 지워짐)·`unsure`(가리지 못함)이고, `level` 은 그 묶음의 정밀도다(`block`·`group`·`section`).
- 행의 `source`·`translation` 은 그 쪽의 자리다. 모양은 핀의 `pair` 에서 줄에 관한 부분과 같다. `ranges`, 그리고 있을 때만 `more`·`after`·`before` 다. 빈 쪽은 `ranges` 가 빈 목록이고 `after` 나 `before` 가 그 글이 놓일 줄이다(§짝 자리 (`GET /api/pair-place`)).
- `source.head` 는 원문 쪽 첫 블록의 앞 글 80자(`ROWS_HEAD`)다. 원문 쪽이 빈 행에는 없다.
- `since` 는 번역문 쪽 기준 커밋이다. `commit` 은 git이 주는 짧은 이름, `at` 은 그 커밋의 커밋 시각(오프셋이 붙은 ISO 8601)이다. 기준이 작업 트리면 `null` 이다.
- `offset` 은 ASCII 숫자 1–9자리의 0 이상 정수이고 기본 0이다. `limit` 은 ASCII 숫자 1–3자리로 쓴 1–200이고 기본 200이다. 그래서 `limit=0001` 은 값이 1이어도 거절한다(`400 bad_offset`·`bad_limit`). 값을 비운 키는 보내지 않은 것으로 본다.
- 짝에 들지 않은 문서는 `404 no_pair` 다.

### 원문이 앞선 문단 목록

연결이 켜진 짝마다 서버는 **번역문의 그 자리가 마지막으로 바뀐 커밋 뒤로 원문의 그 자리가 바뀐** 묶음을 모은다. 시각이 아니라 커밋의 앞뒤를 본다. 판정과 한도는 [domain.md](domain.md) §원문이 앞선 문단 이 정본이다.

| `lag_state` | 뜻 |
| --- | --- |
| `ready` | 지금 맞춤과 `HEAD` 에 대한 목록이 있다 |
| `pending` | 아직 계산하지 않았거나, 그 뒤에 원고·`HEAD`·가지가 바뀌었거나, 원고를 읽지 못해 맞추지 못했다 |
| `off` | 연결이 꺼져 계산하지 않는다 |
| `unavailable` | 확인 불가. `lag_error` 가 까닭이다 |

| `lag_error` | 뜻 |
| --- | --- |
| `no_git` | 원고 폴더가 git 작업 트리 안에 없거나(저장소가 없음, bare 저장소, git이 읽기를 거절함) git을 시작하지 못했다 |
| `git_failed` | git이 0이 아닌 상태로 끝났다 |
| `timeout` | 그 짝의 git 시간의 합이 20초를 넘었다 |
| `too_much_history` | 견줄 기준 커밋이 256개를 넘었다 |
| `pair_too_large` | 한도를 넘어 짝을 맞추지 못했다([domain.md](domain.md) §한도). git을 부르지 않는다 |

- 목록은 유지 실행만 계산하고 메모리에 둔다. GET과 `pins.md` 는 기억한 값만 읽고 git을 부르지 않는다([architecture.md](architecture.md) §HTTP 읽기 능력과 유지 실행). 서버를 다시 띄우면 첫 유지 실행이 계산할 때까지 `pending` 이다.
- 틀린 목록이나 일부만 본 목록을 내지 않는다. 한도를 넘으면 그 짝 전체가 `unavailable` 이다.
- 목록은 상태를 두지 않으므로 git이 아는 것만 말한다. 목록에 없다는 것이 두 원고의 뜻이 같다는 보증이 아니다. 그래서 `pins.md` 와 스킬이 목록을 **후보**라고 적는다(§번역 짝의 줄과 절, [domain.md](domain.md) §번역 짝의 한계).

### 짝 자리 (`GET /api/pair-place`)

떠나는 문서의 한 점이나 줄 범위를 받아 짝 문서의 자리를 돌려준다. 쓰지 않는다.

```text
GET /api/pair-place?doc=ms&page=5&x=0.42&y=0.31&pdf_build=<pages_build>
GET /api/pair-place?doc=ms&file=paper_kr.tex&lo=48&hi=48
```

**요청.** 둘 가운데 한 모양만 빠짐없이 보낸다. 섞거나 어느 쪽도 다 채우지 않으면 `400 bad_pair_request` 다. 값만 비운 키도 보낸 것으로 센다.

- **점 요청.** `page`, 쪽 대비 비율 `x`·`y`(0~1), 그리고 화면이 보이고 있는 빌드 `pdf_build`(없으면 화면의 빌드). pick 과 같은 순서로 검사한다. `bad_pdf_build`, `bad_page`, `page_out_of_range`(빌드가 이미 지워졌으면 검사하지 않고 답이 그렇게 말한다), `bad_frac`, `frac_outside_page` 다.
- **줄 요청.** `file`·`lo`·`hi` 를 `GET /api/snippet` 과 같은 규칙으로 검사한다(`bad_file`·`file_outside_manuscript`·`file_not_found`·`not_integer`·`range_outside_file`). 그 파일이 그 문서가 읽는 파일이 아니면 `400 file_not_in_doc` 다. 문서를 끝까지 따라갔을 때만 이렇게 답하고, 파일 수 한도에 걸려 끝까지 따라가지 못한 문서에서는 `200` 의 `level: "none"`, `reason: "pair_too_large"` 다. 서버가 그 파일이 문서의 것인지 가릴 수 없기 때문이다.

**점에서 줄로.** 그 빌드의 SyncTeX에 그 점을 묻고, 얻은 줄을 그 빌드가 읽은 원고 줄 기록을 거쳐 오늘의 줄로 옮긴다. 핀의 위치 계산이 쓰는 길을 그대로 쓴다. 줄 기록이 없는 빌드는 원고가 그 빌드 뒤에 바뀌지 않았을 때만 줄을 그대로 쓰고, 바뀌었으면 `no_source_here` 다. 답이 없거나 그 줄이 어느 블록에도 들지 않으면(여백, 단 사이, 그림 위) 같은 높이에서 쪽 너비의 0.2만큼 왼쪽과 오른쪽, 그다음 그 셋을 쪽 높이의 0.03과 0.06만큼 아래로 내린 점을 차례로 묻고, 블록에 닿는 첫 답을 쓴다. 각 점은 쪽 안으로 당긴다. 떠 있는 그림·표의 줄을 얻었는데 그 상자가 화면의 빌드에서 그 점을 담지 않으면 지나치고 다음 점을 묻는다. SyncTeX는 단 사이처럼 글이 없는 점에 가까이 읽은 줄을 주는데, 그 줄이 다른 단이나 다른 쪽에 앉은 그림의 것일 수 있어서다. 다른 점도 블록에 닿지 않으면 그 그림을 쓴다. 모두 글을 찾지 못하면 탐침이 만난 이유를 `source_unreadable`, `no_source_here`, `pair_too_large` 순으로 보고 처음 것을 답하고, 아무것도 없으면 `no_text_here` 다. 탐침 하나는 그 점의 줄을 SyncTeX에 한 번 묻는다(`no_source_here` 와 `no_text_here` 를 가를 때만 한 번 더). 점은 자르지 않고 그 점이 놓인 단어를 읽으며, 쪽의 단어는 모든 탐침이 한 번 읽은 것을 함께 쓴다([domain.md](domain.md) §역변환이 두 경로인 이유).

**답.**

```json
{"pair": "en", "linked": true, "level": "block", "how": "tokens",
 "from": {"ranges": [{"file": "paper_kr.tex", "lo": 48, "hi": 48}],
          "page": 5, "y": 0.29, "pdf_build": "<pages_build>", "boxes": [{"page": 5, "frac": [0.12, 0.28, 0.76, 0.05]}]},
 "to": {"ranges": [{"file": "paper_en.tex", "lo": 47, "hi": 47}],
        "page": 4, "y": 0.62, "pdf_build": "<pages_build>", "boxes": [{"page": 4, "frac": [0.12, 0.61, 0.76, 0.04]}]}}
```

- 머리의 `pair` 는 짝 문서의 키, `level`·`how` 는 도착하는 자리의 정밀도다([domain.md](domain.md) §번역 짝). 요청이 여러 묶음에 걸치면 `level` 은 가장 덜 정밀한 값이고, `how` 가 서로 다르면 `mixed` 다. 문서 하나를 파일 수 한도까지만 따라갔으면 `partial: true` 가 붙는다.
- `from` 은 요청이 닿은 블록들(줄 요청이면 그 줄과 겹치는 블록, 점 요청이면 기준점이 닿은 블록)이고, `to` 는 그 블록들이 든 묶음들의 짝 쪽 블록이다. 요청한 줄만이 아니라 그 줄이 든 문단이 돌아온다. 구간의 둘째 문단에서 떠나도 `from` 은 그 문단이라, 도착한 구간의 첫머리가 읽던 높이에 온다.
- 맞춤을 얻은 뒤 답을 만드는 사이에 원고가 바뀌면 새 맞춤으로 다시 한다. 3번 해도 원고가 멈추지 않으면 `no_source_here` 다. 쪽에 찍힌 자리도 맞춤이 읽은 줄이 오늘의 파일과 같을 때만 잰다.
- `ranges` 는 파일별 줄 범위의 목록이다. 같은 파일의 이어진 블록은 한 범위로 합친다. 짝이 여러 파일에 걸치면 읽는 차례대로 여러 항목이고 8개까지다. 넘으면 앞의 8개와 `more: true` 다.
- `page`·`y` 는 첫 범위의 첫 줄이 그 쪽 문서의 화면 빌드에 찍힌 자리다. 첫 범위가 떠 있는 그림·표(`--float-envs` 의 환경)로 시작하면 그 그림·표의 첫 상자가 놓인 쪽과 윗변이다. TeX가 빈 곳을 찾아 옮겨 놓아, `\\begin` 줄의 기록은 원고에서 곁에 있던 문단을 가리키거나 없기 때문이다. 그림·표가 그 빌드에 찍히지 않았으면 첫 줄로 잰다. `pdf_build` 는 그 빌드, `boxes` 는 그 범위가 그 빌드에서 차지하는 영역이다(모양은 §줄 핀의 상자 (`boxes`)). 한 쪽의 `boxes` 와 `pdf_build` 는 같은 빌드에서 온다. 화면의 빌드를 재기 앞뒤로 읽어 다르면 3번까지 다시 재고, 끝내 다르면 `not_in_build` 다. 범위가 너무 길어 상자를 만들지 않는 블록은 첫 줄로 `page`·`y` 를 주고 `boxes` 는 빈 목록이다.
- 그 쪽 문서에 화면 빌드가 없거나 그 줄이 그 빌드에 찍히지 않았으면 줄 범위만 오고 `place_error`(`no_build`·`not_in_build`)가 붙는다. `from` 도 같다. `from.pdf_build` 는 뷰어가 그 값이 화면의 빌드와 같을 때만 도착한 문단을 떠난 문단과 같은 높이에 놓는 데 쓰라고 둔 값이다.
- 짝 쪽이 빈 구간이면 `to.ranges` 가 빈 목록이고 `after: {file, line}` 이 그 자리 앞 블록의 끝 줄이다. 앞 블록이 없으면(문서의 맨 앞) `before: {file, line}` 이 뒤 블록의 첫 줄이다. 이때 `to.page`·`to.y`·`to.pdf_build` 는 그 줄이 찍힌 자리이고 `to.boxes` 는 빈 목록이다. 짝 문서에 블록이 하나도 없으면(본문이 빈 번역문) `after` 와 `before` 가 모두 없고 `to.place_error` 는 `not_in_build` 다. 원문에서 번역문으로 갈 때와 번역문에서 원문으로 갈 때 같은 규칙이다.

자리를 줄 수 없으면 `200` 에 `{"pair", "linked", "level": "none", "reason"}` 이다.

| `reason` | 뜻 |
| --- | --- |
| `unlinked` | 연결이 꺼져 있다. 아무것도 되짚지 않는다 |
| `pdf_build_gone` | 요청한 빌드가 이미 지워졌다 |
| `no_text_here` | 그 점 둘레에서 본문 블록의 줄을 얻지 못했다. 빈 줄·주석·머리말처럼 어느 블록에도 들지 않는 줄만 담은 줄 요청도 이 값이다 |
| `no_source_here` | 그 빌드의 줄을 오늘의 원고에서 찾지 못했다(그 뒤에 고쳐졌거나 줄 기록이 없다) |
| `source_unreadable` | 원고 파일을 읽지 못했다 |
| `pair_too_large` | 한도를 넘었다([domain.md](domain.md) §번역 짝). 문서를 끝까지 따라가지 못했는데 요청한 파일이 따라간 파일에 없을 때도 이 값이다 |

### 핀의 `pair`

연결이 켜진 짝의 문서에 있는 줄 핀은 `GET /api/pins` 와 `GET /api/pins/{id}` 에서 읽을 때 계산한 `pair` 를 더 가진다. 레코드에서 `boxes` 다음, `suggest_state` 앞에 온다.

```json
"pair": {"doc": "en", "ranges": [{"file": "paper_en.tex", "lo": 47, "hi": 47}], "level": "block", "how": "tokens"}
```

- 모양은 짝 자리의 `to` 에서 줄에 관한 것과 정밀도다. `doc`, `ranges`, `level`, `how`, 그리고 있을 때만 `more`·`after`·`before` 다. 쪽과 상자는 없다.
- 핀의 줄 범위는 **한 줄이라도 겹치는 블록 전부**로 읽고, 짝 자리는 그 블록들의 짝을 이은 범위다.
- **핀의 `anchor` 가 저장된 줄에 서 있을 때만 붙는다.** `boxes` 와 같은 조건이고 상태를 가리지 않는다(§줄 핀의 상자 (`boxes`)). 유지 실행이 아직 따라가지 못한 열린 핀, 원고가 고쳐진 뒤의 검토 대기·완료 핀, 위치 잃은 핀의 줄 번호는 다른 글을 가리킬 수 있어서, 그 번호를 오늘의 문단으로 읽으면 엉뚱한 문단의 짝을 알려 주게 된다.
- 연결이 꺼졌거나, 짝이 없거나, 영역 핀이거나, 짝을 맞추지 못했거나(한도, 읽지 못함), 핀의 파일을 맞춤이 읽지 않았으면(끝까지 따라가지 못한 문서의 한도 밖 파일 포함) 없다.
- 저장하지 않는다. 원고가 바뀌면 답이 바뀌는 값이다. GET은 저장된 줄 번호를 옮기지 않는다.
- `pins.md` 의 `## 번역 짝` 절이 열린 핀에 대해 같은 자리를 싣는다. 다만 `pins.md` 는 실행이 기억한 맞춤만 쓴다(§번역 짝의 줄과 절).

### 오류

새 경로는 다른 경로와 같은 요청 경계(Host·Origin, 본문 한도), 신원·입장 검사, 문서 선택 규칙을 그대로 거친다. 두 GET은 읽기 경로 표(`READ_PATHS`)에 올라 있다. 문서가 없으면 `404 unknown_doc`, 쿼리와 본문의 `doc` 이 다르면 `400 doc_mismatch` 다.

| 상태 | `reason` | 언제 |
| --- | --- | --- |
| `404` | `no_pair` | 그 문서가 짝에 들지 않았다 |
| `400` | `bad_pair_request` | `pair-place` 의 점 요청과 줄 요청을 섞었거나 어느 쪽도 다 채우지 않았다 |
| `400` | `bad_page`·`page_out_of_range`·`bad_frac`·`frac_outside_page`·`bad_pdf_build` | 점 요청의 값 |
| `400` | `bad_file`·`file_outside_manuscript`·`file_not_found`·`range_outside_file`·`not_integer` | 줄 요청의 값 |
| `400` | `file_not_in_doc` | 그 파일이 그 문서가 읽는 파일이 아니다. 문서를 끝까지 따라갔을 때만 |
| `400` | `bad_linked` | `linked` 가 JSON 불리언이 아니다 |
| `400` | `bad_offset`·`bad_limit` | `/api/pair` 의 쪽 나눔 값 |
| `403` | `viewer_only` | `viewer` 의 `pair-link` |
| `500` | `pins_md_not_written` | 연결 값은 바뀌었고 `pins.md` 를 쓰지 못했다 |
| `503` | `pair_state_unreadable` | `pairs.json` 을 열 수 없다. 아무것도 쓰지 않았다 |

`x`·`y` 거절의 서버 문장은 점에도 맞게 쓰였고, 뷰어의 영어 문장(`viewer/ui_en.json`)은 영역과 점 두 경우에 함께 맞는다. `bad_limit` 의 영어 문장은 경로마다 상한이 달라 상한을 적지 않는다.

## 휴지통

삭제(`/drop`)한 핀은 휴지통에 30일(`TRASH_DAYS`) 동안 머문다(0.2.2+). 저장은 `pins.dropped.jsonl` 이고 레코드는 핀 레코드에 `dropped_at`·`dropped_by` 를 더한 모양이다.

| 동작 | 규칙 |
| --- | --- |
| 보기 | `GET /api/pins/dropped`. 같은 잠금 아래 원본·휴지통을 읽고 살아 있는 번호의 사본과 30일 지난 항목은 싣지 않는다. 항목마다 계산 필드 `expires_ts`(지워질 시각, epoch 초)가 붙는다. 뷰어의 '며칠 뒤 지워짐'이 이것을 써서 보는 기기의 시간대와 상관없다. 읽기는 파일을 고치지 않는다 |
| 되살리기 | `POST /api/pins/{id}/restore`. 누구나(`viewer` 제외). 30일이 지난 항목은 `404` 다. 판정 핀은 사람만 되살린다(에이전트는 `403 verdict_human`, §판정 핀의 삭제와 되살리기) |
| 저절로 지우기 | 30일이 지난 항목은 곧바로 보이지 않고 되살릴 수 없으며, 파일에서는 서버 시작과 요청에 독립된 60초 유지 주기가 7–14일 뒤에 뺀다. 틀린 시계가 휴지통을 비우지 않게 하려는 것이다([domain.md](domain.md) §저장소 안전성). 살아 있는 핀의 그림자는 유지 주기와 삭제·되살리기가 바로 뺀다. GET은 만료·그림자 항목을 숨기기만 한다. 유지 실패는 원본을 보존하고 다음 주기에 재시도하며, 손상 줄은 교체할 때 원래 바이트를 `.corrupt-<시각>.bak`에 남긴다. 나이를 읽을 수 없는 항목은 남긴다 |
| 영구 삭제 | `POST /api/pins/{id}/purge`. **`owner` 역할만** 한다. 휴지통에 없으면 `404` 다. `purged` 감사 이벤트와 서버 로그를 남긴다 |
| 알림 | 작성자가 아닌 쪽이 지우면 작성자에게 `dropped` 이벤트가 간다(§이벤트 (`events.jsonl`)) |

- 핀 번호는 `pins.seq` 에 남으므로 영구 삭제한 번호도 다시 쓰이지 않는다.
- `pins.md` 는 삭제한 핀을 싣지 않는다.
- 0.2.1로 되돌려도 휴지통 파일을 그대로 읽는다. 그 서버는 30일 규칙을 모를 뿐이다.

## 핀 레코드 스키마

핀은 `pins.jsonl` 에 한 줄 한 레코드로 저장된다. 줄은 LF로만 끝난다. 글 안의 U+2028·U+2029·U+0085는 날것으로 남으므로 파일을 직접 읽는 도구도 LF에서만 나눈다([domain.md](domain.md) §저장소 안전성).

```json
{"id": 3, "at": "2026-09-21 20:10:00", "page": 4, "file": "<절대경로>/sections/introduction.tex", "file_rel": "sections/introduction.tex",
 "lo": 120, "hi": 134, "raw_lo": 122, "raw_hi": 131, "kind": "env:minipage", "scope": "env",
 "via": "synctex", "score": 0.93, "note": "이 문단 톤을 낮춰줘", "frac": [0.12, 0.30, 0.55, 0.18],
 "pdf_build": "pages-20260921200500",
 "anchor": {"head": "이 절에서는 소스 재선정 주기를...", "tail": "...효과가 관측된다."},
 "synced_at": 1758450000.0, "sync": "moved +3", "rev": 2, "done": false,
 "author": {"login": "bob@example.com", "name": "Bob Park", "pic": "https://..."},
 "edited_at": "2026-09-21 21:00:00", "edited_by": {"login": "local", "name": "로컬/에이전트"}}
```

새 필드는 모두 선택이다. 새 필드가 없는 옛 레코드도 그대로 읽힌다.

레코드의 모든 문자열은 UTF-8로 인코딩할 수 있어야 한다. JSON 이스케이프의 lone surrogate가 메모·작성자나 모르는 필드의 중첩 값·객체 키에 있으면 그 줄을 건너뛰고 경고한다. 정상 줄은 계속 제공하고, 다음 쓰기 전에 원본 바이트를 보존한다([domain.md](domain.md) §저장소 안전성). 유효한 모르는 필드는 그대로 읽고 되쓴다.

| 필드 | 뜻 |
| --- | --- |
| `file` | 핀이 가리키는 원고 파일의 **이 서버 머신 절대 경로**다. 저장값은 마지막으로 그 핀을 쓰거나 줄을 다시 맞춘 때의 경로다. 응답의 값은 §핀 파일의 위치로 찾은 **지금 경로**(0.3.2+)이고, 찾지 못하면 저장값 그대로다 |
| `file_rel` | (0.3.2+) 저장 전용. 원고 폴더(`--manuscript`) 기준 POSIX 상대 경로다(`sections/introduction.tex`). 서버가 **그 핀을** 만들거나 고치거나(`/edit`, 위치 다시 잡기 포함) 되살릴 때 `file` 과 함께 적는다. 옛 레코드에는 없고, 채우려고 다시 쓰지 않는다. 응답에는 싣지 않는다(대신 `rel_path`). 문자열이 아니면 그 줄은 깨진 줄이다 |
| `doc` | 핀이 속한 문서 키(§문서 매개변수 (`doc=`)). 없는 옛 레코드는 첫 문서로 **읽는다**. 이관 쓰기를 하지 않는다. `GET /api/pins` 응답에는 늘 채워진다(계산) |
| `pdf` | 보기 전용 PDF 문서와 그림 문서의 영역 핀에만 있다. 그 PDF의 절대경로다(그림 문서는 지도가 가리키는 PDF, §보기 전용 PDF 문서의 pick·핀). 이 필드가 있고 `file` 이 없으면 보기 전용 핀으로 검증한다(`page`·`frac` 필수, `lo`·`hi` 없음). 문서 키가 지금 설정에 없어도 깨진 줄로 치지 않는다 |
| `rev` | 레코드 내용이 바뀌는 모든 쓰기(줄 이동·stale, 수정, 닫기, 다시 열기, 되살리기)에서 +1. 없으면 0 |
| `scope` | `raw\|para\|env\|env2\|env3\|lines`, 그림 핀은 `el\|el2\|…\|el8\|fig`, Markdown 핀은 `block\|section`, 텍스트 핀은 `indent` 도 쓴다. 저장할 때 고른 범위 사다리 단계다 |
| `via` | 범위를 찾은 방법 `synctex\|text\|map\|bib`. `map` 은 그림 문서의 요소 지도다. `bib` 는 참고문헌에 찍힌 글로 찾은 `.bib` 항목이고, `file` 은 그 `.bib`, `lo`~`hi` 는 `@type{` 부터 닫는 괄호까지다([domain.md](domain.md) §참고문헌 항목) |
| `el` | 그림 핀만 가진다. 가리킨 요소 `{id, path, label?, part?, impl?: {file, lo, hi}, frac?}`(§그림 문서의 pick·핀)다. 모양이 틀리면 그 줄은 깨진 줄이다. 모양이 틀린 경우는 객체가 아니거나, `id` 가 없거나 문자열이 아니거나 빈 문자열이거나, `path` 가 문자열 목록이 아니거나, `label`·`part` 가 문자열이 아니거나, `impl` 이 `{file: 문자열, lo: 정수, hi: 정수}` 가 아니거나, `frac` 이 숫자 4개가 아닌 때다. 이 필드를 모르는 이전 서버(0.3.5, 0.3.7, 0.3.8에서 확인된다)는 모르는 필드로 지나치고, 되쓸 때 그대로 둔다 |
| `suggest` | LaTeX·Typst·HWP·Word·Markdown·텍스트 문서의 줄 핀만 가진다. 제안 수정 `{base, text}`(§제안 수정 (`suggest`))이고 두 값은 `\r` 이 없는 문자열이다. 모양이 틀리면 그 줄은 깨진 줄이다. 모양이 틀린 경우는 객체가 아니거나, `base`·`text` 가 문자열이 아닌 때다. 그 안의 이 버전이 모르는 키는 그대로 둔다. 이 필드를 모르는 0.4.x 서버는 모르는 필드로 지나치고, 되쓸 때 그대로 둔다 |
| `verdict` | 판정 핀만 가진다. 만든 때의 판정 낱말 `key` 문자열이다(§판정 핀 (`verdict`)). 문자열이 아니거나 `key` 규칙에 맞지 않는 값은 판정으로 치지 않고 저장된 그대로 두며, 그 줄은 깨진 줄이 아니다. 이 필드를 모르는 0.4.x 서버는 모르는 필드로 지나치고, 되쓸 때 그대로 둔다 |
| `idem` | `POST /api/pin` 이 받은 멱등 키다(§멱등 키 (`idem`)). 키를 보낸 핀만 가지며 만들 때 레코드의 마지막에 적는다. 저장 전용이라 응답과 `pins.md` 에 싣지 않는다. 키 형식이 아닌 값(손으로 고친 줄)은 키로 치지 않고 저장된 그대로 두며, 그 줄은 깨진 줄이 아니다. 이 필드를 모르는 옛 서버는 모르는 필드로 지나치고 되쓸 때 그대로 둔다. 그 서버의 응답에는 이 필드가 그대로 보인다 |
| `quote` | 선택. 호출자가 붙인 짧은 인용이다. 뷰어는 pick 의 `quote`(드래그한 PDF 글자)를 넣는다. 한글·한자·가나 낱말은 하이픈 없이 줄 끝에서 끊기고, 한자·가나 옆에는 쪽에만 있는 틈이 있다(`4 文字`, 폭을 채우려 글자마다 벌린 줄). 그런 자리는 원고가 붙여 쓴 곳이면 붙이고, 띄어 쓴 곳이거나 알 수 없으면 한 칸 띄운다(`row_ends.py`). 160자에서 자른다. `GET /api/pins` 는 저장값 그대로 돌려주고, pins.md 의 `«…»` 는 60자다(§메모 칸의 덧붙임) |
| `pdf_build` | `frac` 을 찍은 빌드 id(쪽 디렉토리 이름). 없으면 옛 핀이다. 옛 필드명 `frac_build` 도 같은 뜻으로 읽는다([build-sync.md](build-sync.md) §위치 추정 (`est`)). Markdown 핀에는 `page`·`frac` 과 함께 없다(§Markdown 문서의 핀) |
| `anchor` | `{head, tail, head_off, tail_off}`. 줄 맞춤의 기준이다. `*_off` 가 없는 옛 앵커는 0으로 본다. 줄 맞춤이 핀을 따라 옮기면 지금 줄에서 다시 뜬 값으로 바뀐다([domain.md](domain.md) §줄 번호 재동기화) |
| `stale`·`sync` | 줄 맞춤의 결과다. `stale: true` 는 자리를 잃었다는 뜻이고 그때만 있다. 글을 찾지 못했거나 파일이 사라졌다. 파일이 사라졌으면 `file`·`lo`·`hi` 는 마지막 자리이고 응답에 `rel_path` 가 없다. `sync` 는 `ok`, `moved ±N`, `lost` 다([domain.md](domain.md) §줄 번호 재동기화 (`anchor`), §파일이 사라진 핀) |
| `kind` | `paragraph\|float\|block\|none`(옛 값) 또는 `env:<이름>`, `lines`. 그림 핀은 `el:<부품>`(`el:MonthCell`, `el:?`)과 `figure`. Markdown 핀은 `md:paragraph\|md:item\|md:table\|md:code\|md:quote\|md:html\|md:front\|md:math` 와 `md:section`. 텍스트 핀의 들여쓰기 블록은 `indent`. 모르는 값은 원문 그대로 둔다 |
| `author` | 만든 사람 `{login, name, pic?}` |
| `edited_at`, `edited_by` | 저장 뒤 마지막 수정 시각과 사람 |
| `closed_by` / `reopened_by` | 닫은 사람과 다시 연 사람(`done_at`·`reopened_at` 과 함께) |
| `close_reply` / `close_ref` | 닫을 때 남긴 선택 사유. 무엇을 고쳤는지(≤500자)와 참조(PR 번호 등, ≤80자)다. 첫 닫기에만 적히고 `reopen` 이 지운다(§닫을 때 사유 남기기) |
| `changes` / `changes_at` | (0.3+) 닫을 때 남긴 선택 `[{file, lo, hi}]` — 이 핀 때문에 바꾼 줄(커밋 뒤 번호, `file` 은 절대 경로)이다(§닫을 때 사유 남기기). `changes_at` 은 그 닫기의 `done_at` 이다(§핀 단위 변경 보기). 첫 닫기에만 적히고 `reopen` 이 둘 다 지운다. 모양이 틀리면(목록이 아니거나 `file` 이 문자열이 아니거나 `lo`·`hi` 가 정수가 아니면) 그 줄은 깨진 줄이다 |
| `dropped_by` / `restored_by` | 삭제 기록(`pins.dropped.jsonl`)의 삭제자, 되살린 레코드의 복원자(`dropped_at`·`restored_at` 과 함께) |
| `kind_req` | `fix`\|`question`. 핀 종류다(§스레드 (답글)). 없으면 fix |
| `thread` | 답글과 상태 전환 기록 `[{id, by, at, text, mentions?, ev?, ref?}]`(§스레드 (답글)) |
| `mentions` | 메모가 부른 사람의 로그인 목록(§@태그·사람·이벤트) |
| `assignee` | 담당. `agent` 또는 사람 로그인이다(§@태그·사람·이벤트). 없으면 옛 핀이고 추론 규칙을 따른다 |
| `review` | `true` = 검토 대기. `done:true` 와 함께일 때만 뜻이 있다(§검토 대기) |
| `confirmed_by` / `confirmed_at` | 검토 대기를 확인한 사람과 시각 |
| `claimed_by` / `claimed_at` / `claim_ts` / `claim_until` / `eta_ts` | 처리 중 표시(§처리 중 표시 (claim)). `claimed_by` 는 작성자 귀속과 같은 `{login,name}` 형식이고, `claimed_at` 은 시작 시각 문자열이다. `claim_ts`(시작), `claim_until`(잠금 자동 해제), `eta_ts`(예상 완료)는 epoch 초다. `claim_until` 이 지난 값이면 없는 것으로 본다. `close`·`drop`·`unclaim` 이 모두 지운다 |

`snippet`, `warn`, `levels`, `default_level`, `rel`, `rel_path`, `overlaps`, `est`, `state`, `addressed`, `mark`, `mark_page`, `el_sync`, `pair`, `suggest_state` 는 응답에만 있고 저장하지 않는다(§겹친 핀과 덧붙이기, [build-sync.md](build-sync.md) §위치 추정 (`est`)). `rel_path`(0.3.2+)는 §핀 파일의 위치로 찾은 원고 폴더 기준 상대 경로이고, 옛 레코드에도 계산해서 싣는다. 찾지 못하면 없다. `rel`(겹침 관계)과는 다른 필드다.

**응답에는 NaN·Infinity 가 없다.** 저장된 숫자에 NaN·Infinity·float 로 담을 수 없는 큰 정수(손으로 고친 줄이나 옛 줄에 생길 수 있다)가 있으면, 모든 핀 응답이 그 숫자를 `null` 로 준다. `GET /api/pins`, `GET /api/pins/{id}`, 휴지통 목록, 변경 요청의 응답 `pin`, 그리고 `409 claimed` 의 `claim_until`·`eta_ts` 가 모두 그렇다. `frac` 과 `el.frac` 은 원소 하나라도 그러면 필드 전체가 `null` 이다. 유한한 원소로 상자를 맞추면 지어낸 위치에 표시가 그려지기 때문이다. 그 밖의 숫자는(`synced_at`·`score`·`claim_until`·`claim_ts`·`eta_ts`, 그리고 `anchor`·`thread`·모르는 필드 안의 숫자) 하나씩 `null` 이다. 저장된 줄은 고치지 않는다.

### 핀 파일의 위치

원고 체크아웃을 옮기면(이름 바꾸기, 새 클론 위치, 다른 머신, 상태 디렉터리 복원) 저장된 절대 경로 `file` 이 옛 위치를 가리킨다. 그래도 그 핀이 원고 밖으로 보여 줄 맞춤·범위 수정·인용이 멈추지 않게, 서버는 읽을 때마다 아래 순서로 핀의 파일을 지금 원고 폴더에서 찾는다(`pin_rel_path`, 0.3.2+). 먼저 맞는 것을 쓴다.

1. 저장된 `file` 이 지금 원고 폴더 안이면(심볼릭 링크를 푼 뒤) 그 경로다. 파일이 지워졌어도 그렇다.
2. `file_rel` 이 비어 있지 않은 상대 경로이고 `..` 조각이 없으며 저장된 `file` 이 그 경로로 끝나면 `<원고 폴더>/<file_rel>` 이다. 다만 `file` 의 꼬리 가운데 `file_rel` 보다 긴 것이 원고 안에 있으면 그것이다(원고 폴더를 넓힌 경우). `file_rel` 을 모르는 이전 버전이 위치를 다시 잡으면 `file` 만 바뀌어 둘이 어긋나므로, 그렇게 어긋난 `file_rel` 은 버린다.
3. 옛 레코드는 `file` 의 꼬리 가운데 **핀의 문서 폴더**(그 문서의 빌드 루트) 안에 실제로 있는 가장 긴 것이다(`sections/intro.tex` 가 `intro.tex` 보다 앞선다). `..` 조각이 든 꼬리는 보지 않는다. 꼬리는 문서 폴더에 이어 붙여 찾는다(0.3.4+). 그래서 여러 문서 인스턴스에서 다른 문서의 같은 이름 파일(`response/main.tex`)로 풀리지 않고, `--doc` 과 함께 이름을 바꾼 문서 폴더(`response/` → `reply/`)도 따라간다. `--doc` 없이 띄운 인스턴스는 문서 폴더가 원고 폴더다. `--doc` 이 하나라도 하위 폴더를 가리키면 그 폴더에서만 찾는다. 레코드의 문서가 지금 설정에 없으면 원고 폴더 전체에서 찾는다. 1·2는 기록된 사실이라 문서 폴더로 좁히지 않는다.
4. 어느 것도 맞지 않으면 원고 밖이다. 줄 맞춤·`lo`/`hi` 수정(`400`)·`«…»` 인용이 멈추고 그 파일은 읽지 않는다.

1~3의 결과도 심볼릭 링크를 푼 경로가 원고 폴더 안일 때만 쓴다. 원고 안의 링크가 바깥을 가리키면 원고 밖이다. 찾은 경로는 줄 맞춤, 범위 수정, `pins.md` 위치 칸과 인용, 겹침 계산(`rel`·`overlaps`), 그리고 응답의 `file`·`rel_path` 에 쓴다. 핀 단위 변경 보기는 이 순서로 찾지 않는다(아래).

응답 하나(목록 한 번, 핀 한 건, `pins.md` 한 번)와 쓰기 앞의 줄 맞춤 한 번은 같은 `file`·`file_rel`·문서 폴더를 한 번만 찾고 그 답을 그 계산 안의 모든 핀에 쓴다. 다음 요청은 다시 찾는다. 요청 사이에 기억하는 것은 없으므로, 원고 안의 파일이나 폴더가 링크로 바뀌면 다음 응답부터 그 핀은 원고 밖이다. 핀 한 건(`GET /api/pins/{id}`)과 한 문서의 목록(`?doc=`)이 계산하는 것은 그 핀·그 문서의 레코드뿐이다. 겹침(`rel`)과 판정 대체(`superseded_by`)는 다른 핀과의 관계라서 어느 조회에서든 살아 있는 모든 핀으로 계산한다. 응답의 필드·순서·값은 전체 목록에서 같은 핀을 골랐을 때와 같다.

**핀 단위 변경 보기의 경로.** 핀 단위 변경 보기(§핀 단위 변경 보기)는 핀의 `file` 과 닫을 때 보낸 `changes[].file`(0.3.4+)을 지금 원고 폴더에서 찾지 않는다. 아래 순서로 시작할 때 등록한 원고 폴더 아래에 놓고 먼저 맞는 것을 쓴 뒤, 저장소 기준 경로로 바꾼다. 요청마다 심볼릭 링크를 풀지 않는다. 원고 안의 폴더가 시작한 뒤 링크로 바뀌어도 핀의 파일과 범위가 그대로이게 하려는 것이다.

- 저장된 경로가 등록한 원고 폴더 안이면(`..` 은 접고 심볼릭 링크는 풀지 않는다) 그 경로다. 파일이 지워졌어도 그렇다.
- 옮기거나 다른 곳에 클론한 체크아웃의 레코드는 그 레코드의 `file_rel` 로 놓는다. 2와 같은 검사를 거친 `file_rel` 을 `file` 에서 떼어 낸 앞부분이 그 레코드를 쓴 원고 폴더다. 핀의 파일과 `changes` 의 경로는 그 폴더 아래의 같은 경로로 놓는다. 더 긴 꼬리는 찾지 않는다. 그래서 옮긴 원고에서도 에이전트가 기록한 줄(`source:"changes"`)을 쓴다.
- 같은 원고를 다른 경로로 가리키는 링크를 거쳐 쓴 경로는 시작할 때 한 번 푼 폴더로 놓는다. 원고 폴더로 가는 링크로 적힌 옛 레코드(`file_rel` 없음), 핀의 `file` 은 등록한 경로인데 `changes` 만 링크로 적힌 레코드, 체크아웃을 옮기면서 옛 자리에 새 자리로 가는 링크를 남긴 원고의 옛 레코드가 그렇다. 서버는 시작할 때, 요청을 받기 전에 살아 있는 핀과 휴지통의 레코드를 읽는다. 앞의 두 규칙으로 놓지 못한 경로마다 그 폴더의 심볼릭 링크를 한 번 풀고(서로 다른 폴더 512개까지, `RECORDED_FOLDERS_MAX`), 등록한 원고 폴더 안으로 풀리는 폴더만 그 짝과 함께 기억한다. 원고 폴더 밖, 점으로 시작하는 이름 아래, 상태 폴더 안으로 풀리는 폴더는 기억하지 않는다. 경로는 짝 폴더 아래에 같은 파일 이름으로 놓는다. 파일 이름의 링크는 풀지 않으며, 파일이 지워졌어도 놓는다. `pins.jsonl` 이나 휴지통 파일을 읽지 못하면(그 자리에 폴더가 있는 경우 등) 그 파일의 레코드는 건너뛰고 시작은 이어 간다.
- 기억한 짝은 그 실행 동안 바뀌지 않는다. 시작한 뒤 그 링크를 원고 안의 다른 폴더나 원고 밖, 점으로 시작하는 폴더로 바꾸거나 링크를 새로 만들어도 놓는 자리는 그대로다. 짝은 다음 시작이 그때의 레코드와 링크로 새로 정한다. 시작한 뒤 서버가 쓰는 경로(핀을 만들거나 고치거나 되살릴 때의 `file`, 닫을 때의 `changes`)는 이미 등록한 원고 폴더 아래라 짝이 필요 없다.
- 어느 규칙으로도 놓지 못하면 놓지 않는다. 옛 자리에 링크를 남기지 않고 옮긴 원고의 옛 레코드(`file_rel` 없음, 0.3.2 전)나, 그 레코드의 원고 폴더 밖이면서 등록한 원고 폴더로 풀리지 않는 경로가 그렇다. 놓은 경로가 점으로 시작하는 이름 아래이거나 상태 폴더 안이어도 버린다. 놓지 못한 `changes` 경로는 버리고 핀의 범위로 추정(`inferred`)한다. 핀의 파일도 놓지 못하면 커밋 전체를 보인다.
- 저장된 `changes` 는 다시 쓰지 않고, 응답의 `changes[].file` 도 저장값 그대로다.

- **쓰기 마이그레이션은 없다.** 읽기가 `file_rel` 을 채우지 않는다. 다른 핀의 변경·닫기·claim 으로 파일을 다시 쓸 때도 그렇다.
- **줄 맞춤.** 찾은 파일이 저장된 `file` 과 다르면(옮긴 레코드) `synced_at` 은 다른 파일에서 잰 값이다. 그래서 anchor 머리 줄이 기록된 자리에 그대로 있을 때만 줄 맞춤을 건너뛴다. 그대로 옮긴 경우에는 아무것도 쓰지 않는다. 내용이 달라 다시 맞추면 그 파일을 `file` 에 함께 적어, 줄 번호와 `file` 이 같은 파일을 가리키게 한다. anchor 가 없는 옛 핀은 옮긴 파일에서 anchor 를 채우지 않는다.
- 0.3.1 이하로 되돌려도 된다. 그 버전은 `file_rel` 을 모르는 필드로 지나치고, 다시 쓴 레코드의 `file` 은 지금 경로라 원고 안이다. 그 버전의 응답에는 `rel_path` 가 없다.

## pins.md 형식

`<state_dir>/pins.md` 는 에이전트가 읽는 열린 핀 표다. 5열 표 `| # | 쪽 | 위치 | 범위 | 메모 |` 로 되어 있다.

- 작성자 열은 없다. 작성자는 `GET /api/pins` 와 뷰어 카드에서 본다. 닫힌 핀도 마찬가지다.
- 스니펫은 일부러 넣지 않는다. 줄 범위만 있으면 에이전트가 원본을 `Read` 로 직접 읽는 편이 항상 더 싸고 정확하다. 스니펫은 그 시점의 스냅샷이라 원본과 어긋날 수 있다.
- 열린 핀에 제안 수정이 있으면 표 뒤에 `## 제안 문안` 절이 온다. 그 글은 원문 스니펫이 아니라 작성자가 쓴 교체 문안이다(§제안 문안).

> **주의**
>
> 아래의 한국어 문자열(열 머리, 번호 칸 표시, 상태 이름, 머리줄)은 계약의 일부다. 뷰어 UI는 다른 언어로 현지화될 수 있어도, pins.md와 API의 필드·상태 이름은 번역하지 않고 바꾸지 않는다.

### 머리줄

1. `원고: <경로>` 바로 다음 줄은 `논문: <이름표> · 저장소: <git origin URL 또는 (없음)>` 이다([operations.md](operations.md) §여러 논문 인스턴스를 동시에 띄울 때). 여러 인스턴스를 동시에 열었을 때 다른 논문의 핀을 처리하지 않게 하려는 줄이다. URL 은 사용자 정보(`사용자@`·`사용자:비밀번호@`)를 뺀 값이고(ssh 사용자 이름은 남긴다), `GET /api/meta` 의 `repo` 도 같은 값이다. 모든 독자가 읽는 값이라 origin 에 넣어 둔 토큰이 실리지 않게 한다([ADR-0062](../adr/0062-loopback-origin-port-and-repo-credentials.md) D3).
2. `저장소` 값이 있으면 안내 문단에 `처리 전 자기 체크아웃의 git remote get-url origin 이 위 저장소와 같은지 확인(URL 의 사용자 정보 사용자@·사용자:비밀번호@ 는 빼고 본다. ssh 사용자 이름은 남아 있다). 다르면 다른 논문의 핀이니 멈춘다` 가 덧붙는다.
3. 그다음 `head.txt`·`built_at.txt` 가 둘 다 있으면 두 줄이 온다. `기준: <head 짧은 해시> · 빌드 <built_at>` 과 `다른 체크아웃에서 처리하면 먼저 git rev-parse --short HEAD 가 같은지 확인` 이다. git 저장소가 아니거나 아직 빌드하지 않아 파일이 없으면 이 두 줄만 생략한다.
4. `갱신:` 줄 바로 다음 줄은 요청자 줄이다. `GET /pins.md` 에서는 그 요청이 누구로 기록되는지(``요청자: <이름>(`<로그인>`) · 역할 … · 신원 출처 …``), 디스크 사본에서는 `요청자: 없음(디스크 사본) — …` 이다(§pins.md 요청자 줄).
5. 안내 문단은 닫기 안내로 시작한다(§닫기 안내 줄).
6. 안내 문단 바로 뒤에 `처리를 시작하는 핀은 먼저 잡는다 — … <base>/api/pins/N/claim … · 포기하면 <base>/api/pins/N/unclaim` 과 `에이전트 인증: 모든 요청에 Authorization: Bearer <토큰> 헤더를 붙인다(…) · 헤더 없는 로컬 요청을 에이전트로 받는 방식은 폐지 예정이다 · 테일넷 주소(원격)로 오는 신원 헤더 없는 요청(태그 장치 등)은 403 이다 — …` 이 늘 붙는다. 전문은 §인증의 pins.md 안내 줄에 있다.

### 닫기 안내 줄

안내 문단은 닫기 안내로 시작한다. 줄은 `처리한 핀은 닫는다` 로 시작하고, 닫을 때 `changes` 와 `ref` = `PR #번호 (커밋 해시)` 를 보내라고 하며, 핀별 커밋은 권하되 요구하지 않는다. `<base>` 는 base URL이다.

```text
처리한 핀은 닫는다 — 닫을 때 `changes` 에 이 핀 때문에 바꾼 줄 범위를, `ref` 에 `PR #번호 (커밋 해시)` 를 적는다: `curl -X POST -H 'Content-Type: application/json' -d '{"reply":"무엇을 고쳤는지(≤500자)","ref":"PR #12 (커밋 해시)","changes":[{"file":"main.tex","lo":12,"hi":14}]}' <base>/api/pins/N/close`(본문 생략 가능, 그러면 옛 방식처럼 사유 없이 닫힘. `changes` 의 줄 번호는 `ref` 의 커밋이 만든 판 기준 — 스쿼시 머지 뒤 닫으면 머지된 main 기준, 경로는 위치 칸 기준. 핀마다 커밋을 나누면 더 좋지만 필수는 아니다) · 줄 번호는 갱신 시각 기준이니 원문을 다시 읽고 고친다 · …
```

### 열

- **위치**: `--manuscript`(`C.src`) 기준 **상대경로**다. 루트 파일은 basename과 같다. `\input`·`\include` 로 쪼갠 하위 파일은 `sections/intro.tex L12-L18` 처럼 구분된다. 원고 체크아웃을 옮긴 뒤에도 같다(§핀 파일의 위치). 원고 밖으로 풀리는 핀만 파일 이름으로 줄어든다. 파일명의 `|` 는 `\|` 로 이스케이프한다(아래 §이스케이프).
- **범위**: `scope` 가 있으면 `env*`→`env:<이름>`, `para`→`paragraph`, `raw`·`lines`→`lines`, `block`→핀의 `md:` `kind`(`md:` 가 아니면 `block`), `section`→`md:section`, `indent`→`indent` 로 쓴다. 없으면 옛 `kind` 값을 그대로 쓴다.
- **줄 번호 시점**: 서버가 마지막으로 줄을 맞춘 때 기준이다. `<state_dir>/pins.md`·`GET /pins.md`·`GET /api/pins` 가 모두 그렇고, 조회는 줄을 다시 맞추지 않는다. 앞선 핀을 고친 직후에는 유지 실행이 따라오기 전의 번호일 수 있으므로 원문을 다시 읽고 고친다(§GET의 영속 무효과).

### 번호 칸의 표시

표시는 번호 뒤에 ` · ` 로 이어 쓴다. 예: `7 · #6 범위 안 · 처리 중(에이전트 B, 약 10분) · 수정됨`. 기호(`⊂#N` `⏳` `✎` 같은) 대신 뜻이 드러나는 짧은 말을 쓴다. 겹침 표시는 핀당 하나이고, 우선순위는 같은 범위 > 범위 안 > 일부 겹침이다.

| 표시 | 뜻 | 에이전트의 행동 |
| --- | --- | --- |
| `#N과 같은 범위` | 열린 핀 `#N` 과 줄 범위가 똑같다. 같은 곳을 두 번 찍은 경우다. 그런 상대가 여럿이면 id가 가장 작은 것을 쓴다. 두 핀 모두에 붙는다 | 한 번에 고치고 둘 다 닫는다 |
| `#N 범위 안` | 이 핀이 열린 핀 `#N` 범위 **안**에 통째로 든다. 범위가 가장 작은 바깥 핀 하나만 표시한다. 뷰어 카드의 태그도 같은 규칙이라 이 파일과 화면 표기가 어긋나지 않는다 | `#N` 과 한 번에 고치고 둘 다 닫기를 권한다. 따로 고치면 같은 문단을 두 번 손대거나 `#N` 의 제약을 놓칠 수 있다 |
| `#N과 일부 겹침` | 일부만 겹친다. 위 둘이 없을 때만, id가 가장 작은 상대로 붙는다. 조사(`과`·`와`)는 숫자 읽기의 끝소리로 가린다(`#20과`, `#2와`) | 참고만 하고 각자 처리해도 된다 |
| `처리 중(<이름>, 약 N분)` | 다른 에이전트가 유효한 claim을 쥐고 있다(§처리 중 표시 (claim)). 이름은 `claimed_by.name` 이다. 토큰이면 토큰 이름, 헤더 없는 루프백 요청이면 `로컬/에이전트` 다. `약 N분` 은 남은 견적(5분 단위 올림)이고, 넘겼으면 `예상 초과`, 견적이 없으면 이름만 쓴다 | **건너뛴다.** 처리 중인 사람과 겹치지 않게 한다 |
| `수정됨` | 저장한 뒤 메모나 범위를 수정했다(`edited_at` 있음) | — |
| `위치 잃음` | 위치를 잃었다(`stale`). 글을 찾지 못했거나 파일이 사라졌다 | 방금 그 범위를 직접 고친 직후라면 이미 반영됐을 수 있다. 원문을 확인하고 닫아도 된다. 무조건 사용자에게 보고할 필요는 없다. 단 방금 자기가 만든 변경이 원인일 때에 한한다 |
| `요소 잃음` | 그림 핀의 요소가 지금 그림의 지도에 없다(`el_sync` 가 `lost`) | 추측해 닫지 않고 보고한다 |
| `번역 짝` | 연결이 켜진 번역 짝의 문서에 있는 열린 핀이고, 짝 문서에 자리가 있다(§핀의 `pair`). 다른 표시 뒤, 제안 수정 표시 앞에 붙는다 | 아래 `## 번역 짝` 절에서 그 핀의 짝 자리를 읽고, 안내 문단의 번역 짝 구절대로 처리한다(§번역 짝의 줄과 절) |
| `제안 수정` | 작성자가 바꿀 글을 직접 썼고(§제안 수정 (`suggest`)), 지금 줄이 그 원문과 같다(`suggest_state` 가 `ready`) | 메모를 다시 쓰지 말고 `## 제안 문안` 절의 글(정본은 `GET /api/pins/N` 의 `suggest.text`)을 위치 칸의 줄 범위에 넣는다. 넣기 전에 명백한 오류를 보고, 뜻이 그대로인 오타·문장 오류만 최소로 고쳐 알린다. 뜻이 걸리면 넣지 않고 묻는다 |
| `제안 수정(원문 바뀜)` | 지금 줄이 그 원문과 다르다(`changed`) | 넣지 않는다. 답글로 알리고 핀을 열어 둔다 |
| `제안 수정(확인 불가)` | 원문과 대조할 수 없다(`unknown`: 위치 잃음, 파일을 찾거나 읽지 못함) | 넣지 않는다. 답글로 알리고 보고한다 |
| `판정 <낱말>` | 작성자가 그 문서의 판정 낱말 하나를 골랐다(§판정 핀 (`verdict`)). `<낱말>` 은 저장된 `key` 그대로다 | 그 문서 저장소의 규칙대로 처리한다. 순서와 하나씩 처리하는 규칙은 안내 구절(§판정 핀의 행)과 SKILL을 따른다 |
| `판정 <낱말>(쪽 전체)` | 그 판정이 쪽 전체 대상, 곧 그림 문서의 그 쪽 그림이나 보기 전용 PDF의 그 쪽에 대한 것이다(§쪽 전체 대상) | 위와 같다. 대상은 그 그림(`el.id`)이나 그 쪽이다 |
| `#N로 대체됨` | 같은 대상에 `verdict` 가 있는 더 새 판정 핀 `#N` 이 있다(`superseded_by` 가 `N`, §판정 핀 읽기). 메모 첫 낱말로 쓴 옛 판정 핀은 서버가 읽지 않으므로 `#N` 이 지금 판정이라는 뜻은 아니다. 판정 표시 바로 뒤에만 온다. 조사(`로`·`으로`)는 숫자를 읽을 때 마지막 소리로 가린다(`#17로`, `#16으로`, `#10으로`, `#1000000000000`(일조)은 `로`) | 실행하지 않는다. 대상 풀기와 사람 담당·남이 처리 중인 핀 확인을 하고, 닫기 직전에 다시 읽어 그대로면 `#N 판정이 앞섭니다` 답글로 닫는다. 표시가 없다고 지금 판정은 아니다 |

제안 수정 표시는 다른 표시를 모두 쓴 뒤 맨 끝에 붙는다. 판정 표시는 거꾸로 번호 바로 뒤, 다른 표시보다 앞에 붙는다. 무엇을 하는 핀인지가 어떻게 다룰지보다 먼저 읽히게 하려는 것이다. 예: `41 · 판정 채택(쪽 전체) · 처리 중(에이전트 B, 약 10분)`. 대체된 판정이면 판정 표시 다음에 `#N로 대체됨` 이 온다. 예: `41 · 판정 보류 · #43으로 대체됨 · 처리 중(에이전트 B, 약 10분)`.

표시 범례 줄은 열린 핀에 표시가 하나라도 있을 때만 실린다. 모양은 `표시: '#N 범위 안'·'#N과 같은 범위' = … · '#N과 일부 겹침' = … · '처리 중(이름, 약 N분)' = … · '수정됨' = … · '위치 잃음' = … · «…» = …` 다. 범례의 `«…»` 는 줄 안에서 가리킨 부분의 렌더 글자다. 그림 핀에서 `«…»` 는 요소 이름이고, `요소 잃음` 에는 범례 항목이 없다. 둘은 그림 핀 안내 문단이 설명한다(§그림 핀의 행). 열린 핀에 `번역 짝` 표시가 있을 때만 범례 끝(제안 수정 항목 앞)에 `'번역 짝' = 다른 언어판에 짝 자리가 있다, 아래 '## 번역 짝' 에서 찾는다` 항목이 붙는다. 열린 핀에 제안 수정 표시가 있을 때만 범례 끝에 `'제안 수정' = 작성자가 바꿀 글을 직접 썼다, 아래 '## 제안 문안' 의 글을 위치 칸의 줄 범위에 넣는다(명백한 오타·문장 오류만 최소로 고쳐 알린다. '(원문 바뀜)'·'(확인 불가)' 가 붙으면 넣지 말고 답글로 알린다)` 항목이 하나 더 붙는다. 열린 핀에 판정 표시가 있을 때만 범례 맨 끝(제안 수정 항목이 있으면 그 뒤)에 판정 항목이 붙는다(§판정 핀의 행). 열린 핀에 `#N로 대체됨` 이 있을 때만 그 항목이 판정 항목 뒤에 하나 더 붙는다.

### 질문·다시 열림·사람에게 물은 핀

번호 칸에는 다음 표시도 붙는다.

| 표시 | 뜻 | 에이전트의 행동 |
| --- | --- | --- |
| `질문` | 질문 핀(`kind_req=question`) | 답글을 단 뒤 따로 닫는다(§스레드 (답글)) |
| `다시 열림` | 마지막으로 완료된 뒤 다시 열린 적이 있다. 지금 차례가 다시 엶부터 시작한다 | — |
| `→ @이름` | 담당이 사람인 핀이다. 담당 없는 옛 핀은 사람에게 물은 질문 핀이다(§@태그·사람·이벤트) | 사용자가 시키지 않으면 건너뛴다 |
| `참고 @이름` | 알림만 간 참고용 태그다. 담당이 사람인 핀에서도 담당이 아닌 태그는 여기에 붙는다 | 건너뛰지 않는다 |

표시 순서(우선순위)는 `다시 열림` > `→ @이름`·`참고 @이름` > `질문` 이다. 메모 칸 뒤에는 지금 차례의 스레드가 `[스레드 N건] 이름: … ⏎ 다시 연 이유(이름): …` 로 붙는다. 뒤에서 3건, 한 건 200자까지다. 나머지는 `GET /api/pins/{id}` 로 읽는다. 사람에게 물은 핀이 있으면 안내 문단에 건너뛰기 규칙이 붙는다.

### 메모 칸의 덧붙임

**`«…»` 인용.** 메모 앞에 최대 60자 인용이 붙는 조건부 예외다. 다음 세 조건을 모두 만족할 때만 붙는다.

1. 핀 범위가 **한 줄**이다.
2. 그 줄이 **600자를 넘는다.** 문단 하나가 줄바꿈 없이 이어지는 원고에서는 줄 번호만으로 지목한 부분을 찾을 수 없다.
3. `scope` 가 `raw`·`para`·없음이다.

60자를 넘어 잘렸으면 인용 끝에 `…` 를 붙인다(예: `«문장의 앞부분까지만…»`). 잘린 인용을 완결된 문장으로 오인하지 않게 하려는 것이다. 핀은 `quote` 를 160자까지 저장하지만 이 인용은 그중 60자다. 60자 이하로 저장된 인용은 그대로 보인다.

> **주의**
>
> 이 인용은 `pdftotext` 로 렌더된 글자다. 검색 힌트일 뿐, `Edit` 의 `old_string` 으로 그대로 쓸 문자열이 아니다. 리거처, 하이픈, 공백이 원문 LaTeX 소스와 다를 수 있다. 줄 범위로 파일을 `Read` 한 뒤 인용을 검색해 정확한 위치를 확인한다.

**메모 앞 `[작성자]`.** 열린 핀의 작성자가 2명 이상이면 메모 앞에 `[<author.name>] ` 이 붙는다. 작성자는 `author.login` 으로 가르고, 작성자 없는 옛 핀은 한 부류로 친다.

- `@` 로 시작하지 않게 한 것은 @태그로 잘못 읽히지 않게 하려는 것이다. `@Alice Kim: …` 은 멘션처럼 보인다.
- 작성자가 1명뿐이면 토큰을 아끼려고 붙이지 않는다.
- 결과 보고나 `close` 의 `reply` 를 쓸 때 누구 핀인지 참고하는 용도다([domain.md](domain.md) §작성자 귀속). 배정 기준이 아니다.

### 검토 대기와 닫힌 핀

- **검토 대기**: 열린 표에서 빠지고 맨 아래 `## 검토 대기 N건 — …처리하지 않는다` 소절의 4열 표 `| # | 위치 | 확인할 사람 | 닫을 때 남긴 답 |` 에 실린다. 여러 문서면 위치 앞에 문서 키가 붙는다. 검토 대기 핀이 있을 때만 머리줄에 `검토 대기 N건(맨 아래, 처리하지 않는다)` 이 낀다.
- **닫힌 핀**: 표에서 빠지고 머리줄에 건수로만 남는다(`닫힌 핀 N건(뷰어의 '닫힌 핀'에서 확인)`). 닫힌 핀이 쌓여도 `<state_dir>/pins.md` 크기가 늘지 않는다.

### 여러 문서

`--doc` 이 둘 이상이거나, 첫 문서가 아닌 키의 열린 핀이 있거나, 그림 문서나 Markdown·텍스트 문서가 있으면 여러 문서 모양이 된다. 그림 문서와 Markdown·텍스트 문서는 그것이 인스턴스의 유일한 문서여도 늘 자기 소절을 가진다. 파일은 한 장 그대로다.

1. 머리에 `` 문서: 본문(`ms`) 3건 · … · 리뷰어 코멘트(`rv`, 보기 전용) 1건 `` 한 줄과 소절 안내를 둔다. 번역 짝을 선언했으면 `문서:` 줄과 소절 안내 사이에 짝마다 `번역 짝:` 줄이 온다(§번역 짝의 줄과 절).
2. 열린 핀이 있는 문서마다 소절 `` ## <이름> · `<키>` · `<--manuscript 기준 경로>` `` 를 둔다. 보기 전용이면 제목 끝에 `— 보기 전용 PDF(줄 번호 없음)` 이, 그림 문서면 `— 그림(요소 지도)` 가, Markdown 문서면 `— Markdown(쪽 없음)` 이, 텍스트 문서면 `— 텍스트(쪽 없음)` 이 붙는다.
3. 소절 안에 그 문서의 `기준: <head> · 빌드 <built_at>` 줄이 온다. 원고에서 빌드하지 않는 문서(보기 전용 PDF와 그림 문서)는 `빌드` 대신 `그림` 이라서 `기준: <head> · 그림 <built_at>` 이다. 그 문서의 `head` 가 있고 `-` 가 아니며(git 밖이면 `-`) `built_at` 이 있을 때만 이 줄이 온다. `head` 가 `-` 이면 이 줄은 없다. 그 뒤에 5열 표가 온다.

머리의 단일 `기준:` 줄은 소절로 옮겨 간다. 설정에 없는 문서 키의 핀은 `` ## 설정에 없는 문서 · `<키>` `` 소절로 드러난다. 단일 문서(그림 문서·Markdown 문서·텍스트 문서가 아닌)에는 문서 소절이 없다. 머리의 `문서:` 줄에는 보기 전용 문서만 `보기 전용` 이 붙고, 그림 문서에는 붙지 않는다.

### 보기 전용 핀의 행

- 위치 칸은 `쪽 3, 영역 가로 10–60% 세로 20–30%` 모양이다.
- 범위 칸은 `영역` 이다.
- 메모 앞에 영역 글자 `«…»` 가 늘 붙는다. 한 줄·600자 조건이 없다. 줄 번호가 없어 영역 글자가 유일한 원문 단서이기 때문이다.
- 보기 전용 PDF 의 영역 핀이 있으면 안내 문단에 "줄 번호가 없다 — 쪽·영역 글자·메모로 판단, 고칠 곳은 LaTeX 문서에서" 가 붙는다. 그림 문서의 영역 핀과 `el` 이 있는 영역 핀은 그림 핀이라 이 안내를 붙이지 않는다.

### 그림 핀의 행

그림 핀은 그림 문서의 소절에 실리는 핀이다. `el` 이 있는 핀과 그림 문서의 영역 핀이 여기에 든다.

- 소절 제목 끝에 `— 그림(요소 지도)` 가 붙는다. 그림은 그림 저장소에서 다시 렌더하고 재빌드하지 않는다.
- 줄 핀의 위치 칸은 원고 핀처럼 그림 스크립트의 `파일 L<lo>-L<hi>` 이고, 범위 칸은 핀의 `kind`(`el:MonthCell`, `figure`)다. 영역 핀의 위치 칸은 `쪽 N, 영역 …` 이고 범위 칸은 `영역` 이다.
- `el` 에 `label` 이 있으면 메모 앞에 요소 이름 `«label»` 이 늘 붙는다. 한 줄·600자 조건은 없다. 이 이름이 원고 핀의 `«…»` 인용 자리를 차지한다. `label` 이 없으면 원고 핀·영역 핀의 인용 규칙이 그대로다.
- 요소에 공통 부품(`el.impl`)이 있으면 메모 뒤에 ` ⏎ 공통 부품: <파일>:<lo>-<hi>` 가 붙는다. 아래를 모두 만족할 때만 찍는다.
  - 그 핀의 문서가 지금 설정에 있다.
  - 저장된 `impl.file` 이 정규 상대 경로이고(`/` 로 시작하지 않고 빈 조각·`.`·`..`·역슬래시·NUL 이 없다), 점으로 시작하는 조각이 없고, 1024자 이하다.
  - `impl` 의 줄이 `1 ≤ lo ≤ hi ≤ 1000000` 이다.
  - 문서 폴더(`--manuscript` 기준)에 `impl.file` 을 이어 붙인 경로도 정규 상대 경로이고 점으로 시작하는 조각이 없다.

  파일은 위치 칸처럼 `--manuscript` 기준 경로다. 경로는 글자로만 이어 붙이고 파일을 열지 않는다. 손으로 고친 `pins.jsonl` 이 `..`·절대 경로·점 폴더를 작업 목록에 올리지 못하게 하려는 것이다.
- 요소를 잃은 핀(`el_sync` 가 `lost`)은 번호 칸에 `요소 잃음` 이 붙는다. 기준은 그 문서의 지금 화면 빌드의 지도다. 디스크의 `<state_dir>/pins.md` 는 핀을 쓸 때, 서버를 띄울 때, 그림 가져오기가 새 빌드를 화면에 올릴 때 다시 써서 이 기준을 따라간다. `GET /pins.md` 는 요청마다 렌더한다.
- 그림 핀이 열려 있으면 안내 문단 끝에 그림 핀 안내가 붙는다. 지금 `el` 이 있는 열린 핀이나 그림 문서의 열린 영역 핀이 있을 때다. 안내는 다음을 알린다. `«요소 이름»` 이 앞에 붙은 핀의 위치 칸은 그 요소를 그린 코드 줄이니 그 줄을 고칠 것. `공통 부품: 파일:줄` 은 여러 그림이 함께 쓰는 정의라서, 요청이 공통 모양에 관한 것이면 한 그림만 덮어쓰지 말고 사람에게 물을 것. 닫기 전에 그림 저장소에서 그림을 다시 렌더할 것(그림 문서에는 `/api/rebuild` 가 없다). `요소 잃음` 은 추측해 닫지 말고 보고할 것. 위치 칸이 쪽·영역뿐인 그림 핀은 코드 줄이 없으니, 고칠 곳은 LaTeX 문서가 아니라 그림 저장소에서 쪽·영역·요소 이름·메모로 그 요소를 그린 곳(스크립트나 디자인 파일)을 찾을 것. 못 찾으면 닫지 말고 사람에게 묻거나 보고한다. 요소가 디자인 도구에서 왔으면 고치지 말고 보고할 것. 이 안내 문장은 계약이다. 범례는 이 안내를 대신하지 않는다(§번호 칸의 표시).

### Markdown 핀의 행

Markdown 핀은 Markdown 문서(§Markdown 문서의 핀)의 소절에 실리는 줄 핀이다.

- 소절 제목 끝에 `— Markdown(쪽 없음)` 이 붙는다. 빌드가 없으므로 소절에 `기준:` 줄이 없다.
- 쪽 칸은 `—` 다. `page` 가 없는 줄 핀은 문서와 상관없이 모두 이렇게 쓴다.
- 위치 칸은 원고 핀처럼 `notes/plan.md L3-L4` 이고, 그 줄을 `.md` 파일에서 바로 고친다.
- 범위 칸은 블록이면 핀의 `kind`(`md:table`, 머리 정보는 `md:front`, 따로 선 수식은 `md:math`), 절이면 `md:section` 이다(§열).

### 텍스트 핀의 행

텍스트 핀은 텍스트 문서(§텍스트 문서의 핀)의 소절에 실리는 줄 핀이다.

- 소절 제목 끝에 `— 텍스트(쪽 없음)` 이 붙는다. 빌드가 없으므로 소절에 `기준:` 줄이 없다.
- 쪽 칸은 `—` 다.
- 위치 칸은 원고 핀처럼 `figs/plot.py L3-L6` 이고, 그 줄을 그 파일에서 바로 고친다. 줄 번호는 편집기와 git이 세는 번호다. 파일에 외톨이 CR이 있을 때만 그 뒤의 번호가 LF만 세는 쪽과 다르다(`GET /api/source` 의 `line_ends`).
- 범위 칸은 들여쓰기 블록이면 `indent`, 문단이면 `paragraph`, 고른 줄이면 `lines` 다(§열).

### 판정 핀의 행

열린 핀(검토 대기와 닫힌 핀은 빼고)에 판정 핀(§판정 핀 (`verdict`))이 하나라도 있으면 번호 칸 표시(§번호 칸의 표시) 말고도 아래가 더해진다. 그런 핀이 없으면 `pins.md` 는 바이트까지 그대로다. 출처: [ADR-0021 D7](../adr/0021-verdict-pins.md#결정).

- **번호 칸.** 번호 바로 뒤에 `판정 <key>`, 쪽 전체 대상이면 `판정 <key>(쪽 전체)` 가 온다. `(쪽 전체)` 는 핀의 문서가 지금 설정에 있을 때만 붙는다. 여러 문서 모양이면 모든 문서 소절에서 같다.
- **메모 칸.** 판정 핀의 메모가 비어 있으면(공백만 있어도) 메모 칸이 `(판정만)` 이다. 손으로 고친 레코드에 판정과 제안 수정이 함께 있어도 `(판정만)` 이다.
- **안내 문단.** 안내 문단 끝(그림 핀·제안 수정 구절이 있으면 그 뒤)에 이 계약 구절이 ` · ` 로 이어 붙는다. `<base>` 는 안내 줄과 같은 규칙이다(§원격 에이전트 진입점 (`GET /pins.md`)).

  ```text
  판정 핀(번호 칸 '판정 X', 그리고 그 저장소가 첫 낱말 규칙을 쓰면 메모 첫 낱말이 판정 낱말인 옛 핀)은 그 문서 저장소의 규칙대로 처리한다 · 두 꼴이 함께 있으면 '판정 X'가 앞선다 · 한 대상의 판정은 그 대상으로 풀리는 판정 핀(닫힌 것도, GET <base>/api/pins?all=1) 가운데 번호가 가장 큰 핀이다 · 그보다 작은 열린 판정 핀은 실행하지 않고 '#N 판정이 앞섭니다' 답글을 남기고 닫는다 · 사람 담당·남이 처리 중인 판정 핀은 순서에는 넣되 잡거나 닫지 않고, 그 대상은 기다린다 · 같은 대상의 나머지 열린 판정 핀을 잡고 시작하고, 내보내기 직전에 다시 확인한다 · 닫을 때 답 첫 줄에 '대상: <대상 ID>' 를 적는다 · 대상을 풀 수 없는 더 큰 번호의 판정 핀이 있으면 그 대상은 실행하지 않고 답글로 묻는다
  ```

- **범례.** 표시 범례 줄 맨 끝에 이 항목이 ` · ` 로 이어 붙는다.

  ```text
  '판정 X' = 작성자가 버튼으로 고른 판정이다(메모 첫 낱말보다 앞선다) · '(쪽 전체)' = 그 쪽의 그림(그림 문서) 또는 그 쪽(보기 전용 PDF)에 대한 판정
  ```

- **대체된 판정.** 열린 판정 핀 가운데 대체된 것(`superseded_by`)이 있으면 그 핀의 번호 칸에 `#N로 대체됨` 이 판정 표시 바로 뒤에 붙고(`판정 보류(쪽 전체) · #43으로 대체됨`), 안내 문단과 범례 맨 끝에 아래 구절이 더 붙는다. 대체된 열린 판정 핀이 없으면 이 구절은 없고 `pins.md` 는 위까지의 바이트 그대로다. 출처: [ADR-0023 D4](../adr/0023-superseded-verdict-field.md#결정).

  ```text
  안내 문단: '판정 X' 다음에 '#N로 대체됨'이 붙은 판정 핀은 같은 대상에 JSON `verdict` 가 있는 더 새 판정 핀 #N 이 있다고 서버가 알린 핀이다 — 이 핀은 실행하지 않는다. 대상 풀기와 사람 담당·남이 처리 중인 핀 확인은 그대로 하고, 닫기 직전에 이 핀을 다시 읽어 표시가 그대로면 '#N 판정이 앞섭니다' 답글로 닫는다 · 서버는 메모 첫 낱말로 쓴 옛 판정 핀을 읽지 않으므로 #N 이 지금 판정이라는 뜻은 아니다: 어느 핀을 실행할지는 옛 판정 핀과 저장소의 규칙으로 같은 대상인 핀까지 세는 위 규칙이 가리고, 이 표시가 없다고 지금 판정인 것도 아니다
  범례: '#N로 대체됨' = 같은 대상에 JSON verdict 가 있는 더 새 판정 핀 #N 이 있다(이 핀은 실행하지 않는다)
  ```

- **검토 대기 표.** 판정 표시를 싣지 않는다. 제안 수정처럼, 에이전트가 처리하지 않는 핀이고 판정은 API가 핀마다 답한다.

안내 구절과 범례는 계약이라 번역하지 않는다. 구절이 판정 핀이 열려 있을 때만 붙는 것은 판정을 쓰지 않는 인스턴스의 `pins.md` 를 늘리지 않으려는 것이다.

### 번역 짝의 줄과 절

번역 짝(§번역 짝 문서)을 하나도 선언하지 않은 인스턴스의 `pins.md` 는 바이트까지 그대로다. 짝이 있으면 아래가 더해진다. 짝은 문서 둘을 잇는 것이라 이 줄들은 늘 여러 문서 모양(§여러 문서)에 실린다. 아래 한국어 문자열은 계약이다.

**머리 줄.** `문서:` 줄 다음에 짝마다 선언한 차례로 한 줄이 온다. 이름은 `--doc` 의 이름, 괄호 안은 키다.

```text
번역 짝: 본문(한글)(`ms`) → 본문(영어)(`en`) · 연결 켜짐
번역 짝: 본문(한글)(`ms`) → 본문(영어)(`en`) · 연결 꺼짐 — 핀이 찍힌 문서만 고친다
번역 짝: 본문(한글)(`ms`) → 본문(영어)(`en`) · 연결 꺼짐(연결 상태 파일을 읽지 못함) — 핀이 찍힌 문서만 고친다
```

셋째 줄은 `pairs.json` 의 모양이 다르거나 열 수 없어 꺼짐으로 읽은 짝이다(§연결 상태 파일 (`limn-pairs/1`)). 연결이 꺼진 짝은 이 한 줄뿐이고 아래의 어느 것도 더해지지 않는다. 줄이 아예 없으면 다른 규칙을 읽은 에이전트가 스스로 다른 언어판을 맞추려 들 수 있어서 꺼진 짝도 한 줄을 남긴다.

켜진 짝의 줄 끝에는 ` · 짝 자리: 다시 계산 중` 이 붙을 수 있다. `pins.md` 를 그리는 쪽은 실행이 기억한 맞춤만 쓰고(§GET의 영속 무효과), 그 기억이 지금 파일에 대한 것이 아니거나 원고를 읽지 못한 결과이면 이 말을 적고 그 짝의 짝 자리를 싣지 않는다. 낡은 맞춤으로 그린 짝 자리를 내지 않기 위해서다. 다음 유지 실행이 고친다([build-sync.md](build-sync.md) §요청과 독립된 핀 유지). 한도를 넘어 맞추지 못한 짝은 이 말 없이 짝 자리만 싣지 않는다.

켜진 짝의 줄 끝에는 원문이 앞선 문단 목록(§원문이 앞선 문단 목록)의 사정도 붙을 수 있다. 짝 자리의 말이 있으면 그 뒤다.

```text
 · 원문이 앞선 문단: 다시 계산 중
 · 원문이 앞선 문단: 확인 불가(git 이력을 읽지 못함)
```

앞의 것은 목록이 `pending` 이고, 뒤의 것은 `unavailable` 이다. 까닭(`lag_error`)은 `GET /api/pair` 가 싣는다. 한도를 넘어 맞추지 못한 짝(`pair_too_large`)도 뒤의 말이다. git 이력을 읽기 전에 멈춘 것이지만, 에이전트에게는 목록이 없다는 같은 뜻이라 말을 늘리지 않는다. 목록이 `ready` 이면 아무것도 붙지 않는다.

**안내 문단.** 켜진 짝이 하나라도 있으면 안내 문단 끝에 이 구절이 ` · ` 로 이어 붙는다. 판정 핀 구절이 있으면 그 뒤다.

```text
연결이 켜진 번역 짝 문서의 핀은 아래 '## 번역 짝' 의 짝 자리를 함께 읽는다 · 뜻이 바뀌는 수정(내용을 더하거나 뺌, 주장·수치·용어를 바꿈)은 두 문서에 함께 반영하고 한 커밋에 담는다 · 표현만 다듬는 수정은 핀이 찍힌 문서만 고친다 · 어느 쪽인지 가리기 어려우면 두 문서를 맞춘다 · 짝 자리는 짝이 시작하는 자리다, 앞뒤 문단까지 읽어 범위를 확인한다 · 짝 문서를 고치기 직전에 이 파일의 '번역 짝:' 줄을 다시 읽는다 · 닫을 때 `changes` 에는 실제로 고친 파일의 줄 범위를 모두 적는다(두 문서를 고쳤으면 두 파일 모두) · 질문 핀·제안 수정·담당이 사람인 핀·검토 대기의 규칙이 이 안내보다 먼저다
```

**번호 칸 표시와 범례.** 짝 자리가 있는 열린 핀에 `번역 짝` 이 붙고 범례에 그 항목이 더해진다(§번호 칸의 표시).

**`## 번역 짝` 절.** 짝 자리가 있는 열린 핀마다 번호 순으로 한 줄이다. 그런 핀이 없으면 절이 없다.

```text
## 번역 짝

- #7 · `en` · paper_en.tex L47-L47 · 문단
- #9 · `ms` · paper_kr.tex L108-L116 · 구간 — 짝 문단을 가리지 못했다, 이 범위에서 찾는다
- #12 · `en` · paper_en.tex L61 뒤 · 구간 — 이 언어판에는 짝이 없다
```

- 줄의 모양은 `- #<번호> · `<짝 문서 키>` · <자리> · <낱말>` 이다. 자리는 핀의 `pair` 와 같은 값이다(§핀의 `pair`).
- 범위가 여럿이면 `<파일> L<lo>-L<hi>` 를 `, ` 로 잇고, 보인 것보다 더 있었으면(`more`) 끝에 `, …` 이 붙는다.
- 짝 쪽이 빈 자리는 그 자리 앞 블록의 끝 줄 `<파일> L<줄> 뒤` 이고, 문서의 맨 앞이라 앞 블록이 없으면 뒤 블록의 첫 줄 `<파일> L<줄> 앞` 이다. 짝 문서에 블록이 하나도 없으면 자리 칸과 그 앞의 ` · ` 가 없다(``- #12 · `en` · 구간 — 이 언어판에는 짝이 없다``).
- 낱말은 `level` 이 `block` 이면 `문단`, `group` 이면 `구간`, `section` 이면 `절` 이다. `문단` 이 아니면 범위가 있을 때 ` — 짝 문단을 가리지 못했다, 이 범위에서 찾는다`, 빈 자리일 때 ` — 이 언어판에는 짝이 없다` 가 붙는다.

**`## 원문이 앞선 문단` 절.** 켜진 짝의 목록이 `ready` 이고 행이 하나라도 있으면, 짝마다 선언한 차례로 절 하나다.

```text
## 원문이 앞선 문단 4곳 — `ms` → `en`

확인할 후보다, 이 목록에 없다고 두 문서의 뜻이 같다는 보증은 아니다 · 사용자가 시킬 때만 처리한다 · 행마다 원문 범위를 읽고 번역문 범위를 같은 뜻으로 맞춘다 · 원문은 고치지 않는다 · 뜻이 이미 같으면 고치지 않고 그 행을 보고한다 · 번역문의 그 범위를 고치면 목록에서 빠진다 · '가리지 못함' 은 두 쪽 모두 커밋 전이라 앞뒤를 알 수 없다는 뜻이다

- paper_kr.tex L48-L48 → paper_en.tex L47-L47 · 원문 바뀜 · 번역문 a1b2c3d(2026-12-11) 뒤
- paper_kr.tex L88-L94 → paper_en.tex L61 뒤 · 번역 없음 · 번역문 a1b2c3d(2026-12-11) 뒤 · 구간
- paper_kr.tex L130 뒤 → paper_en.tex L120-L124 · 원문에서 지워짐 · 번역문 a1b2c3d(2026-12-11) 뒤 · 구간
- paper_kr.tex L140-L140 → paper_en.tex L133-L133 · 가리지 못함
```

- 머리는 ``## 원문이 앞선 문단 <행 수>곳 — `<원문 키>` → `<번역문 키>` `` 이고, 행 수는 그 짝 목록의 모든 행이다. 그 아래 안내 문단은 계약이다.
- 행의 모양은 `- <원문 쪽 자리> → <번역문 쪽 자리> · <까닭>` 이고, 번역문 쪽 기준이 커밋이면 ` · 번역문 <짧은 이름>(<날짜>) 뒤` 가, 묶음이 `group` 이면 ` · 구간`, `section` 이면 ` · 절` 이 차례로 붙는다. 날짜는 그 커밋의 커밋 시각을 그 커밋의 오프셋으로 적은 날이다.
- 자리는 `## 번역 짝` 절의 자리와 같은 규칙이다. 범위는 `, ` 로 잇고 더 있었으면 `, …` 이 붙는다. 빈 쪽은 `<파일> L<줄> 뒤`·`<파일> L<줄> 앞` 이고, 블록이 하나도 없는 문서의 쪽은 `—` 다.
- 까닭은 `changed` 면 `원문 바뀜`, `untranslated` 면 `번역 없음`, `source_removed` 면 `원문에서 지워짐`, `unsure` 면 `가리지 못함` 이다.
- 행은 원문의 읽는 차례이고 짝마다 50행(`MD_ROWS`)까지 싣는다. 넘으면 마지막에 `외 <N>곳 — GET <base>/api/pair?doc=<원문 키>` 한 줄이다. `<base>` 는 안내 줄과 같은 규칙이다.
- 그리는 쪽은 실행이 기억한 목록만 쓰고, 그 목록이 지금 맞춤과 `HEAD` 에 대한 것이 아니면 절을 싣지 않고 머리 줄에 `다시 계산 중` 을 적는다. 낡은 목록으로 그린 절을 내지 않는다.

**절의 순서.** 열린 표들, `## 번역 짝`, `## 제안 문안`, `## 원문이 앞선 문단 …`(짝을 선언한 차례로), 맨 아래 `## 검토 대기` 다. 조건을 채우지 않는 절은 없다.

### 제안 문안

열린 핀(검토 대기와 닫힌 핀은 빼고)에 제안 수정이 하나라도 있으면 번호 칸 표시와 범례 항목(§번호 칸의 표시) 말고도 아래 셋이 더해진다. 그런 핀이 없으면 `pins.md` 는 바이트까지 그대로다. 출처: [ADR-0020 D3](../adr/0020-suggested-edit-pins.md#결정).

- **메모 칸.** 제안 수정이 있고 메모가 비어 있으면(공백만 있어도) 메모 칸이 `(제안 문안만)` 이다.
- **안내 문단.** 안내 문단 끝에 이 계약 구절이 ` · ` 로 이어 붙는다. 안내 문단 뒤의 claim·인증·답글 안내 줄은 그대로다.

  ```text
  제안 수정 핀은 메모를 다시 쓰지 말고 `suggest.text` 를 위치 칸의 줄 범위에 넣는다 · 넣기 전에 앞뒤 글과 대조해, 뜻이 그대로인 명백한 오타·문장 오류만 최소로 고치고 고친 곳을 닫기 답글에 적는다 · 모순처럼 고칠 길이 여럿이거나 뜻을 바꿔야 하면 넣지 말고 답글로 묻는다 · `원문 바뀜`·`확인 불가` 면 넣지 말고 답글로 알린다
  ```

- **`## 제안 문안` 절.** 열린 표들 뒤(`## 번역 짝` 절이 있으면 그 뒤), `## 검토 대기` 소절 앞에 온다. 그런 핀마다 번호 순으로 블록 하나를 싣는다.

````text
## 제안 문안

정확한 바이트의 정본은 GET <base>/api/pins/N 의 suggest.text 다. 아래 블록은 같은 글이다.

### #7 · main.tex L120-L123 · 바꿀 준비됨
```
고친 줄들
두 번째 줄
```
````

- 소제목은 `### #<번호> · <위치> · <상태>` 다. 위치는 위치 칸과 같은 경로 규칙으로 쓴 `<경로> L<lo>-L<hi>` 이고, 여러 문서 모양이면 검토 대기 표처럼 앞에 `` `<문서 키>` · `` 가 붙는다.
- 상태 말은 `ready` 면 `바꿀 준비됨`, `changed` 면 `원문 바뀜 — 넣지 않는다`, `unknown` 이면 `확인 불가 — 넣지 않는다` 다.
- 글은 백틱 울타리 블록에 줄마다 그대로 싣는다. 울타리는 글 안의 가장 긴 백틱 연속보다 하나 길고 적어도 세 개다. 그래서 글 안의 어느 줄도 블록을 일찍 닫지 못하고, 이스케이프 없이 같은 글이 담긴다.
- 글이 원문(`base`)보다 숨은 문자를 더 가지면 소제목 아래, 울타리 앞에 한 줄을 더한다. `숨은 문자: 원문에 없는 U+202E 1개, U+200B 2개 — 보이지 않거나 글 순서를 바꾸는 문자다. 넣기 전에 그 문자가 필요한지 답글로 묻는다`. 숨은 문자는 보이지 않거나 글 순서를 바꾸는 문자로, 코드 포인트로 정한 한 목록이다(Unicode의 `Default_Ignorable_Code_Point`, 탭과 LF를 뺀 C0·C1 제어 문자, U+2028·U+2029, 행간 주석 문자 U+FFF9–U+FFFB, `pins/suggestion.py` 의 `HIDDEN_RANGES`). 이름은 `U+` 와 네 자리 이상의 16진수이고, 원문보다 많아진 개수만 처음 나온 순서로 센다. 뷰어와 달리 예외가 없다. 이모지의 ZWJ를 넣는 제안도 이 줄이 붙는다. 에이전트는 이 줄이 붙은 제안을 넣기 전에 그 문자가 필요한지 답글로 묻는다. 사람의 화면이 경고했어도, 다른 사람이 쓴 제안이나 태그 문자에 실린 지시를 에이전트가 모르고 넣지 않게 하려는 것이다. 그런 제안이 없으면 `pins.md` 는 바이트까지 그대로이고, JSON(`suggest`)은 바뀌지 않는다. 출처: [ADR-0029 D7](../adr/0029-text-documents.md#결정).
- `text` 가 비었으면 블록 대신 `(이 줄 범위를 지운다)` 한 줄이다.
- `<base>` 는 안내 줄과 같은 규칙이다. 디스크의 파일은 루프백, `GET /pins.md` 는 요청 `Host` 에 맞춘 base다(§원격 에이전트 진입점 (`GET /pins.md`)).
- 블록은 정본이 아니다. 정확한 바이트는 `GET /api/pins/{id}` 의 `suggest.text` 로 읽는다.

### 이스케이프

이스케이프 규칙은 모든 칸에 같고, 한 함수(`md_cell`)로 처리한다.

- `|` 는 `\|` 가 된다.
- 줄바꿈은 메모 칸에서 `⏎`, 나머지 칸(번호, 쪽, 위치, 범위, 인용)에서 공백이 된다. LF·CRLF뿐 아니라 폼 피드·U+2028처럼 `str.splitlines()`가 줄 끝으로 보는 문자도 같다. 그렇게 줄을 나누는 도구에도 한 핀은 한 행이다.

칸마다 따로 처리하면 한 칸의 분기가 빠져 kind `env:x|y` 같은 값이 열을 늘리기 때문이다.

## GET의 영속 무효과

모든 GET과 향후 HEAD는 상태 디렉터리와 원고 트리의 파일·폴더를 생성·변경·삭제하지 않고, 나중에 쓰는 작업도 예약하지 않는다. HTTP 경계의 읽기 범위는 기능 협력자까지 이어진다. 핀 조회에는 `PinReader`만 발급하며 `PinStore` 발급·원자적 저장·상태 잠금 파일·빌드/유지 예약 경계는 이 범위에서 거절한다. 쿼리 플래그나 Fetch Metadata로 쓰기 예외를 만들지 않는다. 외부 출처·헤더 없는 curl·에이전트도 기존 신원·입장 검사 뒤 순수 조회를 받는다. HEAD는 현재 `501`이다. 출처: [ADR-0027](../adr/0027-get-write-guard.md).

핀 GET은 저장된 위치·rev로만 답하고 기존 계산 필드·순서는 유지한다. HTTP `/pins.md`도 저장 레코드에서 렌더한다. 미저장 위치 둘에 같은 rev가 붙어 오래된 편집이 허용되는 일을 막는다. 변경 트랜잭션은 재동기화한 뒤 `base_rev`를 대조하며 오래된 편집에는 409를 주고 재동기화는 저장한다. 시작·60초 유지 주기 외에 요청 독립적인 2초 stat 검사로 원고 변경을 찾는다. GET 위치와 HTTP·디스크 `pins.md` 모두 원고 수정 뒤 검사 간격 + 실행 시간만큼 늦을 수 있고 긴 실행·실패에는 더 늦는다. 뷰어는 이미 light meta의 `pins_rev` 변경 때만 핀을 다시 읽는다. 출처: [ADR-0028](../adr/0028-saved-pin-positions.md) 결정 1–4. 비교 GET은 기존 루트만 읽으며 루트가 없으면 상태는 `idle`, PDF는 기존 `404 revision_not_ready`다. 루트 생성·정리·컴파일은 권한을 받은 POST가 맡는다.

수명·크기 한도가 있는 메모리 캐시와 한도 있는 Git 읽기 프로세스는 예외다. 문서 요약을 답하는 GET이 문서마다 적는 "물은 시각" 숫자 하나도 이 예외에 든다. 원고 감시는 그 숫자를 보고 그 문서의 원고 수정 시각을 재 두는데, 감시는 기동이 시작한 스레드이고 읽기만 한다. GET은 스레드를 시작하지 않는다([build-sync.md](build-sync.md) §원고 변화 감지, [ADR-0053](../adr/0053-manuscript-watch.md) D6). 문서 요약이 실행 동안 기억하는 화면 빌드의 쪽 이름과 픽셀 크기도 이 예외에 든다. 쪽 수의 합에 한도가 있고 실행이 끝나면 사라지며, 발행된 쪽 폴더는 다시 쓰이지 않으므로 응답은 기억이 없을 때와 같다([build-sync.md](build-sync.md) §쪽 교체, [ADR-0052](../adr/0052-page-folder-memory-and-display-path.md) D1·D5). 핀 조회가 실행 동안 기억하는 저장된 줄의 파싱 결과도 이 예외에 든다. 파일 종류마다 줄 글자 수의 합에 한도가 있고, 실행이 끝나면 사라지며, 응답은 기억이 없을 때와 같다([architecture.md](architecture.md) §HTTP 읽기 능력과 유지 실행). 번역 짝의 맞춤 결과도 이 예외에 든다. 짝마다 하나만 실행 동안 메모리에 두고 디스크에 쓰지 않는다. `GET /api/pair`·`/api/pair-place`·`/api/pins` 는 기억한 맞춤이 지금 파일에 대한 것이 아니면 그 자리에서 맞춰 기억을 채우고, 맞춤의 양에는 한도가 있다([domain.md](domain.md) §번역 짝). 문서 항목의 `pair` 와 `pins.md` 는 기억만 읽고 맞추지 않는다. `pairs.json` 은 읽기만 하고, 마지막으로 읽은 결과를 stat 이 같은 동안 다시 쓴다. 이 기능의 GET은 git을 부르지 않는다. 원문이 앞선 문단 목록은 유지 실행만 계산해 짝마다 하나를 메모리에 두고(§원문이 앞선 문단 목록), GET은 그 목록이 지금 맞춤과 `HEAD` 에 대한 것인지 stat으로만 확인해 읽는다. HTTP GET 계산은 본문을 끝까지 읽고 Host/Origin·신원·입장·읽기 권한 검사를 통과한 뒤에만 슬롯을 잡는다. 계산은 프로세스당 최대 4개가 실행되고 나머지는 기다린다. 슬롯은 계산이 끝나면 응답을 보내기 전에 돌려주므로, 응답을 늦게 받는 클라이언트는 슬롯을 차지하지 않는다. 메모리에 든 GET 응답(만드는 중이거나 보내는 중인 본문)은 프로세스당 최대 32개다. 32개가 모두 쓰이면 다음 GET은 거절되지 않고 하나가 다 나가기를 기다린다. 뷰어의 자기 파일(`/`, `/viewer.js`, `/sw.js`, `/md-parse.mjs`, 아이콘, `/vendor/…`)과 `/api/version` 은 실행이 메모리에 가진 것이나 번들 라이브러리 폴더(꾸러미의 것, PDF.js는 `--pdfjs-dir` 일 수 있다)의 파일로 답하므로 슬롯을 잡지 않고, 계산이 슬롯을 모두 쓰는 동안에도 바로 답한다. 본문 읽기를 마치지 못했거나 입장이 거절된 요청은 계산 슬롯을 차지하지 않는다. 연결 입장 상한과 별개이며 읽기 DoS 전체를 막는 보장은 아니다. 로그는 영속 무효과의 범위 밖이지만 요청 경로는 URL 파싱 전 4,096자로 제한한다(`414 bad_file`). 핀 경로 번호는 정수 변환 전에 ASCII 숫자 1–20자리로 제한한다. 같은 원인의 500 traceback·손상 핀 경고는 프로세스 수명 동안 한 번, 합계 최대 64개 원인·각 8 KiB로 제한하며 메모리에는 고정 크기 해시만 남긴다.
