#!/usr/bin/env bash
# Tests of the Limn instance manager (`limn add|start|…`, src/limn/administration/instances.sh): the documents, translation pairs, builds,
# access and tokens of an instance.
# It runs alone, or beside the other parts from test_instances.sh. No real unit, tailnet port or package is touched.
#
# `chk` evals its check expression from a string, so shellcheck sees result variables as unused.
# shellcheck disable=SC2034
# shellcheck source=src/limn/administration/tests/instances_support.sh
source "$(dirname "${BASH_SOURCE[0]}")/instances_support.sh"

echo "── 8. multiple documents (DOCS=): add --doc validation ──"
mkdir -p "$ms/submission/review_response" "$ms/submission/submission_ready" "$ms/wide/deep"
printf '\\documentclass{article}\n\\begin{document}rr\\end{document}\n' > "$ms/submission/review_response/review_response.tex"
: > "$ms/submission/submission_ready/manuscript.pdf"
printf '\\documentclass{article}\n\\begin{document}wide\\end{document}\n' > "$ms/wide/deep/main2.tex"
: > "$ms/readme.txt"
: > "$ms/readme.docx"
: > "$ms/report.HWP"
: > "$ms/form.hwpx"
: > "$ms/old.doc"
: > "$ms/sheet.xlsx"
: > "$ms/Plot.PY"
printf '# Notes\n\nA plan.\n' > "$ms/readme.md"

chk "--main and --doc together are rejected" \
    "! '$PV' add docs-x --manuscript '$ms' --main main.tex --doc 'rr=답변서:submission/review_response/review_response.tex' --no-start >/dev/null 2>&1"
chk "rejects a format error (no '=')" "! '$PV' add docs-x --manuscript '$ms' --doc 'badspec' --no-start >/dev/null 2>&1"
chk "rejects a format error (no ':')" "! '$PV' add docs-x --manuscript '$ms' --doc 'rr=답변서 없는콜론' --no-start >/dev/null 2>&1"
chk "rejects a blank display name, which the server refuses" "! '$PV' add docs-x --manuscript '$ms' --doc 'rr= :main.tex' --no-start >/dev/null 2>&1"
chk "rejects a key rule violation (uppercase)" "! '$PV' add docs-x --manuscript '$ms' --doc 'RR=답변서:submission/review_response/review_response.tex' --no-start >/dev/null 2>&1"
chk "rejects a duplicate key" \
    "! '$PV' add docs-x --manuscript '$ms' --doc 'rr=답변서:submission/review_response/review_response.tex' --doc 'rr=중복:main.tex' --no-start >/dev/null 2>&1"
chk "rejects a path outside the manuscript (../ is compared after normalization)" "! '$PV' add docs-x --manuscript '$ms' --doc 'out=밖:../outside.tex' --no-start >/dev/null 2>&1"
chk "rejects an unsupported extension" "! '$PV' add docs-x --manuscript '$ms' --doc 'x=문서:sheet.xlsx' --no-start >/dev/null 2>&1"
dout=$("$PV" add docs-x --manuscript "$ms" --doc 'x=문서:old.doc' --no-start 2>&1)
drc=$?
chk "an old Word document is refused with what to do" "[[ $drc -ne 0 ]] && grep -q 'save it as .docx' <<< \"\$dout\""
hout=$("$PV" add docs-x --manuscript "$ms" --main report.HWP --no-start 2>&1)
hrc=$?
chk "--main refuses a HWP document (any case) and names the --doc form" "[[ $hrc -ne 0 ]] && grep -q -- '--doc <key>=<name>:report.HWP' <<< \"\$hout\""
for args in "readme.docx" "submission/submission_ready/manuscript.pdf"; do
    hout=$("$PV" add docs-x --manuscript "$ms" --main "$args" --no-start 2>&1)
    hrc=$?
    chk "--main refuses $args, names LaTeX and Typst and the --doc form" \
        "[[ $hrc -ne 0 ]] && grep -q -- 'LaTeX (.tex) or Typst (.typ) .*--doc <key>=<name>:$args' <<< \"\$hout\""
done
chk "HWP and Word documents are registered (any case)" \
    "'$PV' add office --manuscript '$ms' --doc 'a=보고서:report.HWP' --doc 'b=서식:form.hwpx' --doc 'c=계약:readme.docx' --no-serve --no-start >/dev/null 2>&1"
rm -f "$T/src/office.env" "$T/config/office.env"
chk "the '::' form rejects a Markdown document" "! '$PV' add docs-x --manuscript '$ms' --doc 'x=노트:.::readme.md' --no-start >/dev/null 2>&1"
mout=$("$PV" add docs-x --manuscript "$ms" --main readme.md --no-start 2>&1)
mrc=$?
chk "--main refuses a Markdown file and names the --doc form" "[[ $mrc -ne 0 ]] && grep -q -- '--doc <key>=<name>:readme.md' <<< \"\$mout\""
printf '= Section\n' > "$ms/paper.typ"
chk "a Typst main can be registered without TeX" "'$PV' add typst-main --manuscript '$ms' --main paper.typ --no-serve --no-start >/dev/null 2>&1"
chk "a Typst document accepts a build root alongside LaTeX" \
    "'$PV' add typst-mixed --manuscript '$ms' --doc 'ty=Paper:.::paper.typ' --doc 'ms=Body:main.tex' --no-serve --no-start >/dev/null 2>&1"
# Free both allocated port pairs before the next fixture fills its test range.
rm -f "$T/src/typst-main.env" "$T/src/typst-mixed.env" "$T/config/typst-main.env" "$T/config/typst-mixed.env"
# tool.PY, not plot.PY: on a case-insensitive file system (macOS) plot.PY is the fixture's Plot.PY, which later checks use.
printf 'x = 1\n' > "$ms/tool.PY"
tout=$("$PV" add docs-t --manuscript "$ms" --main tool.PY --no-start 2>&1)
trc=$?
chk "--main refuses a text document's suffix (any case), names the --doc form and writes no config" \
    "[[ $trc -ne 0 ]] && grep -q -- '--doc <key>=<name>:tool.PY' <<< \"\$tout\" && [[ ! -e '$T/config/docs-t.env' && ! -e '$T/src/docs-t.env' ]]"
printf '\\documentclass{article}\\begin{document}x\\end{document}\n' > "$ms/paper.sty"
chk "--main still takes LaTeX's own source suffix (.sty) as a LaTeX main" "'$PV' add docs-s --manuscript '$ms' --main paper.sty --no-start >/dev/null 2>&1"
printf '{"format": "limn-figure-map/1"}\n' > "$ms/Figures.LIMNMAP.JSON"
fout=$("$PV" add docs-f --manuscript "$ms" --main Figures.LIMNMAP.JSON --no-start 2>&1)
frc=$?
chk "--main refuses a figure map (any case), names the --doc form and writes no config" \
    "[[ $frc -ne 0 ]] && grep -q -- 'figure document is added with --doc <key>=<name>:Figures.LIMNMAP.JSON' <<< \"\$fout\" && [[ ! -e '$T/config/docs-f.env' && ! -e '$T/src/docs-f.env' ]]"
# A dotfile is no manuscript file, whatever its suffix: --main refuses .py and ..py (dotfiles with no suffix) and a
# main.tex that is a link into a dot-named folder, as the server does (serve_documents.main_dot_refusal).
printf '\\documentclass{article}\\begin{document}x\\end{document}\n' > "$ms/.py"
cp "$ms/.py" "$ms/..py"
mkdir -p "$ms/.Private"
cp "$ms/.py" "$ms/.Private/main.tex"
ln -s .Private/main.tex "$ms/alias.tex"
for m in .py ..py alias.tex; do
    dout=$("$PV" add docs-d --manuscript "$ms" --main "$m" --no-start 2>&1)
    drc=$?
    chk "--main refuses $m (a dot-named part, its link followed) and writes no config" \
        "[[ $drc -ne 0 ]] && grep -q -- 'has a dot-named part (' <<< \"\$dout\" && [[ ! -e '$T/config/docs-d.env' && ! -e '$T/src/docs-d.env' ]]"
done
for d in 'pp=논문:.Private/main.tex' 'pp=논문:.Private::main.tex' 'pp=논문:.::.Private/main.tex' 'pp=논문:alias.tex'; do
    dout=$("$PV" add docs-d --manuscript "$ms" --doc "$d" --no-start 2>&1)
    drc=$?
    chk "--doc refuses $d (a dot-named part below the manuscript) and writes no config" \
        "[[ $drc -ne 0 ]] && grep -q -- 'has a dot-named part (.Private)' <<< \"\$dout\" && [[ ! -e '$T/config/docs-d.env' && ! -e '$T/src/docs-d.env' ]]"
done
for n in docs-s docs-d docs-e; do "$PV" remove "$n" > /dev/null 2>&1; done
rm -rf "$ms/tool.PY" "$ms/paper.sty" "$ms/Figures.LIMNMAP.JSON" "$ms/.py" "$ms/..py" "$ms/alias.tex" "$ms/.Private"
chk "rejects a nonexistent file" "! '$PV' add docs-x --manuscript '$ms' --doc 'x=문서:no-such.tex' --no-start >/dev/null 2>&1"
mkdir -p "$ms/figs/out"
printf '{"format": "limn-figure-map/1"}\n' > "$ms/figs/out/figures.limnmap.json"
printf '{}\n' > "$ms/figs/out/figures.json"
chk "rejects a figure map suffix in another case (.LIMNMAP.JSON is neither a map nor text)" "! '$PV' add docs-x --manuscript '$ms' --doc 'x=그림:figs/out/Figures.LIMNMAP.JSON' --no-start >/dev/null 2>&1"
chk "rejects a figure map that does not exist" "! '$PV' add docs-x --manuscript '$ms' --doc 'x=그림:figs/out/none.limnmap.json' --no-start >/dev/null 2>&1"
chk "the '::' form still rejects a view-only PDF" "! '$PV' add docs-x --manuscript '$ms' --doc 'x=제출본:submission::submission_ready/manuscript.pdf' --no-start >/dev/null 2>&1"
printf 'x = 1\n' > "$ms/a;b.py"
for d in 'x=A;B:main.tex' 'x=코드:a;b.py'; do
    dout=$("$PV" add docs-x --manuscript "$ms" --doc "$d" --no-start 2>&1)
    drc=$?
    chk "--doc refuses $d (';' separates the documents of DOCS)" \
        "[[ $drc -eq 1 ]] && grep -qF \"cannot contain ';'\" <<< \"\$dout\""
done
# A name the server would not start with is refused before the config is written, not by a unit that starts again and again.
for f in $'a\u2028b.md' $'a\x0cb.md' $'r\xe9sum\xe9.md'; do
    printf 'x\n' > "$ms/$f" 2> /dev/null || continue # macOS takes no name that is not UTF-8
    dout=$("$PV" add docs-x --manuscript "$ms" --doc "x=X:$f" --no-start 2>&1)
    drc=$?
    chk "--doc refuses a file name with a line end or bytes that are not UTF-8: $(printf %q "$f")" \
        "[[ $drc -eq 1 ]] && grep -aqF 'line break, or bytes that are not UTF-8' <<< \"\$dout\""
    rm -f "$ms/$f"
done
# At the end of a name too, where splitting into lines gives one line all the same.
for end in $'\u2028' $'\x0b' $'\u0085'; do
    mkdir -p "$T/ends$end" && printf 'x\n' > "$T/ends$end/a.md"
    dout=$("$PV" add docs-x --manuscript "$T/ends$end" --doc x=X:a.md --no-start 2>&1)
    drc=$?
    chk "add refuses a manuscript folder whose name ends with a line end: $(printf %q "$end")" "[[ $drc -eq 1 && ! -e '$T/src/docs-x.env' ]]"
    "$PV" remove docs-x > /dev/null 2>&1
done
chk "a rejected --doc add leaves no config behind" "[[ ! -e '$T/src/docs-x.env' ]]"

# A key, and so a --doc, may begin with a dash, and a file name with white space.
printf 'x\n' > "$ms/ odd.md"
"$PV" add docs-odd --manuscript "$ms" --label "-odd" --no-serve --doc '-k=메모: odd.md' --no-start > "$T/odd.out" 2>&1
argv=$(LIMN_PRINT_ARGV=1 "$PV" run docs-odd 2>> "$T/odd.out")
rc=$?
chk "run gives a value that begins with a dash in one word with its option" \
    "[[ $rc -eq 0 ]] && grep -qxF -- '--doc=-k=메모: odd.md' <<< \"\$argv\" && grep -qxF -- '--label=-odd' <<< \"\$argv\""
"$PV" remove docs-odd > /dev/null 2>&1
rm -f "$ms/ odd.md"

docs13=()
for i in $(seq 1 13); do docs13+=(--doc "d$i=문서$i:main.tex"); done
"$PV" add docs-13 --manuscript "$ms" "${docs13[@]}" --no-start > /dev/null 2>&1
rc13=$?
chk "13 is rejected (max is 12)" "[[ $rc13 -ne 0 ]]"
chk "leaves no config behind after rejecting 13" "[[ ! -e '$T/src/docs-13.env' ]]"

out=$("$PV" add docs-1 --manuscript "$ms" --label DEMO-B-test --no-serve \
    --doc 'ms=본문:main.tex' \
    --doc 'rr=답변서:submission/review_response/review_response.tex' \
    --doc 'sub=제출본 PDF:submission/submission_ready/manuscript.pdf' \
    --doc 'wd=넓게:wide::deep/main2.tex' \
    --no-start 2>&1)
rc=$?
chk "multiple --doc add succeeds (spec examples: name with spaces · :: extended notation · .pdf mixed)" "[[ $rc -eq 0 ]]"
env_docs="$T/src/docs-1.env"
chk "DOCS is stored joined by ';'" \
    "grep -qx 'DOCS=\"ms=본문:main.tex;rr=답변서:submission/review_response/review_response.tex;sub=제출본 PDF:submission/submission_ready/manuscript.pdf;wd=넓게:wide::deep/main2.tex\"' '$env_docs'"
chk "no MAIN line when DOCS is used" "! grep -q '^MAIN=' '$env_docs'"
chk "add output (snippet) shows the doc key list and the #doc= link" "grep -q 'Docs: ms,rr,sub,wd' <<< \"\$out\" && grep -q '#doc=<key>' <<< \"\$out\""

out=$("$PV" add docs-fig --manuscript "$ms" --no-serve \
    --doc 'ms=본문:main.tex' \
    --doc 'fig=그림:figs::out/figures.limnmap.json' \
    --doc 'fg=그림 폴더:figs/out/figures.limnmap.json' \
    --no-start 2>&1)
rc=$?
chk "a figure map is accepted in the ROOT:: form and as a plain path" "[[ $rc -eq 0 ]]"
chk "DOCS keeps the figure entries as given" \
    "grep -qx 'DOCS=\"ms=본문:main.tex;fig=그림:figs::out/figures.limnmap.json;fg=그림 폴더:figs/out/figures.limnmap.json\"' '$T/src/docs-fig.env'"
"$PV" remove docs-fig > /dev/null 2>&1

# A name typed composed (NFC) finds the file and the folder the disk holds taken apart (NFD), as macOS hands names out.
nfc=$(printf '\xea\xb0\x80')                         # 가
nfd=$(printf '\xe1\x84\x80\xe1\x85\xa1')             # the same syllable in two letters
mkdir -p "$ms/$nfd"
printf '%s\n' '\documentclass{article}' > "$ms/$nfd/$nfd.tex"
printf '%s\n' '\documentclass{article}' > "$ms/$nfd.tex"
out=$("$PV" add docs-nfd --manuscript "$ms" --no-serve --doc "a=A:$nfc/$nfc.tex" --doc "b=B:$nfc::$nfc.tex" --no-start 2>&1)
rc=$?
chk "a document typed in another Unicode spelling of its name is added" "[[ $rc -eq 0 ]]"
out=$("$PV" doc add docs-nfd --doc "c=C:$nfc/$nfc.md" 2>&1)
rc=$?
chk "a document in no spelling there is refused as missing" "[[ $rc -ne 0 ]] && grep -q 'file does not exist' <<< \"\$out\""
"$PV" remove docs-nfd > /dev/null 2>&1
out=$("$PV" add main-nfd --manuscript "$ms" --no-serve --main "$nfc.tex" --no-start 2>&1)
rc=$?
chk "--main in another Unicode spelling of its name is added" "[[ $rc -eq 0 ]]"
argv=$(LIMN_PRINT_ARGV=1 "$PV" run main-nfd 2>&1)
rc=$?
chk "an instance with such a main starts" "[[ $rc -eq 0 ]]"
"$PV" remove main-nfd > /dev/null 2>&1
rm -r "${ms:?}/$nfd" "${ms:?}/$nfd.tex"

out=$("$PV" add docs-md --manuscript "$ms" --no-serve \
    --doc 'ms=본문:main.tex' \
    --doc 'nt=노트:readme.md' \
    --no-start 2>&1)
rc=$?
chk "a Markdown document (.md) is accepted as a plain path" "[[ $rc -eq 0 ]]"
chk "DOCS keeps the Markdown entry as given" "grep -qx 'DOCS=ms=본문:main.tex;nt=노트:readme.md' '$T/src/docs-md.env'"
argv=$(LIMN_PRINT_ARGV=1 "$PV" run docs-md 2> "$T/docs-md-run.err")
chk "run passes the Markdown document as a --doc argument" "grep -qx 'nt=노트:readme.md' <<< \"\$argv\""
"$PV" remove docs-md > /dev/null 2>&1

out=$("$PV" add docs-tx --manuscript "$ms" --no-serve \
    --doc 'ms=본문:main.tex' \
    --doc 'tx=노트:readme.txt' \
    --doc 'py=그림 코드:Plot.PY' \
    --no-start 2>&1)
rc=$?
chk "text documents (.txt, an upper-case .PY) are accepted as plain paths" "[[ $rc -eq 0 ]]"
chk "DOCS keeps the text entries as given" "grep -qx 'DOCS=\"ms=본문:main.tex;tx=노트:readme.txt;py=그림 코드:Plot.PY\"' '$T/src/docs-tx.env'"
mkdir -p "$T/locales"
# In Turkish the small letter of I has no dot: MAIN.INI would end in a suffix nobody knows.
if localedef -c -i tr_TR -f UTF-8 "$T/locales/tr_TR.UTF-8" > /dev/null 2>&1 || [[ -d "$T/locales/tr_TR.UTF-8" ]]; then
    : > "$ms/MAIN.INI"
    out=$(LOCPATH="$T/locales" LC_ALL=tr_TR.UTF-8 "$PV" add turk-t --manuscript "$ms" --main MAIN.INI --no-start 2>&1)
    rc=$?
    chk "a suffix in capitals is read the same in a Turkish locale" "[[ $rc -eq 1 && ! -e '$T/src/turk-t.env' ]] && grep -q -- '--doc' <<< \"\$out\""
    rm -f "$ms/MAIN.INI"
fi
"$PV" remove docs-tx > /dev/null 2>&1
# A login in EUC-KR. `limn` sets PYTHONUTF8 for the programs of this script, and Python reads no variable of the
# environment when it is started with -I. é is no letter of EUC-KR.
if localedef -c -i ko_KR -f EUC-KR "$T/locales/ko_KR.EUC-KR" > /dev/null 2>&1 || [[ -d "$T/locales/ko_KR.EUC-KR" ]]; then
    kr="$T/원고é"
    mkdir -p "$kr"
    printf '\\documentclass{article}\n\\begin{document}x\\end{document}\n' > "$kr/본문é.tex"
    for how in "" "--main 본문é.tex"; do
        # shellcheck disable=SC2086 # two words
        out=$(LOCPATH="$T/locales" LC_ALL=ko_KR.EUC-KR PYTHONUTF8=1 "$PV" add kr-t --manuscript "$kr" $how --no-start 2>&1)
        rc=$?
        chk "names outside an EUC-KR locale are read as they are (${how:-the main file found})" \
            "[[ $rc -eq 0 ]] && grep -qF 'MAIN=본문é.tex' '$T/src/kr-t.env' && ! grep -q 'Unicode' <<< \"\$out\""
        "$PV" remove kr-t > /dev/null 2>&1
    done
fi

echo "── 8b. a name is measured in characters, whatever the locale ──"
# Each Hangul syllable is three bytes: 20 of them are 60 bytes, and 40 characters are the limit.
k20=가나다라마바사아자차카타파하거너더러머버
"$PV" add loc-t --manuscript "$ms" --label "$k20$k20" --doc "ms=$k20$k20:main.tex" --no-serve --no-start > /dev/null 2>&1
for loc in C POSIX en_US.UTF-8; do
    argv=$(LC_ALL=$loc LIMN_PRINT_ARGV=1 "$PV" run loc-t 2> "$T/loc.err")
    rc=$?
    chk "run under LC_ALL=$loc takes a document name and a label of 40 Hangul syllables" \
        "[[ $rc -eq 0 ]] && grep -qx 'ms=$k20$k20:main.tex' <<< \"\$argv\" && grep -qx '$k20$k20' <<< \"\$argv\""
done
# An ideographic space and a no-break space: white space to the server (str.split), but to bash only in some locales, if at all.
for loc in C en_US.UTF-8; do
    for blank in $'\xe3\x80\x80' $'\xc2\xa0'; do
        out=$(LC_ALL=$loc "$PV" doc add loc-t --doc "b=$blank$blank:main.tex" 2>&1)
        rc=$?
        chk "doc add under LC_ALL=$loc refuses a name of only $(printf %q "$blank")" \
            "[[ $rc -eq 1 && \"\$out\" == 'limn: --doc b: display name is empty' ]]"
    done
done
chk "add under LC_ALL=C takes a label of 40 syllables" \
    "LC_ALL=C '$PV' add loc-u --manuscript '$ms' --label '$k20$k20' --main main.tex --no-serve --no-start >/dev/null 2>&1"
chk "...and refuses one of 41, as it does a document name" \
    "! LC_ALL=C '$PV' add loc-v --manuscript '$ms' --label '$k20${k20}가' --main main.tex --no-start >/dev/null 2>&1 && ! LC_ALL=C '$PV' doc add loc-t --doc 'b=$k20${k20}가:main.tex' >/dev/null 2>&1"
for n in loc-t loc-u; do "$PV" remove "$n" > /dev/null 2>&1; done

echo "── 9. doc list/add/remove: single document ↔ multi-document switch ──"
"$PV" add single-1 --manuscript "$ms" --main main.tex --no-serve --no-start > /dev/null 2>&1
chk "doc list on a single-document instance reports MAIN" "'$PV' doc list single-1 | has 'single document (MAIN=main.tex)'"
chk "doc add on a nonexistent instance is rejected" "! '$PV' doc add nope --doc 'x=문서:main.tex' >/dev/null 2>&1"
chk "doc remove on a nonexistent instance is rejected" "! '$PV' doc remove nope x >/dev/null 2>&1"
chk "an unknown doc subcommand is rejected" "! '$PV' doc frobnicate single-1 >/dev/null 2>&1"

out=$("$PV" doc add single-1 --doc 'rr=답변서:submission/review_response/review_response.tex' 2>&1)
rc=$?
env_single="$T/src/single-1.env"
chk "doc add succeeds" "[[ $rc -eq 0 ]]"
chk "MAIN becomes main=본문:<MAIN>, the first entry in DOCS (where build history carries over)" \
    "grep -qx 'DOCS=main=본문:main.tex;rr=답변서:submission/review_response/review_response.tex' '$env_single'"
chk "the MAIN line disappears" "! grep -q '^MAIN=' '$env_single'"
chk "without a restart, only a hint is printed" "grep -q 'a restart is required' <<< \"\$out\" && ! grep -q 'restart limn@single-1' '$STUB_LOG'"
dl=$("$PV" doc list single-1 2>&1)
chk "doc list shows both documents" "grep -qE '^main[[:space:]]' <<< \"\$dl\" && grep -qE '^rr[[:space:]]' <<< \"\$dl\" && grep -q 'submission/review_response/review_response.tex' <<< \"\$dl\""
chk "doc add refuses a name with ';' and leaves a config that can still be read" \
    "! '$PV' doc add single-1 --doc 'x=A;B:readme.md' >/dev/null 2>&1 && '$PV' doc list single-1 >/dev/null 2>&1"
chk "doc add is rejected when it collides with an existing key" "! '$PV' doc add single-1 --doc 'rr=중복:main.tex' >/dev/null 2>&1"

: > "$STUB_LOG"
"$PV" doc add single-1 --doc 'sub=제출본 PDF:submission/submission_ready/manuscript.pdf' --restart > /dev/null 2>&1
chk "--restart restarts the unit" "grep -q 'restart limn@single-1.service' '$STUB_LOG'"
chk "the third document is reflected after restart (quoted because the name has a space)" \
    "grep -qx 'DOCS=\"main=본문:main.tex;rr=답변서:submission/review_response/review_response.tex;sub=제출본 PDF:submission/submission_ready/manuscript.pdf\"' '$env_single'"

out=$("$PV" doc remove single-1 main 2>&1)
chk "doc remove succeeds (main removed, rr/sub remain)" \
    "grep -qx 'DOCS=\"rr=답변서:submission/review_response/review_response.tex;sub=제출본 PDF:submission/submission_ready/manuscript.pdf\"' '$env_single'"
chk "without a restart, doc remove also only prints a hint" "grep -q 'a restart is required' <<< \"\$out\""
chk "removing a nonexistent key is rejected" "! '$PV' doc remove single-1 nope >/dev/null 2>&1"
"$PV" doc remove single-1 sub > /dev/null 2>&1
chk "removing the last document is refused" "! '$PV' doc remove single-1 rr >/dev/null 2>&1"
chk "refusing to remove the last document leaves DOCS unchanged" "grep -qx 'DOCS=rr=답변서:submission/review_response/review_response.tex' '$env_single'"

out=$(STUB_DIES_ON_RESTART=limn@single-1.service "$PV" doc add single-1 --doc 'nt=노트:readme.md' --restart 2>&1)
rc=$?
chk "--restart fails when the unit fails, as limn start does" \
    "[[ $rc -eq 1 ]] && grep -q 'the unit failed: journalctl --user -u limn@single-1.service' <<< \"\$out\""
rm -f "$T"/stub-state/dead.*
"$PV" doc remove single-1 nt > /dev/null 2>&1

# Three documents whose files are gone (a renamed folder, say): each can be removed although the others are missing too.
for i in 1 2 3; do
    printf 'x\n' > "$ms/gone$i.txt"
    "$PV" doc add single-1 --doc "g$i=사라짐:gone$i.txt" > /dev/null 2>&1
done
rm "$ms"/gone?.txt
out=$("$PV" doc remove single-1 g1 2>&1)
rc=$?
chk "doc remove works while another document's file is missing, and names that file" \
    "[[ $rc -eq 0 ]] && ! grep -q 'g1=' '$env_single' && grep -q 'warning: .*gone2.txt' <<< \"\$out\""
chk "...and does not advise a restart, after which no server would run" "! grep -qE 'restart|limn st(op|art)' <<< \"\$out\""
: > "$STUB_LOG"
out=$("$PV" doc remove single-1 g2 --restart 2>&1)
rc=$?
chk "...but --restart leaves the running server alone when it could not start again, and fails" \
    "[[ $rc -eq 1 ]] && ! grep -q 'g2=' '$env_single' && ! grep -q ' restart ' '$STUB_LOG' && grep -q 'not restarted.*gone3.txt' <<< \"\$out\""
out=$("$PV" doc remove single-1 g3 2>&1)
rc=$?
chk "...and removing the last missing one says nothing of the kind" \
    "[[ $rc -eq 0 ]] && ! grep -q 'warning' <<< \"\$out\" && grep -qx 'DOCS=rr=답변서:submission/review_response/review_response.tex' '$env_single'"

echo "── 9b. a config is rewritten whole, by one command at a time ──"
"$PV" add whole-t --manuscript "$ms" --label "Whole T" --main main.tex --port 19170 --ts-port 19070 --no-start > /dev/null 2>&1
env_whole="$T/src/whole-t.env"
cp "$env_whole" "$T/whole.before"
# The header's date is asked for in the middle of the writing. This one kills the shell that writes the text, the child of the
# command among its ancestors: its parent alone can be a shell in between, which bash 3.2 starts for the $(date). With
# STUB_KILLS=all it kills the whole command at once, as a power cut would.
mkdir -p "$T/killdate" "$T/slowdate"
cat > "$T/killdate/date" << 'STUB'
#!/bin/sh
[ "$STUB_KILLS" != all ] || kill -9 0
command=$(ps -o pgid= -p $$ | tr -d ' ')
writer=$$
while up=$(ps -o ppid= -p "$writer" | tr -d ' ') && [ -n "$up" ] && [ "$up" != "$command" ]; do writer=$up; done
kill -9 "$writer"
STUB
# killed_by_date <writer|all> <limn arguments> — runs limn with that date, as the first process of its own group, by which the
# stub knows it. 1 when limn failed or was killed, 0 when it did not.
killed_by_date() {
    STUB_KILLS=$1 PATH="$T/killdate:$PATH" "$PY" -c 'import subprocess, sys
sys.exit(subprocess.run(sys.argv[1:], start_new_session=True).returncode != 0)' "$PV" "${@:2}"
}
# shellcheck disable=SC2016 # the stub's own variables
printf '#!/bin/sh\nsleep 2\nexec /bin/date "$@"\n' > "$T/slowdate/date"
chmod +x "$T/killdate/date" "$T/slowdate/date"
for kills in writer all; do
    killed_by_date "$kills" doc add whole-t --doc 'nt=노트:readme.md' > "$T/whole.out" 2>&1
    rc=$?
    chk "a doc add killed while it writes fails and leaves the config as it was ($kills)" \
        "[[ $rc -ne 0 ]] && cmp -s '$env_whole' '$T/whole.before'"
    chk "...and an add killed there leaves no half config ($kills)" \
        "! killed_by_date $kills add whole-u --manuscript '$ms' --main main.tex --no-start >/dev/null 2>&1 && [[ ! -e '$T/src/whole-u.env' ]]"
    # What a failed check leaves does not fail later ones: whole-u would hold a pair of the few ports there are.
    cp "$T/whole.before" "$env_whole"
    rm -f "$T/src/whole-u.env" "$T/config/whole-u.env"
done
chmod 640 "$env_whole"
if command -v flock > /dev/null 2>&1; then
    # Both read the config long before either writes it, unless the second waits for the first.
    PATH="$T/slowdate:$PATH" "$PV" doc add whole-t --doc 'n1=하나:readme.md' > "$T/whole.1" 2>&1 &
    PATH="$T/slowdate:$PATH" "$PV" doc add whole-t --doc 'n2=둘:readme.txt' > "$T/whole.2" 2>&1 &
    wait
    chk "two doc adds at once keep both documents" "grep -q ';n1=' '$env_whole' && grep -q ';n2=' '$env_whole'"
    # A doc add that has read the config and writes it only once remove has deleted it - or, when remove waits for it, after 5 s.
    "$PV" add gone-t --manuscript "$ms" --main main.tex --port 19171 --ts-port 19071 --no-start > /dev/null 2>&1
    mkdir -p "$T/heldate"
    printf '#!/bin/sh\n: > "%s"\nfor i in 1 2 3 4 5; do [ -e "%s" ] && sleep 1; done\nexec /bin/date "$@"\n' \
        "$T/writing" "$T/src/gone-t.env" > "$T/heldate/date"
    chmod +x "$T/heldate/date"
    PATH="$T/heldate:$PATH" "$PV" doc add gone-t --doc 'n1=하나:readme.md' > "$T/gone.1" 2>&1 &
    for _ in {1..200}; do [[ -e "$T/writing" ]] && break; sleep 0.1; done
    "$PV" remove gone-t > "$T/gone.2" 2>&1
    rc=$?
    wait
    chk "remove waits for a doc add that is writing the config, so that it does not come back" \
        "[[ -e '$T/writing' && $rc -eq 0 && -z \$(ls '$T/src' '$T/config' | grep gone-t) ]]"
    # The flock of BusyBox (Alpine Linux), which has no -w and says so with the status of a lock that is held.
    mkdir -p "$T/busybox"
    cat > "$T/busybox/flock" << STUB
#!/bin/sh
case "\$1" in -[sxun]) exec $(command -v flock) "\$@" ;; esac
echo "flock: unrecognized option: \${1#-}" >&2
exit 1
STUB
    chmod +x "$T/busybox/flock"
    out=$(PATH="$T/busybox:$PATH" ends_in 20 "$PV" add lock-t --manuscript "$ms" --main main.tex --no-start 2>&1)
    rc=$?
    chk "add works with a flock that knows no -w" "[[ $rc -eq 0 && -f '$T/src/lock-t.env' ]] && ! grep -q 'lock' <<< \"\${out//lock-t/}\""
    (flock 8; : > "$T/lock-held"; sleep 1; : > "$T/lock-freed") 8> "$T/config/.lock" &
    for _ in {1..200}; do [[ -e "$T/lock-held" ]] && break; sleep 0.1; done
    PATH="$T/busybox:$PATH" ends_in 20 "$PV" remove lock-t > /dev/null 2>&1
    rc=$?
    chk "...and waits there for the command that holds the lock" "[[ $rc -eq 0 && -e '$T/lock-freed' && ! -e '$T/src/lock-t.env' ]]"
    wait
    # flock on a file system that has no locks, such as some NFS mounts.
    mkdir -p "$T/nolocks"
    printf '#!/bin/sh\necho "flock: 9: No locks available" >&2\nexit 71\n' > "$T/nolocks/flock"
    chmod +x "$T/nolocks/flock"
    out=$(PATH="$T/nolocks:$PATH" "$PV" add lock-t --manuscript "$ms" --main main.tex --no-start 2>&1)
    rc=$?
    chk "a config folder that takes no locks does not keep add from working, and is not taken for one another command holds" \
        "[[ $rc -eq 0 && -f '$T/src/lock-t.env' ]] && grep -q 'warning: .*cannot be locked' <<< \"\$out\" && ! grep -q 'another limn' <<< \"\$out\""
    "$PV" remove lock-t > /dev/null 2>&1
    mkdir -p "$T/badlock/.lock"
    out=$(LIMN_CONFIG_DIR="$T/badlock" LIMN_SOURCE_DIR="$T/badlock" "$PV" add lock-t --manuscript "$ms" --main main.tex --no-start 2>&1)
    rc=$?
    chk "a lock file that cannot be opened is named, not taken for one another command holds" \
        "[[ $rc -eq 1 && ! -e '$T/badlock/lock-t.env' ]] && grep -qF 'limn: could not open the lock file: $T/badlock/.lock' <<< \"\$out\" && ! grep -q 'another limn' <<< \"\$out\""
    # The readiness check of --restart can last minutes. This one adds another document while it waits.
    mkdir -p "$T/addcurl"
    printf '#!/bin/sh\n[ -e "%s" ] || { : > "%s"; "%s" doc add whole-t --doc n4=D:readme.md > "%s" 2>&1; }\nprintf 200\n' \
        "$T/added" "$T/added" "$PV" "$T/whole.4" > "$T/addcurl/curl"
    chmod +x "$T/addcurl/curl"
    out=$(PATH="$T/addcurl:$PATH" ends_in 25 "$PV" doc add whole-t --doc 'n3=셋:readme.md' --restart 2>&1)
    rc=$?
    chk "another command can change the config while --restart waits for the server" \
        "[[ $rc -eq 0 && -e '$T/added' ]] && grep -q ';n3=.*;n4=' '$env_whole'"
else
    "$PV" doc add whole-t --doc 'n1=하나:readme.md' > /dev/null 2>&1
    printf '  · no flock here — two commands at once not tested\n'
fi
chk "a rewritten config keeps its permissions and the link to its source" \
    "[[ \$(mode_of '$env_whole') == 640 && -L '$T/config/whole-t.env' && -z \$(ls '$T/src' | grep -v '\.env\$') ]]"
"$PV" remove whole-t > /dev/null 2>&1

echo "── 9c. a document an older limn registered, which the rules refuse now ──"
"$PV" add old-t --manuscript "$ms" --doc 'x=X:main.tex' --doc 'y=Text:main.tex' --port 19180 --ts-port 19080 --no-start > /dev/null 2>&1
env_old="$T/src/old-t.env"
sed 's/^DOCS=.*/DOCS="x= :main.tex;y=Text:main.tex"/' "$env_old" > "$T/old.env" && cat "$T/old.env" > "$env_old"
out=$("$PV" doc list old-t 2>&1)
rc=$?
chk "doc list shows a document with a blank name, and the ones after it" \
    "[[ $rc -eq 0 ]] && grep -qE '^x +main.tex$' <<< \"\$out\" && grep -qE '^y +Text +main.tex$' <<< \"\$out\""
chk "status and snippet name its key with the others" \
    "'$PV' status old-t 2>&1 | has -E '^  docs +2: x,y$' && '$PV' snippet old-t 2>&1 | has -F 'Docs: x,y'"
out=$("$PV" run old-t 2>&1)
rc=$?
chk "run refuses it, as the server does, and names it" "[[ $rc -eq 1 && \"\$out\" == 'limn: --doc x: display name is empty' ]]"
chk "doc add refuses another one" \
    "! '$PV' doc add old-t --doc 'z=  :main.tex' > '$T/old.out' 2>&1 && grep -qx 'limn: --doc z: display name is empty' '$T/old.out'"
cp "$env_old" "$T/old.env"
out=$("$PV" doc remove old-t y 2>&1)
rc=$?
chk "a healthy document beside it can be removed, with a warning about the one that stays" \
    "[[ $rc -eq 0 ]] && grep -qx 'DOCS=\"x= :main.tex\"' '$env_old' && grep -q 'warning: .*--doc x: display name is empty' <<< \"\$out\""
cat "$T/old.env" > "$env_old"
out=$("$PV" doc remove old-t x 2>&1)
rc=$?
chk "...and so can the one with the blank name" "[[ $rc -eq 0 ]] && grep -qx 'DOCS=y=Text:main.tex' '$env_old' && ! grep -q warning <<< \"\$out\""
"$PV" remove old-t > /dev/null 2>&1

echo "── 10. run with DOCS; MAIN/DOCS conflict; documents in list/status/snippet ──"
argv=$(LIMN_PRINT_ARGV=1 "$PV" run docs-1 2> "$T/docs-run.err")
rc=$?
chk "run builds four --doc arguments and no --main" \
    "[[ $rc -eq 0 ]] && grep -qx -- '--doc' <<< \"\$argv\" \
     && grep -qx 'ms=본문:main.tex' <<< \"\$argv\" \
     && grep -qx 'rr=답변서:submission/review_response/review_response.tex' <<< \"\$argv\" \
     && grep -qx 'sub=제출본 PDF:submission/submission_ready/manuscript.pdf' <<< \"\$argv\" \
     && grep -qx 'wd=넓게:wide::deep/main2.tex' <<< \"\$argv\" \
     && ! grep -qx -- '--main' <<< \"\$argv\""

printf 'MAIN=main.tex\n' >> "$T/src/docs-1.env"
chk "run refuses a config with both MAIN and DOCS" \
    "! LIMN_PRINT_ARGV=1 '$PV' run docs-1 > /dev/null 2> '$T/docs-conflict.err' && grep -q 'MAIN' '$T/docs-conflict.err'"
sed -i.bak '/^MAIN=/d' "$T/src/docs-1.env" && rm -f "$T/src/docs-1.env.bak"

lst2=$("$PV" list 2>&1)
chk "list's docs column shows 4 for docs-1" "awk '\$1==\"docs-1\"{print \$7}' <<< \"\$lst2\" | has -x 4"
st=$("$PV" status docs-1 2>&1)
chk "status shows the document count and key list" "grep -q 'docs         4: ms,rr,sub,wd' <<< \"\$st\""
snip=$("$PV" snippet docs-1 2>&1)
chk "snippet shows the doc key list, the #doc= link, and the pins.md subsection hint" \
    "grep -q 'Docs: ms,rr,sub,wd' <<< \"\$snip\" && grep -q '#doc=<key>' <<< \"\$snip\" && grep -q 'pins.md' <<< \"\$snip\""

echo "── 10b. figure build commands (DOC_BUILDS=, limn doc build, run --doc-build) ──"
mkdir -p "$ms/figs/out" "$ms/figs/tools" "$ms/.tools" "$ms/limn-state"
printf '{"format": "limn-figure-map/1"}\n' > "$ms/figs/out/figures.limnmap.json"
for f in "$ms/figs/build.sh" "$ms/.tools/build.sh" "$ms/limn-state/build.sh" "$ms/../outside.sh"; do
    printf '#!/bin/sh\n' > "$f"
    chmod 755 "$f"
done
printf '#!/bin/sh\n' > "$ms/figs/plain.sh"
chmod 644 "$ms/figs/plain.sh"
ln -s ../build.sh "$ms/figs/tools/inside"
ln -s "$ms/../outside.sh" "$ms/figs/tools/outside"
"$PV" add docs-fb --manuscript "$ms" --no-serve --doc 'ms=본문:main.tex' --doc 'fig=그림:figs::out/figures.limnmap.json' \
    --no-start > /dev/null 2>&1
env_fb="$T/src/docs-fb.env"
chk "a new instance has no DOC_BUILDS line" "! grep -q '^DOC_BUILDS=' '$env_fb'"
out=$("$PV" doc build docs-fb fig figs/build.sh 2>&1)
rc=$?
chk "doc build sets the figure document's command in DOC_BUILDS" "[[ $rc -eq 0 ]] && grep -qx 'DOC_BUILDS=fig=figs/build.sh' '$env_fb'"
chk "doc build keeps DOCS as it was" "grep -qx 'DOCS=ms=본문:main.tex;fig=그림:figs::out/figures.limnmap.json' '$env_fb'"
chk "without a restart, doc build only prints a hint" "grep -q 'a restart is required' <<< \"\$out\""
chk "doc list shows the build command next to its document" "'$PV' doc list docs-fb | has -E '^fig .*\(build: figs/build.sh\)$'"
argv=$(LIMN_PRINT_ARGV=1 "$PV" run docs-fb 2> "$T/docs-fb-run.err")
rc=$?
chk "run passes the command as --doc-build <key>=<path>" \
    "[[ $rc -eq 0 ]] && grep -A1 -x -- '--doc-build' <<< \"\$argv\" | has -x 'fig=figs/build.sh'"
"$PV" doc build docs-fb fig figs/tools/inside > /dev/null 2>&1
chk "setting it again replaces the entry (a link inside the tree is accepted)" "grep -qx 'DOC_BUILDS=fig=figs/tools/inside' '$env_fb'"
for bad in "ms figs/build.sh|only a figure document" \
    "nope figs/build.sh|no document has the key" \
    "fig $ms/figs/build.sh|relative to MANUSCRIPT" \
    "fig figs/plain.sh|not an executable regular file" \
    "fig figs/missing.sh|not an executable regular file" \
    "fig figs/out|not an executable regular file" \
    "fig ../outside.sh|outside MANUSCRIPT" \
    "fig figs/tools/outside|outside MANUSCRIPT" \
    "fig .tools/build.sh|dot-named part (.tools)"; do
    read -r bkey bpath <<< "${bad%%|*}"
    bout=$("$PV" doc build docs-fb "$bkey" "$bpath" 2>&1)
    brc=$?
    chk "doc build refuses $bkey=$bpath (${bad#*|}) and leaves DOC_BUILDS as it was" \
        "[[ $brc -ne 0 ]] && grep -qF -- '${bad#*|}' <<< \"\$bout\" && grep -qx 'DOC_BUILDS=fig=figs/tools/inside' '$env_fb'"
done
printf 'STATE_DIR=%s\n' "$ms/limn-state" >> "$env_fb"
bout=$("$PV" doc build docs-fb fig limn-state/build.sh 2>&1)
brc=$?
chk "doc build refuses a file inside the state dir" "[[ $brc -ne 0 ]] && grep -q 'inside the state dir' <<< \"\$bout\""
# The state dir is told by the folder itself: a link to it stands for another letter case, which only some disks open.
ln -s limn-state "$ms/state-too"
for bstate in "$ms/state-too" "$ms/LIMN-State" "$ms"; do
    [[ -d "$bstate" ]] || continue
    sed -i.bak "s|^STATE_DIR=.*|STATE_DIR=$bstate|" "$env_fb" && rm -f "${env_fb:?}.bak"
    bout=$("$PV" doc build docs-fb fig limn-state/build.sh 2>&1)
    brc=$?
    chk "doc build refuses a file inside the state dir named ${bstate##*/}" \
        "[[ $brc -ne 0 ]] && grep -q 'inside the state dir' <<< \"\$bout\""
done
sed -i.bak "s|^STATE_DIR=.*|STATE_DIR=$(dirname "$ms")|" "$env_fb" && rm -f "${env_fb:?}.bak"
chk "a state dir above the manuscript takes no file from it, as at the server" \
    "'$PV' doc build docs-fb fig figs/tools/inside > /dev/null 2>&1"
rm -f "${ms:?}/state-too"
sed -i.bak '/^STATE_DIR=/d' "$env_fb" && rm -f "${env_fb:?}.bak"
"$PV" doc add docs-fb --doc 'sub=제출본 PDF:submission/submission_ready/manuscript.pdf' > /dev/null 2>&1
chk "another doc command rewriting the config keeps DOC_BUILDS" "grep -qx 'DOC_BUILDS=fig=figs/tools/inside' '$env_fb'"
chmod 644 "$ms/figs/build.sh"
chk "run refuses a configured command that is no longer executable" \
    "! LIMN_PRINT_ARGV=1 '$PV' run docs-fb > /dev/null 2> '$T/docs-fb-bad.err' && grep -q 'not an executable regular file' '$T/docs-fb-bad.err'"
chmod 755 "$ms/figs/build.sh"
: > "$STUB_LOG"
"$PV" doc build docs-fb fig --clear --restart > /dev/null 2>&1
chk "doc build --clear removes the entry (no DOC_BUILDS line left) and --restart restarts the unit" \
    "! grep -q '^DOC_BUILDS=' '$env_fb' && grep -q 'restart limn@docs-fb.service' '$STUB_LOG'"
chk "--clear on a document without a command is refused" "! '$PV' doc build docs-fb fig --clear >/dev/null 2>&1"
argv=$(LIMN_PRINT_ARGV=1 "$PV" run docs-fb 2> /dev/null)
chk "without DOC_BUILDS run passes no --doc-build" "! grep -qx -- '--doc-build' <<< \"\$argv\""
"$PV" doc build docs-fb fig figs/build.sh > /dev/null 2>&1
"$PV" doc remove docs-fb fig > /dev/null 2>&1
chk "doc remove drops the removed document's build command" \
    "! grep -q '^DOC_BUILDS=' '$env_fb' && grep -qx 'DOCS=\"ms=본문:main.tex;sub=제출본 PDF:submission/submission_ready/manuscript.pdf\"' '$env_fb'"
"$PV" add single-fb --manuscript "$ms" --main main.tex --no-serve --no-start > /dev/null 2>&1
chk "doc build refuses an instance without DOCS" "! '$PV' doc build single-fb fig figs/build.sh >/dev/null 2>&1"
printf 'DOC_BUILDS=fig=figs/build.sh\n' >> "$T/src/single-fb.env"
chk "run refuses DOC_BUILDS without DOCS" \
    "! LIMN_PRINT_ARGV=1 '$PV' run single-fb > /dev/null 2> '$T/single-fb.err' && grep -q 'DOC_BUILDS needs DOCS' '$T/single-fb.err'"
# A fresh clone of a repository that commits no renders (ADR-0059 D8): fresh/out/ - the map - does not exist yet.
mkdir -p "$ms/fresh"
printf '#!/bin/sh\n' > "$ms/fresh/render.sh"
printf '#!/bin/sh\n' > "$ms/fresh/render2.sh"
chmod 755 "$ms/fresh/render.sh" "$ms/fresh/render2.sh"
docs_before=$(grep '^DOCS=' "$env_fb")
bout=$("$PV" doc add docs-fb --doc 'nf=새 그림:fresh::out/figures.limnmap.json' 2>&1)
brc=$?
chk "doc add without --build still refuses a missing figure map" \
    "[[ $brc -ne 0 ]] && grep -q 'file does not exist' <<< \"\$bout\" && grep -qxF -- '$docs_before' '$env_fb'"
bout=$("$PV" doc add docs-fb --build fresh/render.sh --doc 'nf=새 그림:fresh::out/figures.limnmap.json' 2>&1)
brc=$?
chk "doc add refuses --build before any --doc" \
    "[[ $brc -ne 0 ]] && grep -q 'follows the --doc' <<< \"\$bout\" && grep -qxF -- '$docs_before' '$env_fb'"
bout=$("$PV" doc add docs-fb --doc 'nf=새 그림:fresh::out/figures.limnmap.json' --build fresh/missing.sh 2>&1)
brc=$?
chk "doc add refuses a --build that is not an executable of the tree, writing nothing" \
    "[[ $brc -ne 0 ]] && grep -q 'not an executable regular file' <<< \"\$bout\" && grep -qxF -- '$docs_before' '$env_fb' && ! grep -q '^DOC_BUILDS=' '$env_fb'"
bout=$("$PV" doc add docs-fb --doc 'nf=새 그림:fresh/out/figures.limnmap.json' --build fresh/render.sh 2>&1)
brc=$?
chk "doc add refuses a missing map whose folder is missing too (plain form)" \
    "[[ $brc -ne 0 ]] && grep -q 'neither does its folder' <<< \"\$bout\" && grep -qxF -- '$docs_before' '$env_fb'"
bout=$("$PV" doc add docs-fb --doc 'nt=새 본문:fresh/gone.tex' --build fresh/render.sh 2>&1)
brc=$?
chk "a --build does not excuse a missing file that is not a figure map" \
    "[[ $brc -ne 0 ]] && grep -q 'file does not exist' <<< \"\$bout\" && grep -qxF -- '$docs_before' '$env_fb'"
bout=$("$PV" doc add docs-fb --doc 'nf=새 그림:fresh::out/figures.limnmap.json' --build fresh/render.sh 2>&1)
brc=$?
chk "doc add with --build accepts a figure document whose map does not exist yet, writing both entries" \
    "[[ $brc -eq 0 ]] && grep -q 'nf=새 그림:fresh::out/figures.limnmap.json' '$env_fb' && grep -qx 'DOC_BUILDS=nf=fresh/render.sh' '$env_fb' && grep -q 'build command of nf: fresh/render.sh' <<< \"\$bout\""
argv=$(LIMN_PRINT_ARGV=1 "$PV" run docs-fb 2> "$T/docs-fb-fresh.err")
rc=$?
chk "run starts a fresh clone: the mapless figure document and its --doc-build are passed" \
    "[[ $rc -eq 0 ]] && grep -A1 -x -- '--doc-build' <<< \"\$argv\" | has -x 'nf=fresh/render.sh' && grep -A1 -x -- '--doc' <<< \"\$argv\" | has -x 'nf=새 그림:fresh::out/figures.limnmap.json'"
"$PV" doc build docs-fb nf fresh/render2.sh > /dev/null 2>&1
chk "doc build replaces the command of a document whose map does not exist yet" "grep -qx 'DOC_BUILDS=nf=fresh/render2.sh' '$env_fb'"
bout=$("$PV" doc build docs-fb nf --clear 2>&1)
brc=$?
chk "doc build --clear refuses to leave a mapless figure document without its command" \
    "[[ $brc -ne 0 ]] && grep -q 'file does not exist' <<< \"\$bout\" && grep -qx 'DOC_BUILDS=nf=fresh/render2.sh' '$env_fb'"
"$PV" doc remove docs-fb nf > /dev/null 2>&1
chk "doc remove drops the mapless document and its command" "! grep -q 'nf=' '$env_fb'"
rm -rf "${ms:?}/fresh"
for n in docs-fb single-fb; do "$PV" remove "$n" > /dev/null 2>&1; done
rm -rf "${ms:?}/figs/tools" "${ms:?}/figs/build.sh" "${ms:?}/figs/plain.sh" "${ms:?}/.tools" "${ms:?}/limn-state" "${ms:?}/../outside.sh"

echo "── 10c. translation pairs (PAIRS=, limn doc pair, unpair, list, run --pair) ──"
mkdir -p "$ms/pairs"
for f in ko en ja fr zh x1; do printf '\\documentclass{article}\n\\begin{document}%s\\end{document}\n' "$f" > "$ms/pairs/$f.tex"; done
printf '# notes\n' > "$ms/pairs/notes.md"
printf '%%PDF-1.4\n' > "$ms/pairs/view.pdf"
printf '{"format": "limn-figure-map/1"}\n' > "$ms/pairs/figures.limnmap.json"
printf '#!/bin/sh\n' > "$ms/pairs/build.sh"
chmod 755 "$ms/pairs/build.sh"
"$PV" add docs-pr --manuscript "$ms" --no-serve --doc 'ko=본문(한글):pairs/ko.tex' --doc 'en=본문(영어):pairs/en.tex' \
    --doc 'ja=일문:pairs/ja.tex' --doc 'fr=불문:pairs/fr.tex' --doc 'nt=메모:pairs/notes.md' --doc 'pd=PDF:pairs/view.pdf' \
    --doc 'fg=그림:pairs/figures.limnmap.json' --doc 'zh=중문:pairs/zh.tex' --no-start > /dev/null 2>&1
env_pr="$T/src/docs-pr.env"
chk "a new instance has no PAIRS line" "[[ -f '$env_pr' ]] && ! grep -q '^PAIRS=' '$env_pr'"
argv=$(LIMN_PRINT_ARGV=1 "$PV" run docs-pr 2> /dev/null)
chk "without PAIRS run passes no --pair" "! grep -qx -- '--pair' <<< \"\$argv\""
out=$("$PV" doc pair docs-pr ko en 2>&1)
rc=$?
chk "doc pair writes PAIRS=<source>=<translation>" "[[ $rc -eq 0 ]] && grep -qx 'PAIRS=ko=en' '$env_pr'"
chk "doc pair keeps DOCS as it was" "grep -q '^DOCS=' '$env_pr' && grep -qF 'ko=본문(한글):pairs/ko.tex;en=본문(영어):pairs/en.tex;ja=' '$env_pr'"
chk "without a restart, doc pair only prints a hint" "grep -q 'a restart is required' <<< \"\$out\""
"$PV" doc pair docs-pr ja fr > /dev/null 2>&1
chk "a second pair is appended with ';'" "grep -qx 'PAIRS=ko=en;ja=fr' '$env_pr'"
dl=$("$PV" doc list docs-pr 2>&1)
chk "doc list shows one line per pair" "[[ \$(grep -cE '^pair ' <<< \"\$dl\") -eq 2 ]] && grep -qE '^pair +ko=en( |\$)' <<< \"\$dl\" && grep -qE '^pair +ja=fr( |\$)' <<< \"\$dl\""
argv=$(LIMN_PRINT_ARGV=1 "$PV" run docs-pr 2> "$T/docs-pr-run.err")
rc=$?
chk "run passes one --pair <source>=<translation> per entry" \
    "[[ $rc -eq 0 && \$(grep -cx -- '--pair' <<< \"\$argv\") -eq 2 ]] && grep -A1 -x -- '--pair' <<< \"\$argv\" | has -x 'ko=en' && grep -A1 -x -- '--pair' <<< \"\$argv\" | has -x 'ja=fr'"
sum_pr=$(cksum < "$env_pr")
for bad in "nope en|no document has the key" \
    "ko nope|no document has the key" \
    "ko ko|different documents" \
    "nt zh|not a LaTeX document" \
    "pd zh|not a LaTeX document" \
    "fg zh|not a LaTeX document" \
    "ko ja|already in a pair" \
    "zh en|already in a pair" \
    "ko en|already in a pair"; do
    read -r bs bt <<< "${bad%%|*}"
    bout=$("$PV" doc pair docs-pr "$bs" "$bt" 2>&1)
    brc=$?
    chk "doc pair refuses $bs=$bt (${bad#*|}) and leaves the config byte-identical" \
        "[[ $brc -ne 0 ]] && grep -qF -- '${bad#*|}' <<< \"\$bout\" && [[ \"\$(cksum < '$env_pr')\" == '$sum_pr' ]]"
done
# Keys that would smuggle a second entry or a second line into the config: refused before they are joined into PAIRS.
for bad in "ko|en;ja=fr" "ko|en
ja=fr" "ko|EN" "ko|en=ja" "Ko|en"; do
    bout=$("$PV" doc pair docs-pr "${bad%%|*}" "${bad#*|}" 2>&1)
    brc=$?
    chk "doc pair refuses a malformed key (a ';' or '=' joining two entries, a newline, capitals) and leaves the config byte-identical" \
        "[[ $brc -ne 0 ]] && grep -qF 'must match [a-z0-9-]' <<< \"\$bout\" && [[ \"\$(cksum < '$env_pr')\" == '$sum_pr' ]]"
done
chk "doc pair takes a source and a translation key" "! '$PV' doc pair docs-pr ko >/dev/null 2>&1 && [[ \"\$(cksum < '$env_pr')\" == '$sum_pr' ]]"
chk "doc pair on a nonexistent instance is rejected" "! '$PV' doc pair nope ko en >/dev/null 2>&1"
bout=$("$PV" doc unpair docs-pr zh 2>&1)
brc=$?
chk "doc unpair refuses a key that is in no pair and leaves the config byte-identical" \
    "[[ $brc -ne 0 ]] && grep -q 'in no pair' <<< \"\$bout\" && [[ \"\$(cksum < '$env_pr')\" == '$sum_pr' ]]"
"$PV" doc add docs-pr --doc 'x1=추가:pairs/x1.tex' > /dev/null 2>&1
chk "doc add keeps PAIRS" "grep -qx 'PAIRS=ko=en;ja=fr' '$env_pr' && grep -q 'x1=추가:pairs/x1.tex' '$env_pr'"
"$PV" doc remove docs-pr x1 > /dev/null 2>&1
chk "doc remove of an unpaired document keeps PAIRS" "grep -qx 'PAIRS=ko=en;ja=fr' '$env_pr' && ! grep -q 'x1=' '$env_pr'"
"$PV" doc build docs-pr fg pairs/build.sh > /dev/null 2>&1
chk "doc build keeps PAIRS" "grep -qx 'DOC_BUILDS=fg=pairs/build.sh' '$env_pr' && grep -qx 'PAIRS=ko=en;ja=fr' '$env_pr'"
"$PV" doc build docs-pr fg --clear > /dev/null 2>&1
chk "doc build --clear keeps PAIRS" "! grep -q '^DOC_BUILDS=' '$env_pr' && grep -qx 'PAIRS=ko=en;ja=fr' '$env_pr'"
"$PV" start docs-pr --ignore-claims --no-serve > /dev/null 2>&1
chk "the rewrite of limn start --ignore-claims keeps PAIRS" \
    "grep -qx 'EXTRA_ARGS=\"--no-build --ignore-claims\"' '$env_pr' && grep -qx 'PAIRS=ko=en;ja=fr' '$env_pr'"
: > "$STUB_LOG"
out=$("$PV" doc unpair docs-pr fr --restart 2>&1)
rc=$?
chk "doc unpair removes the pair by either of its keys; --restart restarts the unit" \
    "[[ $rc -eq 0 ]] && grep -qx 'PAIRS=ko=en' '$env_pr' && grep -q 'restart limn@docs-pr.service' '$STUB_LOG'"
chk "doc unpair keeps DOCS and the other pair" "grep -q 'fr=불문:pairs/fr.tex' '$env_pr' && grep -qx 'PAIRS=ko=en' '$env_pr'"
"$PV" doc pair docs-pr ja fr > /dev/null 2>&1
out=$("$PV" doc remove docs-pr fr 2>&1)
chk "doc remove of a paired document drops its pair and says so" \
    "grep -qx 'PAIRS=ko=en' '$env_pr' && ! grep -q 'fr=' '$env_pr' && grep -qF 'pair ja=fr removed' <<< \"\$out\""
"$PV" doc unpair docs-pr ko > /dev/null 2>&1
chk "unpairing the last pair leaves no PAIRS line" "! grep -q '^PAIRS=' '$env_pr'"
argv=$(LIMN_PRINT_ARGV=1 "$PV" run docs-pr 2> /dev/null)
chk "without pairs run passes no --pair again" "! grep -qx -- '--pair' <<< \"\$argv\""
printf 'PAIRS=ko=nt\n' >> "$env_pr"
chk "run refuses a hand-written PAIRS the rules refuse, before the server starts" \
    "! LIMN_PRINT_ARGV=1 '$PV' run docs-pr > /dev/null 2> '$T/docs-pr-bad.err' && grep -q 'not a LaTeX document' '$T/docs-pr-bad.err'"
sed -i.bak '/^PAIRS=/d' "$env_pr" && rm -f "${env_pr:?}.bak"
printf 'PAIRS=ko=en;ko=ja\n' >> "$env_pr"
chk "run refuses a hand-written PAIRS naming a document twice" \
    "! LIMN_PRINT_ARGV=1 '$PV' run docs-pr > /dev/null 2> '$T/docs-pr-bad.err' && grep -q 'already in a pair' '$T/docs-pr-bad.err'"
"$PV" add single-pr --manuscript "$ms" --main main.tex --no-serve --no-start > /dev/null 2>&1
chk "doc pair refuses an instance without DOCS" "! '$PV' doc pair single-pr main main >/dev/null 2>&1"
printf 'PAIRS=ko=en\n' >> "$T/src/single-pr.env"
chk "run refuses PAIRS without DOCS, naming both keys" \
    "! LIMN_PRINT_ARGV=1 '$PV' run single-pr > /dev/null 2> '$T/single-pr.err' && grep -q 'PAIRS needs DOCS' '$T/single-pr.err'"
for n in docs-pr single-pr; do "$PV" remove "$n" > /dev/null 2>&1; done
rm -rf "${ms:?}/pairs"

echo "── 11. default document tab auto-detection (manuscript/<round> + submission/{...}) ──"
std="$T/std-paper"
mkdir -p "$std/manuscript/1st" "$std/manuscript/2nd" "$std/manuscript/changes" \
    "$std/submission/highlights" "$std/submission/cover_letter" "$std/submission/review_response"
printf '\\documentclass{article}\n\\begin{document}v1\\end{document}\n' > "$std/manuscript/1st/main_v1.tex"
printf '\\documentclass{article}\n\\begin{document}v2\\end{document}\n' > "$std/manuscript/2nd/main_v2.tex"
: > "$std/manuscript/changes/notes.tex" # a folder that doesn't start with a number → excluded from round candidates
printf '\\documentclass{article}\n\\begin{document}hl\\end{document}\n' > "$std/submission/highlights/highlights.tex"
printf '\\documentclass{article}\n\\begin{document}cl\\end{document}\n' > "$std/submission/cover_letter/cover_letter.tex"
printf '\\documentclass{article}\n\\begin{document}rr\\end{document}\n' > "$std/submission/review_response/review_response.tex"

sug=$("$PV" doc suggest --manuscript "$std" 2>&1)
chk "doc suggest (initial stage, no reviews/): latest round (2nd) · rr excluded · hl, cl order" \
    "[[ \"\$sug\" == 'ms=본문:manuscript::2nd/main_v2.tex;hl=하이라이트:submission/highlights/highlights.tex;cl=커버레터:submission/cover_letter/cover_letter.tex' ]]"
chk "doc suggest writes nothing" "[[ ! -e '$T/src/std-paper.env' && ! -e '$std/limn.env' ]]"

mkdir -p "$std/reviews"
sug=$("$PV" doc suggest --manuscript "$std" 2>&1)
chk "doc suggest (revision stage, reviews/ present): ms, rr, hl, cl order" \
    "[[ \"\$sug\" == 'ms=본문:manuscript::2nd/main_v2.tex;rr=답변서:submission/review_response/review_response.tex;hl=하이라이트:submission/highlights/highlights.tex;cl=커버레터:submission/cover_letter/cover_letter.tex' ]]"
sug=$("$PV" doc suggest --manuscript "$std" --stage initial 2>&1)
chk "--stage initial drops rr even if reviews/ exists" \
    "[[ \"\$sug\" == 'ms=본문:manuscript::2nd/main_v2.tex;hl=하이라이트:submission/highlights/highlights.tex;cl=커버레터:submission/cover_letter/cover_letter.tex' ]]"
sug=$("$PV" doc suggest --manuscript "$std" --stage revision 2>&1)
chk "explicit --stage revision gives the same result" \
    "[[ \"\$sug\" == 'ms=본문:manuscript::2nd/main_v2.tex;rr=답변서:submission/review_response/review_response.tex;hl=하이라이트:submission/highlights/highlights.tex;cl=커버레터:submission/cover_letter/cover_letter.tex' ]]"

std2="$T/std-paper-no-optional"
mkdir -p "$std2/manuscript/1st" "$std2/submission/review_response" "$std2/reviews"
printf '\\documentclass{article}\n\\begin{document}v1\\end{document}\n' > "$std2/manuscript/1st/main.tex"
printf '\\documentclass{article}\n\\begin{document}rr\\end{document}\n' > "$std2/submission/review_response/review_response.tex"
sug=$("$PV" doc suggest --manuscript "$std2" 2>&1)
chk "missing hl/cl files just drop those tabs (only ms, rr remain)" \
    "[[ \"\$sug\" == 'ms=본문:manuscript::1st/main.tex;rr=답변서:submission/review_response/review_response.tex' ]]"

chk "doc suggest is rejected for a non-standard layout (non-standard → provide --doc by hand)" \
    "! '$PV' doc suggest --manuscript '$ms' >/dev/null 2>&1"
# The adds below give explicit --port/--ts-port because §2/§8/§9 have already used up most of the
# TS_MIN-TS_MAX (18005-18012) auto-assign pool — this avoids unrelated failures from pool exhaustion
# (this section's focus is DOCS content, not ports).
"$PV" add nonstd --manuscript "$ms" --port 19101 --ts-port 19001 --no-serve --no-start > /dev/null 2>&1
chk "add also falls back to single MAIN without --main/--doc on the same manuscript (no manuscript/<round> structure) — same as the old behavior" \
    "grep -qx 'MAIN=main.tex' '$T/src/nonstd.env' && ! grep -q '^DOCS=' '$T/src/nonstd.env'"

out=$("$PV" add std-auto --manuscript "$std" --port 19102 --ts-port 19002 --no-serve --no-start 2>&1)
rc=$?
env_std="$T/src/std-auto.env"
chk "add auto-detects the standard layout without --doc/--main" "[[ $rc -eq 0 ]]"
chk "prints the auto-detected result line by line" \
    "grep -q 'auto-detected documents:' <<< \"\$out\" && grep -qF '  ms=본문:manuscript::2nd/main_v2.tex' <<< \"\$out\" && grep -qF '  rr=답변서:submission/review_response/review_response.tex' <<< \"\$out\""
chk "DOCS is stored in ms, rr, hl, cl order" \
    "grep -qx 'DOCS=ms=본문:manuscript::2nd/main_v2.tex;rr=답변서:submission/review_response/review_response.tex;hl=하이라이트:submission/highlights/highlights.tex;cl=커버레터:submission/cover_letter/cover_letter.tex' '$env_std'"
chk "the auto-detect path also leaves no MAIN line" "! grep -q '^MAIN=' '$env_std'"

# The root document makes falling back from a broken round scan look like a successful registration.
scan_ms="$T/scan-paper"
mkdir -p "$scan_ms/manuscript/2nd"
printf '%s\n' '\documentclass{article}' > "$scan_ms/other.tex"
printf '%s\n' '\documentclass{article}' > "$scan_ms/manuscript/2nd/paper.tex"
printf '%s\n' '\documentclass{article}' > "$scan_ms/manuscript/2nd/unreadable.tex"
chmod 000 "$scan_ms/manuscript/2nd/unreadable.tex"
if [[ ! -r "$scan_ms/manuscript/2nd/unreadable.tex" ]]; then
    out=$("$PV" add scan-readable --manuscript "$scan_ms" --port 19429 --ts-port 19329 --no-start 2>&1)
    rc=$?
    chk "an unreadable sibling does not hide the readable round main" \
        "[[ $rc -eq 0 ]] && grep -qx 'DOCS=ms=본문:manuscript::2nd/paper.tex' '$T/src/scan-readable.env' && ! grep -q 'PermissionError' <<< \"\$out\""
else
    printf '  · this user can read mode-000 files — skipping the unreadable sibling check\n'
fi

cat > "$T/bin/python-scan-fails" << 'STUB'
#!/usr/bin/env bash
if [[ "$1" == -I && "$4" == -c && "$5" == *'from limn.administration.serve_documents import detect_main'* && "$7" == "$SCAN_FAIL_MODE" ]]; then
    printf 'scanner interpreter failed\n' >&2
    exit 23
fi
exec "$PY" "$@"
STUB
chmod +x "$T/bin/python-scan-fails"
out=$(SCAN_FAIL_MODE=candidates LIMN_PYTHON="$T/bin/python-scan-fails" \
    "$PV" add scan-broken --manuscript "$scan_ms" --port 19430 --ts-port 19330 --no-start 2>&1)
rc=$?
chk "a failed round scanner stops registration before writing a config" \
    "[[ $rc -ne 0 && ! -e '$T/src/scan-broken.env' && ! -e '$T/config/scan-broken.env' ]] && grep -q 'automatic main .* detection failed' <<< \"\$out\""
out=$(SCAN_FAIL_MODE=one LIMN_PYTHON="$T/bin/python-scan-fails" \
    "$PV" add scan-broken-root --manuscript "$ms" --port 19431 --ts-port 19331 --no-start 2>&1)
rc=$?
chk "a failed top-level scanner stops registration before writing a config" \
    "[[ $rc -ne 0 && ! -e '$T/src/scan-broken-root.env' && ! -e '$T/config/scan-broken-root.env' ]] && grep -q 'automatic main .* detection failed' <<< \"\$out\""

out=$("$PV" add std-explicit --manuscript "$std" --port 19103 --ts-port 19003 --no-serve --no-start \
    --doc 'x=문서:submission/highlights/highlights.tex' 2>&1)
chk "an explicit --doc skips auto-detection" "grep -qx 'DOCS=x=문서:submission/highlights/highlights.tex' '$T/src/std-explicit.env'"
chk "the explicit --doc path doesn't print 'auto-detected documents:'" "! grep -q 'auto-detected documents:' <<< \"\$out\""

chk "--stage is only allowed for auto-detection without --doc/--main (rejected together with explicit --main)" \
    "! '$PV' add std-bad --manuscript '$std' --main manuscript/2nd/main_v2.tex --stage initial --no-start >/dev/null 2>&1"

echo "── 12. when there are multiple body candidates inside a round folder: git commit time → mtime → fail on tie ──"
GITBIN=$(command -v git || true)
if [[ -z "$GITBIN" ]]; then
    printf '  · git not found — skipping section 12\n'
else
    # 12a. outside a git repo (untracked): picked by mtime.
    mt="$T/mtime-tie"
    mkdir -p "$mt/manuscript/1st"
    printf '\\documentclass{article}\n\\begin{document}old\\end{document}\n' > "$mt/manuscript/1st/old.tex"
    printf '\\documentclass{article}\n\\begin{document}new\\end{document}\n' > "$mt/manuscript/1st/new.tex"
    touch -d '2020-01-01 00:00:00' "$mt/manuscript/1st/old.tex" 2> /dev/null || touch -t 202001010000 "$mt/manuscript/1st/old.tex"
    touch -d '2024-01-01 00:00:00' "$mt/manuscript/1st/new.tex" 2> /dev/null || touch -t 202401010000 "$mt/manuscript/1st/new.tex"
    sug=$("$PV" doc suggest --manuscript "$mt" 2>&1)
    chk "outside a git repo (untracked), picks the candidate with the more recent mtime" \
        "[[ \"\$sug\" == 'ms=본문:manuscript::1st/new.tex' ]]"

    # 12b. inside a git repo: even with mtime faked the other way, git commit time wins.
    gt="$T/git-tie"
    mkdir -p "$gt/manuscript/1st"
    printf '\\documentclass{article}\n\\begin{document}a\\end{document}\n' > "$gt/manuscript/1st/a.tex"
    printf '\\documentclass{article}\n\\begin{document}b\\end{document}\n' > "$gt/manuscript/1st/b.tex"
    (
        cd "$gt" && "$GITBIN" init -q && "$GITBIN" config user.email t@t && "$GITBIN" config user.name t \
            && "$GITBIN" add manuscript/1st/a.tex \
            && GIT_AUTHOR_DATE='2020-01-01T00:00:00' GIT_COMMITTER_DATE='2020-01-01T00:00:00' "$GITBIN" commit -q -m a \
            && "$GITBIN" add manuscript/1st/b.tex \
            && GIT_AUTHOR_DATE='2024-01-01T00:00:00' GIT_COMMITTER_DATE='2024-01-01T00:00:00' "$GITBIN" commit -q -m b
    ) > /dev/null 2>&1
    # mtime is reversed: a.tex is faked to look more recent — git commit time (b is more recent) must win.
    touch -d '2030-01-01 00:00:00' "$gt/manuscript/1st/a.tex" 2> /dev/null || touch -t 203001010000 "$gt/manuscript/1st/a.tex"
    sug=$("$PV" doc suggest --manuscript "$gt" 2>&1)
    chk "git commit time takes priority over mtime (picks b.tex, the more recently committed, even though mtime says a.tex is newer)" \
        "[[ \"\$sug\" == 'ms=본문:manuscript::1st/b.tex' ]]"

    # 12c. added together in the same commit, so even the commit times tie — fails instead of guessing.
    tie="$T/git-equal"
    mkdir -p "$tie/manuscript/1st"
    printf '\\documentclass{article}\n\\begin{document}x\\end{document}\n' > "$tie/manuscript/1st/x.tex"
    printf '\\documentclass{article}\n\\begin{document}y\\end{document}\n' > "$tie/manuscript/1st/y.tex"
    (
        cd "$tie" && "$GITBIN" init -q && "$GITBIN" config user.email t@t && "$GITBIN" config user.name t \
            && "$GITBIN" add manuscript/1st/x.tex manuscript/1st/y.tex \
            && GIT_AUTHOR_DATE='2022-01-01T00:00:00' GIT_COMMITTER_DATE='2022-01-01T00:00:00' "$GITBIN" commit -q -m both
    ) > /dev/null 2>&1
    err=$("$PV" doc suggest --manuscript "$tie" 2>&1)
    rc=$?
    chk "exits non-zero instead of guessing when even the commit times tie (doc suggest)" "[[ $rc -ne 0 ]]"
    chk "the failure message shows both candidate filenames" "grep -q 'x.tex' <<< \"\$err\" && grep -q 'y.tex' <<< \"\$err\""
    chk "the failure message points to --doc" "grep -q -- '--doc' <<< \"\$err\""

    out=$("$PV" add git-equal --manuscript "$tie" --port 19104 --ts-port 19004 --no-serve --no-start 2>&1)
    rc=$?
    chk "add also fails on a tie and leaves no config behind" "[[ $rc -ne 0 ]] && [[ ! -e '$T/src/git-equal.env' ]]"
    chk "add's failure message also shows the candidates and points to --doc" "grep -q 'x.tex' <<< \"\$out\" && grep -q 'y.tex' <<< \"\$out\" && grep -q -- '--doc' <<< \"\$out\""
    # A .tex at the top of the folder is not the manuscript the round folder holds, so it does not settle the tie.
    cp "$tie/manuscript/1st/x.tex" "$tie/slides.tex"
    out=$("$PV" add git-equal --manuscript "$tie" --port 19104 --ts-port 19004 --no-serve --no-start 2>&1)
    rc=$?
    chk "...and it does not register a .tex outside the round folder in place of the two" \
        "[[ $rc -ne 0 ]] && [[ ! -e '$T/src/git-equal.env' ]] && [[ \$(grep -c '^limn: ' <<< \"\$out\") -eq 1 ]]"
fi

echo "── 13. access control keys (v0.2): AUTH, AGENT_LOOPBACK, BIND, … → server flags ──"
# A v0.1-style config written by hand (no access keys) must give exactly the v0.1 argv.
v01_config
argv=$(LIMN_PRINT_ARGV=1 "$PV" run v01 2> "$T/v01.err")
want=$(printf '%s\n' "$PY" "$ROOT/src/limn/server.py" --manuscript "$ms" --port 19130 --state-dir "$T/data/v01" \
    --main main.tex --git-pull --label "Paper V" --no-build)
chk "a v0.1 config (no access keys) yields exactly the v0.1 argv" "[[ \"\$argv\" == \"\$want\" ]]"

acc="$T/config/acc.env"
cp "$T/config/v01.env" "$acc"
sed -i.bak 's#^STATE_DIR=.*#STATE_DIR='"$T"'/data/acc#' "$acc" && rm -f "$acc.bak"
cat >> "$acc" << 'EOF'
AUTH=trusted-proxy
AGENT_LOOPBACK=0
BIND=0.0.0.0
PUBLIC_HOSTS=limn.example.com,alt.example.com:8443
TRUSTED_PROXIES=10.0.0.5,::1
PROXY_USER_HEADER=X-Auth-User
PROXY_NAME_HEADER=X-Auth-Name
PROXY_EMAIL_HEADER=X-Auth-Email
MEMBERS_ONLY=1
LOCAL_USER=alice
EOF
argv=$(LIMN_PRINT_ARGV=1 "$PV" run acc 2> "$T/acc.err")
rc=$?
pair() { grep -A1 -x -- "$1" <<< "$argv" | sed -n 2p; }
chk "run with access keys succeeds" "[[ $rc -eq 0 ]]"
chk "AUTH → --auth" "[[ \$(pair --auth) == trusted-proxy ]]"
chk "AGENT_LOOPBACK=0 → --no-agent-loopback" "grep -qx -- '--no-agent-loopback' <<< \"\$argv\" && ! grep -qx -- '--agent-loopback' <<< \"\$argv\""
chk "BIND → --bind" "[[ \$(pair --bind) == 0.0.0.0 ]]"
chk "PUBLIC_HOSTS → --public-host" "[[ \$(pair --public-host) == 'limn.example.com,alt.example.com:8443' ]]"
chk "TRUSTED_PROXIES → --trusted-proxies" "[[ \$(pair --trusted-proxies) == '10.0.0.5,::1' ]]"
chk "PROXY_*_HEADER → the header flags" "[[ \$(pair --proxy-user-header) == X-Auth-User && \$(pair --proxy-name-header) == X-Auth-Name && \$(pair --proxy-email-header) == X-Auth-Email ]]"
chk "MEMBERS_ONLY=1 → --members-only" "grep -qx -- '--members-only' <<< \"\$argv\""
chk "LOCAL_USER → --local-user" "[[ \$(pair --local-user) == alice ]]"
chk "the packaged server accepts every access flag run builds" \
    "\"$PY\" '$ROOT/src/limn/server.py' --help > '$T/help.txt' && for f in --auth --no-agent-loopback --agent-loopback --tailnet-agent --bind --public-host --trusted-proxies --proxy-user-header --proxy-name-header --proxy-email-header --members-only --local-user --i-know-this-is-insecure; do grep -q -- \"\$f\" '$T/help.txt' || exit 1; done"

badrun() { # badrun <label> <KEY=VALUE lines...> — the v0.1 config plus these lines must be refused with a message
    local label=$1
    shift
    cp "$T/config/v01.env" "$T/config/bad.env"
    printf '%s\n' "$@" >> "$T/config/bad.env"
    chk "$label" "! LIMN_PRINT_ARGV=1 '$PV' run bad > /dev/null 2> '$T/bad.err' && grep -q . '$T/bad.err'"
}
badrun "rejects an unknown AUTH" "AUTH=oidc"
badrun "rejects AGENT_LOOPBACK other than 0/1" "AGENT_LOOPBACK=yes"
badrun "rejects MEMBERS_ONLY other than 0/1" "MEMBERS_ONLY=true"
badrun "rejects a BIND that is not an IP address" "BIND=example.com"
badrun "refuses a non-loopback BIND without AUTH=trusted-proxy (no restart loop)" "BIND=0.0.0.0"
badrun "refuses AGENT_LOOPBACK=1 under AUTH=local" "AUTH=local" "AGENT_LOOPBACK=1"
badrun "refuses AGENT_LOOPBACK=1 with a non-loopback BIND" "AUTH=trusted-proxy" "BIND=0.0.0.0" "AGENT_LOOPBACK=1"
badrun "rejects TAILNET_AGENT other than 0/1" "TAILNET_AGENT=on"
badrun "refuses TAILNET_AGENT=1 with AGENT_LOOPBACK=0" "TAILNET_AGENT=1" "AGENT_LOOPBACK=0"
badrun "refuses TAILNET_AGENT=1 under AUTH=local" "AUTH=local" "TAILNET_AGENT=1"
badrun "rejects a malformed PUBLIC_HOSTS" "PUBLIC_HOSTS=https://x.example.com/"
badrun "rejects a malformed TRUSTED_PROXIES" "TRUSTED_PROXIES=proxy.example.com"
badrun "rejects a malformed proxy header name" "PROXY_USER_HEADER=X User"
badrun "rejects a UI_LANG other than ko|en (like ACCENT)" "UI_LANG=fr"
cp "$T/config/v01.env" "$T/config/insec.env"
printf 'BIND=0.0.0.0\nEXTRA_ARGS="--no-build --i-know-this-is-insecure"\n' >> "$T/config/insec.env"
argv=$(LIMN_PRINT_ARGV=1 "$PV" run insec 2> /dev/null)
chk "a non-loopback BIND is accepted with --i-know-this-is-insecure in EXTRA_ARGS" "grep -qx -- '--i-know-this-is-insecure' <<< \"\$argv\" && [[ \$(grep -A1 -x -- --bind <<< \"\$argv\" | sed -n 2p) == 0.0.0.0 ]]"
cp "$T/config/v01.env" "$T/config/lb1.env"
printf 'AGENT_LOOPBACK=1\n' >> "$T/config/lb1.env"
chk "AGENT_LOOPBACK=1 → --agent-loopback (tailscale, loopback)" "LIMN_PRINT_ARGV=1 '$PV' run lb1 2>/dev/null | has -x -- '--agent-loopback'"
cp "$T/config/v01.env" "$T/config/tn1.env"
printf 'TAILNET_AGENT=1\n' >> "$T/config/tn1.env"
chk "TAILNET_AGENT=1 → --tailnet-agent (v0.2.1 opt-in)" "LIMN_PRINT_ARGV=1 '$PV' run tn1 2>/dev/null | has -x -- '--tailnet-agent'"
chk "a v0.1 config adds no --tailnet-agent" "! LIMN_PRINT_ARGV=1 '$PV' run v01 2>/dev/null | has -- '--tailnet-agent'"

"$PV" add acc-add --manuscript "$ms" --port 19131 --ts-port 19031 --auth local --no-serve --no-start > /dev/null 2>&1
chk "add --auth local writes AUTH=local" "grep -qx 'AUTH=local' '$T/src/acc-add.env'"
chk "url gives an instance that limn does not publish the address on its own machine, and says so" \
    "[[ \$('$PV' url acc-add 2> '$T/acc-url.err') == 'http://127.0.0.1:19131/' ]] && grep -q 'on this machine only' '$T/acc-url.err' && '$PV' url 2>/dev/null | has -E '^acc-add +http://127.0.0.1:19131/$'"
chk "add without --auth writes no AUTH line (server default = tailscale)" "! grep -q '^AUTH=' '$T/src/nonstd.env'"
chk "add rejects an unknown --auth" "! '$PV' add acc-bad --manuscript '$ms' --port 19132 --ts-port 19032 --auth oidc --no-start >/dev/null 2>&1 && [[ ! -e '$T/src/acc-bad.env' ]]"
chk "add --auth local refuses tailscale serve (no browser could open the viewer through it)" \
    "! '$PV' add acc-ser --manuscript '$ms' --port 19133 --ts-port 19033 --auth local >/dev/null 2>&1 && [[ ! -e '$T/src/acc-ser.env' ]]"
chk "start refuses to serve an AUTH=local instance" "! '$PV' start acc-add > /dev/null 2> '$T/acc-start.err' && grep -q 'answers 403' '$T/acc-start.err' && ! grep -q 'serve --bg' '$STUB_LOG'"
"$PV" doc add acc-add --doc 'rr=답변서:submission/review_response/review_response.tex' > /dev/null 2>&1
chk "doc add keeps the access keys when it rewrites the config" "grep -qx 'AUTH=local' '$T/src/acc-add.env' && grep -q '^DOCS=' '$T/src/acc-add.env'"

"$PV" add ui-a --manuscript "$ms" --port 19141 --ts-port 19041 --ui-lang en --no-serve --no-start > /dev/null 2>&1
chk "add --ui-lang en writes UI_LANG=en" "grep -qx 'UI_LANG=en' '$T/src/ui-a.env'"
chk "add without --ui-lang writes no UI_LANG line (the browser's language decides)" "! grep -q '^UI_LANG=' '$T/src/acc-add.env'"
sed -i.bak 's#^UI_LANG=.*#UI_LANG=ko#' "$T/src/ui-a.env" && rm -f "$T/src/ui-a.env.bak"
argv=$(LIMN_PRINT_ARGV=1 "$PV" run ui-a 2> /dev/null)
chk "UI_LANG=ko → --ui-lang ko" "[[ \$(grep -A1 -x -- --ui-lang <<< \"\$argv\" | sed -n 2p) == ko ]]"
chk "the packaged server accepts --ui-lang" "\"$PY\" '$ROOT/src/limn/server.py' --help | has -- '--ui-lang'"
"$PV" doc add ui-a --doc 'rr=답변서:submission/review_response/review_response.tex' > /dev/null 2>&1
chk "doc add keeps UI_LANG when it rewrites the config" "grep -qx 'UI_LANG=ko' '$T/src/ui-a.env' && grep -q '^DOCS=' '$T/src/ui-a.env'"

echo "── 14. limn token / limn member resolve the instance's state dir ──"
tok=$("$PV" token create v01 --name ci 2> "$T/tok.err")
chk "token create prints the token on stdout only" "[[ \"\$tok\" == limn_* && \$(wc -l <<< \"\$tok\") -eq 1 ]]"
chk "the token lands in STATE_DIR from the config, hashed and 0600" \
    "[[ -f '$T/data/v01/tokens.json' && \$(mode_of '$T/data/v01/tokens.json') == 600 ]] && ! grep -qF \"\$tok\" '$T/data/v01/tokens.json' && grep -q '\"name\": \"ci\"' '$T/data/v01/tokens.json'"
chk "token list shows the name, never the token" "'$PV' token list v01 | has ' ci ' && ! '$PV' token list v01 | has -F \"\$tok\""
chk "token revoke by name" "'$PV' token revoke v01 ci >/dev/null && ! grep -q '\"name\": \"ci\"' '$T/data/v01/tokens.json'"
chk "token on an unknown instance fails" "! '$PV' token list nope >/dev/null 2>&1"
chk "member add/role/list via the instance name" \
    "'$PV' member add v01 alice@example.com --role viewer >/dev/null && '$PV' member role v01 alice@example.com editor >/dev/null && '$PV' member list v01 | has -E '^alice@example.com +editor'"
chk "member remove" "'$PV' member remove v01 alice@example.com >/dev/null && ! grep -q alice '$T/data/v01/people.json'"
chk "--state-dir instead of an instance" "'$PV' member add --state-dir '$T/data/plain' bob@example.com >/dev/null && grep -q bob@example.com '$T/data/plain/people.json'"
"$PV" help > "$T/help.out" 2>&1
chk "limn help lists token and member" "grep -q 'limn token create' '$T/help.out' && grep -q 'limn member add' '$T/help.out' && grep -q -- '--auth' '$T/help.out'"

echo "── 15. token file (ADR-0007): path, run's LIMN_AGENT_TOKEN_FILE, status with BSD stat ──"
chk "token path prints <config dir>/<name>.token" "[[ \$('$PV' token path v01) == '$T/config/v01.token' ]]"
printf '%s\n' 'import os, sys' \
    'print("token-file=" + os.environ.get("LIMN_AGENT_TOKEN_FILE", "(unset)"))' \
    'print("argv=" + " ".join(sys.argv[1:]))' > "$T/fake-server.py"
out=$(LIMN_SERVER="$T/fake-server.py" "$PV" run v01 2>&1)
chk "run hands the server the token file path in LIMN_AGENT_TOKEN_FILE" "grep -qx 'token-file=$T/config/v01.token' <<< \"\$out\""
chk "...and adds no flag for it (a v0.1 config keeps the v0.1 argv)" "! grep -q -- '--agent-token-file' <<< \"\$out\""
# A BSD/macOS-style stat (no -c; -f takes %Lp %u %m) in front of the real one: the token file checks must still work.
mkdir -p "$T/bsd"
cat > "$T/bsd/stat" << 'STUB'
#!/usr/bin/env bash
[[ "$1" == -f ]] || { echo "stat: illegal option -- ${1#-}" >&2; exit 1; }
exec "$PY" -c 'import os, sys
st = os.stat(sys.argv[2])
print(sys.argv[1].replace("%Lp", "%o" % (st.st_mode & 0o7777)).replace("%u", str(st.st_uid)).replace("%m", str(int(st.st_mtime))))' "$2" "$3"
STUB
chmod +x "$T/bsd/stat"
tokf="$T/config/v01.token"
"$PV" token create v01 --name local --save > /dev/null 2>&1
chk "token create --save writes the token file 0600" "[[ \$(mode_of '$tokf') == 600 ]]"
out=$(PATH="$T/bsd:$PATH" "$PV" status v01 2>&1)
chk "status accepts a 0600 token file (BSD stat), and sends it to no one: nothing of ours listens on the port" \
    "grep -q 'not sent: no process of this account listens' <<< \"\$out\" && ! grep -q 'not using it' <<< \"\$out\""
chmod 640 "$tokf"
out=$(PATH="$T/bsd:$PATH" "$PV" status v01 2>&1)
chk "status refuses a token file open to the group (BSD stat)" "grep -q 'open to group or others (mode 640)' <<< \"\$out\" && grep -q 'chmod 600' <<< \"\$out\""
cp -R "$T/config" "$T/a config"
out=$(LIMN_CONFIG_DIR="$T/a config" "$PV" status v01 2>&1)
chk "...and the command that repairs it can be pasted when the folder's name holds a space" "grep -qF \"chmod 600 '$T/a config/v01.token'\" <<< \"\$out\""
chmod 600 "$tokf"
out=$(PATH="$T/bsd:$PATH" "$PV" token revoke v01 local 2>&1)
chk "revoking the saved token removes its file" "[[ ! -e '$tokf' ]] && grep -q 'removed' <<< \"\$out\""

finish
