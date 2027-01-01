#!/usr/bin/env bash
# Tests of the Limn instance manager (`limn add|start|…`, src/limn/administration/instances.sh): an instance that is a home of many
# papers (KIND=home), from `limn home init` on. It runs alone, or beside the other parts from test_instances.sh. No real unit,
# tailnet port or package is touched.
#
# `chk` evals its check expression from a string, so shellcheck sees result variables as unused.
# shellcheck disable=SC2034
# shellcheck source=src/limn/administration/tests/instances_support.sh
source "$(dirname "${BASH_SOURCE[0]}")/instances_support.sh"

echo "── a home is set up ──"
"$PV" home init lab > "$T/out" 2> "$T/err"
chk "init asks for the owner when nobody can tell who it is" "grep -q -- '--owner alice@example.com' '$T/err' && [[ ! -e '$T/src/lab.env' && ! -e '$T/data/home' ]]"
"$PV" home init lab --owner alice@example.com --no-start > "$T/out" 2> "$T/err"
rc=$?
data="$T/data/home/lab"
chk "init writes a config that only a limn of homes reads" "[[ $rc -eq 0 ]] && grep -qx 'KIND=home' '$T/src/lab.env' && ! grep -q '^MANUSCRIPT' '$T/src/lab.env'"
chk "...on a free pair of ports, which it reserves" "grep -qx 'TS_PORT=18008' '$T/src/lab.env' && grep -qx 'PORT=18108' '$T/src/lab.env'"
chk "...with a folder of this account alone" "[[ \$(mode_of '$data') == 700 && \$(mode_of '$data/access') == 700 && \$(mode_of '$data/access/people.json') == 600 ]]"
chk "...whose list of people decides, and has the owner" "grep -q '\"managed\": true' '$data/access/access.json' && grep -q 'alice@example.com' '$data/access/people.json'"
"$PV" home init lab --owner bob@example.com > "$T/out" 2> "$T/err"
chk "a name is set up once" "grep -q 'set up already' '$T/err' && ! grep -q bob '$data/access/people.json'"
mkdir -p "$T/full" && touch "$T/full/file"
"$PV" home init other --owner alice@example.com --data "$T/full" > "$T/out" 2> "$T/err"
chk "a folder that holds something else is left alone" "grep -q 'something else' '$T/err' && [[ ! -e '$T/full/access' && ! -e '$T/src/other.env' ]]"
"$PV" home init open --owner alice@example.com --bind 0.0.0.0 --no-start > "$T/out" 2> "$T/err"
chk "nothing but loopback is listened on without a proxy that signs people in" "[[ $? -ne 0 || -s '$T/err' ]] && grep -q 'trusted-proxy' '$T/err' && [[ ! -e '$T/src/open.env' ]]"

echo "── its server ──"
out=$(LIMN_PRINT_ARGV=1 "$PV" run lab)
chk "run becomes the home's server, at its tailnet address" \
    "grep -q 'home_server.py' <<< \"\$out\" && grep -qx 'https://box.tail0000.ts.net:18008' <<< \"\$out\" && grep -qxF '$data' <<< \"\$out\""
out2=$(LIMN_PRINT_ARGV=1 "$PV" home run)
chk "limn home run does the same, and finds the only home" "[[ \"\$out\" == \"\$out2\" ]]"
cp "$T/src/lab.env" "$T/lab.before"
echo "MANUSCRIPT=$ms" >> "$T/src/lab.env"
LIMN_PRINT_ARGV=1 "$PV" run lab > "$T/out" 2> "$T/err"
chk "a key of an instance of one manuscript is refused, not passed over" "grep -q 'a home takes no MANUSCRIPT' '$T/err' && [[ ! -s '$T/out' ]]"
cp "$T/lab.before" "$T/src/lab.env"
mv "$data" "$data.away"
LIMN_PRINT_ARGV=1 "$PV" run lab > "$T/out" 2> "$T/err"
chk "a home whose folder is not there does not start an empty one" "grep -q 'is the drive it is on mounted' '$T/err' && [[ ! -e '$data' ]]"
mv "$data.away" "$data"
sed 's/^KIND=home/KIND=palace/' "$T/lab.before" > "$T/src/strange.env"
"$PV" start strange > "$T/out" 2> "$T/err"
chk "a kind this limn does not know is not served as something else" "grep -q 'does not know KIND=palace' '$T/err'"
rm "$T/src/strange.env"

{ grep -v '^AUTH=' "$T/lab.before"; echo 'AUTH=local'; } > "$T/src/alone.env"
out=$(LIMN_PRINT_ARGV=1 "$PV" run alone)
chk "a home for this computer alone is told that address, so that it can send people there from an old one" "grep -qx 'http://127.0.0.1:18108' <<< \"\$out\""
rm "$T/src/alone.env"

echo "── what the commands of an instance say of it ──"
: > "$STUB_LOG"
"$PV" start lab > "$T/out" 2> "$T/err"
chk "start turns its unit on and publishes it" "grep -q 'limn@lab' '$STUB_LOG' && grep -q 'serve --bg --https=18008 http://127.0.0.1:18108' '$STUB_LOG'"
"$PV" list > "$T/out" 2> "$T/err"
chk "list names it" "grep -q '^lab ' '$T/out'"
"$PV" status lab > "$T/out" 2> "$T/err"
chk "status tells its address, its papers and its folder" "grep -q 'https://box.tail0000.ts.net:18008' '$T/out' && grep -q 'papers  *0' '$T/out' && grep -qF '$data' '$T/out'"
chk "url is where people open it" "[[ \$('$PV' url lab) == https://box.tail0000.ts.net:18008* ]]"
"$PV" doc list lab > "$T/out" 2> "$T/err"
a=$?
"$PV" doc add lab --doc 'x=X:main.tex' > "$T/out" 2>> "$T/err"
chk "documents belong to its papers, not to it" "[[ $a -ne 0 && $? -ne 0 ]] && [[ \$(grep -c 'is a home of many papers' '$T/err') == 2 ]] && cmp -s '$T/lab.before' '$T/src/lab.env'"
"$PV" member add lab bob@example.com --role editor > "$T/out" 2> "$T/err"
chk "member changes the list of the whole home" "grep -q 'bob@example.com' '$data/access/people.json' && grep -q member_added '$data/access/audit.jsonl'"
"$PV" member remove lab alice@example.com > "$T/out" 2> "$T/err"
chk "...which never loses its last owner" "grep -q 'alice@example.com' '$data/access/people.json'"
"$PV" token create lab --name ci > "$T/out" 2> "$T/err"
chk "token makes one of the home" "grep -q '\"ci\"' '$data/access/tokens.json'"

echo "── one manuscript, one server ──"
v01_config
paper() { printf '{"schema": "limn-papers/1", "papers": [{"id": "pump", "state": "%s", "source": {"kind": "folder", "folder": "%s"}}]}' "$1" "$ms" > "$data/papers.json"; }
paper ready
"$PV" start v01 > "$T/out" 2> "$T/err"
chk "an instance does not start while its folder is a paper of a home" "grep -q \"refusing to start 'v01'.*paper 'pump' of the home 'lab'\" '$T/err'"
"$PV" add again --manuscript "$ms" --no-start > "$T/out" 2> "$T/err"
chk "...nor is another one made of it" "grep -q \"refusing to add 'again'\" '$T/err' && [[ ! -e '$T/src/again.env' ]]"
came_from() { printf '{"papers": [{"id": "pump", "state": "ready", "source": {"kind": "github"}, "instance": {"name": "v01", "state": "%s"}}]}' "$1" > "$data/papers.json"; }
came_from "$T/data/v01"
"$PV" start v01 > "$T/out" 2> "$T/err"
chk "...nor one that became a paper whose repository the home fetched" "grep -q \"refusing to start 'v01'\" '$T/err'"
"$PV" run v01 > "$T/out" 2> "$T/err"
chk "...also when its unit was left on and the machine starts again, once" "[[ $? -eq 78 ]] && grep -q \"refusing to run 'v01'\" '$T/err'"
"$PV" start v01 --ignore-claims > "$T/out" 2> "$T/err"
chk "...and --ignore-claims, which is for another manuscript of the folder, does not start it" "grep -q \"refusing to start 'v01'\" '$T/err' && ! grep -q 'ignore-claims for' '$T/err'"
came_from "$T/data/v01-before"
"$PV" start v01 > "$T/out" 2> "$T/err"
chk "...but one that was only given the name of such an instance is another" "! grep -q 'refusing' '$T/err'"
"$PV" stop v01 > "$T/out" 2> "$T/err"
paper removed
"$PV" start v01 > "$T/out" 2> "$T/err"
chk "...until the home took it off its list" "! grep -q 'refusing' '$T/err'"
rm "$data/papers.json"

echo "── it is taken off, and comes back ──"
"$PV" remove lab > "$T/out" 2> "$T/err"
chk "remove frees its ports and keeps its folder, and says how it comes back" "[[ ! -e '$T/src/lab.env' && -e '$data/access/people.json' ]] && grep -q 'limn home init <name> --data' '$T/out'"
"$PV" home init lab --owner carol@example.com --data "$data" --no-start > "$T/out" 2> "$T/err"
chk "init takes the folder over with its people" "[[ -e '$T/src/lab.env' ]] && ! grep -q carol '$data/access/people.json' && grep -q bob '$data/access/people.json'"
rm "$data/access/people.json" "$data/access/access.json"
"$PV" home init lab --owner alice@example.com > "$T/out" 2> "$T/err"
chk "a home that lost its people gets an owner again" "grep -q 'restore --access' '$T/out' && grep -q alice '$data/access/people.json'"

finish
