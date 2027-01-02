"""What a home takes from the viewer for its own page (docs/handbook/home.md): the design tokens, the bundled font and
Limn's icons, so that the list and the papers look alike."""

from collections.abc import Callable
from dataclasses import dataclass

from limn.platform.files import vendor_file
from limn.viewer.assemble import PRETENDARD_VERSION, VIEWER_DIR, default_pretendard_dir, read_viewer
from limn.viewer.routes import VENDOR
from limn.web.errors import Messages
from limn.web.reply import Reply

FONT = "/vendor/pretendard/"
DAY = "public, max-age=86400"


@dataclass(frozen=True)
class SharedLook:
    """tokens is the text of css/tokens.css, font_version the ?v= of the font's stylesheet, messages the refusals' texts
    in English; file answers an icon's or the font's path, None for any other."""

    tokens: str
    font_version: str
    messages: Messages
    file: Callable[[str], Reply | None]


def read_shared_look() -> SharedLook:
    """Read them once. OSError for a package that lacks one."""
    viewer = read_viewer()
    icons = {path: Reply(200, icon.body, icon.content_type, DAY) for path, icon in viewer.icons.items()}
    served = VENDOR["pretendard"]

    def file(path: str) -> Reply | None:
        """An icon, or a file of the font."""
        if path in icons:
            return icons[path]
        if not path.startswith(FONT):
            return None
        found = vendor_file(default_pretendard_dir(), path[len(FONT) :], served.media.keys())
        try:
            return None if found is None else Reply(200, found.read_bytes(), served.media[found.suffix], served.cache)
        except OSError:
            return None

    return SharedLook(
        (VIEWER_DIR / "css" / "tokens.css").read_text(encoding="utf-8"), PRETENDARD_VERSION, viewer.messages, file
    )
