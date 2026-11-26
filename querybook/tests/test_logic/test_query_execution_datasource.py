from types import SimpleNamespace

import pytest

from app.auth import permission

from app.datasource import RequestException
from app.flask_app import flask_app
from datasources import query_execution as query_execution_ds
from app.db import DBSession
from models.query_execution import QueryExecution, QueryExecutionViewer
from models.user import User


def test_delete_viewer_checks_its_execution_owner(db_engine, monkeypatch):
    actor = SimpleNamespace(id=None)
    monkeypatch.setattr(permission, "current_user", actor)
    with DBSession() as session:
        actual_owner = User(username="viewer-actual-owner")
        unrelated_owner = User(username="viewer-unrelated-owner")
        session.add_all([actual_owner, unrelated_owner])
        session.flush()
        unrelated_execution = QueryExecution(uid=unrelated_owner.id)
        actual_execution = QueryExecution(uid=actual_owner.id)
        session.add_all([unrelated_execution, actual_execution])
        session.flush()
        viewer = QueryExecutionViewer(
            id=unrelated_execution.id,
            query_execution_id=actual_execution.id,
            uid=unrelated_owner.id,
            created_by=actual_owner.id,
        )
        session.add(viewer)
        session.commit()
        viewer_id = viewer.id
        execution_ids = [unrelated_execution.id, actual_execution.id]
        owner_ids = [actual_owner.id, unrelated_owner.id]

    try:
        assert viewer_id != execution_ids[1]
        actor.id = owner_ids[1]
        with flask_app.test_request_context("/"):
            with pytest.raises(RequestException, match="execution owner") as error:
                query_execution_ds.delete_query_execution_viewer.__raw__(
                    execution_id=viewer_id
                )
            assert error.value.status_code == 422
        with DBSession() as session:
            assert QueryExecutionViewer.get(id=viewer_id, session=session) is not None

        actor.id = owner_ids[0]
        with flask_app.test_request_context("/"):
            query_execution_ds.delete_query_execution_viewer.__raw__(
                execution_id=viewer_id
            )
        with DBSession() as session:
            assert QueryExecutionViewer.get(id=viewer_id, session=session) is None
            assert (
                session.query(QueryExecution)
                .filter(QueryExecution.id.in_(execution_ids))
                .count()
                == 2
            )
    finally:
        with DBSession() as session:
            session.query(QueryExecutionViewer).filter_by(id=viewer_id).delete()
            session.query(QueryExecution).filter(
                QueryExecution.id.in_(execution_ids)
            ).delete(synchronize_session=False)
            session.query(User).filter(User.id.in_(owner_ids)).delete(
                synchronize_session=False
            )
            session.commit()


def test_delete_missing_viewer_returns_not_found(db_engine):
    with flask_app.test_request_context("/"):
        with pytest.raises(RequestException, match="viewer") as error:
            query_execution_ds.delete_query_execution_viewer.__raw__(execution_id=0)
        assert error.value.status_code == 404
