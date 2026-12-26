"""The script GET /viewer.js answers to a page of another version.

The page and its script are two requests. When the server is replaced between them, the page that is loading belongs to
the version before and names that version's script, which this server does not have. This version's script would run in
markup it was not written for, so the page gets PAGE_AGAIN: it loads the page once more, now with both halves from this
version. A page that is still waiting for its script holds nothing a person wrote.
"""

from limn.web.reply import Reply

# How long after it loaded the page again a tab does not do so by itself once more, in milliseconds.
AGAIN_MS = 60_000

# Written for the browsers of every released page. A tab that was loaded again less than AGAIN_MS ago, or that cannot
# remember it (session storage refused), says a sentence in place of the page: it must not load for ever.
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
  var said = document.createElement('p');
  said.setAttribute('role', 'alert');
  said.style.padding = '24px';
  said.textContent = window.LIMN_LANG === 'en'
    ? 'Limn was updated while this page was loading. Reload the page.'
    : '페이지를 여는 사이에 Limn이 업데이트됐습니다. 페이지를 새로 고치세요.';
  document.body.textContent = '';
  document.body.appendChild(said);
})();
""" % (AGAIN_MS,)


def page_again() -> Reply:
    """PAGE_AGAIN as an answer that a released page runs and nothing keeps: a 200, since a browser runs no other script,
    under an address that belongs to the old script in every cache and service worker."""
    return Reply(200, PAGE_AGAIN.encode(), "text/javascript; charset=utf-8", "no-store", once=True)
