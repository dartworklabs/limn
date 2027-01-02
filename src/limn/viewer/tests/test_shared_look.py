"""What a home's page shares with the viewer of a paper: the tokens, the texts of refusals, the icons and the font."""

from limn.viewer.assemble import PRETENDARD_VERSION
from limn.viewer.shared_application import read_shared_look


def test_the_files_a_page_names_are_there() -> None:
    """Each with its type, and the icons and the font alone: no other file of the viewer is the home's to give."""
    look = read_shared_look()
    assert "--primary" in look.tokens and look.font_version == PRETENDARD_VERSION
    assert look.messages
    for path, media in (
        ("/favicon.ico", "image/"),
        ("/vendor/pretendard/pretendard.css", "text/css"),
        ("/vendor/pretendard/PretendardVariable.subset.0.woff2", "font/woff2"),
    ):
        reply = look.file(path)
        assert reply is not None and reply.code == 200 and reply.ctype.startswith(media), path
    for path in ("/viewer.js", "/", "/vendor/pdfjs/pdf.min.mjs", "/vendor/pretendard/../pdfjs/pdf.min.mjs", "/favicon"):
        assert look.file(path) is None, path
    assert look.file("/vendor/pretendard/") is None
