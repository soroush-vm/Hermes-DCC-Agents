import json, os, httpx, jwt
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

API_KEY = os.environ["API_KEY"]
JWT_SECRET = os.environ["JWT_SECRET"]
app = FastAPI()

def set_user(body: bytes, user_id: str | None) -> bytes:
    """Writes the checked user id into the request, replacing anything the caller put there."""
    try:
        data = json.loads(body)
    except ValueError:
        return body
    if not isinstance(data, dict):
        return body
    metadata = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    metadata.pop("owui_user", None)
    if user_id:
        metadata["owui_user"] = user_id
    data["metadata"] = metadata
    return json.dumps(data).encode()

client = httpx.AsyncClient(base_url=os.environ["HERMES_URL"], timeout=None)

@app.api_route("/v1/{path:path}", methods=["GET", "POST"])
async def proxy(path: str, request: Request):
    # 1) is the caller really Open WebUI?
    if request.headers.get("authorization") != f"Bearer {API_KEY}":
        raise HTTPException(401)
    # 2) who is the user?
    user_id, user_headers = None, {}
    token = request.headers.get("x-openwebui-user-jwt")
    if token:
        try:
            user = jwt.decode(token, JWT_SECRET, algorithms=["HS256"], issuer="open-webui")
        except jwt.PyJWTError:
            raise HTTPException(401, "bad user token")
        print("USER:", user["email"], user["role"], path, flush=True)
        # Tells Hermes who the user is; the pc-files plugin reads this.
        # Current Hermes: "metadata" in the body (set_user). Hermes 0.19 and older: this header.
        user_id = user["sub"]
        user_headers["X-Hermes-Session-Key"] = f"owui:{user_id}"
    else:
        print("NO USER TOKEN", path, flush=True)
    # 3) forward to Hermes and stream the answer back
    req = client.build_request(
        request.method, f"/v1/{path}", content=set_user(await request.body(), user_id),
        headers={"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json", **user_headers})
    resp = await client.send(req, stream=True)
    return StreamingResponse(resp.aiter_bytes(), status_code=resp.status_code,
        media_type=resp.headers.get("content-type"), background=BackgroundTask(resp.aclose))
