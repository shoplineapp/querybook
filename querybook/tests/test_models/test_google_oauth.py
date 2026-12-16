from datetime import datetime, timedelta

import pytest

from app.db import DBSession
from models.google_oauth import GoogleOAuthToken


def test_token_model_roundtrip_relationship_and_safe_serialization(google_oauth_user):
    with DBSession() as session:
        token = GoogleOAuthToken(
            uid=google_oauth_user,
            access_token="test-access",
            refresh_token="test-refresh",
            scope="openid,bigquery",
        )
        session.add(token)
        session.commit()
        session.expunge_all()
        loaded = session.query(GoogleOAuthToken).filter_by(uid=google_oauth_user).one()
        assert loaded.access_token == "test-access"
        assert loaded.refresh_token == "test-refresh"
        assert loaded.user.id == google_oauth_user
        assert loaded.token_type == "Bearer"
        assert loaded.created_at is not None
        assert loaded.updated_at is not None
        serialized = loaded.to_dict()
        assert serialized["uid"] == google_oauth_user
        assert serialized["scope"] == "openid,bigquery"
        assert "access_token" not in serialized
        assert "refresh_token" not in serialized


@pytest.mark.parametrize(
    "seconds,expected", [(-60, True), (3600, False), (None, False)]
)
def test_token_expiration(seconds, expected):
    expires_at = (
        None if seconds is None else datetime.utcnow() + timedelta(seconds=seconds)
    )
    assert GoogleOAuthToken(expires_at=expires_at).is_token_expired() is expected


@pytest.mark.parametrize("scope", [None, ""])
def test_credentials_accept_missing_scopes(scope):
    credentials = GoogleOAuthToken(
        access_token="test-access", scope=scope
    ).get_credentials_dict()
    assert credentials["token"] == "test-access"
    assert credentials["scopes"] == []
