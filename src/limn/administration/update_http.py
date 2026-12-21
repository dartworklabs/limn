"""Human-only update routes. Never accept an installation argument from the client."""

import re
from collections.abc import Callable

from limn.runtime.activity import RequestActivity
from limn.runtime.config import RunConfig
from limn.web.errors import HTTPError
from limn.web.reply import Reply, json_reply
from limn.web.routes import GetRequest, OtherPostRequest, RouteBundle

from .update_request_service import ViewerUpdates, progress


def viewer_update_routes(
    settings: Callable[[], RunConfig],
    activity: RequestActivity,
    version: Callable[[], str],
    authorize: Callable[[object, str], None],
) -> RouteBundle:
    """Bind every mutation to the authenticated principal on this listener."""
    updates = ViewerUpdates(activity)

    def provider() -> str:
        options = settings().access
        if options.auth == "local" and (options.insecure or options.bind not in ("127.0.0.1", "::1", "localhost")):
            raise HTTPError(403, "로컬 전용 서버에서만 사용할 수 있습니다.", reason="owner_only")
        return options.auth

    def check(request: OtherPostRequest) -> dict[str, object]:
        authorize(request.actor, "update-check")
        principal = request.actor.principal
        login = principal.update_login()
        if not login:
            raise HTTPError(403, "업데이트 권한이 없습니다.", reason="owner_only")
        if request.body:
            raise HTTPError(400, "업데이트 요청 형식이 올바르지 않습니다.", reason="bad_update")
        return updates.check(login, provider(), principal.role == "owner", version(), settings().people_file)

    def apply(request: OtherPostRequest) -> dict[str, object]:
        authorize(request.actor, "update-apply")
        principal = request.actor.principal
        login = principal.update_login()
        if not login or principal.role != "owner":
            raise HTTPError(403, "업데이트 권한이 없습니다.", reason="owner_only")
        ticket = request.body.get("ticket")
        if set(request.body) != {"ticket"} or type(ticket) is not str or not re.fullmatch("[a-f0-9]{32}", ticket):
            raise HTTPError(400, "업데이트 요청 형식이 올바르지 않습니다.", reason="bad_update")
        return updates.apply(login, provider(), ticket, version(), settings().people_file)

    def status(request: GetRequest) -> Reply | None:
        if request.path != "/api/update/status":
            return None
        if request.query:
            raise HTTPError(400, "업데이트 요청 형식이 올바르지 않습니다.", reason="bad_update")
        login = request.principal.update_login()
        answer = (
            progress(login, provider(), settings().people_file) if login and request.principal.role == "owner" else None
        )
        if answer is None:
            raise HTTPError(403, "업데이트 권한이 없습니다.", reason="owner_only")
        return json_reply(answer)

    return RouteBundle(get=(status,), other_posts={"/api/update/check": check, "/api/update/apply": apply})
