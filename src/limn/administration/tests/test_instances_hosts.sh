#!/usr/bin/env bash
# Tests of the Limn instance manager (`limn add|start|…`, src/limn/administration/instances.sh): what an instance shares with others -
# claims on documents, the Python of the machine, tailnet ports and accounts.
# It runs alone, or beside the other parts from test_instances.sh. No real unit, tailnet port or package is touched.
#
# `chk` evals its check expression from a string, so shellcheck sees result variables as unused.
# shellcheck disable=SC2034
# shellcheck source=src/limn/administration/tests/instances_support.sh
source "$(dirname "${BASH_SOURCE[0]}")/instances_support.sh"

v01_config

echo "── 15b. document claims (ADR-0058): add, doc add, doc build, start and run follow .limn/claims.json ──"
# Limn prints claims files by their real path; macOS's temp folder is behind a symlink (/var -> /private/var).
TR=$(cd "$T" && pwd -P)
# A repository (a folder holding .git with a HEAD, as limn looks for it) whose manuscript folder paper holds two documents.
cr="$TR/claims/repo"
mkdir -p "$cr/.git" "$cr/paper" "$cr/.limn"
echo 'ref: refs/heads/main' > "$cr/.git/HEAD"
printf '\\documentclass{article}\n\\begin{document}x\\end{document}\n' > "$cr/paper/main.tex"
printf '\\section{Response}\n' > "$cr/paper/review.tex" # not a main: add detects main.tex alone
# claim <url> <document...> — the repository's claims file: url serves the documents.
claim() {
    local url=$1 docs="" d
    shift
    for d; do docs="$docs${docs:+, }\"$d\""; done
    printf '{"format": "limn-claims/1", "instances": [{"url": "%s", "label": "Paper", "documents": [%s]}]}\n' \
        "$url" "$docs" > "$cr/.limn/claims.json"
}
claim "https://host.example.ts.net:18011/" paper/main.tex
"$PV" add cl-a --manuscript "$cr/paper" --port 19121 --ts-port 19021 --no-start > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "add refuses a document another instance claims, naming its URL, label and what to do" \
    "[[ $rc -ne 0 ]] && grep -qF \"limn: refusing to add 'cl-a'\" '$T/cl.err' && grep -qF 'paper/main.tex (main): claimed by https://host.example.ts.net:18011/ (Paper)' '$T/cl.err' && grep -q 'limn doc add' '$T/cl.err' && grep -q 'ask its owner' '$T/cl.err' && grep -q 'pull request' '$T/cl.err'"
chk "...and leaves no config behind" "[[ ! -e '$T/src/cl-a.env' && ! -e '$T/config/cl-a.env' ]]"
"$PV" add cl-a --manuscript "$cr/paper" --port 19121 --ts-port 19021 --no-start --ignore-claims > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "add --ignore-claims warns loudly and goes on" "[[ $rc -eq 0 ]] && grep -q 'WARNING: --ignore-claims' '$T/cl.err'"
chk "...and keeps the override in EXTRA_ARGS for the server's restarts" "grep -qx 'EXTRA_ARGS=\"--no-build --ignore-claims\"' '$T/src/cl-a.env'"
out=$("$PV" status cl-a 2>&1)
chk "status names the claims file, the override and who serves each document" \
    "grep -qF 'claims       $cr/.limn/claims.json (ignored: --ignore-claims)' <<< \"\$out\" && grep -qE 'main +claimed by https://host.example.ts.net:18011/ \\(Paper\\)' <<< \"\$out\""

claim "https://host.example.ts.net:18011/" paper/review.tex
"$PV" add cl-b --manuscript "$cr/paper" --port 19122 --ts-port 19022 --no-start > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "an unclaimed document is added as before, without a warning" "[[ $rc -eq 0 ]] && ! grep -q 'claim' '$T/cl.err'"
chk "add says to commit the claim" "grep -qF \"claim   commit this instance's entry to $cr/.limn/claims.json\" '$T/cl.out'"
chk "the snippet tells agents to read .limn/claims.json first" "grep -qF 'read \`.limn/claims.json\`' '$T/cl.out'"
chk "the snippet prints the entry to add, with this instance's tailnet URL" \
    "grep -qF 'Add this entry to \"instances\" in $cr/.limn/claims.json' '$T/cl.out' && grep -qF '\"url\": \"https://box.tail0000.ts.net:19022/\"' '$T/cl.out' && grep -qF '\"paper/main.tex\"' '$T/cl.out'"
cp "$T/src/cl-b.env" "$T/cl-b.before"
"$PV" doc add cl-b --doc 'rr=Response:review.tex' > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "doc add refuses a document another instance claims" "[[ $rc -ne 0 ]] && grep -qF \"refusing to add documents to 'cl-b'\" '$T/cl.err' && grep -qF 'paper/review.tex (rr)' '$T/cl.err'"
chk "...and leaves the config as it was" "cmp -s '$T/src/cl-b.env' '$T/cl-b.before'"
"$PV" doc add cl-b --doc 'rr=Response:review.tex' --ignore-claims > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "doc add --ignore-claims warns, adds the document and keeps the override" \
    "[[ $rc -eq 0 ]] && grep -q 'WARNING: --ignore-claims' '$T/cl.err' && grep -q '^DOCS=' '$T/src/cl-b.env' && grep -qx 'EXTRA_ARGS=\"--no-build --ignore-claims\"' '$T/src/cl-b.env'"

"$PV" add cl-c --manuscript "$cr/paper" --port 19123 --ts-port 19023 --no-start > /dev/null 2>&1
claim "https://host.example.ts.net:18011/" paper/main.tex
: > "$STUB_LOG"
"$PV" start cl-c --no-serve > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "start refuses before the unit is enabled once the document is claimed elsewhere" \
    "[[ $rc -ne 0 ]] && grep -qF \"refusing to start 'cl-c'\" '$T/cl.err' && ! grep -q 'enable limn@cl-c' '$STUB_LOG'"
"$PV" start cl-c --ignore-claims --no-serve > "$T/cl.out" 2> "$T/cl.err"
chk "start --ignore-claims warns, starts and keeps the override (MAIN kept)" \
    "grep -q 'WARNING: --ignore-claims' '$T/cl.err' && grep -q 'enable limn@cl-c' '$STUB_LOG' && grep -qx 'EXTRA_ARGS=\"--no-build --ignore-claims\"' '$T/src/cl-c.env' && grep -qx 'MAIN=main.tex' '$T/src/cl-c.env'"
chk "start takes its flags in any order and refuses an unknown one" "! '$PV' start cl-c --bogus >/dev/null 2>&1"

claim "https://box.tail0000.ts.net:19022/" paper/main.tex
"$PV" add cl-d --manuscript "$cr/paper" --port 19124 --ts-port 19024 --no-start > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "a document claimed by another instance on this machine names it" \
    "[[ $rc -ne 0 ]] && grep -qF \"instance 'cl-b' on this machine\" '$T/cl.err' && grep -qF \"Use instance 'cl-b' instead (limn start cl-b)\" '$T/cl.err'"

claim "https://box.tail0000.ts.net:19025/" paper/main.tex
"$PV" add cl-e --manuscript "$cr/paper" --port 19125 --ts-port 19025 --no-start > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "the claimed instance is added by its tailnet URL" "[[ $rc -eq 0 ]] && ! grep -q 'claim' '$T/cl.err'"
chk "...its snippet says the claim is complete, and add asks for no commit" \
    "grep -q 'already claims every document of this instance for https://box.tail0000.ts.net:19025/' '$T/cl.out' && ! grep -q '^claim   commit' '$T/cl.out'"
out=$("$PV" status cl-e 2>&1)
chk "status shows the document claimed by this instance" "grep -qE 'main +claimed by this instance' <<< \"\$out\""
printf '%s\n' 'import os, sys' \
    'print("instance-url=" + os.environ.get("LIMN_INSTANCE_URL", "(unset)"))' \
    'print("argv=" + " ".join(sys.argv[1:]))' > "$T/fake-claims-server.py"
out=$(LIMN_SERVER="$T/fake-claims-server.py" "$PV" run cl-e 2>&1)
chk "run hands the server its tailnet URL in LIMN_INSTANCE_URL, not as a flag" \
    "grep -qx 'instance-url=https://box.tail0000.ts.net:19025/' <<< \"\$out\" && ! grep -q -- '--instance-url' <<< \"\$out\""
chk "...with no recorded-name note while tailscale answers" "! grep -q '^instance ' <<< \"\$out\""
hr="$T/config/tailnet-host"
chk "the tailnet name tailscale gave is recorded in the config folder with this machine - not in LIMN_SOURCE_DIR, not in the config" \
    "grep -qx 'TS_HOST=box.tail0000.ts.net' '$hr' && grep -qxF \"MACHINE=\$(uname -n)\" '$hr' && [[ ! -e '$T/src/tailnet-host' ]] && ! grep -q TS_HOST '$T/src/cl-e.env'"
# The instance boots before tailscale answers: run falls back to the recorded name.
out=$(STUB_TS_DOWN=1 LIMN_INSTANCE_URL=https://stale.example.ts.net/ LIMN_SERVER="$T/fake-claims-server.py" "$PV" run cl-e 2>&1)
chk "while tailscale does not answer, run hands the server the URL from the recorded name and says so in the startup log" \
    "grep -qx 'instance-url=https://box.tail0000.ts.net:19025/' <<< \"\$out\" && grep -qxF 'instance    https://box.tail0000.ts.net:19025/ - tailscale does not answer, so from the tailnet name recorded in $hr' <<< \"\$out\""
out=$(STUB_TS_DOWN=1 "$PV" status cl-e 2>&1)
chk "...and status still shows the document claimed by this instance" "grep -qE 'main +claimed by this instance' <<< \"\$out\""
printf 'TS_HOST=other.tail0000.ts.net\nMACHINE=not-%s\n' "$(uname -n)" > "$hr"
out=$(STUB_TS_DOWN=1 LIMN_SERVER="$T/fake-claims-server.py" "$PV" run cl-e 2>&1)
chk "a name recorded on another machine (a copied config folder) is not used" "grep -qx 'instance-url=(unset)' <<< \"\$out\""
printf 'TS_HOST=bad_name\nMACHINE=%s\n' "$(uname -n)" > "$hr"
out=$(STUB_TS_DOWN=1 LIMN_SERVER="$T/fake-claims-server.py" "$PV" run cl-e 2>&1)
chk "...nor a recorded value that is not a host name" "grep -qx 'instance-url=(unset)' <<< \"\$out\""
"$PV" url cl-e > /dev/null 2>&1
chk "a command that asks tailscale rewrites the record when it differs" \
    "grep -qx 'TS_HOST=box.tail0000.ts.net' '$hr' && grep -qxF \"MACHINE=\$(uname -n)\" '$hr'"
rm -f "${hr:?}"
out=$(STUB_TS_DOWN=1 LIMN_INSTANCE_URL=https://stale.example.ts.net/ LIMN_SERVER="$T/fake-claims-server.py" "$PV" run cl-e 2>&1)
chk "with neither tailscale nor a recorded name, run unsets LIMN_INSTANCE_URL and prints no note" \
    "grep -qx 'instance-url=(unset)' <<< \"\$out\" && ! grep -q '^instance ' <<< \"\$out\""
to=()
command -v timeout > /dev/null 2>&1 && to=(timeout 60)
STUB_TS_DOWN=1 "${to[@]+"${to[@]}"}" "$PV" run cl-e > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "...so the real server refuses the document claimed by this instance's URL, which it cannot know (status 1: restarted until it can)" \
    "[[ $rc -eq 1 ]] && grep -q 'limn: refusing to start: a document is claimed' '$T/cl.err' && [[ ! -e '$hr' ]]"

# limn run asks tailscale only when a repository of its documents has a claims file, and never waits long.
"$PV" url cl-e > /dev/null 2>&1
: > "$STUB_LOG"
SECONDS=0
out=$(STUB_TS_HANG=1 LIMN_SERVER="$T/fake-claims-server.py" "$PV" run cl-e 2>&1)
took=$SECONDS
chk "a tailscale that never answers holds run up for a few seconds at most, then the recorded name is used" \
    "[[ $took -lt 10 ]] && grep -qx 'instance-url=https://box.tail0000.ts.net:19025/' <<< \"\$out\" && grep -q '^instance ' <<< \"\$out\""
: > "$STUB_LOG"
out=$(STUB_TS_HANG=1 LIMN_INSTANCE_URL=https://stale.example.ts.net/ LIMN_SERVER="$T/fake-claims-server.py" "$PV" run v01 2>&1)
chk "an instance whose documents have no claims file does not ask tailscale at all when it runs" \
    "grep -qx 'instance-url=(unset)' <<< \"\$out\" && ! grep -q '^tailscale ' '$STUB_LOG'"

# A document in a submodule (or a nested clone) is judged by that repository's claims, from the superproject too.
sp="$TR/claims/super"
mkdir -p "$sp/.git" "$sp/sub/.limn"
echo 'ref: refs/heads/main' > "$sp/.git/HEAD"
echo 'gitdir: ../.git/modules/sub' > "$sp/sub/.git"
printf '\\documentclass{article}\n\\begin{document}x\\end{document}\n' > "$sp/sub/main.tex"
printf '{"format": "limn-claims/1", "instances": [{"url": "https://host.example.ts.net:18011/", "documents": ["main.tex"]}]}\n' \
    > "$sp/sub/.limn/claims.json"
"$PV" add cl-g --manuscript "$sp" --doc 'main=Body:sub/main.tex' --port 19127 --ts-port 19027 --no-start > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "add from the superproject refuses a document its submodule claims, naming the submodule's file" \
    "[[ $rc -ne 0 ]] && grep -qF 'main.tex (main): claimed by https://host.example.ts.net:18011/' '$T/cl.err' && grep -qF \"in $sp/sub/.limn/claims.json:\" '$T/cl.err' && [[ ! -e '$T/src/cl-g.env' ]]"
"$PV" add cl-g --manuscript "$sp/sub" --port 19127 --ts-port 19027 --no-start > /dev/null 2> "$T/cl.err"
rc=$?
chk "...as add from the submodule itself does" "[[ $rc -ne 0 ]] && grep -qF \"in $sp/sub/.limn/claims.json:\" '$T/cl.err'"
"$PV" add cl-g --manuscript "$sp" --doc 'main=Body:sub/main.tex' --port 19127 --ts-port 19027 --no-start --ignore-claims > /dev/null 2>&1
: > "$STUB_LOG"
LIMN_SERVER="$T/fake-claims-server.py" "$PV" run cl-g > /dev/null 2>&1
chk "...and run of that instance asks tailscale, since the submodule has a claims file" "grep -q 'tailscale status' '$STUB_LOG'"

# A --doc in EXTRA_ARGS is a document the server serves, so every check sees it as the server does - here the
# submodule's document, whose claims file the superproject's own document does not reach.
printf '\\documentclass{article}\n\\begin{document}x\\end{document}\n' > "$sp/top.tex"
cp "$sp/top.tex" "$sp/extra.tex"
"$PV" add cl-j --manuscript "$sp" --doc 'top=Top:top.tex' --port 19160 --ts-port 19060 --no-start \
    --extra '--no-build --doc sub=Sub:sub/main.tex' > /dev/null 2> "$T/cl.err"
rc=$?
chk "add refuses a document claimed elsewhere that EXTRA_ARGS serves with --doc" \
    "[[ $rc -ne 0 ]] && grep -qF 'main.tex (sub): claimed by https://host.example.ts.net:18011/' '$T/cl.err'"
mv "$sp/sub/.limn/claims.json" "$T/sub-claims.json"
"$PV" add cl-j --manuscript "$sp" --doc 'top=Top:top.tex' --port 19160 --ts-port 19060 --no-start \
    --extra '--no-build --doc sub=Sub:sub/main.tex' > /dev/null 2>&1
mv "$T/sub-claims.json" "$sp/sub/.limn/claims.json"
"$PV" start cl-j --no-serve > /dev/null 2> "$T/cl.err"
chk "...as start does, once the claim is there" "grep -qF 'main.tex (sub): claimed by' '$T/cl.err'"
"$PV" doc add cl-j --doc 'ex=Extra:extra.tex' > /dev/null 2> "$T/cl.err"
chk "...and doc add" "grep -qF 'main.tex (sub): claimed by' '$T/cl.err' && ! grep -q 'ex=' '$T/src/cl-j.env'"
out=$("$PV" status cl-j 2>&1)
chk "...and status shows who serves it" "grep -qE 'sub +claimed by https://host.example.ts.net:18011/' <<< \"\$out\""
: > "$STUB_LOG"
LIMN_SERVER="$T/fake-claims-server.py" "$PV" run cl-j > /dev/null 2>&1
chk "...and run asks tailscale for its URL, since that document's repository has a claims file" \
    "grep -q 'tailscale status' '$STUB_LOG'"

# A public host - PUBLIC_HOSTS, or --public-host in EXTRA_ARGS - names this instance for the instance manager as it
# does for the server, and an instance reached only through it claims by that name.
claim "https://review.example.org/" paper/main.tex
"$PV" add cl-h --manuscript "$cr/paper" --port 19128 --ts-port 19028 --no-start \
    --extra '--no-build --public-host review.example.org' > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "add with --public-host in --extra is the instance a claim on that public URL names" \
    "[[ $rc -eq 0 ]] && ! grep -q 'refusing' '$T/cl.err' && [[ -e '$T/src/cl-h.env' ]]"
: > "$STUB_LOG"
"$PV" start cl-h --no-serve > "$T/cl.out" 2> "$T/cl.err"
chk "...start of that config is not refused" "! grep -q 'refusing' '$T/cl.err' && grep -q 'enable limn@cl-h' '$STUB_LOG'"
out=$("$PV" status cl-h 2>&1)
chk "...and status shows the document claimed by this instance" "grep -qE 'main +claimed by this instance' <<< \"\$out\""
claim "https://host.example.ts.net:18011/" paper/review.tex
"$PV" add cl-i --manuscript "$cr/paper" --port 19129 --ts-port 19029 --no-start > /dev/null 2>&1
echo 'PUBLIC_HOSTS=review.example.org' >> "$T/src/cl-i.env"
rm -f "${hr:?}"
out=$(STUB_TS_DOWN=1 "$PV" snippet cl-i 2>&1)
chk "snippet of an instance with no tailnet URL names its public host in the entry" \
    "grep -qF 'Add this entry to \"instances\"' <<< \"\$out\" && grep -qF '\"url\": \"https://review.example.org/\"' <<< \"\$out\" && ! grep -q 'no URL to claim with' <<< \"\$out\""
claim "https://review.example.org/" paper/main.tex
out=$(STUB_TS_DOWN=1 "$PV" status cl-i 2>&1)
chk "...and, claimed by it, status shows the document claimed by this instance (PUBLIC_HOSTS)" \
    "grep -qE 'main +claimed by this instance' <<< \"\$out\""
"$PV" start cl-i --no-serve > /dev/null 2> "$T/cl.err"
chk "...and start is not refused" "! grep -q 'refusing' '$T/cl.err'"

# An instance behind its own proxy (AUTH=trusted-proxy) is reached at its public host, never at a tailnet URL, even
# while tailscale answers: snippet's entry names the public host, and run hands the server no tailnet URL.
claim "https://host.example.ts.net:18011/" paper/review.tex
"$PV" add cl-k --manuscript "$cr/paper" --auth trusted-proxy --no-serve --port 19161 --ts-port 19061 --no-start > /dev/null 2>&1
echo 'PUBLIC_HOSTS=review.example.org' >> "$T/src/cl-k.env"
out=$("$PV" snippet cl-k 2>&1)
chk "snippet of a trusted-proxy instance names its public host in the entry while tailscale is up" \
    "grep -qF '\"url\": \"https://review.example.org/\"' <<< \"\$out\" && ! grep -qF '\"url\": \"https://box.tail0000.ts.net:19061/\"' <<< \"\$out\""
chk "...and its AGENTS.md block gives agents that same address, never the tailnet one" \
    "grep -qF 'Viewer: https://review.example.org/ ' <<< \"\$out\" && grep -qF 'https://review.example.org/pins.md' <<< \"\$out\" && ! grep -q 'ts.net:19061' <<< \"\$out\""
chk "...and url prints it, alone and in the list" \
    "[[ \$('$PV' url cl-k 2>&1) == 'https://review.example.org/' ]] && '$PV' url 2>/dev/null | has -E '^cl-k +https://review.example.org/$'"
claim "https://review.example.org/" paper/main.tex
out=$(LIMN_INSTANCE_URL=https://stale.example.ts.net/ LIMN_SERVER="$T/fake-claims-server.py" "$PV" run cl-k 2>&1)
chk "...run hands its server no tailnet URL" "grep -qx 'instance-url=(unset)' <<< \"\$out\""
out=$("$PV" status cl-k 2>&1)
chk "...and, claimed by its public URL, status shows the document claimed by this instance" \
    "grep -qE 'main +claimed by this instance' <<< \"\$out\""

# A command asks tailscale for this instance's URL only when a repository of its documents has a claims file.
pr="$TR/claims/plain"
mkdir -p "$pr/.git"
echo 'ref: refs/heads/main' > "$pr/.git/HEAD"
cp "$sp/top.tex" "$pr/main.tex"
printf '\\section{Notes}\n' > "$pr/notes.tex"
"$PV" add cl-l --manuscript "$pr" --port 19162 --ts-port 19062 --no-start > /dev/null 2>&1
: > "$STUB_LOG"
STUB_TS_HANG=1 "$PV" doc add cl-l --doc 'nn=Notes:notes.tex' > /dev/null 2> "$T/cl.err"
rc=$?
chk "doc add with no claims file asks a tailscale that never answers nothing, so it does not wait for it" \
    "[[ $rc -eq 0 ]] && ! grep -q '^tailscale ' '$STUB_LOG' && grep -q '^DOCS=.*nn=Notes:notes.tex' '$T/src/cl-l.env'"

# A tailnet-claimed instance with a public alias, booting before tailscale ever answered on this machine (no recorded
# name): the alias is not its whole address, so the claim may name its own tailnet URL - the refusal is retried
# (status 1, restarted by the unit), never final (78), and once tailscale answers the instance is the claimed one.
claim "https://box.tail0000.ts.net:19063/" paper/main.tex
"$PV" add cl-m --manuscript "$cr/paper" --port 19163 --ts-port 19063 --no-start > /dev/null 2>&1
echo 'PUBLIC_HOSTS=review.example.org' >> "$T/src/cl-m.env"
rm -f "${hr:?}"
STUB_TS_DOWN=1 "${to[@]+"${to[@]}"}" "$PV" run cl-m > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "a tailnet-published instance whose tailnet URL is not known yet is refused with status 1, not 78, even with a public alias" \
    "[[ $rc -eq 1 ]] && grep -q 'limn: refusing to start: a document is claimed' '$T/cl.err'"
out=$(LIMN_SERVER="$T/fake-claims-server.py" "$PV" run cl-m 2>&1)
chk "...and once tailscale answers, run hands it the claimed URL" "grep -qx 'instance-url=https://box.tail0000.ts.net:19063/' <<< \"\$out\""
out=$("$PV" status cl-m 2>&1)
chk "...so it serves the document it claims" "grep -qE 'main +claimed by this instance' <<< \"\$out\""

claim "https://host.example.ts.net:18011/" paper/main.tex
"${to[@]+"${to[@]}"}" "$PV" run cl-e > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "the real server started by run refuses a document claimed elsewhere (exit 78, the message, no traceback)" \
    "[[ $rc -eq 78 ]] && grep -q 'limn: refusing to start: a document is claimed by another Limn instance' '$T/cl.err' && ! grep -q Traceback '$T/cl.err'"

# A figure document with a build command is served before its map exists (ADR-0059 D8), so the checks judge it by
# its map's path: doc add --build and doc build go through them as doc add does, and status shows who serves it.
mkdir -p "$cr/paper/figs"
printf '#!/bin/sh\n' > "$cr/paper/figs/build.sh"
chmod +x "$cr/paper/figs/build.sh"
claim "https://host.example.ts.net:18011/" paper/review.tex
"$PV" add cl-n --manuscript "$cr/paper" --port 19164 --ts-port 19064 --no-start > /dev/null 2>&1
claim "https://host.example.ts.net:18011/" paper/figs/out/figures.limnmap.json
cp "$T/src/cl-n.env" "$T/cl-n.before"
"$PV" doc add cl-n --doc 'fig=Figures:figs::out/figures.limnmap.json' --build figs/build.sh > /dev/null 2> "$T/cl.err"
rc=$?
chk "doc add --build refuses a figure document claimed elsewhere before its map exists, judged by the map's path" \
    "[[ $rc -ne 0 ]] && grep -qF 'paper/figs/out/figures.limnmap.json (fig): claimed by https://host.example.ts.net:18011/' '$T/cl.err' && cmp -s '$T/src/cl-n.env' '$T/cl-n.before'"
claim "https://host.example.ts.net:18011/" paper/review.tex
"$PV" doc add cl-n --doc 'fig=Figures:figs::out/figures.limnmap.json' --build figs/build.sh > /dev/null 2>&1
claim "https://host.example.ts.net:18011/" paper/figs/out/figures.limnmap.json
out=$("$PV" status cl-n 2>&1)
chk "...and once added, status shows who serves the figure document whose map does not exist yet" \
    "grep -qE 'fig +claimed by https://host.example.ts.net:18011/' <<< \"\$out\""
cp "$T/src/cl-n.env" "$T/cl-n.before"
"$PV" doc build cl-n fig figs/build.sh > /dev/null 2> "$T/cl.err"
rc=$?
chk "doc build refuses while a document it serves is claimed elsewhere, leaving the config as it was" \
    "[[ $rc -ne 0 ]] && grep -qF \"refusing to set a build command in 'cl-n'\" '$T/cl.err' && cmp -s '$T/src/cl-n.env' '$T/cl-n.before'"
"$PV" doc build cl-n fig figs/build.sh --ignore-claims > /dev/null 2> "$T/cl.err"
rc=$?
chk "doc build --ignore-claims warns, sets the command and keeps the override" \
    "[[ $rc -eq 0 ]] && grep -q 'WARNING: --ignore-claims' '$T/cl.err' && grep -qx 'DOC_BUILDS=fig=figs/build.sh' '$T/src/cl-n.env' && grep -qx 'EXTRA_ARGS=\"--no-build --ignore-claims\"' '$T/src/cl-n.env'"
chk "doc build --clear takes no --ignore-claims" "! '$PV' doc build cl-n fig --clear --ignore-claims >/dev/null 2>&1"

printf '{"format": "limn-claims/1", "instances": [' > "$cr/.limn/claims.json"
"$PV" add cl-f --manuscript "$cr/paper" --port 19126 --ts-port 19026 --no-start > "$T/cl.out" 2> "$T/cl.err"
rc=$?
chk "add refuses while the claims file cannot be used, saying why and how to go on" \
    "[[ $rc -ne 0 ]] && grep -qF \"$cr/.limn/claims.json cannot be used\" '$T/cl.err' && grep -q -- '--ignore-claims' '$T/cl.err' && [[ ! -e '$T/src/cl-f.env' ]]"
"$PV" add cl-f --manuscript "$cr/paper" --port 19126 --ts-port 19026 --no-start --ignore-claims > "$T/cl.out" 2> "$T/cl.err"
chk "...and goes on with a warning under --ignore-claims" "[[ \$? -eq 0 ]] && grep -q 'WARNING' '$T/cl.err' && [[ -e '$T/src/cl-f.env' ]]"
out=$("$PV" status cl-f 2>&1)
chk "status says the claims file cannot be used" "grep -qF 'claims       $cr/.limn/claims.json cannot be used' <<< \"\$out\""
out=$("$PV" status v01 2>&1)
chk "an instance outside any repository (or one without a claims file) shows no claims and works as before" \
    "grep -qF 'claims       none (' <<< \"\$out\""
for c in cl-a cl-b cl-c cl-e cl-f cl-g cl-h cl-i cl-j cl-k cl-l cl-m cl-n; do "$PV" remove "$c" > /dev/null 2>&1; done
chk "the claims tests' instances are gone again" "[[ -z \$(ls '$T'/src/cl-*.env 2>/dev/null) ]]"

echo "── 16. portability: Python >= 3.10, timeout without GNU coreutils ──"
mkdir -p "$T/py39" "$T/py310" "$T/pynew" "$T/pyother"
# Fake interpreters that answer the version query: server.py uses `match`, so a 3.9 would die on it with a bare
# SyntaxError; the instance manager must refuse it first, naming it, its version and the fix.
printf '#!/bin/sh\n# a Python 3.9: too old for limn\necho 3.9.6\n' > "$T/py39/python3"
printf '#!/bin/sh\n# exactly the floor: 3.10 must pass (not compared as the string "3.10" < "3.9")\necho 3.10.0\n' > "$T/py310/python3"
chmod +x "$T/py39/python3" "$T/py310/python3"
ln -s "$(command -v dirname)" "$T/py39/dirname"
ln -s "$(command -v sed)" "$T/py39/sed" # for `help`
ln -s "$PY" "$T/pynew/python3.12"
ln -s "$PY" "$T/pyother/python3"
IM="$ROOT/src/limn/administration/instances.sh"
fix='run it through the installed limn command, or set LIMN_PYTHON to a Python >= 3.10'
out=$(env -u LIMN_PYTHON LIMN_PRINT_ARGV=1 PATH="$T/py39:$T/pynew:$PATH" bash "$IM" run v01 2>&1)
chosen=$(sed -n 1p <<< "$out")
chk "run directly: skips a python3 older than 3.10 for a newer python3.1x on PATH" "[[ '$chosen' != '$T/py39/python3' && -x '$chosen' ]] && py_ok '$chosen'"
out=$(env -u LIMN_PYTHON LIMN_PRINT_ARGV=1 PATH="$T/py39" "$BASH" "$IM" run v01 2>&1)
chk "run directly with only an old python3: refused before the server starts, naming it, its version and the fix" \
    "grep -qxF 'limn: no Python >= 3.10 on PATH ($T/py39/python3 is Python 3.9.6) — $fix' <<< \"\$out\" && [[ \$(wc -l <<< \"\$out\") -eq 1 ]]"
out=$(env -u LIMN_PYTHON PATH="$T/py39" "$BASH" "$IM" list 2>&1)
chk "the refusal holds for every command but help" "grep -qF '$T/py39/python3 is Python 3.9.6' <<< \"\$out\""
out=$(LIMN_PYTHON="$T/py39/python3" PATH="$T/pynew:$PATH" bash "$IM" list 2>&1)
chk "an explicit LIMN_PYTHON that is too old is an error naming its version, not silently replaced" \
    "grep -qxF 'limn: LIMN_PYTHON=$T/py39/python3 is Python 3.9.6, limn needs >= 3.10 — $fix' <<< \"\$out\""
out=$(LIMN_PYTHON="$T/nonexistent/python3" bash "$IM" list 2>&1)
chk "an explicit LIMN_PYTHON that does not run is an error" \
    "grep -qxF 'limn: LIMN_PYTHON=$T/nonexistent/python3 does not run as Python — $fix' <<< \"\$out\""
out=$(LIMN_PYTHON="$T/py310/python3" LIMN_PRINT_ARGV=1 bash "$IM" run v01 2>&1)
chk "Python 3.10.0, exactly the floor, is accepted" "[[ \$(sed -n 1p <<< \"\$out\") == '$T/py310/python3' ]]"
out=$(LIMN_PYTHON="$T/pynew/python3.12" LIMN_PRINT_ARGV=1 PATH="$T/pyother:$PATH" bash "$IM" run v01 2>&1)
chk "LIMN_PYTHON wins over a good python3 earlier on PATH" "[[ \$(sed -n 1p <<< \"\$out\") == '$T/pynew/python3.12' ]]"
chk "help still works without a Python" "env -u LIMN_PYTHON PATH='$T/py39' '$BASH' '$IM' help | has 'limn add'"
# with_timeout: no timeout(1)/gtimeout (stock macOS) -> perl's alarm still bounds the command.
if command -v perl > /dev/null 2>&1; then
    mkdir -p "$T/notimeout"
    ln -s "$(command -v perl)" "$T/notimeout/perl"
    ln -s "$(command -v sleep)" "$T/notimeout/sleep"
    sed -n '/^with_timeout()/,/^}/p' "$IM" > "$T/with_timeout.sh"
    chk "with_timeout without timeout(1) still stops a hung command (perl alarm)" \
        "PATH='$T/notimeout' '$BASH' -c '. \"\$1\"; type with_timeout > /dev/null && s=\$SECONDS && { with_timeout 1 sleep 5 2> /dev/null; rc=\$?; (( rc != 0 && SECONDS - s < 4 )); }' x '$T/with_timeout.sh' 2> /dev/null"
    chk "with_timeout without timeout(1) passes a quick command's status through" \
        "PATH='$T/notimeout' '$BASH' -c '. \"\$1\"; with_timeout 5 sleep 0' x '$T/with_timeout.sh'"
fi

echo "── limn-tailnet: an account that is not the tailscale operator ──"
"$PV" add tn-a --manuscript "$ms" --no-start > /dev/null 2>&1
tn_ts=$(sed -n 's/^TS_PORT=//p' "$T/config/tn-a.env") tn_lp=$(sed -n 's/^PORT=//p' "$T/config/tn-a.env")
# served — what the instance's tailnet port leads to, and the account limn-tailnet published it for.
served() { "$PY" -c 'import json, sys
site = json.load(open(sys.argv[1]))["Web"].get("box.tail0000.ts.net:" + sys.argv[2])
paths = site["Handlers"] if site else {}
print(paths["/"]["Proxy"] if site else "nothing", paths.get("/.limn-tailnet-uid", {}).get("Text", "unmarked"))' "$STUB_SERVE" "$tn_ts"; }
# publish <uid> [<tailnet port> <local port>] — the entry as limn-tailnet makes it for that account: this instance's pair.
publish() { "$PY" -c 'import json, sys
path, port, local, uid = sys.argv[1:]
d = json.load(open(path))
d["TCP"][port] = {"HTTPS": True}
d["Web"]["box.tail0000.ts.net:" + port] = {"Handlers": {
    "/": {"Proxy": "http://127.0.0.1:" + local}, "/.limn-tailnet-uid": {"Text": uid}}}
json.dump(d, open(path, "w"))' "$STUB_SERVE" "${2:-$tn_ts}" "${3:-$tn_lp}" "$1"; }
# socket <address> <uid> — the row of /proc/net/tcp, or tcp6, for that account listening on the instance's local port there. The
# address is as a little-endian Linux writes it.
socket() { printf '   0: %s:%04X 00000000:0000 0A 00000000:00000000 00:00000000 00000000 %5d        0 1 1 0\n' "$1" "$tn_lp" "$2"; }
# listens <uid...> — those accounts, and nobody else, listen on 127.0.0.1 there; its server answers 200 then.
listens() {
    local uid
    echo head > "$LIMN_PROC_NET/tcp"
    for uid; do socket 0100007F "$uid"; done >> "$LIMN_PROC_NET/tcp"
    export "STUB_HTTP_$tn_lp=$([[ $# -eq 0 ]] && echo 000 || echo 200)"
}
# tn <limn arguments> — runs limn with curl answering as listens says -> $rc, the output in tn.out, the calls in STUB_LOG.
tn() {
    : > "$STUB_LOG"
    PATH="$T/curlstub:$PATH" "$PV" "$@" > "$T/tn.out" 2>&1
    rc=$?
}
me=$(id -u) other=$(($(id -u) + 4242))
listens "$me"
STUB_TS_DENIED=1 tn start tn-a
chk "refused by tailscale, without the helper: start fails" "[[ $rc -ne 0 && \$(served) == 'nothing unmarked' ]]"
chk "...says what tailscale said and names limn tailnet-setup" \
    "has 'Access denied' < '$T/tn.out' && has 'limn tailnet-setup' < '$T/tn.out'"
chk "...and never calls sudo" "! grep -q '^sudo' '$STUB_LOG'"
mkdir -p "$T/sbin"
install -m 0755 "$T/limn-tailnet.stub" "$LIMN_TAILNET_HELPER"
STUB_TS_DENIED=1 STUB_SUDO_DENIED=1 tn start tn-a
chk "an account the sudoers rule does not name: start fails, says so and names limn tailnet-setup" \
    "[[ $rc -ne 0 && \$(served) == 'nothing unmarked' ]] && has 'sudo: ' < '$T/tn.out' && has 'may run limn-tailnet' < '$T/tn.out' && has 'limn tailnet-setup' < '$T/tn.out'"
chk "...and that a new member of the group has to log in again" "has 'log in again' < '$T/tn.out'"
printf '#!/bin/sh\necho "SyntaxError: invalid syntax" >&2\nexit 1\n' > "$LIMN_TAILNET_HELPER"
STUB_TS_DENIED=1 tn start tn-a
chk "a helper that cannot run here: its error is shown, and the group only as advice for a refusal by sudo" \
    "[[ $rc -ne 0 ]] && has 'SyntaxError' < '$T/tn.out' && has 'if sudo refused' < '$T/tn.out'"
install -m 0755 "$T/limn-tailnet.stub" "$LIMN_TAILNET_HELPER"
STUB_TS_DENIED=1 STUB_HELPER_DENIED='tailnet port taken' tn start tn-a
chk "refused by the helper: start fails with the helper's reason, and last with what to run then" \
    "[[ $rc -ne 0 && \$(served) == 'nothing unmarked' ]] && has 'limn-tailnet: tailnet port taken' < '$T/tn.out' && tail -n 1 '$T/tn.out' | has 'limn start opens it'"
chk "...and neither tailscale's advice to become the operator nor a second installation" \
    "! has 'operator' < '$T/tn.out' && ! has 'sudo tailscale' < '$T/tn.out' && ! has 'tailnet-setup' < '$T/tn.out'"
STUB_TS_FAILS='tailscaled is not running' STUB_HELPER_DENIED='tailscaled did not answer' tn start tn-a
chk "tailscale fails for another reason and so does the helper: both are shown" \
    "[[ $rc -ne 0 ]] && has 'tailscaled is not running' < '$T/tn.out' && has 'tailscaled did not answer' < '$T/tn.out'"
STUB_TS_DENIED=1 tn start tn-a
chk "with the helper: start publishes the instance's own pair for this account" "[[ $rc -eq 0 && \$(served) == 'http://127.0.0.1:$tn_lp $me' ]]"
chk "...through one sudo call that cannot ask for a password" \
    "[[ \$(grep '^sudo' '$STUB_LOG') == 'sudo -n $LIMN_TAILNET_HELPER on $tn_ts $tn_lp' ]]"
chk "...and does not show the refusal it got around" "! has 'Access denied' < '$T/tn.out'"
STUB_TS_DENIED=1 tn start tn-a
chk "started again: its own entry is left as it is" "[[ $rc -eq 0 ]] && has 'already set' < '$T/tn.out' && ! grep -qE '^sudo|serve --' '$STUB_LOG'"
STUB_TS_DENIED=1 STUB_HELPER_DENIED='not now' tn remove tn-a
chk "refused by the helper: remove says that the entry stays, and why" \
    "[[ \$(served) == 'http://127.0.0.1:$tn_lp $me' ]] && has 'limn-tailnet: not now' < '$T/tn.out' && has 'failed to unserve(:$tn_ts)' < '$T/tn.out'"
"$PV" add tn-a --manuscript "$ms" --no-start --port "$tn_lp" --ts-port "$tn_ts" > "$T/tn.out" 2>&1
chk "...and its port pair is not given out again" "has 'already used by tailscale serve' < '$T/tn.out' && [[ ! -e '$T/config/tn-a.env' ]]"
echo '{"TCP":{},"Web":{}}' > "$STUB_SERVE"
"$PV" add tn-a --manuscript "$ms" --no-start --port "$tn_lp" --ts-port "$tn_ts" > /dev/null 2>&1
publish "$me"
STUB_TS_DENIED=1 tn remove tn-a
chk "with the helper: remove takes the entry down" \
    "[[ \$(served) == 'nothing unmarked' && \$(grep '^sudo' '$STUB_LOG') == 'sudo -n $LIMN_TAILNET_HELPER off $tn_ts $tn_lp' ]]"
"$PV" add tn-a --manuscript "$ms" --no-start --port "$tn_lp" --ts-port "$tn_ts" > /dev/null 2>&1
publish "$me"
tn remove tn-a < <(sleep 8)
chk "the operator's own entry from the helper, which tailscale takes down only after a question: remove does it through the helper" \
    "[[ $rc -eq 0 && \$(served) == 'nothing unmarked' && \$(grep '^sudo' '$STUB_LOG') == 'sudo -n $LIMN_TAILNET_HELPER off $tn_ts $tn_lp' ]] && has 'tailscale serve :$tn_ts unset' < '$T/tn.out'"
chk "...without waiting for an answer to a question that nobody sees" "! grep -q 'waited for an answer' '$STUB_LOG'"
"$PV" add tn-a --manuscript "$ms" --no-start --port "$tn_lp" --ts-port "$tn_ts" > /dev/null 2>&1
publish "$me"
STUB_TS_KEEPS=1 STUB_TS_SAYS='try again later' tn remove tn-a < /dev/null
chk "...and when tailscale no longer says what it serves, remove takes the helper's word that the entry is down" \
    "[[ $rc -eq 0 && \$(served) == 'nothing unmarked' ]] && has 'tailscale serve :$tn_ts unset' < '$T/tn.out' && ! has 'warning' < '$T/tn.out'"
for keeps in "" 1; do
    "$PV" add tn-a --manuscript "$ms" --no-start --port "$tn_lp" --ts-port "$tn_ts" > /dev/null 2>&1
    publish "$me"
    STUB_TS_KEEPS=$keeps STUB_SUDO_DENIED=1 tn remove tn-a < /dev/null
    chk "tailscale ends as if it had worked and the entry stays${keeps:+, without a question}: remove says so, and what takes it down" \
        "[[ \$(served) == 'http://127.0.0.1:$tn_lp $me' ]] && has 'failed to unserve(:$tn_ts)' < '$T/tn.out' && has 'tailscale serve --yes --https=$tn_ts off' < '$T/tn.out' && ! has 'unset' < '$T/tn.out'"
    echo '{"TCP":{},"Web":{}}' > "$STUB_SERVE"
done
for says in 'try again later' '{"Web":{"box.tail0000.ts.net:1":{"Handlers":{"/":"x"}}}}'; do
    "$PV" add tn-a --manuscript "$ms" --no-start --port "$tn_lp" --ts-port "$tn_ts" > /dev/null 2>&1
    STUB_TS_SAYS="$says" tn status tn-a
    chk "tailscale answers what limn cannot read ('$says'): status does not say that nothing leads to the instance" \
        "has '(serve: unknown' < '$T/tn.out' && ! has 'Traceback' < '$T/tn.out'"
    STUB_TS_SAYS="$says" tn remove tn-a
    chk "...and remove does not say that there is no entry, but how one goes down" \
        "[[ $rc -eq 0 ]] && ! has 'not set' < '$T/tn.out' && ! has 'Traceback' < '$T/tn.out' && has 'tailscale serve --https=$tn_ts off' < '$T/tn.out'"
    "$PV" add tn-a --manuscript "$ms" --no-start --port "$tn_lp" --ts-port "$tn_ts" > /dev/null 2>&1
    publish "$other" "$tn_ts" 9999
    STUB_TS_SAYS="$says" tn start tn-a
    chk "...and start does not put its address over what may be somebody else's" \
        "[[ $rc -ne 0 && \$(served) == 'http://127.0.0.1:9999 $other' ]] && ! grep -q 'serve --bg' '$STUB_LOG' && tail -n 1 '$T/tn.out' | has 'limn start opens it'"
    echo '{"TCP":{},"Web":{}}' > "$STUB_SERVE"
    publish "$me"
    STUB_TS_KEEPS=1 STUB_TS_SAYS="$says" STUB_SUDO_DENIED=1 tn remove tn-a < /dev/null
    chk "...and remove, once it asked for the entry to go, says that it may still be there" \
        "[[ \$(served) == 'http://127.0.0.1:$tn_lp $me' ]] && has 'may still be open' < '$T/tn.out' && has 'tailscale serve --yes --https=$tn_ts off' < '$T/tn.out' && ! has 'unset' < '$T/tn.out'"
    echo '{"TCP":{},"Web":{}}' > "$STUB_SERVE"
done
"$PV" add tn-a --manuscript "$ms" --no-start --port "$tn_lp" --ts-port "$tn_ts" > /dev/null 2>&1
STUB_TS_WARNS='a newer client is recommended' tn start tn-a
chk "the operator's own start does not call sudo even when the helper is installed" \
    "[[ $rc -eq 0 && \$(served) == 'http://127.0.0.1:$tn_lp unmarked' ]] && ! grep -q '^sudo' '$STUB_LOG'"
chk "...and passes on what tailscale warns about, but not its report" \
    "has 'a newer client is recommended' < '$T/tn.out' && ! has 'Serve started' < '$T/tn.out' && ! has 'certificates' < '$T/tn.out'"
tn start tn-a
chk "started again: the operator's own entry, which has no mark, is left as it is" \
    "[[ $rc -eq 0 ]] && has 'already set' < '$T/tn.out' && ! has 'certificates' < '$T/tn.out'"
"$PY" -c 'import json, sys
d = json.load(open(sys.argv[1]))
d["AllowFunnel"] = {"box.tail0000.ts.net:" + sys.argv[2]: True}
json.dump(d, open(sys.argv[1], "w"))' "$STUB_SERVE" "$tn_ts"
tn start tn-a
chk "an entry that funnel opens to the internet: start does not pass over it" "[[ $rc -ne 0 ]] && has 'exposed via funnel' < '$T/tn.out'"
echo '{"TCP":{},"Web":{}}' > "$STUB_SERVE"
# This timeout gives up at once: tailscale answers, but always later than the questions with a time limit wait.
mkdir -p "$T/gives-up"
printf '#!/bin/sh\nexit 124\n' > "$T/gives-up/timeout"
chmod +x "$T/gives-up/timeout"
PATH="$T/gives-up:$PATH" STUB_TS_NO_CERTS=yes tn start tn-a
chk "HTTPS certificates are off, and a slow tailscale ends as if it had worked: start shows how to turn them on, and fails for that reason" \
    "[[ $rc -ne 0 && \$(served) == 'nothing unmarked' ]] && has 'login.tailscale.com' < '$T/tn.out' && tail -n 1 '$T/tn.out' | has 'certificates are off' && ! has 'tailscale serve :' < '$T/tn.out'"
STUB_TS_NO_CERTS="$T/tn.out" STUB_TS_DENIED=1 tn start tn-a
chk "...or tailscale waits until they are on: start shows how while it waits, and then opens the address, here through the helper" \
    "[[ $rc -eq 0 && \$(served) == 'http://127.0.0.1:$tn_lp $me' ]] && has 'certificates are off' < '$T/tn.out' && has 'login.tailscale.com' < '$T/tn.out' && ! has 'Access denied' < '$T/tn.out'"
STUB_TS_NO_CERTS=yes tn start tn-a
chk "...or they are off once the address is set: start leaves it as it is, and says that it may not open" \
    "[[ $rc -eq 0 ]] && has 'already set' < '$T/tn.out' && has 'may not open' < '$T/tn.out' && ! grep -q 'serve --' '$STUB_LOG'"
SECONDS=0
PATH="$T/gives-up:$PATH" STUB_TS_HANG=status tn start tn-a
chk "...but a start with an address that is set does not wait for a tailscale that never says whether they are off" \
    "[[ $rc -eq 0 && $SECONDS -lt 20 ]] && has 'already set' < '$T/tn.out'"
for how in STUB_TS_DOWN=1 STUB_TS_STATE=Stopped; do
    echo '{"TCP":{},"Web":{}}' > "$STUB_SERVE"
    export "${how?}"
    tn start tn-a
    unset "${how%%=*}"
    chk "tailscale does not know whether they are on ($how): start does not say that they are off" "! has 'certificates' < '$T/tn.out'"
done

echo "── two accounts with the same port pair ──"
# unit_calls — what the last tn did to the unit, in order. A unit left on would get the port when the other server pauses.
unit_calls() { sed -nE 's/^systemctl .*(enable|start|disable --now) limn@tn-a.*/\1/p' "$STUB_LOG" | tr '\n' ' '; }
echo '{"TCP":{},"Web":{}}' > "$STUB_SERVE"
listens "$other"
tn start tn-a
chk "another account's server answers on the local port: start fails and publishes nothing, also for the operator" \
    "[[ $rc -ne 0 && \$(served) == 'nothing unmarked' ]] && ! grep -qE '^sudo|serve --' '$STUB_LOG'"
chk "...and turns the unit off without ever turning it on" "[[ \$(unit_calls) == 'disable --now ' ]]"
chk "...and says whose server it is and how to get another pair" \
    "has \"another account's server\" < '$T/tn.out' && has 'limn remove' < '$T/tn.out' && ! has '$tn_lp 200' < '$T/tn.out'"
STUB_LISTEN="$tn_lp" tn start tn-a
chk "...also while this account's unit is off" \
    "[[ $rc -ne 0 && \$(unit_calls) == 'disable --now ' ]] && has \"another account's server\" < '$T/tn.out'"
STUB_DISABLE_FAILS=1 tn start tn-a
chk "...and before this account's first instance, when there is no unit to turn off" "[[ $rc -ne 0 ]] && has 'its unit is off' < '$T/tn.out'"
STUB_DISABLE_FAILS=1 STUB_ACTIVE="limn@tn-a.service" tn start tn-a
chk "...but a running unit that systemd does not turn off is not called off" \
    "[[ $rc -ne 0 ]] && has 'could not be turned off (limn stop tn-a)' < '$T/tn.out' && ! has 'its unit is off' < '$T/tn.out'"
listens "$other"
mv "$LIMN_PROC_NET/tcp" "$T/tcp.other"
for how in "" --no-serve; do
    echo head > "$LIMN_PROC_NET/tcp"
    STUB_TAKEN_AT_START="$T/tcp.other" tn start tn-a ${how:+"$how"}
    chk "...and when it gets there while this one starts${how:+ with $how}: the unit is turned off again, nothing is published and its 200 is not taken for this one's" \
        "[[ $rc -ne 0 && \$(unit_calls) == 'enable start disable --now ' && \$(served) == 'nothing unmarked' ]] && has \"another account's server\" < '$T/tn.out' && ! has '$tn_lp 200' < '$T/tn.out'"
done
listens "$me"
STUB_LISTEN="$tn_lp" tn start tn-a
chk "...while a server of this account there is taken for its old unit" \
    "[[ $rc -ne 0 ]] && has 'old unit' < '$T/tn.out' && ! has \"another account's\" < '$T/tn.out'"
listens "$other"
publish "$other"
tn start tn-a
chk "...also when that account has published it" "[[ $rc -ne 0 ]] && ! has 'already set' < '$T/tn.out'"
listens
tn start tn-a --no-serve
chk "its server is down but its tailnet address still leads here: that would show this instance, so start refuses, also with --no-serve" \
    "[[ $rc -ne 0 && \$(unit_calls) == 'disable --now ' ]] && has 'uid $other' < '$T/tn.out' && has 'limn remove' < '$T/tn.out'"
# Tried on Linux: a server on an address marked yes keeps another one from 127.0.0.1, and one marked no does not.
sed -n '/^loopback_taken()/,/^}/p' "$IM" > "$T/loopback_taken.sh"
while read -r address table written taken; do
    echo head | tee "$LIMN_PROC_NET/tcp" > "$LIMN_PROC_NET/tcp6"
    socket "$written" "$other" >> "$LIMN_PROC_NET/$table"
    # shellcheck disable=SC2016 # the inner shell expands them
    PYTHON="$PY" "$BASH" -c '. "$1"; loopback_taken "$2"' x "$T/loopback_taken.sh" "$tn_lp" && got=yes || got=no
    chk "another account's server on $address: is 127.0.0.1 taken? $taken" "[[ $got == $taken ]]"
done << 'ADDRESSES'
127.0.0.1 tcp 0100007F yes
0.0.0.0 tcp 00000000 yes
[::] tcp6 00000000000000000000000000000000 yes
[::ffff:127.0.0.1] tcp6 0000000000000000FFFF00000100007F yes
127.0.0.2 tcp 0200007F no
100.64.0.1 tcp 01004064 no
[::1] tcp6 00000000000000000000000001000000 no
ADDRESSES
echo head > "$LIMN_PROC_NET/tcp6"
echo '{"TCP":{},"Web":{}}' > "$STUB_SERVE"
listens
socket 01004064 0 >> "$LIMN_PROC_NET/tcp"
STUB_LISTEN="$tn_lp" tn start tn-a
chk "tailscaled on the tailnet address with that port number: a unit that is off is not started, as with any server on that port" \
    "[[ $rc -ne 0 && -z \$(unit_calls) ]] && has 'already in use' < '$T/tn.out' && ! has \"another account's\" < '$T/tn.out'"
STUB_LISTEN="$tn_lp" STUB_ACTIVE="limn@tn-a.service" tn start tn-a
chk "...but one that is on, and still building, is not turned off for it" \
    "[[ $rc -eq 0 && \$(unit_calls) == 'enable start ' ]] && has 'not 200 yet' < '$T/tn.out'"
listens "$me"
socket 01004064 "$other" >> "$LIMN_PROC_NET/tcp"
echo '{"TCP":{},"Web":{}}' > "$STUB_SERVE"
publish "$other" 18098 18198
STUB_LISTEN="$tn_lp" STUB_ACTIVE="limn@tn-a.service" tn start tn-a
chk "another account on the same port of another address does not stop it, nor does its tailnet address for another port" \
    "[[ $rc -eq 0 && \$(served) == 'http://127.0.0.1:$tn_lp unmarked' ]]"
listens
echo '{"TCP":{},"Web":{}}' > "$STUB_SERVE"
tn start tn-a
chk "nobody listens yet (still building): start goes on" "[[ $rc -eq 0 ]] && has 'not 200 yet' < '$T/tn.out'"
listens "$me"
SECONDS=0
STUB_TS_HANG=1 tn start tn-a --no-serve
chk "a tailscaled that never answers does not hold up a start without a tailnet address" "[[ $rc -eq 0 && $SECONDS -lt 20 ]]"
publish "$other"
PATH="$T/gives-up:$PATH" tn start tn-a
chk "a slow tailscale: an entry published for another account is still not taken for this one's, and this server goes off" \
    "[[ $rc -ne 0 && \$(unit_calls) == 'enable start disable --now ' ]] && has 'uid $other' < '$T/tn.out' && ! has 'already set' < '$T/tn.out'"
tn start tn-a
chk "an entry published for another account is not taken for this one's" "[[ $rc -ne 0 ]] && has 'uid $other' < '$T/tn.out' && ! has 'already set' < '$T/tn.out'"
chk "...and this account's running server goes off, so that the address does not show it" "[[ \$(unit_calls) == 'disable --now ' ]]"
# tailscaled comes back while start goes on: it leaves the first three questions about its entries without an answer.
mkdir -p "$T/late"
cat > "$T/late/tailscale" << STUB
#!/usr/bin/env bash
if [[ "\$*" == "serve status --json" && \$(wc -l < "$T/late/asked") -lt 3 ]]; then
    echo >> "$T/late/asked"
    exit 1
fi
exec "$T/bin/tailscale" "\$@"
STUB
chmod +x "$T/late/tailscale"
: > "$T/late/asked"
PATH="$T/late:$PATH" tn start tn-a
chk "...also when tailscale says so only once start is about to open the address" \
    "[[ $rc -ne 0 && \$(wc -l < '$T/late/asked') -eq 3 && \$(unit_calls) == 'enable start disable --now ' ]] && has 'uid $other' < '$T/tn.out' && ! has 'already set' < '$T/tn.out'"
echo '{"TCP":{},"Web":{}}' > "$STUB_SERVE"
publish "$other" 18098
: > "$T/late/asked"
PATH="$T/late:$PATH" tn start tn-a
chk "...and when that account's address is at another tailnet port: this instance gets none of its own" \
    "[[ $rc -ne 0 && \$(unit_calls) == 'enable start disable --now ' && \$(served) == 'nothing unmarked' ]] && has 'uid $other' < '$T/tn.out'"
echo '{"TCP":{},"Web":{}}' > "$STUB_SERVE"
publish "$other"
tn remove tn-a
chk "...and remove leaves it alone, also for the operator" \
    "[[ $rc -eq 0 && \$(served) == 'http://127.0.0.1:$tn_lp $other' ]] && has 'leaving it alone' < '$T/tn.out' && ! grep -qE '^sudo|serve --' '$STUB_LOG'"
# again [<local port>] — tn-a with the same pair once more. Its tailnet port then leads to that local port, without a mark.
again() {
    echo '{"TCP":{},"Web":{}}' > "$STUB_SERVE"
    "$PV" add tn-a --manuscript "$ms" --no-start --port "$tn_lp" --ts-port "$tn_ts" > /dev/null 2>&1
    [[ -z "${1:-}" ]] || tailscale serve --bg --https="$tn_ts" "http://127.0.0.1:$1" > /dev/null
}
again "$tn_lp"
listens "$other"
tn remove tn-a
chk "an entry without a mark that leads to another account's server: remove leaves that alone too, and says how it goes down" \
    "[[ $rc -eq 0 && \$(served) == 'http://127.0.0.1:$tn_lp unmarked' ]] && has 'tailscale serve --https=$tn_ts off' < '$T/tn.out' && ! grep -qE '^sudo|serve --' '$STUB_LOG'"
again
publish "$me"
tn remove tn-a
chk "...but takes down one published for this account, which would show that server" "[[ $rc -eq 0 && \$(served) == 'nothing unmarked' ]]"
again "$tn_lp"
listens
tn remove tn-a
chk "...and one without a mark that leads to no server" "[[ $rc -eq 0 && \$(served) == 'nothing unmarked' ]]"
again 19999
listens "$me"
tn start tn-a --no-serve
chk "with --no-serve, start does not name a tailnet address that leads to another server" "[[ $rc -eq 0 ]] && has '$tn_lp 200' < '$T/tn.out' && ! has 'ts.net' < '$T/tn.out'"
"$PV" remove tn-a > /dev/null 2>&1
again "$tn_lp"
tn start tn-a --no-serve
chk "...and names the one that leads here" "[[ $rc -eq 0 ]] && has 'ts.net:$tn_ts/' < '$T/tn.out'"
echo AUTH=trusted-proxy >> "$T/config/tn-a.env"
listens "$other"
for bind in 192.0.2.5:0 ::1:0 localhost:1 0.0.0.0:1 :::1; do # <address>:<does another account on 127.0.0.1 stop it?>
    sed '/^BIND=/d' "$T/config/tn-a.env" > "$T/tn-a.env"
    printf 'BIND=%s\n' "${bind%:*}" >> "$T/tn-a.env"
    cat "$T/tn-a.env" > "$T/config/tn-a.env"
    want='enable start '
    [[ "${bind##*:}" == 0 ]] || want='disable --now '
    STUB_LISTEN="$tn_lp" STUB_ACTIVE="limn@tn-a.service" tn start tn-a --no-serve
    chk "BIND=${bind%:*}, and another account on 127.0.0.1: the unit is told: $want" "[[ $rc -eq ${bind##*:} && \$(unit_calls) == '$want' ]]"
done
publish "$other"
sed 's/^BIND=.*/BIND=192.0.2.5/' "$T/tn-a.env" > "$T/config/tn-a.env"
tn start tn-a --no-serve
chk "...nor does an entry that leads to 127.0.0.1 concern an instance on another address" "[[ $rc -eq 0 && \$(unit_calls) == 'enable start ' ]]"
"$PV" remove tn-a > /dev/null 2>&1
listens
# tailnet-setup, pasted whole into an administrator's shell. This sudo logs each command and the rule it is given, and
# `visudo` judges as STUB_VISUDO_RC says.
mkdir -p "$T/admin-bin"
cat > "$T/admin-bin/sudo" << 'STUB'
#!/usr/bin/env bash
echo "sudo $*" >> "$STUB_LOG"
case "$*" in
    visudo*) cat >> "$STUB_LOG"; exit "${STUB_VISUDO_RC:-0}" ;;
    *" /dev/stdin "*) cat >> "$STUB_LOG" ;;
esac
STUB
chmod +x "$T/admin-bin/sudo"
"$PV" tailnet-setup > "$T/setup.txt"
tn_rule='%users ALL=(root) NOPASSWD: /usr/local/sbin/limn-tailnet'
tn_file="sudo install -o root -g root -m 0755 $ROOT/src/limn/administration/tailnet_helper_service.py /usr/local/sbin/limn-tailnet"
: > "$STUB_LOG"
PATH="$T/admin-bin:$PATH" bash "$T/setup.txt" > /dev/null 2>&1
printf '%s\n' "$tn_file" "sudo visudo -cf -" "$tn_rule" \
    "sudo install -o root -g root -m 0440 /dev/stdin /etc/sudoers.d/limn-tailnet" "$tn_rule" > "$T/setup.want"
chk "tailnet-setup pasted whole installs this package's file and the checked rule, and undoes nothing" \
    "cmp -s '$T/setup.want' '$STUB_LOG'"
: > "$STUB_LOG"
STUB_VISUDO_RC=1 PATH="$T/admin-bin:$PATH" bash "$T/setup.txt" > /dev/null 2>&1
chk "...and a rule visudo rejects is not installed" "! grep -q 'sudoers.d' '$STUB_LOG'"

finish
