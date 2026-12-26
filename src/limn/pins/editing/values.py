"""Shared pure pin limits, identities and range scope vocabulary."""

from typing import Literal, TypeAlias, TypeGuard, get_args

from limn.security.values import LOCAL_LOGIN as LOCAL_LOGIN

# The assignee value that hands a pin to the agent rather than to a person (docs/handbook/api.md §담당).
ASSIGNEE_AGENT = "agent"
# The headerless loopback agent's login (server.LOCAL_ACTOR). It is never a person, so never an assignee.

# A pin's note, in characters: the limit a new or replaced note must fit, and a note_append merged into it.
NOTE_MAX = 4000
# What one note_append may add, in characters.
NOTE_APPEND_MAX = 2000
# A line pin's `kind`, the name a pick gives the range (para, table, el:Panel, ...), in characters.
KIND_MAX = 80
# A suggested edit (limn.pins.suggestion, docs/adr/0020-suggested-edit-pins.md D1): its base and its text may each hold
# this many characters - room for the longest range below, well under the 1 MiB request body ...
SUGGEST_MAX = 16_000
# ... and the range it replaces may span this many lines: the snippet cap (limn.pins.location.tex_blocks.snippet), so
# the lines an author rewrites are lines the viewer can show whole. GET /api/snippet's exact text has the same cap.
SUGGEST_LINES_MAX = 80
# scope: which rung of the range ladder a line pin was placed at - limn.pins.location.tex_blocks.compute_levels (raw drag,
# paragraph, the innermost environment and up to two outer ones, or plain lines), on a figure document
# limn.builds.figure_map.ladder_scopes (the element and up to seven ancestors, el..el8, and the whole figure, fig), or
# on a Markdown document the viewer's ladder (the selected lines, the rendered block, the heading's section;
# docs/adr/0025-html-document-surface.md D3), or on a text document the viewer's ladder (the selected lines, the
# paragraph between blank lines - para, as on LaTeX - and the indented block the lines head or stand in, indent;
# docs/adr/0029-text-documents.md D3).
Scope: TypeAlias = Literal[
    "raw",
    "para",
    "env",
    "env2",
    "env3",
    "lines",
    "el",
    "el2",
    "el3",
    "el4",
    "el5",
    "el6",
    "el7",
    "el8",
    "fig",
    "block",
    "section",
    "indent",
]
SCOPES: tuple[Scope, ...] = get_args(Scope)
# The longest quote a pick gives and a pin keeps: the PDF text a drag chose, whitespace-normalized. A view-only PDF's
# region needs it all, since the text is all an agent has to find the place by; a line pin keeps as much so that the
# viewer's quote line and its tooltip show a long drag whole (issue #185). pins.md still quotes a line pin at 60
# (limn.pins.listing.render.PINS_MD_QUOTE_MAX).
PDF_QUOTE_MAX = 160


def is_scope(v: object) -> TypeGuard[Scope]:
    """Is v one of SCOPES? The check the add and edit parsers share."""
    return v in SCOPES
