#!/bin/sh
# Turn the document in folder $2 into what a build publishes (limn.builds.office_build_service), with the tools of the
# machine or of the container it runs in. $1 says which document it is, $3 how many seconds the work may take.
#
#   hwp    document.hwp -> tree/*.json (the layout), layout.json (the pages' sections), document.pdf
#          Each page is drawn for itself, some at the same time: a page whose drawing is that of an earlier build, kept in
#          have/<digest>.pdf, is taken from there. pages/ holds every page of this build under its digest.
#   word   clean.docx and marked.docx -> document.pdf, clean.xml (the text of its pages with its places) and marked.xml
#          (that of the marked pages, with its colours)
#
# A folder fonts/ beside the document is searched for fonts first.
set -eu
kind=$1
seconds=$3
cd "$2"
work=$PWD
export HOME="$work/home"
mkdir -p "$HOME"
if [ -d fonts ]; then
    {
        echo '<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "fonts.dtd"><fontconfig>'
        echo "<dir>$work/fonts</dir><cachedir>$work/home/fonts</cachedir>"
        echo '<include ignore_missing="yes">/etc/fonts/fonts.conf</include></fontconfig>'
    } > fonts.conf
    export FONTCONFIG_FILE="$work/fonts.conf"
fi
limited() {
    if command -v timeout > /dev/null; then timeout -k 5 "$seconds" "$@"; else "$@"; fi
}

digest_of() {
    if command -v sha256sum > /dev/null; then sha256sum "$1"; else shasum -a 256 "$1"; fi | cut -d ' ' -f 1
}

case $kind in
hwp)
    if [ -d fonts ]; then set -- --font-path fonts; else set --; fi
    mkdir -p svg tree pages have
    limited rhwp export-svg document.hwp -o svg "$@" > svg.log 2>&1 &
    svg=$!
    limited rhwp export-render-tree document.hwp -o tree > tree.log 2>&1 &
    tree=$!
    limited rhwp dump-pages document.hwp --json > layout.json 2> layout.log &
    layout=$!
    failed=
    wait "$svg" || failed=svg.log
    wait "$tree" || failed=tree.log
    wait "$layout" || failed=layout.log
    if [ -n "$failed" ]; then
        tail -c 4000 "$failed"
        exit 1
    fi
    grep '글꼴' svg.log | sed 's/: 글꼴 다운로드 실패: [^,]*//g' | tail -c 2000 || true
    number=0
    : > list
    # by page number: document_1000.svg comes before document_101.svg in a listing
    for page in svg/*.svg; do
        digits=${page%.svg}
        digits=${digits##*[!0-9]}
        echo "${digits:-0} $page"
    done | sort -n > drawn
    while read -r _ page; do
        digest=$(digest_of "$page")
        echo "$digest" >> list
        if [ -f "have/$digest.pdf" ]; then
            [ -f "pages/$digest.pdf" ] || cp "have/$digest.pdf" "pages/$digest.pdf"
        else
            echo "$number $digest"
        fi
        number=$((number + 1))
    done < drawn > wanted
    fonts=${1:+$2}
    # rhwp reads the whole document again for each page. Half the cores draw, six pages at a time or more, so that a
    # small machine does not wait and a large one keeps room for others.
    cores=$(getconf _NPROCESSORS_ONLN 2> /dev/null || true)
    case $cores in '' | *[!0-9]*) cores=1 ;; esac
    together=$((cores / 2))
    [ "$together" -ge 6 ] || together=6
    [ "$together" -le 16 ] || together=16
    # shellcheck disable=SC2016  # the inner shell expands them
    # an xargs without input may run its command once all the same
    [ ! -s wanted ] || limited xargs -P "$together" -n 2 sh -c '
        [ -f "pages/$2.pdf" ] && exit 0
        if [ -n "$0" ]; then set -- "$1" "$2" --font-path "$0"; fi
        page=$1; digest=$2; shift 2
        rhwp export-pdf document.hwp -p "$page" -o "pages/$digest.$page.part" "$@" > "pages/$page.log" 2>&1 ||
            { tail -c 2000 "pages/$page.log"; exit 255; }
        mv "pages/$digest.$page.part" "pages/$digest.pdf"
    ' "$fonts" < wanted
    rm -f pages/*.log
    sed 's|.*|pages/&.pdf|' list > parts
    if [ "$(wc -l < parts)" -eq 1 ]; then
        cp "$(cat parts)" document.pdf
    else
        # one command for any number of pages: joined in hundreds, then the hundreds
        mkdir -p joined
        split -l 100 -a 4 parts joined/part.
        for part in joined/part.*; do
            # shellcheck disable=SC2046  # the names are digests
            if [ "$(wc -l < "$part")" -eq 1 ]; then cp "$(cat "$part")" "$part.pdf"; else limited pdfunite $(cat "$part") "$part.pdf"; fi
        done
        set -- joined/part.*.pdf
        if [ $# -eq 1 ]; then mv "$1" document.pdf; else limited pdfunite "$@" document.pdf; fi
    fi
    ;;
word)
    office=$(command -v soffice || command -v libreoffice)
    limited "$office" "-env:UserInstallation=file://$work/home/office" --headless --norestore --convert-to pdf \
        --outdir "$work" clean.docx marked.docx 2>&1 | tail -c 4000
    if [ ! -s clean.pdf ] || [ ! -s marked.pdf ]; then
        echo "LibreOffice made no PDF"
        exit 1
    fi
    for copy in clean marked; do
        limited pdftohtml -xml -i -q -noroundcoord -stdout "$copy.pdf" > "$copy.xml"
    done
    mv clean.pdf document.pdf
    ;;
esac
