"""The `limn member` command."""

from collections.abc import Sequence

from limn.administration import member_state
from limn.administration.targets import CliError, cli_audit, missing_note, split_target, unknown_command


def cmd_member(argv: Sequence[str]) -> int:
    """`limn member add|list|remove|role ...` -> exit status.

    Edit <state>/people.json through member_state in limn.security.people_store's format with
    cli_audit. A running server applies the change from its next request. A missing
    member raises CliError; an unknown subcommand gives 2; invalid input, duplicate members,
    and an unreadable file raise ValueError. main() prints both.
    """
    sub = argv[0] if argv else ""
    rest = argv[1:]
    from limn.security import access

    note = "the running server applies it from the next request"
    if sub == "add":
        state, pos, _, ns = split_target(
            "limn member add",
            "Add a person. A running server applies it from the next request.",
            rest,
            ("<login>",),
            [
                (
                    ("--role",),
                    {"default": access.DEFAULT_ROLE, "choices": access.ROLES, "help": "role (default editor)"},
                ),
                (("--name",), {"help": "display name (default: the part of the login before @)"}),
            ],
        )
        e = member_state.member_add(state, pos[0], ns.role, ns.name, cli_audit(state))
        print("added %s as %s (%s) — %s" % (e["login"], e.get("role"), e.get("name"), note))
        return 0
    if sub in ("list", "ls"):
        state, _, _, _ = split_target("limn member list", "List people: login, role, name and last visit.", rest)
        rows = member_state.load_people_file(state) if state.is_dir() else []
        if not rows:
            print("no members in %s%s" % (state, missing_note(state)))
            return 0
        print("%-32s %-7s %-24s %s" % ("LOGIN", "ROLE", "NAME", "LAST SEEN"))
        for x in rows:
            role = access.role_value(x.get("role"))
            print(
                "%-32s %-7s %-24s %s"
                % (x["login"], role + ("" if "role" in x else "*"), x.get("name") or "", x.get("last_seen") or "-")
            )
        if any("role" not in x for x in rows):
            print("* no role recorded — editor by default (set one with `limn member role <instance> <login> <role>`)")
        return 0
    if sub in ("remove", "rm"):
        state, pos, _, _ = split_target(
            "limn member remove", "Remove a person. The last owner cannot be removed.", rest, ("<login>",)
        )
        if member_state.member_remove(state, pos[0], cli_audit(state)) is None:
            raise CliError("%s is not in %s%s" % (pos[0], state / "people.json", missing_note(state)))
        print("removed %s — %s" % (pos[0], note))
        return 0
    if sub == "role":
        state, pos, _, _ = split_target(
            "limn member role",
            "Change a person's role. The last owner cannot lose that role.",
            rest,
            ("<login>", "<%s>" % "|".join(access.ROLES)),
        )
        changed = member_state.member_set_role(state, pos[0], pos[1], cli_audit(state))
        if changed is None:
            raise CliError(
                "%s is not in %s (add it with `limn member add`)%s"
                % (pos[0], state / "people.json", missing_note(state))
            )
        print("%s is now %s — %s" % (changed["login"], changed.get("role"), note))
        return 0
    return unknown_command("member", sub, "add, list, remove or role")
