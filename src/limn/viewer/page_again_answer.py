"""The script GET /viewer.js answers to a page of another version.

The page and its script are two requests. When the server is replaced between them, the page that is loading belongs to
the version before and names that version's script, which this server does not have. This version's script would run in
markup it was not written for, so the page gets PAGE_AGAIN: it loads the page once more, now with both halves from this
version. A page that is still waiting for its script holds nothing a person wrote.
"""

from limn.web.reply import Reply

# For how long a tab that has loaded the page again does not do so once more, in milliseconds.
AGAIN_MS = 60_000

# Written for the browsers of every released page. A tab that loaded the page again less than AGAIN_MS ago, or that cannot
# remember it (session storage refused), must not load for ever: it runs this version's script after all, asked for
# without a key. Most of a page works with it, and its status line says that the page is older than the server. __BASE__ is
# the path the run is reached under: the name the tab remembers by is that paper's own, as platform/base.ts own() makes it.
AGAIN_SCRIPT = """(function () {
  var again = false;
  try {
    var now = Date.now(), last = Number(sessionStorage.getItem('limnPageAgain__BASE__'));
    if (!last || Math.abs(now - last) > %d) {
      sessionStorage.setItem('limnPageAgain__BASE__', String(now));
      again = true;
    }
  } catch (e) {}
  if (again) {
    location.reload();
    return;
  }
  var script = document.createElement('script');
  script.src = '__BASE__/viewer.js';
  document.body.appendChild(script);
})();
""" % (AGAIN_MS,)
# The script of a run at its origin's root.
PAGE_AGAIN = AGAIN_SCRIPT.replace("__BASE__", "")


def page_again(base: str = "") -> Reply:
    """AGAIN_SCRIPT for a run reached under base, as an answer that a released page runs and nothing keeps: a 200, since a browser runs no other script,
    under an address that belongs to the old script in every cache and service worker."""
    return Reply(
        200, AGAIN_SCRIPT.replace("__BASE__", base).encode(), "text/javascript; charset=utf-8", "no-store", once=True
    )
