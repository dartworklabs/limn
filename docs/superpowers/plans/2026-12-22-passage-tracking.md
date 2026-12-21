# 문장과 그림 위치 추적 실행 계획

목표는 수정 후 잘못된 이동과 재검색을 줄이는 것이다. 설계와 승인 근거는 같은 대화에서 사용자가 채택한 다섯 가지 개선 방향을 적은 docs/superpowers/specs/2026-12-22-passage-tracking-design.md에 있다.

## 현재 권위와 상태
viewer, docs/handbook/viewer.md. 기존 구절 복구는 PDF마다 재사용된다.
## 지켜야 할 현재 불변식
domain, docs/handbook/domain.md 및 architecture, docs/handbook/architecture.md. 추정은 읽기 전용이다.
## 설계 이유와 제약
api, docs/handbook/api.md. 기존 조회만 사용하며 자동 표시가 핀별로 네트워크를 쓰지 않는다.
## 충돌·미확인
verification, docs/handbook/verification.md. 실제 문서의 정답은 공개 테스트에 옮기지 않는다.

## 1. 문장 추적
- [x] Step 1: tools/tests/passage.test.mjs에서 중복과 문장 병합을 재현하고 실패 확인.
- [x] Step 2: src/limn/viewer/js/pdf/view-recovery.ts의 색인과 pins/flow-list.ts의 표시를 연결하고 node --test tools/tests/passage.test.mjs 통과. 커밋 단위는 문맥 검색이다.
## 2. 이동
- [x] Step 1: tools/tests/pin_history.test.mjs와 그림 경로 시험으로 잃은 위치를 구별한다.
- [x] Step 2: src/limn/viewer/js/pins/flow-history.ts와 pdf/rules-figure-recovery.ts에서 제한된 추적을 검증한다. 커밋 단위는 이동 복구다.
## 3. 통합
- [x] Step 1: src/limn/viewer/tests/test_viewer_search.py 및 그림 시험으로 화면 표시와 클릭을 확인한다.
- [x] Step 2: docs/handbook/viewer.md와 번들을 맞추고 npm test와 타입 검사를 통과한다. 커밋 단위는 검증과 문서다.

## 검증 범위와 남은 한계

- 24쪽 PDF 사본에서 검토 대기 11개 중 본문에 표시되는 번호가 1개에서 7개로 늘었다. 새 6개는 문맥 추정이다. 별도 그림 문서의 도형을 잃은 검토 핀 7개는 상위 그림까지 확인했다. 원고와 핀은 저장소에 넣지 않았다.
- 문장 검색만 따로 시험했다. 앞 20쪽의 단 경계와 문장부호로 나눈 40~160자 한글 포함 구간 244개에서 각 구간의 30~55% 지점을 같은 대체 구절로 바꿨다. 전체에서 원 구간을 찾은 경우는 242개, 보류 2개였다. 세 그룹으로 나눠 해당 그룹을 색인에서 뺀 시험은 240개를 보류했고 4개가 다른 구간을 가리켰다. 일부 사례로 기준을 조정했으므로 독립 평가나 실제 핀의 정답률로 해석할 수 없다.
- 색인과 검색을 포함한 Node 로컬 반복 측정은 11회 중앙값 약 11ms였다. PDF 추출, 화면 갱신, 네트워크는 제외했다. Chromium의 데스크톱·휴대폰·태블릿·폴드 8개 뷰포트에서 문장 추정 핀과 검토 창을 확인했다.
- 관련 pytest 380개와 하위 시험 150개, Node 시험 77개, 타입·번들·경계·형식 검사를 통과했다. 화면 전후 비교와 소유자 확인은 메인 반영 전에 별도로 진행한다.
