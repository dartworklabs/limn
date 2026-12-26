#!/usr/bin/env bash
# Sourced by instances.sh; doc parsing also serves add and status commands.

# Multi-document (--doc/DOCS=) limits. Kept in sync with DOC_KEY_RE/DOCS_MAX/DOC_NAME_MAX on the server side (limn/documents.py).
DOCS_MAX=12
DOC_NAME_MAX=40
# ── multiple documents (--doc / DOCS=) ──
# Format is <key>=<display name>:<path>. Parsing/validation rules are kept in sync with the server
# (parse_doc_arg/make_docs in limn/features/administration/serve_documents.py; the figure-map suffix is
# limn.runtime.documents.MAP_SUFFIX) — the server re-validates on startup, but filtering
# here first means a clear error at `limn add`/`limn doc add` time instead of a systemd Restart loop.
join_semi() { local IFS=';'; printf '%s' "$*"; } # join_semi <items...> -> string joined by ';'
valid_doc_key() { # [a-z0-9-]{1,24}
    matches_ascii "$1" '^[a-z0-9-]+$' || return 1
    local len=${#1}
    ((len >= 1 && len <= 24))
}

# doc_split <entry of DOCS> — fills the DOC_KEY/DOC_NAME/DOC_PATH globals with what <key>=<display name>:<path> holds, judging
# nothing. For the commands that only read a config: a document an older limn registered against a rule of today is still
# listed, and can be removed.
doc_split() {
    local rest=${1#*=}
    DOC_KEY=${1%%=*}
    DOC_NAME=${rest%%:*}
    DOC_PATH=${rest#*:}
}

# blank_name <name> — is there nothing left of the name once the server has taken out the white space (str.split)? Which characters
# of Unicode that is, bash knows only in part, and in some locales not at all.
blank_name() {
    ! matches_ascii "$1" '[!-~]' || return 1
    "$PYTHON" -S -X utf8 -c 'import sys; sys.exit(bool(sys.argv[1].split()))' "$1"
}

# doc_parse_kv <spec> — doc_split for a document that is to be served: dies when the form, the key or the name breaks a rule.
doc_parse_kv() {
    local spec=$1
    # The DOCS line is split on ';', so with one in a name or a path nothing could read the config again.
    [[ "$spec" != *';'* ]] || die "--doc: the display name and the path cannot contain ';' (the DOCS separator): $spec"
    [[ "$spec" == *=* ]] || die "--doc must be in the form <key>=<display name>:<path>: $spec"
    doc_split "$spec"
    valid_doc_key "$DOC_KEY" || die "--doc key must match [a-z0-9-]{1,24}: $DOC_KEY"
    [[ "${spec#*=}" == *:* ]] || die "--doc $DOC_KEY: no ':' between the display name and the path: $spec"
    ! blank_name "$DOC_NAME" || die "--doc $DOC_KEY: display name is empty"
    (($(char_count "$DOC_NAME") <= DOC_NAME_MAX)) || die "--doc $DOC_KEY: display name must be ${DOC_NAME_MAX} characters or fewer: $DOC_NAME"
    [[ -n "$DOC_PATH" ]] || die "--doc $DOC_KEY: path is empty"
}

# The suffixes a --doc path registers as a text document (ADR-0029 D2), lowercase - the same closed list as
# limn.runtime.documents.TEXT_SUFFIXES, which tests/architecture/test_text_suffixes.py keeps equal to this one.
DOC_TEXT_SUFFIXES=".adoc .bash .bib .bst .c .cc .cfg .cjs .cls .cpp .css .csv .go .h .hpp .html .ini .java .jl .js .json .jsx .kt .lua .m .mjs .org .py .pyi .r .rb .rs .rst .scss .sh .sql .sty .swift .text .toml .ts .tsv .tsx .txt .xml .yaml .yml .zsh"

# doc_is_text <path> — whether the path's suffix, compared case-insensitively as the server does, is a text suffix. A
# figure map's suffix in another case (Figures.LIMNMAP.JSON) is neither a map nor text, as the server rules.
# LaTeX's own sources, which a LaTeX main may end in: --main keeps taking them (serve_documents.LATEX_OWN_SUFFIXES, which
# tests/architecture/test_text_suffixes.py keeps equal to this one).
MAIN_LATEX_OWN_SUFFIXES=".bib .bst .cls .sty"

# Whether a --main path names a figure map (any case): a figure document, added with --doc.
main_is_figure_map() {
    local low
    low=$(printf '%s' "${1##*/}" | LC_ALL=C tr '[:upper:]' '[:lower:]')   # tr, not ${..,,}: macOS ships bash 3.2
    [[ "${low%.limnmap.json}" != "$low" ]]
}

# Whether a --main path names a text document that cannot be a LaTeX main: a DOC_TEXT_SUFFIXES suffix other than
# MAIN_LATEX_OWN_SUFFIXES, as serve_documents.pick_documents decides, with the suffix name_suffix reads.
main_is_text_doc() {
    local suf
    suf=$(name_suffix "$1")
    [[ -n "$suf" && " $DOC_TEXT_SUFFIXES " == *" $suf "* && " $MAIN_LATEX_OWN_SUFFIXES " != *" $suf "* ]]
}

doc_is_text() {
    local low suf
    low=$(printf '%s' "${1##*/}" | LC_ALL=C tr '[:upper:]' '[:lower:]')   # tr, not ${base,,}: macOS ships bash 3.2
    [[ "${low%.limnmap.json}" == "$low" ]] || return 1
    suf=$(name_suffix "$low")
    [[ -n "$suf" && " $DOC_TEXT_SUFFIXES " == *" $suf "* ]]
}

# The suffix of a file name as limn.runtime.documents.name_suffix reads it (lower-cased): from the last dot, once the
# leading dots are set aside - a dotfile (.py, ..py) has none - and none for a name ending with a dot. Printed, or nothing.
name_suffix() {
    local base=${1##*/}
    while [[ "$base" == .* ]]; do base=${base#.}; done
    [[ "$base" == *.* && "$base" != *. ]] || return 0
    printf '.%s' "$(printf '%s' "${base##*.}" | LC_ALL=C tr '[:upper:]' '[:lower:]')"
}

# physical_file <path> — the path of an existing file with every symlink resolved, as Python's Path.resolve() gives it
# (serve_documents.parse_doc_arg resolves a --doc path so): its folder by `pwd -P`, then the file's own links followed,
# at most 40 (the kernel's limit). Printed; fails when a folder cannot be entered or the links do not end.
physical_file() {
    local p=$1 dir t i
    for ((i = 0; i < 40; i++)); do
        dir=$(cd "$(dirname "$p")" && pwd -P) || return 1
        [[ "$dir" != / ]] || dir=""
        p="$dir/$(basename "$p")"
        if [[ ! -L "$p" ]]; then
            printf '%s' "$p"
            return 0
        fi
        t=$(readlink "$p") || return 1
        [[ "$t" == /* ]] || t="$dir/$t"
        p=$t
    done
    return 1
}

# awaiting_path <path> — the path of a file that need not exist yet, as Python's Path.resolve() gives it: links followed, also
# those to something that is missing, `.` and `..` taken out also after a folder that is missing. Printed; fails when a folder on
# the way cannot be entered or the links do not end (more than 40, the kernel's limit).
awaiting_path() {
    local dir="" rest=$1/ part to links=0 # the root is an empty dir
    [[ "$1" == /* ]] || dir=$(pwd -P)
    while [[ -n "$rest" ]]; do
        part=${rest%%/*}
        rest=${rest#*/}
        case "$part" in
            "" | .) ;;
            ..) dir=${dir%/*} ;;
            *)
                dir="$dir/$part"
                if [[ -d "$dir" ]]; then
                    dir=$(cd "$dir" && pwd -P) || return 1
                    [[ "$dir" != / ]] || dir=""
                elif [[ -L "$dir" ]]; then
                    ((++links <= 40)) || return 1
                    to=$(readlink "$dir") || return 1
                    dir=${dir%/*}
                    [[ "$to" != /* ]] || dir=""
                    rest="$to/$rest"
                fi
                ;;
        esac
    done
    printf '%s' "${dir:-/}"
}

# dot_part <absolute manuscript path> <absolute path> — the first part of path below the manuscript whose name starts
# with '.', as serve_documents.dot_part (the manuscript tree's rule) reads it: printed, or a failure when path has none
# or is not below the manuscript. Nothing under such a part is the manuscript, so no document may be one.
dot_part() {
    local rest=${2#"$1"/} parts=() part
    [[ "$rest" != "$2" && -n "$rest" ]] || return 1
    IFS=/ read -ra parts <<< "$rest"
    for part in "${parts[@]}"; do
        if [[ "$part" == .* ]]; then
            printf '%s' "$part"
            return 0
        fi
    done
    return 1
}

DOT_NAMED_WHY="Limn never reads a file under a dot-named part of the manuscript (.git, .env, …)"

# listed_file <absolute path> — the path as the folders on its way list it: a name typed composed (NFC) finds the file or folder
# the disk holds taken apart (NFD) and the other way round, by the server's own rule (limn.platform.files.listed_path). A path
# that opens something, or that is all ASCII, is the answer itself. Printed.
listed_file() {
    if [[ -e "$1" ]] || matches_ascii "$1" '^[ -~]*$'; then
        printf '%s' "$1"
        return 0
    fi
    "$PYTHON" -I -X utf8 -c 'import os
from pathlib import Path
import sys
sys.path.insert(0, sys.argv[1])
from limn.platform.files import listed_path

root = Path("/")
sys.stdout.buffer.write(os.fsencode(root / listed_path(root, Path(sys.argv[2]).relative_to(root))))' "$_PKG_ROOT" "$1"
}

# main_check_dot <absolute manuscript path> <main file> — dies when the single document's main file (--main, or the
# detected one), its links followed, has a dot-named part below the manuscript, as serve_documents.main_dot_refusal does.
main_check_dot() {
    local f part
    f=$(physical_file "$2") || die "could not resolve the main file: $2"
    if part=$(dot_part "$1" "$f"); then
        die "the main .tex has a dot-named part ($part) — $DOT_NAMED_WHY, so it cannot serve it: $f"
    fi
}

# doc_check_path <absolute manuscript path> — reads DOC_KEY/DOC_PATH filled by doc_parse_kv and
# validates the path. The `::` notation (<build root>::<main.tex or figure map>) checks that both the build root
# and the main file are inside the manuscript dir. A string pointing outside the manuscript via `../`
# can't be caught by a plain prefix comparison (`$ms/../x` still starts with `$ms/` as a string), so
# it's normalized with `cd .. && pwd -P` before comparing — the same `pwd -P` convention cmd_add uses
# to normalize the manuscript argument itself; the main file's own links are followed too (physical_file), as the server
# resolves it. Neither the build root nor the main file may have a dot-named part below the manuscript (dot_part), as
# serve_documents.parse_doc_arg refuses (DocDotNamed). The file must exist, except a figure map whose key is in
# DOC_BUILD_KEYS (the keys with a build command, space-separated): with nothing there yet and its document folder
# existing it is accepted, as the server accepts it (serve_documents.map_awaits_build) - the build command writes it.
doc_check_path() {
    local ms=$1 path=$DOC_PATH key=$DOC_KEY root="" root_c="" main="" main_c="" part="" folder=""
    if [[ "$path" == *::* ]]; then
        local root_s=${path%%::*} main_s=${path#*::}
        [[ "$main_s" != *::* ]] || die "--doc $key: extended notation takes exactly one <build root>::<main.tex>: $path"
        [[ -n "$root_s" && -n "$main_s" ]] || die "--doc $key: malformed extended notation (build root or main is empty): $path"
        if [[ "$root_s" == /* ]]; then root="$root_s"; else root="$ms/$root_s"; fi
        root=$(listed_file "$root")
        [[ -d "$root" ]] || die "--doc $key: build root dir does not exist: $root"
        root_c=$(cd "$root" && pwd -P) || die "--doc $key: could not resolve the build root path: $root"
        case "$root_c" in
            "$ms"/* | "$ms") ;;
            *) die "--doc $key: build root is outside --manuscript($ms): $root_c" ;;
        esac
        if part=$(dot_part "$ms" "$root_c"); then
            die "--doc $key: the build root has a dot-named part ($part) — $DOT_NAMED_WHY, so it cannot serve this document: $root_c"
        fi
        [[ "$main_s" != /* ]] || die "--doc $key: the main after '::' must be relative to the build root: $main_s"
        main=$(listed_file "$root_c/$main_s")
        [[ "$(name_suffix "$main")" == .tex || "$(name_suffix "$main")" == .typ || "$main" == *.limnmap.json ]] ||
            die "--doc $key: '::' notation is only for LaTeX documents (.tex), Typst (.typ) and figure maps (.limnmap.json): $main"
    else
        if [[ "$path" == /* ]]; then main="$path"; else main="$ms/$path"; fi
        main=$(listed_file "$main")
        # The kind by name_suffix, as serve_documents.parse_doc_arg reads it (a figure map by its exact-case suffix).
        if [[ "$main" != *.limnmap.json ]]; then
            case "$(name_suffix "$main")" in
                .tex | .typ | .pdf | .md | .hwp | .hwpx | .docx) ;;
                .doc) die "--doc $key: the old Word format (.doc) is not accepted; save it as .docx in Word: $main" ;;
                *) doc_is_text "$main" || die "--doc $key: only .tex (LaTeX), .typ (Typst), .hwp or .hwpx (HWP), .docx (Word), .pdf (view-only), .limnmap.json (figure), .md (Markdown) or a text suffix (${DOC_TEXT_SUFFIXES}) are accepted: $main" ;;
            esac
        fi
    fi
    if [[ -f "$main" ]]; then
        main_c=$(physical_file "$main") || die "--doc $key: could not resolve the path: $main"
    elif [[ "$main" == *.limnmap.json && " ${DOC_BUILD_KEYS:-} " == *" $key "* && ! -e "$main" && ! -L "$main" ]]; then
        folder=${root_c:-$(dirname "$main")}
        [[ -d "$folder" ]] || die "--doc $key: the figure map does not exist yet and neither does its folder ($folder) — the build command runs in the document folder, so name an existing one with <folder>::<map>: $main"
        main_c=$(awaiting_path "$main") || die "--doc $key: could not resolve the path: $main"
    else
        die "--doc $key: file does not exist: $main"
    fi
    case "$main_c" in
        "$ms"/*) ;;
        *) die "--doc $key: path is outside --manuscript($ms): $main_c" ;;
    esac
    if part=$(dot_part "$ms" "$main_c"); then
        die "--doc $key: the path has a dot-named part ($part) — $DOT_NAMED_WHY, so it cannot serve this document: $main_c"
    fi
    if [[ -n "$root_c" ]]; then
        case "$main_c" in
            "$root_c"/*) ;;
            *) die "--doc $key: main is outside the build root($root_c): $main_c" ;;
        esac
    fi
}

# validate_doc_specs <absolute manuscript path> <spec...> — validates count, duplicate keys, format,
# and paths, all of it. Dies immediately on any problem (must be filtered before writing the config).
validate_doc_specs() {
    local ms=$1
    shift
    local n=$#
    ((n > 0)) || die "at least one --doc is required"
    ((n <= DOCS_MAX)) || die "--doc allows at most ${DOCS_MAX} (got ${n}); put the others in another instance"
    local seen=" " spec
    for spec in "$@"; do
        doc_parse_kv "$spec"
        case "$seen" in
            *" $DOC_KEY "*) die "--doc key is duplicated: $DOC_KEY" ;;
        esac
        seen="$seen$DOC_KEY "
        doc_check_path "$ms"
    done
}

doc_count() { # doc_count <DOCS string> -> document count (1 if empty, since that's a single document)
    local d=$1
    [[ -n "$d" ]] || {
        printf 1
        return
    }
    local specs=()
    IFS=';' read -ra specs <<< "$d"
    printf '%d' "${#specs[@]}"
}
doc_keys() { # doc_keys <DOCS string> -> comma-joined key list ("main" = single document)
    local d=$1
    [[ -n "$d" ]] || {
        printf main
        return
    }
    local specs=() spec out=""
    IFS=';' read -ra specs <<< "$d"
    for spec in "${specs[@]}"; do
        doc_split "$spec"
        [[ -z "$out" ]] || out+=","
        out+="$DOC_KEY"
    done
    printf '%s' "$out"
}

# detect_round <manuscript/ dir> — picks the subfolder name with the largest leading number
# (1st, 2nd, 3rd, ...). Folders that don't start with a number (e.g. `changes`) are ignored. Fails if none.
detect_round() {
    local mdir=$1 d base n best="" bestn=-1
    for d in "$mdir"/*/; do
        [[ -d "$d" ]] || continue
        base=$(basename "$d")
        [[ "$base" =~ ^([0-9]+) ]] || continue
        n=${BASH_REMATCH[1]}
        if ((10#$n > bestn)); then
            bestn=$((10#$n))
            best=$base
        fi
    done
    [[ -n "$best" ]] || return 1
    printf '%s' "$best"
}

# git_commit_time <file> — prints the commit time (unix epoch) of the most recent commit touching
# that file, in the git repo it belongs to. Prints nothing and fails if git is unavailable, the file
# is outside a repo, or it's untracked (mtime is unreliable — it can be reset or stamped identically
# on a fresh clone/checkout, so git log takes priority).
git_commit_time() {
    local f=$1 dir t
    command -v git > /dev/null 2>&1 || return 1
    dir=$(dirname "$f")
    git -C "$dir" rev-parse --is-inside-work-tree > /dev/null 2>&1 || return 1
    t=$(git -C "$dir" log -1 --format=%ct -- "$(basename "$f")" 2> /dev/null) || return 1
    [[ -n "$t" ]] || return 1
    printf '%s' "$t"
}
# file_mtime <file> — modification time (unix epoch).
file_mtime() { stat_fmt %Y %m "$1"; }

# detect_main_for_round <round dir> — uses the same candidates as detect_main, but if there are several
# (e.g. a leftover prior manuscript with its own \documentclass still sitting in the same round
# folder), picks the file with the most recent git commit time (falls back to mtime if the file is
# outside git or untracked). If even the times tie, doesn't guess — says so, showing the candidate list
# and pointing to --doc, and returns 3. A failed scanner returns 2. Both must stop registration. If there are zero
# candidates, returns 1 (treated as a non-standard layout, and the caller falls back to the old detection).
detect_main_for_round() {
    local d=$1 cands=() f complete=0
    # Process substitution hides the exit status. An empty record marks a scan that completed successfully.
    while IFS= read -r -d '' f; do
        if [[ -z "$f" ]]; then
            complete=1
            break
        fi
        cands+=("$f")
    done < <(main_detection_py candidates "$d" && printf '\0')
    ((complete)) || return 2
    ((${#cands[@]} > 0)) || return 1
    if ((${#cands[@]} == 1)); then
        printf '%s' "$(basename "${cands[0]}")"
        return 0
    fi
    local times=() t i best_t=-1 best_i=-1 tie=0
    for f in "${cands[@]}"; do
        t=$(git_commit_time "$f")
        [[ -n "$t" ]] || t=$(file_mtime "$f")
        [[ -n "$t" ]] || t=-1
        times+=("$t")
    done
    for ((i = 0; i < ${#cands[@]}; i++)); do
        t=${times[$i]}
        if ((t > best_t)); then
            best_t=$t
            best_i=$i
            tie=0
        elif ((t == best_t)); then
            tie=1
        fi
    done
    if ((tie == 1)); then
        local names=() nf
        for nf in "${cands[@]}"; do names+=("$(basename "$nf")"); done
        printf 'limn: %s\n' "multiple \\documentclass candidates in $(basename "$d")/ (even git commit/modification times tie) — could not choose automatically. Specify with --doc: $(IFS=,; printf '%s' "${names[*]}")" >&2
        return 3
    fi
    printf '%s' "$(basename "${cands[$best_i]}")"
}

# detect_docs_layout <absolute manuscript path> <stage: auto|initial|revision> — if the standard
# paper-repo layout (`manuscript/<round>/<main>.tex` + `submission/{highlights,cover_letter,review_response}/*.tex`)
# is present, fills the global array DETECTED_DOCS (same format as --doc specs) in a fixed order
# (ms/rr/hl/cl) and returns 0. `rr` (response letter) is only added at the revision stage, and only if
# the file actually exists. If the round folder or the main file can't be found (non-standard layout),
# fills nothing and returns 1 — the caller falls back to the old single-MAIN detection.
detect_docs_layout() {
    local ms=$1 stage=${2:-auto} mdir round main
    DETECTED_DOCS=()
    mdir="$ms/manuscript"
    [[ -d "$mdir" ]] || return 1
    round=$(detect_round "$mdir") || return 1
    main=$(detect_main_for_round "$mdir/$round") || case $? in
        1) return 1 ;;
        3) exit 1 ;; # a tie, and it has said so: another file at the top of the folder would be a guess too
        *) die "automatic main .tex detection failed in $mdir/$round" ;;
    esac
    DETECTED_DOCS+=("ms=본문:manuscript::$round/$main")
    case "$stage" in
        auto)
            if [[ -d "$ms/reviews" ]]; then stage=revision; else stage=initial; fi
            ;;
        initial | revision) ;;
        *) die "--stage must be auto|initial|revision: $stage" ;;
    esac
    if [[ "$stage" == revision && -f "$ms/submission/review_response/review_response.tex" ]]; then
        DETECTED_DOCS+=("rr=답변서:submission/review_response/review_response.tex")
    fi
    [[ -f "$ms/submission/highlights/highlights.tex" ]] && DETECTED_DOCS+=("hl=하이라이트:submission/highlights/highlights.tex")
    [[ -f "$ms/submission/cover_letter/cover_letter.tex" ]] && DETECTED_DOCS+=("cl=커버레터:submission/cover_letter/cover_letter.tex")
    return 0
}

# ── figure documents' build commands (DOC_BUILDS= / --doc-build, docs/adr/0059-figure-document-builds.md) ──
# The rules are serve_documents.pick_doc_builds' (the server checks again when it starts and before every run): checked
# here first so a bad entry is a clear error at `limn doc build` time instead of a systemd restart loop.

# doc_kind_of <DOCS string> <key> — prints figure when the document keyed so registers a figure map (the exact-case
# .limnmap.json suffix, as serve_documents reads the kind), other for any other document; fails when no document has
# that key.
doc_kind_of() {
    local specs=() spec
    IFS=';' read -ra specs <<< "$1"
    for spec in ${specs[@]+"${specs[@]}"}; do
        doc_split "$spec"
        [[ "$DOC_KEY" == "$2" ]] || continue
        if [[ "$DOC_PATH" == *.limnmap.json ]]; then printf figure; else printf other; fi
        return 0
    done
    return 1
}

# in_state_dir <absolute manuscript path> <physical path below it> <state dir> — succeeds when the path is in the state
# dir: the dir itself stands on the way from the path up to the manuscript, under whatever name the disk opens it by
# (limn.platform.files.LeftOut, the server's rule). A state dir above the manuscript takes nothing away.
in_state_dir() {
    local ms=$1 at=$2 state=$3
    while [[ "$at" != "$ms" && "$at" != / ]]; do
        at=$(dirname "$at")
        [[ ! "$at" -ef "$state" ]] || return 0
    done
    return 1
}

# doc_build_check <absolute manuscript path> <DOCS string> <state dir> <key> <path> — dies unless key names a figure
# document of DOCS and path, relative to the manuscript, names - its links followed - an executable regular file inside
# the manuscript, not under a dot-named part and not in the state dir.
doc_build_check() {
    local ms=$1 docs=$2 state=$3 key=$4 path=$5 kind f part
    kind=$(doc_kind_of "$docs" "$key") || die "build command: no document has the key $key ($(doc_keys "$docs"))"
    [[ "$kind" == figure ]] || die "build command of $key: only a figure document (.limnmap.json) takes a build command"
    [[ -n "$path" ]] || die "build command of $key: the path is empty"
    [[ "$path" != /* ]] || die "build command of $key: the path must be relative to MANUSCRIPT($ms): $path"
    [[ "$path" != *';'* ]] || die "build command of $key: the path cannot contain ';' (the DOC_BUILDS separator): $path"
    f=$(physical_file "$(listed_file "$ms/$path")") || die "build command of $key: could not resolve the path: $ms/$path"
    case "$f" in
        "$ms"/*) ;;
        *) die "build command of $key: the file, its links followed, is outside MANUSCRIPT($ms): $f" ;;
    esac
    if part=$(dot_part "$ms" "$f"); then
        die "build command of $key: the file has a dot-named part ($part) — $DOT_NAMED_WHY, so it cannot run it: $f"
    fi
    if in_state_dir "$ms" "$f" "$state"; then
        die "build command of $key: the file is inside the state dir($state): $f"
    fi
    [[ -f "$f" && -x "$f" ]] || die "build command of $key: not an executable regular file (missing, a folder, or no execute permission): $f"
}

# validate_doc_builds <absolute manuscript path> <DOCS string> <state dir> <DOC_BUILDS string> — checks every entry
# (<key>=<path>, each key once, then doc_build_check). Dies on the first problem.
validate_doc_builds() {
    local ms=$1 docs=$2 state=$3 entries=() e seen=" " key
    IFS=';' read -ra entries <<< "$4"
    for e in ${entries[@]+"${entries[@]}"}; do
        [[ "$e" == *=* ]] || die "DOC_BUILDS entries are <key>=<path>: $e"
        key=${e%%=*}
        case "$seen" in
            *" $key "*) die "DOC_BUILDS names the key twice: $key" ;;
        esac
        seen="$seen$key "
        doc_build_check "$ms" "$docs" "$state" "$key" "${e#*=}"
    done
}

# doc_builds_without <DOC_BUILDS string> <key> — the DOC_BUILDS string without key's entry. Printed.
doc_builds_without() {
    local entries=() kept=() e
    IFS=';' read -ra entries <<< "$1"
    for e in ${entries[@]+"${entries[@]}"}; do
        [[ "${e%%=*}" == "$2" ]] || kept+=("$e")
    done
    join_semi "${kept[@]+"${kept[@]}"}"
}

# doc_build_of <DOC_BUILDS string> <key> — the build command path of key's entry. Printed; fails when it has none.
doc_build_of() {
    local entries=() e
    IFS=';' read -ra entries <<< "$1"
    for e in ${entries[@]+"${entries[@]}"}; do
        if [[ "${e%%=*}" == "$2" ]]; then
            printf '%s' "${e#*=}"
            return 0
        fi
    done
    return 1
}

# doc_build_keys <DOC_BUILDS string> — the keys that have a build command, space-separated (DOC_BUILD_KEYS'
# form, which doc_check_path reads). Printed.
doc_build_keys() {
    local entries=() keys=() e
    IFS=';' read -ra entries <<< "$1"
    for e in ${entries[@]+"${entries[@]}"}; do keys+=("${e%%=*}"); done
    printf '%s' "${keys[*]-}"
}

# await_maps_of <DOC_BUILDS string> — lets doc_check_path accept a missing figure map of each key with a build command
# in it (DOC_BUILD_KEYS), for the checks that follow in this command.
await_maps_of() { DOC_BUILD_KEYS=$(doc_build_keys "$1"); }

# ── translation pairs (PAIRS= / --pair, docs/handbook/instances.md §설정 키) ──
# PAIRS="<source key>=<translation key>;..." names two LaTeX documents of DOCS a translation pair. The rules are
# serve_documents.parse_pairs' (the server checks again when it starts): checked here first so a bad entry is a clear
# error at `limn doc pair` time instead of a systemd restart loop.

# doc_latex_kind_of <DOCS string> <key> — prints tex when the document keyed so is a LaTeX document built from source (not
# a figure map, and a path - after any '::' - whose suffix is .tex, as serve_documents.parse_doc_arg reads the kind),
# other for any other document; fails when no document has that key.
doc_latex_kind_of() {
    local specs=() spec kind
    kind=$(doc_kind_of "$1" "$2") || return 1
    IFS=';' read -ra specs <<< "$1"
    for spec in ${specs[@]+"${specs[@]}"}; do
        doc_split "$spec"
        [[ "$DOC_KEY" == "$2" ]] || continue
        if [[ "$kind" != figure && "$(name_suffix "${DOC_PATH##*::}")" == .tex ]]; then printf tex; else printf other; fi
        return 0
    done
    return 1
}

# validate_pairs <DOCS string> <PAIRS string> — checks every entry (<source key>=<translation key>): the form, keys the
# documents have, two different documents, both LaTeX documents built from source, and a document in one pair only.
# Dies on the first problem.
validate_pairs() {
    local docs=$1 entries=() e src tr key seen=" " kind
    IFS=';' read -ra entries <<< "$2"
    [[ -z "$2" || -n "$docs" ]] || die "PAIRS needs DOCS (a pair names two documents of DOCS)"
    for e in ${entries[@]+"${entries[@]}"}; do
        [[ "$e" == *=* && "${e#*=}" != *=* ]] || die "PAIRS entries are <source key>=<translation key>: $e"
        src=${e%%=*}
        tr=${e#*=}
        [[ -n "$src" && -n "$tr" ]] || die "PAIRS entries are <source key>=<translation key>: $e"
        for key in "$src" "$tr"; do
            valid_doc_key "$key" || die "pair $e: a key must match [a-z0-9-]{1,24}"
        done
        for key in "$src" "$tr"; do
            doc_latex_kind_of "$docs" "$key" > /dev/null || die "pair $e: no document has the key $key ($(doc_keys "$docs"))"
        done
        [[ "$src" != "$tr" ]] || die "pair $e: the source and the translation must be different documents"
        for key in "$src" "$tr"; do
            kind=$(doc_latex_kind_of "$docs" "$key")
            [[ "$kind" == tex ]] || die "pair $e: $key is not a LaTeX document built from source (.tex)"
        done
        for key in "$src" "$tr"; do
            case "$seen" in
                *" $key "*) die "pair $e: $key is already in a pair (a document belongs to one pair)" ;;
            esac
        done
        seen="$seen$src $tr "
    done
}

# pairs_with <PAIRS string> <key> — the entries of the PAIRS string that have key on either side, ';'-joined. Printed.
pairs_with() {
    local entries=() kept=() e
    IFS=';' read -ra entries <<< "$1"
    for e in ${entries[@]+"${entries[@]}"}; do
        if [[ "${e%%=*}" == "$2" || "${e#*=}" == "$2" ]]; then kept+=("$e"); fi
    done
    join_semi "${kept[@]+"${kept[@]}"}"
}

# pairs_without <PAIRS string> <key> — the PAIRS string without the entry key is on either side of. Printed.
pairs_without() {
    local entries=() kept=() e
    IFS=';' read -ra entries <<< "$1"
    for e in ${entries[@]+"${entries[@]}"}; do
        [[ "${e%%=*}" == "$2" || "${e#*=}" == "$2" ]] || kept+=("$e")
    done
    join_semi "${kept[@]+"${kept[@]}"}"
}

# load_to_change <name> — load, for a command that goes on to rewrite the config: from here to write_conf_docs no other command
# writes one, so the second of two at once starts from what the first one wrote. Dies when there is no config.
load_to_change() {
    with_lock
    load "$1" || die "no config found: $1"
}

# write_conf_docs <name> <DOCS string> — leaves the loaded C_* (filled in by load) as-is and rewrites
# the config file (C_FILE — usually the symlink in home, followed to the source) with DOCS in MAIN's place. DOC_BUILDS
# and PAIRS are written from C_DOC_BUILDS and C_PAIRS, which a caller that changes them sets first.
write_conf_docs() {
    rewrite_conf "$1" doc "" "$2"
    unlock # the restart that may follow waits for the server
}

# rewrite_conf <name> <command> <MAIN> <DOCS> — rewrites the config file (C_FILE, followed to the source) from the
# loaded C_* with the given MAIN and DOCS (MAIN is written only without DOCS); the header names the command. DOC_BUILDS
# and PAIRS are written from C_DOC_BUILDS and C_PAIRS, which a caller that changes them sets first.
rewrite_conf() {
    # shellcheck disable=SC2153 # C_FILE is filled in by load
    local n=$1 by=$2 main=$3 docs_str=$4 f=$C_FILE text
    text=$(
        # The backticks are literal text in the config header, not a command substitution.
        # shellcheck disable=SC2016
        printf '# limn@%s — updated by `limn %s` on %s. Format and keys: https://github.com/dartworklabs/limn/blob/main/docs/handbook/instances.md\n' "$n" "$by" "$(date +%F)"
        printf '# Not sourced by the shell — do not put shell syntax in values.\n'
        emit LABEL "$C_LABEL"
        emit ACCENT "$C_ACCENT"
        emit UI_LANG "$C_UI_LANG"
        emit MANUSCRIPT "$C_MANUSCRIPT"
        if [[ -n "$docs_str" ]]; then emit DOCS "$docs_str"; else emit MAIN "$main"; fi
        emit DOC_BUILDS "$C_DOC_BUILDS"
        emit PAIRS "$C_PAIRS"
        emit PORT "$C_PORT"
        emit TS_PORT "$C_TS_PORT"
        emit STATE_DIR "$C_STATE_DIR"
        emit GIT_PULL "$C_GIT_PULL"
        emit EXTRA_ARGS "$C_EXTRA_ARGS"
        emit_access
    ) || die "could not write the config: $f"
    save_conf "$f" "$text" || die "could not write the config: $f"
}

# Restart hint or --restart handling — shared by doc add/remove.
doc_restart_or_hint() {
    local n=$1 restart=$2
    if [[ "$restart" == 1 ]]; then
        sysu restart "$(unit_of "$n")" || die "restart failed: journalctl --user -u $(unit_of "$n")"
        load "$n" || die "could not re-read the config: $n"
        local rc=0
        wait_ready "$n" "$C_PORT" || rc=$?
        case $rc in
            0) say "restarted → 127.0.0.1:$C_PORT 200" ;;
            2) die "the unit failed: journalctl --user -u $(unit_of "$n") -n 50" ;;
            3) warn "restarted → 127.0.0.1:$C_PORT answers 401: $(refused_hint "$n" "$READY_HOW")" ;;
            *) warn "not responding after restart — limn status $n" ;;
        esac
    else
        say "a restart is required: limn stop $n && limn start $n (or --restart)"
    fi
}

cmd_doc_list() {
    local n=${1:-}
    need_name "$n"
    (($# == 1)) || misuse "unknown argument: $2"
    load "$n" || die "no config found: $n"
    if [[ -z "$C_DOCS" ]]; then
        say "single document (MAIN=${C_MAIN:-auto-detected})"
        return 0
    fi
    local specs=() spec build
    IFS=';' read -ra specs <<< "$C_DOCS"
    printf '%-10s %-24s %s\n' KEY NAME PATH
    for spec in "${specs[@]}"; do
        doc_split "$spec"
        build=$(doc_build_of "$C_DOC_BUILDS" "$DOC_KEY") || build=""
        printf '%-10s %-24s %s%s\n' "$DOC_KEY" "$DOC_NAME" "$DOC_PATH" "${build:+  (build: $build)}"
    done
    local pairs=() p
    IFS=';' read -ra pairs <<< "$C_PAIRS"
    for p in ${pairs[@]+"${pairs[@]}"}; do printf '%-10s %s\n' pair "$p"; done
}

cmd_doc_suggest() { # read-only — prints only the DOCS string that would be auto-detected, without writing any config
    local manuscript="" stage=auto
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --manuscript) need_value "$@"; manuscript=$2; shift 2 ;;
            --stage) need_value "$@"; stage=$2; shift 2 ;;
            *) misuse "unknown argument: $1" ;;
        esac
    done
    [[ -n "$manuscript" ]] || misuse "--manuscript <manuscript dir> is required"
    [[ -d "$manuscript" ]] || die "manuscript dir does not exist: $manuscript"
    manuscript=$(cd "$manuscript" && pwd -P)
    detect_docs_layout "$manuscript" "$stage" \
        || die "standard layout (manuscript/<round>/<main>.tex) not found — provide --doc by hand"
    validate_doc_specs "$manuscript" "${DETECTED_DOCS[@]}"
    join_semi "${DETECTED_DOCS[@]}"
    printf '\n'
}

cmd_doc_add() {
    local n=${1:-}
    need_name "$n"
    shift
    local newdocs=() newbuilds=() restart=0 ignore=0 last="" built=" "
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --doc)
                need_value "$@"
                newdocs+=("$2")
                doc_parse_kv "$2"
                last=$DOC_KEY
                shift 2
                ;;
            --build)
                need_value "$@"
                [[ -n "$last" ]] || die "--build <path> follows the --doc of the figure document it belongs to"
                [[ "$built" != *" $last "* ]] || die "--doc $last: one --build per document"
                newbuilds+=("$last=$2")
                built="$built$last "
                shift 2
                ;;
            --restart) restart=1; shift ;;
            --ignore-claims) ignore=1; shift ;;
            *) misuse "unknown argument: $1" ;;
        esac
    done
    ((${#newdocs[@]} > 0)) || misuse "at least one --doc <key>=<display name>:<path> is required"
    load_to_change "$n"
    [[ -n "$C_MANUSCRIPT" && -d "$C_MANUSCRIPT" ]] || die "MANUSCRIPT dir does not exist: '$C_MANUSCRIPT'"
    local specs=()
    if [[ -n "$C_DOCS" ]]; then
        IFS=';' read -ra specs <<< "$C_DOCS"
    elif [[ -n "$C_MAIN" ]]; then
        # Single document (MAIN) -> multi-document switch: moves the body into the first entry
        # main=body:<MAIN>. A LaTeX document keyed main uses the state dir root as-is (the old
        # location) on the server side, so build history and page images carry over, and old pins
        # without a doc field are also read as this document (docs/handbook/operations.md §여러 문서).
        specs=("main=본문:$C_MAIN")
    else
        die "config has neither MAIN nor DOCS -- check it by hand: $C_FILE"
    fi
    specs+=("${newdocs[@]}")
    # A document added with --build may have no figure map yet: its build command writes it (ADR-0059 D8).
    local builds_str=$C_DOC_BUILDS e
    for e in "${newbuilds[@]+"${newbuilds[@]}"}"; do builds_str=$(join_semi ${builds_str:+"$builds_str"} "$e"); done
    await_maps_of "$builds_str"
    validate_doc_specs "$C_MANUSCRIPT" "${specs[@]}"
    local docs_str
    docs_str=$(join_semi "${specs[@]}")
    safe_value "$docs_str" || die "DOCS contains characters not allowed in a config file (quote/backslash/\$/backtick/line break, or bytes that are not UTF-8)"
    for e in "${newbuilds[@]+"${newbuilds[@]}"}"; do
        doc_build_check "$(cd "$C_MANUSCRIPT" && pwd -P)" "$docs_str" "$C_STATE_DIR" "${e%%=*}" "${e#*=}"
        safe_value "${e#*=}" || die "the path contains characters not allowed in a config file (quote/backslash/\$/backtick/line break, or bytes that are not UTF-8)"
    done
    C_DOC_BUILDS=$builds_str
    # Every document the instance would serve after this, as its next start sees them (§Document claims).
    config_server_args "$docs_str"
    claims_args "$n" "$C_TS_PORT" "$C_AUTH" claimed "${SERVER_ARGS[@]+"${SERVER_ARGS[@]}"}"
    claims_check "$n" "add documents to '$n'" "$ignore" "$C_EXTRA_ARGS"
    if [[ "$ignore" == 1 ]] && ! ignores_claims "$C_EXTRA_ARGS"; then
        C_EXTRA_ARGS="${C_EXTRA_ARGS:+$C_EXTRA_ARGS }--ignore-claims"
        say "EXTRA_ARGS now holds --ignore-claims — the server ignores document claims until it is removed"
    fi
    write_conf_docs "$n" "$docs_str"
    say "DOCS updated: $C_FILE"
    say "  added: $(join_semi "${newdocs[@]}")"
    for e in "${newbuilds[@]+"${newbuilds[@]}"}"; do say "  build command of ${e%%=*}: ${e#*=}"; done
    doc_restart_or_hint "$n" "$restart"
}

cmd_doc_remove() {
    local n=${1:-}
    need_name "$n"
    local key=${2:-}
    [[ -n "$key" ]] || misuse "a key to remove is required: limn doc remove <name> <key>"
    shift 2
    local restart=0
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --restart) restart=1; shift ;;
            *) misuse "unknown argument: $1" ;;
        esac
    done
    load_to_change "$n"
    [[ -n "$C_DOCS" ]] || die "'$n' has no multi-document config (DOCS) — a single-document instance has no document to remove"
    local specs=() spec kept=() found=0
    IFS=';' read -ra specs <<< "$C_DOCS"
    for spec in "${specs[@]}"; do
        doc_split "$spec"
        if [[ "$DOC_KEY" == "$key" ]]; then found=1; else kept+=("$spec"); fi
    done
    ((found == 1)) || die "key not found: $key ($(doc_keys "$C_DOCS"))"
    ((${#kept[@]} > 0)) || die "cannot remove the last document — to remove the whole instance, use limn remove $n"
    C_DOC_BUILDS=$(doc_builds_without "$C_DOC_BUILDS" "$key")
    # What is wrong with the documents that stay does not keep this one in: with two files gone, neither could be removed.
    local why=""
    await_maps_of "$C_DOC_BUILDS"
    why=$(validate_doc_specs "$C_MANUSCRIPT" "${kept[@]}" 2>&1) || why=${why#limn: }
    local docs_str dropped
    docs_str=$(join_semi "${kept[@]}")
    dropped=$(pairs_with "$C_PAIRS" "$key")
    C_PAIRS=$(pairs_without "$C_PAIRS" "$key")
    write_conf_docs "$n" "$docs_str"
    say "removed from DOCS: $key"
    [[ -z "$dropped" ]] || say "pair $dropped removed too (a pair names two documents of DOCS)"
    if [[ -n "$why" ]]; then
        [[ "$restart" == 0 ]] || die "not restarted, because the server could not start again: $why"
        warn "the server cannot start again until this is fixed: $why"
        return 0 # and no advice to restart it: that would only stop the one that runs
    fi
    doc_restart_or_hint "$n" "$restart"
}

# limn doc build <name> <key> <path>|--clear [--restart] [--ignore-claims] — sets (or, with --clear, removes) the build
# command of figure document <key> in DOC_BUILDS, after doc_build_check; the server runs it once it restarts. Setting
# one goes through the claims check as limn doc add does (§Document claims): with a command, a figure document whose
# map does not exist yet is served too. Removing one serves nothing new (--clear refuses a document without its map).
cmd_doc_build() {
    local n=${1:-}
    need_name "$n"
    local key=${2:-} path=${3:-}
    [[ -n "$key" && -n "$path" ]] || misuse "usage: limn doc build <name> <key> <path> [--restart] [--ignore-claims] | limn doc build <name> <key> --clear [--restart]"
    shift 3
    local restart=0 ignore=0
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --restart) restart=1; shift ;;
            --ignore-claims) ignore=1; shift ;;
            *) misuse "unknown argument: $1" ;;
        esac
    done
    [[ "$path" != --clear || "$ignore" == 0 ]] || die "--ignore-claims goes with setting a build command: --clear serves no new document"
    load_to_change "$n"
    [[ -n "$C_DOCS" ]] || die "'$n' has no multi-document config (DOCS) — a build command belongs to a figure document added with limn doc add"
    local rest
    rest=$(doc_builds_without "$C_DOC_BUILDS" "$key")
    if [[ "$path" == --clear ]]; then
        doc_build_of "$C_DOC_BUILDS" "$key" > /dev/null || die "no build command is set for $key"
        # Without its command a figure document needs its map again: refuse when it has none yet.
        local specs=()
        IFS=';' read -ra specs <<< "$C_DOCS"
        await_maps_of "$rest"
        validate_doc_specs "$C_MANUSCRIPT" "${specs[@]}"
        C_DOC_BUILDS=$rest
        write_conf_docs "$n" "$C_DOCS"
        say "build command removed: $key"
    else
        [[ -n "$C_MANUSCRIPT" && -d "$C_MANUSCRIPT" ]] || die "MANUSCRIPT dir does not exist: '$C_MANUSCRIPT'"
        doc_build_check "$(cd "$C_MANUSCRIPT" && pwd -P)" "$C_DOCS" "$C_STATE_DIR" "$key" "$path"
        safe_value "$path" || die "the path contains characters not allowed in a config file (quote/backslash/\$/backtick/line break, or bytes that are not UTF-8)"
        C_DOC_BUILDS=$(join_semi ${rest:+"$rest"} "$key=$path")
        # Every document the instance would serve with this command, as its next start sees them (§Document claims).
        config_server_args
        claims_args "$n" "$C_TS_PORT" "$C_AUTH" claimed "${SERVER_ARGS[@]+"${SERVER_ARGS[@]}"}"
        claims_check "$n" "set a build command in '$n'" "$ignore" "$C_EXTRA_ARGS"
        if [[ "$ignore" == 1 ]] && ! ignores_claims "$C_EXTRA_ARGS"; then
            C_EXTRA_ARGS="${C_EXTRA_ARGS:+$C_EXTRA_ARGS }--ignore-claims"
            say "EXTRA_ARGS now holds --ignore-claims — the server ignores document claims until it is removed"
        fi
        write_conf_docs "$n" "$C_DOCS"
        say "build command of $key: $path"
    fi
    doc_restart_or_hint "$n" "$restart"
}

# limn doc pair <name> <source key> <translation key> [--restart] — declares the two LaTeX documents a translation pair
# (PAIRS), after validate_pairs; a refused pair writes nothing. The server reads it when it restarts.
cmd_doc_pair() {
    local n=${1:-}
    need_name "$n"
    local source=${2:-} translation=${3:-}
    [[ -n "$source" && -n "$translation" ]] || misuse "usage: limn doc pair <name> <source key> <translation key> [--restart]"
    valid_doc_key "$source" || die "pair: the source key must match [a-z0-9-]{1,24}: $source"
    valid_doc_key "$translation" || die "pair: the translation key must match [a-z0-9-]{1,24}: $translation"
    shift 3
    local restart=0
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --restart) restart=1; shift ;;
            *) misuse "unknown argument: $1" ;;
        esac
    done
    load_to_change "$n"
    [[ -n "$C_DOCS" ]] || die "'$n' has no multi-document config (DOCS) — a pair names two documents of DOCS"
    local pairs_str
    pairs_str=$(join_semi ${C_PAIRS:+"$C_PAIRS"} "$source=$translation")
    validate_pairs "$C_DOCS" "$pairs_str"
    C_PAIRS=$pairs_str
    write_conf_docs "$n" "$C_DOCS"
    say "pair declared: $source=$translation (the original, then its translation)"
    doc_restart_or_hint "$n" "$restart"
}

# limn doc unpair <name> <key> [--restart] — removes the pair the document <key> is a side of (either side).
cmd_doc_unpair() {
    local n=${1:-}
    need_name "$n"
    local key=${2:-}
    [[ -n "$key" ]] || misuse "usage: limn doc unpair <name> <key> [--restart]"
    shift 2
    local restart=0
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --restart) restart=1; shift ;;
            *) misuse "unknown argument: $1" ;;
        esac
    done
    load_to_change "$n"
    local dropped
    dropped=$(pairs_with "$C_PAIRS" "$key")
    [[ -n "$dropped" ]] || die "the document $key is in no pair (PAIRS: ${C_PAIRS:-none})"
    C_PAIRS=$(pairs_without "$C_PAIRS" "$key")
    write_conf_docs "$n" "$C_DOCS"
    say "pair removed: $dropped"
    doc_restart_or_hint "$n" "$restart"
}

cmd_doc() {
    local sub=${1:-}
    [[ $# -gt 0 ]] && shift
    case "$sub" in
        list) cmd_doc_list "$@" ;;
        add) cmd_doc_add "$@" ;;
        remove | rm) cmd_doc_remove "$@" ;;
        build) cmd_doc_build "$@" ;;
        pair) cmd_doc_pair "$@" ;;
        unpair) cmd_doc_unpair "$@" ;;
        suggest) cmd_doc_suggest "$@" ;;
        "") misuse "doc needs a command (list, add, remove, build, pair, unpair or suggest)" ;;
        *) misuse "unknown doc command: $sub (list, add, remove, build, pair, unpair or suggest)" ;;
    esac
}
