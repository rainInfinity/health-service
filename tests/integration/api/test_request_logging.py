"""验证 API 请求日志的结构、关联与分流。"""

import asyncio
import copy
import io
import json
import logging
import logging.config
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import pytest
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import AsyncClient, Client, override_settings
from django.test.client import BOUNDARY, MULTIPART_CONTENT, encode_multipart
from health_service.api.structured_logging import ConsoleApiFormatter
from health_service.infrastructure.auth.tokens import issue_token_pair
from PIL import Image

from tests.integration.account_settings_support import NEW_PASSWORD
from tests.log_records import parse_console_records as _parse_console_records

pytest_plugins = ["tests.integration.account_settings_support"]


@contextmanager
def _isolated_file_logging(log_dir: Path) -> Iterator[Path]:
    """将文件日志临时写入独立测试目录。"""
    log_dir.mkdir(parents=True)
    original_logging = copy.deepcopy(settings.LOGGING)
    isolated_logging = copy.deepcopy(settings.LOGGING)
    isolated_logging["handlers"]["api_file"]["filename"] = str(log_dir / "server.log")
    isolated_logging["handlers"]["application_file"]["filename"] = str(log_dir / "application.log")
    try:
        logging.config.dictConfig(isolated_logging)
        yield log_dir
    finally:
        logging.config.dictConfig(original_logging)




def test_console_formatter_colors_only_interactive_stdout(monkeypatch):
    """验证终端高亮开启，而重定向输出不含 ANSI 控制码。"""

    class TerminalOutput(io.StringIO):
        def isatty(self) -> bool:
            """声明该输出模拟交互终端。"""
            return True

    record = logging.LogRecord(
        "health_service.api",
        logging.ERROR,
        __file__,
        1,
        "ignored",
        (),
        None,
    )
    record.event = "request.exception"
    record.status = 500

    monkeypatch.setattr(sys, "stdout", TerminalOutput())
    colored = ConsoleApiFormatter().format(record)

    monkeypatch.setattr(sys, "stdout", io.StringIO())
    plain = ConsoleApiFormatter().format(record)

    assert "\x1b[31mERROR\x1b[0m" in colored
    assert "\x1b[36mevent=request.exception\x1b[0m" in colored
    assert "\x1b[31mstatus=500\x1b[0m" in colored
    assert "\x1b[" not in plain
    assert "event=request.exception" in plain


@override_settings(
    ROOT_URLCONF="tests.integration.api.urls",
    ALLOWED_HOSTS=["testserver"],
)
def test_request_completion_has_readable_console_fields(capsys):
    """验证完成事件以安全、可读的键值格式输出。"""
    output_before = capsys.readouterr().out

    async def send():
        """发送包含客户端请求标识和查询哨兵的请求。"""
        client = AsyncClient()
        return await client.get(
            "/api/v1/success?access_token=QUERY-SECRET-SENTINEL",
            headers={"X-Request-ID": "CLIENT-REQUEST-ID-SENTINEL"},
        )

    response = asyncio.run(send())
    output = capsys.readouterr().out
    records = _parse_console_records(output)

    assert response.status_code == 200
    assert response["X-Request-ID"] != "CLIENT-REQUEST-ID-SENTINEL"
    assert response.json()["requestId"] == response["X-Request-ID"]
    assert len([record for record in records if record["event"] == "request.completed"]) == 1
    record = next(record for record in records if record["event"] == "request.completed")
    assert record["level"] == "INFO"
    assert record["method"] == "GET"
    assert record["status"] == "200"
    assert float(record["durationMs"]) >= 0
    assert record["requestId"] == response["X-Request-ID"]
    assert record["route"].endswith("success")
    assert not output.lstrip().startswith("{")
    assert "\x1b[" not in output
    assert "QUERY-SECRET-SENTINEL" not in output_before + output
    assert "CLIENT-REQUEST-ID-SENTINEL" not in output


@override_settings(
    ROOT_URLCONF="tests.integration.api.urls",
    ALLOWED_HOSTS=["testserver"],
)
def test_response_header_body_and_completion_log_share_request_id(capsys):
    """验证响应头、正文与完成日志共享请求标识。"""

    async def send_requests():
        """发送覆盖成功和错误状态的请求组。"""
        client = AsyncClient()
        return [
            await client.get("/api/v1/success"),
            await client.get("/api/v1/missing?secret=CORRELATION-QUERY-SENTINEL"),
            await client.get("/api/v1/conflict"),
            await client.post(
                "/api/v1/validate",
                data=json.dumps({"password": "CORRELATION-PASSWORD-SENTINEL"}),
                content_type="application/json",
            ),
        ]

    responses = asyncio.run(send_requests())
    output = capsys.readouterr().out
    records = _parse_console_records(output)
    completed = [record for record in records if record["event"] == "request.completed"]
    by_request_id = {record["requestId"]: record for record in completed}
    expected = {
        200: ("OK", None),
        404: ("NOT_FOUND", "NOT_FOUND"),
        409: ("USERNAME_EXISTS", "USERNAME_EXISTS"),
        422: ("INVALID_INPUT", "INVALID_INPUT"),
    }

    assert len(completed) == len(responses)
    for response in responses:
        body = response.json()
        code, log_code = expected[response.status_code]
        record = by_request_id[response["X-Request-ID"]]
        assert body["requestId"] == response["X-Request-ID"]
        assert body["code"] == code
        assert record["status"] == str(response.status_code)
        assert record.get("errorCode") == log_code
    missing = next(record for record in completed if record["status"] == "404")
    assert missing["route"] == "<unmatched>"
    assert "CORRELATION-QUERY-SENTINEL" not in output
    assert "CORRELATION-PASSWORD-SENTINEL" not in output


@override_settings(
    ROOT_URLCONF="tests.integration.api.urls",
    ALLOWED_HOSTS=["testserver"],
)
def test_concurrent_channel_and_authenticated_user_context_is_isolated(capsys):
    """验证并发请求的渠道和用户上下文互不串扰。"""

    async def send(channel: str, user_id: int) -> tuple[str, object]:
        """发送带独立身份和渠道的受保护请求。"""
        client = AsyncClient()
        response = await client.get(
            f"/api/v1/protected/{channel}?private=QUERY-SECRET-SENTINEL",
            headers={
                "Authorization": f"Bearer test-user-{user_id}",
                "X-Request-ID": f"CLIENT-{user_id}",
            },
        )
        return channel, response

    async def send_concurrently():
        """并发执行不同渠道的受保护请求。"""
        return await asyncio.gather(
            send("android-cn", 101),
            send("ios-intl", 202),
        )

    results = asyncio.run(send_concurrently())
    output = capsys.readouterr().out
    records = _parse_console_records(output)
    completed = [record for record in records if record["event"] == "request.completed"]

    assert len(completed) == 2
    assert len({record["requestId"] for record in completed}) == 2
    expected = {101: "android-cn", 202: "ios-intl"}
    for channel, response in results:
        body = response.json()
        user_id = body["data"]["userId"]
        assert response.status_code == 200
        assert body["requestId"] == response["X-Request-ID"]
        assert body["data"]["channel"] == channel
        assert expected[user_id] == channel

    for record in completed:
        user_id = int(record["userId"])
        assert record["channel"] == expected[user_id]
        assert record["requestId"] in {response["X-Request-ID"] for _, response in results}
        assert "QUERY-SECRET-SENTINEL" not in output
        assert f"CLIENT-{user_id}" not in output
        assert expected[user_id] not in record["route"]


@override_settings(
    ROOT_URLCONF="tests.integration.api.urls",
    ALLOWED_HOSTS=["testserver"],
)
def test_credentials_and_sensitive_values_stay_out_of_every_log_sink(capsys, tmp_path):
    """验证请求输入和应用异常不会泄露到任一日志输出。"""
    with _isolated_file_logging(tmp_path / "logs") as log_dir:
        capsys.readouterr()

        async def send_requests():
            """发送包含敏感哨兵的隔离请求。"""
            client = AsyncClient()
            unauthenticated = await client.get(
                "/api/v1/protected/android-cn?phone=PHONE-SENTINEL",
                headers={
                    "Authorization": "Bearer ACCESS-TOKEN-SENTINEL",
                    "Cookie": "refresh=REFRESH-TOKEN-SENTINEL",
                    "X-Forwarded-For": "FORWARDED-IP-SENTINEL",
                    "X-Request-ID": "CLIENT-REQUEST-ID-SENTINEL",
                },
            )
            invalid = await client.post(
                "/api/v1/validate",
                data=json.dumps(
                    {
                        "username": "USERNAME-SENTINEL",
                        "password": "PASSWORD-SENTINEL",
                        "phone": "PHONE-BODY-SENTINEL",
                        "history": "HEALTH-HISTORY-SENTINEL",
                    }
                ),
                content_type="application/json",
            )
            unmatched = await client.get(
                "/api/v1/missing/APPLICATION-RAW-PATH-SENTINEL?secret=APPLICATION-QUERY-SENTINEL",
            )
            return unauthenticated, invalid, unmatched

        responses = asyncio.run(send_requests())
        try:
            raise ValueError("APPLICATION-EXCEPTION-SENTINEL")
        except ValueError:
            logging.getLogger("health_service").exception(
                "APPLICATION-MESSAGE-SENTINEL",
                extra={
                    "event": "APPLICATION-EVENT-SENTINEL",
                    "requestId": "APPLICATION-REQUEST-ID-SENTINEL",
                    "method": "POST",
                    "route": "/private/APPLICATION-RAW-PATH-SENTINEL",
                    "password": "APPLICATION-PASSWORD-SENTINEL",
                    "healthRecord": "APPLICATION-HEALTH-SENTINEL",
                    "forwardedIp": "APPLICATION-FORWARDED-IP-SENTINEL",
                },
            )

        stdout = capsys.readouterr().out
        server_text = (log_dir / "server.log").read_text(encoding="utf-8")
        application_text = (log_dir / "application.log").read_text(encoding="utf-8")
        stdout_records = _parse_console_records(stdout)
        server_records = [json.loads(line) for line in server_text.splitlines()]
        application_records = [json.loads(line) for line in application_text.splitlines()]
        all_logs = stdout + server_text + application_text

        assert [response.status_code for response in responses] == [401, 422, 404]
        assert len(application_records) == 1
        assert application_records[0]["event"] == "application.event"
        assert "requestId" not in application_records[0]
        assert "route" not in application_records[0]
        stdout_application = [
            record for record in stdout_records if record["event"] == "application.event"
        ]
        assert len(stdout_application) == 1
        assert all(
            stdout_application[0][field] == str(application_records[0][field])
            for field in ("timestamp", "level", "event")
        )
        stdout_api = [record for record in stdout_records if record["event"] != "application.event"]
        assert all(record["event"] != "application.event" for record in server_records)
        assert len(stdout_api) == len(server_records)
        for file_record in server_records:
            console_record = next(
                record
                for record in stdout_api
                if record["event"] == file_record["event"]
                and record["requestId"] == file_record["requestId"]
            )
            assert console_record["timestamp"] == file_record["timestamp"]
            assert console_record["status"] == str(file_record["status"])
            assert console_record["level"] == file_record["level"]

        for sentinel in (
            "PHONE-SENTINEL",
            "ACCESS-TOKEN-SENTINEL",
            "REFRESH-TOKEN-SENTINEL",
            "FORWARDED-IP-SENTINEL",
            "CLIENT-REQUEST-ID-SENTINEL",
            "USERNAME-SENTINEL",
            "PASSWORD-SENTINEL",
            "PHONE-BODY-SENTINEL",
            "HEALTH-HISTORY-SENTINEL",
            "APPLICATION-RAW-PATH-SENTINEL",
            "APPLICATION-QUERY-SENTINEL",
            "APPLICATION-MESSAGE-SENTINEL",
            "APPLICATION-EXCEPTION-SENTINEL",
            "APPLICATION-EVENT-SENTINEL",
            "APPLICATION-REQUEST-ID-SENTINEL",
            "APPLICATION-PASSWORD-SENTINEL",
            "APPLICATION-HEALTH-SENTINEL",
            "APPLICATION-FORWARDED-IP-SENTINEL",
        ):
            assert all(sentinel not in response.content.decode() for response in responses)
            assert sentinel not in all_logs


@override_settings(
    ROOT_URLCONF="tests.integration.api.urls",
    ALLOWED_HOSTS=["testserver"],
)
def test_api_and_application_logs_are_routed_without_duplicates(capsys, tmp_path):
    """验证 API 与通用应用事件分别写入 stdout 和对应文件。"""
    with _isolated_file_logging(tmp_path / "logs") as log_dir:
        capsys.readouterr()

        async def send_success():
            """发送隔离的成功请求。"""
            return await AsyncClient().get("/api/v1/success")

        response = asyncio.run(send_success())
        logging.getLogger("health_service").info(
            "APPLICATION-MESSAGE-SENTINEL",
            extra={
                "event": "application.test",
                "requestId": "VALID-APPLICATION-REQUEST-ID-SENTINEL",
                "route": "/private/VALID-APPLICATION-RAW-PATH-SENTINEL",
                "password": "VALID-APPLICATION-PASSWORD-SENTINEL",
                "healthRecord": "VALID-APPLICATION-HEALTH-SENTINEL",
                "forwardedIp": "VALID-APPLICATION-FORWARDED-IP-SENTINEL",
            },
        )
        stdout = capsys.readouterr().out
        server_text = (log_dir / "server.log").read_text(encoding="utf-8")
        application_text = (log_dir / "application.log").read_text(encoding="utf-8")
        stdout_records = _parse_console_records(stdout)
        server_records = [json.loads(line) for line in server_text.splitlines()]
        application_records = [json.loads(line) for line in application_text.splitlines()]
        request_id = response["X-Request-ID"]
        stdout_completed = [
            record for record in stdout_records if record["event"] == "request.completed"
        ]
        file_completed = [
            record for record in server_records if record["event"] == "request.completed"
        ]
        stdout_application = [
            record for record in stdout_records if record["event"] == "application.test"
        ]

        assert response.status_code == 200
        assert response.json()["requestId"] == request_id
        assert len(stdout_completed) == len(file_completed) == 1
        assert stdout_completed[0]["requestId"] == request_id
        assert stdout_completed[0]["event"] == file_completed[0]["event"]
        assert stdout_completed[0]["timestamp"] == file_completed[0]["timestamp"]
        assert stdout_completed[0]["status"] == str(file_completed[0]["status"])
        assert len(stdout_application) == 1
        assert all(
            stdout_application[0][field] == str(application_records[0][field])
            for field in ("timestamp", "level", "event")
        )
        assert set(application_records[0]) == {"timestamp", "level", "event"}
        assert all(record["event"] != "application.test" for record in server_records)
        assert all(record["event"] != "request.completed" for record in application_records)
        for output in (stdout, server_text, application_text):
            for sentinel in (
                "APPLICATION-MESSAGE-SENTINEL",
                "VALID-APPLICATION-REQUEST-ID-SENTINEL",
                "VALID-APPLICATION-RAW-PATH-SENTINEL",
                "VALID-APPLICATION-PASSWORD-SENTINEL",
                "VALID-APPLICATION-HEALTH-SENTINEL",
                "VALID-APPLICATION-FORWARDED-IP-SENTINEL",
            ):
                assert sentinel not in output


@pytest.mark.django_db(transaction=True)
def test_account_settings_endpoints_do_not_log_sensitive_content(account_user, capsys, tmp_path, settings):
    """真实新接口及其失败日志不记录反馈、回复、图片、联系方式或密码。"""
    settings.AVATAR_ROOT = tmp_path / "avatars"
    ordinary = issue_token_pair(account_user, "android-cn")
    manager = issue_token_pair(account_user, "manager")
    client = Client(HTTP_AUTHORIZATION=f"Bearer {ordinary.access_token}")
    admin = Client(HTTP_AUTHORIZATION=f"Bearer {manager.access_token}")
    content = "FEEDBACK-PRIVATE-SENTINEL"
    contact = "CONTACT-PRIVATE-SENTINEL"
    reply_content = "OFFICIAL-REPLY-PRIVATE-SENTINEL"
    password = "CURRENT-PASSWORD-PRIVATE-SENTINEL"
    picture = b"IMAGE-BYTES-PRIVATE-SENTINEL"
    with _isolated_file_logging(tmp_path / "sensitive-logs") as log_dir:
        capsys.readouterr()
        created = client.post(
            "/api/v1/android-cn/feedbacks",
            {"category": "problem", "content": content, "contact": contact},
            content_type="application/json",
        )
        assert created.status_code == 201
        feedback_id = created.json()["data"]["feedbackId"]
        path = f"/api/v1/manager/feedbacks/{feedback_id}/reply"
        with patch(
            "health_service.infrastructure.persistence.feedbacks.save_reply",
            side_effect=RuntimeError(reply_content),
        ):
            failed_reply = admin.post(path, {"content": reply_content}, content_type="application/json")
        replied = admin.post(path, {"content": reply_content}, content_type="application/json")
        assert replied.status_code == 201
        read = client.get(f"/api/v1/android-cn/feedbacks/{feedback_id}")
        assert read.status_code == 200
        assert read.json()["data"]["reply"]["content"] == reply_content
        assert set(read.json()["data"]["reply"]) == {"content", "repliedAt"}
        assert not {"status", "userId", "repliedBy"} & read.json()["data"].keys()
        invalid_feedback = client.post(
            "/api/v1/android-cn/feedbacks", {"category": "problem", "content": content, "userId": 1},
            content_type="application/json",
        )
        duplicate_reply = admin.post(path, {"content": reply_content}, content_type="application/json")
        bad_image = client.put(
            "/api/v1/android-cn/users/me/avatar",
            encode_multipart(BOUNDARY, {"file": SimpleUploadedFile("avatar.jpg", picture, "image/jpeg")}),
            content_type=MULTIPART_CONTENT,
        )
        image = io.BytesIO()
        Image.new("RGB", (5, 5), "red").save(image, "PNG")
        uploaded = client.put(
            "/api/v1/android-cn/users/me/avatar",
            encode_multipart(BOUNDARY, {"file": SimpleUploadedFile("avatar.png", image.getvalue(), "image/png")}),
            content_type=MULTIPART_CONTENT,
        )
        assert uploaded.status_code == 200
        invalid_password = client.post(
            "/api/v1/android-cn/users/me/password",
            {"currentPassword": password, "newPassword": NEW_PASSWORD},
            content_type="application/json",
        )
        failures = [failed_reply, invalid_feedback, duplicate_reply, bad_image, invalid_password]
        assert [response.status_code for response in failures] == [500, 422, 409, 422, 401]
        for response in failures:
            body = response.json()
            assert set(body) == {"code", "message", "data", "requestId"}
            assert body["data"] is None
            assert body["requestId"] == response["X-Request-ID"]
        output = capsys.readouterr().out
        all_logs = output + (log_dir / "server.log").read_text() + (log_dir / "application.log").read_text()
        for sentinel in (
            content, contact, reply_content, password, NEW_PASSWORD,
            picture.decode(), ordinary.access_token, ordinary.refresh_token,
            manager.access_token, manager.refresh_token,
        ):
            assert sentinel not in all_logs
