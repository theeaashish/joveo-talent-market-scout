import json
import logging
from logging.handlers import RotatingFileHandler

import pytest
import structlog
from pydantic import SecretStr
from structlog.contextvars import bound_contextvars
from test_clarification import TEXAS
from test_runs import AUSTIN, create, wait_for
from test_runs import server as server

from app.core.config import get_settings
from app.core.logging import configure_logging


@pytest.fixture
def log_settings(monkeypatch, tmp_path):
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [])
    monkeypatch.setattr(root, "level", root.level)
    settings = get_settings().model_copy(
        update={
            "APP_ENV": "prod",
            "LOG_LEVEL": "INFO",
            "LOG_FILE": str(tmp_path / "logs/app.log"),
            "GEMINI_API_KEY": SecretStr("secret-key"),
        }
    )
    try:
        yield settings
    finally:
        for handler in root.handlers:
            handler.close()


def test_file_and_json_logging(log_settings, tmp_path, capsys):
    configure_logging(log_settings)
    configure_logging(log_settings)
    log = structlog.get_logger("test")
    with bound_contextvars(request_id="req-123"):
        for path in ("/health/live", "/health/ready", "/api/v1/runs"):
            log.info("request_complete", path=path, status_code=200)
        log.info("request_complete", path="/health/ready", status_code=503)
        log.warning("request_complete", path="/health/live", status_code=200)
        logging.getLogger("worker").warning("warning from stdlib")
        try:
            raise ValueError("bad secret-key")
        except ValueError:
            log.exception("failure", prompt="private input", provider_response={"data": "private"})
        log.info("Bearer unknown-token")

    stdout = capsys.readouterr().out
    entries = [json.loads(line) for line in stdout.splitlines()]
    assert len(entries) == 8
    assert all(e["request_id"] == "req-123" and e["timestamp"] for e in entries)
    assert "ValueError" in entries[-2]["exception"]
    content = (tmp_path / "logs/app.log").read_text()
    assert content.count("request_complete") == 3
    assert content.count("/api/v1/runs") == 1
    assert "status_code=503" in content and "[warning" in content
    assert "warning from stdlib" in content
    assert "request_id=req-123" in content and "\x1b" not in content
    assert "Traceback" in content and "ValueError" in content
    for value in ("secret-key", "unknown-token", "private"):
        assert value not in stdout + content


def test_rotation_and_disable(log_settings, tmp_path):
    configure_logging(log_settings)
    (handler,) = (h for h in logging.getLogger().handlers if isinstance(h, RotatingFileHandler))
    assert (handler.maxBytes, handler.backupCount) == (10 * 1024**2, 3)
    handler.maxBytes = 100
    for i in range(6):
        logging.warning("record %d %s", i, "x" * 100)
    path = tmp_path / "logs/app.log"
    assert "record 5" in path.read_text()
    assert "record 2" in path.with_suffix(".log.3").read_text()
    assert not path.with_suffix(".log.4").exists()

    log_settings.LOG_FILE = ""
    configure_logging(log_settings)
    assert handler.stream is None
    assert len(logging.getLogger().handlers) == 1


async def test_research_lifecycle(server, log_settings, monkeypatch, tmp_path):
    launch, extract, _ = server
    monkeypatch.setattr(get_settings(), "LOG_FILE", log_settings.LOG_FILE)
    monkeypatch.setattr(get_settings(), "LOG_LEVEL", "INFO")
    extract.side_effect = [TEXAS, AUSTIN | {"location": "Austin"}]
    async with launch() as (client, _):
        response = await create(client, body={"request_text": "Engineer, Texas", "target": 5})
        path = response.headers["Location"]
        paused = await wait_for(client, path, "awaiting_clarification")
        reply = {
            "kind": "clarification",
            "pause_id": paused["pause"]["pause_id"],
            "answers": {"q1": "Data Analyst", "q2": "Austin"},
        }
        assert (await client.post(path + "/resume", json=reply)).status_code == 202
        await wait_for(client, path)

    content = (tmp_path / "logs/app.log").read_text()
    lines = [line for line in content.splitlines() if f"run_id={paused['id']}" in line]
    for event in (
        "research_started",
        "clarification_requested",
        "research_resumed",
        "model_started",
        "model_finished",
        "fetch_started",
        "page_filtered",
        "research_completed",
    ):
        assert any(event in line for line in lines), event
    assert "Engineer, Texas" not in content
    assert "Data Analyst" not in content
    assert "offline-test-owner" not in content


def test_recursive_redaction(log_settings, tmp_path, capsys):
    configure_logging(log_settings)
    details = {
        "headers": [{"Authorization": "private-auth", "X-API-Key": "private-key"}],
        "steps": ({"messages": ["private-message"]}, ["secret-key", "Bearer private-token"]),
        "model": {"prompt": "private-prompt", "provider_response": {"body": "private-body"}},
        "count": 3,
    }
    structlog.get_logger("test").info("nested", details=details)
    stdout = capsys.readouterr().out
    content = (tmp_path / "logs/app.log").read_text()
    assert "private" not in stdout + content and "secret-key" not in stdout + content
    logged = json.loads(stdout)["details"]
    assert logged["count"] == 3
    assert logged["steps"] == [{"messages": "[redacted]"}, ["[redacted]", "[redacted]"]]
    assert logged["model"]["provider_response"] == "[redacted]"
    assert details["headers"][0]["Authorization"] == "private-auth"


def test_database_credentials(log_settings, tmp_path, capsys):
    log_settings.DATABASE_URL = "postgresql+asyncpg://dbuser:private%40pass@localhost/db"
    log_settings.TEST_DATABASE_URL = "postgresql+asyncpg://tester:test-secret@localhost/db_test"
    configure_logging(log_settings)
    structlog.get_logger("test").info(
        "connect", data=[{"password": "other-secret"}, ("private@pass", "private%40pass")]
    )
    logging.warning("could not connect to %s", log_settings.DATABASE_URL)
    logging.warning("user=dbuser password='other-secret value' host=localhost")
    try:
        raise RuntimeError("failed with test-secret")
    except RuntimeError:
        logging.exception("database failure")

    stdout = capsys.readouterr().out
    content = (tmp_path / "logs/app.log").read_text()
    for value in ("dbuser", "private", "test-secret", "other-secret"):
        assert value not in stdout + content
    for output in (stdout, content):
        assert "RuntimeError" in output and "could not connect" in output


def test_client_diagnostics(log_settings, tmp_path, capsys):
    log_settings.LOG_LEVEL = "DEBUG"
    configure_logging(log_settings)
    logging.getLogger("httpx").info("GET https://example.org/?key=private-url")
    logging.getLogger("httpcore.http11").debug("headers: private-header")
    logging.getLogger("google_genai.models").warning("Feedback: %s", "private-response")
    try:
        raise ValueError("private-payload")
    except ValueError:
        logging.getLogger("langchain_google_genai.chat_models").exception("private-prompt")
    logging.getLogger("app.providers.llm.gemini").warning("gemini_request_rejected")

    stdout = capsys.readouterr().out
    content = (tmp_path / "logs/app.log").read_text()
    for output in (stdout, content):
        assert "private" not in output and "example.org" not in output
        assert "google_genai.models" in output
        assert "ValueError" in output and "gemini_request_rejected" in output
    assert [json.loads(line)["level"] for line in stdout.splitlines()] == [
        "warning",
        "error",
        "warning",
    ]
