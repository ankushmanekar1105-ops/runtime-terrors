from fastapi.responses import JSONResponse


class BodyLimit:
    """Bound chunked and fixed-length bodies before multipart parsing."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in ("POST", "PATCH", "PUT"):
            return await self.app(scope, receive, send)
        path = scope["path"]
        if path.endswith("/policy-versions/activate"):
            cap = 1100000
        elif path.endswith("/images"):
            cap = 5_767_168  # 5 MiB image + bounded multipart overhead
        else:
            cap = 32768
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            if len(body) + len(message["body"]) > cap:
                return await JSONResponse(
                    {"detail": "body too large"},
                    413,
                    headers={"Cache-Control": "no-store"},
                )(scope, receive, send)
            body.extend(message["body"])
            if not message.get("more_body"):
                break
        used = False

        async def replay():
            nonlocal used
            if used:
                return await receive()
            used = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        return await self.app(scope, replay, send)
