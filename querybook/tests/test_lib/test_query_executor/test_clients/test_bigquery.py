import json
from importlib import import_module
from unittest import mock

import pytest

pytest.importorskip(
    "google.cloud.bigquery", reason="BigQuery client tests require the optional SDK"
)
bigquery = import_module("lib.query_executor.clients.bigquery")


@pytest.fixture
def bigquery_api(monkeypatch):
    # Both construction paths reach Google's client; no network or real keys are used.
    with mock.patch("google.cloud.bigquery.Client") as client, mock.patch(
        "google.cloud.bigquery.dbapi.connect"
    ) as connect, mock.patch(
        "google.oauth2.service_account.Credentials.from_service_account_info"
    ) as service_credentials:
        monkeypatch.setattr(bigquery, "Client", client)
        service_credentials.return_value.project_id = "credential-project"
        yield client, connect, service_credentials


def test_google_sso_passes_user_credentials_and_project(bigquery_api):
    client, connect, service_credentials = bigquery_api
    tokens = {
        "token": "test-access",
        "refresh_token": "test-refresh",
        "token_uri": "https://oauth2.googleapis.com/token",
        "client_id": "test-client",
        "client_secret": "test-secret",
        "scopes": ["openid", "bigquery"],
    }
    instance = bigquery.BigQueryClient(
        auth_method="google_sso",
        project_id="user-project",
        user_oauth_credentials=tokens,
    )
    kwargs = client.call_args.kwargs
    assert kwargs["project"] == "user-project"
    credentials = kwargs["credentials"]
    assert credentials.token == tokens["token"]
    assert credentials.refresh_token == tokens["refresh_token"]
    assert credentials.token_uri == tokens["token_uri"]
    assert credentials.client_id == tokens["client_id"]
    assert credentials.client_secret == tokens["client_secret"]
    assert credentials.scopes == tokens["scopes"]
    service_credentials.assert_not_called()
    connect.assert_called_once_with(client=client.return_value)
    assert instance._conn is connect.return_value


def test_google_sso_requires_project(bigquery_api):
    client, connect, _ = bigquery_api
    with pytest.raises(ValueError, match="project_id is required"):
        bigquery.BigQueryClient(
            auth_method="google_sso", user_oauth_credentials={"token": "test-access"}
        )
    client.assert_not_called()
    connect.assert_not_called()


@pytest.mark.parametrize(
    "project_id,expected_project",
    [(None, "credential-project"), ("override", "override")],
)
def test_service_account_json_remains_supported(
    bigquery_api, project_id, expected_project
):
    client, connect, service_credentials = bigquery_api
    account = {"type": "service_account", "project_id": "credential-project"}
    instance = bigquery.BigQueryClient(
        project_id=project_id, google_credentials_json=json.dumps(account)
    )
    service_credentials.assert_called_once_with(account)
    client.assert_called_once_with(
        credentials=service_credentials.return_value, project=expected_project
    )
    connect.assert_called_once_with(client=client.return_value)
    assert instance._conn is connect.return_value


def test_google_sso_client_error_does_not_fall_back_to_service_account(bigquery_api):
    client, connect, service_credentials = bigquery_api
    client.side_effect = RuntimeError("invalid oauth credentials")
    with pytest.raises(ValueError, match="Google SSO authentication failed"):
        bigquery.BigQueryClient(
            auth_method="google_sso",
            project_id="user-project",
            user_oauth_credentials={"token": "test-access"},
            google_credentials_json='{"project_id": "unused"}',
        )
    client.assert_called_once()
    service_credentials.assert_not_called()
    connect.assert_not_called()


def test_service_account_without_credentials_fails(bigquery_api):
    client, connect, _ = bigquery_api
    with pytest.raises(ValueError, match="No BigQuery credentials found"):
        bigquery.BigQueryClient()
    client.assert_not_called()
    connect.assert_not_called()
