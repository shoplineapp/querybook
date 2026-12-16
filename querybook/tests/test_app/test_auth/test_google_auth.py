from datetime import datetime, timedelta
from unittest import mock
from urllib.parse import parse_qs, urlparse

import flask_login
import pytest
from flask import Flask, session

from app.auth import google_auth as google_auth_module
from app.auth.utils import AuthenticationError
from clients import google_client
from env import QuerybookSettings
from logic.google_oauth import get_google_oauth_token


@pytest.fixture
def google_auth(monkeypatch):
    monkeypatch.setattr(QuerybookSettings, "PUBLIC_URL", "http://localhost")
    monkeypatch.setattr(QuerybookSettings, "OAUTH_CLIENT_ID", "test-client")
    monkeypatch.setattr(QuerybookSettings, "OAUTH_CLIENT_SECRET", "test-secret")
    monkeypatch.setattr(google_client, "_cached_google_oauth_config", None)
    discovery = {
        "authorization_endpoint": "https://accounts.invalid/auth",
        "token_endpoint": "https://accounts.invalid/token",
        "userinfo_endpoint": "https://accounts.invalid/profile",
    }

    def google_response(url, **kwargs):
        payload = (
            discovery
            if url == google_client.GOOGLE_AUTH_CONFIG
            else {"email": "oauth-regression@example.invalid"}
        )
        return mock.Mock(status_code=200, json=mock.Mock(return_value=payload))

    manager = google_auth_module.GoogleLoginManager()
    app = Flask(__name__)
    app.secret_key = "local-test-secret"
    manager.login_manager.init_app(app)
    with mock.patch("requests.get", side_effect=google_response) as get, mock.patch(
        "requests_oauthlib.OAuth2Session.fetch_token"
    ) as exchange:
        yield manager, app, exchange, get


def test_authorization_requests_offline_consent_and_bigquery_scope(google_auth):
    url, _ = google_auth_module.oauth_authorization_url()
    params = parse_qs(urlparse(url).query)
    assert params["access_type"] == ["offline"]
    assert params["prompt"] == ["consent"]
    assert params["client_id"] == ["test-client"]
    assert "https://www.googleapis.com/auth/bigquery" in params["scope"][0].split()


def test_callback_persists_full_token_response_and_logs_in(
    google_auth, google_oauth_user
):
    manager, app, exchange, get = google_auth
    exchange.return_value = {
        "access_token": "test-access",
        "refresh_token": "test-refresh",
        "expires_in": 1800,
    }
    before = datetime.utcnow()
    with app.test_request_context("/oauth2callback?code=test-code"):
        session["next"] = "/saved-query/"
        response = manager.oauth_callback()
        assert flask_login.current_user.id == google_oauth_user
        assert session["_user_id"] == str(google_oauth_user)
        assert "next" not in session
        assert response.location == "/saved-query/"
        token = get_google_oauth_token(google_oauth_user)
        assert token.access_token == "test-access"
        assert token.refresh_token == "test-refresh"
        assert token.scope == ",".join(manager.oauth_config["scope"])
        assert before + timedelta(seconds=1800) <= token.expires_at
        assert token.expires_at <= datetime.utcnow() + timedelta(seconds=1800)

    exchange.assert_called_once_with(
        token_url="https://accounts.invalid/token",
        client_id="test-client",
        code="test-code",
        client_secret="test-secret",
    )
    assert (
        mock.call(
            "https://accounts.invalid/profile",
            headers={"Authorization": "Bearer test-access"},
        )
        in get.call_args_list
    )
    assert get_google_oauth_token(google_oauth_user).refresh_token == "test-refresh"


def test_null_token_response_is_rejected(google_auth):
    manager, _, exchange, _ = google_auth
    exchange.return_value = None
    with pytest.raises(AuthenticationError, match="Null response"):
        manager._fetch_access_token("test-code")
