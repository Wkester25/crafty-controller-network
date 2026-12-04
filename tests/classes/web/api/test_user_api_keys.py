"""Cover the session-only rule on the API key management routes.

Each test sends real HTTP requests to the real routes, against a migrated database
and a real token. A change that lets a key manage keys therefore fails here instead
of passing against a mock.
"""

from app.classes.models.users import ApiKeys, HelperUsers

NEW_KEY = {
    "name": "escalated",
    "server_permissions_mask": "11111111",
    "crafty_permissions_mask": "111",
    "full_access": True,
}


def add_key(user_id, name, full_access=False) -> ApiKeys:
    """Insert an API key for ``user_id`` and return the stored row."""
    key_id = HelperUsers.add_user_api_key(name, user_id, full_access, "11111111", "111")
    return HelperUsers.get_user_api_key(key_id)


def refused(response) -> bool:
    """Report whether the route answered with a 403 NOT_AUTHORIZED."""
    return response.status == 403 and response.body["error"] == "NOT_AUTHORIZED"


def test_api_key_cannot_create_a_key(api, superuser) -> None:
    """A narrow API key cannot mint another key."""
    key = add_key(superuser, "narrow")

    response = api.request(
        "PATCH",
        f"/api/v2/users/{superuser}/key/",
        token=api.token(superuser, key),
        body=NEW_KEY,
    )

    assert refused(response)
    assert ApiKeys.select().count() == 1


def test_full_access_api_key_cannot_create_a_key(api, superuser) -> None:
    """A full-access API key cannot mint another key either."""
    key = add_key(superuser, "wide", full_access=True)

    response = api.request(
        "PATCH",
        f"/api/v2/users/{superuser}/key/",
        token=api.token(superuser, key),
        body=NEW_KEY,
    )

    assert refused(response)
    assert ApiKeys.select().where(ApiKeys.name == NEW_KEY["name"]).count() == 0


def test_session_can_create_a_key(api, superuser) -> None:
    """A session token creates a key with the requested fields."""
    response = api.request(
        "PATCH",
        f"/api/v2/users/{superuser}/key/",
        token=api.token(superuser),
        body=NEW_KEY,
    )

    assert response.status == 200
    created = HelperUsers.get_user_api_key(response.body["data"]["id"])
    assert created.name == NEW_KEY["name"]
    assert created.full_access is True


def test_api_key_cannot_read_a_key_token(api, superuser) -> None:
    """An API key cannot read the token of a key."""
    key = add_key(superuser, "narrow")

    response = api.request(
        "GET",
        f"/api/v2/users/{superuser}/key/{key.token_id}",
        token=api.token(superuser, key),
    )

    assert refused(response)
    assert "data" not in response.body


def test_api_key_cannot_delete_a_key(api, superuser) -> None:
    """An API key cannot delete a key."""
    key = add_key(superuser, "narrow")

    response = api.request(
        "DELETE",
        f"/api/v2/users/{superuser}/key/{key.token_id}",
        token=api.token(superuser, key),
    )

    assert refused(response)
    assert HelperUsers.get_user_api_key(key.token_id).name == "narrow"


def test_session_can_delete_a_key(api, superuser) -> None:
    """A session token deletes a key."""
    key = add_key(superuser, "narrow")

    response = api.request(
        "DELETE",
        f"/api/v2/users/{superuser}/key/{key.token_id}",
        token=api.token(superuser),
    )

    assert response.status == 200
    assert ApiKeys.select().where(ApiKeys.token_id == key.token_id).count() == 0
