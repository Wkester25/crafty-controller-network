"""Check every migrated route rejects invalid JSON before mutating state."""

import pytest

from app.classes.models.roles import Roles


@pytest.mark.parametrize(
    "body",
    [
        b"{",
        b'{"name":"\xff"}',
        b'{"value":NaN}',
        b'{"value":1e400}',
        b"[" * 129 + b"0" + b"]" * 129,
    ],
)
def test_migrated_routes_reject_bad_json(
    api, superuser, crafty_helper, monkeypatch, body
):
    # This endpoint is disabled in Docker; exercise its parsing branch in CI too.
    monkeypatch.setattr(crafty_helper, "is_env_docker", lambda: False)
    role = Roles.create(role_name="unchanged")
    routes = [
        ("POST", "/api/v2/roles"),
        ("PATCH", f"/api/v2/roles/{role.role_id}"),
        ("POST", "/api/v2/servers"),
        ("PATCH", "/api/v2/crafty/config"),
        ("PATCH", "/api/v2/crafty/config/customize"),
        ("PATCH", "/api/v2/crafty/config/servers_dir"),
        ("PATCH", "/api/v2/crafty/config/embed"),
    ]
    token = api.token(superuser)
    for method, path in routes:
        response = api.request(method, path, token=token, raw_body=body)
        assert response.status == 400, (method, path, response.body)
        assert response.body["status"] == "error"
        assert response.body["error"] == "INVALID_JSON", (method, path, response.body)
        assert isinstance(response.body["error_data"], str)
        assert response.body["error_data"]
    assert Roles.select().count() == 1
    assert Roles.get_by_id(role.role_id).role_name == "unchanged"
