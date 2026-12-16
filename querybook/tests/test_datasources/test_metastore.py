import json
from unittest.mock import MagicMock

from app.db import DBSession
from datasources import metastore
from models.admin import QueryMetastore
from models.metastore import DataSchema


def test_schema_relationship_serializes_across_requests(
    flask_client, fake_user, monkeypatch
):
    verify_permission = MagicMock()
    monkeypatch.setattr(metastore, "verify_metastore_permission", verify_permission)
    with DBSession() as session:
        store = QueryMetastore(
            name="schema-request-regression", loader="MysqlMetastoreLoader"
        )
        session.add(store)
        session.flush()
        schema = DataSchema(name="schema-request-regression", metastore_id=store.id)
        session.add(schema)
        session.commit()
        store_id, schema_id = store.id, schema.id

    try:
        for _ in range(2):
            response = flask_client.get(
                f"/ds/schema/{schema_id}/",
                query_string={"params": json.dumps({"include_metastore": True})},
            )
            assert response.status_code == 200
            assert (
                response.json["data"]["metastore"]["name"]
                == "schema-request-regression"
            )
        assert verify_permission.call_count == 2
        assert all(
            call.args == (store_id,) for call in verify_permission.call_args_list
        )
    finally:
        with DBSession() as session:
            session.query(DataSchema).filter_by(id=schema_id).delete()
            session.query(QueryMetastore).filter_by(id=store_id).delete()
            session.commit()
