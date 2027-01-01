# Watching for more pins

Do this only when the user asks you to keep watching. By default a pass ends with step 8 of Processing pins in SKILL.md.

`limn wait <instance>` (on the server machine) or `limn wait --url <base>` (elsewhere, with `LIMN_TOKEN` set; for a paper of a connected home, `<address>/p/<id>`, it finds the token by itself) returns once a pin waits for an agent and nobody has touched a pin for five minutes. It only reads. An installation without the command is older than it; then tell the user you cannot watch.

1. Finish the pass first. Reply on every pin you took and leave open, with your question or the blocker: a pin whose last word is a person's is reported again at once. Do not reply on pins assigned to a person or claimed by someone else; `limn wait` skips those. If the user limited your scope and pins outside it wait for an agent, do not watch: they would be reported every time.
2. Run one `limn wait` per session, in the background, and end your turn. Your harness must start you again when a background command ends (Claude Code does).
3. When it ends, read the exit status. `0`: read `pins.md` again and process the pins, then go back to 1. `3`: the time (`--timeout`, 60 minutes) is up without a pin; start it again only if the user still wants you to watch. `1`: report the reason on stderr, which says what to do about it, and stop. `2`: the command line is wrong; correct it. Any other status: something ended the command from outside; start it again only if the user still wants you to watch.
4. If it reports the same pins right after a pass and you have nothing to add, stop and report them.

**When a finished command does not wake you**, do not leave one running: nobody would read its result. Run it in the foreground with `--timeout` below your tool's time limit and repeat while the user wants you to watch. With `--url`, `--timeout` must be at least a minute longer than `--quiet` (5 minutes), because each run counts the quiet time from its start. If your tool cannot run that long, tell the user to call you after marking.
