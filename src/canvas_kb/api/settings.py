from contextlib import closing
from pathlib import Path

import httpx
from fastapi import APIRouter, Request

from .. import db, files, paths, settings
from ..canvas.client import CanvasError, configured_client
from ..ingest.week import holiday_weeks
from ..schemas import (
    Settings,
    SettingsPatch,
    SettingsResponse,
    TestConnectionRequest,
    TestConnectionResponse,
)
from .errors import ApiError

router = APIRouter(prefix="/settings", tags=["settings"])


@router.get("", response_model=SettingsResponse)
async def get_settings():
    with closing(db.connect()) as conn:
        conf = settings.read_settings(conn)
    values = conf.model_dump()
    values.update(output_dir=str(files.output_root(conf)), echo_dir=str(files.echo_root(conf)))
    return SettingsResponse(
        **values,
        holiday_weeks=holiday_weeks(conf.calendar),
        **settings.secret_status().model_dump(),
    )


@router.patch("", response_model=SettingsResponse)
async def patch_settings(body: SettingsPatch, request: Request):
    """只更新提交的字段。密钥明文存于本机，仅返回配置状态。"""
    values = body.model_dump(include=set(Settings.model_fields), exclude_unset=True)
    for key in ("output_dir", "echo_dir"):
        if values.get(key) is not None:
            path = Path(values[key]).expanduser()
            if not path.is_absolute() or "\0" in values[key]:
                raise ApiError(422, "invalid_directory", "请填写完整目录路径")
    with closing(db.connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        old_output = files.output_root(settings.read_settings(conn))
        settings.write_settings(conn, values)
        conf = settings.read_settings(conn)
        echo = files.echo_root(conf)
        output = files.output_root(conf)
        if (
            (request.app.state.static_dir and files.within(request.app.state.static_dir, output))
            or files.within(echo, output)
            or files.within(output, echo)
            or any(files.within(echo, p.resolve()) for p in (paths.data_dir(), paths.config_dir()))
        ):
            raise ApiError(
                422, "invalid_directory", "请将字幕、课程输出和应用资源分别存放在独立目录中"
            )
        if old_output != output:
            history = settings.internal(conn, "output_dir_history", [])
            settings.remember(
                conn,
                "output_dir_history",
                [str(old_output), *[p for p in history if p != str(old_output)]],
            )
        try:
            secrets = settings.credentials_patch(conn, body, conf)
        except ValueError as exc:
            raise ApiError(422, "invalid_service", str(exc)) from None
    # Commit the destination first. Even if the file replacement fails, the
    # previous credentials cannot pass the per-request origin check.
    if secrets.model_fields_set:
        settings.write_secrets(secrets, conf)
    return await get_settings()


@router.post("/test", response_model=TestConnectionResponse)
async def test_connection(body: TestConnectionRequest):
    try:
        if body.target == "canvas":
            with closing(db.connect()) as conn:
                try:
                    base_url = settings.canvas_base_url(conn)
                    if base_url:
                        settings.check_school(conn, base_url)
                except ValueError as exc:
                    return TestConnectionResponse(ok=False, message=str(exc))
            async with configured_client(base_url) as client:
                await client.get_self()
        else:
            with closing(db.connect()) as conn:
                try:
                    base, key = settings.llm_connection(settings.read_settings(conn))
                except ValueError as exc:
                    return TestConnectionResponse(ok=False, message=str(exc))
            async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
                response = await client.get(
                    base.copy_with(path=base.path.rstrip("/") + "/models"),
                    headers={"Authorization": "Bearer " + key} if key else {},
                )
                response.raise_for_status()
                if not isinstance(response.json().get("data"), list):
                    raise TypeError
    except CanvasError as exc:
        return TestConnectionResponse(ok=False, message=exc.message)
    except (httpx.HTTPError, httpx.InvalidURL, ValueError, TypeError, AttributeError):
        return TestConnectionResponse(ok=False, message="连接失败，请检查服务地址和密钥")
    return TestConnectionResponse(ok=True, message="连接成功")
