"""One address for many papers (`limn home`): who comes in, the list of papers, adding one, and each person's agents.

Every paper is a `limn serve` process of its own; this feature starts it, hands requests on to it and never reads its
pins itself (docs/handbook/home.md). The page at GET / is in page/ and is turned into answers by page_answer.py.
"""

__all__ = ()
