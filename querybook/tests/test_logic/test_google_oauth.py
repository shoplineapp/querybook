from datetime import datetime, timedelta
from unittest import mock

import pytest
import requests

from app.db import DBSession
from env import QuerybookSettings
from logic import google_oauth
from models.google_oauth import GoogleOAuthToken


@pytest.fixture
def stored_token(google_oauth_user, monkeypatch):
    monkeypatch.setattr(QuerybookSettings, "OAUTH_CLIENT_ID", "test-client")
    monkeypatch.setattr(QuerybookSettings, "OAUTH_CLIENT_SECRET", "test-secret")
    google_oauth.create_or_update_google_oauth_token(
        google_oauth_user, "old-access", "old-refresh", scope="openid,bigquery"
    )
    return google_oauth_user


def test_create_token_persists_model_fields(google_oauth_user):
    before = datetime.utcnow()
    google_oauth.create_or_update_google_oauth_token(
        google_oauth_user, "access", "refresh", expires_in=600, scope="openid,bigquery"
    )
    token = google_oauth.get_google_oauth_token(google_oauth_user)
    assert token.uid == google_oauth_user
    assert token.access_token == "access"
    assert token.refresh_token == "refresh"
    assert token.scope == "openid,bigquery"
    assert before + timedelta(seconds=600) <= token.expires_at
    assert token.expires_at <= datetime.utcnow() + timedelta(seconds=600)


@pytest.mark.parametrize(
    "refresh_token,scope,expected_refresh,expected_scope",
    [
        (None, None, "old-refresh", "openid,bigquery"),
        ("new-refresh", "bigquery", "new-refresh", "bigquery"),
    ],
)
def test_update_token_preserves_or_replaces_refresh_and_scope(
    stored_token, refresh_token, scope, expected_refresh, expected_scope
):
    original = google_oauth.get_google_oauth_token(stored_token)
    before = datetime.utcnow()
    google_oauth.create_or_update_google_oauth_token(
        stored_token, "new-access", refresh_token, expires_in=1200, scope=scope
    )
    updated = google_oauth.get_google_oauth_token(stored_token)
    assert updated.id == original.id
    assert updated.access_token == "new-access"
    assert updated.refresh_token == expected_refresh
    assert updated.scope == expected_scope
    assert before + timedelta(seconds=1200) <= updated.expires_at
    assert updated.expires_at <= datetime.utcnow() + timedelta(seconds=1200)
    assert updated.updated_at >= original.updated_at
    with DBSession() as session:
        assert session.query(GoogleOAuthToken).filter_by(uid=stored_token).count() == 1


def test_credentials_include_user_tokens_scopes_and_client_settings(stored_token):
    assert google_oauth.get_google_credentials_for_user(stored_token) == {
        "token": "old-access",
        "refresh_token": "old-refresh",
        "token_uri": "https://oauth2.googleapis.com/token",
        "client_id": "test-client",
        "client_secret": "test-secret",
        "scopes": ["openid", "bigquery"],
    }
    assert google_oauth.get_google_credentials_for_user(stored_token + 10000) is None


def test_delete_only_target_user_token_and_report_missing(stored_token):
    assert google_oauth.delete_google_oauth_token(stored_token + 10000) is False
    assert google_oauth.get_google_oauth_token(stored_token) is not None
    assert google_oauth.delete_google_oauth_token(stored_token) is True
    assert google_oauth.get_google_oauth_token(stored_token) is None
    assert google_oauth.delete_google_oauth_token(stored_token) is False


@pytest.mark.parametrize("expires_in,response_expires_in", [(-60, 1800), (240, None)])
def test_refresh_expired_or_expiring_token_updates_database(
    stored_token, expires_in, response_expires_in
):
    with DBSession() as session:
        token = session.query(GoogleOAuthToken).filter_by(uid=stored_token).one()
        token.expires_at = datetime.utcnow() + timedelta(seconds=expires_in)
        session.commit()
    payload = {"access_token": "refreshed-access"}
    if response_expires_in is not None:
        payload["expires_in"] = response_expires_in
    response = mock.Mock(status_code=200, json=mock.Mock(return_value=payload))
    before = datetime.utcnow()
    with mock.patch("requests.post", return_value=response) as post:
        google_oauth.refresh_google_token_if_needed(stored_token)
    post.assert_called_once_with(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": "test-client",
            "client_secret": "test-secret",
            "refresh_token": "old-refresh",
            "grant_type": "refresh_token",
        },
    )
    updated = google_oauth.get_google_oauth_token(stored_token)
    assert updated.access_token == "refreshed-access"
    assert updated.refresh_token == "old-refresh"
    assert updated.scope == "openid,bigquery"
    ttl = response_expires_in if response_expires_in is not None else 3600
    assert before + timedelta(seconds=ttl) <= updated.expires_at
    assert updated.expires_at <= datetime.utcnow() + timedelta(seconds=ttl)


@pytest.mark.parametrize("reason", ["no_refresh_token", "not_expiring", "no_expiry"])
def test_refresh_skips_unneeded_network_request(stored_token, reason):
    with DBSession() as session:
        token = session.query(GoogleOAuthToken).filter_by(uid=stored_token).one()
        token.expires_at = datetime.utcnow() - timedelta(seconds=60)
        if reason == "no_refresh_token":
            token.refresh_token = None
        elif reason == "not_expiring":
            token.expires_at = datetime.utcnow() + timedelta(seconds=3600)
        else:
            token.expires_at = None
        session.commit()
    with mock.patch("requests.post") as post:
        result = google_oauth.refresh_google_token_if_needed(stored_token)
    assert result.access_token == "old-access"
    post.assert_not_called()


def test_refresh_without_stored_token_returns_none(google_oauth_user):
    with mock.patch("requests.post") as post:
        assert google_oauth.refresh_google_token_if_needed(google_oauth_user) is None
    post.assert_not_called()


@pytest.mark.parametrize("failure", [401, requests.RequestException("offline")])
def test_refresh_failure_preserves_stored_credentials(stored_token, failure):
    with DBSession() as session:
        token = session.query(GoogleOAuthToken).filter_by(uid=stored_token).one()
        token.expires_at = datetime.utcnow() - timedelta(seconds=60)
        session.commit()
    kwargs = (
        {"side_effect": failure}
        if isinstance(failure, Exception)
        else {"return_value": mock.Mock(status_code=failure)}
    )
    with mock.patch("requests.post", **kwargs):
        result = google_oauth.refresh_google_token_if_needed(stored_token)
    assert result.access_token == "old-access"
    assert (
        google_oauth.get_google_oauth_token(stored_token).refresh_token == "old-refresh"
    )
