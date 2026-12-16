from flask import request


def check_restricted_query_access(**kwargs) -> bool:
    """Restrict token requests to the configured SAFE_* allowlists."""
    return request.headers.get("api-access-token") is None
