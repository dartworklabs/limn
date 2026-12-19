# PDF 참조와 여러 줄 핀 구현 계획

[승인한 설계와 현재 권위](../specs/2026-12-20-pdf-reference-design.md)의 사용자 요청에 따라 기존 PDF.js 경로에서 참조를 보여 준다. 정본은 Handbook의 purpose·architecture·viewer·verification·workflow다. API·저장 변경이나 미확인 사항은 없다.

- [x] Step 1: viewer/js/pdf/flow.ts의 들여쓰기를 보정한다. test_viewer_search.py에서 반올림 경계와 새 빌드의 네 줄 복원을 검증하고 독립 커밋으로 남긴다.
- [x] Step 2: viewer/tests/test_viewer_search.py에 링크가 있는 PDF를 만들고 열기·닫기·드래그·외부 링크 제외를 먼저 실패로 확인한다. viewer/types/pdfjs.d.ts와 test_vendor_pdfjs_types.py에서 실제 라이브러리를 대조한다.
- [x] Step 3: viewer/js/pdf의 그리기와 해제에 참조를 연결하고 viewer/css와 번역을 동기화한다. 같은 테스트와 실제 조판 결과, 여덟 화면 크기에서 검증한 뒤 커밋한다.
- [ ] Step 4: Handbook과 설치 태그, CHANGELOG를 동기화하고 뷰어 빌드와 회귀 검사를 거쳐 PR과 main 검사 후 릴리스한다.
