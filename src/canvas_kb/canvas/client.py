"""GET-only Canvas client. Credentials belong to one HTTPS origin."""

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import quote

import httpx

from .. import __version__
from ..jobs import JobError
from ..settings import _load_secrets
from ..urls import CANVAS_HINT, public_host, validate_canvas_url

MAX_BYTES = 200 * 1024 * 1024


class CanvasError(JobError):
    def __init__(self, code, message, status=None):
        super().__init__(code, message)
        self.status = status


def _https(url: httpx.URL):
    if url.scheme != "https" or not public_host(url.host) or url.userinfo:
        raise CanvasError("canvas_url", "Canvas 仅支持有效的 HTTPS 地址")
    return url


def configured_client(base: str | None):
    stored = _load_secrets()
    token = stored.canvas_token
    try:
        base = validate_canvas_url(base)
    except ValueError:
        raise CanvasError("canvas_url", CANVAS_HINT) from None
    if not token:
        raise CanvasError("canvas_token_missing", "请先配置 Canvas 令牌")
    if not base:
        raise CanvasError("canvas_url", "请在设置中填写学校 Canvas 的 HTTPS 地址")
    if stored.canvas_token_origin != base:
        raise CanvasError("canvas_origin", "学校网址已变更，请为当前学校重新填写 Canvas 令牌")
    return CanvasClient(base, token.get_secret_value())


class CanvasClient:
    def __init__(self, base_url: str, token: str, *, transport=None, sleep=asyncio.sleep):
        try:
            root = validate_canvas_url(base_url)
        except ValueError:
            raise CanvasError("canvas_url", CANVAS_HINT) from None
        if not root:
            raise CanvasError("canvas_url", CANVAS_HINT)
        self.base = httpx.URL(root + "/")
        self._token = token
        self._unauthorized = False
        self._sleep = sleep
        self._limit = asyncio.Semaphore(4)
        self._http = httpx.AsyncClient(
            headers={"User-Agent": f"Canvas-KB/{__version__}"},
            transport=transport,
            follow_redirects=False,
            timeout=30,
        )

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self._http.aclose()

    def same_origin(self, url: httpx.URL):
        return (url.scheme, url.raw_host, url.port) == (
            self.base.scheme,
            self.base.raw_host,
            self.base.port,
        )

    @asynccontextmanager
    async def _response(self, url: httpx.URL, *, api: bool, follow_redirects: bool = True):
        authorized = self.same_origin(url)
        if api and not authorized:
            raise CanvasError("canvas_url", "拒绝跨站 Canvas API 地址")
        async with self._limit:
            for _ in range(11):
                _https(url)
                authorized = authorized and self.same_origin(url)
                headers = {"Authorization": f"Bearer {self._token}"} if authorized else {}
                for attempt in range(4):
                    if self._unauthorized:
                        raise CanvasError("canvas_unauthorized", "Canvas 令牌已失效，请更新", 401)
                    try:
                        request = self._http.build_request("GET", url, headers=headers)
                        # Keep client defaults but never replay cookies from earlier responses.
                        request.headers.pop("Cookie", None)
                        response = await self._http.send(
                            request,
                            stream=True,
                            follow_redirects=False,
                        )
                    except httpx.RequestError:
                        if attempt == 3:
                            raise CanvasError(
                                "canvas_network", "无法连接 Canvas，请检查网络"
                            ) from None
                    else:
                        status = response.status_code
                        if response.is_success:
                            try:
                                yield response
                            except httpx.RequestError:
                                raise CanvasError(
                                    "canvas_network", "下载中断，请重新同步"
                                ) from None
                            finally:
                                await response.aclose()
                            return
                        await response.aclose()
                        if status == 401 and authorized:
                            self._unauthorized = True
                            raise CanvasError(
                                "canvas_unauthorized", "Canvas 令牌已失效，请更新", 401
                            )
                        if response.has_redirect_location and follow_redirects:
                            url = url.join(response.headers["location"])
                            break
                        if (status != 429 and status < 500) or attempt == 3:
                            raise CanvasError("canvas_http", f"Canvas 请求失败（{status}）", status)
                    await self._sleep(2**attempt)
            raise CanvasError("canvas_redirect", "Canvas 重定向次数过多")

    async def _json(self, url, *, follow_redirects=True):
        async with self._response(url, api=True, follow_redirects=follow_redirects) as response:
            data = (await response.aread()).lstrip().removeprefix(b"while(1);")
            try:
                result = json.loads(data)
            except ValueError:
                raise CanvasError("canvas_json", "Canvas 返回的数据格式异常") from None
            link = response.links.get("next", {}).get("url")
            return result, response.url.join(link) if link else None

    async def _one(self, path):
        return (await self._json(self.base.join(path)))[0]

    async def _list(self, path, **params):
        url = self.base.join(path).copy_merge_params({**params, "per_page": 100})
        seen, items = set(), []
        while url:
            if url in seen:
                raise CanvasError("canvas_pagination", "Canvas 分页出现循环")
            seen.add(url)
            page, url = await self._json(url)
            if not isinstance(page, list):
                raise CanvasError("canvas_json", "Canvas 返回的列表格式异常")
            items.extend(page)
        return items

    async def get_self(self):
        return await self._one("/api/v1/users/self")

    async def list_active_courses(self):
        return await self._list("/api/v1/courses", enrollment_state="active")

    async def _optional(self, request, default):
        try:
            return await request
        except CanvasError as exc:
            if exc.status not in (403, 404):
                raise
            return default

    async def get_front_page(self, course_id):
        return await self._optional(self._one(f"/api/v1/courses/{course_id}/front_page"), None)

    async def list_folders(self, course_id):
        return await self._optional(self._list(f"/api/v1/courses/{course_id}/folders"), [])

    async def list_assignment_groups(self, course_id):
        return await self._list(f"/api/v1/courses/{course_id}/assignment_groups")

    async def list_modules(self, course_id):
        path = f"/api/v1/courses/{course_id}/modules"
        modules = await self._list(path, **{"include[]": "items"})
        for module in modules:
            items = module.get("items")
            if not isinstance(items, list) or len(items) < (module.get("items_count") or 0):
                module["items"] = await self._list(f"{path}/{module['id']}/items")
        return modules

    async def list_files(self, course_id):
        return await self._list(f"/api/v1/courses/{course_id}/files")

    async def list_assignments(self, course_id):
        return await self._list(
            f"/api/v1/courses/{course_id}/assignments", **{"include[]": "submission"}
        )

    async def get_page(self, course_id, slug):
        return await self._one(f"/api/v1/courses/{course_id}/pages/{quote(slug, safe='')}")

    async def get_file(self, file_id):
        return await self._one(f"/api/v1/files/{file_id}")

    async def get_course_file(self, course_id, file_id):
        # A redirect to the global Files API cannot prove course membership.
        url = self.base.join(f"/api/v1/courses/{course_id}/files/{file_id}")
        return (await self._json(url, follow_redirects=False))[0]

    async def download(self, url: str, dest: Path, *, max_bytes: int = MAX_BYTES) -> None:
        async with self._response(self.base.join(url), api=False) as response:
            size = response.headers.get("content-length", "")
            if size.isdecimal() and int(size) > max_bytes:
                raise CanvasError("file_too_large", "文件超过大小限制")
            dest.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=dest.parent, suffix=".part", delete=False) as handle:
                temp = Path(handle.name)
                try:
                    total = 0
                    async for chunk in response.aiter_bytes(65536):
                        total += len(chunk)
                        if total > max_bytes:
                            raise CanvasError("file_too_large", "文件超过大小限制")
                        handle.write(chunk)
                    handle.close()
                    temp.replace(dest)
                finally:
                    handle.close()
                    temp.unlink(missing_ok=True)
