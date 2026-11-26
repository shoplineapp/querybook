import importlib.util
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading

import pytest


spec = importlib.util.spec_from_file_location(
    "querybook_cli", Path(__file__).parents[2] / "scripts/querybook_cli.py"
)
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)

TOKEN = "test-secret-token"


@pytest.fixture
def api(tmp_path):
    calls = []
    responses = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.respond()

        def do_POST(self):
            self.respond()

        def do_DELETE(self):
            self.respond()

        def respond(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            calls.append(
                (
                    self.path,
                    self.headers.get("api-access-token"),
                    body,
                    self.command,
                    self.headers.get("Content-Type"),
                )
            )
            status, payload = responses.pop(0)
            self.send_response(status)
            if status == 302:
                self.send_header("Location", "/token-must-not-follow/")
            if isinstance(payload, bytes):
                # Advertise more bytes than are sent, then close the connection.
                self.send_header("Content-Length", str(len(payload) + 100))
                self.close_connection = True
            else:
                payload = (
                    payload.encode()
                    if isinstance(payload, str)
                    else json.dumps(payload).encode()
                )
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    token_file = tmp_path / "token"
    token_file.write_text(TOKEN)
    argv = [
        "--host",
        f"http://127.0.0.1:{server.server_port}",
        "--token-file",
        str(token_file),
    ]
    yield argv, responses, calls
    server.shutdown()
    server.server_close()
    thread.join()


def invoke(argv, capsys):
    code = cli.main(argv)
    captured = capsys.readouterr()
    assert captured.err == ""
    assert TOKEN not in captured.out
    return code, json.loads(captured.out)


def test_help_explains_async_queries_limits_and_environment_ids(api, capsys):
    argv, _, _ = api
    for command, expected in [
        (
            ["--help"],
            ["List accessible environments", "List engines in an environment"],
        ),
        (
            ["query", "--help"],
            [
                "--limit",
                "truncated",
                "stored_row_count",
                "--no-wait",
                "status and results",
                "--wait-timeout",
            ],
        ),
        (["results", "--help"], ["--limit", "truncated", "stored_row_count"]),
        (["engines", "--help"], ["--environment-id", "environments"]),
    ]:
        with pytest.raises(SystemExit) as exc_info:
            cli.main(argv + command)
        assert exc_info.value.code == 0
        help_text = capsys.readouterr().out
        assert all(text in help_text for text in expected)


def test_discovery_uses_token_and_json_params(api, capsys):
    from urllib.parse import parse_qs, urlsplit

    argv, responses, calls = api
    responses.append((200, {"data": [[{"id": 1}, {"id": 2}], [1]]}))
    assert invoke(argv + ["environments"], capsys) == (
        0,
        {"ok": True, "data": [{"id": 1}]},
    )
    responses.append((200, {"data": [{"id": 9}]}))
    assert invoke(argv + ["engines", "--environment-id", "1"], capsys)[0] == 0
    assert all(call[1] == TOKEN for call in calls)
    assert json.loads(parse_qs(urlsplit(calls[1][0]).query)["params"][0]) == {
        "environment_id": 1
    }


def test_query_returns_ordered_statements_and_empty_rows(api, capsys):
    argv, responses, calls = api
    execution = {
        "id": 21,
        "status": 3,
        "statement_executions": [
            {
                "id": 32,
                "statement_range_start": 20,
                "result_path": "db://32",
                "result_row_count": 1,
            },
            {
                "id": 31,
                "statement_range_start": 0,
                "result_path": "db://31",
                "result_row_count": 3,
            },
        ],
    }
    responses.extend(
        [
            (200, {"data": {"id": 21, "status": 0}}),
            (200, {"data": execution}),
            (200, {"data": [["x", "x"], ["1", "2"]]}),
            (200, {"data": [["empty"]]}),
        ]
    )
    code, output = invoke(
        argv
        + ["query", "--engine-id", "9", "--sql", "SELECT 1; SELECT 2", "--limit", "1"],
        capsys,
    )
    assert code == 0
    assert json.loads(calls[0][2]) == {"engine_id": 9, "query": "SELECT 1; SELECT 2"}
    first, empty = output["data"]["statements"]
    assert first == {
        "statement_id": 31,
        "columns": ["x", "x"],
        "rows": [["1", "2"]],
        "row_count": 1,
        "stored_row_count": 2,
        "truncated": True,
        "has_result": True,
    }
    assert empty["columns"] == ["empty"] and empty["rows"] == []
    assert empty["stored_row_count"] == 0 and not empty["truncated"]


def test_failed_query_fetches_error_and_redacts_token(api, capsys):
    argv, responses, calls = api
    responses.extend(
        [
            (200, {"data": {"id": 21, "status": 0}}),
            (200, {"data": {"id": 21, "status": 4}}),
            (200, {"data": {"error_message": "bad SQL " + TOKEN}}),
        ]
    )
    code, output = invoke(argv + ["query", "--engine-id", "9", "--sql", "bad"], capsys)
    assert code == 1 and output["execution_id"] == 21
    assert output["error"]["details"]["error_message"] == "bad SQL [REDACTED]"
    assert calls[-1][0] == "/ds/query_execution/21/error/"


def test_wait_timeout_keeps_execution_for_later_results(api, capsys):
    argv, responses, _ = api
    responses.extend(
        [
            (200, {"data": {"id": 21, "status": 0}}),
            (200, {"data": {"id": 21, "status": 2}}),
        ]
    )
    code, output = invoke(
        argv
        + ["query", "--engine-id", "9", "--sql", "SELECT 1", "--wait-timeout", "0.1"],
        capsys,
    )
    assert code == 1 and output["error"]["type"] == "timeout"
    assert "cancel 21" in output["error"]["message"]
    assert output["execution_id"] == 21
    responses.append(
        (200, {"data": {"id": 21, "status": 3, "statement_executions": []}})
    )
    code, output = invoke(argv + ["results", "21"], capsys)
    assert code == 0 and output["data"]["execution"]["id"] == 21


@pytest.mark.parametrize(
    "status,payload,kind",
    [
        (403, {"error": "denied " + TOKEN}, "http"),
        (302, "login", "http"),
        (200, "<html>login</html>", "invalid_response"),
    ],
)
def test_http_failures_are_json_and_do_not_follow_redirects(
    api, capsys, status, payload, kind
):
    argv, responses, calls = api
    responses.append((status, payload))
    code, output = invoke(argv + ["environments"], capsys)
    assert code == 1 and output["error"]["type"] == kind
    assert len(calls) == 1


@pytest.mark.parametrize(
    "stage,status",
    [
        ("discovery", 200),
        ("submission", 200),
        ("poll", 200),
        ("submission", 403),
        ("poll", 403),
    ],
)
def test_truncated_http_body_preserves_json_and_submission_context(
    api, capsys, stage, status
):
    argv, responses, calls = api
    if stage == "poll":
        responses.append((200, {"data": {"id": 21, "status": 0}}))
    responses.append((status, b'{"data":'))
    command = (
        ["environments"]
        if stage == "discovery"
        else ["query", "--engine-id", "9", "--sql", "SELECT 1"]
    )
    code, output = invoke(argv + command, capsys)
    assert code == 1 and output["error"]["type"] == "connection"
    assert ("submission may have succeeded" in output["error"]["message"]) == (
        stage == "submission"
    )
    assert output.get("execution_id") == (21 if stage == "poll" else None)
    assert len(calls) == (2 if stage == "poll" else 1)


def test_connection_failure_and_usage_are_json(api, capsys, monkeypatch):
    argv, _, _ = api

    def unavailable(*args, **kwargs):
        raise cli.URLError("connection refused")

    monkeypatch.setattr(
        cli,
        "build_opener",
        lambda *args: type("Unavailable", (), {"open": unavailable})(),
    )
    code, output = invoke(argv + ["environments"], capsys)
    assert code == 1 and output["error"]["type"] == "connection"
    code, output = invoke(argv + ["engines"], capsys)
    assert code == 2 and output["error"]["type"] == "usage"
    assert "Run 'environments' first" in output["error"]["message"]
    code, output = invoke(argv + ["--host", "http://[invalid", "environments"], capsys)
    assert code == 2 and output["error"]["type"] == "usage"


def test_cancel_sends_delete_without_claiming_completion(api, capsys):
    argv, responses, calls = api
    responses.append((200, {"data": None}))
    code, output = invoke(argv + ["cancel", "21"], capsys)
    assert code == 0
    assert output["data"] == {"execution_id": 21, "cancel_requested": True}
    assert calls[0][0] == "/ds/query_execution/21/" and calls[0][3] == "DELETE"
    assert calls[0][2] == b"" and calls[0][4] is None


@pytest.mark.parametrize(
    "second_id,requested,expected_type",
    [
        (9, "reader", None),
        (9, "missing", "engine_not_found"),
        (10, "reader", "ambiguous_engine"),
    ],
)
def test_engine_names_deduplicate_ids_and_report_candidates(
    api, capsys, second_id, requested, expected_type
):
    argv, responses, calls = api
    responses.extend(
        [
            (200, {"data": [[{"id": 1}, {"id": 2}, {"id": 3}], [1, 2]]}),
            (200, {"data": [{"id": 9, "name": "reader"}]}),
            (200, {"data": [{"id": second_id, "name": "reader"}]}),
        ]
    )
    if expected_type is None:
        responses.append((200, {"data": {"id": 21, "status": 0}}))
    code, output = invoke(
        argv + ["query", "--engine", requested, "--sql", "SELECT 1", "--no-wait"],
        capsys,
    )
    if expected_type is None:
        assert code == 0 and json.loads(calls[-1][2])["engine_id"] == 9
    else:
        assert code == 1 and output["error"]["type"] == expected_type
        assert output["error"]["candidates"] == (
            [{"id": 9, "name": "reader"}]
            if second_id == 9
            else [{"id": 9, "name": "reader"}, {"id": 10, "name": "reader"}]
        )
        assert all(call[3] == "GET" for call in calls)
    assert len([call for call in calls if call[0].startswith("/ds/query_engine/")]) == 2


def test_teleport_env_defaults_allow_explicit_overrides(api, monkeypatch):
    argv, _, _ = api
    monkeypatch.setenv("QUERYBOOK_CERT", "env-cert")
    monkeypatch.setenv("QUERYBOOK_KEY", "env-key")
    monkeypatch.setenv("QUERYBOOK_CA", "env-ca")
    args = cli.parse_args(argv + ["environments"])
    assert (args.cert, args.key, args.ca) == ("env-cert", "env-key", "env-ca")
    args = cli.parse_args(
        argv
        + [
            "--cert",
            "flag-cert",
            "--key",
            "flag-key",
            "--ca",
            "flag-ca",
            "environments",
        ]
    )
    assert (args.cert, args.key, args.ca) == ("flag-cert", "flag-key", "flag-ca")
