"""A cloned server must not share a port with the original."""

from pathlib import Path

import pytest

from app.classes.models.servers import HelperServers, Servers
from app.classes.shared.server_ports import read_properties


@pytest.fixture(name="clone")
def fixture_clone(api, superuser, crafty_controller, make_server):
    """Return a factory that makes a server, clones it and returns the clone's row."""

    def clone(*, server_type="minecraft-java", port=25565, command=None, files=None):
        server_id = make_server("original", server_type=server_type)
        changes = {"server_port": port}
        if command:
            changes["execution_command"] = command
        Servers.update(changes).where(Servers.server_id == server_id).execute()
        original = HelperServers.get_server_data_by_id(server_id)
        for name, text in (files or {}).items():
            Path(original["path"], name).write_text(text)
        crafty_controller.servers.init_all_servers()
        response = api.request(
            "POST",
            f"/api/v2/servers/{server_id}/action/clone_server",
            token=api.token(superuser),
        )
        assert response.status == 200, response.body
        # The original is never touched
        assert HelperServers.get_server_data_by_id(server_id) == original
        for name, text in (files or {}).items():
            assert Path(original["path"], name).read_text() == text
        row = Servers.get(Servers.server_name == "original (Copy)")
        return HelperServers.get_server_data_by_id(row.server_id)

    yield clone
    crafty_controller.servers.servers_list.clear()


def test_java_clone(clone):
    server = clone(files={"server.properties": "motd=hi\nserver-port=25565\n"})
    assert server["server_port"] == 25566
    assert read_properties(server["path"]) == {"motd": "hi", "server-port": "25566"}


def test_clone_starts_from_the_real_game_port(clone):
    """The monitoring port can differ from the port in server.properties."""
    server = clone(port=25600, files={"server.properties": "server-port=25570\n"})
    assert server["server_port"] == 25600
    assert read_properties(server["path"])["server-port"] == "25571"


def test_clone_moves_enabled_query_and_rcon_ports(clone):
    properties = (
        "server-port=25565\nenable-query=true\nquery.port=25565\n"
        "enable-rcon=true\nrcon.port=25575\n"
    )
    server = clone(files={"server.properties": properties})
    result = read_properties(server["path"])
    assert result["server-port"] == result["query.port"] == "25566"
    assert result["rcon.port"] == "25576"


def test_bedrock_clone(clone):
    server = clone(
        server_type="minecraft-bedrock",
        port=19132,
        files={"server.properties": "server-port=19132\nserver-portv6=19133\n"},
    )
    assert server["server_port"] == 19134
    assert read_properties(server["path"]) == {
        "server-port": "19134",
        "server-portv6": "19135",
    }


def test_hytale_clone(clone):
    server = clone(
        server_type="hytale",
        port=5523,
        command="java -jar HytaleServer.jar --bind 0.0.0.0:5520",
    )
    assert server["server_port"] == 5524
    assert server["execution_command"].endswith("--bind 0.0.0.0:5521")
    assert not Path(server["path"], "server.properties").exists()


def test_clone_without_a_port_crafty_can_set_is_unchanged(clone):
    server = clone(server_type="steam_cmd", port=27015, command="./game -port 27015")
    assert server["server_port"] == 27015
    assert server["execution_command"] == "./game -port 27015"
    assert not Path(server["path"], "server.properties").exists()
