"""Cover who may reach the network and updates routes, and how PATCH parses JSON.

Each test sends real HTTP requests to the real routes. Only the objects that would
talk to a router, Cloudflare, GitHub or systemd are replaced, so a refused request
can also be checked for having had no effect.
"""

from unittest.mock import Mock

import pytest

from app.classes.models.users import HelperUsers

NETWORK = "/api/v2/crafty/network"
UPDATES = "/api/v2/crafty/updates"

ROUTES = [
    ("GET", NETWORK, None),
    ("PATCH", NETWORK, {"upnp": {"enabled": True}}),
    ("POST", f"{NETWORK}/action/sync", {}),
    ("POST", f"{NETWORK}/action/setup_tunnel", {}),
    ("POST", f"{NETWORK}/action/restart_tunnel", {}),
    ("POST", f"{NETWORK}/action/download_cloudflared", {}),
    ("GET", UPDATES, None),
    ("POST", f"{UPDATES}/check", {}),
    ("POST", f"{UPDATES}/apply", {}),
]


@pytest.fixture(name="network")
def fixture_network(crafty_controller) -> Mock:
    """Replace the network manager with a mock that returns JSON-safe data."""
    network = Mock()
    network.public_config.return_value = {}
    network.get_status.return_value = {}
    crafty_controller.network = network
    return network


@pytest.fixture(name="updater")
def fixture_updater(crafty_controller) -> Mock:
    """Replace the fork updater with a mock that returns JSON-safe data."""
    updater = Mock()
    updater.status.return_value = {}
    crafty_controller.fork_updater = updater
    return updater


def make_key(user_id, full_access):
    """Insert an API key with every permission bit set and return its row."""
    key_id = HelperUsers.add_user_api_key(
        "key", user_id, full_access, "11111111", "111"
    )
    return HelperUsers.get_user_api_key(key_id)


def assert_refused(response, network, updater) -> None:
    """Check for a 403 NOT_AUTHORIZED that never reached either manager."""
    assert response.status == 403
    assert response.body["error"] == "NOT_AUTHORIZED"
    assert "data" not in response.body
    assert network.mock_calls == []
    assert updater.mock_calls == []


@pytest.mark.parametrize("method,path,body", ROUTES)
def test_limited_key_of_superuser_is_refused(
    api, superuser, network, updater, method, path, body
) -> None:
    """A superuser's key without full access is not a superuser."""
    token = api.token(superuser, make_key(superuser, full_access=False))
    response = api.request(method, path, token=token, body=body)
    assert_refused(response, network, updater)


@pytest.mark.parametrize("method,path,body", ROUTES)
def test_regular_user_is_refused(
    api, make_user, network, updater, method, path, body
) -> None:
    """A signed-in user who is not a superuser is refused."""
    token = api.token(make_user("regular"))
    response = api.request(method, path, token=token, body=body)
    assert_refused(response, network, updater)


@pytest.mark.parametrize("use_key", [False, True], ids=["session", "full_access_key"])
@pytest.mark.parametrize("method,path,body", ROUTES)
@pytest.mark.usefixtures("network", "updater")
def test_superuser_is_allowed(api, superuser, method, path, body, use_key) -> None:
    """A superuser's session and full-access key both work."""
    key = make_key(superuser, full_access=True) if use_key else None
    response = api.request(
        method, path, token=api.token(superuser, key), body=body
    )
    assert response.status == 200
    assert response.body["status"] == "ok"


@pytest.mark.parametrize("body", [{"upnp": {"enabled": True}}, {}])
def test_network_patch_saves_valid_settings(api, superuser, network, body) -> None:
    """A valid body reaches the network manager, including an empty object."""
    response = api.request("PATCH", NETWORK, token=api.token(superuser), body=body)
    assert response.status == 200
    network.update_config.assert_called_once_with(body)


@pytest.mark.parametrize(
    "raw_body,error",
    [
        (b"{", "INVALID_JSON"),
        (b"", "INVALID_JSON"),
        (b"null", "INVALID_JSON_SCHEMA"),
        (b'{"unknown": 1}', "INVALID_JSON_SCHEMA"),
    ],
)
def test_network_patch_rejects_bad_body(
    api, superuser, network, raw_body, error
) -> None:
    """A malformed body or a schema mismatch is a 400 and saves nothing."""
    response = api.request(
        "PATCH", NETWORK, token=api.token(superuser), raw_body=raw_body
    )
    assert response.status == 400
    assert response.body["error"] == error
    network.update_config.assert_not_called()
