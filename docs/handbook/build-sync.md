# 빌드·자동 동기화·위치 추정

Limn은 원고를 PDF로 빌드해 쪽 이미지로 보여 주고, 그 위에 핀을 찍는다. 원고와 핀은 사람과 에이전트가 동시에 바꾼다. 그래서 세 가지를 맞춰야 한다. 화면의 PDF가 언제 새로 빌드되는지, 다른 사람이 바꾼 핀과 원고가 화면에 어떻게 들어오는지, 옛 PDF 위에서 찍은 핀 좌표를 믿어도 되는지다. 이 문서는 그 세 가지를 다룬다.

재빌드 흐름, 빌드 상태, 폴링 주기, 점선 마크(`est`) 판정을 바꿀 때 이 문서를 읽고 같은 diff에서 고친다. 엔드포인트 목록과 응답 필드 전체는 [api.md](api.md) 에 있다. 뷰어 조작 요약은 [viewer.md](viewer.md) §조작 한눈에가 맡는다.

빌드의 순수 결과 타입·상태 이름은 [`builds/values.py`](../../src/limn/builds/values.py), 빌드가 문서에서 받는 것(`BuildDoc`)과 화면 빌드의 쪽 폴더·표식·빌드 상태는 [`builds/document_store.py`](../../src/limn/builds/document_store.py)가 소유한다. 빌드 이력은 [`build_history_store.py`](../../src/limn/builds/build_history_store.py)가 읽고 쓰며, 그 바이트와 쪽 폴더 이름의 해석은 [`build_history_parse.py`](../../src/limn/builds/build_history_parse.py)에 있다. 원고 파일 목록은 [`source_list_queries.py`](../../src/limn/builds/source_list_queries.py), 빌드가 읽은 파일은 [`build_inputs_queries.py`](../../src/limn/builds/build_inputs_queries.py), 지문은 [`source_scan_queries.py`](../../src/limn/builds/source_scan_queries.py), 원고 수정 시각과 그 캐시는 [`source_mtime_store.py`](../../src/limn/builds/source_mtime_store.py), PDF가 원고보다 오래됐는지의 판정은 [`freshness_queries.py`](../../src/limn/builds/freshness_queries.py), 쪽 이미지의 크기와 쪽 기억은 [`page_folder_store.py`](../../src/limn/builds/page_folder_store.py)가 맡는다. 요청 경로와 HTTP 응답은 [`builds/routes.py`](../../src/limn/builds/routes.py)·[`http.py`](../../src/limn/builds/http.py)가, 실행 연결은 [`service.py`](../../src/limn/builds/service.py)가 맡는다. 같은 기능의 [`completion.py`](../../src/limn/builds/completion.py)는 주어진 결과·시각·원본 기준에서 이력과 화면 상태를 계산한다. [`run.py`](../../src/limn/builds/run.py)는 문서별 잠금·추적·이력을 맡는다. LaTeX 빌드 한 번의 순서는 [`latex_build.py`](../../src/limn/builds/latex_build.py)에 있고, 그 단계인 원고 복사는 [`manuscript_copy_service.py`](../../src/limn/builds/manuscript_copy_service.py), latexmk의 스위치·환경·latexmkrc는 [`latexmk_service.py`](../../src/limn/builds/latexmk_service.py), 로그의 오류는 [`latex_errors_queries.py`](../../src/limn/builds/latex_errors_queries.py), 실행이 읽은 파일은 [`run_reads.py`](../../src/limn/builds/run_reads.py), 레시피의 콜드 다이제스트는 [`cold_recipe.py`](../../src/limn/builds/cold_recipe.py)가 맡는다. 줄 지도를 쓰는 컴파일러의 빌드(Typst 포함)는 [`mapped_build.py`](../../src/limn/builds/mapped_build.py), 보기 전용 PDF의 렌더는 [`pdf_document_service.py`](../../src/limn/builds/pdf_document_service.py)에 있다. 쪽 그리기는 [`page_drawing_service.py`](../../src/limn/builds/page_drawing_service.py), 쪽 폴더를 만들어 화면에 올리는 일은 [`page_publication_service.py`](../../src/limn/builds/page_publication_service.py), 화면의 쪽이 아직 원고와 맞는지의 판정은 [`page_validity.py`](../../src/limn/builds/page_validity.py)가 모든 빌드에 대해 맡는다. 파일의 다이제스트·stat 서명은 [`file_identity_queries.py`](../../src/limn/builds/file_identity_queries.py)에서 읽는다. 잠금·상태·mtime 캐시는 `Doc`이 갖고, 실행 설정은 서비스가 호출 시점에 받는다. 그림 문서의 가져오기와 빌드 명령 실행은 같은 기능의 [`figure.py`](../../src/limn/builds/figure.py)가, 빌드마다 보관한 지도 사본 읽기와 지도 경로 검사는 [`published_maps.py`](../../src/limn/builds/published_maps.py)가 맡는다(§그림 문서).

`--git-pull`의 판단은 순수 [`sync/rules.py`](../../src/limn/sync/rules.py)가, git 호출과 원격 감시는 [`run.py`](../../src/limn/sync/run.py)가 맡는다. 규칙은 pull 결과와 다시 빌드할 문서를 정하고, 실행은 원고 경로·문서·Git 실행기·시계를 인자로 받는다.

[`sync/service.py`](../../src/limn/sync/service.py)는 실행별 pull·감시 상태를 받아 빌드와 meta에 연결한다. [`server.py`](../../src/limn/server.py)는 동기화와 PDF 감시를 런타임 스레드로 시작하고 `RT.stop()`으로 끝낸다. `--git-pull`과 보기 전용 렌더는 빌드 단계로 넘긴다.

폴링 응답(`GET /api/meta`·`/api/docs`·`/api/outline-labels`)은 [`documents/`](../../src/limn/documents/http.py)가 소유한다. 순수 읽기는 문서·설정·동기화 상태를 인자로 받는다. 라이트 meta는 핀 동기화 쓰기를 건너뛰고, 전체 meta의 핀 개수만 `snapshot_pins()`를 거친다.

> **한눈에**
>
> 재빌드는 동기(`POST /api/rebuild`)와 비동기(`?async=1` + `GET /api/build`) 두 경로가 같은 빌드 함수를 쓴다. `--git-pull` 을 켜면 빌드 전에 원격 main을 fast-forward로 당긴다. 에이전트용 응답은 로그를 줄여 보낸다. 뷰어는 쓰기가 없는 라이트 meta를 5초마다 폴링해 변화가 있을 때만 핀을 다시 읽는다. 핀 마크를 실선으로 그릴지 점선으로 그릴지는 서버가 빌드 지문으로 판정한다. 보기 전용 PDF는 빌드 대신 파일 변화를 감시하고, 그림 문서는 지도와 PDF가 서로 맞을 때만 가져온다. 인스턴스 소유자가 빌드 명령을 정한 그림 문서는 기동·재빌드 요청과, `--git-pull` 에서 명령이 밀렸을 때(마지막으로 돈 커밋이나 명령의 경로가 지금과 다르거나 실행이 끊겼을 때) 그 명령을 먼저 돌린다.

`src_mtime` 의 2초 캐시와 그 잠금은 각 `Doc` 이 함께 소유한다. 한 문서의 캐시를 읽거나 채우는 동안 다른 문서의 캐시를 막지 않는다. 추적 빌드에서 원고 mtime을 재는 단계가 실패하면 컴파일 단계의 예상 밖 실패와 같이 `BuildAborted("crashed")` 를 기록하고 빌드 상태를 `fail` 로 끝낸다.

새 쪽을 만든 뒤 원고 mtime 기준값이나 빌드 결과를 기록하는 단계가 예상 밖으로 실패하면 원래 오류를 호출자에게 전달하고, 메모리 상태의 `running`·진행 단계·시작 시각은 실패 상태로 정리한다. 이미 공개된 쪽 디렉터리와 `pages.cur` 는 되돌리지 않아 실제로 공개된 빌드의 증거를 남긴다. 정상적인 결과의 기록 순서와 응답은 그대로다.

## Typst 빌드

같은 버전의 소스 배포본 루트에서 `cargo install --locked --path typst`로 `limn-typst`를 설치한다. 서버 계정의 PATH에 이 도구가 필요하다. Poppler가 없으면 Limn의 이미지에서 빌린다(§HWP·Word 문서). 시스템 글꼴을 쓰면 Fontconfig도 설치한다. 서비스의 PATH는 `LIMN_UNIT_PATH` 설정을 확인한다. 서버와 도구를 함께 갱신하며, 되돌릴 때는 먼저 Typst 등록을 빼고 이전 버전을 실행한다. 핀과 마지막 정상본은 지우지 않는다.

`--main main.typ`은 원고 루트의 파일이다. 자동 탐지는 기존 LaTeX 후보가 없을 때 루트의 보이는 `.typ` 일반 파일 하나를 고른다. `--doc 'paper=본문:paper::src/main.typ'`은 `paper/` 아래 자료를 사용한다. 기동·수동 빌드와 원고 감시는 같은 문서 잠금을 쓴다. 원고 감시는 후보 파일의 이름·크기·수정 시각·메타데이터 변경 시각과 inode를 비교한다. 달라졌으면 화면의 쪽을 만든 파일의 내용이 그대로인지 보고, 그대로면 빌드하지 않는다(`Doc.freshness` 의 `made_from`). 문서가 읽지 않는 `.json`·`.csv` 가 저장될 때마다 같은 쪽을 새로 올리지 않기 위해서다. 실패한 빌드 뒤에는 무엇을 읽었을지 모르므로 어떤 변화든 빌드한다. 실패한 입력을 언제 다시 빌드하는지는 §실패한 입력이 정한다. 빌드 중 바뀐 입력은 다음 순회가 잡는다.

`mapped_build.compile_typst`가 임시 사본에서 `limn-typst --protocol=1`을 실행한다. 사본은 문서의 상태 폴더 안 `.typst-` 폴더이고 빌드가 끝나면 지운다. 빌드 중에 서버가 강제로 끝나 남은 폴더는 다음 빌드가 먼저 지운다. `source_list_queries.TYPST_EXTS`의 로컬 소스·그림·자료만 복사한다. 숨긴 경로·링크·상태·빌드 출력 폴더는 제외한다. 이름이 UTF-8이 아니거나 역슬래시·줄바꿈이 든 파일도 뺀다. 도구가 받지 못하고 Typst 소스가 부를 수도 없는 이름이라, 그런 파일을 고쳐도 원고가 바뀐 것으로 보지 않는다(`iter_sources`). Word가 연 파일 옆에 두는 `~$…` 잠금 파일도 같다. 사본과 PDF는 각각 256 MiB, 지도는 32 MiB, 원문은 파일당 4 MiB·합계 16 MiB까지다. 외부 패키지는 자동으로 가져오지 않는다. 필요한 파일은 빌드 루트 안에 두고 상대 경로로 불러온다. `datetime.today()`는 빌드할 때의 서버 날짜다(원고가 시차를 적으면 그 시차의 날짜). 날짜가 바뀐 것만으로는 다시 빌드하지 않는다.

한 번 배치한 결과에서 PDF와 글자·그림의 원본 줄, 쪽, 정규화한 사각형을 얻는다. 원본 한 줄이 PDF의 여러 행에 걸치면 사각형도 행마다 나뉜다. 한 상자는 한 줄의 글만 담고, 다른 줄이 찍은 낱말이 사이에 있으면 나뉜다. 글자 상자의 높이는 1.17em이라 행간이 좁으면 위아래 행의 상자가 겹치지만, 낮은 쪽 높이의 35% 넘게 겹칠 때만 같은 행으로 묶는다. 분수, 합의 위아래 첨자, 행렬처럼 부분이 위아래로 떨어진 별행 수식은 원본 한 줄이어도 사각형이 여럿일 수 있다. PDF 해시·쪽 수와 입력 경로·줄·좌표가 맞아야 PDF, 쪽 이미지, `source.json`, `typst-inputs.json`, `typst.json`을 한 발행본으로 채택한다. 실패하면 이전 발행본과 핀을 유지한다. API는 지도를 직접 내보내지 않는다.

본문에 적은 글은 컴파일러가 그 줄을 안다. 식이 찍은 글(`#title`)과 문자열이 바로 글이 된 것(`strong(title)`, 표의 칸)은 도우미가 가린다([ADR-0108](../adr/0108-typst-lines-by-trial.md)). 그 글자를 담은 문자열과 글을 저마다 다른 글자로 바꾸고 문서를 다시 배치해, 바뀐 글자가 찍힌 것의 줄로 답한다. 비교하거나 찾아보는 데 쓰는 문자열은 따로 나중에 바꾸고, 바꾼 원고가 컴파일되지 않으면 후보를 나누어 다시 한다. 다시 배치하는 일은 2초나 첫 배치에 걸린 시간 가운데 긴 쪽이 지나면 새로 시작하지 않는다. CSV·JSON·YAML·TOML·BibTeX·텍스트 파일(1 MiB까지)의 값은 그 파일의 이름을 적은 줄로 답한다. 그림도 파일 이름을 적은 줄이다. 가리지 못한 글은 찍은 식의 줄이다.

`typst.json`의 `marks`는 `[파일, 줄, 쪽, x, y, 너비, 높이]`이고, 나란한 `origins`는 행마다 `[어떻게, 글자 수, 둘째 줄]`이다. *어떻게*는 `written`(그 줄에 적힌 글), `handed`(그 줄의 글을 다른 줄이 찍음), `called`(그 줄의 식이 찍음), `beside`(자리가 없어 같은 행의 옆 글을 따름) 가운데 하나다. *둘째 줄*은 `handed`면 찍은 줄, `called`면 값을 적은 줄이고 없으면 `null`이다. 문단 안의 이름은 문단이 주인이고, 함수의 인자와 반복문의 변수는 값을 준 줄이 주인이다. `origins`가 없는 이전 도우미의 지도와 HWP·Word의 지도는 줄만으로 답한다.

드래그의 답은 순수 모듈 [`line_map_rules.py`](../../src/limn/builds/line_map_rules.py)가 고른다. 상자에 든 글자가 가장 많은 자리의 줄 범위이고, 여덟 줄 안의 줄들은 한 자리다. 둘째 줄이 답 안에 있는 글은 답의 것으로 센다. 답에 들지 않은 글이 같은 파일의 먼 줄이면 `split`, 다른 파일이면 대조가 약하다는 경고가 붙는다. 식이 계산한 한두 글자(제목의 번호)는 빠져도 알리지 않는다. 자리가 없는 낱말만 골랐으면 옆 글의 줄을 답하고 몫을 0으로 알린다. 답이 상자의 글자를 4분의 1도 담지 못하면 영역이다.

## 컨테이너의 TeX

LaTeX 문서가 있는데 `latexmk`가 PATH에 없고 Docker가 응답하면, 서버는 `latexmk`·`synctex`·Poppler를 Docker 컨테이너에서 돌린다([ADR-0082](../adr/0082-tex-container.md) D1·D2). 서버 자신은 호스트에 남으므로 신원, 바인드, Git, 토큰의 경계는 같다. 선택 규칙은 순수 모듈 [`tex_rules.py`](../../src/limn/builds/tex_rules.py)가, 실행은 [`tex_container_service.py`](../../src/limn/builds/tex_container_service.py)가 맡는다.

| `--tex` | 동작 |
| --- | --- |
| `auto` (기본) | `latexmk`가 있으면 호스트의 도구를 쓰고 Docker를 부르지 않는다. 없으면 컨테이너를 쓴다. Docker도 없거나 컨테이너를 못 띄우면 경고를 찍고 빌드 없이 뜬다. Docker는 돌지만 이 계정에 쓸 권한이 없으면 켜라고 하지 않고 권한을 주는 길을 알린다 |
| `host` | 늘 호스트의 도구를 쓴다 |
| `docker` | 늘 컨테이너를 쓴다. 못 쓰면 이유를 알리고 시작을 거부한다. TeX가 있는 컴퓨터에서도 원고 코드를 가두는 데 쓸 수 있다 |

**이미지.** 처음 쓸 때 [`tex_image/Dockerfile`](../../src/limn/builds/tex_image/Dockerfile)로 `limn-tex:<Dockerfile 해시>`를 만든다. 몇 분이 걸리고 디스크를 1.4 GB쯤 쓰며, 진행 상황은 터미널에 나온다. 서비스 관리자가 띄운 서버(`NOTIFY_SOCKET`)는 `auto`에서 이미지를 만들지 않는다. 기동 확인이 기다리다 실패로 끝나기 때문이다. 그때는 `limn serve --tex docker`를 터미널에서 한 번 실행한다. 이미지를 만든 뒤 다른 판의 Limn이 만든 `limn-tex:<해시>`가 남아 있으면 그 이름과 지우는 명령을 알린다. 이 컴퓨터의 다른 Limn이 쓸 수 있으므로 Limn이 지우지는 않는다. 이미지에 없는 패키지가 필요하면 `--tex-image`로 `latexmk`·`synctex`·Perl·Poppler가 든 다른 이미지를 준다. 컨테이너의 빌드가 패키지·클래스·스타일이나 글꼴을 찾지 못하면, 빌드 로그 끝에 그 이름과 두 길(원고 폴더에 넣기, 다른 이미지)을 한 줄로 더한다. 호스트의 TeX로 돌린 빌드에는 더하지 않는다.

**격리.** 컨테이너는 둘이다. `build`는 `latexmk`를 돌리고 빌드 사본만 쓰기로 본다. `read`는 SyncTeX와, 호스트에 없는 Poppler 도구를 돌리고 상태 폴더를 읽기 전용으로 본다. 원고의 `latexmkrc`가 상태 폴더의 토큰 해시를 읽지 못하게 나눈 것이다. 둘 다 네트워크와 capability가 없고 홈 폴더를 보지 못한다. 폴더는 호스트와 같은 경로에 마운트한다. SyncTeX와 `latexmk`가 절대 경로를 기록하고 묻기 때문이다.

**결과물 꺼내기.** 서버는 컨테이너 밖에서 결과물을 읽으므로, 원고 코드가 빌드 사본에 둔 심볼릭 링크를 따라가면 격리가 풀린다. 그래서 `latexmk`가 끝나면 PDF·SyncTeX·로그·부산물 가운데 빌드 사본 안의 일반 파일만 문서 상태 폴더의 `.outputs/`로 꺼내고(`latex_build._take_outputs`), 그 뒤로는 꺼낸 것만 읽는다. 하드 링크로 꺼내고, 하드 링크가 없는 디스크에서는 복사한다. 링크인 결과물은 없는 것으로 보고, `latexmk`가 돈 폴더 자체가 링크가 되었으면 `no_pdf`로 실패한다. 부산물을 지울 때도 링크를 따라가지 않는다. `.outputs/`는 빌드가 끝나면 지운다. 호스트의 TeX로 돌린 빌드도 같은 길을 간다.

**명령과 수명.** `~/.cache/limn/tex/<상태 폴더 해시>/`에 도구 이름의 명령을 쓰고 서버 프로세스의 PATH 맨 앞에 둔다. 이번 실행이 쓰지 않는 앞 실행의 명령은 그 전에 지워서 호스트의 도구를 가리지 않게 한다. 명령은 인자를 `docker exec`에 그대로 넘긴다. 명령 파일에는 이미지 ID가 적힌다. 이미지가 바뀌면 파일이 바뀌어 다음 빌드가 처음부터 돌고, 재시작만으로는 바뀌지 않아 따뜻한 빌드가 이어진다. 컨테이너는 서버가 쥔 파이프를 읽고 있어서 서버가 강제로 끝나도 함께 사라진다. 서버가 도는 동안 컨테이너가 끝나면(Docker 재시작, 밖에서 지움) 서버가 같은 이름·이미지·마운트·제한으로 다시 띄운다([ADR-0106](../adr/0106-containers-come-back.md)). Docker가 답할 때까지 1초에서 30초로 간격을 늘리며 묻고, 끝난 때와 돌아온 때를 로그에 한 줄씩 남긴다. 시간을 넘긴 도구는 서버가 `docker` 클라이언트를 끝내면, 컨테이너 안의 [`run.pl`](../../src/limn/builds/tex_image/run.pl)이 표준 입력이 닫힌 것을 보고 프로세스 그룹째 끝낸다. 그러지 않으면 남은 `latexmk`가 다음 빌드의 사본을 고쳐 쓴다.

**세션.** 드래그 한 번은 SyncTeX와 Poppler를 여러 번 부른다. 부를 때마다 `docker exec`를 띄우면 답보다 띄우는 시간이 길어서, 이 도구들은 명령을 거치지 않고 `read` 컨테이너에 열어 둔 세션으로 간다. 부르는 쪽은 [`tool_route.py`](../../src/limn/platform/tool_route.py)의 `run_tool`로 도구를 이름으로 부르고, 경로가 등록되지 않았으면 PATH에서 바로 띄운다. 세션([`tex_sessions_service.py`](../../src/limn/builds/tex_sessions_service.py)) 하나는 컨테이너 안의 [`serve.pl`](../../src/limn/builds/tex_image/serve.pl)과 이어져 한 번에 한 호출을 처리한다. 동시에 온 호출은 세션을 더 열고, 쉬는 세션은 네 개까지 남긴다. 시간을 넘긴 도구는 `serve.pl`이 프로세스 그룹째 끝내고 세션은 이어진다. 쉬는 동안 끊긴 세션은 다음 호출이 새로 연다. 컨테이너의 답은 믿지 않는다. 첫 줄의 형식, 크기(512 MiB까지), zlib 스트림의 끝 가운데 하나라도 어긋나면 그 답과 세션을 버린다. 크기를 넘긴 답은 없는 도구가 아니라 실패한 도구로 알린다. 64 KiB부터의 출력은 `serve.pl`이 zlib로 줄여 보낸다. 쪽 그림 한 장은 6 MB쯤이고 대부분 흰색이라, 그대로 보내면 Docker의 파이프를 지나는 시간이 그리는 시간보다 길다. 컨테이너의 Perl에 zlib 모듈이 없으면 그대로 보낸다. SyncTeX나 Poppler를 새로 부르는 코드는 `subprocess` 대신 `run_tool`을 쓴다.

**제한.**

- 호스트의 `~/.latexmkrc`, `TEXINPUTS`, 따로 설치한 글꼴과 `.sty`는 보이지 않는다. 필요한 파일은 원고 폴더에 둔다.
- 원고 밖을 가리키는 심볼릭 링크는 컨테이너에서 끊긴다.
- 변경 비교 PDF는 호스트의 `bwrap`과 TeX가 있어야 만든다([api.md](api.md) §실행 환경과 격리).
- Docker 데몬이 멈춰 있는 동안에는 빌드와 드래그가 실패한다. 데몬이 다시 답하면 컨테이너가 돌아온다.
- Podman과 다른 기기의 Docker는 지원하지 않는다.

## HWP·Word 문서

`.hwp`·`.hwpx`(종류 `hwp`)와 `.docx`(종류 `word`)는 외부 도구로 PDF를 만들고, 어느 글줄이 몇 번째 문단인지를 담은 지도를 함께 발행한다([ADR-0090](../adr/0090-office-documents.md)). 문단은 파일 순서로 1부터 세며 표 칸, 글상자, 각주의 문단도 센다. HWP는 머리말과 꼬리말의 문단도 세고 Word는 세지 않는다. 번호와 글은 서버가 파일을 직접 읽어서 정하고([`paragraphs.py`](../../src/limn/platform/paragraphs.py)), 도구의 출력은 자리에만 쓴다. 지도와 원고 지문의 형식, 발행 순서는 Typst와 같다(§Typst 빌드).

**도구.** 빌드할 때마다 고른다([`office_rules.py`](../../src/limn/builds/office_rules.py)).

| 이 컴퓨터에 있는 것 | 동작 |
| --- | --- |
| HWP면 `rhwp`·`pdfunite`·`sha256sum`(또는 `shasum`), Word면 `soffice`(또는 `libreoffice`)·`pdftohtml`이 모두 PATH에 | 그 도구를 쓴다 |
| 하나라도 없고, Docker와 Limn의 이미지가 있다 | 빌드마다 컨테이너를 하나 띄운다 |
| PATH의 도구로 그리지 못했거나 문단이 맞지 않는다(아래 「맞지 않을 때」) | Docker와 이미지가 있으면 남은 제한 시간 안에 이미지로 다시 그린다. 없으면 빌드가 실패하고 `limn para setup`을 권한다. 옛 LibreOffice(7.3)는 이미지의 판이 맞게 그리는 문서도 줄을 다르게 놓을 때가 있다 |
| 이미지가 없다 | 빌드가 실패하고 `limn para setup`을 실행하라고 알린다 |
| Docker도 없다 | 빌드가 실패하고 Docker를 설치하라고 알린다. Docker가 이 계정을 거절하면(`permission denied`) 권한을 주는 길을 알린다 |

이미지는 [`office_image/Dockerfile`](../../src/limn/builds/office_image/Dockerfile)로 만드는 `limn-office:<Dockerfile 해시>` 하나다. rhwp, LibreOffice Writer, Poppler, 한글 글꼴이 들어 있고 디스크를 0.7 GB쯤 쓴다. `limn serve`를 터미널에서 띄우면 처음 한 번 만든다. 서비스 관리자가 띄운 서버(`NOTIFY_SOCKET`)는 만들지 않고 명령만 알린다. 남은 옛 이미지는 TeX 이미지처럼 알린다. 이미지를 만든 뒤에는 서버를 다시 띄우지 않고 재빌드하면 된다. 다만 호스트에 Poppler가 없으면 쪽 이미지와 드래그한 글도 이 이미지의 컨테이너가 읽는데, 이 연결은 기동할 때만 만든다. 이미지를 나중에 만들었다면 그때는 서버를 다시 띄운다. 이 컨테이너는 상태 폴더를 읽기 전용으로 본다.

원본 없는 PDF, 그림 문서, Typst 문서는 Poppler만 있으면 쪽을 보인다. 호스트에 Poppler가 없고 Docker가 응답하면 같은 컨테이너를 띄운다. TeX 이미지만 만들어져 있으면 그것을 쓰고, 둘 다 없으면 이 이미지를 만든다. LaTeX 문서는 여기 들지 않는다. 그 도구의 자리는 `--tex`가 정한다(§컨테이너의 TeX).

**격리.** 그리는 컨테이너는 네트워크와 capability가 없고 이번 빌드의 임시 폴더만 본다. 원고 폴더, 상태 폴더, 홈 폴더는 보이지 않는다. 호스트에 설치한 rhwp는 문서에 필요한 웹 글꼴을 내려받으려 할 수 있다. 막으려면 컨테이너를 쓴다.

**수명.** 그리는 시간은 모두 합쳐 `--build-timeout`까지다. 도구는 서버보다 오래 돌지 않는다. 서버가 끝나거나 강제로 죽으면 호스트의 도구는 프로세스 그룹째 끝난다. 그래서 스크립트는 도구를 따로 그룹으로 떼는 `timeout` 같은 명령을 쓰지 않는다. 컨테이너는 서버가 쥔 표준 입력이 닫히면 스스로 끝난다(`office_container_service.ENDS_WITH_LIMN`). Docker 클라이언트만 죽어서는 컨테이너가 남기 때문이다.

**HWP.** rhwp가 쪽마다 SVG와 배치 정보를 낸다. SVG가 앞 빌드와 같은 쪽은 `<문서 상태 폴더>/drawn/`에 남긴 PDF를 쓰고, 달라진 쪽만 그린 뒤 합친다. rhwp는 쪽마다 문서 전체를 다시 읽으므로 코어 수의 절반만큼 쪽을 함께 그린다(최소 여섯, 최대 열여섯). 도구나 `fonts/`가 바뀌면 모두 다시 그린다. 배치 정보에는 표, 칸, 글상자의 자리가 있어서 글이 같은 두 문단도 가려낸다. 표만 담은 한 칸짜리 표처럼 rhwp가 배치에서 빼는 표나 칸 안 표의 캡션은 같은 칸 안에서 글이 맞는 하나뿐인 문단으로 찾는다. 글상자는 어느 문단에 걸렸는지 배치에 없으므로 상자 안 글줄을 모두 함께 보고 찾는다([`hwp_layout_parse.py`](../../src/limn/builds/hwp_layout_parse.py)). 글이 같은 상자가 여럿이면 그 쪽에 있는 문단에 걸린 것을 고르고, 그래도 여럿이면 앞뒤로 확실한 두 상자 사이에 파일과 같은 수의 상자가 같은 순서로 찍혔을 때만 그 순서를 따른다. PDF를 바꿔 만든 문서는 단어마다 상자가 있어서 같은 글이 많기 때문이다. 각주도 각주 안 문단 번호와 그 쪽의 문단으로 가려낸다. 미주는 rhwp가 본문 문단 다음 번호로 세므로 그 순서로 찾는다. 바탕쪽의 글은 머리말처럼 문단을 붙이지 않는다.

**Word.** LibreOffice가 문서의 사본 둘을 그린다. 하나는 화면에 쓰고, 다른 하나에는 문단마다 다른 글자색을 입힌다([`docx_marking.py`](../../src/limn/platform/docx_marking.py)). 두 사본 모두 콘텐츠 컨트롤을, 그 컨트롤 자체를 넣거나 지우거나 옮긴 변경 기록과 함께 보통 글로 바꾼다. 컨트롤만 풀면 LibreOffice가 문서 끝까지를 바뀐 글로 찍는다. LibreOffice 7.3은 컨트롤 안에 든 필드의 명령을 글자로 찍어서, 꼬리말의 쪽 번호가 쪽마다 `PAGE \* MERGEFORMAT30`으로 나오기 때문이다. `pdftohtml`이 알려 준 색이 문단 번호가 된다. 90도 돌려 찍은 글은 `pdftohtml`이 폭 없이 적으므로 한 줄을 이루는 조각들의 위치에서 방향과 상자를 구한다. 색에는 번호와 검산값이 함께 들어 있어, 목록 번호나 차트에 남은 저자의 색은 문단으로 읽지 않는다([`docx_colours.py`](../../src/limn/platform/docx_colours.py)). 변경 추적으로 넣은 글은 LibreOffice가 작성자의 색으로, 링크는 링크 서식의 색으로 찍을 때가 있으므로 색을 입힌 사본에서는 이것도 보통 글로 바꾼다. 링크를 만드는 필드는 기호까지 지운다. LibreOffice가 모르는 필드의 기호는 좁은 칸에서 줄 하나를 차지하기 때문이다. 캡션 번호처럼 요소 하나로 적은 필드(`w:fldSimple`)는 여러 런으로 나눠 적은 꼴로 바꾼다. 그래야 LibreOffice가 구한 값이 문단의 색으로 찍힌다. 변경 추적으로 넣은 글은 LibreOffice가 밑줄로, 서식이 바뀐 글은 굵게 찍는다. 굵은 글자는 폭이 넓어 줄이 다른 데서 끝나므로, 색을 입힌 사본은 변경 기록만 지우고 이 모양은 글에 직접 준다. 다만 문서 제목이나 양식 데이터처럼 파일의 다른 곳에 있는 값에 묶인 콘텐츠 컨트롤(`w:dataBinding`)은 두 사본에서 그대로 둔다. LibreOffice가 그 자리에 저장된 글이 아니라 묶인 값을 찍으므로, 풀면 줄 수가 달라져 뒤따르는 글이 모두 밀린다. 컨트롤을 검은색으로 찍는 버전(7.3)에서는 그 글이 영역 핀이 된다. 두 PDF의 쪽 수가 다르면 빌드가 실패한다. 색을 입힌 사본에서 읽은 글줄이 화면 PDF의 같은 높이에 없으면 그 줄에는 문단을 붙이지 않는다. 링크나 변경 추적을 풀면 줄바꿈이 달라질 때가 있기 때문이다. 필드의 값은 두 PDF에서 다를 수 있으므로(인쇄 시각, 파일 이름) 이 비교에서 뺀다.

**글 견주기.** 도구가 알려 준 문단에 그 글줄의 글이 있을 때만 문단을 붙인다. 글자와 숫자만 견주며, 대문자로 찍는 서식, 글꼴의 합자, 자모로 나눠 적은 한글처럼 모양만 다른 것은 같은 글로 본다. 오른쪽에서 왼쪽으로 쓰는 글은 PDF에 거꾸로 적히므로 읽는 순서로 되돌려 견준다([`office_parse.py`](../../src/limn/builds/office_parse.py)). 날짜, 쪽 번호, 참조 같은 필드나 다른 곳의 값에 묶인 콘텐츠 컨트롤이 있는 Word 문단은 LibreOffice가 값을 다시 구해 파일의 글과 다르게 찍을 수 있으므로 색만으로 정한다. 그 밖의 Word 문단은 그 색의 글줄 하나라도 문단의 글과 맞으면 같은 색의 나머지도 그 문단으로 본다. 아랍어의 늘인 획이나 섞인 방향, 각주 번호, 덧말은 PDF에서 문단의 글로 읽히지 않기 때문이다. 맞는 글줄이 하나도 없으면 그 색으로 찍힌 글 전체를 문단과 견준다. 숨긴 글자가 낀 문단처럼 몇 글자가 빠지거나 더 들어간 것뿐이면 그 문단으로 본다. 그것도 아니면 저자가 고른 색이 우연히 겹친 것일 수 있어 문단을 붙이지 않는다. 밑줄 문자는 글자로 치지 않는다. 채워 넣는 줄은 탭이 그렇게 찍힌 것일 때가 많기 때문이다.

**맞지 않을 때.** 문단을 찾지 못한 글줄이 다섯을 넘고 전체의 5%도 넘으면 맞지 않는 것이고, 하나도 찾지 못해도 그렇다. PATH의 도구로 그린 것이면 이미지로 다시 그려 보고(위 「도구」), 이미지로 그린 것이면 빌드가 실패한다. 읽을 수 없는 문서도 빈 문서로 치지 않고 이유를 알리며 실패한다. 그동안 핀은 자리를 지킨다. 암호가 걸린 문서, 배포용 문서, DTD가 있는 XML은 받지 않는다.

| 한도 | 값 |
| --- | --- |
| 파일 | 256 MiB |
| 압축을 푼 본문 | 64 MiB |
| 문단의 글 | 4 MiB, 20만 문단 |
| Word의 머리말과 꼬리말 | 모두 합쳐 20만 문단 |
| 표와 글상자의 중첩 | 32단계 |
| XML 파일 하나의 태그와 글 조각 | 600만 |

값은 [`paragraph_parts.py`](../../src/limn/platform/paragraph_parts.py)와 [`zip_parts.py`](../../src/limn/platform/zip_parts.py)에 있다.

**글꼴.** 문서 옆의 `fonts/` 폴더를 먼저 찾는다. 한컴과 Microsoft의 글꼴은 배포할 수 없어 이미지에는 나눔·Noto와 치수가 같은 대체 글꼴만 있다. 그래서 줄바꿈과 쪽 나눔이 한글이나 Word와 다를 수 있다.

**제한.**

- 옛 `.doc`는 받지 않는다. Word나 LibreOffice에서 `.docx`로 저장한다.
- 변경사항은 문단의 글만 비교한다([viewer.md](viewer.md) §변경 보기). 서식, 그림, 표 모양이 어떻게 바뀌었는지는 보이지 않고, 그런 것만 바뀌었다고 말한다. 변경 비교 PDF는 없다.
- 그림(그림 속 글자 포함), 도형, 따로 선 수식, 머리말, 꼬리말을 드래그하면 영역 핀이 된다. Word에서 변경 추적으로 지운 글도 그렇다. Word가 자동으로 붙인 번호와 글머리 기호만 드래그해도 그렇다. HWP에서 한 쪽에 글이 똑같은 각주나 글상자가 둘 이상이고 놓인 순서로도 가릴 수 없으면 역시 영역 핀이 된다.

## 신뢰 가정 — 원고 저장소는 믿는 코드다

본 빌드는 원고를 믿는 코드로 다룬다. 서버는 원고 사본에서 `latexmk -pdf -synctex=1 -interaction=nonstopmode -file-line-error <main>` 을 서버 계정의 권한으로 돌린다. `-` 로 시작하는 main 이름은 `./` 를 붙여 준다(`latexmk_service.main_argument`). latexmk 에는 `--` 가 없어서 그냥 주면 스위치로 읽는다. 엔진은 원고의 latexmkrc 가 고를 수 있다. latexmk 가 도는 폴더의 `.latexmkrc`·`latexmkrc` 가 `$pdf_mode` 를 정하면 그 길로 PDF를 만든다. 5면 XeLaTeX, 4면 LuaLaTeX, 2·3이면 DVI를 거친다. main 파일 첫 20줄 안의 편집기 엔진 줄(`% !TEX program = xelatex`, TeXShop 의 `TS-program` 도, `engine_ask_parse.magic_pdf_mode`)도 엔진을 고른다. 이름은 `pdflatex`·`xelatex`·`lualatex` 만 알아듣고, 값 전체(뒤에 붙은 `%` 주석 앞까지)를 이름으로 읽으며(`xelatex-dev` 는 `xelatex` 가 아니다), 첫 줄 하나만 본다. 파일 크기와 관계없이 앞 64 KiB 안의 온전한 줄만 읽고(그 끝에서 잘린 줄은 버린다), latexmk 를 돌리기 전에 사본에서 한 번 읽는다. rc 가 빌드 중에 사본의 main 파일을 고쳐도 스위치와 다이제스트는 같은 엔진을 적는다. rc 가 모드를 정하면 rc 가 이긴다. latexmk는 rc 파일을 명령줄 스위치보다 먼저 읽으므로 `-pdf` 를 그냥 주면 rc가 고른 엔진을 pdfLaTeX로 덮는다. 그래서 원고에 rc 가 있으면 `-pdf` 대신 `-e '<PDF 모드 채우기·출력 위치 되돌리기>'`(`latexmk_service.after_rc`)를 주고, 시스템 rc 자리(`LATEXMKRCSYS`)에 Limn의 rc(`builds/limn_latexmkrc.pl`, `latexmk_service.latexmk_env`)를 둔다. latexmk 는 이 파일을 다른 rc 와 명령줄보다 먼저 읽는다. 이 파일은 먼저 서버가 latexmk 에 준 `LATEXMKRCSYS`(없었으면 없음)와 시스템 rc 목록을 되돌려 놓아, 기계의 rc 와 그것이 띄우는 도구가 Limn 없이 돌 때와 같은 환경을 보게 한다. 그다음 latexmk 자신의 읽기 루틴으로 기계의 시스템 rc, 사용자 rc, 원고 rc 를 latexmk 와 같은 순서·같은 조건(`$auto_rc_use`)·같은 경고로 읽고, 원고 rc 가 실행되기 바로 앞에서 출력 모드를 latexmk 의 미설정 값 0으로 되돌린다. 원고 rc 가 시스템 rc 나 사용자 rc 자리에서 먼저 읽히면 그 앞에서 되돌리고, 그 뒤에 읽히는 기계의 rc 가 출력 모드를 바꿔도 원고 rc 가 남긴 값으로 되돌린다. 같은 파일을 두 번 읽지 않는다. latexmk 4.70 이하는 Limn 의 rc 를 시스템 rc 목록의 끝에 두므로, 자리가 아니라 이름으로 목록에서 뺀다. 이 루틴이 없는 latexmk 에서는 rc 를 하나도 읽지 않고 빌드를 멈춘다. 그래서 기계의 `$pdf_mode` 는 엔진을 고르지 못한다. 시스템 rc 하나(`$pdf_mode = 4`)가 그 기계의 모든 원고를 LuaLaTeX로 바꾸지 않게 하려는 것이다. 원고 rc 가 정한 값은 Perl이 그대로 평가하고(`$pdf_mode ||= 5` 도 XeLaTeX다), 마지막 `-e` 코드가 모드가 비었으면 엔진 줄이 고른 모드나 1로 채우고, PDF가 아닌 출력을 끄고, `$out_dir`·`$aux_dir`·`$out2_dir`·`$jobname` 을 비운다. 빌드는 PDF·SyncTeX·`.aux`·`.fls` 를 latexmk 가 도는 폴더에서 main 파일 이름으로 읽기 때문이다. 원고에 rc 가 없으면 스위치는 `-pdf -synctex=1 -interaction=nonstopmode -file-line-error` 이고, 엔진 줄이 XeLaTeX·LuaLaTeX 를 고르면 `-pdf` 자리에 `-pdfxe -e '$xdv_mode = 0;'`·`-pdflua` 가 선다(`-pdfxe` 는 기계 rc 의 `$xdv_mode` 를 끄지 않고, latexmk 4.70 이하는 `-xdv-` 스위치를 모른다). XeLaTeX·DVI 길의 중간 파일(`.xdv`·`.dvi`·`.ps`)은 다른 부산물처럼 사본에 남고, latexmk 의 최신 줄이 PDF와 함께 그것을 대상으로 적어도 따뜻한 빌드로 인정한다(§따뜻한 LaTeX와 변경 없는 재빌드). `-norc` 를 주지 않고 격리(bwrap)도 없으므로, 원고 저장소에 든 `latexmkrc`·`.latexmkrc`(Perl)가 그 계정으로 그대로 실행되고, TeX은 배포판 기본값의 shell escape 설정으로 돈다. 원고 사본은 점 폴더도 함께 복사한다(§재빌드 (동기)). 그래서 **원고 저장소에 푸시할 수 있는 사람은 서버에서 코드를 돌릴 수 있다.** `--git-pull` 을 켜면 원격 `main` 에 푸시만 해도 1분 안에 자동 재빌드가 그것을 실행한다(§자동 확인). 끄더라도 editor·agent 의 재빌드 요청이나 다음 빌드에서 실행된다.

- Limn은 푸시하는 사람을 모두 믿는 원고 저장소만 가리키게 한다. 자동 확인은 `main` 만 fast-forward 하므로 남의 PR 브랜치가 저절로 빌드되지는 않지만, `main` 에 머지되면 빌드된다.
- 서버 계정에는 원고 빌드에 필요한 것만 둔다. 같은 계정의 다른 저장소 자격 증명이나 토큰 파일은 원고 쪽 코드가 읽을 수 있다.
- 그림 문서의 빌드 명령도 같은 가정 위에 있다. 인스턴스 소유자가 그림 문서에 빌드 명령을 정하면 서버는 원고 트리 안의 그 실행 파일을 서버 계정으로 격리 없이 돌린다(§그림 문서의 빌드 명령). 원고 저장소에 푸시할 수 있는 사람은 그 파일과 그것이 부르는 코드를 바꿀 수 있다. 명령을 정하지 않은 그림 문서에서는 Limn이 그림 저장소의 코드를 돌리지 않는다.
- 비교 PDF 빌드(`/api/revision-build`)는 다르다. 과거 커밋의 스냅샷을 `bwrap` 격리 안에서 `latexmk -norc -no-shell-escape` 로 돌려 원고의 `latexmkrc` 를 실행하지 않고(어느 엔진을 말하는지만 글로 읽는다. [api.md](api.md) §비교에 쓰는 엔진), 홈 디렉토리·원본 저장소·네트워크도 보이지 않는다([api.md](api.md) §실행 환경과 격리). 스냅샷은 문서를 등록한 경로의 빌드 루트를 Git 객체에서 만들며, 점으로 시작하는 이름 아래의 파일은 blob을 읽기 전에 뺀다. 빌드 사본이 점으로 시작하는 폴더를 건너뛰는 것과 같은 규칙이고, 이름은 원고 폴더 기준으로 본다. 빌드 루트 자체가 그런 이름 아래이면 스냅샷을 만들지 않는다([api.md](api.md) §비교 PDF 실행과 캐시).
- 컨테이너의 TeX(§컨테이너의 TeX)를 쓰면 본 빌드도 격리된다. `latexmkrc`는 그대로 돌지만 빌드 사본 밖의 파일과 네트워크에 닿지 못한다. 격리가 커널을 공유하므로 믿지 않는 원고를 여는 근거로 삼지는 않는다.
- 본 빌드도 같은 방식(`-norc`, 격리)으로 돌리는 선택 인자는 나중의 후보다. 약속이 아니고 지금 동작은 그대로다. `latexmkrc` 에 기대는 원고가 있어서 기본값으로 켜면 그런 빌드가 깨진다.

이 가정은 [SECURITY.md](../../SECURITY.md) §The manuscript repository is trusted code 와 [operations.md](operations.md) §보안 제약에도 적었다.

## 재빌드 (동기)

`POST /api/rebuild` 는 원고를 다시 빌드하고 끝날 때까지 기다린다. 잠금 하나로 한 번에 하나만 돈다. 이미 빌드 중이면 기다리지 않고 `409 {"ok": false, "busy": true}` 를 준다.

원고의 실수 하나로 TeX이 끝없이 돌 수 있다. 표의 행 끝에서 `\\` 를 빠뜨리고 `\midrule` 을 쓰면 그렇다. 그동안에도 고친 원고를 빌드할 수 있도록, 나아가지 못하는 latexmk는 새 원고에 자리를 내준다(`latex_build.compile_tex`). 30초(`STILL_S`) 동안 아무것도 찍지 않았거나 여느 빌드보다 많은 8 MiB를 넘게 찍었고, 사본을 뜬 뒤 원고가 바뀌었으면, latexmk를 끝내고 **같은 빌드**가 지금 원고로 처음부터 다시 한다. 상태는 계속 `running` 이고 `phase` 만 `copy` 로 돌아가며, 버린 실행은 이력에 남지 않는다. 다시 한 latexmk는 두 배 오래 멈춰 있을 수 있고 그다음도 그렇다. 그래서 느린 그림 하나로 오래 조용한 원고도, 아무리 자주 고쳐도 끝내 빌드된다. 원고가 바뀌지 않았으면 `--build-timeout` 까지 기다린다.

시간을 넘긴 명령은 먼저 중단 신호(`SIGINT`)를 받고, 2초 안에 끝나지 않으면 그룹째 강제로 끝난다(`platform/process.py` 의 `run_logged`). TeX은 그 신호에 쥐고 있던 로그를 쓰고 멈춰 있던 줄을 남기므로, 시간 초과로 실패한 빌드도 `errors` 에 원인이 된 오류와 줄이 나온다. 컨테이너의 TeX은 신호를 받지 못하고 바로 끝난다. 명령이 끝났는지는 Limn이 띄운 프로세스 하나로 본다. 그것이 끝나면 남은 출력을 5초까지만 더 읽고, 그것이 띄워 놓고 간 프로세스(미리보기 서버, 브라우저)는 그룹째 끝낸다. 그래서 남은 프로세스가 출력 파이프를 쥐고 있어도 끝난 명령이 시간 초과가 되지 않는다. 자기 세션으로 나간 프로세스만 계속 돈다.

여러 문서(`--doc`)면 잠금, 빌드 상태(`GET /api/build?doc=`), 빌드 이력, `build_seq` 가 **문서마다** 따로다. 그래서 서로 다른 문서는 동시에 빌드된다. 빌드 폴더가 문서마다 따로라 서로의 `.aux` 를 밟지 않는다. `--git-pull` 은 저장소 단위로 한 번이다(§재빌드 전 원격 main 당겨오기 (`--git-pull`)).

### 빌드 상태

| `state` | 조건 | 화면 |
| --- | --- | --- |
| `ok` | 새 PDF가 나왔고 TeX도 BibTeX·biber도 오류를 말하지 않았다(§오류의 자리). 또는 원고가 화면 빌드와 같아 아무것도 돌리지 않았다(`unchanged: true`, §따뜻한 LaTeX와 변경 없는 재빌드) | 새 쪽으로 교체. 변경 없음이면 그대로 |
| `ok_errors` | 새 PDF는 나왔지만 오류가 있다. nonstopmode의 `\undefinedmacro`, 참고문헌을 만들지 못해 인용이 `[?]` 로 남은 것 등이다 | 새 쪽으로 교체 + 오류 패널 |
| `fail` | 원고 사본을 못 믿거나, 새 PDF가 없거나(이번 실행이 PDF를 쓰지 않았다. 실행 전후의 (mtime_ns, 크기, inode)가 같고, latexmk가 남긴 PDF를 믿을 조건(§따뜻한 LaTeX와 변경 없는 재빌드)도 맞지 않는다), 시간 초과, SyncTeX 파일이 없거나, 쪽을 못 그렸다. 그림 문서의 빌드 명령이 실패했거나 맞지 않는 지도와 PDF를 남겼다 | **이전 쪽 그대로** |

비동기 조회(`GET /api/build`)에는 빌드 전의 `idle` 과 진행 중인 `running` 이 더 있다(§비동기 재빌드). 다섯 이름은 `limn/builds/values.py` 의 `BuildState`(`BUILD_STATES`)다.

### 빌드 결과

빌드 한 번은 값 하나로 끝난다. 상태 문자열이 든 dict를 돌려주지 않는다. 경우마다 frozen dataclass가 따로 있고, 코드는 `match` 로 타입을 가른다(타입 검사의 `reportMatchNotExhaustive` 가 빠진 경우를 잡는다). 모두 [`src/limn/builds/values.py`](../../src/limn/builds/values.py)에 있다.

| 값 | 뜻 | `state` |
| --- | --- | --- |
| `BuildOk` | 새 쪽, LaTeX 오류 없음 | `ok` |
| `BuildUnchanged` | 원고 사본이 화면 빌드와 같아 latexmk·쪽 그리기를 하지 않았다. 또는 그림 문서의 빌드 명령이 화면 빌드와 같은 지도와 PDF를 남겼다. 새 쪽도 `build_seq` 도 없다(§따뜻한 LaTeX와 변경 없는 재빌드, §그림 문서의 빌드 명령) | `ok` |
| `BuildOkWithErrors` | 새 쪽, 오류 있음(`errors`) | `ok_errors` |
| `CopyFailed` | 원고 사본을 못 믿어 컴파일하지 않았다 | `fail` |
| `BuildFailed(kind)` | 컴파일했거나 빌드 명령을 돌렸지만 새 쪽이 없다. `kind` 는 `timeout`(latexmk나 빌드 명령이 시간을 넘김)·`no_pdf`·`no_synctex`·`render`(pdftoppm)·`pdf_copy`(PDF 사본을 쪽 옆에 못 둠)·`figure_build`(그림 문서의 빌드 명령이 0이 아닌 코드로 끝났거나, 시작하지 못했거나, 더 이상 원고 트리의 실행 파일이 아니다)·`figure_unready`(빌드 명령은 성공했지만 지도와 PDF가 맞지 않는다) | `fail` |
| `BuildAborted(kind)` | 아무것도 재기 전에 멈췄다. `kind` 는 `pdf_missing`(보기 전용 PDF가 없다)·`figure_unready`(감시 밖에서 가져오기를 불렀는데 그림 문서의 지도와 PDF가 맞지 않는다. 감시는 여기까지 오지 않고 기다린다)·`crashed`(추적 빌드의 예상 밖 예외)·`worker_crashed`(백그라운드 스레드의 예상 밖 예외) | `fail` |

실패 셋의 이름은 `FailedBuild`, 끝난 빌드 전체는 `FinishedBuild` 다. 빌드를 시작하는 쪽의 값은 따로다. 이미 빌드 중이면 `BuildBusy`, 백그라운드 빌드를 걸었으면 `BuildStarted`, 기동 때 쪽이 이미 맞아 빌드하지 않았으면 `BuildSkipped` 다. 쪽 그리기(`render_pages`)는 새 디렉토리나 `PagesNotRendered(kind)` 를 돌려준다.

실패 로그의 첫 문장은 빌드의 응답 모듈이 소유한다. [`src/limn/builds/answer.py`](../../src/limn/builds/answer.py)의 `BUILD_FAILURES` 표가 `kind` 마다 한국어 문장 하나를 갖고, `build_failure_log` 가 그 문장에 세부(사본 오류, `OSError`, PDF 경로, 빌드 명령의 종료 코드, 예외의 repr)를 채운 뒤 latexmk나 그림 문서의 빌드 명령이 돌았으면 줄바꿈과 그 마지막 줄을 붙인다. 조립 지점(`server.py`)이 이 함수를 추적 빌드(`run_tracked`)와 백그라운드 빌드(`build_in_background`)에 넘기므로, 응답의 `log`, `GET /api/build` 의 `log_tail`, `builds.json` 의 `last.log_tail`, 기동 거절 문구가 모두 같은 글이다. 비교 PDF는 `revisions/answer.py`의 `REVISION_FAILURES`가 같은 역할을 맡는다.

latexmk와 빌드 명령의 출력(`build.log`)은 앞뒤 4 MiB(`platform/process.py` 의 `OUTPUT_END`)씩만 서버에 둔다. 가운데를 버렸으면 그 자리에 버린 바이트 수를 한 줄로 적는다. 끝나지 않고 찍기만 하는 원고는 시간 한도까지 초당 수십 MB를 쓸 수 있어서, 다 모으면 모든 문서를 맡은 서버의 메모리가 바닥난다. 같은 까닭으로 오류를 찾는 `<main>.log` 는 처음부터 오류가 시작하는 줄만 찾아(`! `, `<TeX이 읽은 파일>:<줄>: `, 그리고 오류 앞에 나오는 `Runaway `) 그 줄과 줄 번호가 올 수 있는 다음 줄들(한 줄은 앞 1 KiB만)을 읽고, 다섯 번째 오류에서 멈춘다. 로그가 아무리 길어도 처음 다섯 오류를 찾으므로, 오류가 있는 빌드가 `ok` 로 끝나지 않는다.

원격 main 감시(`sync/run.py`)는 문서의 마지막 빌드가 실패했는지를 `builds/document_store.py`의 `last_build_failed` 로 읽는다. 빌드 상태 dict를 직접 들여다보지 않는다.

### 응답

`POST /api/rebuild` 의 본문은 한 곳, [`builds/answer.py`](../../src/limn/builds/answer.py) 의 `finished_build_body` 가 만든다. 키 순서는 `ok`(state≠fail), `state`, `errors: [{"line", "msg"}]`, `log`, `elapsed_s` 이고, 그 뒤로 빌드가 간 데까지만 붙는다. `pull`(`--git-pull` 일 때), `src_mtime`(LaTeX 빌드가 컴파일한 원고의 mtime), `src_hash`(사본의 지문을 잰 뒤. 못 읽었으면 `null`), 새 쪽이 나왔으면 `head`·`build`(새 쪽 디렉토리 이름)·`pages`(새 쪽 수)다. 변경 없는 재빌드는 `ok` 빌드와 같은 키에 `build`(화면에 남은 쪽 디렉토리)와 맨 뒤 `unchanged: true` 가 붙고, `log` 는 빈 글이다. 원고 사본에서 멈춘 실패에는 `src_hash` 가 없고, `BuildAborted` 는 앞의 다섯 키만 있다(`elapsed_s` 0.0). 상태 코드와 다이어트는 `rebuild_answer`(동기)와 `rebuild_started_answer`(비동기)가 정한다.

| 필드 | 뜻 |
| --- | --- |
| `errors` | 원고의 오류를 최대 5건. `line` 은 고칠 줄, `msg` 는 도구가 한 말이다(§오류의 자리) |
| `head` | 그 빌드가 컴파일한 커밋의 짧은 해시. 원고 사본을 만들기 직전에 읽으므로, latexmk가 도는 사이 다른 문서의 pull이 HEAD를 옮겨도 복사한 커밋이다. 성공 때만 있고 `<state_dir>/head.txt` 와 같은 값이다 |
| `pull` | `--git-pull` 일 때만 채워진다(§재빌드 전 원격 main 당겨오기 (`--git-pull`)) |
| `log` | §에이전트 응답 다이어트를 따른다 |

### 오류의 자리

`errors` 의 `{line, msg}` 는 사람과 에이전트가 원고를 고칠 자리다. 틀린 자리를 자신 있게 대는 것이 모른다고 하는 것보다 나쁘므로, 원고가 증명하는 자리만 대고 나머지는 도구의 말을 그대로 둔다.

- **파일.** `msg` 가 `<원고 폴더 아래 경로>: ` 로 시작하면 `line` 은 그 파일의 줄이다(`sections/one.tex: Undefined control sequence. \foo`). 앞머리가 없으면 메인 파일이다.
- **줄이 없는 오류.** `line` 이 `null` 이면 자리를 모른다는 뜻이다. 원고 밖의 파일(패키지)에서 난 오류는 그 파일 이름만 앞에 붙고 줄은 없다. 패키지의 줄 번호는 원고의 줄로 읽히기 때문이다.
- **말.** 도구의 영어 문장이다. 모르는 명령이면 그 이름을, 급히 멈춘 것이면 그 까닭을 덧붙인다. 200자에서 자른다.

LaTeX에서는 두 모듈이 나눠 맡는다. [`tex_log_parse.py`](../../src/limn/builds/tex_log_parse.py)는 도구가 한 말을 읽는다. latexmk에 `-file-line-error` 를 주므로 오류 줄이 파일과 줄로 시작하고, `max_print_line`(`latexmk_service.latexmk_env`, 컨테이너의 TeX에도 넘긴다)으로 TeX이 로그 줄을 79자에서 끊지 못하게 한다. 원고가 같은 모양의 줄을 스스로 찍을 수 있으므로, TeX이 읽은 파일의 이름일 때만 오류로 본다. [`mistake_parse.py`](../../src/limn/builds/mistake_parse.py)는 그 말과 원고를 맞춰 고칠 줄을 찾는다. TeX은 읽다가 포기한 줄을 대는데, 그 줄이 잘못된 줄이 아닌 때가 많다.

| TeX이 멈춘 곳 | 대는 줄 |
| --- | --- |
| 문단·파일·환경의 끝. 닫지 않은 `{`·`$`·`\begin` | 연 줄. 후보가 둘 이상이면 옮기지 않는다 |
| 프레임, `align`, `tabularx`, 긴 인자의 끝. TeX이 통째로 읽은 뒤에야 처리한다 | TeX이 보여 주는 글이 그 안에서 한 번만 나오면 그 줄 |
| 원고가 만든 명령을 쓴 줄 | 잘못이 든 정의의 줄 |
| 패키지 안이나 다음 명령 | 패키지를 부른 줄 |
| `.bbl` 이나 `\printbibliography` | 그 `.bib` 항목의 줄 |
| 파일의 끝(`File ended while …`)인데 연 곳을 못 찾음 | `null` |

BibTeX·biber의 오류와 없는 `.bib` 도 `errors` 에 든다. latexmk는 거기서 멈추고, PDF의 인용은 `[?]` 로 남는다. 경고(정의되지 않은 `\ref`·`\cite`, 두 번 쓴 `\label`, 글꼴에 없는 글자)는 `errors` 에 들지 않고 `log` 에만 있다.

Typst에서는 `limn-typst` 가 오류를 `<파일>:<줄>: <말>` 로, 자리가 없으면 `error: <말>` 로 찍고 [`typst_parse.py`](../../src/limn/builds/typst_parse.py)의 `errors` 가 같은 규칙으로 옮긴다. 경고는 들지 않는다. HWP·Word 문서와 그림 문서의 실패에는 `errors` 가 비어 있고 `log` 가 까닭을 말한다.

### 쪽 교체

쪽 이미지는 새 디렉토리 `pages-<build_id>/` 에 먼저 그린다. 다 그린 폴더는 모든 파일을 디스크에 남긴 뒤에 그 이름을 얻고, 그다음 포인터 파일 `pages.cur` 를 원자적으로 바꾼다. 그래서 전원이 끊겨도 `pages.cur` 가 빈 쪽 이미지를 가리키지 않고, 빌드 중에도, 전환 직후 옛 URL로도 쪽 요청이 끊기지 않는다. 뷰어는 새로고침 없이 이미지만 바꾼다. 보던 쪽과 쓰던 메모는 그대로 유지한다.

쪽 그리기(`page_publication_service.render_pages`, phase `render`)는 쪽마다 `pdftoppm` 을 따로 돌린다. 100쪽(`RUN_FROM`)이 넘는 PDF에서는 이웃한 네 쪽(`RUN_PAGES`)을 `pdftoppm` 하나가 그린다. `pdftoppm` 은 그리기 전에 PDF의 쪽을 맡은 쪽까지 훑으므로, 책에서는 띄우는 값이 쪽 하나를 그리는 값보다 크기 때문이다.

- 쪽 수를 세기 전에 PDF를 숨겨진 쪽 폴더에 한 번 복사한다. `pdfinfo`와 모든 쪽의 `pdftoppm`은 그 사본을 읽고, 같은 사본을 쪽 이미지 옆에 공개한다. 원본이 렌더 중 바뀌어도 한 빌드의 쪽과 PDF가 서로 다른 버전으로 섞이지 않게 하기 위해서다.
- 쪽 수는 `pdfinfo` 로 읽는다. 같은 호출에서 모든 쪽의 회전각과 용지 경계(`MediaBox`·`CropBox`)도 함께 읽는다. 서버는 PDF 경로·장치·아이노드·크기·나노초 수정 시각으로 식별한 최근 16개 판의 정보를 보관한다. 재시작이나 캐시 교체 뒤에는 처음 위치를 물을 때 PDF 한 번에서 모든 쪽을 읽는다. 회전했거나 `CropBox`로 잘린 쪽이 없는 판은 이후 쪽 좌표를 위한 외부 명령을 부르지 않는다. 쪽마다 `pdftoppm -r <dpi> -f <n> -l <n> -singlefile` 이 PPM을 표준 출력으로 내고, 서버가 그것을 표준 라이브러리(`zlib`)로 PNG로 바꾼다(`builds/png_parse.py`). 모든 줄을 필터 0(None)으로 두고 zlib 수준 1로 압축한다. `pdftoppm -png` 는 시간의 절반을 PNG 압축에 쓰기 때문이다. 픽셀은 `pdftoppm -png` 가 저장하던 것과 같고 바이트만 다르다. 파일 이름도 같은 규칙이다. `page-<n>.png` 의 `n` 은 전체 쪽 수의 자릿수만큼 0을 채운다(9쪽이면 `page-1`, 10쪽이면 `page-01`). `page_list` 의 정렬과 쪽 크기 계산은 그대로다.
- 쪽 이미지는 뷰어의 PDF.js가 보이는 만큼을 그린다. `CropBox`가 용지(`MediaBox`)보다 작은 쪽은 `pdftoppm -cropbox` 로 그 영역만 그린다. 용지 전체를 그리면 쪽 크기와 드래그 좌표가 화면에 보이는 쪽과 어긋난다. `CropBox`에 용지와 겹치는 넓이가 없으면(용지 밖에 있거나, 가장자리에 닿기만 하거나, 너비나 높이가 0이면) PDF.js처럼 용지 전체를 그린다. 쪽의 회전은 어느 쪽이든 그대로 따른다.
- Limn 0.5.2까지는 `CropBox`로 잘린 쪽도 용지 전체를 그렸다. 문서가 그대로면 그런 이미지도 최신으로 보이므로, 기동할 때 화면 빌드의 쪽 이미지 크기를 그 PDF의 용지 경계와 한 번 비교한다(`page_validity.shows_whole_papers`). 용지 전체를 그린 잘린 쪽이 있으면 그 빌드의 기록을 비운다. LaTeX는 `recipe.json`의 `dpi`, 보기 전용 PDF와 그림 문서는 `pdf_sig.txt`다. 그래서 그 기동의 빌드가 `--no-build`여도 쪽을 한 번 다시 그린다. LaTeX는 마지막 빌드 뒤로 원고가 그대로면 남은 PDF를 그릴 뿐 다시 조판하지 않는다. 그사이 원고를 고쳤으면 새 원고를 조판한다. 잘린 쪽이 없는 문서는 `pdfinfo` 한 번 말고는 아무것도 하지 않는다. 이때 읽은 용지 경계는 첫 드래그가 이어 쓴다.
- 동시에 도는 `pdftoppm` 은 `min(8, CPU 수)` 개까지다. 1쪽부터 차례로 맡긴다. 한 쪽의 PPM은 150 dpi A4에서 약 6.5 MB라, 순간 메모리는 그 몇 배다. 함께 그리는 쪽의 그림은 합쳐 32 MiB(`RUN_BYTES`)를 넘지 않는다. 용지가 커서 넘거나, `pdfinfo` 가 크기를 알리지 않았거나, 이웃과 `CropBox` 처리가 다른 쪽은 따로 그린다.
- 렌더 전체의 시간 한도는 600초다. 쪽마다 남은 시간을 넘겨받는다. 한도가 끝나면 로그는 그 초와 멈춘 쪽, `--dpi` 를 낮추면 빨라진다는 것을 말한다.
- 한 쪽이라도 못 그리면 빌드는 `BuildFailed("render")` 다. 로그 첫 줄의 세부가 그 쪽 번호와 `pdftoppm`(또는 `pdfinfo`)의 마지막 메시지를 알린다. 함께 그리던 쪽 가운데 하나가 실패하면 그 쪽들을 하나씩 다시 그려 어느 쪽인지 가린다. 아직 시작하지 않은 쪽은 그리지 않는다.
- 그리는 동안의 폴더는 `.pages-<build_id>.part` 다. 이 이름은 클라이언트가 보낼 수 있는 빌드 이름(`valid_build_name`)이 아니므로, 반쯤 그린 폴더를 아무도 요청할 수 없다. 쪽과 PDF·SyncTeX 사본이 모두 들어간 뒤에야 한 번의 rename으로 `pages-<build_id>` 가 된다. 복사·렌더 실패와 예상 밖 예외 모두 이 폴더를 지운다. 프로세스가 죽어 남은 폴더는 그 문서의 다음 렌더가 지운다.
- **쪽 기억.** 시각 이름의 쪽 폴더는 위처럼 숨긴 이름으로 다 쓴 뒤 한 번의 rename으로 발행하고, 화면에 있는 동안 아무도 쓰지 않으며, 그 이름은 다른 빌드에 다시 주지 않는다. 그래서 실행은 화면 빌드의 쪽 폴더가 가진 `page-*.png` 이름의 수와 쪽마다의 픽셀 크기를 한 번 읽어 기억한다(`builds/page_folder_store.py`의 `PageFolderCache`, 실행마다 하나, 메모리에만). 열쇠는 문서 상태 폴더와 빌드 이름이고 stat도 시계도 쓰지 않는다. 확인할 것이 없기 때문이다. 묻는 것은 문서 요약(`GET /api/meta`·`GET /api/docs`)과, 화면 빌드에 대한 pick·핀의 쪽 검사·핀 목록의 상자·짝 자리다(`PageFolderCache.sizes`). 이들이 화면 빌드가 아닌 빌드를 이름으로 부르면 가볍게 남긴 폴더일 수 있어 디스크에서 읽는다. 읽은 것을 담는 조건은 셋이다.
  - 이름이 시각 이름이다. 옛 배치의 `pages` 는 다시 쓰일 수 있는 이름이라 담지 않고 요청마다 읽는다.
  - 읽기가 온전했다. 이름이 하나 이상이고 모든 그림의 크기를 읽었다. 읽지 못한 그림은 한 번의 I/O 오류일 수 있고, 담으면 다음 요청들이 그 오류를 물려받는다.
  - 읽은 뒤에도 `pages.cur` 가 그 이름을 가리킨다. 읽는 동안 쪽이 교체됐다면 그 폴더는 지워지는 중일 수 있고, 반쯤 남은 목록을 그 빌드의 쪽으로 담으면 안 된다.

  문서 하나에는 빌드 하나만 담는다. 문서의 새 빌드를 담을 때 그 문서의 앞 빌드를 버리므로, 기억은 오래 돌아도 화면에 있는 쪽만큼이다. 쪽(행) 수의 합은 `PAGE_ROWS_MAX` 를 넘지 않고, 남은 자리에 들어가지 않는 폴더는 담지 않으며 이미 담은 폴더는 그대로 둔다. 자리를 내려고 앞서 담은 폴더를 버리면, 화면의 쪽이 한도를 넘는 인스턴스에서는 폴링마다 문서들이 서로를 밀어내 아무 문서도 기억에 남지 않는다. 담지 않은 폴더는 요청마다 읽을 뿐 답은 같다. 제품이 하지 않는 일은 보지 못한다. 발행된 폴더 안의 쪽 그림을 손으로 지우거나 바꾸면 그 실행은 처음 읽은 쪽을 다음 빌드나 재시작까지 답한다. 그 주소의 그림을 1년 동안 캐시하는 브라우저와 같은 전제다. 출처: [ADR-0052](../adr/0052-page-folder-memory-and-display-path.md) D1–D3·D5.
- 빌드 이름은 초 단위 시각이다. 같은 초에 이미 있는 폴더나 `builds.json` 이력에 남은 이름이면 `-<n>` 을 붙인다. 지워진 빌드의 이름도 다시 쓰지 않으므로, 빌드 이름이 들어간 URL은 언제나 같은 이미지를 가리킨다. 그래서 그 URL(`/pages/<빌드>/<쪽>`, `/pdf?build=<빌드>`)은 1년 동안 캐시한다([api.md](api.md) §화면·PDF·정적 파일).

### 쪽 폴더 보존과 빌드 붙잡기

새 쪽을 화면에 올리면(`page_publication_service.commit_pages`) 지금 폴더와 바로 앞 폴더만 남기고 나머지 쪽 폴더는 지운다. 예외는 붙잡힌 빌드다. 뷰어가 오프라인에서 핀을 모을 때, 내려받아 둔 빌드가 비행 중의 재빌드 몇 번으로 지워지면 돌아와 다시 보낸 pick이 모두 `pdf_build_gone` 이 되기 때문이다.

- **붙잡기 파일.** 문서 상태 폴더의 `holds.json` 이 `{"<빌드 이름>": {"until": "<ISO 8601, 오프셋 포함>", "at": "<ISO 8601>", "by": "<요청자 login>", "holders": {"<holder>": "<ISO 8601, 오프셋 포함>"}}}` 을 담는다. `POST /api/hold` 가 쓴다([api.md](api.md) §빌드). 붙잡기는 붙잡은 쪽(`holder`, 브라우저마다 하나)별 몫으로 센다. 한 기기가 제 몫을 놓아도 다른 기기의 몫이 남아 있으면 빌드는 붙잡힌 채다. `holder` 없는 요청은 이름 없는 몫 `""` 이다. `until` 은 살아 있는 몫들의 끝 가운데 가장 늦은 것이고, 쪽 교체는 이것만 읽는다. `holders` 가 없거나 객체가 아닌 항목은 몫 하나(`"": until`)로 읽는다. 원자적 교체로 쓰고, 읽거나 쓸 때마다 끝난 몫과 모양이 틀린 몫(이름이 `""` 도 `holder` 모양도 아님, 끝이 오프셋 없는 시각), 그리고 살아 있는 몫이 없는 항목과 모양이 틀린 항목을 버린다. 64 KiB를 넘는 파일은 붙잡기가 없는 것으로 읽는다(한도를 다 채운 파일도 16 KiB 안이다).
- **한도.** 붙잡기 하나는 최대 7일이고(더 길게 청하면 7일로 줄인다) 기본도 7일이다. 문서마다 살아 있는 붙잡기는 8개까지다. 9번째가 오면 새 것을 뺀 나머지 가운데 가장 먼저 끝나는 것을 버린다. 한 빌드의 몫은 16개까지이고, 17번째가 오면 새 몫을 뺀 나머지 가운데 가장 먼저 끝나는 몫을 버린다. 같은 몫을 다시 붙잡으면 그 몫의 끝 시각만 옮긴다. `days: 0` 은 그 몫만 놓는다.
- **가볍게 남기기.** 지금도 바로 앞도 아닌 쪽 폴더가 끝나지 않은 붙잡기에 있으면 지우지 않고 `page-*.png` 만 지운다. PDF·`.synctex.gz`와 그 조각(`synctex-pages/`)·`.aux`·`.bbl`·`.fls`·`recipe.json`·`source.json`·`contents.txt`·그림 지도는 남는다. pick과 새 핀의 쪽 검사에 필요한 것은 PDF와 SyncTeX, 그리고 그 빌드가 읽은 원고 줄(`source.json`, §빌드가 읽은 원고 줄)이고, 쪽 이미지는 뷰어가 제 캐시에 이미 가지고 있어 서버가 수십 MB의 PNG를 남길 까닭이 없다. 지우기 전에 쪽마다의 픽셀 크기를 `slim.json`(`{"pages": [{"name", "w", "h"}]}`)에 적는다. 그래서 그 빌드를 이름으로 부른 pick과 핀은 쪽 크기를 `slim.json` 에서 읽어(`page_folder_store.page_sizes`) 전과 같은 줄을 답한다. 그 빌드의 `/pages/<빌드>/<쪽>` 은 `404` 다.
- **가볍게 남긴 폴더는 화면 빌드가 되지 않는다.** `pages.cur` 는 새로 그린 폴더만 가리키고, 바로 앞 빌드(`build_history_store.previous_pages`)를 고를 때도 `slim.json` 이 있는 폴더는 건너뛴다. 변경 보기의 겹쳐 보기와 다음 보존 판단이 쪽 이미지 없는 폴더를 앞 빌드로 쓰지 않게 하기 위해서다.
- **잠금.** 쪽 교체가 남길 폴더를 고르고 지우는 동안 붙잡기 잠금을 쥐고, `POST /api/hold` 는 같은 잠금 안에서 그 빌드 폴더가 아직 있는지 다시 본다. 그래서 붙잡기가 먼저면 쪽 교체가 그것을 보고, 쪽 교체가 먼저면 붙잡기가 `pdf_build_gone` 으로 끝난다. `200` 을 받은 빌드가 곧바로 지워지는 일은 없다.
- 붙잡기가 끝나면 그 폴더는 다음 쪽 교체 때 여느 옛 폴더처럼 지워진다.

### SyncTeX 조각

`synctex` 명령은 부를 때마다 `.synctex.gz` 전체를 풀어 읽으므로, 한 번 묻는 시간이 문서 길이에 비례한다. 그래서 LaTeX 빌드는 그 파일을 쪽 묶음으로 나눈 조각을 쪽 폴더의 `synctex-pages/`에 함께 두고, pick과 상자 계산은 필요한 쪽이 든 조각에 묻는다([ADR-0100](../adr/0100-synctex-pieces.md)).

- **조각.** 원래 파일에서 다른 쪽의 기록만 뺀 것이고 나머지는 바이트 그대로다. 한 조각은 16쪽이고, 마지막 4쪽은 다음 조각에도 든다. `index`는 입력마다 어느 줄에 기록이 있는지, 그 기록의 첫 쪽과 마지막 쪽, 그 줄이 반드시 답하는지를 담는다. 좌표는 담지 않는다.
- **무엇을 어디에 묻나.** 역방향(`edit`)은 그 쪽이 든 조각에 묻는다. 정방향(`view`)은 명령이 답을 찾으며 지나갈 줄이 모두 한 조각에 들 때만 조각에 묻고, 아니면 전체 파일에 묻는다. 여러 쪽에 멀리 흩어져 찍힌 줄, 40줄 안에 반드시 답하는 줄이 없는 줄이 그렇다. 어느 쪽에 물어도 답은 같다.
- **나누지 않는 파일.** 푼 크기가 1 MiB보다 작거나 한 조각에 다 드는 파일, 쪽 안에 쪽이 들었거나 쪽 밖에 기록이 있거나 쪽 순서가 어긋난 파일, 끝까지 읽히지 않는 파일이다.
- **수명.** 쪽 이미지를 그리는 동안 따로 만들고, 폴더 이름을 붙이기 전에 끝낸다. 폴더와 한 번에 공개되고 함께 지워진다. 게시한 폴더에는 쓰지 않는다.
- **없을 때.** 조각이 없거나 `index`가 읽히지 않는 빌드는 전체 파일에 묻는다. 나누기가 실패하면 만들던 것을 지우고 빌드는 그대로 이어진다. Typst·그림·보기 전용 문서에는 조각이 없다.

실행 정본은 [`platform/synctex_pieces.py`](../../src/limn/platform/synctex_pieces.py)(나누고, 어느 조각에 물을지 고른다)와 [`pins/location/source.py`](../../src/limn/pins/location/source.py)의 `synctex_edit`·`synctex_view`다.

### 빌드가 읽은 원고 줄

SyncTeX이 답하는 줄 번호는 **그 빌드가 읽은 원고**의 줄 번호다. 그 뒤 원고가 고쳐지면 같은 번호에 다른 글이 온다. 문단 위에 다섯 줄을 넣으면 그 문단을 가리키던 번호는 앞의 두 문단을 가리킨다. 옛 빌드에 대한 pick은 흔한 일이다. 끊긴 동안 쌓은 핀은 돌아와서 드래그한 빌드로 되짚고(§쪽 폴더 보존과 빌드 붙잡기), 에이전트가 원고를 고친 뒤 재빌드하기 전의 화면도 옛 빌드다. 그래서 LaTeX 빌드는 자기가 읽은 원고의 줄을 쪽 폴더에 함께 남기고, pick은 SyncTeX의 범위를 그 줄에서 지금 원문으로 옮긴 뒤에 쓴다([domain.md](domain.md) §역변환이 두 경로인 이유). 같은 기록을 반대 방향으로도 쓴다. 줄 핀의 상자는 지금 원문에서 고른 범위를 그 줄로 되읽은 뒤에 SyncTeX에 묻는다([domain.md](domain.md) §줄 핀의 상자 — 범위가 차지하는 영역).

그림 문서도 같다. 요소 지도의 `src` 줄 번호는 **그림을 렌더한 스크립트**의 줄 번호라서, 그 뒤 스크립트가 고쳐지면 같은 번호가 다른 코드를 가리킨다. 그림 가져오기는 지도가 가리키는 스크립트의 줄을 쪽 폴더에 함께 남기고, 그림 pick은 사다리 단계마다 그 줄에서 지금 스크립트로 범위를 옮긴다([domain.md](domain.md) §그림 문서의 요소 pick).

- **파일.** 쪽 폴더의 `source.json` 이 `{"format": 1, "files": {"<빌드 루트 아래 경로>": ["<줄>", ...]}}` 을 담는다. 경로는 빌드 사본 안의 POSIX 상대 경로(`paper/main.tex`)이고, 줄은 pick이 원문을 읽는 것과 같은 방법으로 나눈다(TeX 파일의 인코딩과 줄의 끝, [domain.md](domain.md) §줄을 세는 법). 그래야 두 줄 목록을 줄 단위로 견줄 수 있다. LaTeX 빌드는 같은 기록에 선택 필드 `inputs`를 함께 쓴다. 키는 `files`에 담긴 경로이고, 값은 `{"names": ["<SyncTeX 입력 이름>", ...], "overflow": false}`다. 빌드할 때 TeX의 작업 폴더를 기준으로 입력 이름을 풀고, 빌드 사본에서 장치와 아이노드가 같은 파일을 찾는다. 이름은 TeX가 기록한 표기를 유지한다. 입력 이름은 UTF-8 기준 4096바이트까지 받는다. 파일의 입력 이름이 여덟 개를 넘으면 빈 목록과 `"overflow": true`를 기록해 조회에서 그 파일의 정규 경로를 쓰게 한다. 줄을 먼저 담고 이름 묶음은 기록의 33 MiB 한도 안에 들어가는 파일만 담는다. 한 조회에서는 여러 파일이 같은 기록을 공유한다. 서버는 1 MiB 이하의 기록 하나를 다음 요청에도 재사용한다. 게시 폴더나 파일의 장치·아이노드·크기·수정 시각이 바뀌면 다시 읽는다([ADR-0060](../adr/0060-published-synctex-input-names.md) D1·D2).
- **무엇을 담나 — LaTeX 빌드.** 두 갈래다. 첫째는 그 빌드가 읽은 원고 파일 가운데 pick이 줄로 답하는 글 파일(`.tex`·`.sty`·`.cls`)이다. 읽은 파일은 그 빌드의 `.fls`·`.fdb_latexmk` 에서 알고, latexmk 전에 사본을 훑은 목록에 있는 파일만 담는다. 이 목록은 링크를 따라가지 않고 점으로 시작하는 폴더와 상태 폴더를 건너뛰므로, 원고 트리의 규칙([architecture.md](architecture.md))이 그대로 적용된다. `.fls` 가 없는 빌드(recorder를 끈 문서)는 그 목록의 글 파일을 모두 담는다. 둘째는 **그 빌드의 SyncTeX이 입력으로 적은 파일**이다. TeX은 `\input` 으로 읽은 파일마다 접미사와 상관없이 SyncTeX 파일에 `Input:` 줄을 쓰고, SyncTeX의 답은 그 파일들만 가리킨다. `.tikz`·`.pgf`·`.txt`·`.ltx`·`.pdf_tex`, `\lstinputlisting` 으로 찍은 코드 파일이 여기에 든다. 그래서 `.synctex.gz` 의 `Input:` 줄을 읽어, 사본 안에 있고 원고에도 일반 파일로 있는 것을 접미사를 가리지 않고 담는다. `\openin` 으로 읽은 데이터(`\verbatiminput`, pgfplots의 표 파일)와 그림 파일은 SyncTeX의 입력이 아니라 담지 않는다. latexmk가 사본에만 만든 부산물(`.aux`·`.toc`)은 원고에 없으므로 빠진다. 체크아웃에 그 파일이 남아 있으면(거기서 따로 컴파일한 흔적) 담긴다. pick이 그 파일의 줄로 답하기 때문이다. `.bib`·`.bbl` 은 SyncTeX의 줄 번호로 답하는 파일이 아니라 어느 갈래로도 담지 않는다. 대신 빌드가 찍은 `<main>.bbl` 은 파일 그대로 쪽 폴더에 둔다(아래 **참고문헌**). SyncTeX 파일을 읽지 못하면(gzip이 아님, 풀어서 256 MiB 초과) 첫째 갈래만 담는다.
- **무엇을 담나 — 그림 가져오기.** 지도의 요소가 `src.file` 로 가리키는 스크립트다. pick이 줄을 읽을 수 있는 스크립트만 담는다. 곧 심볼릭 링크를 푼 자리가 문서 폴더 안이고, 점으로 시작하는 이름 아래도 상태 폴더 안도 아니어야 한다([domain.md](domain.md) §그림 문서). `impl.file` 은 열리지 않는 데이터라 담지 않는다.
- **어떻게 읽나.** LaTeX 빌드는 latexmk가 끝난 뒤 빌드 사본에서 읽는다. 사본은 그 빌드만 쓰므로 이때의 내용이 SyncTeX이 번호를 매긴 내용이다. 그림 가져오기는 지도와 PDF를 검사한 뒤 문서 폴더에서 읽는다. 그림에는 사본이 없으므로 이것은 **가져올 때의** 스크립트다. 폴더와 파일을 위 폴더의 디스크립터에서 `O_NOFOLLOW` 로 하나씩 열어, 링크를 따라 밖의 파일을 읽지 않는다. 일반 파일이 아니거나 글이 아니거나([domain.md](domain.md) §줄을 세는 법) 4 MiB를 넘는 파일은 빼고, 한 기록은 원문 16 MiB까지만 담는다. 이름이 UTF-8이 아닌 파일(다른 인코딩으로 지은 이름)도 뺀다. 기록은 UTF-8로 쓰므로 그 이름을 적을 수 없다. 접미사를 보지 않는 갈래는 내용이 글인지(UTF-8)로 가리므로, 입력으로 읽힌 바이너리는 들어가지 않는다. 한도가 모자라면 첫째 갈래의 글 파일을 먼저 담고 나머지를 이름 순으로 담는다. 큰 `.pgf` 그림이 본문 `.tex` 를 밀어내지 않게 하기 위해서다.
- **참고문헌.** 그 빌드의 `.fls` 가 메인 파일의 `.bbl` 을 읽었다고 적었으면 그 `.bbl` 을 `.aux`·`.fls` 와 함께 쪽 폴더에 복사한다. pick이 드래그한 쪽의 항목을 그 빌드의 글로 가리기 위해서다([domain.md](domain.md) §참고문헌 항목). bibtex를 다시 돌리지 않은 빌드도 앞의 `.bbl` 을 읽었으면 둔다. 읽을 때는 `.aux` 와 같이 링크를 따르지 않고 4 MiB까지만 받는다. 항목을 찾을 `.bib` 는 `recipe.json` 에 적힌, 그 빌드가 읽은 원고 안의 파일이다. `.fls` 가 없는 빌드(recorder를 끈 문서)와 이전 판이 만든 빌드에는 없다. 수명은 쪽 폴더와 같다.
- **수명.** 쪽을 다 그린 뒤 폴더 이름을 붙이기 전에 `recipe.json` 과 함께 쓴다. 폴더와 한 번에 공개되고, 가볍게 남길 때 남으며, 폴더와 함께 지워진다. 원고 글은 그 폴더의 PDF에 이미 들어 있으므로 새로 드러나는 것은 없다. 이 파일은 HTTP로 내주지 않는다.
- **없을 때.** `inputs`가 없거나 형식이 잘못된 기록에서도 `files`의 줄은 읽는다. 이 경우 정방향 조회는 빌드 사본의 정규 경로를 쓴다. 이전 판도 형식 1의 `files`를 읽고 모르는 필드는 건너뛴다. 이 규칙 이전에 만든 빌드, 변경 없는 재빌드로 화면에 남은 옛 빌드, 기록에 그 파일이 없는 경우, 읽을 수 없는 기록(링크, 33 MiB 초과, 모양이 다른 JSON)은 모두 기록이 없는 것이다. 그 pick은 SyncTeX의 번호를 그대로 쓰고 낡은 PDF 경고를 붙인다. 그림 pick은 지도의 번호를 그대로 쓴다. 보기 전용 문서·Markdown·텍스트 문서는 줄 번호를 빌드에서 받지 않으므로 기록도 없다.
- **그림 기록의 한계.** 지도에는 스크립트의 내용을 가리키는 값이 없어서, 기록이 지도를 렌더한 그 스크립트인지 Limn은 확인할 수 없다. 렌더와 가져오기 사이(감시 간격 3초, 또는 서버가 꺼져 있던 동안)에 스크립트가 고쳐졌으면 기록은 고친 뒤의 줄이다. 이때 답은 이 규칙이 없을 때와 같고, 그 뒤의 수정만 따라간다. 지도의 줄 범위가 기록의 길이를 넘으면 기록이 그 스크립트가 아닌 것이 드러난 경우라, 그 요소는 줄을 주지 않는다.

실행 정본은 [`builds/built_source.py`](../../src/limn/builds/built_source.py)(기록을 모으고 읽는다), [`platform/synctex.py`](../../src/limn/platform/synctex.py)의 `synctex_inputs`(TeX가 기록한 입력 이름을 읽는다), [`builds/run_reads.py`](../../src/limn/builds/run_reads.py)의 `sources_read`·`synctex_named`(LaTeX 빌드가 담을 파일 목록), [`builds/figure.py`](../../src/limn/builds/figure.py)의 `map_scripts`·`source_record`(그림 가져오기가 담을 스크립트)다. 핀 쪽은 빌드의 답 `Publication.built_lines` 로만 이 줄을 받는다.

## 따뜻한 LaTeX와 변경 없는 재빌드

빌드 시간의 나머지 절반은 매번 처음부터 도는 LaTeX다. 그래서 사본은 latexmk의 부산물을 빌드 사이에 남기고, 원고가 화면 빌드와 같으면 아무것도 돌리지 않는다. 판단은 순수 [`builds/warm.py`](../../src/limn/builds/warm.py)가, 파일 일은 `latex_build.compile_tex` 가 맡는다.

부산물은 언제 지워도 다음 빌드가 처음부터 다시 만드는 캐시다.

### 남기는 부산물

- 사본은 메인 파일의 부산물과 PDF를 남긴다. 부산물은 latexmk를 돌리는 폴더의 `<main>` 에 `.aux`·`.bbl`·`.bcf`·`.blg`·`.fdb_latexmk`·`.fls`·`.idx`·`.ilg`·`.ind`·`.lof`·`.log`·`.lot`·`.nav`·`.out`·`.run.xml`·`.snm`·`.spl`·`.toc`·`.vrb`·`.xdv`·`.dvi`·`.ps` 를 붙인 이름이다(`warm.kept_paths`). 복사(`copy_manuscript`)는 이 경로를 rsync에 고정 제외로 넘기므로 지우지도 덮지도 않는다. rsync가 없을 때의 복사도 이 경로를 비워 두고 나머지만 새로 복사한다. 그래서 latexmk는 바뀐 단계만 돈다. 한 문단을 고치면 pdflatex가 한 번 돈다.
- `\include` 로 나눈 책은 장마다 `.aux` 가 있고, 상호 참조와 목차 줄은 거기에 있다. 사본의 `<main>.aux` 가 이름을 대는 장의 `.aux` 도 남긴다(`latex_build._chapter_aux`, 1,000개까지). 지우면 한 단어를 고쳐도 pdflatex가 세 번 넘게 돈다. 원고에 그 장의 `.tex` 가 없거나 그 `.aux` 가 원고에 들어 있으면 남기지 않는다. 부산물을 지울 때 함께 지운다. 목차 번호를 위해 빌드는 모든 장의 목차 줄을 책의 순서로 모아 쪽 폴더에 `contents.txt` 로 둔다(`warm.contents`, 4 MiB까지). `\includeonly` 로 뺀 장의 번호와 쪽은 LaTeX이 정한 대로 남은 `.aux` 에서 온다.
- 원고에 커밋된 같은 이름의 PDF(`<main>.pdf`)는 사본으로 오지 않는다. 그래서 빌드가 쓴 PDF를 덮지 못한다.
- 메인 파일 폴더에 부산물 이름의 파일이 원고로 들어 있으면(arXiv용 `main.bbl` 등) 아무것도 남기지 않는다. 그 파일은 다른 원고 파일과 같이 사본으로 복사되어 쓰이고, 빌드는 매번 처음부터 돈다. 복사가 원고에 없는 파일을 이미 모두 지웠으므로, 빌드 방식이 바뀌어도(§빌드 방식이 바뀌면 처음부터) 복사 뒤에 부산물을 지우지 않는다. 지우면 원고의 그 파일이 사라진다.
- 복사는 `rsync -a --checksum --delete` 다. 사본을 빌드 사이에 남기므로 크기와 mtime(초)이 같은 편집, 곧 직전 복사와 같은 초에 한 글자를 바꾼 편집도 내용으로 가려 사본에 넣는다. rsync는 심볼릭 링크를 적힌 글 그대로 복사한다. 그래서 원고 안을 가리키는 상대 링크는 사본의 파일로 이어지고, 원고 밖을 가리키는 상대 링크(`figs -> ../results/figs`)는 사본에서 끊긴다. 원본 자리로 이어 주면 `\include` 의 `.aux` 나 변환한 그림을 LaTeX가 저자의 폴더에 쓰기 때문이다. 절대 경로로 적은 링크는 그대로 원본에 닿으므로 그런 파일이 그 폴더에 생길 수 있다. rsync가 없을 때의 복사(`copytree`)도 원고 안에서 원고 안으로 이어지는 상대 링크는 링크로 둔다. 두 이름으로 읽는 파일이 사본에서도 한 파일이어야 어느 이름으로 찍힌 자리든 표시를 찾기 때문이다. 다른 링크는 그것이 가리키는 파일과 폴더의 내용을 사본에 넣고, 끊긴 링크가 있으면 사본을 만들지 못해 빌드가 실패한다. 원고가 읽는 파일은 원고 폴더 안에 둔다.
- 사본의 폴더와 파일은 원고의 권한과 관계없이 서버 계정이 쓸 수 있다(`manuscript_copy_service._own_copy`). 읽기 전용으로 둔 원고에서도 LaTeX이 `.aux` 를 쓰고, BibTeX이 커밋된 `.bbl` 을 고쳐 쓰고, 다음 복사가 없어진 파일을 지울 수 있게 하기 위해서다. 원고의 권한은 바꾸지 않으며, 링크가 이르는 파일의 권한도 바꾸지 않는다.
- 복사는 서버와 함께 끝난다(`manuscript_copy_service._run_rsync`). 서버가 멈춘 뒤에도 남아 있으면 다음 서버가 컴파일하는 사본에 옛 원고를 계속 써 넣기 때문이다. 한 번의 복사에는 300초(`COPY_TIMEOUT_S`)를 준다. 넘기면 빌드는 실패하고, 로그는 이 한도와 함께 원고가 쓰지 않는 큰 파일을 원고 폴더 밖으로 옮기라고 말한다.
- 목록에 오른 파일이 복사할 차례에 없어진 것은 복사의 실패가 아니다(rsync의 종료 코드 24). 편집기가 저장하며 파일을 바꿔 놓거나 사람의 git이 `.git` 을 정리할 때 생긴다. 이때는 복사를 처음부터 다시 해서 그 자리에 온 파일을 넣는다. 모두 세 번(`manuscript_copy_service.COPY_ATTEMPTS`)까지 한다. 마지막에도 `.git` 안의 파일만 없어졌으면 원고는 온전하므로 그 사본으로 빌드한다. 원고 파일이 끝까지 없어지면 `CopyFailed` 다. rsync의 다른 종료 코드는 다시 하지 않고 `CopyFailed` 다.
- 화면 빌드가 읽은 입력의 다이제스트가 바뀌거나, 그 빌드의 읽은 파일을 알 수 없으면 latexmk에 `-g` 를 넘겨 규칙을 실행한다. latexmk는 파일 크기와 초 단위 mtime이 그대로면 내용 비교를 생략할 수 있어서, 복사만 정확해도 옛 PDF가 남을 수 있기 때문이다. recorder를 껐거나 원고에 딸려 온 옛 `.fls` 를 신뢰하지 못하는 경우도 같은 보정이 필요하다. 빌드 사본에 `<main>.synctex.gz` 가 없을 때도 `-g` 를 넘긴다. latexmk는 SyncTeX 파일을 따지지 않아 사본이 최신이라고 보고, 그 빌드는 `no_synctex` 로 끝나기 때문이다. `-g` 는 `.aux`·`.bbl` 같은 부산물을 지우지 않는다. 한 단어 편집은 남은 `.aux` 로 pdflatex 한 번에 끝나고, 읽은 입력이 그대로인 채 dpi만 바뀐 재빌드는 이 옵션 없이 남은 PDF를 다시 그린다.
- 강제 재빌드(`POST /api/rebuild?force=1`)는 시작 전에 부산물과 PDF·SyncTeX를 지운다. `ok` 로 끝나지 않은 빌드(`ok_errors`·`fail`)와 예상 밖 예외로 죽은 빌드도 끝난 뒤 지운다. 다음 빌드는 처음부터 돈다. 그래서 옛 `.aux`·`.bbl` 이 실패한 빌드를 넘어 남지 않는다.
- 빌드 방식이 바뀐 빌드도 latexmk를 돌리기 전에 지운다(§빌드 방식이 바뀌면 처음부터). 화면 빌드가 읽은 글이 메인 파일과 같은 이름의 그림을 부르는 빌드(`main.tex` 의 `\includegraphics{main}`)도 그렇다. TeX은 메인 파일 곁을 먼저 찾으므로 남겨 둔 지난 PDF를 그림으로 읽는다.

파일이 이번 실행에서 쓰였는지는 실행 전후의 (mtime_ns, 크기, inode)로 가른다. 직전 빌드의 1초 안에 실패한 빌드가 남은 PDF를 새 PDF로 내놓지 않게 하기 위해서다.

latexmk가 아무것도 컴파일하지 않아도 빌드가 남은 파일로 쪽을 그려야 할 때가 있다. dpi만 바꾼 재빌드가 이런 경우다. 이때 사본에 남은 PDF·SyncTeX·`.aux` 를 이번 빌드의 것으로 믿는 조건은 아래가 **모두** 맞을 때뿐이다(`warm.vouched`).

1. 부산물을 남긴 사본이고, latexmk가 종료 코드 0으로 끝났고, 시간 초과가 아니다.
2. 이번 실행이 PDF를 쓰지 않았다. 실행 전에 있던 PDF의 (mtime_ns, 크기, inode)가 그대로다.
3. latexmk 출력의 마지막 `Latexmk: All targets (X) are up-to-date` 줄의 `X` 가 `<main>.pdf` 이거나, 그것과 그리로 가는 중간 파일(`<main>.xdv`·`<main>.dvi`·`<main>.ps`)뿐이다(`warm.main_targets`). XeLaTeX 길은 `main.xdv main.pdf` 를 적는다. 길마다 적는 목록(`main.pdf`, `main.xdv main.pdf`, `main.dvi main.pdf`, `main.dvi main.ps main.pdf`)과 정확히 같아야 한다. 줄은 이름을 따옴표로 감싸지 않으므로, 중간 파일이 있는 목록이면 그 파일이 폴더에 있어야 하고 `X` 전체가 한 파일의 이름이 아니어야 한다. `-jobname` 이 `main.xdv main` 이면 PDF 하나를 같은 줄로 적기 때문이다. latexmk 4.90은 넘겨주는 파일을 `main.pdf, main.synctex.gz` 로 적으며 이것도 받는다.

아무 규칙도 돌리지 않은 실행의 줄이 이 가운데 어느 것도 아니면(latexmk 4.67은 `X` 를 비운다) `-g` 로 한 번 더 돌린다. 그러면 PDF는 이번 실행이 쓴 것이거나 없다.

latexmk 4.87은 오류 없이 끝난 모든 실행 뒤에 이 줄을 찍는다. 컴파일한 실행도 그렇다. 그래서 줄만으로는 아무것도 증명하지 않고, 2가 있어야 한다. 원고 rc 의 `$out_dir`·`$aux_dir`·`$jobname` 은 `-e` 코드가 비우므로 그 빌드는 그대로 된다. 3은 그 코드를 지나 출력을 옮기는 설정을 잡는다. 원고 rc 가 `@ARGV` 끝에 붙인 `-outdir`·`-jobname` 스위치, 원고에 rc 가 없을 때 기계·사용자 rc 의 `$out_dir` 이 그렇다. 이런 설정이면 latexmk의 대상이 다른 이름이고, 사본의 `<main>.pdf` 는 latexmk가 만든 PDF가 아니다. 이때 빌드는 `no_pdf` 로 실패하고 화면은 이전 쪽 그대로다. 기계·사용자 rc 가 `$aux_dir` 만 둔 설정은 대상이 여전히 `<main>.pdf` 라 3이 잡지 못한다. 그래도 안전하다. 그 폴더는 원고에 없으므로 사본 복사(`rsync --delete`)가 빌드마다 지우고, 그 안의 `.fdb_latexmk` 가 사라진 latexmk는 매번 PDF를 다시 쓴다. 그러면 2가 맞지 않는다.

조건이 맞아도 사본에 남은 `.fls` 는 그 바이트가 화면 빌드의 쪽 폴더에 있는 `.fls` 와 같을 때만 이번 빌드의 것으로 둔다. 다르면(recorder를 껐거나, 원고에 딸려 온 옛 `main.fls`) `.fls` 를 두지 않고, 빌드 방식 파일에도 읽은 파일을 적지 않는다. 그러면 다음 재빌드는 변경 없음으로 끝나지 않는다.

### 빌드 방식이 바뀌면 처음부터

latexmk는 원고 파일의 변화만 따진다. latexmkrc, 어떤 프로그램이 도는지, 곁도구의 스타일 파일은 보지 않는다. 그래서 이런 것이 바뀐 사본을 그대로 넘기면 latexmk는 대상이 최신이라고 보고 옛 PDF를 둔다. 예를 들어 latexmkrc에 `$pdflatex = 'xelatex %O %S';` 를 넣으면 옛 pdfTeX PDF가, makeindex 스타일(`-s style.ist`)을 고치면 옛 색인이 남는다.

빌드는 latexmk를 돌리기 전에 빌드 방식 다이제스트(`warm.cold_digest`)를 지금 상태로 잰다. 화면 빌드의 `recipe.json` 에 적힌 값과 다르거나, 화면 빌드에 `recipe.json` 이 없으면 부산물을 지우고 처음부터 돈다. 다이제스트에 넣는 값은 다음과 같다.

- **원본 경로.** 등록한 빌드 루트와 메인 파일의 경로를 함께 센다. latexmk는 문서 키마다 한 자리에 두는 사본만 읽으므로, 서로 다른 폴더의 같은 이름을 구분하려면 사본을 만들기 전의 경로가 필요하다. 다이제스트 32자의 앞 16자가 이 경로의 해시이고, 뒤 16자가 아래 값들의 다이제스트다(`source_parse.bind_registration`). 그래서 도구나 latexmkrc가 바뀌어 다이제스트가 달라져도 앞 절반으로 같은 원고의 빌드인지 알 수 있다(§기동 때 지금 빌드 등록). 경로 자체는 `recipe.json`에 적지 않는다.
- **latexmkrc.** latexmk 4.87이 실제로 읽는 rc 파일을 latexmk와 같은 규칙으로 고른다(`latexmk_service.rc_paths`). 각 목록에서 처음으로 있는 파일 하나만 읽는다.
  - 시스템 파일: `$LATEXMKRCSYS` 가 있으면 그것만 본다(상대 경로는 latexmk 를 돌리는 폴더 기준). 없으면 `LatexMk`, 그다음 `latexmkrc` 의 순서로 `/etc`, `/opt/local/share/latexmk`, `/usr/local/share/latexmk`, `/usr/local/lib/latexmk` 를 차례로 본다.
  - 사용자 파일: `$XDG_CONFIG_HOME/latexmk/latexmkrc`, 그다음 `~/.latexmkrc` 다. 홈은 `$HOME`(없으면 `$USERPROFILE`)이고, 둘 다 없으면 사용자 파일을 읽지 않는다. `$XDG_CONFIG_HOME` 이 비어 있거나 `0` 이면 첫 후보가 없고(Perl 이 거짓으로 읽는 값이다), 아예 없으면 `~/.config` 폴더가 있을 때만 그것을 쓴다.
  - 프로젝트 파일: latexmk를 돌리는 폴더의 `.latexmkrc`, 그다음 `latexmkrc` 다. 사본이 그대로 두므로 빌드 루트에서도 같은 규칙으로 하나를 고른다.

  고른 파일의 경로가 다이제스트에 든다. 그래서 앞 순위의 파일이 새로 생겨도 바뀐 것이다. 원고 rc 가 있으면 그 빌드가 거치는 Limn의 rc(`builds/limn_latexmkrc.pl`)도 내용으로 센다. 내용은 1 MiB 이하의 일반 파일일 때만 읽고, 그 내용을 센다. 심볼릭 링크는 따라가지 않고, 장치·FIFO도 읽지 않는다. 이런 파일은 종류, 링크 대상, stat 결과로 센다. `/dev/zero` 를 가리키는 rc가 빌드를 멈추게 하지 않는다. 도구 이름(아래)도 읽은 일반 파일에서만 찾는다. latexmk 스위치가 예전부터 쓰던 `-pdf -synctex=1 -interaction=nonstopmode` 그대로가 아니면(엔진 줄의 `-pdfxe`·`-pdflua`, 원고 rc 의 `-e` 코드, 뒤에 붙는 스위치가 바뀐 판) 그 스위치도 다이제스트에 든다(`latexmk_service.PLAIN_SWITCHES`). latexmk 의 데이터베이스는 스위치를 기억하지 않아 다른 스위치로 만든 대상을 최신으로 보기 때문이다. 기본 스위치는 다이제스트에서 뺀다.
- **도구.** `latexmk` 와 rc가 정한 `$pdflatex`·`$bibtex`·`$biber`·`$makeindex` 의 프로그램(원고에 rc 가 있거나 엔진 줄이 XeLaTeX·LuaLaTeX 를 고르면 다른 엔진 길의 `$lualatex`·`$xelatex`·`$xdvipdfmx`·`$latex`·`$dvipdf`·`$dvips`·`$ps2pdf` 도)(기본은 같은 이름, 따옴표로 둘러싼 단순 대입의 첫 낱말만 읽는다, `warm.tool_names`)을 PATH로 찾아 실제 경로(`os.path.realpath`)와 그 파일의 mtime_ns·크기를 센다. 새 해의 TeX Live를 옛것 옆에 깔고 PATH를 바꾸면 경로가 달라진다. 제자리 업데이트로 프로그램이 바뀌어도 크기나 mtime이 달라진다.
- **곁도구의 스타일 파일.** makeindex의 `.ilg`(`Scanning style file …`)와 bibtex의 `.blg`(`The style file: …`)가 적은 스타일 파일(`warm.log_styles`)이다. latexmk를 돌리는 폴더 기준으로 찾아 있는 파일만, 사본 안이면 내용으로, 밖이면 mtime·크기로 센다. 이름만 적혀 TeX 배포판에서 찾은 `.bst` 는 `.fdb_latexmk` 의 bibtex 원본으로 이미 비교된다. 사본 안의 파일이라도 그 빌드가 읽은 파일 목록(`.fdb_latexmk` 원본 포함)에 있으면 뺀다. latexmk가 스스로 따라가므로 원고에 든 `.bst` 를 고쳐도 사본은 따뜻하다. `.ilg`·`.blg` 는 1 MiB 이하의 일반 파일일 때만 읽고(링크는 따라가지 않는다), 줄 단위로 훑는다. 정규식을 쓰지 않으므로 긴 줄에도 시간이 선형이다.

이 다이제스트는 빌드가 끝날 때 `recipe.json` 의 `cold` 와 스타일 파일 목록 `styles` 로 남는다. `.fls` 가 없는 빌드(recorder를 끈 문서)도 이 값은 남긴다. 그래서 그런 문서도 `.tex` 만 고치면 따뜻하게 돈다. 다만 읽은 파일을 모르므로 변경 없음으로 끝나지는 않는다. 변경 없는 재빌드도 이 값이 같아야 한다. 한 문단을 고친 것처럼 원고만 바뀌면 다이제스트는 그대로이고 사본은 따뜻하다.

### 변경 없는 재빌드

재빌드(동기·비동기, 원격 main 감시와 기동 빌드 포함)는 사본을 만든 뒤 화면 빌드가 읽은 것이 그대로인지 본다. 아래가 모두 맞으면 latexmk를 돌리지 않고 `BuildUnchanged` 로 끝난다.

- 강제 재빌드가 아니다.
- 화면 빌드의 쪽 폴더에 쪽 PNG가 있고, `<main>.pdf` 와 `<main>.synctex.gz` 가 모두 일반 파일이다. PDF나 SyncTeX가 없거나 링크이면 다시 빌드해서 쪽과 함께 공개한다.
- 화면 빌드의 쪽 폴더에 `.fls` 가 있고, 빌드 방식 파일 `recipe.json` 이 읽은 파일을 적고 있다. 어느 하나라도 없으면(recorder를 끈 빌드, 이 규칙 이전의 빌드, 업그레이드 뒤 첫 재빌드) 그 빌드가 무엇을 읽었는지 모르므로 늘 빌드한다.
- 화면 빌드가 읽었을 파일이 새로 생기지 않았다(아래).
- `recipe.json` 이 지금도 맞는다(`warm.recipe_matches`). 이 파일에는 쪽 dpi, 메인 파일 경로, latexmk 스위치, 그 빌드가 읽은 파일 목록, 빌드가 끝날 때 잰 두 다이제스트가 들어 있다. 하나는 위의 빌드 방식 다이제스트(`cold`)다. 다른 하나는 읽은 파일의 다이제스트(`digest`)다. 재빌드는 같은 목록으로 둘을 지금 다시 재서 비교한다. 읽은 파일의 다이제스트는 두 묶음이다.
  - 사본 안에서 읽은 파일. 내용을 비교한다. 목록은 그 빌드의 `.fls` 가 읽었다고 적은 파일(`warm.fls_reads`, 같은 `.fls` 가 쓴 `OUTPUT` 파일은 뺀다)에 `.fdb_latexmk` 가 적은 각 규칙의 원본(`warm.fdb_sources`)을 더한 것이다. `.fdb_latexmk` 가 bibtex·biber·makeindex가 읽은 `.bib`·`.bst`·`.ist` 를 알려 준다. 이 파일들은 `.fls` 에 없고, `out/` 아래의 `.bib` 은 지문에도 없다. 확장자를 가리지 않으므로 `\input` 한 파일, pgfplots가 읽는 `.csv`·`.dat` 도 든다. latexmk를 돌리기 직전에 상태 폴더의 파일 시스템 시계를 읽어 두고(`run_reads.run_mark`), 그 뒤에 쓰인 사본의 파일은 세지 않는다. latexmk나 도구가 사본에서 만든 파일(epstopdf 변환본, `\include` 한 장의 `.aux`)은 원고가 아니고 빌드마다 새로 만들어지기 때문이다.
  - 사본 밖에서 읽은 파일(TeX 배포판의 `.cls`·`.sty`·글꼴·서식 파일, `TEXINPUTS` 로 찾은 패키지). mtime_ns와 크기를 비교한다. 읽지 않고 stat만 하므로 수백 개여도 몇 밀리초다. TeX 배포판을 업데이트하면 다시 빌드한다. 심볼릭 링크로 이어진 원고 밖의 파일도 사본을 거치지 않고 제자리에서 읽힌다. 서버가 따라가는 것은 원고가 가진 링크뿐이다. 빌드가 사본에 만든 링크가 사본 밖을 가리키면 그 파일은 열지 않고 밖의 파일처럼 stat만 비교한다(`run_reads._links_as_the_manuscript`). latexmk가 도는 동안 그런 파일이 저장됐으면 어느 쪽 글이 인쇄됐는지 알 수 없으므로, 다이제스트에 맞을 수 없는 값을 적어 다음 재빌드가 다시 빌드하게 한다(TeX이 스스로 채우는 `texmf-var` 는 뺀다).
- 마지막으로 끝난 빌드가 `ok` 이고, 그 빌드가 화면 빌드다. `ok_errors`·`fail` 뒤에는 늘 빌드한다.

**이 문서가 읽지 않는 파일은 재빌드를 부르지 않는다.** 한 폴더에 국문본과 영문본이 있을 때 영문본의 절을 고치거나 메모를 더해도 국문본의 재빌드는 latexmk를 돌리지 않는다. 지문은 폴더의 `.tex` 를 모두 세므로 판단에 쓰지 않는다. 같은 쪽을 새로 공개하면 열린 탭마다 문서가 바뀌었다고 말하게 된다.

**없어서 읽지 못한 파일을 찾는다.** `.fls` 는 연 파일만 적고, 찾았는데 없던 파일은 적지 않는다. 그런 파일이 생기면 다음 빌드는 그것을 읽는다. `\IfFileExists` 가 묻는 파일, `\graphicspath` 의 앞 폴더에 놓인 그림, `pic.png` 보다 먼저 찾는 `pic.pdf`, TeX 배포판의 패키지를 대신하는 같은 이름의 `.sty` 가 그렇다. latexmk도 이런 파일을 몰라 사본이 최신이라고 답한다.

- 화면 빌드가 읽은 글(`.tex`·`.sty`·`.cls` 등)에서 명령이 부르는 이름을 모으고, TeX이 찾는 순서로 펼쳐 읽은 파일보다 앞선 자리를 구한다(순수 [`platform/tex_names.py`](../../src/limn/platform/tex_names.py)). 명령과 이름 사이의 옵션에 매크로나 중괄호가 들어 있어도(`\includegraphics[width=0.5\textwidth]{fig}`) 이름을 찾는다. 그림 확장자의 차례는 `\DeclareGraphicsExtensions` 를 따른다. 뺄 것은 메인 파일 곁의 산출물 이름뿐이고, 다른 폴더의 같은 이름은 그림이다. 매크로가 이어 붙인 이름은 찾지 못한다. 찾을 자리가 50만 개(`tex_names.SOUGHT_MAX`)를 넘으면 모르는 것으로 본다. 재빌드는 늘 빌드하고, 낡음은 읽은 파일이 그대로면 시각으로 가른다.
- 빌드는 그 자리에 있었지만 `.fls` 가 읽었다고 하지 않은 파일의 경로·크기·mtime(초)을 `recipe.json` 의 `unread` 로 남긴다. latexmk를 시작한 뒤에 쓰인 파일은 빌드가 만든 것이므로 뺀다. 재빌드는 복사한 뒤 그 자리들을 보아, 읽지도 적히지도 않은 파일이 있으면 빌드하고 latexmk에 `-g` 를 준다(`run_reads.new_files`). 지난 사본과는 맞대지 않는다. 쪽을 만들지 못하고 끝난 빌드의 사본에는 화면의 쪽이 보지 못한 파일이 이미 들어 있기 때문이다. `unread` 가 없는 옛 쪽은 늘 빌드한다. 출처: [ADR-0136](../adr/0136-a-build-records-what-it-found-unread.md). TeX이 직접 읽지 않는 확장자는 있던 파일이 달라져도 그렇게 한다. 원고가 부른 프로그램이 읽었을 수 있기 때문이다.

변경 없는 재빌드는 latexmk도 쪽 그리기도 하지 않는다. 새 쪽 폴더, `build_seq`, 이력 항목, 이력의 `last` 를 만들지 않는다. 하는 일은 셋이다.

- 화면 빌드 이력 항목의 `src_mtime` 과 `built_src_mtime.txt` 를 이번에 잰 원고 mtime으로 옮긴다. 내용이 같으므로 화면 빌드가 지금 원고를 나타낸다. mtime만 바뀐 원고의 "원고 수정됨" 배지가 이것으로 꺼진다.
- `head.txt` 를 이번 재빌드가 사본을 만들기 직전에 읽은 커밋(체크아웃한 커밋)으로 쓴다. 원고 밖 파일만 바꾼 커밋을 fast-forward 했을 때 원격 main 감시가 그 커밋을 반영한 것으로 본다.
- 빌드 상태를 `state:"ok"`, `unchanged:true` 로 둔다. `phase`·`start_ts` 는 비우고, `last_s` 와 `last` 는 마지막으로 센 빌드의 값 그대로다. 다음 빌드가 시작하면 `unchanged` 는 빠진다.

뷰어는 이 탭이 누른 재빌드가 같은 `build_seq` 에서 `unchanged:true` 로 끝나면 "변경 없음"을 한 번 알리고 화면은 바꾸지 않는다. 모든 대역에서 상태 줄의 항목이고(데스크톱은 상태 칩 아래 줄) 6초 동안 보인다([viewer.md](viewer.md) §모바일 레이아웃, §알림 자리). 그 [그래도 빌드]는 `POST /api/rebuild?async=1&force=1` 을 보낸다. 늘 보이는 강제 빌드 버튼은 두지 않는다. 다른 탭과 에이전트의 변경 없는 재빌드는 알리지 않는다. 바뀐 것이 없기 때문이다.

`recipe.json` 은 `builds.json` 이 아니라 쪽 폴더에 `.fls` 와 함께 둔다. 쪽을 다 그린 뒤 폴더 이름을 붙이기 전에 써서 폴더와 함께 한 번에 공개되고, 폴더와 함께 지워진다. `.fls` 를 두지 않는 빌드는 이 파일에 읽은 파일을 적지 않고(`digest` 가 `null`) 빌드 방식 다이제스트만 남긴다. 그래서 `builds.json` 에는 새 필드가 없고, 옛 Limn으로 되돌려도 모르는 파일이 하나 남을 뿐이다. 이 파일이 없는 화면 빌드(업그레이드 직후)는 변경 없음으로 끝나지 않는다.

TeX 패키지를 제자리에서 업데이트한 경우(같은 경로의 `.sty` 를 덮어쓴 경우)는 사본 밖 파일의 mtime·크기 비교가 잡는다. 그래서 변경 없음으로 끝나지 않고 빌드하며, latexmk도 `.fdb_latexmk` 의 체크섬으로 그 변화를 알아본다.

그 밖의 것은 `POST /api/rebuild?force=1`(뷰어에서는 변경 없음 답의 [그래도 빌드])로 처음부터 빌드한다. 매크로가 이어 붙인 이름의 파일이 새로 생긴 경우가 그렇다. 셸 탈출(`\write18`)로 돈 외부 프로그램이나 위 네 변수 밖의 latexmk 규칙이 읽었는데 원고의 글에 이름이 없는 파일도 그렇다. 이런 파일은 `.fls` 에도 `.fdb_latexmk` 에도 없을 수 있다.

## 비동기 재빌드

동기 `/api/rebuild` 는 수십 초 동안 요청을 묶는다. `POST /api/rebuild?async=1` 은 빌드 잠금을 얻고 진행 상태를 준비해 데몬 스레드를 시작하면 `202 {"state":"running"}` 을 돌려준다. 잠금과 판정 로직은 동기 경로와 완전히 같다. 이미 도는 중이면 `409` 다. 상태 준비나 스레드 시작이 실패하면 잠금을 풀고 `running` 을 남기지 않는다. 실행 중 스레드가 예상 밖으로 끝나거나 실패 기록까지 실패해도 메모리의 빌드 상태는 `fail` 로 돌아간다.

### 끝난 빌드 세기 (`build_seq`)

끝난 빌드는 `build_seq` 로 센다. 서버가 빌드마다 1씩 올리는 수이고, 재기동 뒤에도 이어진다.

- 뷰어는 자기가 처리한 seq를 기억한다. 라이트 meta의 `build_seq` 가 그와 다르면 상세를 받는다. 그래서 5초 폴링 틈새에 시작부터 끝까지 끝나 `running` 을 한 번도 못 본 빌드도 알아챈다.
- 완료 처리(화면 교체, 상태 줄의 완료 메시지 또는 오류 패널)는 seq 하나당 한 번이다. 문서로 돌아올 때 받은 meta의 `build_seq`가 이 탭이 처리한 수보다 작으면(이 브라우저의 옛 사본, 빌드 이력을 잃은 서버) 어느 빌드까지 처리했는지 알 수 없으므로, 다음 폴링이 서버의 마지막 빌드를 한 번 더 처리한다(`processNextBuild`).
- 화면의 meta가 그 빌드의 것(`build_seq` 가 같다)이 된 뒤에만 처리한 것으로 적고 끝을 알린다(`pollBuildOnce`). 새 meta를 받는 요청이 끊기거나 이 브라우저가 가진 옛 사본이 답하면 처리하지 않은 채로 둔다. 상태 줄에는 읽기 실패만 남고, 다음 라이트 폴링이 다시 받는다. 요청은 폴링 한 번에 하나라 실패가 이어져도 몰리지 않고, 연결이 끊긴 동안에는 라이트 폴링부터 답이 없어 보내지 않는다. 실패한 빌드의 오류 패널도 이때 함께 기다린다.
- 견주는 것은 크기가 아니라 같은지다. 빌드 이력을 잃은 서버는 1부터 다시 세므로, 작은 수가 옛 빌드라는 뜻은 아니다.
- `GET /api/build` 조회는 **단일 비행**이다. 1초 타이머, `visibilitychange`, `focus`, 라이트 폴링이 한꺼번에 불러도 요청은 하나만 나간다. 겹친 조회가 같은 완료를 중복 처리하지 않게 하기 위해서다. 8초(`API_WAIT.READ`) 안에 답이 없는 조회는 끊는다. 답이 오지 않는 연결에 갇힌 조회 하나가 다음 조회와 [재빌드]를 막지 않게 하려는 것이다.
- 새로 연 탭은 마지막 빌드가 `ok_errors`·`fail` 이면 오류 패널을 연다.

### 진행 폴링

진행 상황은 `GET /api/build` 를 1초마다 폴링해서 본다. 단 **실제로 빌드가 도는 동안만** 돈다. 1초 폴러는 다음 세 경우에만 켜진다.

1. 이 탭에서 재빌드를 눌렀을 때(데스크톱 도구 줄의 [PDF 재빌드], 상태 줄의 [재빌드], [⋯]의 `PDF 재빌드` 행)
2. 5초 라이트 meta 폴링이 `build.state==='running'` 을 봤을 때. 다른 세션이나 에이전트가 `curl` 로 시작한 빌드다.
3. 부팅 때 이미 도는 빌드가 있는지 한 번 확인할 때

`state` 가 더 이상 `running` 이 아니면 폴러는 스스로 멈춘다. 탭이 숨어 있으면 폴링 요청 자체를 보내지 않고, 포커스나 `visibilitychange` 로 다시 켠다.

`GET /api/build` 응답의 진행 필드는 다음과 같다.

- `phase` 는 `pull`(업스트림 당겨오는 중, `--git-pull` 일 때만) → `copy`(원고 사본을 만드는 중) → `latex`(latexmk) → `render`(pdftoppm) 순서다. 변경 없는 재빌드는 `copy` 에서 끝난다. 그림 문서의 빌드 명령이 도는 동안은 `figure_build` 이고, 이어지는 가져오기는 `render` 다. 뷰어는 이름을 모르는 단계를 `재빌드 중` 으로 보인다.
- `progress` 는 셀 수 있는 일의 진행이다. 셀 수 있는 일은 쪽 그리기 하나뿐이다(§쪽 교체). `pdfinfo` 가 쪽 수를 세면 `{done: 0, total: N}` 이 되고, 쪽 하나의 PNG를 다 쓸 때마다 `done` 이 1씩 는다. 쪽은 `pdftoppm` 여럿이 동시에 그려 순서 없이 끝나지만, `done` 은 쪽 번호가 아니라 끝난 쪽의 수라 줄지 않는다. `N/N` 뒤에는 PDF 사본을 두고 폴더 이름을 붙이는 짧은 마무리만 남는다. 쪽을 못 그려 실패하면 `N` 에 닿지 않고 끝난다. 그 밖에는 `null` 이다. `pull`·`copy`·`latex` 단계, 쪽 수를 세기 전, 끝난 빌드다. TeX 단계에 퍼센트를 만들지 않는 것은 latexmk가 pdflatex·bibtex를 몇 번 돌릴지 미리 알 수 없어서다. 지난번 걸린 시간으로 채우면 진행이 아니라 예측이 된다. 그래서 그 단계의 막대는 끝을 모르는 막대다. 보기 전용 PDF와 그림 문서의 다시 그리기도 같은 쪽 그리기라 같은 숫자를 준다. 계산은 순수 `document_store.render_progress` 이고, 셈은 `page_drawing_service.draw_pages` 가 쪽마다 알려 빌드 상태에 둔다.
- 뷰어는 단계 이름과 `elapsed_s`, `last_s`가 있으면 지난번 걸린 시간을 보인다. 데스크톱은 진행 칩, 그 밖의 대역은 상태 줄이다([viewer.md](viewer.md) §모바일 레이아웃). 상태 줄의 진행 막대는 `progress` 가 있으면 `done/total` 만큼 차고 글이 `쪽 그리는 중 · 3/9쪽` 이 된다. 없으면(`null`, 또는 이 필드가 없는 옛 서버) 끝을 모르는 막대와 초다. 지난번 시간은 예측이 아니라서 막대를 채우는 데 쓰지 않는다.
- `elapsed_s` 는 지금까지 걸린 시간, `last_s` 는 지난 빌드가 걸린 시간이다. `last_s` 는 진행 중에 참고용으로 쓴다.
- 서버를 다시 띄워도 마지막 빌드 결과(`state`, `errors`, `log_tail`, `seq`, `head`, `pull`)는 `builds.json` 에서 되살린다. 쪽 수(`pages`)는 화면 빌드의 쪽 이미지를 세어 채우고, 마지막 빌드가 실패했으면 끝났을 때와 같이 0이다. 마지막 결과의 개별 필드가 손상됐으면 쓸 수 없는 표시 값만 빈 값으로 두고, 유효한 상태와 순번은 복원한다.
- `builds.json` 을 쓰는 곳(빌드 기록, 변경 없는 재빌드의 기준 시각, 기동 때 화면 빌드 등록)은 쓰기 전에 파일을 다시 읽고 셋을 가른다. 파일이 없으면 빈 이력에서 시작한다. 읽지 못하면(I/O 오류, 권한) 덮어쓰지 않는다. 그 빌드는 이력에 남지 않고 순번만 메모리에서 오르며, 쓰기를 건너뛸 때마다 stderr에 경고한다. 내용이 깨졌으면(UTF-8 JSON 객체가 아님) 읽은 바이트를 그대로 `builds.json.corrupt-<시각>.bak` 에 새로 만들어 보존한 뒤 새 이력을 쓴다. 이름이 겹치면 `-1`, `-2` 를 붙인다. 보존하지 못하면 쓰지 않는다. 기동 때 등록할 화면 빌드가 없으면 쓰지 않으므로 보존도 하지 않는다. 화면과 API는 세 경우 모두 빈 이력을 본다.

### 끝났을 때

- `state` 가 `ok`·`ok_errors`·`fail` 이 되면 뷰어는 동기 경로와 같은 방식으로 제자리 교체를 한다.
- `ok_errors`·`fail` 이면 오류 패널(`#build-err`)이 **자동으로 열린다.** 실패를 알리는 자리가 이 패널이다. 패널을 닫거나 접어도 상태 줄의 실패 항목(compact)과 `빌드 오류 · 다시 보기` 칩(데스크톱)이 다시 여는 길로 남는다. 이 탭이 누른 재빌드가 새 pull 없이 끝났으면 상태 줄에 `PDF 재빌드 완료 · N쪽 · S초`가 6초 남는다([viewer.md](viewer.md) §알림 자리). 그 밖의 새 판(당긴 머지, 다른 세션의 재빌드)은 그 문서가 바뀌었다는 메시지다([viewer.md](viewer.md) §새 소식).
- 패널을 닫아도 다시 여는 길이 남는다. 데스크톱은 상태 칩 줄의 "빌드 오류 · 다시 보기" 칩, 그 밖의 대역은 상태 줄의 `빌드 실패 [보기]`(오류가 있는 성공 빌드는 `LaTeX 오류 N건 [보기]`)다. `SHOWN_BUILD.error` 가 있는 동안, 즉 다음 성공 빌드 전까지 언제든 다시 열 수 있다.
- 실패를 알리는 글은 지금 화면에 무엇이 보이는지도 말한다. 앞 빌드의 PDF가 있으면 이전 PDF를 보는 중이라 하고, 성공한 빌드가 하나도 없는 문서면 아직 PDF가 없다고 한다(`noPdfYet`).
- 다른 사람이 시작한 빌드도 같은 방식으로 잡아낸다. 그래서 페이지를 새로 열었을 때 빌드가 돌고 있으면 진행 표시(데스크톱은 진행 칩, 그 밖의 대역은 상태 줄)가 이어서 보인다.
- 빌드 중(`phase=latex`)에도 pick은 막지 않는다. 대신 응답 `warn` 에 "빌드 중이라 결과가 흔들릴 수 있습니다"를 붙인다.

## 재빌드 전 원격 main 당겨오기 (`--git-pull`)

공저자가 PR을 머지해도 서버 쪽 원고 체크아웃은 저절로 바뀌지 않는다. 그대로 두면 뷰어가 옛 원고를 계속 보여 준다. `--git-pull` 은 이 틈을 메운다.

### 자동 확인

`--git-pull` 을 켜면 기동 직후와 이후 60초마다 원격 main을 확인한다.

- 새 커밋을 fast-forward 하면 각 LaTeX 문서의 PDF 재빌드와, 명령이 밀린 그림 문서의 명령 빌드를 예약한다.
- LaTeX 문서는 현재 커밋과 PDF 기준 커밋이 다르면 기동 때도 재빌드한다. `--no-build` 를 줬어도 그렇다. 빌드 명령이 있는 그림 문서는 화면 쪽의 커밋이 아니라 명령이 마지막으로 돈 커밋과 비교한다(§그림 문서의 빌드 명령의 언제 도는가). 새 커밋이 없는 라운드(`up_to_date`)도 명령이 밀렸으면 돌린다. LaTeX 재빌드의 당기기가 먼저 fast-forward 했을 수 있기 때문이다. 실패한 실행도 그 커밋을 적으므로 실패한 명령을 60초마다 되풀이하지 않는다.
- 뒤처진 문서라도 지금 입력으로 이미 실패했으면 다시 빌드하지 않는다(§실패한 입력).
- 다른 빌드가 진행 중이면 3초 뒤 다시 확인한다.
- 라운드의 fetch가 30초를 넘겨 `fetch_timeout` 으로 끝나면, 감시가 잠금을 쥐지 않은 채 한 번 더 받는다(`sync/run.py` 의 `fetch_ahead`, 한도 10분). 60초 동안 아무것도 오지 않으면(`FETCH_SILENCE_S`, git의 진행 보고로 안다) 끊긴 회선으로 보고 그 전에 그만둔다. 노트북이 다른 네트워크로 옮기거나 잠들었다 깨면 git은 끊긴 줄 모르고 기다리는데, 그동안 감시는 다른 것을 보지 못한다. 느린 회선으로 오는 큰 커밋은 30초 안에 끝나지 않고, git은 받다 만 것을 이어 받지 않아서 이것 없이는 영영 오지 않는다. 30초를 그 자리에서 늘리지 않는 것은 그동안 모든 문서의 빌드가 기다리기 때문이다. 다 받으면 바로 보통 라운드를 돌고, 그 라운드의 fetch는 커밋이 이미 있으므로 곧 끝난다. 받지 못하면 60초 뒤의 라운드부터 되풀이한다. 받는 동안 상태는 `error`(`fetch_timeout`) 그대로다. 그동안 빌드와 닫기는 평소처럼 저마다 당긴다. 두 fetch가 같은 커밋을 함께 받으면 git은 하나만 추적 참조를 쓰게 하고 다른 하나는 실패하는데, 어느 쪽이 실패해도 체크아웃은 온전하고 다음 라운드가 당긴다. 서버를 멈추면 이 fetch도 끝난다.
- 작업 트리가 더럽거나, 분기했거나, 업스트림이 없거나, 원격 오류가 나거나, merge가 다른 까닭으로 실패하면(§pull 단계 5) 상단 상태 칩에 사유를 보이고 이전 PDF를 유지한다. 뷰어가 문구를 모르는 사유는 사유 코드 그대로 보인다.
- 자동 확인은 현재 브랜치가 `main` 이고 업스트림이 원격의 `main` 일 때만 fast-forward 한다. `origin/feature/main` 처럼 이름이 `/main` 으로 끝나는 다른 브랜치나 로컬 브랜치를 따르는 `main` 은 당기지 않는다. 그런 `main` 도 다른 브랜치도 `blocked:not_main` 으로 보인다.
- 보기 전용 PDF 문서와 빌드 명령이 없는 그림 문서는 Git pull 뒤 재빌드 대상이 아니다. 당긴 체크아웃에서 바뀐 그 파일들은 문서의 감시가 몇 초 안에 다시 그리거나 가져온다(§보기 전용 PDF 문서, §그림 문서). 그래서 머지된 그림 변경은 다음 라운드의 fast-forward와 그다음 감시 차례로 화면에 온다. 그런 그림 문서만 있는 인스턴스도 같은 라운드로 당기고, 빌드는 시작하지 않는다. 빌드 명령이 있는 그림 문서는 LaTeX 문서처럼 라운드가 당기는 동안 빌드 잠금을 쥐고, 그 문서가 빌드 중이면 라운드를 미룬다. 상태 `updating` 은 LaTeX 문서와 명령이 있는 그림 문서가 모두 당긴 커밋을 기준으로 쪽을 낸 뒤 `current` 가 되고, 아직 그 커밋에 뒤처진 문서의 마지막 빌드가 실패했으면 `error`(`build_failed`)가 된다. 새것이 없고 아무것도 시작하지 않은 라운드도 같은 규칙으로 판정한다. 그래서 지금 커밋에서 실패한 문서가 있으면, 그 빌드나 명령을 되풀이하지 않아도 다음 라운드들은 `current` 대신 `error`(`build_failed`)를 그대로 보인다(`sync/run.py` 의 `SyncWatch.once`). 에이전트가 그림 핀을 `ref` 와 함께 닫으면 이 라운드를 그 자리에서 한 번 더 돌린다(§그림 문서).
- 당기는 저장소는 `--manuscript` 를 품은 저장소 하나다. 원고 폴더 안에 그림 저장소를 따로 클론했거나 서브모듈로 두었으면 그 저장소는 당기지 않는다.

수동 재빌드(동기·비동기)도 copy 전에 같은 `pull` phase를 돈다.

> **주의**
>
> 서버가 쓰는 원고 체크아웃은 별도로 깨끗하게 유지해야 한다. 그 체크아웃에서 직접 작업하면 `skipped:dirty` 로 pull이 멈춘다.

### 실패한 입력

아무도 청하지 않은 빌드는 같은 입력을 두 번 실패하지 않는다([ADR-0094](../adr/0094-a-failing-input-is-built-once.md)). 원고에서 빌드하는 문서(LaTeX, Typst, HWP, Word)의 규칙이고, 그림 문서의 빌드 명령은 §그림 문서의 빌드 명령을 따른다.

- 빌드가 실패하면 그 입력을 문서마다 하나씩 메모리에 적는다([`failed_input_service.py`](../../src/limn/builds/failed_input_service.py)). 입력은 체크아웃한 커밋, 빌드가 가져간 파일의 이름과 stat, 그 문서를 만드는 도구다.
  - LaTeX의 파일은 사본에 들어가는 모든 파일이다. 빠져서 실패한 파일은 확장자도 이름도 미리 알 수 없기 때문이다. 다른 문서는 스냅샷에 드는 파일만 본다. 파일은 읽기 전에 재므로, 빌드하는 사이의 편집은 새 입력이다.
  - LaTeX의 도구는 rc 파일, latexmk와 rc가 부르는 도구(컨테이너의 TeX면 이미지 id가 적힌 명령), `kpsewhich -all ls-R` 이 알려 준 목록, 실패한 실행이 원고 밖에서 읽은 파일이다. Typst는 `limn-typst`, HWP와 Word는 PATH의 도구와 Limn 이미지의 id다.
- `--git-pull` 의 라운드는 커밋에 뒤처진 문서라도 입력이 그대로면 빌드하지 않는다. 상태는 `error`(`build_failed`)로 남고, 빌드 상태와 로그는 마지막 실패 그대로다.
- 기계 탓인 실패는 다시 한다([`retry_rules.py`](../../src/limn/builds/retry_rules.py)). 시간 초과, 사본 만들기와 쪽 그리기의 실패, 예외로 죽은 빌드, 그리고 컴파일러의 마지막 출력이 디스크·메모리 부족, 강제 종료, 컨테이너 엔진의 부재를 말하는 실패다. 같은 입력이 이렇게 실패할 때마다 간격이 1분에서 두 배씩 늘어 1시간에서 멈춘다.
- 스스로 빌드하는 Typst·HWP·Word 문서는 `--git-pull` 이 없어도 원고 감시가 같은 규칙으로 다시 한다. 도구와 커밋은 60초에 한 번만 본다. Docker에 묻기 때문이다.
- 청한 재빌드는 늘 돈다. 서버를 다시 시작하면 적은 것이 없으므로 한 번 더 빌드한다.
- 한계. 개인 texmf 폴더에 손으로 새로 넣은 파일은 새 입력으로 보지 않는다. 원고 폴더에 쉬지 않고 쓰는 프로그램이 있으면 라운드마다 새 입력이 된다.

### pull 단계

1. `--manuscript` 가 속한 git 저장소 루트를 찾는다(`git -C <ms> rev-parse --show-toplevel`). 저장소가 아니면 `skipped:not_git`.
2. `git fetch --quiet --no-recurse-submodules` 로 업스트림 원격을 받는다(timeout 30초). 실패하면 `error:fetch_failed`, 시간을 넘기면 `error:fetch_timeout`(자동 확인은 그 뒤에 잠금 없이 더 오래 받는다, §자동 확인). 끝나지 못한 fetch(시간 초과, 끊긴 회선)는 받다 만 팩을 `objects/pack/tmp_*` 로 남긴다. git은 그 조각을 이어 받지 않고 2주 뒤의 `git gc`에서야 지우므로, 그대로 두면 60초마다 도는 자동 확인이 디스크를 채운다. 그래서 pull은 fetch 전에 10분(`PACK_GIVEN_UP_S`) 넘게 아무도 쓰지 않은 조각을 지운다. 그보다 새 조각은 사람이 같은 체크아웃에서 직접 돌리는 `git pull`의 것일 수 있어 남긴다.
3. 현재 브랜치에 upstream(`@{u}`)이 없으면 `skipped:no_upstream`. upstream으로 적힌 브랜치가 원격에서 지워졌거나 이름이 바뀌었을 때도(`master` → `main`) 같다. 그때도 git은 추적 참조(`origin/main`)를 옛 커밋에 남기므로 `@{u}` 만 보면 새것이 없는 것과 구별되지 않는다. 그래서 방금 한 fetch가 `FETCH_HEAD` 에 병합할 브랜치를 적었는지 본다. 원격에 다시 묻지 않고, 추적 참조를 지우지도 않는다. 그 브랜치 하나만 받는 체크아웃(`--single-branch`·`--depth` 클론)에서는 fetch 자체가 실패해 `error:fetch_failed` 다. 원격이 옛 커밋으로 되돌아갔으면 새것이 없으므로 `up_to_date` 다.
4. `git status --porcelain --untracked-files=no --ignore-submodules=all` 가 비어 있지 않으면 `skipped:dirty`. 서브모듈은 당기지 않으므로, 당긴 커밋이 서브모듈의 자리를 옮기면 그 체크아웃은 옛 커밋에 남는다. 이것은 사람이 고친 것이 아니라서 다음 pull을 막지 않는다. 이 명령 자체가 실패하면 `error:status_failed`. 자동 확인은 단계 3에서 upstream이 원격에 남아 있는지 보기 전에 브랜치를 본다(`skipped:not_main`, §자동 확인).
5. 당길 커밋이 있는데 `HEAD` 나 현재 브랜치 참조에 잠금 파일(`HEAD.lock`, `refs/heads/<브랜치>.lock`)이 있으면 `error:locked`. git은 이 둘을 파일을 다 쓴 뒤에야 잡으므로, 그대로 merge하면 새 파일이 옛 커밋 위에 남아 다음 pull부터 `dirty` 가 된다. 없으면 `git merge --ff-only --no-overwrite-ignore @{u}` 를 한다. 리베이스나 머지 커밋을 대신 만들지 않는다. 체크아웃에만 있는 파일은 git이 무시하는 것이라도 덮어쓰거나 지우지 않는다. 당길 커밋이 그 경로를 추적하기 시작했거나, 그 파일을 품은 폴더 자리에 파일을(또는 그 파일 자리에 폴더를) 놓으면 당기지 않는다. 내용이 같아도 그렇다. 사람이 그 파일을 옮기거나 지우면 다음 라운드가 당긴다. merge의 제한 시간은 다른 git 호출과 달리 10분이다(`MERGE_LIMIT_S`). 파일을 쓰는 도중에 끊으면 새 파일과 옛 파일이 섞인 체크아웃이 남고, 그 뒤의 모든 pull이 이것을 사람이 고치거나 둔 파일로 읽고 멈추기(`dirty`·`merge_failed`) 때문이다. 큰 그림을 내려받는 Git LFS 같은 필터는 체크아웃을 몇 분씩 걸리게 한다. 서버를 강제로 끝내(`SIGKILL`) 돌던 merge도 함께 끊기면, 그 체크아웃은 사람이 되돌려야 한다. 사람이 자기 병합에 쓰려고 정한 `branch.<이름>.mergeOptions` 와 `merge.autoStash` 는 이 merge에 쓰지 않는다. 그 안에 전략이 있으면 git은 `--ff-only` 인데도 머지 커밋을 만들고, `--squash` 가 있으면 변경을 스테이지에 남기기 때문이다. merge가 파일을 쓰다가 깨지면(서버에 닿지 못한 Git LFS 필터, 가득 찬 디스크, 시간 초과) 그때까지 쓴 파일을 되돌린다([`sync/undo_service.py`](../../src/limn/sync/undo_service.py)). 그대로 두면 까닭이 사라진 뒤에도 다음 pull이 모두 `dirty`·`merge_failed` 로 멈춘다. 되돌리는 것은 merge 전에 있던 파일 가운데 지금 업스트림의 내용 그대로이거나 없어진 것, 그리고 merge 전에 없던 파일 가운데 업스트림의 내용 그대로인 것뿐이다. 내용이 다른 파일은 사람의 것일 수 있어 남기며, 반쯤 쓰다 만 파일도 여기에 든다. 되돌린 파일은 원래 수정 시각을 돌려받아 고친 원고로 보이지 않는다. 시간 초과로 끊은 merge가 남긴 `index.lock` 은 사람이 지운다. 실패하면 까닭을 가른다. 서버가 merge 도중에 멈추라는 신호를 받으면 merge가 끝나거나 되돌리기가 끝날 때까지 10초까지 기다린 뒤 끝난다(`RuntimeResources.finish_merge`). systemd는 유닛을 멈출 때 git에도 함께 신호를 보내므로, 서버가 먼저 끝나면 되돌릴 사람이 없다. 그러면 문서 파일이 없어 다음 서버가 뜨지 못하거나, 남은 새 파일이 `dirty` 로 읽혀 pull이 멈춘다. 아직 뜨는 중인 서버도 똑같이 기다린다. 문서가 하나인 서버는 첫 pull을 신호에 답하는 주 스레드에서 하므로, 신호(Ctrl+C 포함)에 답하기를 그 merge가 끝날 때까지, 길어도 10초까지 미룬다. 같은 신호가 또 오면 바로 답한다(`RuntimeResources.writing_checkout`). 어느 쪽이든 기다리는 것은 한 번이고, 신호를 받지 못한 git은 서버가 끝난 뒤에도 혼자 끝까지 쓴다.
   - 시간을 넘겼거나 git을 띄우지 못했다: `error:merge_timeout`.
   - `git merge-base --is-ancestor HEAD @{u}` 가 1로 끝난다(HEAD가 업스트림의 조상이 아니다): `skipped:diverged`. 정말 갈라졌을 때만 이 사유다.
   - 그 검사가 0으로 끝나고(fast-forward가 가능했다) `git rev-parse --git-path index.lock` 이 가리키는 파일이 있다: `error:locked`. 죽은 git이나 다른 git이 남긴 잠금이다. 연결된 워크트리는 자기 잠금을 본다.
   - 그 밖(넘어갈 수 있는 이력인데 git이 거절했다 — 덮어쓸 추적 안 된 파일이나 무시된 파일, 권한 — 또는 조상 검사가 실패했다): `error:merge_failed`.
6. 결과 `{"state": "ok"|"up_to_date"|"skipped"|"error", "reason", "head_before", "head_after"}` 를 빌드 결과의 `pull` 필드에 싣는다. 빌드 결과란 `/api/rebuild` 응답, `/api/build`, `builds.json` 의 마지막 결과다.

`state` 가 `ok` 면 fast-forward로 커밋이 바뀐 것이다. `up_to_date` 는 저장소는 정상이지만 새 커밋이 없었다는 뜻이다. LaTeX 재빌드의 pull이 `ok`·`up_to_date` 로 끝나면 명령이 밀린 그림 문서마다 명령 빌드를 건다(§그림 문서의 빌드 명령). 그 pull이 그림 소스를 함께 당겼어도 그림이 옛것으로 남지 않게 하려는 것이다.
`git rev-parse HEAD`가 성공 상태로 끝나도 해시를 출력하지 않으면 HEAD를 읽지 못한 것으로 보고 빈 해시를 결과에 싣지 않는다.

### 여러 문서에서의 pull

여러 문서면 pull을 공유 잠금 하나(`PullShare.lock`)로 줄 세운다. 20초 안에 다른 문서의 빌드가 이미 당겼으면 다시 당기지 않는다. 그 결과를 재사용하고 `shared: true` 를 붙인다. 이 20초는 시스템 시계로 재므로 컴퓨터가 잠든 시간도 들어간다. 시계가 그 pull보다 앞선 때로 돌아가 있으면 나이를 알 수 없으므로 다시 당긴다. 원격 main 감시가 당긴 결과도 같이 쓴다. 다만 감시가 `not_main` 으로 당기지 않은 라운드는 쓰지 않는다. 체크아웃이 다른 브랜치이거나, `main` 이지만 원격의 `main` 이 아닌 브랜치를 따르는 경우다(§자동 확인). 빌드는 지금 브랜치를 그 업스트림에서 당기기 때문이다. 사람이나 에이전트가 부른 재빌드(`POST /api/rebuild`)는 그 요청보다 먼저 시작한 pull을 쓰지 않고 새로 당긴다(`PullShare.ask`). 커밋을 밀고 바로 부른 재빌드가 밀기 전에 당긴 체크아웃을 짓고 `ok` 로 답하지 않게 하려는 것이다. 요청 뒤에 시작한 pull은 여전히 같이 쓴다. 핀을 닫을 때 돈 라운드는 당기기에 성공한 결과(`ok`·`up_to_date`)만 쓴다. 닫기의 시간 한도에 끊긴 git 호출은 거절(`not_git`·`fetch_timeout`)로 읽히는데, 시간이 넉넉한 빌드의 pull에는 해당하지 않기 때문이다. 그래서 두 문서를 동시에 재빌드해도 fetch·merge가 겹치지 않는다(`.git/index.lock`).

LaTeX 빌드는 pull을 받은 뒤에도 그 잠금을 쥔 채 HEAD를 읽고, 원고 mtime을 재고, 사본을 만든다(`sync/run.py` 의 `held_checkout`, `latex_build._compile` 의 `copy` 단계). 그래서 한 문서가 복사하는 동안 다른 문서의 pull이 체크아웃을 바꾸지 못하고, 두 문서의 사본 만들기는 줄을 선다. latexmk와 쪽 그리기는 잠금 밖이라 지금처럼 동시에 돈다. 잠금 순서는 빌드 잠금 → 공유 잠금이다. 원격 main 감시도 문서 빌드 잠금들을 먼저 쥐고 공유 잠금을 마지막에 쥔다. 밀린 그림 문서의 명령은 잠금을 놓은 뒤 건다.

단일 문서는 빌드마다 당기고 공유 잠금을 쥐지 않는다. 그 문서의 pull은 그 문서의 빌드 잠금 아래에서만 일어나기 때문이다. `--git-pull` 이 없으면 빌드는 pull 없이 HEAD만 읽는다.

### 막힌 이유를 git의 말로 남긴다

사유 하나에 원인이 여럿이다. `not_git`은 폴더의 소유자가 달라서(`safe.directory`), git 설정 파일이 깨져서, git이 설치돼 있지 않아서도 나온다. 그래서 자동 확인은 사유가 바뀔 때 한 번 서버 로그(stderr)에 `main sync: <사유>: <git이 쓴 말>`을 남긴다. 한 줄 500자까지이고, URL의 계정 정보와 인쇄할 수 없는 문자는 뺀다(`git_words`). API와 화면은 사유만 준다.

### pull이 실패해도 빌드는 계속한다

pull이 `skipped`·`error` 여도 빌드는 지금 체크아웃으로 계속한다. pull은 있으면 좋은 것이지 빌드의 전제조건이 아니다.

git 호출이 어떤 환경에서 도는지는 §git 프로세스에 있다.

뷰어는 pull 결과를 빌드 완료 메시지(실패면 오류 패널의 제목)에 한 줄 덧붙인다.

| pull `state` | 완료 메시지에 붙는 줄 |
| --- | --- |
| `skipped`·`error` | 사유(`git pull 건너뜀(dirty)` 등) |
| `ok` | `원격 반영 <head_before>→<head_after>` |
| `up_to_date` | 없음. 알릴 변화가 없다 |

### git 프로세스

Limn이 띄우는 git은 모두 [`src/limn/platform/git.py`](../../src/limn/platform/git.py)를 거친다. `--git-pull`의 fetch·merge, 변경 보기의 이력·diff·스냅샷, 빌드의 `head`, 시작 때 라벨을 정하는 origin URL, `limn token create --save`의 저장소 확인이 모두 그렇다. git 명령줄을 다른 모듈이 직접 만들지 않는다(`src/limn/platform/tests/test_gitrun.py`가 검사). 동기화와 비교 기능은 같은 모듈의 `git()` 어댑터를 공유한다. 이 어댑터는 종료 코드·표준 출력·표준 오류를 돌려주고, 시간 초과와 실행 실패는 `(None, "", "")`로 돌려준다. 출력은 로케일과 무관하게 UTF-8로 읽고, UTF-8이 아닌 바이트는 U+FFFD로 바꾼다. 가져오기 도구가 다른 인코딩으로 남긴 커밋 메시지 하나가 문서의 이력 전체를 막지 않게 하기 위해서다.

- 인자는 목록으로만 넘기고 셸을 쓰지 않는다. 사용자 입력은 인자에 넣지 않는다. 호출마다 시간 제한이 있다. 시간을 넘기면 git이 띄운 프로세스 그룹 전체(fetch의 ssh·원격 도우미 포함)를 끝내고(`platform/process.py` 의 `end_group`), 남은 출력은 5초까지만 거둔다. 그룹을 떠난 자손이 출력 파이프를 쥐고 있어도 호출은 그 뒤 끝난다. 몇 분씩 걸릴 수 있는 자동 확인의 긴 fetch(`git_until`)는 정한 시간 동안 아무 말이 없거나 서버가 멈추라고 할 때도 같은 방법으로 바로 끝내고, 서버보다 오래 살지 않는다. latexmk와 그림 문서의 빌드 명령의 시간 초과도 같은 함수로 끝낸다. 이 셋은 서버와 함께 끝난다(`ends_with_limn`). 서버가 SIGKILL이나 메모리 부족으로 죽으면 스스로 끝낼 수 없으므로, 도구마다 작은 셸이 서버만 쥔 파이프를 지켜보다가 파이프가 닫히면 그룹을 끝낸다. 그러지 않으면 시간을 재는 쪽이 없어진 TeX이 다음 서버의 빌드와 같은 폴더에서 끝없이 돈다.
- 저장소를 고칠 수 있는 git의 출력은 파이프가 아니라 임시 파일로 받는다(`run_git`). 서버가 SIGKILL이나 메모리 부족으로 죽어도 merge가 체크아웃을 끝까지 바꾸게 하기 위해서다. 파이프라면 읽는 쪽이 없어진 뒤 진행 상황을 쓰다가 죽고, 옛 커밋 위에 새 파일만 남아 다음 pull이 `skipped:dirty`로 멈춘다. 읽기만 하는 git은 파이프로 받고 서버와 함께 끝난다.
- stdin은 `/dev/null`이고 새 세션에서 돈다. 제어 터미널이 없으므로 git도, fetch가 부르는 ssh도 `/dev/tty`로 비밀번호·암호 문구·호스트 키를 묻지 못한다.
- `GIT_TERMINAL_PROMPT=0`을 준다. HTTPS 자격 증명이 필요하면 묻지 않고 바로 실패한다(`error:fetch_failed`). 창을 띄워 묻는 프로그램도 부르지 않는다. 빈 `GIT_ASKPASS`가 계정의 `core.askPass`와 `SSH_ASKPASS`를 이기고, ssh에는 `SSH_ASKPASS`를 넘기지 않고 `SSH_ASKPASS_REQUIRE=never`를 준다. 자격 증명 도우미에는 `credential.interactive=false`로 알린다. 묻는 창은 자동 확인마다 60초에 한 번씩 뜨고, 답이 없으면 fetch가 30초를 다 쓴다.
- 사람의 git을 위해 둔 프로그램은 돌리지 않는다(`UNATTENDED`). 훅(`core.hooksPath=/dev/null`)과 파일 감시(`core.fsmonitor=false`)다. `core.hooksPath`는 커밋이 채우는 폴더를 가리킬 수 있어서, 켜 두면 당긴 저장소의 코드가 빌드 명령을 정하지 않은 문서에서도 돈다. 끝나지 않는 `post-merge` 훅 하나는 merge의 한도(10분) 동안 모든 빌드를 세운다. 체크아웃이 훅에 기대는 일(파일 생성 등)은 Limn이 당긴 뒤에는 일어나지 않는다. Git LFS의 내려받기는 훅이 아니라 필터라서 그대로 돈다. git이 스스로 하는 정리(`gc`)는 기본으로 명령 뒤에서 돌며 `.git`의 파일을 치운다. 그 사이에 폴더를 복사하는 빌드가 실패하므로, pull은 fetch에서 정리를 시작하지 않고(`NO_TIDYING`) merge 안에서 끝낸다(`TIDYING_IN_FRONT`). 사람이 직접 돌린 git의 정리는 여전히 빌드의 복사와 겹칠 수 있고, 복사는 그 경우를 견딘다(§따뜻한 LaTeX와 변경 없는 재빌드).
- `GIT_OPTIONAL_LOCKS=0`을 준다. `git status`는 인덱스를 새로 고치려고 잠그는데, 그 순간 사람이 하는 `git commit`이 잠금 때문에 실패하기 때문이다.
- 서버 환경의 `GIT_*` 변수는 넘기지 않는다. `GIT_DIR`·`GIT_WORK_TREE`·`GIT_INDEX_FILE`·`GIT_CONFIG_*` 같은 변수는 git을 다른 저장소로 보내거나 원고에 없는 설정을 더한다. ssh 전송 설정(`GIT_SSH_COMMAND`·`GIT_SSH`·`GIT_SSH_VARIANT`)만 남긴다. systemd 유닛이 `GIT_SSH_COMMAND`로 ssh를 BatchMode로 돌리고([instances.md](instances.md)), 운영자가 배포 키를 거기서 고를 수 있어서다. `HOME`·`PATH`·`SSH_AUTH_SOCK`·로케일·프록시 설정은 그대로 넘긴다.
- git이 읽는 계정·저장소 설정은 그대로 두되(자격 증명, 원격, `safe.directory`), 출력의 모양을 바꾸는 설정은 명령마다 `-c`로 고정한다(`PLAIN_OUTPUT`: `color.diff`·`core.abbrev`·`core.quotePath`·`diff.dstPrefix`·`diff.noprefix`·`diff.orderFile`·`diff.srcPrefix`·`diff.submodule`·`diff.suppressBlankEmpty`·`i18n.logOutputEncoding`·`log.diffMerges`·`log.follow`·`log.showRoot`·`log.showSignature`). 변경 보기의 이력과 diff가 계정마다 달라지거나 비지 않게 하고, 한글 파일 이름을 8진수 이스케이프가 아니라 그대로 싣기 위해서다. 뷰어는 diff의 `diff --git a/… b/…` 줄로 파일을 나누고 핀의 파일을 찾는다.
- 자동 업데이트가 릴리스를 준비할 때는 `HOME`·`PATH`·`XDG_CACHE_HOME`·`XDG_DATA_HOME`만 물려받아 공통 실행기에 넘긴다. 시스템과 사용자 전역 Git 설정을 읽지 않고 공식 HTTPS 원격만 사용하며 리디렉션을 거절한다.
- HTTP 읽기 범위에서는 공통 Git 환경이 `GIT_NO_LAZY_FETCH=1`을 준다. Git 2.43에서도 부분 클론의 누락 객체를 저장하지 않도록 `GIT_ALLOW_PROTOCOL`을 빈 허용 목록으로 설정해 모든 전송을 막는다. 이 값은 저장소의 `protocol.*.allow`보다 우선하며 설정 파일을 고치지 않는다. 로컬 객체만 필요한 이력은 그대로 조회하고, 없는 blob이 필요한 diff는 기존 `404 diff_unreadable`로 답한다. 비교 상태는 객체 읽기가 필요 없으면 기존 `idle`을, PDF는 준비되지 않았으면 `404 revision_not_ready`를 유지한다. POST·독립 동기화에는 이 읽기 제한을 적용하지 않는다.
- 유지 실행은 읽기 범위 밖에서 돌지만, 번역 짝의 원문이 앞선 문단 목록을 계산하는 git(`rev-parse`·`symbolic-ref`·`ls-files`·`ls-tree`·`blame`·`rev-list`·`log`·`diff`·`diff-tree`·`cat-file`)은 같은 읽기 전용 환경을 이름으로 청해 부른다(`read_git()`, `run_git(…, read_only=True)`). 선택적 잠금이 없어 인덱스를 고쳐 쓰지 않고, 부분 클론의 객체를 가져오지 않는다. 이 호출의 출력에서는 UTF-8이 아닌 바이트를 대리 문자로 남긴다. 읽은 이름으로 파일을 다시 찾기 때문이다. `blame` 은 저장소의 무시할 커밋 목록 설정을 비우고 글 변환을 끈다(`--no-textconv`). `diff` 는 외부 diff·글 변환·이름 바꿈 찾기를 끄고(`--no-ext-diff`·`--no-textconv`·`--no-renames`), 이진 파일로 표시된 원고도 글로 읽고(`--text`), 덩어리 사이에 문맥 줄을 넣지 않는다(`--inter-hunk-context=0`). 경로는 글자 그대로 읽는다(`--literal-pathspecs`). 저장소 설정이 목록의 줄을 바꾸지 않게 하기 위해서다([domain.md](domain.md) §원문이 앞선 문단).
- git에 설정한 자격 증명 도우미(credential helper), ssh 에이전트, 필터는 그대로 쓴다. 꺼지는 것은 사람에게 묻는 일, 훅, 파일 감시다.

비교 PDF의 샌드박스 빌드(latexdiff·latexmk)는 이 규칙이 아니라 샌드박스 규칙을 따른다([api.md](api.md) §변경 보기와 비교 PDF).

## 에이전트 응답 다이어트

동기 `/api/rebuild` 는 성공 때도 `log` 에 폰트 경로 등 수 KB를 실어 에이전트 토큰을 낭비했다. 지금은 빌드 상태에 따라 로그를 줄인다. 대상은 `/api/rebuild` 의 `log` 와 `GET /api/build` 의 `log_tail` 이다.

| 상태 | 응답의 로그 |
| --- | --- |
| `ok` | 빠진다 |
| `ok_errors`·`fail` | 마지막 40줄 |
| `?log=1` 을 붙인 요청(두 경로 모두) | 다이어트 없이 전체 꼬리(4000자) |

뷰어의 오류 패널은 `?log=1` 을 항상 붙인다. 그래서 뷰어 동작은 그대로다. 내부 상태(문서의 빌드 상태 `Doc.bstate`, `builds.json`)는 다이어트와 무관하게 전체 로그를 보관한다. 다이어트는 응답을 보내기 직전의 HTTP 층 일이라 [`builds/answer.py`](../../src/limn/builds/answer.py)에 있다. [`builds/http.py`](../../src/limn/builds/http.py)의 `GET /api/build` 입구는 빌드 상태 dict에 `diet_log` 를 적용하고, `/api/rebuild` 는 결과 타입에 `rebuild_answer` 를 쓴다(`BuildOk` 면 `log` 를 빼고 나머지는 자른다). 줄 수는 둘 다 `LOG_TAIL_LINES` 다.

## 자동 동기화 (가벼운 meta 폴링)

에이전트가 `curl` 로 핀을 닫거나 원고를 고치면 몇 초 안에 뷰어 화면에 반영돼야 한다. 모든 GET은 영속 쓰기 없이 답한다. `GET /api/pins`와 전체 meta는 저장된 핀 위치로 답하므로, 가벼운 폴링과 필요한 때의 전체 조회를 나누어 읽기 비용을 줄인다.

기본 폴링에는 `GET /api/meta?light=1`을 쓴다. 메모·답글·수정안·판정 사유를 입력하면 다음 전경 폴링에서 `light=0`으로 전체 메타를 받아 자동 업데이트를 미룬다. 최근 1분 안에 입력이 있을 때만 이 조회를 하며 성공 후 1분 동안은 가벼운 조회를 쓴다. 입력 내용은 보내지 않는다. 입력창에 초점만 두거나 탭을 열어 두면 유휴 시간이 계속 쌓인다.

라이트 meta는 `n_open`·`n_done` 이 빠지고 `snapshot_pins()`(저장 레코드 조회)를 부르지 않는다. 뷰어는 응답의 두 값이 **바뀌었을 때만** `GET /api/pins`(저장 레코드 조회)를 불러 목록을 다시 그린다. 첫 핀 읽기가 실패했거나 이후 핀·휴지통 읽기가 실패·무효화됐으면 읽은 기준값을 갱신하지 않아 다음 폴링에서 재시도한다.

- `pins_rev`: `pins.jsonl` 의 `f"{mtime_ns}:{size}:{inode}"`. 파일이 없으면 `"0"`(`pins/application.py`의 `change_token`). 상자를 다 재지 못한 채 답한 목록이 있었고 그 상자를 뒤에서 모두 쟀으면 그 횟수가 `:<횟수>` 로 끝에 붙는다([domain.md](domain.md) §줄 핀의 상자 — 범위가 차지하는 영역의 **목록은 모르는 상자를 정해진 시간만 기다린다**). 핀 파일이 그대로여도 목록의 답이 달라졌기 때문이다. 뷰어는 이 값을 직전 값과 같은지만 비교한다. 핀 파일은 원자적 교체로만 쓰이고 새 파일은 옛 파일이 inode를 쥔 동안 만들어지므로, 같은 시각 틱 안에 같은 크기로 다시 써도 연속한 두 값은 inode가 달라 항상 다르다.
- `src_mtime`: 아래에서 설명한다.

그래서 변화는 몇 초 안에 화면에 들어오고, 아무 변화가 없고 초안도 입력하지 않는 동안은 가벼운 조회가 `pins.jsonl`의 내용을 읽지 않는다.

### 폴링 한 번이 읽는 것

폴링은 열린 뷰어마다 몇 초에 한 번 오고, 폴링이 하는 파일 시스템 호출은 하나하나가 요청 스레드에게서 인터프리터를 내놓게 한다. 그사이 다른 스레드가 계산을 시작하면 되찾는 데 전환 간격만큼 걸리므로, 다른 읽기가 계산 중일 때 폴링의 지연은 폴링이 한 호출 수를 따른다. 그래서 폴링은 같은 것을 두 번 읽지 않고, 바뀌지 않는 것은 실행 동안 한 번만 읽는다.

- **문서의 빌드는 요청마다 한 번 읽는다.** 고른 문서의 요약과 meta 조각은 한 번의 읽기에서 나온다(`builds/queries.py`의 `BuildQueries.summary`). 쪽 포인터 `pages.cur` 를 한 번 읽어 낡음 판정과 쪽 수·쪽 목록에 그대로 쓰므로, 한 응답의 `pages_build`·`n_pages`·`pages` 와 `docs` 안의 그 문서 항목은 한 빌드의 것이다. 포인터를 여러 번 읽으면 쪽 교체가 그사이에 끼어 한 응답에 두 빌드가 섞인다. 빌드 상태는 메모리에서 읽는다.
- **다른 문서는 요약에 드는 것만 읽는다.** 문서가 여럿일 때 `docs` 의 다른 문서와 `GET /api/docs` 는 요약만 쓴다. 빌드가 답하는 요약은 답할 때 완성되고, meta 조각(쪽 크기, `built_at.txt`·`head.txt`·`built_src_mtime.txt`)은 처음 물을 때 읽는다. 요약만 쓰는 호출은 그 파일들을 열지 않는다. `built_src_mtime.txt` 만은 낡음 판정의 기준이 빌드 이력에 없을 때(쪽 교체 직후 이력이 쓰이기 전) 요약도 읽는다.
- **화면 빌드의 쪽 이름과 픽셀 크기는 실행 동안 한 번 읽는다**(§쪽 교체). 빌드가 그대로인 동안 폴링은 쪽 폴더를 훑지 않고 쪽 그림을 열지 않는다. 포인트 크기는 요청마다 그 그림을 그린 dpi로 계산한다. 쪽 PNG의 `pHYs`에 적힌 값이고, 없으면 지금 dpi다. 그래서 `--dpi`를 바꿔 다시 띄워도 새로 그리기 전의 쪽에서 드래그와 표시가 어긋나지 않는다. 위치를 묻는 요청(pick, 핀의 쪽 검사, 핀 표시, 짝 자리)도 화면 빌드의 쪽 크기는 같은 기억에서 받는다(`PageFolderCache.sizes`). 짝 자리 하나는 두 문서의 쪽 크기를 여러 번 묻기 때문에, 긴 책에서 쪽 그림을 매번 여는 것이 답의 대부분이 된다. 다른 빌드는 그때 디스크에서 읽는다.
- **바뀌는 것은 기억하지 않는다.** `pages.cur`, 빌드 표식 세 파일, 빌드 이력 `builds.json`, 빌드 상태는 요청마다 읽는다. 변경 없는 재빌드는 포인터를 그대로 둔 채 `head.txt` 와 이력의 기준 시각을 바꾸고, 표식을 기억하려면 파일의 판을 stat으로 가려야 하는데 굵은 시계의 한 눈금 안에 쓰인 두 판은 그렇게 가를 수 없다.
- **문서의 표시 경로는 파일 시스템에 묻지 않는다.** 응답의 `path` 는 기동 때 한 번 푼 경로에서 나온다([api.md](api.md) §버전·상태·사람의 `GET /api/docs`).

이 절의 규칙은 [ADR-0052](../adr/0052-page-folder-memory-and-display-path.md) D4·D6·D7에서 왔다.

- **원고 수정 시각은 감시가 재 둔 값을 읽는다**(§원고 변화 감지). 요약은 문서마다 그 값을 한 번 읽어 `src_mtime` 으로 답하고, 시각으로 가르는 문서의 낡음 판정(`stale_build`)도 그 값으로 한다. 읽은 파일로 가르는 판정도 감시가 같은 바퀴에 해 두므로, 보는 사람이 있는 문서의 폴링은 원고 파일을 열지 않는다. 폴링은 고른 문서뿐 아니라 실행의 모든 문서의 원고 수정 시각을 읽는다(`docs`, `src_sig`). 요청이 그때마다 재면 LaTeX 문서마다 빌드 루트를 훑게 되고, 그 호출 수는 원고의 파일 수와 폴더 수를 따른다(파일마다 `stat` 한 번, 폴더마다 목록 읽기 여러 번). 감시가 재고 있는 문서의 폴링은 훑지 않는다. 원본에서 빌드하지 않는 문서는 주 파일의 `stat` 하나다.

문서마다의 읽기(쪽 포인터, 빌드 이력, 폴더 확인)는 남는다. 그래서 폴링의 호출 수는 원고의 크기가 아니라 문서의 수를 따른다.

### 원고 변화 감지

- **`src_mtime`** 은 LaTeX 문서의 빌드 루트(`Doc.src`) 아래 원고 파일의 최대 mtime이다. 대상은 `*.tex`·`*.bib`·`*.sty`·`*.cls`·`*.bst` 와 그림 확장자(`png`·`jpg`·`jpeg`·`pdf`·`eps`·`svg`)다. 제외하는 것은 다음과 같다.
  - 점(`.`)으로 시작하는 디렉토리
  - 빌드 산출물 디렉토리(`build/`·`out/`)
  - **빌드 rsync가 빼는 디렉토리(`diff/`·`diff_temporary/`)**
  - 원고 안에 둔 상태 폴더(`--state-dir`, [operations.md](operations.md) §상태 파일 배치). 빌드 사본도 이 폴더를 복사하지 않는다
  - 메인 PDF(`<main>.pdf`)
  - **같은 빌드 루트 안에 있는 다른 문서의 파일.** 폴더가 빌드 루트 안에 있는 그림 문서는 그 폴더 아래의 그림 확장자 파일이고, 보기 전용 PDF 문서는 그 PDF 파일 한 개다. 그 PDF를 담은 폴더는 빼지 않는다. 빌드 루트가 같은 다른 LaTeX 문서는 그 문서의 메인 `.tex` 한 개다. 국문본과 영문본처럼 한 폴더에 메인 파일만 따로 둔 문서들이 여기에 든다. 그 밖의 `.tex`·`.bib`·`.sty`·`.cls`·`.bst` 는 어디에 있든 센다. 두 문서가 함께 읽는 프리앰블과 참고문헌, 어느 문서든 `\input` 할 수 있는 파일이 그렇다. Markdown 문서의 `.md` 는 대상 확장자가 아니므로 처음부터 목록에 없다. 그래서 빼 둘 것이 없고, 그 파일을 고쳐도 같은 빌드 루트의 LaTeX 문서가 `stale_build` 가 되거나 재빌드가 latexmk를 돌리지 않는다. 그림 문서의 폴더가 빌드 루트와 같거나, 빌드 루트를 품거나, 이 LaTeX 문서의 메인 `.tex` 를 품으면 그 문서 때문에 빼는 것은 없다. 다른 LaTeX 문서의 폴더는 빼지 않는다. 빌드 루트가 다른 LaTeX 문서(옆 폴더, 안쪽 폴더, 바깥 폴더)는 메인 `.tex` 도 빼지 않는다. 안쪽 폴더에서 따로 빌드하는 장(章)을 바깥 문서가 `\input` 하는 배치에서, 그 장의 편집은 바깥 문서의 원고 변화다. 무엇을 뺄지는 기동 때 `--doc` 목록으로 정해 `Doc.apart` 에 둔다(`runtime/documents.py` 의 `apart_paths`). 경로는 심볼릭 링크를 푼 뒤 빌드 루트 기준 상대 조각으로 비교하므로, 같은 규칙이 `D.src`(`src_mtime`)와 빌드 사본(지문)에 똑같이 적용된다.

  **그 빌드가 실제로 읽은 파일은 위에서 뺐어도 센다.** 그림 세트의 파일이라도 LaTeX가 읽는 것은 다시 렌더하면 LaTeX 출력이 바뀌기 때문이다. 다른 LaTeX 문서의 메인 `.tex` 도 이 문서가 `\input` 하면 이 문서의 원고다. 폴더 단위가 아니라 파일 단위로 본다.
  - 읽은 파일은 latexmk가 사본의 실행 폴더에 남기는 `.fls`(recorder 파일)의 `INPUT` 줄이 알려 준다. 빌드는 이 `.fls` 를 쪽 폴더 `<문서 상태 폴더>/pages-<빌드>/<main>.fls` 에 `.synctex.gz`·`.aux` 와 함께 둔다. 사본의 `.fls` 는 다음 빌드가 다시 쓰거나, 강제·실패 빌드가 지우기 때문이다(§따뜻한 LaTeX와 변경 없는 재빌드). 질의는 화면 빌드의 `.fls`(pick은 그 pick이 난 빌드의 것)를 읽는다. 그래서 읽은 파일을 적는 저장 필드는 `builds.json` 에도 다른 상태 파일에도 없다. 쪽 폴더의 `.fls` 는 옛 Limn 이 모르는 파일이라 되돌려도 안전하고, 쪽 폴더와 함께 지워지며, 밖으로 서빙하지 않는다.
  - 이 실행이 쓴 `.fls` 만 읽고 둔다. 실행 전후의 (mtime_ns, 크기, inode)가 달라진 일반 파일이어야 하고, 원고와 함께 사본에 딸려 온 `main.fls`(recorder를 껐을 때 남는 옛 파일)는 읽지도 두지도 않는다. 하나의 예외는 latexmk가 사본에 남은 파일을 그대로 믿게 해 준 빌드다(조건은 §따뜻한 LaTeX와 변경 없는 재빌드). 그때도 남은 `.fls` 는 그 바이트가 화면 빌드의 쪽 폴더에 있는 `.fls` 와 같을 때만 그 빌드의 것으로 읽고 둔다.
  - `INPUT` 줄에서는 빌드 사본 안의 파일을 확장자와 무관하게 모두 고른다. 원고 목록은 그 가운데 목록에 드는 파일만 묻고, 파일만 준 요청이 문서를 고를 때는 `.tikz`·`.csv` 처럼 목록에 없는 파일도 묻기 때문이다([domain.md](domain.md) §여러 문서). 상대 경로는 latexmk를 돌린 폴더 기준으로 푼다. 읽은 이름에 NUL 바이트가 있으면 그 줄은 버린다. 파싱한 결과는 (경로, mtime_ns, 크기, 실행 폴더, 빌드 사본 폴더)를 키로 `Doc` 마다 둔 캐시에 담는다(`Doc.input_sets`, 최대 32개, 잠금으로 보호). 문서끼리, 서버끼리 이 캐시를 나누지 않는다.
  - `.fls` 는 pdflatex가 연 파일만 적는다. bibtex가 읽는 `.bib` 은 없으므로 `.bib` 은 이 규칙이 아니라 확장자로 센다.
  - `.fls` 가 없거나(이 규칙 이전의 빌드, 지워진 쪽 폴더, `.latexmkrc` 로 recorder를 끈 경우), 일반 파일이 아니거나, 8 MiB를 넘으면 그림 세트 파일과 보기 전용 PDF는 읽은 파일이 없는 것으로 본다. 제외만 적용된다. 그 빌드가 읽은 그림 세트 파일의 재렌더는 다음 빌드까지 알리지 않는다(한 번의 재빌드로 사라진다). 다른 LaTeX 문서의 메인 `.tex` 는 반대로 읽은 것으로 본다(`unrecorded_inputs`). 읽지 않았다는 근거가 없는데 빼면, 그 파일을 `\input` 하는 문서가 편집을 놓치기 때문이다. 그래서 recorder를 끈 문서와 아직 빌드하지 않은 문서는 한 폴더의 다른 메인 파일이 바뀌어도 원고가 바뀐 것으로 본다.
  - **한 폴더를 쓰는 다른 문서만 읽는 파일은 `src_mtime` 과 지문에서 가르지 않는다.** 빼는 것은 다른 문서의 메인 `.tex` 뿐이다. 한 문서만 `\input` 하는 절 파일(영문본만 읽는 `sections/intro_en.tex`)을 고치면 두 문서의 `src_mtime` 이 모두 움직인다. `stale_build` 는 읽은 문서에서만 켜진다. 출처: [ADR-0065 D2·D3](../adr/0065-latex-documents-sharing-a-build-root.md#결정).

  값은 2초 캐시한다(`SRC_MEMO_S`). 캐시 키에 어느 빌드 기준인지가 들어 있다(원고 안에 다른 문서가 없는 문서는 빌드와 무관해 키가 하나다). 캐시에 맞으면 쪽 포인터도 `.fls` 도 읽지 않는다. 새 쪽을 화면에 올리는 빌드는 `pages.cur` 를 바꾼 직후(오래된 쪽 폴더를 지우거나 git에 묻기 전에) 캐시를 비운다. 캐시를 비우는 횟수는 문서마다 세어 두고(세대), 비우기 전에 재기 시작한 값은 호출자에게는 돌려주되 저장하지 않는다. 그래서 캐시를 비운 뒤에 시작하는 읽기는 모두 새 빌드 기준이다. `force=True` 로 캐시를 건너뛸 수 있다. 빌드 지문(§위치 추정 (`est`))도 같은 파일 목록을 본다.

  **문서 하나의 측정은 한 번에 하나만 돈다.** 훑는 쪽(요청, 원고 감시, 빌드)이 문서마다의 측정 잠금을 쥐고 훑는다. 캐시가 빗나간 요청은 도는 측정을 기다린 뒤 캐시를 다시 보므로, 동시에 빗나간 요청들 가운데 하나만 훑는다. `force=True` 는 기다린 뒤에도 직접 잰다. 이 순서가 없으면 원고를 고치기 전에 훑은 측정이 고친 뒤에 훑은 측정보다 늦게 저장되어 캐시가 옛 원고로 돌아가고, 응답의 `src_mtime`·`stale_build` 가 새 값과 옛 값을 오간다. 측정 잠금을 쥔 채로는 그 문서 자신의 끝 잠금(캐시의 것, `.fls` 기억의 것) 말고 다른 잠금(빌드 잠금, 이력 잠금, 다른 문서의 잠금)을 잡지 않는다.

  2초 캐시의 날짜는 벽시계로 적고, 아래의 물은 시각과 감시가 잰 시각은 뒤로 가지 않는 시계로 잰다. 벽시계가 뒤로 가도 감시의 값을 한도보다 오래 믿지 않게 하기 위해서다. 두 시계는 문서가 갖고 있다(`Doc.mcache_clock`).

  **원고 감시가 재 두고, 문서 요약은 그 값을 읽는다.** 실행마다 감시 스레드 하나(`builds/service.py` 의 `watch_sources`)가 문서를 차례로 돌며 원본에서 빌드하는 문서의 원고 수정 시각을 화면 빌드 기준으로 재서 위 캐시에 넣는다. 재는 일은 요청이 하던 것과 같고(같은 파일 목록, 같은 `.fls` 규칙, 같은 세대 규칙), 읽기만 한다. 문서 요약(`GET /api/meta`, `GET /api/docs`)의 읽기는 `builds/source_mtime_store.py` 의 `shown_src_mtime` 이다.
  - 요약이 물으면 그 문서의 **물은 시각**을 적는다. 감시는 물은 지 15초(`SRC_WATCH_ASKED_S`) 안인 문서만 잰다. 15초가 지난 문서는 놓는다. 재지 않고, 감시가 잰 시각을 지운다. 15초는 뷰어 하나의 폴링 세 번이라 폴링이 두 번 빠져도 감시가 이어지고, 보는 사람이 없는 문서에는 파일 시스템 호출이 없다. 감시가 잰 시각을 지우지 않으면 놓은 뒤에도 한동안 아무도 갱신하지 않는 값을 요약이 믿는다.
  - 요약은 감시가 그 문서를 **다 잰 지 10초**(`SRC_WATCH_TRUST_S`) 안이고 캐시가 화면 빌드 기준의 값을 들고 있으면 그 값을 답한다. 파일 시스템에 묻지 않는다. 아니면 위의 2초 캐시를 보고, 없으면 직접 잰다. 그래서 감시는 답을 빠르게 할 뿐 답의 근거가 아니다. 감시가 멈췄거나 밀렸거나 그 문서를 재지 않으면 요약은 감시가 없을 때와 같이 잰다. 10초는 폴링 두 번의 간격이고, 감시의 한 바퀴가 그보다 길어지는 부하에서는 그동안 온 요청이 직접 잰다. 한도를 2초로 두면 한 바퀴가 2초를 넘는 부하에서 요청과 감시가 함께 훑는다.
  - 빌드 루트가 같은 LaTeX 문서들은 한 바퀴에 루트를 한 번만 훑는다(`source_list_queries.list_sources`). 문서마다 뺄 파일은 훑은 목록에서 고른다. 문서마다 훑으면 큰 저장소에 문서 스무 개를 둔 서버에서 한 바퀴가 몇 초가 되고, 감시가 CPU 하나를 다 쓴다. 이 바퀴의 훑기가 시작된 뒤에 요약이 직접 잰 문서에는 훑은 값을 넣지 않는다. 더 옛 원고로 돌아가기 때문이다.
  - 감시의 바퀴는 앞 바퀴가 시작한 지 1초(`SRC_WATCH_EVERY_S`) 뒤에 시작하고, 앞 바퀴가 그보다 오래 걸렸으면 바로 시작한다. 1초는 원고를 고친 사실이 응답에 보이는 시점이 평소 늦어지는 최대다.
  - 쪽 교체가 캐시를 비울 때 감시가 잰 시각도 지운다. 쪽 교체와 겹친 감시의 측정은 저장되지 않고 잰 시각도 남기지 않는다. 그래서 쪽 교체 뒤의 첫 요약은 그 앞에 잰 값을 답하지 않는다.
  - 다른 스레드가 재는 중인 문서는 감시가 그 바퀴에서 건너뛴다. 기다리지 않는다. 한 문서 때문에 다른 문서가 밀리지 않게 하기 위해서다.
  - **빌드의 기준과 pick은 감시의 값을 쓰지 않는다.** 빌드 시작 때의 기준(아래 `build_src_mtime`)은 그 자리에서 잰다. 몇 초 낡은 값으로 기준을 삼으면 빌드 직전의 편집이 "이 빌드가 본 원고"로 적힌다. pick의 낡음 판정(`stale`)은 2초 캐시만 본다. 고른 자리가 어긋났을 수 있다는 유일한 신호이기 때문이다. 다른 문서의 파일을 빼 두는 문서는 pick의 키가 빌드 이름이라 pick마다 재고, 그 측정이 캐시의 한 칸을 차지한다. 감시의 다음 바퀴가 칸을 화면 빌드 기준으로 되돌린다.

  그래서 `src_mtime`·`stale_build`·`src_age_s`·`src_sig` 는 원고를 고친 뒤 감시의 한 바퀴(평소 1초 남짓)만큼 늦게 바뀔 수 있다. 감시가 밀릴 때의 한도 10초는 측정이 끝난 시각부터 세므로, 훑기 도중 먼저 본 파일은 그 훑기에 걸린 시간만큼 더 낡았을 수 있다(2초 캐시도 같은 기준이다). 이 문단들의 규칙은 [ADR-0053](../adr/0053-manuscript-watch.md) D1–D5에서 왔다.
- **`build_src_mtime`** 은 빌드를 **시작할 때** 캐시를 건너뛰고 실측한 `src_mtime` 이다. 이때 다른 문서의 파일(그림 세트 파일, 다른 LaTeX 문서의 메인 `.tex`)은 화면 빌드가 읽었더라도 세지 않는다. 빌드가 그 파일을 읽었으면 그 파일들의 mtime을 뒤에서 이 값에 반영한다. 잰 뒤 복사하기 전에 저장된 파일은 사본에 들어 있으므로 그 파일의 mtime까지 이 값에 넣는다. 다만 복사하는 동안 다른 파일이 자기 차례가 지난 뒤에 저장됐으면 넣지 않는다. 넣으면 사본에 없는 그 편집이 '원고 수정됨'으로 보이지 않기 때문이다(`newest_copied`). 사본을 훑지 못한 빌드(읽지 못하는 파일이 있을 때)는 시작할 때 잰 그 파일들의 mtime을 쓴다. 화면 빌드가 읽었고 이번 빌드는 읽지 않은 파일이 기준 시각에 남으면, 그 파일보다 앞선 시각의 편집이 '원고 수정됨'으로 보이지 않기 때문이다. 읽은 파일은 컴파일이 끝나야 알기 때문에, 빌드는 컴파일 전에 사본을 한 번 훑어 파일마다 해시와 mtime을 적어 두고 컴파일 뒤에 `.fls` 로 고른다. 이 값에 넣는 mtime은 그 훑기에서 잰 값이다. 해시는 사본에서 구하지만 mtime은 원고 트리(`Doc.src`)의 같은 파일에서 읽는다. 사본 도구가 mtime을 초 단위로만 남길 수 있고(macOS의 rsync), 사본의 값으로 기준을 삼으면 원고가 자기 빌드보다 그 소수부만큼 새롭게 보이기 때문이다. 원고 쪽 값은 사본의 값이 그 값의 소수부만 버린 것일 때 쓴다. 다른 값이면 1초 안의 차이라도 복사한 뒤 원고가 바뀐 것이므로 사본의 값을 쓴다. 심볼릭 링크도 사본의 값을 쓴다. 훑기에 없던 파일(latexmk가 만든 `…-eps-converted-to.pdf` 같은 것)은 읽은 파일로 치지 않는다. 컴파일 중에 건드려진 파일이 기준을 컴파일 중의 원고 편집 뒤로 밀어, 그 편집을 가리는 일이 없게 하려는 것이다. 빌드가 `ok`·`ok_errors` 로 끝났을 때만 `<state_dir>/built_src_mtime.txt` 에 확정해 기록한다. 빌드가 실패하면 화면은 옛 PDF 그대로이므로, 이 값과 "원고 수정됨" 배지도 그대로 남아야 하기 때문이다. 옛 인스턴스는 이 파일이 없어 값이 `null` 이다. 이때 뷰어는 `built_at` 시각과 비교한다.
- **`stale_build`** 는 화면 빌드가 읽은 것이 지금 원고에서 달라졌는지다. 수정 시각이 아니라 내용으로 가른다. 복사·압축 풀기·`git checkout`·되돌리기는 옛 시각을 단 파일을 놓고, 삭제와 이름 바꾸기는 새 시각을 남기지 않기 때문이다. 판정은 `page_validity.outdated` 하나다. 변경 없는 재빌드와 같은 기록을 쓰므로(§변경 없는 재빌드), 낡았다고 말한 원고를 재빌드가 "변경 없음"으로 답하지 않는다.
  - 쪽 폴더의 `recipe.json` 에 적힌 읽은 파일의 다이제스트를 원고 트리에서 다시 만들어 비교한다. 확장자를 가리지 않으므로 `.csv`·`.dat`·`.tikz`, 링크로 이어진 원고 밖의 파일, `TEXINPUTS` 로 찾은 패키지, bibtex가 읽은 `.bib`·`.bst` 가 모두 든다. latexmkrc와 도구가 바뀐 것도 빌드 방식 다이제스트로 안다.
  - 화면 빌드가 먼저 읽었을 파일이 새로 생겼는지도 본다. 그때 있던 파일은 그 쪽의 `recipe.json` 이 적고 있다(`unread`, §변경 없는 재빌드). 빌드 사본은 보지 않는다. 사본은 실패했거나, 도중에 끝났거나, 지금 도는 다른 빌드의 것일 수 있다. `unread` 가 없는 옛 쪽은 쪽을 만든 뒤에 생기거나 바뀐 파일을 센다.
  - 화면 빌드가 읽지 않은 파일은 얼마나 새것이든 세지 않는다. 메모, 쓰지 않는 그림, 한 폴더를 쓰는 다른 문서만 읽는 절 파일이 그렇다. 내용이 그대로인 파일을 다시 저장하거나, 고쳤다가 되돌린 것도 낡은 것이 아니다. 출처: [ADR-0129](../adr/0129-outdated-by-what-was-read.md).
  - 읽은 파일의 다이제스트와 그 파일이 부르는 이름은 (장치, inode, 크기, mtime_ns, ctime_ns)를 표로 삼아 `Doc.freshness` 에 기억한다. 표가 같으면 다시 열지 않으므로 바뀐 것이 없을 때의 판정은 읽은 파일 수만큼의 `stat` 과 `recipe.json`·이력 읽기다. 기억은 지금 판정하는 빌드가 읽은 파일만큼이다. 찾을 자리의 목록도 글이 그대로면 다시 만들지 않는다. 바뀐 지 2초(`SETTLED_S`)가 안 된 파일은 기억하지 않는다. 굵은 시계의 한 눈금 안에 두 번 저장하면 표가 같을 수 있다.
  - 답은 원고 수정 시각과 같은 규칙으로 기억한다. 감시가 재면 10초, 요약이 재면 2초다. 새 쪽이 올라오면 답은 그 쪽의 것이 아니므로 쓰지 않는다. 그 문서의 빌드가 도는 동안에는 앞의 답을 그대로 둔다. pick은 그 자리에서 잰다.
  - Typst·HWP·Word 빌드는 쪽을 만든 파일의 다이제스트를 쪽 폴더가 아니라 메모리에 남긴다. 그 문서들은 서버가 뜰 때 다시 빌드하기 때문이다. Typst는 도우미가 읽었다고 답한 파일, HWP·Word는 문서 파일과 `fonts/` 의 글꼴이다. 링크로 바뀐 파일은 스냅숏에 들지 않으므로 없어진 것으로 본다.
  - 화면 빌드가 무엇을 읽었는지 모르면(recorder를 끈 문서, `recipe.json` 이 없는 옛 빌드, 앞의 실행이 만든 Typst·HWP·Word 쪽) 시각으로 가른다. 원고가 화면 빌드의 시작 시점 `src_mtime` 보다 새로우면 낡은 것이다. 차이가 1초가 안 되어도 그렇다. 빌드가 복사한 바로 뒤의 저장도 그 PDF에 없는 편집이기 때문이다. 1ms(`MTIME_NOISE_S`) 안의 차이만 숫자를 적고 읽을 때의 오차로 보고 넘긴다. 이때의 원고는 위의 파일 목록이다.

  판정이 참이면 "원고 수정됨 · N분 전" 배지가 뜨고, 이때만 [PDF 재빌드] 버튼이 강조된다. N은 `src_age_s`, 곧 원고 목록에서 가장 새 파일의 시각에서 온다. 옛 시각을 단 파일이 바뀐 때와 파일이 지워진 때에는 바뀐 시각을 알 수 없어 그보다 오래된 시간이 보인다. 브라우저 시계는 쓰지 않는다.

### 폴링 주기와 연결 끊김

- 뷰어는 탭이 보이는 동안 5초마다 라이트 meta를 부른다. `visibilitychange`(visible)와 `focus` 때도 부른다.
- 얇은 선에서는 폴링 자체가 짐이다. 책 한 권의 라이트 meta는 17 KB라 5초마다 부르면 100 kbit/s의 4분의 1을 쓴다. 그래서 1초 넘게 걸린 폴링 뒤에는 걸린 시간의 네 배를, 길어도 7초를 쉰다(`restAfter`). 서버가 묻지 않는 문서를 놓는 15초 안에 다음 폴링이 나간다. 답을 받지 못한 폴링 뒤에는 쉬지 않아 끊김은 평소 속도로 알아챈다. 탭이 다시 보이거나 네트워크가 돌아오면 그 전에 선이 느렸다는 기억을 버린다. 앞 연결이 말없이 죽었을 수 있어서다.
- 핀을 읽을 때는 `GET /api/pins?all=1` 의 답이 오기 시작하면 바로 `GET /api/pins/dropped` 를 청하고 둘을 함께 적용한다. 서버가 핀을 읽은 뒤라 그 사이 지운 핀이 두 목록에서 다 빠지지 않고, 긴 목록이 다 온 뒤에 왕복을 한 번 더 기다리지 않는다.
- 탭을 숨기면 요청 자체를 보내지 않는다.
- 두 번 연속 실패하면 연결 끊김 배지를 띄운다.
- 다른 사람이나 에이전트가 바꾼 핀은 이 5초 폴링으로 몇 초 안에 저절로 반영된다. [핀 다시 읽기]는 그 주기를 기다리지 않고 즉시 맞추는 용도로 남아 있다. 핀 목록 읽기가 실패하면 그 사이 핀이 바뀌지 않았어도 다음에 답을 받은 폴링이 목록을 다시 읽고 "핀 읽기 실패"를 거둔다.
- 점선 마크(`.est`)의 판정은 §위치 추정 (`est`)에 있다.

### 완료와 삭제 알림 구분

목록을 다시 그릴 때 직전에 열려 있던 핀이 사라졌으면, 뷰어는 사라진 이유를 가려 상태 줄에 알린다([viewer.md](viewer.md) §알림 자리).

1. `GET /api/pins?all=1`(열림+닫힘) 응답에 `done:true` 로 남아 있으면 "완료"로 알린다.
2. 아예 없으면 다른 사람이 `/drop` 한 것이다. `GET /api/pins/dropped` 로 누가 지웠는지 찾아 "#N 을 〈이름〉 가 삭제함"으로 알린다.

옛 구현은 이 둘을 가리지 않고 전부 "완료"로 알렸다. 그래서 공저자가 지운 핀도 작성자 화면에 "완료"로 떴다(실측).

## 위치 추정 (`est`)

핀 마크의 자리는 쪽 대비 비율이다. 원고가 바뀌어 PDF가 다시 빌드되면 그 자리가 지금 화면의 PDF와 안 맞을 수 있다. 그럴 가능성이 있으면 마크를 점선(`.est`)으로 그린다. **판정은 서버가 하고** `GET /api/pins` 의 `est` 불리언으로 싣는다. 뷰어는 받은 값을 그대로 그린다.

**상자를 받은 줄 핀도 점선이 꺼지지 않는다.** 줄 핀의 마크는 지금 화면 빌드에서 그 범위가 차지하는 영역으로 그리지만([domain.md](domain.md) §줄 핀의 상자 — 범위가 차지하는 영역), 그것이 추정을 지우지는 않는다. 점선이 말하는 것은 "재빌드로 이 자리가 밀렸을 수 있다"이고, 상자가 있다는 것은 "그 범위가 빌드가 읽은 줄에 그대로 서 있다"다. 서로 다른 사실이라 한쪽이 다른 쪽을 끄지 않는다. 영역을 구하지 못한 핀은 드래그 당시의 `frac` 을 그대로 그린다. 그 사각형은 핀을 찍은 빌드의 자리라서, `est` 가 거짓이면(화면 PDF가 그 빌드이거나 같은 원고의 빌드이고 줄 맞춤이 핀을 옮기거나 잃지 않았다) 핀의 글 위에 있고, 참이면 다른 글 위에 있을 수 있다. 그래서 뷰어는 상자 없는 줄 핀의 `est` 가 참이면 그 핀을 쪽 위에 그리지 않고 카드에 '과거 위치'를 보인다. 이 판단은 `est` 의 규칙을 바꾸지 않는다([viewer.md](viewer.md) §핀 마크의 조각, [ADR-0057](../adr/0057-line-boxes-where-the-anchor-stands.md) D6).

### 빌드 신원과 핀의 빌드

- **빌드 신원.** 빌드마다 `<state_dir>/builds.json` 에 `{build, src_hash, src_mtime, finished_at, seq}` 를 남긴다. 성공한 빌드를 최근 200개까지 보관한다. `build` 는 쪽 디렉토리 이름(`pages.cur` 값)이다.
- **`src_hash`** 는 빌드 사본의 원고 파일을 (상대경로, 내용)으로 해시한 값이다. 파일 목록은 `src_mtime` 과 같다. 즉 `diff/`·`diff_temporary/`, 점 디렉토리, 메인 PDF, 같은 빌드 루트 안의 다른 문서의 파일을 뺀다. 그 빌드가 읽은 그림 세트 파일과 다른 LaTeX 문서의 메인 `.tex` 는 넣는다. 읽은 파일은 컴파일 뒤에야 알 수 있으므로, 빌드는 사본의 모든 파일을 컴파일 전에 해시해 두고 컴파일 뒤에 `.fls` 로 고른다(위의 훑기와 같은 훑기다). 그래서 빌드 직후의 `src_hash` 는 같은 원고를 질의 때 다시 잰 지문과 같다. mtime은 넣지 않는다. 내용이 같으면 레이아웃도 같기 때문이다.
- **Typst와 HWP·Word의 `src_hash`** 는 앞 16자가 등록한 빌드 루트와 메인 파일 경로의 해시이고, 뒤 16자가 위 원고 해시의 뒤 절반이다. 그래서 경로나 내용 가운데 하나만 달라도 다른 값이고, 앞 절반만으로 같은 등록인지 알 수 있다. Typst의 입력 목록에는 메인과 그 안에서 불러온 파일이 모두 들어간다. 같은 트리에서 `first/main.typ`가 불러오던 `second/main.typ`를 메인으로 바꾸면 파일 내용과 PDF 이름은 같아도 지면이 달라질 수 있다.
- **핀의 `pdf_build`.** 드래그할 때 화면에 있던 빌드 id다(pick 응답의 `pdf_build`). 핀을 만들 때와 위치를 다시 잡을 때(`loc` 에 `frac` 이 있을 때) 남긴다. 메모나 범위 텍스트 편집은 바꾸지 않는다.

### 판정 규칙

```text
est = (pin.pdf_build ≠ 지금 빌드 그리고 두 빌드의 src_hash 가 다름) 또는 sync 가 moved/lost
```

- 해시가 없으면 빌드 시작 `src_mtime` 으로 비교한다.
- 그 빌드를 이력에서 못 찾으면 추정(점선)으로 본다. 모르는 채 실선으로 그리는 편이 더 해롭기 때문이다.
- `pdf_build` 가 없는 옛 핀은 서버가 epoch 수치로 판정한다. 옛 필드명 `frac_build` 는 `pdf_build` 와 같은 뜻으로 읽는다. 찍은 시각 `at` < `built_at` 이고, 지금 빌드를 시작할 때의 `src_mtime` > `at` 이면 추정이다. `edited_at` 은 보지 않는다.

실행 정본은 [`src/limn/pins/location/estimation.py`](../../src/limn/pins/location/estimation.py)의 `pin_est`·`legacy_est`(순수 판정, 시계를 읽지 않는다)와, 같은 원고의 빌드를 가리는 [`src/limn/builds/queries.py`](../../src/limn/builds/queries.py)의 `position_basis`, 문서의 빌드 이력을 한 번 읽어 그 재료(`EstContext`)를 만드는 [`src/limn/pins/location/lookup.py`](../../src/limn/pins/location/lookup.py)의 `est_context`다. `GET /api/pins`가 문서마다 이력을 한 번만, 목록에 핀이 있는 문서만 읽는 것은 [`src/limn/pins/listing/projection.py`](../../src/limn/pins/listing/projection.py)의 `pins_payload`가 정한다.

### 기동 때 지금 빌드 등록

서버는 이력을 채우기 전에 문서 키에 남은 쪽이 지금 등록한 원고의 것인지 확인한다(`page_validity.check_startup_publication`). 같은 키의 경로를 `First/main.tex`에서 `Second/main.tex`로 바꾸면 PDF 이름과 파일 수정 시각이 같을 수 있다. 그래서 이름과 시각만으로는 재사용하지 않는다.

빌드는 등록한 빌드 루트와 메인 파일 경로의 해시를 자기가 남기는 다이제스트의 앞 절반에 적는다. LaTeX는 `recipe.json`의 `cold`(§빌드 방식이 바뀌면 처음부터), Typst·HWP·Word와 보기 전용 PDF는 이력의 `src_hash`다(§빌드 신원과 핀의 빌드). 같은 등록인지는 이 앞 절반으로만 정한다. 원고의 글, 도구, 쓰다 만 PDF는 같은 문서에서도 바뀌므로 다르다는 것이 다른 원고라는 근거가 되지 않는다([ADR-0088](../adr/0088-registration-in-build-digests.md) D1·D2).

| 남은 쪽 | 화면 | 기동 빌드 |
| --- | --- | --- |
| 같은 등록의 것이다 | 그 쪽을 보인다. 이어지는 빌드가 실패해도 그대로 두고 실패는 빌드 상태로 알린다 | `--no-build` 면 하지 않는다 |
| 같은 등록의 것인데 LaTeX 빌드 방식이 바뀌었거나(도구, latexmkrc, 곁도구의 스타일 파일, 서버가 latexmk에 주는 스위치) Typst·HWP·Word 원고가 그 빌드와 다르다 | 위와 같다 | `--no-build` 여도 한다 |
| 다른 등록의 것이거나 확인할 근거가 없다 | 보이지 않는다 | `--no-build` 여도 한다 |

- LaTeX는 `recipe.json`의 메인 파일 상대 경로도 확인한다. 엔진 줄과 프로젝트 설정은 마지막 빌드 사본에서 읽는다. 그래서 본문만 고친 원고는 빌드 방식이 바뀐 것으로 보지 않고, `--no-build` 면 빌드하지 않는다. 화면에는 원고가 더 새롭다는 표시가 남는다(§원고 변화 감지).
- Typst와 HWP·Word는 발행본의 입력 목록에 메인 파일이 있는지도 확인한다. 고친 원고가 아직 컴파일되지 않거나 쓰다 만 상태여도 마지막 성공본이 화면에 남는다. 원고 감시는 서버가 뜬 뒤의 변화만 보므로, 서버가 꺼진 동안 고친 원고는 기동 때 빌드한다. 원고는 한 번만 훑어 비교와 고쳐 적기에 함께 쓴다.
- 보기 전용 PDF는 쪽 폴더의 PDF 사본과 원본의 내용이 같으면 경로와 상관없이 같은 문서로 본다(§보기 전용 PDF 문서).
- 기동 때 원고에서 추정해 채운 이력은 근거로 쓰지 않는다. 다만 이력이 없거나 깨졌어도 원본과 내용이 같은 보기 전용 PDF는 추정이 아니라 확인한 것이므로, 새로 올리는 항목에 확인한 지문을 적는다.
- `--doc` 없이 LaTeX 문서 하나를 띄운 서버는 기동 빌드가 끝나기를 기다린다. 빌드가 실패해도 보일 쪽이 있으면 그 쪽으로 뜨고 실패는 빌드 상태로 알린다. 빌드 로그는 터미널에도 낸다(표준 오류의 경고). 보일 쪽이 없으면 빌드 로그를 내고 기동을 거절한다. 옛 `pages/` 배치의 쪽은 어느 원고의 것인지 적혀 있지 않으므로 보일 쪽으로 치지 않는다. Typst 문서는 `--doc` 없이 띄워도 서버가 먼저 뜨고 빌드는 뒤에서 돈다. 실패는 빌드 상태로만 알린다.
- 앞 절반에 경로를 두지 않은 옛 다이제스트는 어디가 달라졌는지 알려 주지 않으므로 전체가 같을 때만 근거가 된다. 경로를 다른 값과 섞어 센 LaTeX `cold`와 Typst `src_hash`는 같은 방식으로 다시 계산해 비교한다. LaTeX의 옛 `cold`는 그것을 적은 판들이 latexmk에 준 스위치로 계산한다(`engine.EARLIER_SWITCHES`). 경로를 세지 않은 LaTeX `cold`는 이력의 마지막 성공본과 원고 지문까지 같아야 하고, 이때 빌드 루트 안의 상대 경로와 원고 내용까지 같은 사본은 구분하지 못한다. 경로를 세지 않은 Typst 지문은 근거가 되지 않아 한 번 새로 빌드하고, 그 발행본의 핀은 새 빌드에서 위치를 추정으로 표시한다. 단일 문서의 옛 `pages/` 배치는 [기존 이행 절차](operations.md)를 따른다.
- 옛 다이제스트나 PDF 내용으로 같은 문서임을 확인한 쪽은 그 기동 때 앞 절반에 경로를 둔 다이제스트로 고쳐 적는다. LaTeX는 그 쪽 폴더의 `recipe.json`, Typst와 보기 전용 PDF는 `builds.json` 이다. 필드는 더하지 않는다. LaTeX에는 그 쪽을 만든 스위치로 센 값을 적는다. 그 스위치는 지금과 다르므로 그 기동이 쪽을 보이면서 처음부터 다시 만든다. `--no-build` 여도 한다. 그래서 새로 빌드한 적이 없는 발행본도 다음에 도구나 원고가 바뀌었을 때 화면에 남는다. 이력에서 같은 옛 값을 가진 다른 빌드도 함께 고쳐, 같은 원고의 빌드끼리는 계속 같은 값이다. 쓰지 못하면 경고만 남기고 쪽은 그대로 보인다([ADR-0088](../adr/0088-registration-in-build-digests.md) D3·D4).
- 0.5.1 이하의 판은 이 형식을 읽지 못한다. 그 판으로 되돌리면 LaTeX와 Typst는 첫 기동에 쪽을 가리고 `--no-build` 여도 다시 빌드한다. `--doc` 없이 띄운 LaTeX 문서 하나는 그 빌드가 실패하면 기동하지 않는다. 핀과 이력은 그대로다.

쪽을 보이지 않는 동안 현재 문서의 쪽 목록은 비고, 빌드 이름 없이 받는 PDF는 404를 돌려준다. 빌드가 실패해도 이 상태를 유지한다. 이전 쪽 폴더와 `pages.cur`는 새 발행이 끝날 때까지 그대로 두며, 이름을 지정한 과거 발행본은 원래의 보존 규칙을 따른다.

옛 인스턴스가 만든 지금 빌드는 이력에 없을 수 있다. 기동 때 이 빌드를 이력에 한 번 올린다. 원고가 그 빌드 뒤로 안 바뀌었으면(`src_mtime` ≤ 빌드 기준 시각) 지금 원고의 지문을 그 빌드의 지문으로 삼는다. 그래야 기동 뒤 첫 핀이 원고를 안 바꾼 재빌드에서 점선으로 오탐되지 않는다.

### 왜 서버가 판정하는가

뷰어가 벽시계로 판정하면(`at`·`edited_at` 을 `built_at`·`build_src_mtime` 과 비교) 세 갈래로 틀린다.

1. 시간대 없는 `at` 을 브라우저가 현지 시각으로 푼다. 시간대에 따라 어긋난 마크가 실선으로, 방금 찍은 핀이 점선으로 그려진다.
2. 메모만 고쳐도 점선이 꺼진다.
3. 원고를 고친 뒤 옛 PDF 위에서 찍은 핀은 판정에 들어가지 못한다.

서버가 판정하므로 브라우저의 시간대와 관계없이 같은 마크가 같은 결과를 낸다.

## 보기 전용 PDF 문서

`--doc` 으로 연 `.pdf` 문서는 LaTeX 빌드가 없다. 대신 감시 스레드가 3초마다 그 PDF의 서명 `<mtime_ns>:<크기>:<inode>` 를 본다. 쪽을 그린 때의 값(`docs/<키>/pdf_sig.txt`)과 다르면 백그라운드로 쪽을 다시 그린다.

- 서명에 inode가 들어 있는 이유는 같은 크기의 두 번째 버전이 첫 버전과 같은 시각 틱 안에 떨어질 수 있어서다. 커널은 수정시각을 거친 시계 틱(수 ms) 단위로 올리므로 `mtime_ns:크기` 만으로는 두 버전이 같은 값이 되고, 감시가 첫 버전을 그려 서명을 적은 뒤에 온 두 번째 버전은 파일이 다시 바뀔 때까지 화면에 오르지 못한다. 저장·내보내기 도구는 대개 새 파일을 쓰고 이름을 바꿔 덮어쓴다(원자적 교체). 새 파일은 옛 파일이 inode를 쥔 동안 만들어지므로 연속한 두 버전은 inode가 달라 서명이 다르다. 핀 목록의 변경 표시값 `pins_rev`(§자동 동기화)가 같은 이유로 같은 형식이다.
- **알려진 한계.** 같은 파일을 제자리에서 덮어쓰는 도구(`cp` 로 덮어쓰기 등)가 같은 시각 틱 안에 같은 크기로 두 번 쓰면 세 값이 모두 같아 두 번째 버전을 놓친다. 막으려면 서명을 적을 때 수정시각이 지금과 한 틱 이내인 파일을 불확실로 표시하고 다음 차례에 내용 해시로 다시 확인해야 한다(git이 racy-git 문제를 다루는 방식). 보기 전용 PDF에는 크기 상한이 없어 그 해시가 큰 파일을 되풀이해 읽게 되고, 걸리는 경우는 드물어서 두지 않는다. 제자리 쓰기를 하는 도구가 실제로 걸리면 그때 정한다.
- 문서는 기동할 때 등록한 그 파일이다. pull이나 동기화가 PDF 자리나 거기까지 가는 폴더 자리에 심볼릭 링크를 놓으면 링크를 따라가지 않고 PDF가 없는 것으로 본다. 쪽은 마지막 버전 그대로 남고, 제자리에 파일이 돌아오면 감시가 다시 그린다.
- 서명 형식이 바뀐 버전으로 올리면 `pdf_sig.txt` 의 옛 값은 새 값과 달라 보인다. 첫 감시 차례에 한 번 다시 그리고 새 형식을 적은 뒤로는 조용하다.
- 다시 그리기(`builds/pdf_document_service.py` 의 `render_pdf_doc`)는 LaTeX 문서와 같은 빌드 경로(`run_tracked`)를 탄다. 그래서 `GET /api/build?doc=<키>` 의 `state`, `phase:"render"`, `build_seq`, 빌드 이력이 LaTeX 문서와 똑같이 움직인다. 뷰어도 재빌드가 끝난 것처럼 화면을 바꾼다.
- 지문(`src_hash`)은 앞 16자가 등록한 폴더와 PDF 경로의 해시이고, 뒤 16자가 쪽을 그린 PDF 사본의 내용 해시에서 온다. 감시가 기록하는 서명도 그 사본을 만들 때 연 원본 파일에서 잰 값이다. 그래서 빌드 이력과 화면은 같은 버전을 나타내고, 렌더 도중 원본이 다음 버전으로 교체되면 다음 감시 차례가 그 버전을 따로 그린다. 바뀐 PDF 위의 옛 핀은 점선(추정)이 된다(§위치 추정 (`est`)). 이 비교에는 내용 쪽 절반만 쓴다. 쪽의 모양은 PDF의 내용만으로 정해지므로 같은 PDF를 다른 경로로 옮겨도 핀은 실선이다.
- 기동할 때는 원본 PDF와 쪽 폴더에 있는 PDF 사본의 내용 해시를 한 번씩 계산해 비교한다. `pdf_sig.txt`에는 실패한 시도의 서명도 남아 있어 이 값만으로 어느 PDF를 그렸는지 확인할 수 없다. 두 파일이 같으면 그 쪽을 보이고, 이력에 지금 경로가 없으면 적는다. 다르거나 원본을 읽을 수 없으면 화면 빌드의 `src_hash` 앞 절반이 지금 등록한 경로인지 본다. 맞으면 같은 문서가 바뀐 것이므로 마지막 성공본을 보이면서 새로 그린다. 다른 프로그램이 원본을 쓰는 도중이라 그리기에 실패해도 그 쪽이 남고, 파일이 온전해지면 감시가 새로 그린다.
- 앞 절반이 다른 경로이거나 경로를 적지 않은 옛 지문이면 문서 키가 다른 PDF를 가리키게 된 경우와 구분할 수 없다. 그래서 새 발행 전까지 쪽 목록은 비고 빌드 이름 없는 `/pdf`는 404를 돌려준다. 빌드 이름을 지정한 과거 발행본은 보존 기간 동안 계속 읽을 수 있다. 실패한 서명 그대로라면 감시가 그리기를 되풀이하지 않으며, 이전 발행본을 가린 채 다시 시작해도 파일이 바뀌어야 다시 시도한다.
- `stale_build` 는 늘 `false` 다. 이 PDF가 LaTeX 문서의 빌드 루트 안에 있어도 그 LaTeX 문서의 `stale_build` 는 이 PDF의 재저장으로 켜지지 않는다. 그 LaTeX 문서가 이 PDF를 읽었을 때만 켜진다(§원고 변화 감지).
- `POST /api/rebuild?doc=<키>` 는 `400` 이다.

보기 전용 문서의 pick과 핀 규칙은 [api.md](api.md) §보기 전용 PDF 문서의 pick·핀에 있다.

## 그림 문서

`--doc` 의 경로가 `.limnmap.json` 인 문서는 그림 저장소가 낸 PDF와 요소 지도를 가져온다. 인스턴스 소유자가 빌드 명령을 정하지 않은 그림 문서에서 Limn은 그림 저장소의 코드를 실행하지 않는다. 정했으면 그 실행 파일 하나를 돌린 뒤 같은 규칙으로 가져온다(§그림 문서의 빌드 명령). 지도 형식은 [api.md](api.md) §그림 요소 지도 (`limn-figure-map/1`), 문서 폴더의 뜻은 [domain.md](domain.md) §그림 문서에 있다.

감시 스레드는 보기 전용 PDF와 같다. 3초마다 지문을 재고, 가져온 뒤나 미룬 뒤에는 그 지문을 `docs/<키>/pdf_sig.txt` 에 적는다.

```text
지문 = <지도 mtime_ns>:<지도 크기>:<지도 inode>:<지도 해시>|<PDF mtime_ns>:<PDF 크기>:<PDF inode>
```

- 지도 쪽은 `mtime_ns:크기:inode` 에 지도 바이트의 SHA-256 앞 32자(`<지도 해시>`)를 붙인 것이다. 지도는 16 MiB 상한이라 매 차례 읽어도 길어야 몇 ms다. 내보내기 도구가 지도를 쓴 바로 뒤 같은 파일을 제자리에서 고쳐 쓰면(`pdf_sha256` 만 바꾸면 16진 문자열의 길이가 같아 크기도 같다) 두 번째 쓰기가 같은 시각 틱에 떨어져도 바이트가 다르므로 지문이 다르다. 해시가 없으면 지문이 같아, 그림 문서는 `pdf_mismatch` 로 미룬 채 다음 변경까지 멈춘다. 지도를 해석하는 일은 지문의 지도 쪽이 바뀐 차례에만 한다.
- PDF는 지도가 가리키는 파일이고 `stat` 만 본다(`mtime_ns:크기:inode`). 원자적 교체는 inode가 달라 보이지만, 같은 시각 틱 안의 같은 크기 제자리 덮어쓰기는 보기 전용 PDF와 같은 한계로 놓친다(§보기 전용 PDF 문서). 지도를 받지 않았거나, 지도가 가리키는 PDF가 문서 폴더 밖이거나 없으면 PDF 쪽은 `-` 다.
- 지도를 받을지는 지도 바이트만으로 정해지므로 지도 파일마다 하나만 기억한다. 기억하는 것은 지도의 지문과 지도의 `pdf` 이름(받지 않은 지도는 없음)뿐이고, 해석한 지도 전체는 들고 있지 않는다. `src.file` 이 문서 폴더 밖으로 이어지는 스크립트를 가리켜도 지도는 받는다. 그 스크립트는 pick이 읽을 때 따로 판정한다([domain.md](domain.md) §그림 문서). `impl.file` 은 열리지 않는 데이터라 모양만 본다. 같은 지도를 폴더가 다른 두 문서로 등록하면 지도 판정은 같고, 문서마다 다른 것은 지도의 `pdf` 가 그 문서 폴더 안인지뿐이다.
- 가져오는 중인 문서(빌드 잠금을 쥔 동안)는 그 차례에 아무 파일도 보지 않는다. 가져오기는 잠금을 놓기 전에 지문을 적으므로, 다음 차례는 그 지문에서 이어 본다. 지문이 바뀌었으면 감시도 그 잠금을 쥔 채 두 파일을 읽고 미룸을 적는다. 그래서 지문은 늘 잠금 아래에서만 적힌다(§그림 문서의 빌드 명령의 실패한 실행이 남긴 쌍).
- 지문이 적힌 값과 다르면 지도와 PDF를 한 번씩 읽어 검사한다. 아래 순서로 보고, 처음 어긋난 것이 서버 로그의 이유 코드가 된다. 지도가 검사를 통과하는지(`map_rejected`, 지도의 모양만 본다), 지도의 `pdf` 가 문서 폴더 안인지(`pdf_outside`), 그 PDF가 있고 열리는 일반 파일인지(`pdf_missing`), 64 MiB를 넘지 않는지(`pdf_too_large`), PDF 바이트의 SHA-256이 `pdf_sha256` 과 같은지(`pdf_mismatch`) 본다.
- 하나라도 어긋나면 이번 차례는 빌드하지 않고 실패도 기록하지 않는다. 화면은 앞 빌드 그대로다. 그때 본 지문만 적고 이유를 서버 로그에 한 줄 남긴다. 적는 지문은 다음 차례의 감시가 재는 값과 같은 규칙으로 만든다. PDF는 잴 수 있지만 열리지 않으면 잰 값을 적고, 다음 차례는 방금 읽은 지도의 판정을 쓴다. 그래서 두 파일 중 하나가 다시 바뀌어야 다시 본다. 생산자가 PDF를 먼저 쓰고 지도를 나중에 쓰는 사이의 틈이 여기에 걸린다. 쓰는 순서가 거꾸로여도 두 파일이 맞는 차례에 가져온다. PDF가 64 MiB를 넘어도 같다 — 지도가 가리키는 파일이므로 해시를 보기 전에 크기부터 보고, 넘으면 그 바이트를 끝까지 읽지 않은 채 미룬다.
- 맞으면 검사한 바이트 그대로 쪽을 그린다. 그래서 검사한 PDF와 화면의 PDF가 어긋날 수 없다. 새 `pages-<build>/` 에는 쪽 이미지, PDF 사본(지도 이름에서 `.limnmap.json` 을 뺀 `<이름>.pdf`), 지도 사본 `figmap.json`, 지도가 가리키는 스크립트의 줄 `source.json`(§빌드가 읽은 원고 줄)이 함께 있다. 쪽 폴더는 지금 것과 바로 앞 것을 남기므로, 옛 빌드 화면에서 한 드래그는 그 빌드의 지도로 읽는다. 변경 보기의 겹쳐 보기도 이 두 폴더를 쓴다. 바로 앞 빌드는 화면 빌드보다 이름(시각, 같은 초면 `-<n>`)이 앞선 쪽 폴더 가운데 가장 늦은 것이다. 그래서 쪽을 다 그렸지만 아직 `pages.cur` 를 옮기지 않은 새 폴더는 앞 빌드가 되지 않는다([viewer.md](viewer.md) §변경 보기).
- 빌드 경로는 보기 전용 PDF와 같은 `run_tracked` 다. 그래서 `build_seq`, 빌드 이력, 뷰어의 쪽 교체가 LaTeX 빌드와 똑같이 돈다. PDF와 지도의 SHA-256을 차례로 이어 다시 해시한 앞 32자가 두 파일의 내용 지문이다. 이력의 `src_hash`는 등록한 문서 폴더와 지도 경로에 이 내용 지문을 더해 해시한 앞 32자다. 같은 지도라도 문서 폴더가 바뀌면 그림을 그린 스크립트의 위치가 달라질 수 있다. 등록 경로나 두 파일 중 하나가 바뀌면 옛 핀은 점선(추정)이 된다(§위치 추정 (`est`)).
- 쪽 그리기가 실패하면 보기 전용 PDF처럼 같은 파일로 되풀이하지 않는다.
- 새 빌드가 화면에 오르면(쪽 폴더가 바뀐 뒤, 그 빌드를 기록하기 전에) 디스크의 `pins.md` 를 한 번 다시 쓴다. 그림 핀의 `요소 잃음` 은 저장하지 않는 읽기 시점 계산이라, 핀을 쓰지 않으면 디스크 파일이 옛 지도 기준으로 남기 때문이다. 쓰는 것은 `pins.md` 하나뿐이고 `pins.jsonl` 과 `rev` 는 그대로다. 다시 쓰기가 실패하면 옛 파일이 남고 가져오기는 그대로 성공한다(오류는 서버 로그에 남는다). 기동 때 가져오기도 같은 경로다. LaTeX 빌드와 보기 전용 PDF 렌더는 이 경로를 타지 않는다([api.md](api.md) §그림 핀의 행).
- 지도의 쪽 수가 PDF의 쪽 수와 달라도 가져온다. PDF에 없는 쪽의 지도 항목은 쓰이지 않는다.
- 지도 파일이 사라지면 아무것도 하지 않는다. 화면은 마지막으로 가져온 그림이다. 지도가 없는 채로는 서버가 뜨지 않는다([instances.md](instances.md) §여러 문서 (`DOCS=`)). 빌드 명령이 있는 문서만 예외다(§그림 문서의 빌드 명령의 새 클론).
- 지도는 등록할 때 심볼릭 링크를 모두 푼 경로에서 읽는다. 그 자리가 나중에 심볼릭 링크로 바뀌면 따라가지 않고, 지도가 없을 때처럼 아무것도 하지 않는다. PDF는 지도의 `pdf` 를 마지막 조각까지 심볼릭 링크를 모두 푼 뒤, 그 대상이 문서 폴더 안이고 점으로 시작하는 이름 아래도, 원고 안에 둔 상태 폴더 아래도 아닐 때만 받는다([domain.md](domain.md) §그림 문서). 그래서 폴더 안의 링크를 거친 PDF는 읽고, 폴더 밖으로 이어지는 링크는 `pdf_outside` 다. 읽을 때는 푼 경로를 링크를 따라가지 않고 연다. 검사한 뒤 그 자리가 링크로 바뀌었으면 이번 차례는 읽지 않는다(`pdf_missing`). 지도는 16 MiB까지만 읽는다. PDF는 64 MiB까지만 읽는다. 실행이 해석해 들고 있는 빌드 지도는 16개, 그 사본의 바이트 합 64 MiB까지이고, 넘으면 오래된 것부터 버리되 가장 새로 읽은 것은 남긴다.
- 기동 때는 먼저 `pages.cur`가 가리키는 쪽 폴더의 PDF와 지도 사본, 지금 등록한 경로로 `src_hash`를 계산해 그 발행본의 이력과 대조한다. 일치하면 새로 내보내는 중에 두 파일이 어긋나거나 나중에 빌드가 실패해도 마지막 정상 그림을 계속 보여 준다. 감시가 미룬 쌍도 `pdf_sig.txt`에 남기므로 이 파일로는 출처를 확인할 수 없다.
- 내용 지문만 있는 옛 발행본은 사본이 이력과 맞고 현재 지도와 PDF도 검사를 통과해 두 사본과 각각 같을 때만 재사용한다. 이 경우 경로만 다른 동일한 사본은 구분하지 못한다. 같은 쌍을 그대로 유지하는 명령 빌드는 옛 지문을 보존한다. 새로 발행하면 경로를 포함한 지문을 쓰므로 옛 핀이 추정으로 표시될 수 있다.
- 출처가 다르거나 확인할 수 없으면 새 발행 전까지 현재 쪽 목록은 비고 빌드 이름 없는 `/pdf`는 404를 돌려준다. 기동 때 추정해 채운 이력도 출처의 근거로 쓰지 않는다. 이름을 지정한 과거 발행본은 기존 보존 규칙에 따라 읽을 수 있다. 이 확인은 기동할 때만 한다. 실행 중 감시가 가져오기를 미루면 마지막 정상 그림을 유지한다.
- 기동 때는 감시 지문이 바뀌었거나 현재 쪽 이미지가 없을 때 가져온다. `--no-build` 는 이 가져오기에 적용하지 않는다. 빌드 명령이 있는 문서는 기동 때 명령을 먼저 돌린다. `--no-build` 면 쪽이 있고, 마지막 빌드가 성공했고, 명령이 밀리지 않았을 때만 명령 없이 이 규칙으로 가져온다(§그림 문서의 빌드 명령의 언제 도는가).
- `stale_build` 는 늘 `false` 다. 이 문서의 폴더가 LaTeX 문서의 빌드 루트 안에 있어도 그 LaTeX 문서의 `stale_build` 는 이 문서의 재렌더로 켜지지 않는다. 그 LaTeX 문서가 그 파일을 읽었을 때만 켜진다(§원고 변화 감지). 빌드 명령이 없는 문서의 `POST /api/rebuild?doc=<키>` 는 보기 전용 문서처럼 `400` 이다. 그림을 고쳤으면 그림 저장소에서 다시 렌더한다. 빌드 명령이 있는 문서는 재빌드 요청을 받아 명령을 돌린다(§그림 문서의 빌드 명령).
- 감시가 아닌 경로로 추적 빌드가 그림 문서를 가져오다 두 파일이 맞지 않으면, 실패를 `BuildAborted("figure_unready")` 로 기록한다(§빌드 결과).
- 이 문서의 핀이 `ref` 와 함께 검토 대기로 닫히면, 닫기를 쓰기 전에 원격 main을 한 번 당기고(`--git-pull` 일 때, §자동 확인의 라운드 규칙 그대로) 감시의 한 차례를 기다린다(`refresh_watched_now`). 이 라운드는 다른 라운드나 LaTeX 빌드가 잠금을 쥐고 있으면 미루지 않고 기다린다. 감시 스레드가 이미 가져오는 중이면 그 빌드 잠금이 풀리기를 기다린다. 지도와 PDF가 맞으면 감시와 같은 배경 가져오기를 시작하고 그것이 끝나기를 기다린다. 맞지 않거나 바뀐 것이 없으면 아무것도 하지 않는다. 빌드 명령이 있는 문서는 그 라운드가 당겼거나 새것이 없었으면(거절이 아니면) 명령이 밀리지도 돌지도 않을 때까지 기다린다. 명령이 밀렸고 잠금이 비었으면 닫기가 명령 빌드를 건다(`sync/run.py` 의 `settle_command`). 앞선 라운드가 당긴 뒤 아직 명령을 걸지 않았거나, LaTeX 재빌드의 당기기가 HEAD를 옮겼을 때도 그렇다. 기다림은 모두 합쳐 30초(`REFRESH_BUDGET_S`)까지이고, 빌드 명령이 있는 문서는 여기에 `--build-timeout` 을 더한다. git 호출마다 남은 시간만 준다. merge만 다르다(§pull 단계 5). 남은 시간이 없으면 시작하지 않고, 시작했으면 끊지 않는다(`sync/run.py` 의 `Within`). 시간이 다 되면 닫기는 그대로 쓰이고, 하던 merge와 그 라운드, 가져오기, 명령 빌드는 혼자 끝난다. 그래서 "처리됨" 알림이 60초 자동 확인과 3초 감시를 기다리지 않는다([api.md](api.md) §닫을 때 사유 남기기). 보기 전용 PDF도 같다(바뀌었으면 다시 그린다).

그림 핀을 닫기 위해 파일을 갱신하면 남은 시간 안에 빌드 잠금을 잡고 로컬 PDF와 지도를 다시 검사한다. 감시 지문은 가져오기를 미룬 쌍에도 남고 PDF의 제자리 덮어쓰기를 놓칠 수 있어 발행 여부를 판단하기에 부족하다. 닫기 성공 응답의 `publication`은 다음과 같다.

- `current` — 지도의 `pdf_sha256`이 맞고 두 파일이 현재 쪽 폴더의 사본과 각각 같다.
- `pending` — PDF와 지도가 어긋나거나(`pdf_mismatch`) 지금 쌍이 아직 발행되지 않았음을 확인했다. 쪽 폴더에 지도 사본이 없는 경우도 여기에 든다.
- `unknown` — 당기기·빌드·가져오기가 실패했거나 시간이 다 됐거나 대조할 수 없다.

갱신에 실패해도 마지막 정상 발행본을 유지하고 핀은 닫는다. 이 값은 핀에 저장하지 않으며 원격 `ref`의 결과물이 발행됐는지는 알려 주지 않는다.

### 그림 문서의 빌드 명령

많은 그림 저장소가 렌더한 PDF와 지도를 커밋하지 않는다. 그러면 머지로 서버 체크아웃에 오는 것은 그림 코드뿐이라, 누군가 서버에서 렌더를 돌리기 전까지 화면은 옛 그림이다. 인스턴스 소유자는 그런 그림 문서에 빌드 명령 하나를 정할 수 있다. 결정과 그 이유는 [ADR-0059](../adr/0059-figure-document-builds.md)다.

- **정하는 사람.** 인스턴스 소유자만 정한다. 설정 키 `DOC_BUILDS="<키>=<경로>;…"`, 관리 명령 `limn doc build <이름> <키> <경로>`(지우기는 `--clear`)와 문서를 더하면서 정하는 `limn doc add … --build <경로>`, 서버 인자 `--doc-build KEY=PATH`(반복, `limn run` 이 설정에서 넘긴다)다([instances.md](instances.md) §그림 문서의 빌드 명령 (`DOC_BUILDS=`), [operations.md](operations.md) §실행 인자). 저장소의 파일이나 지도가 명령을 지목하는 길은 없다. 명령이 없는 그림 문서는 이 절 밖의 규칙 그대로다.
- **명령이 될 수 있는 파일.** `--manuscript` 기준 상대 경로이고, 심볼릭 링크를 모두 푼 대상이 원고 트리 안의 실행 가능한 일반 파일이어야 한다. 원고 폴더 밖, 점으로 시작하는 이름 아래, 상태 폴더 안은 원고 트리가 아니다(`platform/files.py` 의 `executable_in_tree`, [api.md](api.md) §요청 형식과 경계). 키는 그 실행의 그림 문서여야 하고 한 번만 온다. 서버는 기동 때 검사해 어긋나면 뜨지 않고(`administration/serve_documents.py` 의 `pick_doc_builds`), 명령을 돌리기 직전에 다시 검사한다. 인스턴스 관리자도 설정할 때와 `limn run` 때 같은 규칙으로 먼저 거른다.
- **실행 계약.** 셸 없이 `argv = [링크를 푼 경로]` 로 돌리고 인자를 주지 않는다. 인자가 필요하면 저장소가 래퍼 스크립트를 둔다. 작업 폴더는 문서 폴더(`ROOT::지도` 의 `ROOT`, 아니면 지도 폴더)다. 표준 입력은 `/dev/null` 이다. 환경은 서버 환경에서 git 호출과 같이 `GIT_*` 변수를 뺀 것이다(§git 프로세스: ssh 전송 변수만 남고 `GIT_TERMINAL_PROMPT=0` 이 붙는다). `PATH`·`HOME` 은 그대로라 홈 디렉토리의 툴체인(가상 환경, 글꼴, 브라우저)을 쓴다. 제한 시간은 `--build-timeout` 이고, 넘으면 latexmk처럼 프로세스 그룹째 죽인다. 명령이 스스로 끝나면 그때가 끝이다. 배경에 남긴 프로세스는 기다리지 않고 같은 그룹째 끝내므로, 렌더를 배경으로 돌리는 스크립트는 `wait` 로 끝을 기다려야 한다. 표준 출력과 표준 오류를 합친 출력의 마지막 40줄(4000자까지)을 빌드 로그로 남긴다. 빌드 사본이 아니라 서버가 쓰는 체크아웃에서 돈다. 그림 저장소의 상대 경로·캐시·가상 환경과 지도의 `src` 가 그 체크아웃을 기준으로 놓여 있기 때문이다.
- **언제 도는가.** 감시는 명령을 돌리지 않는다.

  | 계기 | 명령 |
  | --- | --- |
  | 기동 | `--no-build` 가 아니면 돈다. `--no-build` 면 LaTeX 문서처럼 화면이 체크아웃에 뒤처졌을 수 있을 때만 돈다(`builds/run.py` 의 `command_due_at_startup`). 가져온 것이 없거나(디스크에 지도가 없거나 지금 해상도의 쪽 이미지가 없다), 마지막 빌드가 실패했거나(재시작마다 한 번 다시 시도한다), 명령이 밀렸으면(아래) 돈다. 그 밖에는 돌지 않고 디스크의 쌍을 기동 규칙으로 가져온다 |
  | `--git-pull` 라운드 | fast-forward(`ok`)든 새것이 없든(`up_to_date`) 명령이 밀렸으면 돈다. 건너뜀·오류 라운드는 돌리지 않는다(§자동 확인) |
  | LaTeX 재빌드의 pull 뒤 | 그 pull이 `ok`·`up_to_date` 이면 명령이 밀린 그림 문서마다 돈다(`sync/run.py` 의 `start_due_commands`) |
  | `POST /api/rebuild?doc=<키>` | 돈다. 권한은 지금의 재빌드 권한 그대로다. `?force=1` 이면 쌍이 화면 빌드와 같아도 새 빌드로 가져온다 |
  | 그림 핀의 `ref` 닫기 | 닫기가 돌리는 라운드가 거절되지 않았으면, 명령이 밀렸을 때 돈다. 닫기는 명령이 밀리지도 돌지도 않을 때까지 기다린다(위 닫기 규칙, 상한은 30초에 `--build-timeout` 을 더한 값) |

  **밀렸다**는 것은 명령이 마지막으로 돈 커밋이 지금 체크아웃한 커밋과 다르거나, 그때 돈 명령의 경로가 지금 정한 경로와 다르거나, 시작한 실행이 끝나지 않았다는 뜻이다(`builds/figure.py` 의 `command_due`). 그 커밋은 실행이 시작할 때 체크아웃한 커밋이고, 실행이 끝날 때(종료, 시간 초과, 시작 실패) 명령의 경로와 함께 상태 폴더의 `docs/<키>/command_head.txt` 에 적는다(첫 줄 커밋, 둘째 줄 경로). 그래서 `limn doc build … --restart` 로 명령을 바꾸면 같은 커밋이어도 `--no-build` 재시작이 새 명령을 돌린다. 경로가 없는 옛 기록은 한 번 밀린 것으로 본다. 성공·실패·시간 초과와 무관하게 적으므로, 실패한 명령은 같은 커밋에서는 밀리지 않고 재빌드 요청이나 다음 커밋을 기다린다. 도는 중에는 적지 않는다. 도는 중임은 빌드 잠금과 빌드 상태가 알리고, 잠금이 두 번째 시작을 막는다. 명령을 시작하기 직전에는 `docs/<키>/command_running.txt` 에 그 커밋을 적고, 실행이 끝나면 기록을 쓴 뒤 지운다. 그래서 서버가 실행 도중 멈추면(재시작, `limn doc build --restart`, `limn update`) 이 표시가 남는다. 같은 커밋에서 이미 성공한 뒤의 재빌드가 끊겼어도 그렇다. 다음 기동은 지금 명령이 정해져 있는지와 무관하게 표시를 보고, 있으면 끊긴 실행이 디스크에 남긴 지도와 PDF를 실패한 실행처럼 거절한다(`reject_interrupted_run`, 빌드 잠금 아래). 명령이 있으면 명령을 밀린 것으로 보아 `--no-build` 여도 다시 돌리고, 표시는 그 실행이 끝날 때 지운다. 명령이 없으면(끊긴 뒤 `limn doc build … --clear --restart`) 다시 돌 실행이 없으므로 표시를 바로 지운다. 그 뒤 손으로 낸 출력은 파일을 바꾸므로 여느 때처럼 가져온다. 실행 도중 LaTeX 재빌드의 당기기가 HEAD를 옮기면 그 실행의 출력은 올리지 않는다(`superseded_run`). 지도의 소스 줄은 체크아웃의 파일을 가리키므로, 올리면 그 그림에 꽂은 핀이 새 커밋의 줄을 잡는다. 명령이 끝난 뒤와 가져오기가 소스 줄을 읽은 뒤에 HEAD를 다시 보고, 시작할 때와 다르면 그 쌍을 거절하고 이전 화면과 `head.txt` 를 둔 채 `figure_build` 실패로 끝낸다(로그 첫 줄 `superseded: …`). 기록은 시작할 때의 커밋이므로 명령은 새 커밋에 대해 밀린 채로 남아 다음 라운드나 닫기가 다시 돌린다. 화면 쪽의 커밋인 `head.txt` 와 따로 두는 것은 실패한 빌드가 `head.txt` 를 옮기지 않기 때문이다. 아직 돈 적이 없으면 밀린 것이다. 어느 계기가 명령을 걸었든 시작이 다른 빌드의 잠금에 막혀(`BuildBusy`) 사라지면, 명령은 그대로 밀린 채라 다음 라운드(60초 안)나 닫기가 다시 건다.

- **한 번에 하나.** 명령 빌드는 그 문서의 추적 빌드(`run_tracked`) 한 번이고 문서의 빌드 잠금 안에서 돈다. 도는 동안 같은 문서의 다른 빌드 요청은 `409`(`BuildBusy`)이고, 감시는 그 문서의 파일을 보지 않는다. Limn은 무엇이 바뀌었는지 비교하지 않고 매번 명령을 돌린다. 할 일이 없으면 짧게 끝내는 것은 명령의 몫이다.
- **끝난 뒤.** 명령이 0으로 끝나면 감시와 같은 검사로 지도와 PDF를 읽는다. 둘이 맞고 그 쌍이 화면 빌드와 같으면(마지막 빌드가 성공했고 그 빌드를 만들었으며 이력의 `src_hash` 가 같다) 쪽을 그리지 않는 변경 없는 재빌드(`BuildUnchanged`, `unchanged: true`)로 끝나고 `head.txt` 만 그 실행의 커밋으로 옮긴다. 다르면 새 빌드로 가져오고, 그 빌드의 로그는 명령의 출력이다. 0이 아닌 종료·시작 실패·검사 실패는 `figure_build`, 시간 초과는 `timeout`, 명령은 성공했지만 두 파일이 맞지 않으면 `figure_unready` 로 실패를 기록한다. 실패는 모두 이전 화면을 그대로 두고, 종료 코드나 이유와 출력의 꼬리를 이력과 `GET /api/build` 의 `log_tail` 에 남긴다. `figure_unready` 는 지문을 적지 않으므로, 생산자가 쌍을 마저 쓰면 감시가 이어서 가져온다.
- **실패한 실행이 남긴 쌍.** 명령이 돌았다가 0이 아닌 코드로 끝나거나 시간을 넘기거나 도는 사이 HEAD가 옮겨지면, 그때 디스크에 있는 지도와 PDF의 지문을 감시가 이미 본 지문(`pdf_sig.txt`)으로 적고 둘째 줄에 `rejected` 를 붙인다(`builds/figure.py` 의 `reject_pair_on_disk`). 그래서 실패하기 전 단계가 맞는 쌍을 썼어도 감시는 그 쌍을 가져오지 않고, 실패한 빌드 상태를 `ok` 로 덮지 않는다. 거절은 가져온 쪽이 없을 때도 이긴다(`settled_rejected`). 쪽 이미지가 없는 문서는 보통 지문이 같아도 다시 가져오지만, 거절한 지문이면 가져오지 않는다. 그래서 새 클론에서 첫 실행이 쌍을 쓰고 실패하면 문서는 빈 채로 남는다. 다른 지문을 적을 때(가져오기, 미룸, 다음 거절) 표시는 사라진다. 두 파일 가운데 하나가 다시 바뀌면(다음 실행, 손으로 낸 출력) 여느 때처럼 가져온다. 명령이 시작하지도 못했으면(실행 파일이 아님, 시작 실패) 파일을 건드리지 않았으므로 적지 않는다. 감시가 본 지문(`pdf_sig.txt`)은 늘 문서의 빌드 잠금 아래에서만 적는다. 가져오기와 실패한 실행의 거절은 추적 빌드 안에서, 맞지 않는 쌍의 미룸은 감시가 잠금을 쥔 채 적는다. 감시는 파일이 바뀌었는지를 잠금 없이 보기만 하고(`files_changed`), 바뀌었으면 잠금을 바로 잡을 수 있을 때만 그 아래에서 읽고 미룸을 적는다(`builds/service.py` 의 `watch_read`). 잡지 못하면 그 차례는 아무것도 하지 않는다. 그래서 감시가 읽는 사이 명령이 시작해 쓰고 실패하며 적은 거절을 감시의 옛 지문이 덮지 못하고, 거절이 풀리는 것은 성공한 실행이나 실패 뒤에 본 파일 변경뿐이다. 감시는 읽은 뒤 잠금을 놓았다가 가져오기 때 다시 잡는다. 그래서 가져오기는 잠금을 쥔 뒤 파일이 아직 읽은 때의 지문이고 적힌 지문이 읽을 때 본 그대로인지 다시 본다(`still_pending`, 비교 후 교체). 아니면 아무것도 하지 않는다. 명령이 잠금을 쥔 동안 감시는 읽지도 가져오지도 않는다. 실패한 실행 직전에 손으로 낸 출력이 들어와 있었으면 그 쌍도 거절된다. 누가 썼는지 가리지 않기 때문이다. `pdf_sig.txt` 를 UTF-8로 읽을 수 없으면 그 쌍이 실패한 실행의 것이었는지 알 수 없다. 기록의 첫 줄이 지문 꼴 그대로 성하고 지금 파일의 지문과 다르면 기록 뒤에 파일이 바뀐 것이므로 여느 때처럼 가져온다. 그 밖에는(첫 줄이 깨졌거나 지문 꼴이 아니거나 지문이 같으면) 감시가 그 쌍을 가져오지 않고, 잠금 아래에서 지금 지문을 거절로 적는다(`pending_import`). 이후로는 거절과 같이 파일이 바뀌어야 가져온다.
- **저장소가 지킬 것.** 명령은 추적하지 않는(무시하는) 파일에만 쓴다. 추적하는 파일을 고치면 체크아웃이 더러워져 다음 라운드부터 `skipped:dirty` 로 당기지 않는다(§pull 단계). 출력의 꼬리는 `GET /api/build?log=1` 로 읽히므로 비밀을 출력하지 않는다.
- **새 클론.** 주된 쓰임은 출력을 커밋하지 않는 저장소를 서버 전용으로 클론한 체크아웃이고, 클론 직후에는 지도가 없다. 빌드 명령이 있는 그림 문서는 지도가 없어도 기동과 `limn run` 이 거절하지 않는다. 그 자리에 아무것도 없고 문서 폴더가 있어야 한다(`administration/serve_documents.py` 의 `map_awaits_build`). 지도 폴더째 없는 `x/out/figures.limnmap.json` 꼴은 명령의 작업 폴더가 없으므로 거절하고, `x::out/figures.limnmap.json` 꼴로 있는 문서 폴더를 정한다. 가져온 것이 없으므로 기동 빌드는 `--no-build` 여도 명령을 먼저 돌리고(`limn add` 의 관리 인스턴스도 손을 더 대지 않는다), 지도와 PDF가 맞으면 가져온다. 기동 줄 아래에 `note   <키> no figure map yet (<지도>) - the startup build runs its build command first` 한 줄을 찍는다(`doc_awaiting_map_line`). 명령이 끝나기 전이나 실패한 뒤에는 가져온 것이 없는 빈 문서(쪽 0개)다. 실패한 실행이 맞는 쌍을 남겼어도 거절하므로 그렇다. 빈 문서도 문서 목록·meta·빌드 상태·`pins.md` 에 답하고, 재빌드 요청이나 새 커밋(명령이 다시 밀린다)이나 재시작이 명령을 다시 돌린다. 등록은 [instances.md](instances.md) §그림 문서의 빌드 명령 (`DOC_BUILDS=`)의 `limn doc add … --build` 다.
- **한계.** 뷰어의 재빌드 단추는 LaTeX 문서에만 있다. 명령은 커밋이나 명령의 경로가 바뀔 때만 밀리므로, 커밋 없이 바뀐 입력(추적하지 않는 파일, 툴체인, 같은 경로의 명령 파일)이나 같은 커밋에서 실패한 명령은 재빌드 요청이나 다음 커밋까지 다시 돌지 않는다. `--no-build` 재시작은 마지막 빌드가 실패했을 때만 한 번 더 돌린다.

## Markdown 문서

`--doc` 의 경로가 `.md` 인 문서는 빌드하지도 가져오지도 않는다. 뷰어가 원문을 그리기 때문이다([viewer.md](viewer.md) §Markdown 화면). 텍스트 문서(`kind:"text"`, [viewer.md](viewer.md) §텍스트 화면)도 같다. 이 절의 규칙은 그 문서에 그대로 걸리고, 아래의 `.md` 는 그 텍스트 파일로 읽는다. 쪽 이미지·PDF 사본·빌드 이력·감시 스레드가 없다.

- 기동 빌드는 이 문서를 건너뛴다(`needs_build`). `--no-build` 와 무관하다. 그래서 기동 로그의 문서 줄에 `(build started)` 가 붙지 않고, 빌드 실패도 기록되지 않는다.
- `src_mtime` 은 그 `.md` 파일 자체의 mtime이다. 빌드하지 않는 문서는 그 파일 하나가 원고이기 때문이다. 같은 값을 `GET /api/source` 도 싣는다. 뷰어는 가벼운 meta 폴링(§자동 동기화 (가벼운 meta 폴링))의 `src_mtime` 이 마지막으로 그린 원문의 값과 다르면 원문을 다시 읽어 그린다. 바뀐 줄은 그 문서가 바뀌었다는 메시지와 함께 칠해진다([viewer.md](viewer.md) §새 소식). 그래서 에이전트가 `.md` 를 고치면 다음 폴링(5초) 안에 화면이 바뀐다.
- `stale_build` 는 늘 `false` 이고 `POST /api/rebuild?doc=<키>` 는 `400 view_only_no_rebuild` 다. 같은 폴더의 LaTeX 문서는 `.md` 를 원고 파일로 세지 않으므로(§원고 변화 감지) 그 문서의 `stale_build` 도 켜지지 않는다. 텍스트 문서도 대개 같지만, `.bib`·`.sty`·`.cls`·`.bst` 는 LaTeX 문서의 원고 파일이기도 하다. 그 파일을 텍스트 문서로 등록하고 고치면 같은 폴더 LaTeX 문서의 `stale_build` 가 켜지고 그 문서의 변경 보기에도 그 커밋이 나온다.
- 핀에는 `pdf_build` 가 없다. 원문이 바뀌면 줄은 다른 줄 핀처럼 anchor 재동기화로 맞춘다([domain.md](domain.md) §줄 번호 재동기화 (`anchor`)).

## 요청과 독립된 핀 유지

서버 시작의 문서 준비 뒤 유지 실행을 한 번 하고, 종료 이벤트로 대기를 즉시 깨우는 감시 스레드가 완료 후 60초마다 다시 실행한다. 그 사이에는 이름 붙인 상수 `CHECK_INTERVAL`(2초)마다 열린 문서의 핀이 가리키는 파일·문서 main 파일의 mtime_ns·size·inode만 검사한다. 핀 집합의 추가·변경을 발견하기 위한 `pins.jsonl` stat도 한다. 변화가 없으면 본문 읽기나 pass가 없다. 2초는 유휴 stat 비용을 작게 두면서 보통 몇 초 안에 위치를 저장하려는 값이다. pass 전에 원고 지문을 잡아 실행 도중 변경을 놓치지 않으며 실패하면 마지막 성공 기준으로 다음 검사에 재시도한다. 출처: [ADR-0028](../adr/0028-saved-pin-positions.md) 결정 1–4. 같은 실행의 유지 잠금은 겹친 호출을 건너뛰며, GET은 호출·예약하지 않는다. 핀 저장 잠금 아래 읽기·재동기화·Markdown 렌더·휴지통 만료/그림자 제거를 먼저 준비한다. 바이트가 같은 파일은 교체하지 않고 Markdown의 갱신 시각만 달라진 경우도 그대로 둔다. 원고를 읽지 못하면 빈 파일로 간주하지 않고 해당 상태 파일의 유지 묶음 전체를 건너뛰어 핀·Markdown·휴지통의 원본을 모두 보존한다. 같은 실패의 경고는 제한된 진단으로 한 번만 남기고 다음 주기에 재시도한다. GET은 재동기화 없이 저장된 레코드를 돌려주며, POST는 재동기화나 새 anchor를 위한 읽기가 실패하면 저장 전에 실패한다. 실제 빈 원고는 정상 읽기로 구별한다. 다른 준비 실패도 아무 파일도 바꾸지 않는다. 교체 중 실패하면 보관한 원본 inode로 되돌리고 다음 주기에 재시도한다. 프로세스 중단까지 여러 파일을 한꺼번에 커밋하는 보장은 아니며 다음 실행이 수렴시킨다.

GET은 저장된 위치·rev만 주고 HTTP `/pins.md`도 같은 레코드에서 렌더한다. GET 위치와 HTTP·디스크 `pins.md` 모두 원고 수정 뒤 검사 간격(2초) + 유지 실행 시간만큼 늦을 수 있다. 긴 실행·실패에는 더 늦는다. 뷰어는 이미 light meta의 `pins_rev`, 즉 `pins.jsonl` 변경 때만 핀을 다시 읽으므로 사람이 보는 변화는 작다. 출처: [ADR-0028](../adr/0028-saved-pin-positions.md) 결정 1–4. 유지 작업은 과거 요청 수·신원을 받지 않고 사람 파일을 갱신하지 않는다. 구현은 `pins/maintenance.py`와 `PinStore.maintain()`이다.

번역 짝을 선언한 인스턴스에서는 유지 실행이 핀 잠금을 잡기 **전에** 연결이 켜진 짝마다 맞춤을 지금 파일에 맞춰 둔다(`PinMaintenance.before_lock`, `PairService.refresh`). 그래서 원고가 바뀐 뒤의 유지 실행은 새 짝 자리로 `pins.md` 를 그린다. 잠금 안에서는 맞추지 않는다. `pins.md` 를 그리는 모든 길(핀 변경, 유지 실행, 전체 지우기, 기동, HTTP `/pins.md`)은 기억한 맞춤이 지금 파일에 대한 것인지 stat으로만 확인하고, 아니면 그 짝의 머리 줄에 `짝 자리: 다시 계산 중` 을 적고 짝 자리를 싣지 않는다([api.md](api.md) §번역 짝의 줄과 절). 원고가 바뀐 직후 유지 실행보다 먼저 끼어든 핀 변경의 `pins.md` 만 이 말을 싣고, 다음 유지 실행이 고친다. 맞춤이 실패해도 경고를 한 번 남기고 핀 파일의 유지는 그대로 한다.

같은 자리에서 원문이 앞선 문단 목록도 계산한다([domain.md](domain.md) §원문이 앞선 문단). 저장소와 `HEAD` 를 git으로 다시 읽고(참조 파일의 stat을 적은 뒤 `HEAD` 를 한 번 더 읽어 둘이 어긋나지 않게 한다), 맞춤·저장소·`HEAD` 커밋이 지난 계산 때와 같으면 계산하지 않는다. 바뀌었으면 다시 계산하되 계속 바뀌는 동안에는 짝마다 15초(`LAG_EVERY`)에 한 번을 넘지 않는다. 15초가 차기를 기다리는 계산이 있으면 파일이 다시 바뀌지 않아도 2초 검사가 그때 유지 실행을 한 번 돌린다(`PinMaintenance.due`, `PairService.lag_due`). `pins.md` 를 그리는 길은 맞춤과 같이 기억한 목록만 쓰고, 그 목록이 지금 맞춤과 참조 파일에 대한 것이 아니면 머리 줄에 `원문이 앞선 문단: 다시 계산 중` 을 적고 목록 절을 싣지 않는다. 목록 계산이 실패해도(예외) 경고를 한 번 남기고 핀 파일의 유지는 그대로 한다.

검사 대상에는 모든 짝의 두 메인 파일, 기억한 맞춤이 읽은 파일, TeX이 먼저 시도했지만 파일이 아니던 이름, 목록을 마지막으로 계산한 저장소의 참조 파일(`HEAD` 파일, 그것이 가리키는 가지 파일, `packed-refs`, reftable 의 `tables.list`)이 더해진다(`PairService.watched`). 그래서 핀이 없는 짝 문서의 절 파일만 고쳐도, 앞 이름에 파일이 새로 생겨도, 원고를 고치지 않고 커밋만 해도 다음 검사에서 유지 실행이 돈다. 연결 값(`pairs.json`)은 핀 저장소가 `pins.md` 와 함께 바꾸므로 검사하지 않는다. 손으로 고친 `pairs.json` 은 60초 주기 실행이 반영한다. 60초 주기 실행은 `HEAD` 도 다시 읽으므로, 검사 대상의 stat이 알아보지 못한 참조의 변화도 그때 반영된다. 맞춤은 git을 부르지 않고, git은 목록 계산만 부른다(§git 프로세스).
