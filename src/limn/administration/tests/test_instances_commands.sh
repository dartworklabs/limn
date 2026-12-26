#!/usr/bin/env bash
# Tests of the Limn instance manager (`limn add|start|…`, src/limn/administration/instances.sh): the commands of one instance, from
# its name to its unit and its update.
# It runs alone, or beside the other parts from test_instances.sh. No real unit, tailnet port or package is touched.
#
# `chk` evals its check expression from a string, so shellcheck sees result variables as unused.
# shellcheck disable=SC2034
# shellcheck source=src/limn/administration/tests/instances_support.sh
source "$(dirname "${BASH_SOURCE[0]}")/instances_support.sh"

echo "── 1. name validation ──"
for bad in Bad serve -x 'a/b' 'a b' ''; do
    chk "rejects: '$bad'" "! '$PV' add '$bad' --manuscript '$ms' --no-start >/dev/null 2>&1"
done
# In this locale [a-z] takes accented letters too, where the machine has it.
for args in "café --main main.tex" "ok1 --doc thèse=Text:main.tex"; do
    # shellcheck disable=SC2086 # the words of a command line
    chk "rejects a letter outside a-z in any locale: add $args" \
        "! LC_ALL=en_US.UTF-8 '$PV' add $args --manuscript '$ms' --no-start >/dev/null 2>&1 && [[ -z \$(ls '$T/src' 2>/dev/null) ]]"
done
chk "rejects a manuscript dir that doesn't exist" "! '$PV' add ok1 --manuscript '$T/none' --no-start >/dev/null 2>&1"
chk "rejects a main .tex that doesn't exist" "! '$PV' add ok1 --manuscript '$ms' --main nope.tex --no-start >/dev/null 2>&1"
chk "rejects a label containing \$ (so the config file can't become code)" "! '$PV' add ok1 --manuscript '$ms' --label 'a\$(id)' --no-start >/dev/null 2>&1"
chk "rejects an accent that isn't #rrggbb" "! '$PV' add ok1 --manuscript '$ms' --accent red --no-start >/dev/null 2>&1"
chk "rejects a --ui-lang other than ko|en" "! '$PV' add ok1 --manuscript '$ms' --ui-lang fr --no-start >/dev/null 2>&1"
for args in "--port abc" "--ts-port abc" "--port 80" "--ts-port 65536" "--port 048010" "--ts-port 18446744073709570000"; do
    # shellcheck disable=SC2086 # the words of a command line
    out=$("$PV" add ok1 --manuscript "$ms" $args --no-start 2>&1)
    rc=$?
    chk "rejects $args, says why, and nothing else" \
        "[[ $rc -eq 1 && \"\$out\" == 'limn: ${args% *} must be a port number from 1024 to 65535: ${args#* }' ]]"
done
chk "a rejected add leaves no config behind" "[[ ! -e '$T/src/ok1.env' && ! -e '$T/config/ok1.env' ]]"

echo "── 1b. an option at the end of the command without its value ──"
for args in "add ok1 --manuscript" "add ok1 --manuscript $ms --label" "add ok1 --manuscript $ms --port" \
    "add ok1 --manuscript $ms --doc" "update --ref" "update --from" "doc suggest --manuscript" "doc add ok1 --doc"; do
    # shellcheck disable=SC2086 # the words of a command line
    out=$(ends_in 20 "$PV" $args 2>&1)
    rc=$?
    want=2
    [[ "$args" != update* ]] || want=1 # its table of exit codes gives 1 for a wrong argument
    chk "limn ${args/"$ms"/<dir>} ends at once with $want and names the option" \
        "[[ $rc -eq $want ]] && grep -qx -- 'limn: ${args##* } needs a value' <<< \"\$out\""
done
chk "an option without its value leaves no config behind" "[[ ! -e '$T/src/ok1.env' && ! -e '$T/config/ok1.env' ]]"

echo "── 2. add: config, link, automatic port assignment ──"
out=$("$PV" add paper-a --manuscript "$ms" --label "Paper A" --accent '#1f77b4' --git-pull --no-start 2>&1)
rc=$?
chk "add --no-start succeeds" "[[ $rc -eq 0 ]]"
env_a="$T/src/paper-a.env"
chk "the source config is created in the source dir" "[[ -f '$env_a' ]]"
chk "the home config is a symlink pointing at the source" "[[ -L '$T/config/paper-a.env' && \$(readlink '$T/config/paper-a.env') == '$env_a' ]]"
chk "auto-detects the class after an escaped percent and ignores commented or late classes" "grep -qx 'MAIN=main.tex' '$env_a'"
chk "picks the first free pair (18008↔18108), avoiding the ledger/serve/LISTEN" "grep -qx 'TS_PORT=18008' '$env_a' && grep -qx 'PORT=18108' '$env_a'"
chk "wraps values containing whitespace in quotes" "grep -qx 'LABEL=\"Paper A\"' '$env_a'"
chk "wraps values containing # in quotes too" "grep -qx 'ACCENT=\"#1f77b4\"' '$env_a'"
chk "--git-pull → GIT_PULL=1" "grep -qx 'GIT_PULL=1' '$env_a'"
named=$(sed -nE '1s#.* (https://github.com/dartworklabs/limn/blob/main/)([^ ]+)$#\2#p' "$env_a")
missing=""
while IFS= read -r key; do
    grep -q "^|[^|]*\`$key\`" "$ROOT/$named" 2> /dev/null || missing="$missing $key"
done < <(sed -nE 's/^([A-Z_]+)=.*/\1/p' "$env_a")
chk "the config's first line names a document that explains every key in it" "[[ -n '$named' && -z '$missing' ]]"
chk "the default state dir is DATA_ROOT/<name>" "grep -qx 'STATE_DIR=$T/data/paper-a' '$env_a'"
chk "without LIMN_LEDGER_GEN the shared ledger file is left untouched" "cmp -s '$LIMN_LEDGER' '$T/ledger.orig'"
chk "prints the AGENTS.md snippet" "grep -qF 'https://box.tail0000.ts.net:18008/pins.md' <<< \"\$out\" && grep -q 'git remote get-url origin' <<< \"\$out\""
# The words pins.md prints in its number column (docs/handbook/api.md): an agent that knows only the snippet looks for these.
chk "the snippet names the marks of the pins to skip as pins.md prints them" \
    "grep -qF '처리 중(' <<< \"\$out\" && grep -qF '→ @' <<< \"\$out\" && ! grep -q '⏳' <<< \"\$out\""
chk "the snippet tells remote agents to send a token" "grep -qF 'Authorization: Bearer \$LIMN_TOKEN' <<< \"\$out\" && grep -q 'limn token create' <<< \"\$out\""
chk "the snippet tells agents on this machine to send the token file (ADR-0007), never a token" \
    "grep -qF 'Authorization: Bearer \$(cat $T/config/paper-a.token)' <<< \"\$out\" && grep -qF 'limn token create paper-a --save' <<< \"\$out\" && ! grep -q 'limn_' <<< \"\$out\""
chk "--no-start doesn't touch the unit or serve" "! grep -qE 'systemctl .*(enable|start)|tailscale serve --' '$STUB_LOG'"

# The snippet is pasted into a repository's AGENTS.md, so the origin it names carries no credentials (ADR-0062): the
# same rule as the server's redact_remote_url (REMOTE_URL_REDACTIONS in src/limn/runtime/tests/test_startup.py).
git -C "$ms" init -q
for pair in \
    'https://x-access-token:ghp_FAKE123@github.com/example/paper.git https://github.com/example/paper.git' \
    'ssh://git:secret@github.com:2222/example/paper.git ssh://git@github.com:2222/example/paper.git' \
    'git@github.com:example/paper.git git@github.com:example/paper.git'; do
    read -r given kept <<< "$pair"
    git -C "$ms" remote remove origin 2> /dev/null
    git -C "$ms" remote add origin "$given"
    out=$("$PV" snippet paper-a 2>&1)
    chk "the snippet names the origin $given as $kept" "grep -qF \"manuscript repo: \\\`$kept\\\`\" <<< \"\$out\" && ! grep -qE 'FAKE123|secret' <<< \"\$out\""
done
chk "the snippet tells agents to compare origins without their user info" "grep -qF 'user@\` or \`user:password@' <<< \"\$out\""
git -C "$ms" remote remove origin
# An agent compares this line with its own checkout, and a repository without a remote is still a repository.
out=$("$PV" snippet paper-a 2>&1)
chk "the snippet of a repository without a remote says so, not that it is no repository" \
    "grep -qF '(this git repo has no origin remote)' <<< \"\$out\" && ! grep -qF 'not a git repo' <<< \"\$out\""
# The label the server would show for the same repository: its name, cut to 40 characters (limn.runtime.startup.run_label).
for name in proceedings-of-the-example-society-2025-paper "논문 가나다라마바사아자차카타파하 가나다라마바사아자차카타파하 가나다라마바사아"; do
    git -C "$ms" remote add origin "https://example.com/lab/$name.git"
    want=$("$PY" -c 'import sys; print(sys.argv[1][:39] + "…")' "$name")
    for loc in C en_US.UTF-8; do
        LC_ALL=$loc "$PV" add long-l --manuscript "$ms" --no-start > "$T/long.out" 2>&1
        chk "a repository name over 40 characters makes a cut label ($loc): $name" \
            "[[ \$(sed -nE 's/^LABEL=\"?([^\"]*)\"?$/\1/p' '$T/src/long-l.env') == '$want' ]]"
        "$PV" remove long-l > /dev/null 2>&1
    done
    git -C "$ms" remote remove origin
done
rm -rf "${ms:?}/.git"

out=$("$PV" add paper-b --manuscript "$ms" --no-start 2>&1)
chk "the second add gets the next free pair (18009↔18109)" "grep -qx 'TS_PORT=18009' '$T/src/paper-b.env' && grep -qx 'PORT=18109' '$T/src/paper-b.env'"
chk "label omitted → falls back to the name when it's not a git repo" "grep -qx 'LABEL=paper-b' '$T/src/paper-b.env'"
chk "warns when it sees the same manuscript" "grep -q 'same manuscript dir' <<< \"\$out\""
chk "the same name cannot be added again" "! '$PV' add paper-a --manuscript '$ms' --no-start >/dev/null 2>&1"
chk "another instance's port is rejected even if given explicitly" "! '$PV' add paper-c --manuscript '$ms' --port 18108 --ts-port 18010 --no-start >/dev/null 2>&1"
chk "a port already used by serve is rejected even if given explicitly" "! '$PV' add paper-c --manuscript '$ms' --port 18110 --ts-port 18006 --no-start >/dev/null 2>&1"
chk "rejects when the state dir collides" "! '$PV' add paper-c --manuscript '$ms' --state-dir '$T/data/paper-a' --no-start >/dev/null 2>&1"

mkdir -p "$T/st/deep"
ln -s "$T/st" "$T/st-link"
"$PV" add st-t --manuscript "$ms" --state-dir "$T/st" --port 19150 --ts-port 19050 --no-start > /dev/null 2>&1
for dir in "$T/st" "$T/st/" "$T/st/deep/.." "$T/st-link" "$T/none/../st" "$T/none/../st-link" "$T/st/none/a/../../."; do
    out=$("$PV" add st-u --manuscript "$ms" --state-dir "$dir" --port 19151 --ts-port 19051 --no-start 2>&1)
    rc=$?
    chk "another instance's state dir is refused, written as ${dir#"$T/"}" "[[ $rc -eq 1 ]] && grep -q \"state dir collides with 'st-t'\" <<< \"\$out\""
    "$PV" remove st-u > /dev/null 2>&1
done
"$PV" remove st-t > /dev/null 2>&1
# A link to a folder that no server has made yet.
ln -s st-later "$T/st-ahead"
"$PV" add st-t --manuscript "$ms" --state-dir "$T/st-later" --port 19150 --ts-port 19050 --no-start > /dev/null 2>&1
out=$("$PV" add st-u --manuscript "$ms" --state-dir "$T/st-ahead" --port 19151 --ts-port 19051 --no-start 2>&1)
rc=$?
chk "...also while that folder is missing and the state dir is a link to it" \
    "[[ $rc -eq 1 ]] && grep -q \"state dir collides with 'st-t'\" <<< \"\$out\""
"$PV" remove st-u > /dev/null 2>&1
"$PV" remove st-t > /dev/null 2>&1
ln -s st-round "$T/st-round"
out=$("$PV" add st-u --manuscript "$ms" --state-dir "$T/st-round" --port 19151 --ts-port 19051 --no-start 2>&1)
rc=$?
chk "a state dir that is a link to itself is refused" "[[ $rc -eq 1 && ! -e '$T/src/st-u.env' ]] && grep -q 'could not enter the state dir' <<< \"\$out\""
"$PV" remove st-u > /dev/null 2>&1

# This tailscale notes when it is asked for the entries while limn holds its lock.
mkdir -p "$T/locked"
cat > "$T/locked/tailscale" << STUB
#!/usr/bin/env bash
[[ "\$*" != "serve status --json" ]] || flock -n "$T/config/.lock" true || echo held >> "$T/lock-held"
exec "$T/bin/tailscale" "\$@"
STUB
chmod +x "$T/locked/tailscale"
if command -v flock > /dev/null 2>&1; then
    PATH="$T/locked:$PATH" "$PV" add asks-t --manuscript "$ms" --no-start > /dev/null 2>&1
    chk "add asks tailscale before it takes the lock that remove and doc wait for" "[[ -f '$T/src/asks-t.env' && ! -e '$T/lock-held' ]]"
    "$PV" remove asks-t > /dev/null 2>&1
fi
out=$(STUB_TS_HANG=1 ends_in 25 "$PV" add asks-t --manuscript "$ms" --no-start 2>&1)
rc=$?
chk "add does not wait for a tailscaled that never answers, and says what it does not know then" \
    "[[ $rc -eq 0 && -f '$T/src/asks-t.env' ]] && grep -q 'warning: tailscale does not answer' <<< \"\$out\""
"$PV" remove asks-t > /dev/null 2>&1

echo "── 2b. an account without a systemd user service manager ──"
mkdir -p "$T/nosystemd"
cat > "$T/nosystemd/systemctl" << 'STUB'
#!/bin/sh
echo "Failed to connect to bus: No medium found" >&2
exit 1
STUB
chmod +x "$T/nosystemd/systemctl"
cp "$LIMN_LEDGER" "$T/ledger.before"
out=$(PATH="$T/nosystemd:$PATH" "$PV" add nosd-t --manuscript "$ms" 2>&1)
rc=$?
chk "add says in one line that there is no service manager, why, and what to run instead" \
    "[[ $rc -eq 1 && \$(wc -l <<< \"\$out\") -eq 1 ]] && grep -q 'systemd user service.*No medium found.*limn serve' <<< \"\$out\""
chk "...and leaves no config and no port behind" \
    "[[ ! -e '$T/src/nosd-t.env' && ! -e '$T/config/nosd-t.env' ]] && cmp -s '$LIMN_LEDGER' '$T/ledger.before'"
PATH="$T/nosystemd:$PATH" "$PV" add nosd-t --manuscript "$ms" --no-start > /dev/null 2>&1
rc=$?
chk "add --no-start still writes the config there" "[[ $rc -eq 0 && -f '$T/src/nosd-t.env' ]]"
out=$(PATH="$T/nosystemd:$PATH" "$PV" start nosd-t 2>&1)
rc=$?
chk "start says the same" "[[ $rc -eq 1 && \$(wc -l <<< \"\$out\") -eq 1 ]] && grep -q 'systemd user service.*limn serve' <<< \"\$out\""
"$PV" remove nosd-t > /dev/null 2>&1

echo "── 3. run: arguments from the config ──"
argv=$(LIMN_PRINT_ARGV=1 "$PV" run paper-a 2> "$T/run.err")
chk "run execs the packaged server with the interpreter that runs limn" "[[ \$(sed -n 1p <<< \"\$argv\") == '$PY' && \$(sed -n 2p <<< \"\$argv\") == '$ROOT/src/limn/server.py' ]]"
chk "run builds the arguments from the config" "grep -qx -- '--port' <<< \"\$argv\" && grep -qx 18108 <<< \"\$argv\" && grep -qx -- '--git-pull' <<< \"\$argv\" && grep -qx -- '--no-build' <<< \"\$argv\""
chk "run passes the state dir" "grep -qx '$T/data/paper-a' <<< \"\$argv\""
chk "run passes the label as one argument" "grep -qx -- '--label' <<< \"\$argv\" && grep -qx 'Paper A' <<< \"\$argv\""
chk "run passes the accent" "grep -qx -- '--accent' <<< \"\$argv\" && grep -qx '#1f77b4' <<< \"\$argv\""
chk "the packaged server accepts every argument run builds" "\"$PY\" '$ROOT/src/limn/server.py' --help | has -- '--label' && \"$PY\" '$ROOT/src/limn/server.py' --help | has -- '--doc'"
argv=$(LIMN_PRINT_ARGV=1 "$PV" run paper-b 2> /dev/null)
chk "GIT_PULL=0 means no --git-pull" "! grep -qx -- '--git-pull' <<< \"\$argv\""
sed -i.bak '/^PORT=/d' "$T/src/paper-b.env" && rm -f "$T/src/paper-b.env.bak"
chk "run fails without PORT (never auto-pick)" "! LIMN_PRINT_ARGV=1 '$PV' run paper-b >/dev/null 2>&1"
# An empty array is an unset variable to bash before 4.4 (macOS has 3.2), and EXTRA_ARGS of only spaces splits into one.
"$PV" add blank-x --manuscript "$ms" --main main.tex --extra "  " --no-start > "$T/blank.out" 2>&1
argv=$(LIMN_PRINT_ARGV=1 "$PV" run blank-x 2>> "$T/blank.out")
rc=$?
chk "run and snippet take EXTRA_ARGS of only spaces" \
    "[[ $rc -eq 0 ]] && grep -qx 'EXTRA_ARGS=\"  \"' '$T/src/blank-x.env' && grep -qx -- --port <<< \"\$argv\" && ! grep -q unbound '$T/blank.out' && '$PV' snippet blank-x >/dev/null 2>&1"
"$PV" remove blank-x > /dev/null 2>&1
cp "$ms/main.tex" "$ms/-draft.tex"
"$PV" add dash-x --manuscript "$ms" --main -draft.tex --no-start > "$T/dash.out" 2>&1
argv=$(LIMN_PRINT_ARGV=1 "$PV" run dash-x 2>> "$T/dash.out")
rc=$?
chk "run gives a main file that begins with a dash in one word with --main" \
    "[[ $rc -eq 0 ]] && grep -qxF -- '--main=-draft.tex' <<< \"\$argv\""
"$PV" remove dash-x > /dev/null 2>&1
rm -f "$ms/-draft.tex"
# A port an older limn took: the server reads it as a decimal number, and so does every command.
cp "$T/src/paper-b.env" "$T/paper-b.env"
sed -e 's/^TS_PORT=.*/TS_PORT=021900/' "$T/paper-b.env" > "$T/src/paper-b.env"
printf 'PORT=022000\n' >> "$T/src/paper-b.env"
argv=$(LIMN_PRINT_ARGV=1 "$PV" run paper-b 2> "$T/run.err")
rc=$?
chk "run takes a port written with a leading zero as the server reads it" "[[ $rc -eq 0 ]] && grep -A1 -x -- --port <<< \"\$argv\" | has -x 22000"
chk "...and so do the tailnet address and the port reservation" \
    "'$PV' url paper-b | has -F ':21900/' && ! '$PV' add paper-z --manuscript '$ms' --port 22000 --no-start >/dev/null 2>&1"
cp "$T/paper-b.env" "$T/src/paper-b.env"
printf 'PORT=18109\n' >> "$T/src/paper-b.env"

echo "── 4. list·url ──"
lst=$("$PV" list 2>&1)
chk "list shows both instances and labels" "grep -qE '^paper-a +Paper A +18108 +18008' <<< \"\$lst\" && grep -qE '^paper-b +paper-b +18109 +18009' <<< \"\$lst\""
chk "url prints the tailnet address" "[[ \$('$PV' url paper-a) == 'https://box.tail0000.ts.net:18008/' ]]"

for args in "list paper-a" "ls --json" "status paper-a paper-b" "url paper-a paper-b" "snippet paper-a paper-b" \
    "doc list paper-a paper-b"; do
    # shellcheck disable=SC2086 # the words of a command line
    out=$("$PV" $args 2>&1)
    rc=$?
    chk "limn $args is refused, not answered as if the last word were not there" \
        "[[ $rc -eq 2 && \"\$out\" == 'limn: unknown argument: ${args##* }' ]]"
done

echo "── 4z. a manuscript folder that was renamed ──"
mkdir -p "$T/old-name" && printf '\\documentclass{article}\n' > "$T/old-name/main.tex"
"$PV" add moved-t --manuscript "$T/old-name" --main main.tex --port 18397 --ts-port 18297 --no-start > /dev/null 2>&1
mv "$T/old-name" "$T/new-name"
for command in "start moved-t --no-serve" "run moved-t"; do
    : > "$STUB_LOG"
    # shellcheck disable=SC2086 # the words of a command line
    out=$(ends_in 20 "$PV" $command 2>&1)
    rc=$?
    chk "$command says at once that the folder is gone, and which line of which file names it" \
        "[[ $rc -eq 1 ]] && grep -qF 'after MANUSCRIPT in $T/' <<< \"\$out\" && grep -qF 'moved-t.env' <<< \"\$out\" && ! grep -q enable '$STUB_LOG'"
done
out=$("$PV" remove moved-t 2>&1)
chk "remove says with which option its pins come back" "grep -qE -- '--state-dir .*/moved-t' <<< \"\$out\""

echo "── 5. remove ──"
# fake paper-b's tailnet port as used by someone else → remove must not take it down.
"$PY" -c 'import json,sys
d=json.load(open(sys.argv[1])); d["TCP"]["18009"]={"HTTPS":True}
d["Web"]["box.tail0000.ts.net:18009"]={"Handlers":{"/":{"Proxy":"http://127.0.0.1:7777"}}}
json.dump(d,open(sys.argv[1],"w"))' "$STUB_SERVE"
mkdir -p "$T/data/paper-b" && echo keep > "$T/data/paper-b/pins.jsonl"
: > "$STUB_LOG"
out=$("$PV" remove paper-b 2>&1)
chk "disables the unit with --now" "grep -q 'disable --now limn@paper-b.service' '$STUB_LOG'"
chk "does not take down someone else's serve entry" "! grep -q 'serve --https=18009 off' '$STUB_LOG' && grep -q '7777' '$STUB_SERVE'"
chk "the config source and link both disappear" "[[ ! -e '$T/src/paper-b.env' && ! -L '$T/config/paper-b.env' ]]"
chk "remove frees the ports (a new add may take them)" "! grep -q '^PORT=' '$T/src/paper-b.env' 2>/dev/null"
chk "leaves the state dir behind" "[[ \$(cat '$T/data/paper-b/pins.jsonl') == keep ]] && grep -q 'was not deleted' <<< \"\$out\""
# paper-a has our own pair set → remove must take it down.
"$PY" -c 'import json,sys
d=json.load(open(sys.argv[1])); d["TCP"]["18008"]={"HTTPS":True}
d["Web"]["box.tail0000.ts.net:18008"]={"Handlers":{"/":{"Proxy":"http://127.0.0.1:18108"}}}
json.dump(d,open(sys.argv[1],"w"))' "$STUB_SERVE"
"$PV" remove paper-a > /dev/null 2>&1
chk "takes down our own serve entry" "grep -q 'serve --https=18008 off' '$STUB_LOG' && ! grep -q '18108' '$STUB_SERVE'"
chk "funnel was never called" "! grep -q funnel '$STUB_LOG'"

# A link written by hand or by a dotfiles tool may name its source relative to the config folder, wherever limn is run.
mkdir -p "$T/dots"
"$PV" add rel-t --manuscript "$ms" --port 19141 --ts-port 19041 --no-start > /dev/null 2>&1
mv "$T/src/rel-t.env" "$T/dots/rel-t.env"
ln -sfn ../dots/rel-t.env "$T/config/rel-t.env"
mkdir -p "$T/elsewhere/dots" "$T/elsewhere/cwd"
echo keep > "$T/elsewhere/dots/rel-t.env"
(cd "$T/elsewhere/cwd" && "$PV" remove rel-t > "$T/rel.out" 2>&1)
chk "remove deletes the source a relative config link names, not a file of that name near the current folder" \
    "[[ ! -e '$T/dots/rel-t.env' && ! -L '$T/config/rel-t.env' && \$(cat '$T/elsewhere/dots/rel-t.env') == keep ]]"

echo "── 5b. stop and remove when systemd does not stop the unit ──"
"$PV" add off-t --manuscript "$ms" --port 19140 --ts-port 19040 --no-start > /dev/null 2>&1
out=$("$PV" stop no-such 2>&1)
rc=$?
chk "stop of a name that has no config and no running unit says so" "[[ $rc -eq 1 ]] && grep -q 'no config found: no-such' <<< \"\$out\""
out=$(STUB_ACTIVE=limn@no-such.service "$PV" stop no-such 2>&1)
rc=$?
chk "...but a unit that still runs without a config can be stopped" "[[ $rc -eq 0 ]] && grep -q 'limn@no-such.service stopped' <<< \"\$out\""
for state in activating deactivating reloading; do
    out=$(STUB_ACTIVE=limn@no-such.service STUB_STATE_NAME=$state "$PV" stop no-such 2>&1)
    rc=$?
    chk "...as can one that is $state" "[[ $rc -eq 0 ]] && grep -q 'limn@no-such.service stopped' <<< \"\$out\""
done
: > "$STUB_LOG"
out=$(STUB_ENABLED=limn@no-such.service "$PV" stop no-such 2>&1)
rc=$?
chk "...and one that does not run but starts at login" "[[ $rc -eq 0 ]] && grep -q 'disable --now limn@no-such.service' '$STUB_LOG'"
out=$(STUB_DISABLE_FAILS=1 "$PV" stop off-t 2>&1)
rc=$?
chk "stop succeeds when disable fails and nothing runs (no unit file is installed yet)" "[[ $rc -eq 0 ]] && grep -q 'stopped and disabled' <<< \"\$out\""
out=$(STUB_DISABLE_FAILS=1 STUB_ACTIVE=limn@off-t.service "$PV" stop off-t 2>&1)
rc=$?
chk "stop fails when the unit goes on running" "[[ $rc -eq 1 ]] && grep -q 'limn@off-t.service is still active' <<< \"\$out\" && ! grep -q 'stopped and disabled' <<< \"\$out\""
out=$(STUB_DISABLE_FAILS=1 STUB_ACTIVE=limn@off-t.service "$PV" remove off-t 2>&1)
rc=$?
chk "remove of an instance that goes on running fails and keeps its config and ports" \
    "[[ $rc -eq 1 && -f '$T/src/off-t.env' && -L '$T/config/off-t.env' ]] && grep -q 'limn@off-t.service is still active' <<< \"\$out\" && ! grep -q 'freed the port' <<< \"\$out\""
# Its unit file was deleted by hand, or the unit folder cannot be written: disable fails, and with it goes its --now.
out=$(STUB_DISABLE_FAILS=1 STUB_STOPS=1 STUB_ACTIVE=limn@off-t.service "$PV" stop off-t 2>&1)
rc=$?
chk "a unit that disable leaves running is told to stop" "[[ $rc -eq 0 ]] && grep -q 'limn@off-t.service stopped' <<< \"\$out\""
rm -f "$T"/stub-state/stopped.*
out=$(STUB_DISABLE_FAILS=1 STUB_STOPS=1 STUB_ACTIVE=limn@off-t.service STUB_ENABLED=limn@off-t.service "$PV" stop off-t 2>&1)
rc=$?
chk "...and stop fails, and says so, when it is stopped but starts again at the next login" \
    "[[ $rc -eq 1 ]] && grep -q 'limn@off-t.service is stopped, but .* starts again' <<< \"\$out\" && ! grep -q 'stopped and disabled' <<< \"\$out\""
rm -f "$T"/stub-state/stopped.*
out=$(STUB_DISABLE_FAILS=1 STUB_STOPS=1 STUB_ACTIVE=limn@off-t.service STUB_ENABLED=limn@off-t.service "$PV" remove off-t 2>&1)
rc=$?
chk "...which does not keep remove from deleting it: without its config the unit does not start" \
    "[[ $rc -eq 0 && ! -e '$T/src/off-t.env' ]] && grep -q 'warning: limn@off-t.service is stopped, but' <<< \"\$out\""
rm -f "$T"/stub-state/stopped.*
"$PV" add off-t --manuscript "$ms" --port 19140 --ts-port 19040 --no-start > /dev/null 2>&1
for args in "remove off-t --dry-run" "remove off-t other" "stop off-t other"; do
    : > "$STUB_LOG"
    # shellcheck disable=SC2086 # the words of a command line
    out=$("$PV" $args 2>&1)
    rc=$?
    chk "limn $args is refused before anything is stopped or removed" \
        "[[ $rc -eq 2 && \"\$out\" == 'limn: unknown argument: ${args##* }' && -f '$T/src/off-t.env' ]] && ! grep -q disable '$STUB_LOG'"
done
# The folder of the config cannot be written: the file that reserves the ports is still there.
chmod u-w "$T/src"
out=$("$PV" remove off-t 2>&1)
rc=$?
chmod u+w "$T/src"
chk "remove fails and names the config that it cannot delete, instead of saying that its ports are free" \
    "[[ $rc -eq 1 && -f '$T/src/off-t.env' ]] && grep -qF 'could not delete $T/src/off-t.env' <<< \"\$out\" && ! grep -q 'freed the port' <<< \"\$out\""
chk "...and finishes when it is run again after that" \
    "'$PV' remove off-t > /dev/null 2>&1 && [[ ! -e '$T/src/off-t.env' && ! -L '$T/config/off-t.env' ]]"
"$PV" add off-t --manuscript "$ms" --port 19140 --ts-port 19040 --no-start > /dev/null 2>&1
# The instance is gone once limn reads no config of it, also when a file of it is left behind.
"$PV" remove off-t > /dev/null 2>&1
mkdir -p "$T/repo"
"$PV" add off-t --manuscript "$ms" --port 19140 --ts-port 19040 --no-start > /dev/null 2>&1
mv "$T/src/off-t.env" "$T/repo/off-t.env"
ln -sfn "$T/repo/off-t.env" "$T/config/off-t.env"
chmod u-w "$T/repo"
out=$("$PV" remove off-t 2>&1)
rc=$?
chmod u+w "$T/repo"
chk "remove succeeds when only the file that the config was a link to stays, and names it" \
    "[[ $rc -eq 0 && ! -L '$T/config/off-t.env' && -f '$T/repo/off-t.env' ]] && grep -qF 'warning: could not delete $T/repo/off-t.env' <<< \"\$out\" && grep -q 'freed the port' <<< \"\$out\" && ! grep -q 'still there' <<< \"\$out\""
for lock in kept missing; do
    "$PV" add off-t --manuscript "$ms" --port 19140 --ts-port 19040 --no-start > /dev/null 2>&1
    [[ $lock == kept ]] || rm -f "$T/config/.lock"
    chmod u-w "$T/config"
    out=$("$PV" remove off-t 2>&1)
    rc=$?
    chmod u+w "$T/config"
    chk "...and when only its link stays, in a config folder that cannot be written (lock file $lock)" \
        "[[ $rc -eq 0 && ! -e '$T/src/off-t.env' && -L '$T/config/off-t.env' ]] && grep -qF 'warning: could not delete $T/config/off-t.env' <<< \"\$out\" && grep -q 'freed the port' <<< \"\$out\""
    rm -f "$T/config/off-t.env"
done
"$PV" add off-t --manuscript "$ms" --port 19140 --ts-port 19040 --no-start > /dev/null 2>&1
# systemctl without an answer, as over an SSH login that has no user manager.
mkdir -p "$T/nobus"
printf '#!/bin/sh\necho "Failed to connect to bus" >&2\nexit 1\n' > "$T/nobus/systemctl"
chmod +x "$T/nobus/systemctl"
out=$(PATH="$T/nobus:$PATH" "$PV" stop off-t 2>&1)
rc=$?
chk "stop fails when systemd does not answer" "[[ $rc -eq 1 ]] && grep -q 'does not say whether limn@off-t.service stopped' <<< \"\$out\""
out=$(PATH="$T/nobus:$PATH" "$PV" remove off-t 2>&1)
rc=$?
chk "remove goes on then, with a warning in place of 'stopped'" \
    "[[ $rc -eq 0 && ! -e '$T/src/off-t.env' ]] && grep -q 'warning: .*does not say whether limn@off-t.service stopped' <<< \"\$out\" && ! grep -q 'stopped and disabled' <<< \"\$out\""

# tailscaled is not running: its entries come back with it, so nothing may be said about them.
mkdir -p "$T/notailscaled"
printf '#!/bin/sh\necho "failed to connect to local tailscaled" >&2\nexit 1\n' > "$T/notailscaled/tailscale"
chmod +x "$T/notailscaled/tailscale"
"$PV" add off-t --manuscript "$ms" --port 19140 --ts-port 19040 --no-start > /dev/null 2>&1
chk "status says that no tailnet entry leads to the instance" "'$PV' status off-t | has -F '(serve: none)'"
chk "...but not when tailscale does not answer, or not in time" \
    "PATH='$T/notailscaled:$PATH' '$PV' status off-t 2>/dev/null | has -F '(serve: unknown, tailscale does not answer)' && STUB_TS_HANG=1 ends_in 25 '$PV' status off-t 2>/dev/null | has -F '(serve: unknown'"
mkdir -p "$T/data/off-t"
chk "status says nothing below the state folder when nothing is wrong with it" \
    "'$PV' status off-t 2>&1 | grep -A1 '^  state ' | tail -1 | has -v '!'"
printf '7' > "$T/data/off-t/pins.seq"
printf '{' > "$T/data/off-t/people.json"
out=$("$PV" status off-t 2>&1)
chk "status says that the pins are gone and that a file of the roles is damaged" \
    "grep -q '! .*pins.jsonl holds no pin' <<< \"\$out\" && grep -q 'put pins.jsonl back from a backup' <<< \"\$out\" && grep -q '! .*people.json' <<< \"\$out\""
chk "...and goes on to the lines after it" "grep -q '^  config ' <<< \"\$out\""

# A loss of power right after a change must not leave an empty config: its bytes are on the disk before it gets its name.
mkdir -p "$T/syncs"
cat > "$T/syncs/sync" << STUB
#!/usr/bin/env bash
[[ "\$1" != *.new.* ]] || { [[ -z "\${STUB_SYNC_FAILS:-}" ]] || exit 1; grep -h ^MANUSCRIPT "\$1" >> "$T/synced"; }
exit 0
STUB
chmod +x "$T/syncs/sync"
mkdir -p "$T/ms-sync"
printf '# Notes\n' > "$T/ms-sync/notes.md"
sync_add() { PATH="$T/syncs:$PATH" "$PV" add on-disk --manuscript "$T/ms-sync" --doc notes=Notes:notes.md --port 19141 --ts-port 19041 --no-start; }
(export STUB_SYNC_FAILS=1; sync_add) > /dev/null 2>&1
rc=$?
chk "a config that cannot be written to the disk is refused and leaves no part of itself" \
    "[[ $rc -ne 0 && ! -e '$T/src/on-disk.env' ]] && ! ls -A '$T/src/' | has -F '.new.'"
sync_add > /dev/null 2>&1
chk "a config is on the disk before it gets its name" "[[ -e '$T/src/on-disk.env' ]] && grep -q '^MANUSCRIPT' '$T/synced'"
"$PV" remove on-disk > /dev/null 2>&1
out=$(PATH="$T/notailscaled:$PATH" "$PV" remove off-t 2>&1)
rc=$?
chk "remove warns that the tailnet entry may still be there when tailscale does not answer" \
    "[[ $rc -eq 0 && ! -e '$T/src/off-t.env' ]] && grep -q 'warning: .*tailscale serve --https=19040 off' <<< \"\$out\" && ! grep -q 'not set' <<< \"\$out\""
chk "...and that only the tailscale operator can take it down" "grep -q 'only the tailscale operator' <<< \"\$out\" && ! grep -q sudo <<< \"\$out\""
chk "...and says nothing of a token file when there is none" "! grep -q token <<< \"\$out\""
"$PV" add off-t --manuscript "$ms" --port 19140 --ts-port 19040 --no-start > /dev/null 2>&1
out=$(STUB_TS_HANG=1 ends_in 25 "$PV" remove off-t 2>&1)
rc=$?
chk "...and does not wait for a tailscaled that never answers" \
    "[[ $rc -eq 0 && ! -e '$T/src/off-t.env' ]] && grep -q 'warning: .*tailscale serve --https=19040 off' <<< \"\$out\""
# tailscaled stops answering while remove asks it: STUB_TS_HANGS_AT names the call from which on it does.
mkdir -p "$T/stalls"
cat > "$T/stalls/tailscale" << STUB
#!/usr/bin/env bash
[[ "\$*" != \$STUB_TS_HANGS_AT ]] || : > "$T/stalled"
[[ ! -e "$T/stalled" ]] || exec sleep 60
exec "$T/bin/tailscale" "\$@"
STUB
# timeout: the time limits of limn, cut to two seconds.
printf '#!/bin/sh\nshift\nexec %s 2 "$@"\n' "$(command -v timeout || command -v gtimeout || echo false)" > "$T/stalls/timeout"
chmod +x "$T/stalls/tailscale" "$T/stalls/timeout"
if command -v timeout > /dev/null 2>&1 || command -v gtimeout > /dev/null 2>&1; then
    "$PV" add off-t --manuscript "$ms" --port 19140 --ts-port 19040 --no-start > /dev/null 2>&1
    tailscale serve --bg --https=19040 http://127.0.0.1:19140 > /dev/null
    out=$(PATH="$T/stalls:$PATH" STUB_TS_HANGS_AT='serve --https=19040 off' ends_in 25 "$PV" remove off-t 2>&1)
    rc=$?
    rm -f "$T/stalled"
    chk "...nor for one that stops answering when it is to take the entry down, which it does not call unset then" \
        "[[ $rc -eq 0 && ! -e '$T/src/off-t.env' ]] && grep -q 'warning: failed to unserve(:19040)' <<< \"\$out\" && ! grep -q '19040 unset' <<< \"\$out\""
    tailscale serve --https=19040 off
fi
printf '#!/bin/sh\n' > "$T/helper"
chmod +x "$T/helper"
printf 'limn_x\n' > "$T/config/off-t.token"
"$PV" add off-t --manuscript "$ms" --port 19140 --ts-port 19040 --no-start > /dev/null 2>&1
out=$(PATH="$T/notailscaled:$PATH" LIMN_TAILNET_HELPER="$T/helper" "$PV" remove off-t 2>&1)
chk "...or, where limn-tailnet is installed, how another account does" "grep -qF 'sudo $T/helper off 19040 19140' <<< \"\$out\""
chk "remove names the token file it leaves behind" \
    "[[ -f '$T/config/off-t.token' ]] && grep -qF 'token file was not deleted: $T/config/off-t.token' <<< \"\$out\""
rm "$T/config/off-t.token"
for auth in local trusted-proxy; do
    "$PV" add off-t --manuscript "$ms" --port 19140 --ts-port 19040 --auth $auth --no-serve --no-start > /dev/null 2>&1
    out=$(PATH="$T/notailscaled:$PATH" "$PV" remove off-t 2>&1)
    rc=$?
    chk "...and says nothing of it for AUTH=$auth, which limn never publishes" \
        "[[ $rc -eq 0 && ! -e '$T/src/off-t.env' ]] && ! grep -q tailscale <<< \"\$out\""
done

echo "── 6. update: reinstall through uv tool, restart running instances ──"
: > "$STUB_LOG"
out=$("$PV" update --ref v9.9.9 --dry-run 2>&1)
chk "update --dry-run shows the uv command" "grep -qF 'uv tool install --force git+ssh://git@example.invalid/limn@v9.9.9' <<< \"\$out\""
chk "update --dry-run shows the rollback command" "grep -qE 'limn update --ref v[0-9]' <<< \"\$out\""
out=$(env -u LIMN_REPO "$PV" update --ref v9.9.9 --dry-run 2>&1)
chk "update defaults to the public https source" "grep -qF 'uv tool install --force git+https://github.com/dartworklabs/limn@v9.9.9' <<< \"\$out\""
chk "update --dry-run installs nothing" "! grep -q '^uv ' '$STUB_LOG'"
git init -q "$T/tags"
git -C "$T/tags" -c user.name=t -c user.email=t@example.com commit -q --allow-empty -m x
newest() { LIMN_REPO="git+file://$T/tags" "$PV" update --dry-run 2>&1 | sed -n 's/^(dry-run) install: .*@//p'; }
for pair in "v9.9.9 v9.9.9" "v9.10.0-rc2 v9.10.0-rc2" "v9.10.0-rc10 v9.10.0-rc10" "v9.10.0 v9.10.0" "v9.9.10 v9.10.0" \
    "v9.11.0rc1 v9.11.0rc1" "v9.11.0 v9.11.0"; do
    git -C "$T/tags" tag "${pair% *}"
    chk "update takes the highest tag, a release before its candidates: ${pair#* } once ${pair% *} is there" "[[ \$(newest) == '${pair#* }' ]]"
done
# An install under another Python version puts the package, and with it the unit template, in another folder.
mkdir -p "$T/oldpkg" "$T/uvmove"
cp "$ROOT/src/limn/administration/systemd/limn@.service" "$T/oldpkg/limn@.service"
# shellcheck disable=SC2016 # the stand-in's own $1 and $2
printf '#!/bin/sh\n[ "$1 $2" != "tool install" ] || rm -r "%s"\n' "$T/oldpkg" > "$T/uvmove/uv"
chmod +x "$T/uvmove/uv"
mkdir -p "$LIMN_USER_UNIT_DIR"
printf '# limn:generated by an older version\n' > "$LIMN_USER_UNIT_DIR/limn@.service"
out=$(LIMN_UV="$T/uvmove/uv" LIMN_UNIT_TEMPLATE="$T/oldpkg/limn@.service" "$PV" update --ref v9.9.9 2>&1)
rc=$?
chk "update refreshes the unit when the package moved to another folder" \
    "[[ $rc -eq 0 ]] && grep -q '^ExecStart=' '$LIMN_USER_UNIT_DIR/limn@.service'"
rm -f "$LIMN_USER_UNIT_DIR/limn@.service"
ver=$("$PV" version)
out=$("$PV" update --ref "v${ver#limn }" 2>&1)
chk "update to the installed tag is a no-op" "grep -q '$(printf '%s' "${ver#limn }")' <<< \"\$out\" && ! grep -q '^uv ' '$STUB_LOG'"
out=$("$PV" update --ref v9.9.9 --no-restart 2>&1)
chk "update runs uv tool install --force <repo>@<ref>" "grep -qx 'uv tool install --force git+ssh://git@example.invalid/limn@v9.9.9' '$STUB_LOG'"
chk "update --from <spec> installs that source" "'$PV' update --from '$ROOT' --no-restart >/dev/null 2>&1 && grep -qx 'uv tool install --force $ROOT' '$STUB_LOG'"
chk "update refuses --ref with --from" "! '$PV' update --ref v1 --from x >/dev/null 2>&1"
STUB_UV_RC=1 "$PV" update --ref v9.9.8 --no-restart > /dev/null 2> "$T/upd.err"
chk "a failed install stops with an error" "[[ \$? -ne 0 ]] || grep -q . '$T/upd.err'"
# A limn from pip is not the one that uv tool would install: the servers would go on with the old package.
site="$T/pipenv/lib/python3.12/site-packages"
mkdir -p "$site/limn"
for part in "$ROOT"/src/limn/*; do
    case "$part" in */vendor | */__pycache__) ;; *) cp -R "$part" "$site/limn/" ;; esac
done
piplimn() { PYTHONPATH="$site" "$PY" -m limn "$@"; }
: > "$STUB_LOG"
out=$(cd / && piplimn update --ref v9.9.9 2>&1)
rc=$?
chk "update of a limn that uv tool did not install installs nothing and says how to update it" \
    "[[ $rc -eq 1 ]] && grep -q \"not installed with uv tool .*-m pip install --upgrade '.*@v9.9.9'\" <<< \"\$out\" && ! grep -q '^uv ' '$STUB_LOG'"
: > "$T/pipenv/uv-receipt.toml"
out=$(cd / && piplimn update --ref v9.9.9 --no-restart 2>&1)
rc=$?
chk "...and one in an environment of uv tool goes on" "[[ $rc -eq 0 ]] && grep -q '^uv tool install --force .*@v9.9.9' '$STUB_LOG'"
rm -rf "$T/pipenv"
# uv refuses to install over the metadata that a cut-off installation left, after it has taken the limn command away.
mkdir -p "$T/cutoff/tools/dartwork-limn/lib/python3.12/site-packages/dartwork_limn-0.5.0.dist-info"
cat > "$T/cutoff/uv" << 'STUB'
#!/bin/sh
root=${0%/*}
[ "$1 $2" = "tool dir" ] && { echo "$root/tools"; exit 0; }
[ -z "$(find "$root/tools" -name '*.dist-info')" ] || { echo "error: failed to open file RECORD" >&2; exit 2; }
STUB
chmod +x "$T/cutoff/uv"
out=$(LIMN_UV="$T/cutoff/uv" "$PV" update --ref v9.9.9 --no-restart 2>&1)
rc=$?
chk "update goes on after one that was cut off, and says so" \
    "[[ $rc -eq 0 ]] && grep -q 'warning: an earlier update was cut off' <<< \"\$out\""
printf '#!/bin/sh\nexit 1\n' > "$T/cutoff/limn"
chmod +x "$T/cutoff/limn"
out=$(LIMN_BIN="$T/cutoff/limn" STUB_UV_RC=1 "$PV" update --ref v9.9.8 --no-restart 2>&1)
rc=$?
chk "a failed install that leaves no limn command says so, and how to install it again" \
    "[[ $rc -eq 1 ]] && grep -q 'does not run now.*uv tool uninstall dartwork-limn; .*uv tool install --force .*@v9.9.8' <<< \"\$out\" && ! grep -q 'staying on' <<< \"\$out\""
chk "update never touches state dirs" "[[ \$(cat '$T/data/paper-a/pins.jsonl' 2>/dev/null || echo keep) == keep ]]"

rm -f "$LIMN_USER_UNIT_DIR/limn@.service"
# systemd does not read the unit again: a restart would go on with the old one, and the next update writes no unit.
mkdir -p "$T/noreload"
printf '#!/bin/sh\ncase " $* " in *" daemon-reload "*) echo "Failed to reload daemon: Connection timed out" >&2; exit 1 ;; esac\nexec "%s" "$@"\n' \
    "$T/bin/systemctl" > "$T/noreload/systemctl"
chmod +x "$T/noreload/systemctl"
out=$(PATH="$T/noreload:$PATH" "$PV" update --ref v9.9.9 --no-restart 2>&1)
chk "update says what to run when systemd does not take in the new unit" \
    "grep -q 'warning: .*systemctl --user daemon-reload' <<< \"\$out\""
# A git or uv that fetches with a password may start a daemon that keeps it for minutes (git credential-cache).
mkdir -p "$T/keeps"
for tool in git uv; do
    printf '#!/usr/bin/env bash\nsleep 60 > /dev/null 2>&1 < /dev/null &\necho $! >> "%s"\necho "x refs/tags/v9.9.9"\n' "$T/keepers" > "$T/keeps/$tool"
done
chmod +x "$T/keeps/git" "$T/keeps/uv"
for args in "" "--ref v9.9.8"; do
    # shellcheck disable=SC2086 # the words of a command line
    out=$(PATH="$T/keeps:$PATH" LIMN_UV="$T/keeps/uv" "$PV" update $args --no-restart 2>&1)
    rc=$?
    chk "update $args goes on while a daemon of the last one's git or uv still runs" \
        "[[ $rc -eq 0 ]] && grep -q 'installing:' <<< \"\$out\" && ! grep -q 'another Limn update' <<< \"\$out\""
done
while IFS= read -r pid; do kill "$pid"; done < "$T/keepers"

echo "── 6b. update: the exit status says whether the instances came back ──"
# Three instances that were running before the update. run_upd runs `update --ref v9.9.9` with KEY=value stub settings and the
# curl stub first on PATH: STUB_ACTIVE (units that were active), STUB_RESTART_FAIL, STUB_DIES_ON_RESTART, STUB_HTTP_<port>
# (the code the readiness check gets; none set = 000 = nothing answers, which LIMN_WAIT=1 gives up on after a second).
for u in a b c; do
    port=$((19130 + $(printf '%d' "'$u") - 96)) # 19131, 19132, 19133
    "$PV" add "upd-$u" --manuscript "$ms" --port "$port" --ts-port "$((port - 100))" --no-serve --no-start > /dev/null 2>&1
done
UA=limn@upd-a.service UB=limn@upd-b.service UC=limn@upd-c.service
ALL="$UA $UB $UC"
run_upd() { env PATH="$T/curlstub:$PATH" "$@" "$PV" update --ref v9.9.9; }
restarted() { grep -c "^systemctl --user restart $1\$" "$STUB_LOG"; } # how many times the stubbed systemctl restarted a unit
rm -f "$T"/stub-state/dead.*

: > "$STUB_LOG"
out=$(run_upd STUB_ACTIVE="$ALL" STUB_HTTP_19131=200 STUB_HTTP_19132=200 STUB_HTTP_19133=200 2>&1)
rc=$?
chk "update exits 0 when every running instance came back with 200" "[[ $rc -eq 0 ]] && grep -q 'upd-a restarted → 200' <<< \"\$out\" && grep -q 'upd-c restarted → 200' <<< \"\$out\" && ! grep -q 'did not come back' <<< \"\$out\""

: > "$STUB_LOG"
out=$(run_upd STUB_ACTIVE="$ALL" STUB_RESTART_FAIL="$UA" STUB_HTTP_19131=200 STUB_HTTP_19132=200 STUB_HTTP_19133=200 2>&1)
rc=$?
chk "a failed restart makes update exit 3" "[[ $rc -eq 3 ]]"
chk "...after the other instances were restarted and checked" "[[ \$(restarted $UA) -eq 1 && \$(restarted $UB) -eq 1 && \$(restarted $UC) -eq 1 ]] && grep -q 'upd-b restarted → 200' <<< \"\$out\" && grep -q 'upd-c restarted → 200' <<< \"\$out\""
chk "...and one line names the instance that failed, and why" "[[ \$(grep -c 'did not come back' <<< \"\$out\") -eq 1 ]] && grep -qF '1 of 3 running instance(s) did not come back: upd-a (restart failed)' <<< \"\$out\""

: > "$STUB_LOG"
out=$(run_upd STUB_ACTIVE="$ALL" STUB_HTTP_19131=200 STUB_HTTP_19132=200 2>&1)
rc=$?
chk "an instance that does not answer 200 in time makes update exit 3" "[[ $rc -eq 3 ]] && grep -qF 'upd-c (not responding)' <<< \"\$out\" && ! grep -qF 'upd-a (' <<< \"\$out\" && ! grep -qF 'upd-b (' <<< \"\$out\""

: > "$STUB_LOG"
out=$(run_upd STUB_ACTIVE="$ALL" STUB_DIES_ON_RESTART="$UB" STUB_HTTP_19131=200 STUB_HTTP_19133=200 2>&1)
rc=$?
chk "a unit that fails after its restart makes update exit 3, and the instances after it are still handled" "[[ $rc -eq 3 ]] && grep -qF '1 of 3 running instance(s) did not come back: upd-b (unit failed)' <<< \"\$out\" && grep -q 'upd-c restarted → 200' <<< \"\$out\""
rm -f "$T"/stub-state/dead.*

: > "$STUB_LOG"
out=$(run_upd STUB_ACTIVE="$ALL" STUB_RESTART_FAIL="$UA" STUB_HTTP_19132=000 STUB_HTTP_19133=200 2>&1)
rc=$?
chk "two failures are both named in the one line" "[[ $rc -eq 3 ]] && grep -qF '2 of 3 running instance(s) did not come back: upd-a (restart failed), upd-b (not responding)' <<< \"\$out\""

: > "$STUB_LOG"
out=$(run_upd STUB_ACTIVE="$ALL" STUB_HTTP_19131=200 STUB_HTTP_19132=401 STUB_HTTP_19133=200 2>&1)
rc=$?
chk "a 401 from the readiness check is a warning: update exits 0" "[[ $rc -eq 0 ]] && grep -q 'upd-b restarted → 401' <<< \"\$out\" && ! grep -q 'did not come back' <<< \"\$out\""

: > "$STUB_LOG"
out=$(run_upd STUB_ACTIVE="$ALL" STUB_RESTART_FAIL="$UC" STUB_HTTP_19131=200 STUB_HTTP_19132=401 2>&1)
rc=$?
chk "a 401 next to a real failure is not counted in the summary" "[[ $rc -eq 3 ]] && grep -qF '1 of 3 running instance(s) did not come back: upd-c (restart failed)' <<< \"\$out\" && grep -q 'upd-b restarted → 401' <<< \"\$out\""

: > "$STUB_LOG"
out=$(run_upd STUB_ACTIVE="$UB" STUB_HTTP_19132=200 2>&1)
rc=$?
chk "only instances that were running before the update are restarted" "[[ $rc -eq 0 ]] && [[ \$(restarted $UB) -eq 1 && \$(restarted $UA) -eq 0 && \$(restarted $UC) -eq 0 ]]"

: > "$STUB_LOG"
out=$(env PATH="$T/curlstub:$PATH" STUB_ACTIVE="$ALL" STUB_RESTART_FAIL="$ALL" "$PV" update --ref v9.9.9 --no-restart 2>&1)
rc=$?
chk "--no-restart restarts nothing and exits 0" "[[ $rc -eq 0 ]] && ! grep -q ' restart ' '$STUB_LOG' && grep -q '^uv tool install' '$STUB_LOG'"

: > "$STUB_LOG"
out=$(run_upd STUB_ACTIVE="$ALL" STUB_UV_RC=1 2>&1)
rc=$?
chk "a failed install exits 1 and restarts nothing" "[[ $rc -eq 1 ]] && grep -q 'install failed' <<< \"\$out\" && ! grep -q ' restart ' '$STUB_LOG'"

: > "$STUB_LOG"
out=$(env PATH="$T/curlstub:$PATH" STUB_ACTIVE="$ALL" STUB_RESTART_FAIL="$ALL" "$PV" update --ref "v${ver#limn }" 2>&1)
rc=$?
chk "the 'already vX' shortcut exits 0 and neither installs nor restarts, even with running instances" "[[ $rc -eq 0 ]] && grep -q 'already v' <<< \"\$out\" && ! grep -q '^uv ' '$STUB_LOG' && ! grep -q ' restart ' '$STUB_LOG'"

: > "$STUB_LOG"
out=$(run_upd STUB_ACTIVE="$ALL" STUB_HTTP_19131=200 STUB_HTTP_19132=200 STUB_HTTP_19133=200 STUB_RUNS_19131=0.1.9 STUB_RUNS_19132= 2>&1)
rc=$?
chk "a 200 of another server or program on the port is no instance that came back" \
    "[[ $rc -eq 3 ]] && grep -qF '2 of 3 running instance(s) did not come back: upd-a (port answered by another), upd-b (port answered by another)' <<< \"\$out\" && grep -q 'upd-a: port 19131 is answered by limn 0.1.9' <<< \"\$out\" && grep -q 'upd-c restarted → 200' <<< \"\$out\""

: > "$STUB_LOG"
out=$(run_upd STUB_ACTIVE="$ALL" STUB_STATE_NAME=activating 2>&1)
rc=$?
chk "an instance that systemd starts again and again is named, not passed over as not running" \
    "[[ $rc -eq 0 ]] && grep -q 'warning: upd-b did not stay up before the update .* limn status upd-b' <<< \"\$out\""

# A release that installs and does not serve. This uv makes an environment apart, whose limn knows `version` and nothing else.
mkdir -p "$T/trial"
cat > "$T/trial/uv" << 'STUB'
#!/bin/sh
echo "uv $*" >> "$STUB_LOG"
case "$1 $2" in
    "venv "*) for d; do :; done; mkdir -p "$d/bin" ;;
    "pip install") printf '#!/bin/sh\n[ "$1" = version ] && { echo limn 9.9.9; exit; }\necho "no such module" >&2\nexit 1\n' > "${4%/*}/limn"; chmod +x "${4%/*}/limn" ;;
esac
STUB
chmod +x "$T/trial/uv"
: > "$STUB_LOG"
out=$(run_upd STUB_ACTIVE="$ALL" LIMN_UV="$T/trial/uv" 2>&1)
rc=$?
chk "a release whose server does not start is not installed, and no server is restarted" \
    "[[ $rc -eq 1 ]] && grep -q 'does not work here: its server ends at once: no such module' <<< \"\$out\" && grep -q 'nothing was installed' <<< \"\$out\" && ! grep -qE '^uv tool install| restart ' '$STUB_LOG'"
: > "$STUB_LOG"
out=$(run_upd LIMN_UV="$T/trial/uv" STUB_ACTIVE="" 2>&1)
chk "...as is one that nobody runs an instance on" "! grep -q '^uv tool install' '$STUB_LOG'"
out=$(env PATH="$T/curlstub:$PATH" LIMN_UV="$T/trial/uv" "$PV" update --ref v9.9.9 --force --no-restart 2>&1)
rc=$?
chk "...and --force installs it all the same" "[[ $rc -eq 0 ]] && grep -q 'does not work here' <<< \"\$out\" && grep -q '^uv tool install' '$STUB_LOG'"

# Whoever ends the trial does not want the installation that follows it.
# shellcheck disable=SC2016 # the stand-in's own $1 and $PPID
printf '#!/bin/sh\necho "uv $*" >> "$STUB_LOG"\n[ "$1" != venv ] || { kill -TERM "$PPID"; sleep 1; }\n' > "$T/trial/uv"
: > "$STUB_LOG"
out=$(run_upd STUB_ACTIVE="$ALL" LIMN_UV="$T/trial/uv" 2>&1)
rc=$?
chk "a trial that somebody ends installs nothing" \
    "[[ $rc -eq 1 ]] && grep -q 'nothing was installed' <<< \"\$out\" && ! grep -q '^uv tool install' '$STUB_LOG'"

printf '#!/bin/sh\nexit 1\n' > "$T/trial/limn"
chmod +x "$T/trial/limn"
: > "$STUB_LOG"
out=$(run_upd STUB_ACTIVE="$ALL" LIMN_BIN="$T/trial/limn" 2>&1)
rc=$?
chk "an installed limn that does not run restarts no server, and the way back does without it" \
    "[[ $rc -eq 1 ]] && grep -q 'go back: .*uv tool install --force .*@v${ver#limn }' <<< \"\$out\" && ! grep -q ' restart ' '$STUB_LOG'"

# The connection drops while uv replaces the package.
# shellcheck disable=SC2016 # the stand-in's own $1, $2, $PPID and $@
printf '#!/bin/sh\n[ "$1 $2" != "tool install" ] || kill -HUP "$PPID"\nexec "%s" "$@"\n' "$T/bin/uv" > "$T/trial/uv"
: > "$STUB_LOG"
out=$(run_upd STUB_ACTIVE="$ALL" LIMN_UV="$T/trial/uv" STUB_HTTP_19131=200 STUB_HTTP_19132=200 STUB_HTTP_19133=200 2>&1)
rc=$?
chk "an update whose terminal goes away in the installation still restarts every server" \
    "[[ $rc -eq 0 && \$(restarted $UA) -eq 1 && \$(restarted $UB) -eq 1 && \$(restarted $UC) -eq 1 ]]"

: > "$STUB_LOG"
out=$("$PV" update --help 2>&1)
rc=$?
chk "update --help prints the shortcut, the restart rule and the exit codes, and does nothing" "[[ $rc -eq 0 ]] && grep -q 'already vX' <<< \"\$out\" && grep -q 'active before the install' <<< \"\$out\" && grep -q '^  3  ' <<< \"\$out\" && ! grep -q . '$STUB_LOG'"
# An update that ended before its restarts leaves the servers on the version they run.
mkdir -p "$T/oldserver"
cat > "$T/oldserver/curl" << 'STUB'
#!/bin/sh
for u; do :; done
case "$u" in
    *:19131/api/version) echo '{"name": "Limn", "version": "0.1.9"}' ;;
    *:19132/api/version) echo "{\"name\": \"Limn\", \"version\": \"$STUB_SAME\"}" ;;
    *) exit 7 ;;
esac
STUB
chmod +x "$T/oldserver/curl"
out=$(env PATH="$T/oldserver:$PATH" STUB_SAME="${ver#limn }" STUB_ACTIVE="$ALL" "$PV" update --ref "v${ver#limn }" 2>&1)
rc=$?
chk "'already vX' names a running instance that still runs another version, and only that one" \
    "[[ $rc -eq 0 ]] && grep -q 'warning: upd-a still runs limn 0.1.9 — limn update --force' <<< \"\$out\" && ! grep -q 'upd-[bc]' <<< \"\$out\""

# v0.4.77 does not start with a Typst document.
printf 'MAIN="plan.typ"\n' >> "$T/src/upd-b.env"
: > "$STUB_LOG"
out=$("$PV" update --ref v0.4.77 --no-restart 2>&1)
rc=$?
chk "going back to a version that does not know a document's kind installs nothing and says what to do" \
    "[[ $rc -eq 1 ]] && grep -q 'upd-b: .*plan.typ needs 0.4.78' <<< \"\$out\" && grep -q 'nothing was installed' <<< \"\$out\" && ! grep -q '^uv ' '$STUB_LOG'"
out=$("$PV" update --ref v0.4.77 --dry-run 2>&1)
rc=$?
chk "...--dry-run says it too, and shows the rest" "[[ $rc -eq 0 ]] && grep -q 'plan.typ needs 0.4.78' <<< \"\$out\" && grep -q 'rollback:' <<< \"\$out\""
out=$("$PV" update --ref v0.4.77 --force --no-restart 2>&1)
rc=$?
chk "...and --force goes back anyway" "[[ $rc -eq 0 ]] && grep -q 'plan.typ needs 0.4.78' <<< \"\$out\" && grep -q '^uv tool install --force .*@v0.4.77' '$STUB_LOG'"
for u in a b c; do "$PV" remove "upd-$u" > /dev/null 2>&1; done
chk "the update tests' instances are gone again" "[[ -z \$(ls '$T'/src/upd-*.env 2>/dev/null) ]]"

echo "── 6c. the wait for a server is as long as LIMN_WAIT says ──"
# A server that takes the connection and does not answer: each try then lasts as long as curl waits.
mkdir -p "$T/slowcurl"
printf '#!/bin/sh\necho try >> "%s"\nsleep 3\nprintf 000\nexit 28\n' "$T/tries" > "$T/slowcurl/curl"
chmod +x "$T/slowcurl/curl"
"$PV" add slow-t --manuscript "$ms" --port 19142 --ts-port 19042 --no-start > /dev/null 2>&1
out=$(PATH="$T/slowcurl:$PATH" LIMN_WAIT=3 "$PV" start slow-t --no-serve 2>&1)
chk "a wait of 3 seconds ends after one try of 3 seconds, not after three" \
    "[[ \$(grep -c try '$T/tries') -eq 1 ]] && grep -q 'not 200 yet' <<< \"\$out\""
"$PV" remove slow-t > /dev/null 2>&1

echo "── 7. unit template ──"
U="$ROOT/src/limn/administration/systemd/limn@.service"
chk "the template reads no EnvironmentFile (limn run reads the config)" "! grep -q '^EnvironmentFile' '$U'"
chk "ExecStart is '<limn> run %i'" "grep -qx 'ExecStart=@LIMN_BIN@ run %i' '$U'"
chk "git runs non-interactively inside the unit" "grep -qx 'Environment=GIT_TERMINAL_PROMPT=0' '$U' && grep -q 'BatchMode=yes' '$U'"
chk "Restart=on-failure" "grep -qx 'Restart=on-failure' '$U'"
chk "a start refused by a document claim (status 78) is not restarted into the same refusal" \
    "grep -qx 'RestartPreventExitStatus=78' '$U'"
chk "no 0.0.0.0 and no funnel" "! grep -vE '^#' '$U' | has -E '0\\.0\\.0\\.0|funnel'"
"$PV" add unit-t --manuscript "$ms" --port 19110 --ts-port 19010 --no-start > /dev/null 2>&1
: > "$STUB_LOG"
"$PV" start unit-t --no-serve > "$T/start.out" 2>&1
R="$T/user-units/limn@.service"
chk "start writes the rendered unit" "[[ -f '$R' ]] && grep -q '^# limn:generated' '$R'"
chk "rendered ExecStart points at this limn" "grep -qx 'ExecStart=$T/bin/limn run %i' '$R'"
chk "rendered config dir and PATH" "grep -qx 'ConditionPathExists=$T/config/%i.env' '$R' && grep -qx 'Environment=LIMN_CONFIG_DIR=$T/config' '$R' && grep -qx 'Environment=PATH=/opt/tex/bin:/usr/bin:/bin' '$R'"
chk "start enables and starts limn@unit-t" "grep -q 'enable limn@unit-t.service' '$STUB_LOG' && grep -q 'start limn@unit-t.service' '$STUB_LOG'"
printf 'x\n' > "$T/user-units/limn@.service.foreign"
cp "$T/user-units/limn@.service.foreign" "$R"
chk "a unit file limn did not write is not overwritten" "! '$PV' start unit-t --no-serve >/dev/null 2>&1 && [[ \$(cat '$R') == x ]]"
rm -f "$R" "$T/user-units/limn@.service.foreign"
# A disk that is full, here a file size limit, must not leave an emptied unit: it has no marker, so every later command would
# take it for a file limn did not write. The limit of 1 KiB is less than the unit and more than any <<< of the command, which
# bash before 5.1 hands over in a temporary file.
"$PV" start unit-t --no-serve > /dev/null 2>&1
cp "$R" "$T/unit.before"
out=$(trap '' XFSZ; ulimit -f 1; LIMN_UNIT_PATH="/opt/other/bin:/usr/bin:/bin" "$PV" start unit-t --no-serve 2>&1)
rc=$?
chk "a unit that cannot be written ends the command and keeps the old one" \
    "[[ $rc -eq 1 ]] && grep -qF 'could not write the unit: $R' <<< \"\$out\" && cmp -s '$R' '$T/unit.before'"
out=$(trap '' XFSZ; ulimit -f 0; LIMN_UNIT_PATH="/opt/other/bin:/usr/bin:/bin" "$PV" start unit-t --no-serve 2>&1)
rc=$?
chk "...nor does a disk without any room, which is not taken for a Python that is too old" \
    "[[ $rc -eq 1 ]] && grep -qE 'could not write the unit: |cannot write a temporary file' <<< \"\$out\" && ! grep -q LIMN_PYTHON <<< \"\$out\" && cmp -s '$R' '$T/unit.before'"
chk "...with nothing left beside it, and the next start writes it" \
    "[[ -z \"\$(find '$T/user-units' -name 'limn@.service.*')\" ]] && LIMN_UNIT_PATH=/opt/other/bin:/usr/bin:/bin '$PV' start unit-t --no-serve > /dev/null 2>&1 && grep -qx 'Environment=PATH=/opt/other/bin:/usr/bin:/bin' '$R'"
rm -f "$R" "$T/unit.before"
# The unit's PATH outlives a shell that finds another pdflatex: `limn update` over a non-login SSH shell sees the
# distribution's TeX, and taking that PATH switched rebuilds to a TeX without the journal classes.
mkdir -p "$T/texlive/bin" "$T/distro/bin"
printf '#!/bin/sh\n' > "$T/texlive/bin/pdflatex"
printf '#!/bin/sh\n' > "$T/distro/bin/pdflatex"
chmod +x "$T/texlive/bin/pdflatex" "$T/distro/bin/pdflatex"
LIMN_UNIT_PATH="$T/texlive/bin:/usr/bin:/bin" "$PV" start unit-t --no-serve > /dev/null 2>&1
chk "LIMN_UNIT_PATH sets the PATH of a first unit" "grep -qx 'Environment=PATH=$T/texlive/bin:/usr/bin:/bin' '$R'"
out=$(env -u LIMN_UNIT_PATH PATH="$T/distro/bin:$PATH" "$PV" start unit-t --no-serve 2>&1 > /dev/null)
chk "a shell that finds another pdflatex keeps the unit's PATH" "grep -qx 'Environment=PATH=$T/texlive/bin:/usr/bin:/bin' '$R'"
chk "... and says which PATH it kept" "grep -qF \"keeping the unit's PATH=$T/texlive/bin:/usr/bin:/bin\" <<< \"\$out\""
# Every unit PATH ends in /usr/bin:/bin, so on a host with the distribution's TeX the old PATH still reaches a
# pdflatex after its own is gone; what decides is which pdflatex it reaches.
rm "$T/texlive/bin/pdflatex"
out=$(env -u LIMN_UNIT_PATH PATH="$T/distro/bin:$PATH" "$PV" start unit-t --no-serve 2>&1 > /dev/null)
chk "a unit PATH that lost its own pdflatex is replaced by this shell's" "grep -q '^Environment=PATH=$T/distro/bin:' '$R'"
chk "... and the replacement is reported" "grep -qF \"the unit's PATH=$T/texlive/bin:/usr/bin:/bin reaches pdflatex\" <<< \"\$out\""
LIMN_UNIT_PATH="/usr/bin:/bin" "$PV" start unit-t --no-serve > /dev/null 2>&1
env -u LIMN_UNIT_PATH PATH="$T/distro/bin:$PATH" "$PV" start unit-t --no-serve > /dev/null 2>&1
chk "a unit that reaches only the distribution's TeX takes this shell's other TeX" "grep -q '^Environment=PATH=$T/distro/bin:' '$R'"
LIMN_UNIT_PATH="$T/distro/bin:$T/tools:/usr/bin:/bin" "$PV" start unit-t --no-serve > /dev/null 2>&1
env -u LIMN_UNIT_PATH PATH="$T/distro/bin:$PATH" "$PV" start unit-t --no-serve > /dev/null 2>&1
chk "the same pdflatex keeps the unit's PATH with the directories LIMN_UNIT_PATH added" "grep -qx 'Environment=PATH=$T/distro/bin:$T/tools:/usr/bin:/bin' '$R'"
LIMN_UNIT_PATH="/opt/tex/bin:/usr/bin:/bin" "$PV" start unit-t --no-serve > /dev/null 2>&1
chk "LIMN_UNIT_PATH still replaces a kept PATH" "grep -qx 'Environment=PATH=/opt/tex/bin:/usr/bin:/bin' '$R'"
rm -f "$R"
rm -rf "${T:?}/texlive" "${T:?}/distro"
# Paths a unit file needs written in another way (man systemd.syntax): a space splits a value, and % starts a specifier. The unit
# reads back as the paths that were given.
odd="$T/a b&c%i"
mkdir -p "$odd/config" "$odd/tex"
printf '#!/bin/sh\n' > "$odd/tex/pdflatex"
chmod +x "$odd/tex/pdflatex"
LIMN_CONFIG_DIR="$odd/config" LIMN_SOURCE_DIR="$odd/config" LIMN_UNIT_PATH="$odd/tex:/usr/bin:/bin" LIMN_BIN="$odd/limn" LIMN_PYTHON="$PY" \
    LIMN_WAIT=1 bash "$ROOT/src/limn/administration/instances.sh" add odd-t --manuscript "$ms" --port 19160 --ts-port 19060 \
    --no-serve > "$T/odd.out" 2>&1
want=$(printf '%s\n' "ConditionPathExists=$T/a b&c%%i/config/%i.env" "Environment=\"LIMN_CONFIG_DIR=$T/a b&c%%i/config\"" \
    "Environment=\"PATH=$T/a b&c%%i/tex:/usr/bin:/bin\"" "ExecStart=\"$T/a b&c%%i/limn\" run %i")
chk "a unit holds paths with a space, & and % so that systemd reads them back" \
    "[[ \"\$(grep -E '^(ConditionPathExists|Environment=\"?(LIMN_CONFIG_DIR|PATH)=|ExecStart)' '$R')\" == \"\$want\" ]]"
: > "$STUB_LOG"
out=$(env -u LIMN_UNIT_PATH PATH="$odd/tex:$PATH" LIMN_CONFIG_DIR="$odd/config" LIMN_SOURCE_DIR="$odd/config" LIMN_BIN="$odd/limn" \
    LIMN_PYTHON="$PY" LIMN_WAIT=1 bash "$ROOT/src/limn/administration/instances.sh" start odd-t --no-serve 2>&1)
chk "...and limn reads the unit's PATH back: the same one is neither replaced nor warned about" \
    "! grep -q \"unit's PATH\" <<< \"\$out\" && ! grep -q daemon-reload '$STUB_LOG'"
rm -rf "$odd" "$R"
# A value of Environment= can hold quotes and backslashes too, escaped. The path of a condition is taken as it stands.
odd="$T/a\"b'c\\d"
mkdir -p "$odd/config" "$odd/tex"
printf '#!/bin/sh\n' > "$odd/tex/pdflatex"
chmod +x "$odd/tex/pdflatex"
# odd_limn <arguments> — limn with the config folder in $odd.
odd_limn() {
    LIMN_CONFIG_DIR="$odd/config" LIMN_SOURCE_DIR="$odd/config" LIMN_BIN="${ODD_BIN:-$T/bin/limn}" LIMN_PYTHON="$PY" LIMN_WAIT=1 \
        bash "$ROOT/src/limn/administration/instances.sh" "$@"
}
LIMN_UNIT_PATH="$odd/tex:/usr/bin:/bin" odd_limn add odd-t --manuscript "$ms" --port 19160 --ts-port 19060 --no-serve > "$T/odd.out" 2>&1
cat > "$T/odd.want" << UNIT
ConditionPathExists=$T/a"b'c\\d/config/%i.env
Environment="LIMN_CONFIG_DIR=$T/a\\"b'c\\\\d/config"
Environment="PATH=$T/a\\"b'c\\\\d/tex:/usr/bin:/bin"
UNIT
chk "a unit holds a config folder and a PATH with quotes and backslashes, escaped as systemd reads them" \
    "grep -E '^(ConditionPathExists|Environment=\"?(LIMN_CONFIG_DIR|PATH)=)' '$R' | cmp -s - '$T/odd.want'"
: > "$STUB_LOG"
out=$(unset LIMN_UNIT_PATH; PATH="$odd/tex:$PATH" odd_limn start odd-t --no-serve 2>&1)
chk "...and limn reads that PATH back as well" "! grep -q \"unit's PATH\" <<< \"\$out\" && ! grep -q daemon-reload '$STUB_LOG'"
rm -f "$R"
out=$(ODD_BIN="$odd/limn" odd_limn start odd-t --no-serve 2>&1)
rc=$?
chk "...but not a program there, which systemd does not start: the message names its path only" \
    "[[ $rc -eq 1 && ! -e '$R' ]] && grep -qF \"cannot start a program\" <<< \"\$out\" && grep -qF \"\$odd/limn\" <<< \"\$out\" && ! grep -qF '/usr/bin' <<< \"\$out\""
out=$(LIMN_UNIT_PATH=$'/opt/a\nb:/usr/bin' odd_limn start odd-t --no-serve 2>&1)
rc=$?
chk "a PATH with a line break is refused, and the message names the setting that changes it" \
    "[[ $rc -eq 1 && ! -e '$R' ]] && grep -q 'LIMN_UNIT_PATH' <<< \"\$out\""
rm -rf "$odd" "$R"

echo "── 7b. ledger generator (optional) ──"
cat > "$T/gen.sh" << 'GEN'
#!/usr/bin/env bash
printf '18105 other-serve.service\n'
for d in "${@:2}"; do for f in "$d"/*.env; do [[ -e "$f" ]] && sed -nE "s/^(TS_)?PORT=([0-9]+)$/\\2 limn@$(basename "$f" .env)/p" "$f"; done; done
GEN
chmod +x "$T/gen.sh"
# A config that is only in the source dir (this machine has not started it yet) reserves its ports as well.
printf 'PORT=19121\n' > "$T/src/paper-h.env"
LIMN_LEDGER_GEN="$T/gen.sh" "$PV" add paper-g --manuscript "$ms" --port 19120 --ts-port 19020 --no-start > /dev/null 2>&1
chk "with LIMN_LEDGER_GEN, add regenerates the ledger" "grep -qx '19120 limn@paper-g' '$LIMN_LEDGER' && grep -qx '18105 other-serve.service' '$LIMN_LEDGER'"
chk "...from the configs of the source dir too, each port once" \
    "[[ \$(grep -cx '19121 limn@paper-h' '$LIMN_LEDGER') == 1 && \$(grep -cx '19120 limn@paper-g' '$LIMN_LEDGER') == 1 ]]"
rm "$T/src/paper-h.env"
LIMN_LEDGER_GEN="$T/gen.sh" "$PV" remove paper-g > "$T/rm.out" 2>&1 || cat "$T/rm.out"
chk "remove regenerates it without the instance" "! grep -q 'limn@paper-g' '$LIMN_LEDGER'"
# A generator that takes <unit dir> <config dir> and nothing else.
{ printf '#!/usr/bin/env bash\n[[ $# -eq 2 ]] || exit 2\n'; sed 1d "$T/gen.sh"; } > "$T/gen2.sh"
chmod +x "$T/gen2.sh"
printf 'PORT=19121\n' > "$T/src/paper-h.env"
out=$(LIMN_LEDGER_GEN="$T/gen2.sh" "$PV" add paper-g --manuscript "$ms" --port 19120 --ts-port 19020 --no-start 2>&1)
chk "a generator of exactly two arguments works too, and sees both config folders" \
    "grep -qx '19120 limn@paper-g' '$LIMN_LEDGER' && grep -qx '19121 limn@paper-h' '$LIMN_LEDGER' && ! grep -q 'could not regenerate' <<< \"\$out\""
rm "$T/src/paper-h.env"
"$PV" remove paper-g > /dev/null 2>&1
cp "$T/ledger.orig" "$LIMN_LEDGER"

finish
