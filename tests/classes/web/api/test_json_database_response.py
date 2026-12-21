"""Exercise database dates and nullable fields through the real roles API."""

from datetime import datetime

from app.classes.models.roles import Roles


def test_role_response_serializes_database_values(api, superuser):
    stamp = datetime(2026, 12, 13, 10, 20, 30, 123000)
    role = Roles.create(
        role_name="Operators",
        created=stamp,
        last_update=stamp,
        manager=None,
        mfa_required=True,
    )
    response = api.request("GET", "/api/v2/roles", token=api.token(superuser))
    assert response.status == 200
    assert response.body == {
        "status": "ok",
        "data": [
            {
                "role_id": role.role_id,
                "created": "2026-12-13T10:20:30.123000",
                "last_update": "2026-12-13T10:20:30.123000",
                "role_name": "Operators",
                "manager": None,
                "mfa_required": True,
            }
        ],
    }
    assert isinstance(response.body["data"][0]["role_id"], int)
    assert response.body["data"][0]["mfa_required"] is True
