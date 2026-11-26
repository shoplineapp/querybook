from lib.form import FormFieldType
from lib.query_executor.executor_template.templates import (
    bigquery_template,
    trino_executor_template,
)


def test_bigquery_authentication_form_contract():
    fields = dict(bigquery_template.to_dict()["fields"])
    assert fields["auth_method"]["field_type"] == FormFieldType.Select.value
    assert fields["auth_method"]["options"] == ["google_sso", "service_account"]
    assert fields["project_id"]["field_type"] == FormFieldType.String.value
    assert "google_credentials_json" in fields


def test_trino_impersonation_form_contract():
    fields = dict(trino_executor_template.to_dict()["fields"])
    assert fields["impersonate"]["field_type"] == FormFieldType.Boolean.value
    assert fields["proxy_user_id"]["field_type"] == FormFieldType.String.value
