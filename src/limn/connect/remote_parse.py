"""The GitHub repository that a git remote's address names."""

import re

from limn.connect.values import Repository

_NAME = r"(?P<owner>[A-Za-z0-9-]+)/(?P<name>[A-Za-z0-9._-]+?)(?:\.git)?/?"
_FORMS = (
    re.compile(r"(?:https?|git|ssh)://(?:[^/@]*@)?(?:www\.|ssh\.)?github\.com(?::[0-9]+)?/" + _NAME, re.IGNORECASE),
    re.compile(r"(?:[^/@:]+@)?(?:ssh\.)?github\.com:/?" + _NAME, re.IGNORECASE),
)


_PLAIN = re.compile(_NAME)


def repository_named(text: str) -> Repository | None:
    """The repository an agent names: the address of its remote, or owner/name alone."""
    plain = _PLAIN.fullmatch(text.strip())
    if plain is not None:
        return Repository(("%s/%s" % (plain["owner"], plain["name"])).lower())
    return repository_of(text)


def repository_of(remote: str) -> Repository | None:
    """owner/name in lower case, as GitHub compares it, or None when the remote is not on github.com. An address may hold
    credentials: none of it is kept."""
    for form in _FORMS:
        named = form.fullmatch(remote.strip())
        if named is not None:
            return Repository(("%s/%s" % (named["owner"], named["name"])).lower())
    return None
