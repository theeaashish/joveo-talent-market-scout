import inspect
import json
import logging
import re
from datetime import UTC, datetime
from io import StringIO
from logging.handlers import RotatingFileHandler
from zoneinfo import ZoneInfo

import pytest
import structlog
from pydantic import SecretStr, ValidationError
from structlog.contextvars import bound_contextvars
from test_clarification import TEXAS
from test_runs import AUSTIN, create, wait_for
from test_runs import server as server

from app.core.config import Settings, get_settings
from app.core.log_viewer import colorize_line, follow_file
from app.core.logging import (
    ANSI_BLUE,
    ANSI_BOLD_RED,
    ANSI_CYAN,
    ANSI_GRAY,
    ANSI_GREEN,
    ANSI_RED,
    ANSI_YELLOW,
    HumanReadableRenderer,
    configure_logging,
)
from app.core.middleware import RequestContextMiddleware

IST_TIMESTAMP_RE = re.compile(r"^\d{2} [A-Z][a-z]{2} \d{4}, \d{2}:\d{2}:\d{2}\.\d{3} IST$")
UTC_TIMESTAMP_RE = re.compile(r"^\d{2} [A-Z][a-z]{2} \d{4}, \d{2}:\d{2}:\d{2}\.\d{3} UTC$")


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
            "LOG_TIMEZONE": "Asia/Kolkata",
            "GEMINI_API_KEY": SecretStr("secret-key"),
        }
    )
    try:
        yield settings
    finally:
        for handler in root.handlers:
            handler.close()


def test_field_ordering_timestamps_and_callsite(log_settings, tmp_path, capsys):
    configure_logging(log_settings)
    configure_logging(log_settings)  # Idempotent reconfiguration without duplicate handlers.
    assert len(logging.getLogger().handlers) == 2

    log = structlog.get_logger("test")

    def emit_from_structlog():
        expected_line = inspect.currentframe().f_lineno + 1  # type: ignore[union-attr]
        log.info("Structured lifecycle event", item_count=4)
        return expected_line

    def emit_from_stdlib():
        expected_line = inspect.currentframe().f_lineno + 1  # type: ignore[union-attr]
        logging.getLogger("worker").warning("Stdlib warning event")
        return expected_line

    with bound_contextvars(request_id="req-123"):
        structlog_line = emit_from_structlog()
        stdlib_line = emit_from_stdlib()

    stdout = capsys.readouterr().out
    json_entries = [json.loads(line) for line in stdout.splitlines()]
    assert len(json_entries) == 2
    assert json_entries[0]["timestamp"].endswith("Z")
    assert json_entries[0]["filename"] == "test_logging.py"
    assert json_entries[0]["func_name"] == "emit_from_structlog"
    assert json_entries[0]["lineno"] == structlog_line
    assert json_entries[1]["filename"] == "test_logging.py"
    assert json_entries[1]["func_name"] == "emit_from_stdlib"
    assert json_entries[1]["lineno"] == stdlib_line

    file_lines = (tmp_path / "logs/app.log").read_text().splitlines()
    assert len(file_lines) == 2
    assert "\x1b" not in "\n".join(file_lines)

    first_parts = file_lines[0].split(" | ")
    assert len(first_parts) == 6
    assert first_parts[0] == "req:req-123"
    assert IST_TIMESTAMP_RE.fullmatch(first_parts[1])
    assert first_parts[2] == "INFO"
    assert first_parts[3] == f"test_logging.py:emit_from_structlog:{structlog_line}"
    assert first_parts[4] == "Structured lifecycle event"
    assert "item_count=4" in first_parts[5]
    assert "request_id=" not in first_parts[5]

    second_parts = file_lines[1].split(" | ")
    assert second_parts[0] == "req:req-123"
    assert second_parts[2] == "WARNING"
    assert second_parts[3] == f"test_logging.py:emit_from_stdlib:{stdlib_line}"
    assert second_parts[4] == "Stdlib warning event"
    assert "logger=worker" in second_parts[5]


def test_timezone_configuration_keeps_json_in_utc(log_settings, tmp_path, capsys):
    log_settings.LOG_TIMEZONE = "UTC"
    configure_logging(log_settings)
    structlog.get_logger("test").info("Configured timezone check")

    stdout = capsys.readouterr().out
    json_entry = json.loads(stdout.strip())
    assert json_entry["timestamp"].endswith("Z")

    file_line = (tmp_path / "logs/app.log").read_text().strip()
    parts = file_line.split(" | ")
    assert UTC_TIMESTAMP_RE.fullmatch(parts[1])

    renderer = HumanReadableRenderer(timezone=ZoneInfo("Asia/Kolkata"), colors=False)
    rendered = renderer(
        None,
        "info",
        {
            "event": "Explicit instant check",
            "timestamp": datetime(2026, 12, 14, 12, 59, 19, 123000, tzinfo=UTC).isoformat(),
            "level": "info",
            "filename": "sample.py",
            "func_name": "run",
            "lineno": 10,
        },
    )
    assert rendered.split(" | ")[1] == "14 Dec 2026, 18:29:19.123 IST"

    with pytest.raises(ValidationError):
        Settings(
            DATABASE_URL="postgresql+asyncpg://app:app@localhost/app",
            LOG_TIMEZONE="Mars/Olympus_Mons",
        )


def test_correlation_ids_distinguish_request_run_and_system(log_settings, tmp_path):
    configure_logging(log_settings)
    log = structlog.get_logger("test")

    log.info("Infrastructure startup check")
    with bound_contextvars(run_id="run-abc"):
        log.info("Background worker step")
    with bound_contextvars(request_id="req-xyz"):
        log.info("HTTP endpoint step", run_id="run-abc")

    lines = (tmp_path / "logs/app.log").read_text().splitlines()
    assert len(lines) == 3
    assert lines[0].startswith("SYSTEM | ")
    assert lines[1].startswith("run:run-abc | ")
    assert "run_id=" not in lines[1].split(" | ", 5)[5]
    assert lines[2].startswith("req:req-xyz | ")
    assert "run_id=run-abc" in lines[2].split(" | ", 5)[5]


def test_color_handling_severity_mapping_and_viewer(log_settings, tmp_path, capsys, monkeypatch):
    log_settings.APP_ENV = "local"
    log_settings.LOG_LEVEL = "DEBUG"
    monkeypatch.setattr("app.core.logging._terminal_colors_enabled", lambda: True)
    configure_logging(log_settings)

    log = structlog.get_logger("app.test")
    log.debug("Diagnostic trace")
    log.info("Standard lifecycle event")
    log.info("Operation completed", outcome="success", success=True)
    log.info("HTTP request completed", method="GET", path="/api/v1/runs", status_code=200)
    log.info("HTTP redirect completed", method="GET", path="/docs", status_code=302)
    log.warning("HTTP client warning", method="GET", path="/api/v1/runs/1", status_code=404)
    log.error("HTTP server failure", method="POST", path="/api/v1/runs", status_code=503)
    log.critical("Fatal system error")

    stdout_lines = capsys.readouterr().out.splitlines()
    assert len(stdout_lines) == 8

    # Severity tokens stay semantically accurate and never become SUCCESS.
    assert (
        f"{ANSI_GRAY}DEBUG" in stdout_lines[0] and f"{ANSI_GRAY}Diagnostic trace" in stdout_lines[0]
    )
    assert f"{ANSI_BLUE}INFO" in stdout_lines[1]
    assert (
        f"{ANSI_BLUE}INFO" in stdout_lines[2]
        and f"{ANSI_GREEN}Operation completed" in stdout_lines[2]
    )
    assert "SUCCESS" not in stdout_lines[2]
    assert f"{ANSI_GREEN}HTTP request completed" in stdout_lines[3]
    assert f"{ANSI_GREEN}status_code=200" in stdout_lines[3]
    assert f"{ANSI_CYAN}HTTP redirect completed" in stdout_lines[4]
    assert f"{ANSI_CYAN}status_code=302" in stdout_lines[4]
    assert (
        f"{ANSI_YELLOW}WARNING" in stdout_lines[5]
        and f"{ANSI_YELLOW}status_code=404" in stdout_lines[5]
    )
    assert f"{ANSI_RED}ERROR" in stdout_lines[6] and f"{ANSI_RED}status_code=503" in stdout_lines[6]
    assert f"{ANSI_BOLD_RED}CRITICAL" in stdout_lines[7]

    # Persistent file logs must remain completely free of ANSI escape sequences.
    log_path = tmp_path / "logs/app.log"
    file_content = log_path.read_text()
    assert "\x1b" not in file_content
    assert "SUCCESS" not in file_content

    # JSON output also preserves semantic severity levels without "success" level.
    log_settings.APP_ENV = "prod"
    configure_logging(log_settings)
    capsys.readouterr()
    log.info("Operation completed", outcome="success", success=True)
    json_entry = json.loads(capsys.readouterr().out.strip())
    assert json_entry["level"] == "info"

    # Viewer colorizes the plain-text log file accurately on demand.
    viewer_out = StringIO()
    exit_code = follow_file(log_path, lines=0, follow=False, colors=True, output=viewer_out)
    assert exit_code == 0
    viewer_lines = viewer_out.getvalue().splitlines()
    assert len(viewer_lines) == 9
    assert f"{ANSI_GRAY}DEBUG" in viewer_lines[0]
    assert f"{ANSI_GREEN}Operation completed" in viewer_lines[2]
    assert f"{ANSI_CYAN}status_code=302" in viewer_lines[4]
    assert f"{ANSI_YELLOW}status_code=404" in viewer_lines[5]
    assert f"{ANSI_RED}status_code=503" in viewer_lines[6]
    assert f"{ANSI_BOLD_RED}CRITICAL" in viewer_lines[7]
    assert (
        colorize_line("Traceback (most recent call last):", colors=True)
        == "Traceback (most recent call last):"
    )


def test_healthcheck_and_polling_noise_reduction(log_settings, tmp_path, capsys):
    configure_logging(log_settings)
    log = structlog.get_logger("test")
    with bound_contextvars(request_id="req-123"):
        for path in ("/health/live", "/health/ready", "/api/v1/runs"):
            log.info("HTTP request completed", path=path, status_code=200)
        log.error("HTTP request failed", path="/health/ready", status_code=503)
        log.warning("HTTP request completed", path="/health/live", status_code=200)

    stdout = capsys.readouterr().out
    entries = [json.loads(line) for line in stdout.splitlines()]
    assert len(entries) == 3
    assert [e["path"] for e in entries] == ["/api/v1/runs", "/health/ready", "/health/live"]

    content = (tmp_path / "logs/app.log").read_text()
    assert content.count("/health/live") == 1
    assert content.count("/health/ready") == 1
    assert "status_code=503" in content


async def test_middleware_reduces_healthcheck_and_poll_noise(log_settings, tmp_path):
    configure_logging(log_settings)
    status_to_send = 200

    async def inner_app(scope, receive, send):
        await send({"type": "http.response.start", "status": status_to_send, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    middleware = RequestContextMiddleware(inner_app)

    async def call_path(path: str, status: int) -> None:
        nonlocal status_to_send
        status_to_send = status
        scope = {"type": "http", "method": "GET", "path": path, "headers": []}

        async def receive():
            return {"type": "http.request", "body": b""}

        async def send(message):
            return None

        await middleware(scope, receive, send)

    run_path = "/api/v1/runs/11111111-1111-1111-1111-111111111111"
    await call_path("/health/live", 200)
    await call_path("/health/ready", 200)
    await call_path("/health/ready", 503)
    await call_path(run_path, 200)
    await call_path(run_path, 200)
    await call_path(run_path, 200)
    await call_path(run_path, 404)

    lines = (tmp_path / "logs/app.log").read_text().splitlines()
    # 200 healthchecks dropped; 503 kept; first 200 poll kept, 2 repeats dropped; 404 kept.
    assert len(lines) == 3
    assert "status_code=503" in lines[0]
    assert "status_code=200" in lines[1] and run_path in lines[1]
    assert "status_code=404" in lines[2] and run_path in lines[2]


def test_rotation_and_disable(log_settings, tmp_path):
    configure_logging(log_settings)
    (handler,) = (h for h in logging.getLogger().handlers if isinstance(h, RotatingFileHandler))
    assert (handler.maxBytes, handler.backupCount) == (10 * 1024**2, 3)
    handler.maxBytes = 120
    for i in range(6):
        logging.warning("record %d %s", i, "x" * 120)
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
    run_lines = [line for line in content.splitlines() if line.startswith(f"run:{paused['id']} | ")]
    for message in (
        "Research run started",
        "Clarification requested",
        "Research run resumed",
        "Gemini generation started",
        "Gemini generation succeeded",
        "Job search fetch started",
        "Job search page filtered",
        "Research run completed",
    ):
        assert any(message in line for line in run_lines), message

    system_lines = [line for line in content.splitlines() if line.startswith("SYSTEM | ")]
    assert any("Research worker started" in line for line in system_lines)
    assert any("Backend service ready" in line for line in system_lines)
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
    structlog.get_logger("test").info("Nested payload check", details=details)
    stdout = capsys.readouterr().out
    content = (tmp_path / "logs/app.log").read_text()
    assert "private" not in stdout + content and "secret-key" not in stdout + content
    logged = json.loads(stdout)["details"]
    assert logged["count"] == 3
    assert logged["steps"] == [{"messages": "[redacted]"}, ["[redacted]", "[redacted]"]]
    assert logged["model"]["provider_response"] == "[redacted]"
    assert details["headers"][0]["Authorization"] == "private-auth"


def test_database_credentials_and_exception_redaction(log_settings, tmp_path, capsys):
    log_settings.DATABASE_URL = "postgresql+asyncpg://dbuser:private%40pass@localhost/db"
    log_settings.TEST_DATABASE_URL = "postgresql+asyncpg://tester:test-secret@localhost/db_test"
    configure_logging(log_settings)
    structlog.get_logger("test").info(
        "Database connect test",
        data=[{"password": "other-secret"}, ("private@pass", "private%40pass")],
    )
    logging.warning("could not connect to %s", log_settings.DATABASE_URL)
    logging.warning("user=dbuser password='other-secret value' host=localhost")
    try:
        raise RuntimeError("failed with test-secret and secret-key")
    except RuntimeError:
        logging.exception("Database failure")

    stdout = capsys.readouterr().out
    content = (tmp_path / "logs/app.log").read_text()
    for value in ("dbuser", "private", "test-secret", "other-secret", "secret-key"):
        assert value not in stdout + content
    for output in (stdout, content):
        assert "RuntimeError" in output and "could not connect" in output


def test_client_diagnostics_suppresses_httpx2_and_sdks(log_settings, tmp_path, capsys):
    log_settings.LOG_LEVEL = "DEBUG"
    configure_logging(log_settings)
    logging.getLogger("httpx").info("GET https://example.org/?key=private-url")
    logging.getLogger("httpx2").info("HTTP Request: POST https://generativelanguage.googleapis.com")
    logging.getLogger("httpcore.http11").debug("headers: private-header")
    logging.getLogger("httpcore2.http11").debug("headers: private-header-2")
    logging.getLogger("langsmith.client").info("POST https://api.smith.langchain.com private")
    logging.getLogger("google_genai.models").warning("Feedback: %s", "private-response")
    try:
        raise ValueError("private-payload")
    except ValueError:
        logging.getLogger("langchain_google_genai.chat_models").exception("private-prompt")
    logging.getLogger("app.providers.llm.gemini").warning("Gemini request rejected")

    stdout = capsys.readouterr().out
    content = (tmp_path / "logs/app.log").read_text()
    for output in (stdout, content):
        assert "private" not in output and "example.org" not in output
        assert "googleapis.com" not in output and "langchain.com" not in output
        assert "google_genai.models" in output
        assert "ValueError" in output and "Gemini request rejected" in output
    assert [json.loads(line)["level"] for line in stdout.splitlines()] == [
        "warning",
        "error",
        "warning",
    ]
