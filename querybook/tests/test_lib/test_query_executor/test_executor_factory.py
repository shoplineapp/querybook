from unittest import mock

import pytest

from lib.query_executor import executor_factory


@pytest.mark.parametrize("override", [None, {"extra": "request-setting"}])
def test_google_sso_credentials_preserved_with_client_overrides(override):
    engine = mock.Mock(executor="bigquery")
    engine.get_engine_params.return_value = {"auth_method": "google_sso"}
    credentials = {"token": "local-test-token"}
    with mock.patch.object(
        executor_factory.user_logic, "get_user_by_id"
    ), mock.patch.object(
        executor_factory, "get_google_credentials_for_user", return_value=credentials
    ), mock.patch.object(
        executor_factory,
        "get_client_setting_override_from_hook",
        return_value={"hook": True},
    ):
        settings = executor_factory.get_client_setting_from_engine(
            engine, uid=1, client_setting_override=override, session=mock.Mock()
        )
    assert settings["user_oauth_credentials"] == credentials
    if override is None:
        assert settings["hook"] is True
    else:
        assert settings["extra"] == "request-setting"
        assert "hook" not in settings


def test_google_sso_without_credentials_fails():
    engine = mock.Mock(executor="bigquery")
    engine.get_engine_params.return_value = {"auth_method": "google_sso"}
    with mock.patch.object(
        executor_factory.user_logic, "get_user_by_id"
    ), mock.patch.object(
        executor_factory, "get_google_credentials_for_user", return_value=None
    ), pytest.raises(
        ValueError, match="no OAuth credentials"
    ):
        executor_factory.get_client_setting_from_engine(
            engine, uid=1, session=mock.Mock()
        )


def test_execution_preserves_session_properties_and_request_override():
    engine = mock.Mock(deleted_at=None)
    with mock.patch.object(
        executor_factory,
        "_get_query_execution_info",
        return_value=("SELECT 1", [], 1, 1),
    ), mock.patch.object(
        executor_factory.admin_logic, "get_query_engine_by_id", return_value=engine
    ), mock.patch.object(
        executor_factory, "get_client_setting_from_engine", return_value={"hook": True}
    ) as get_settings:
        params, _ = executor_factory._get_executor_params_and_engine(
            1,
            None,
            "adhoc",
            {"test_property": "value"},
            client_setting_override={"extra": True},
            session=mock.Mock(),
        )
    assert params["client_setting"]["session_props"] == {"test_property": "value"}
    assert get_settings.call_args.kwargs["client_setting_override"] == {"extra": True}
