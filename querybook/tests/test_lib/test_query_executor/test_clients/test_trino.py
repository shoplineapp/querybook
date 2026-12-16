from importlib import import_module
from unittest import mock

import pytest

pytest.importorskip("trino", reason="Trino client tests require the optional SDK")
TrinoClient = import_module("lib.query_executor.clients.trino").TrinoClient


@pytest.mark.parametrize(
    "impersonate,proxy_user,expected_user",
    [
        (None, "alice", "service"),
        (False, "alice", "service"),
        (True, "alice", "alice"),
        (True, None, "service"),
    ],
)
def test_impersonation_controls_session_user(impersonate, proxy_user, expected_user):
    options = {} if impersonate is None else {"impersonate": impersonate}
    with mock.patch("trino.dbapi.connect") as connect:
        TrinoClient(
            "trino://localhost:8080/hive/default?SSL=true",
            username="service",
            password="local-test-password",
            proxy_user=proxy_user,
            **options,
        )
    assert connect.call_args.kwargs["user"] == expected_user
    # The query identity changes, while HTTP authentication keeps the service account.
    assert connect.call_args.kwargs["auth"]._username == "service"
