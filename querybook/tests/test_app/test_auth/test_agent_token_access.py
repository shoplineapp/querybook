from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.auth import permission
from app.datasource import RequestException
from app.flask_app import flask_app
from access_control_plugin import check_restricted_query_access


@pytest.mark.parametrize(
    "engine_id,headers,denied",
    [
        (1, {"api-access-token": "local-token"}, False),
        (2, {"api-access-token": "local-token"}, True),
        (2, {}, False),
    ],
)
def test_token_engine_allowlist(monkeypatch, engine_id, headers, denied):
    monkeypatch.setattr(permission.QuerybookSettings, "SAFE_QUERY_ENGINES", [1])
    monkeypatch.setattr(
        permission, "check_restricted_query_access", check_restricted_query_access
    )
    with flask_app.test_request_context(headers=headers):
        if denied:
            with pytest.raises(RequestException) as error:
                permission.verify_safe_query_engine_access([engine_id])
            assert error.value.status_code == 403
        else:
            permission.verify_safe_query_engine_access([engine_id])


def test_create_execution_route_rejects_before_creating_history(
    flask_client, fake_user, monkeypatch
):
    from datasources import query_execution

    session = MagicMock()
    session.query.return_value.join.return_value.filter.return_value = [(1,)]
    context = MagicMock()
    context.__enter__.return_value = session
    monkeypatch.setattr(query_execution, "DBSession", lambda: context)
    monkeypatch.setattr(permission.QuerybookSettings, "SAFE_QUERY_ENGINES", [1])
    monkeypatch.setattr(
        permission, "check_restricted_query_access", check_restricted_query_access
    )
    monkeypatch.setattr(
        permission, "current_user", SimpleNamespace(environment_ids=[1])
    )
    create = MagicMock()
    monkeypatch.setattr(query_execution.logic, "create_query_execution", create)
    response = flask_client.post(
        "/ds/query_execution/",
        json={"query": "SELECT 1", "engine_id": 2},
        headers={"api-access-token": "local-token"},
    )
    assert response.status_code == 403
    assert "not allowed" in response.json["error"]
    create.assert_not_called()
