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
# without a key. Most of a page works with it, and its status line says that the page is older than the server.
PAGE_AGAIN = """(function () {
  var again = false;
  try {
    var now = Date.now(), last = Number(sessionStorage.getItem('limnPageAgain'));
    if (!last || Math.abs(now - last) > %d) {
      sessionStorage.setItem('limnPageAgain', String(now));
      again = true;
    }
  } catch (e) {}
  if (again) {
    location.reload();
    return;
  }
  var script = document.createElement('script');
  script.src = '/viewer.js';
  document.body.appendChild(script);
})();
""" % (AGAIN_MS,)


def page_again() -> Reply:
    """PAGE_AGAIN as an answer that a released page runs and nothing keeps: a 200, since a browser runs no other script,
    under an address that belongs to the old script in every cache and service worker."""
    return Reply(200, PAGE_AGAIN.encode(), "text/javascript; charset=utf-8", "no-store", once=True)
