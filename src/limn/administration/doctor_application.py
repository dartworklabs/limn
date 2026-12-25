"""`limn doctor` with the server's own reading of an instance's documents (serve_documents.pick_documents), so that it
finds a document open exactly where a server would serve it."""

from collections.abc import Callable, Sequence

from limn.administration import doctor_command_service
from limn.administration.doctor_service import AskDocker
from limn.administration.doctor_values import DockerImage
from limn.administration.document_claims_application import served_documents


def cmd_doctor(
    argv: Sequence[str],
    own_listener: Callable[[int], bool],
    ask_tex: Callable[[], DockerImage],
    ask_office: Callable[[], DockerImage],
    ask_poppler: Callable[[], DockerImage],
) -> int:
    """`limn doctor` -> exit status. `ask_tex` tells whether TeX could run in a container, `ask_office` whether the
    tools for HWP and Word documents could, and `ask_poppler` whether Poppler alone could; each may take seconds."""
    return doctor_command_service.cmd_doctor(
        argv, own_listener, AskDocker(ask_tex, ask_office, ask_poppler), served_documents
    )
