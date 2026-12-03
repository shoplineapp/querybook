#!/usr/bin/env python3
"""Query Querybook through its token-authenticated REST API (stdlib only)."""

import argparse
from http.client import HTTPException
import ipaddress
import json
import math
import os
from pathlib import Path
import ssl
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, HTTPSHandler, Request


STATUS_NAMES = {
    0: "initialized",
    1: "delivered",
    2: "running",
    3: "done",
    4: "error",
    5: "cancel",
    6: "pending_review",
    7: "rejected",
}


class CLIError(Exception):
    def __init__(self, kind, message, **details):
        super().__init__(message)
        self.error = {"type": kind, "message": message, **details}


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise CLIError("usage", message)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Tokens must never follow a redirect to a login page or another host.
        return None


def positive_int(value):
    number = int(value)
    if number <= 0:
        raise ValueError("must be positive")
    return number


def positive_seconds(value):
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError("must be a finite positive number")
    return number


def parse_args(argv):
    parser = Parser(description=__doc__)
    parser.add_argument("--host", default=os.environ.get("QUERYBOOK_HOST"))
    parser.add_argument("--token-file", default=os.environ.get("QUERYBOOK_TOKEN_FILE"))
    parser.add_argument(
        "--cert",
        default=os.environ.get("QUERYBOOK_CERT"),
        help="Teleport client certificate path",
    )
    parser.add_argument(
        "--key",
        default=os.environ.get("QUERYBOOK_KEY"),
        help="Teleport client private key path",
    )
    parser.add_argument(
        "--ca", default=os.environ.get("QUERYBOOK_CA"), help="Optional CA bundle path"
    )
    parser.add_argument("--request-timeout", type=positive_seconds, default=30)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("environments", help="List accessible environments")
    engines = commands.add_parser(
        "engines",
        help="List engines in an environment",
        description="List engines in an environment returned by `environments`.",
    )
    engines.add_argument(
        "--environment-id",
        type=positive_int,
        help="Environment ID from the environments command",
    )
    query = commands.add_parser("query", help="Submit SQL and fetch results")
    engine = query.add_mutually_exclusive_group(required=True)
    engine.add_argument("--engine-id", type=positive_int)
    engine.add_argument("--engine", help="Exact engine name in accessible environments")
    sql = query.add_mutually_exclusive_group()
    sql.add_argument("--sql")
    sql.add_argument("--file", help="SQL file; otherwise read SQL from stdin")
    query.add_argument(
        "--no-wait",
        action="store_true",
        help="Return after submission; use status and results with the execution ID later",
    )
    query.add_argument(
        "--wait-timeout",
        type=positive_seconds,
        default=300,
        help="Maximum seconds to wait for a result (default: %(default)s)",
    )
    limit_help = "Maximum result rows; inspect truncated and stored_row_count to tell if more remain (default: %(default)s)"
    for name, help_text in (
        ("status", "Show execution status"),
        ("results", "Fetch completed results"),
        ("error", "Show execution error"),
        ("cancel", "Request execution cancellation"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("execution_id", type=positive_int)
        if name == "results":
            command.add_argument(
                "--limit",
                type=positive_int,
                default=1000,
                help=limit_help,
            )
    query.add_argument(
        "--limit",
        type=positive_int,
        default=1000,
        help=limit_help,
    )
    args = parser.parse_args(argv)
    if args.command == "engines" and args.environment_id is None:
        parser.error("Run 'environments' first to get an environment ID")
    if not args.host or not args.token_file:
        parser.error(
            "--host and --token-file (or their environment variables) are required"
        )
    if bool(args.cert) != bool(args.key):
        parser.error("--cert and --key must be provided together")
    return args


class Client:
    def __init__(self, args, token):
        try:
            host = urlsplit(args.host)
            host.port  # Validate malformed or out-of-range ports before sending a request.
        except ValueError as exc:
            raise CLIError("usage", str(exc)) from exc
        loopback = host.hostname == "localhost"
        try:
            loopback = loopback or ipaddress.ip_address(host.hostname).is_loopback
        except ValueError:
            pass
        if (
            not host.hostname
            or host.username is not None
            or host.password is not None
            or host.query
            or host.fragment
            or host.scheme not in ("http", "https")
            or (host.scheme == "http" and not loopback)
        ):
            raise CLIError(
                "usage",
                "Use an HTTPS host, or HTTP on loopback only; no URL credentials/query/fragment",
            )
        context = ssl.create_default_context(cafile=args.ca)
        if args.cert:
            context.load_cert_chain(args.cert, args.key)
        self.opener = build_opener(NoRedirect(), HTTPSHandler(context=context))
        self.host = args.host.rstrip("/")
        self.token = token
        self.timeout = args.request_timeout

    def request(self, path, params=None, body=None, timeout=None, method=None):
        url = self.host + "/ds/" + path
        if params is not None:
            url += "?" + urlencode({"params": json.dumps(params)})
        headers = {"api-access-token": self.token}
        if body is not None:
            headers["Content-Type"] = "application/json"
        request = Request(
            url,
            method=method,
            data=json.dumps(body).encode("utf-8") if body is not None else None,
            headers=headers,
        )
        try:
            try:
                with self.opener.open(
                    request, timeout=timeout or self.timeout
                ) as response:
                    payload = json.load(response)
            except HTTPError as exc:
                with exc:
                    try:
                        message = json.load(exc).get("error", exc.reason)
                    except (ValueError, AttributeError, UnicodeError):
                        message = str(exc.reason)
                if 300 <= exc.code < 400:
                    message = (
                        "Redirect refused; check the host and Teleport app credentials"
                    )
                raise CLIError("http", str(message), http_status=exc.code) from exc
        except (URLError, OSError, HTTPException) as exc:
            message = str(exc)
            if body is not None:
                message += "; submission may have succeeded: check Querybook history before resubmitting"
            raise CLIError("connection", message) from exc
        except (ValueError, UnicodeError) as exc:
            raise CLIError("invalid_response", "Querybook did not return JSON") from exc
        if not isinstance(payload, dict) or "data" not in payload:
            raise CLIError("invalid_response", "Querybook response has no data field")
        return payload["data"]

    def environments(self):
        visible, accessible = self.request("user/environment/")
        return [
            environment for environment in visible if environment["id"] in accessible
        ]

    def resolve_engine(self, name):
        engines = {}
        for environment in self.environments():
            for engine in self.request(
                "query_engine/", {"environment_id": environment["id"]}
            ):
                engines[engine["id"]] = {"id": engine["id"], "name": engine["name"]}
        candidates = sorted(
            engines.values(), key=lambda engine: (engine["name"], engine["id"])
        )
        matches = [engine for engine in candidates if engine["name"] == name]
        if len(matches) != 1:
            raise CLIError(
                "engine_not_found" if not matches else "ambiguous_engine",
                f"Expected one accessible engine named {name!r}; found {len(matches)}",
                candidates=matches or candidates,
            )
        return matches[0]["id"]

    def execution(self, execution_id, timeout=None):
        execution = self.request(f"query_execution/{execution_id}/", timeout=timeout)
        if (
            not isinstance(execution, dict)
            or execution.get("status") not in STATUS_NAMES
        ):
            raise CLIError(
                "invalid_response", "Missing execution or unknown execution status"
            )
        return {**execution, "status_name": STATUS_NAMES[execution["status"]]}

    def results(self, execution, limit):
        if execution["status"] != 3:
            raise CLIError("not_ready", "Results require a completed execution")
        statements = []
        for statement in sorted(
            execution["statement_executions"],
            key=lambda item: item["statement_range_start"],
        ):
            has_result = bool(statement["result_path"])
            result = (
                self.request(
                    f"statement_execution/{statement['id']}/result/", {"limit": limit}
                )
                if has_result
                else []
            )
            rows = result[1:]
            # Querybook counts the CSV header as one stored row.
            stored_rows = max(0, statement["result_row_count"] - 1) if has_result else 0
            statements.append(
                {
                    "statement_id": statement["id"],
                    "columns": result[0] if result else [],
                    "rows": rows,
                    "row_count": len(rows),
                    "stored_row_count": stored_rows,
                    "truncated": len(rows) < stored_rows,
                    "has_result": has_result,
                }
            )
        return {"execution": execution, "statements": statements}


def run(args, client):
    if args.command == "environments":
        return client.environments()
    if args.command == "engines":
        return client.request("query_engine/", {"environment_id": args.environment_id})
    if args.command == "error":
        return client.request(f"query_execution/{args.execution_id}/error/")
    if args.command == "cancel":
        client.request(f"query_execution/{args.execution_id}/", method="DELETE")
        return {"execution_id": args.execution_id, "cancel_requested": True}
    if args.command in ("status", "results"):
        execution = client.execution(args.execution_id)
        return (
            execution
            if args.command == "status"
            else client.results(execution, args.limit)
        )

    sql = args.sql
    if sql is None:
        sql = (
            Path(args.file).read_text(encoding="utf-8")
            if args.file
            else sys.stdin.read()
        )
    if not sql.strip():
        raise CLIError("usage", "SQL is empty; provide --sql, --file, or stdin")
    engine_id = (
        args.engine_id
        if args.engine_id is not None
        else client.resolve_engine(args.engine)
    )
    execution = client.request(
        "query_execution/", body={"query": sql, "engine_id": engine_id}
    )
    args.execution_id = execution["id"]
    if args.no_wait:
        return {**execution, "status_name": STATUS_NAMES[execution["status"]]}
    deadline = time.monotonic() + args.wait_timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise CLIError(
                "timeout",
                f"Wait timed out; use status/results, or cancel {args.execution_id} to request cancellation",
            )
        execution = client.execution(
            args.execution_id, timeout=min(remaining, client.timeout)
        )
        status = execution["status"]
        if status == 3:
            return client.results(execution, args.limit)
        if status == 4:
            error = client.request(f"query_execution/{args.execution_id}/error/")
            raise CLIError("query", "Query execution failed", details=error)
        if status in (5, 7):
            raise CLIError("query", f"Query execution {STATUS_NAMES[status]}")
        if status == 6:
            return execution
        time.sleep(min(2, max(0, deadline - time.monotonic())))


def main(argv=None):
    token = ""
    args = None
    try:
        args = parse_args(argv)
        token = Path(args.token_file).read_text(encoding="utf-8").strip()
        if not token or "\n" in token or "\r" in token:
            raise CLIError("usage", "The token file must contain one nonempty token")
        result = {"ok": True, "data": run(args, Client(args, token))}
        code = 0
    except (CLIError, OSError, ValueError) as exc:
        error = (
            exc.error
            if isinstance(exc, CLIError)
            else {"type": "client", "message": str(exc)}
        )
        result = {"ok": False, "error": error}
        if args is not None and hasattr(args, "execution_id"):
            result["execution_id"] = args.execution_id
        code = 2 if error["type"] == "usage" else 1
    # Redact even if an upstream error or result echoes the request token.
    output = json.dumps(result, ensure_ascii=False)
    if token:
        output = output.replace(
            json.dumps(token, ensure_ascii=False)[1:-1], "[REDACTED]"
        )
    print(output)
    return code


if __name__ == "__main__":
    sys.exit(main())
