"""Gives new servers a port that no other Crafty server uses.

Only servers defined in Crafty are considered, running or not. Ports are compared
without their protocol, so a TCP and a UDP server never share a number.
"""

import logging
import re
import typing as t
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

MAX_PORT = 65535
PROPERTIES_FILE = "server.properties"
# Ports each server type opens, relative to the port players connect to.
# Bedrock also opens an IPv6 port, and Hytale answers queries on game port + 3.
PORT_OFFSETS = {
    "minecraft-bedrock": (0, 1),
    "hytale": (0, 3),
}
HYTALE_QUERY_OFFSET = 3
DEFAULT_PORTS = {
    "minecraft-java": 25565,
    "minecraft-bedrock": 19132,
    "hytale": 5520,
}
HYTALE_BIND_RE = re.compile(r"(--bind\s+\S*:)(\d+)")


class NoFreePortError(Exception):
    """Every port from the requested one upwards is taken."""


@dataclass(frozen=True)
class PortAssignment:
    """The port that was asked for and the one the server gets."""

    requested: int
    port: int

    @property
    def changed(self) -> bool:
        return self.port != self.requested


def ports_needed(server_type: str, port: int) -> t.Set[int]:
    """Every port a server of this type opens when players connect to ``port``."""
    return {port + offset for offset in PORT_OFFSETS.get(server_type, (0,))}


def read_properties(server_dir: t.Union[str, Path]) -> t.Dict[str, str]:
    """Read server.properties, or return an empty dict if there is none."""
    try:
        # latin-1 accepts any byte, and keys and ports are plain ASCII
        text = Path(server_dir, PROPERTIES_FILE).read_text(encoding="latin-1")
    except OSError:
        return {}
    result = {}
    for line in text.splitlines():
        key, separator, value = line.partition("=")
        if separator and not key.lstrip().startswith("#"):
            result[key.strip()] = value.strip()
    return result


def _property_ports(properties: t.Dict[str, str], server_type: str) -> t.Set[int]:
    keys = ["server-port"]
    if server_type == "minecraft-bedrock":
        keys.append("server-portv6")
    if properties.get("enable-query") == "true":
        keys.append("query.port")
    if properties.get("enable-rcon") == "true":
        keys.append("rcon.port")
    return {int(properties[key]) for key in keys if properties.get(key, "").isdigit()}


def ports_in_use(servers: t.Iterable[dict]) -> t.Set[int]:
    """Every port the given server rows are configured to use."""
    used = set()
    for server in servers:
        server_type = server["type"]
        # For Hytale the database holds the query port, not the game port
        port = int(server["server_port"])
        if server_type == "hytale":
            port -= HYTALE_QUERY_OFFSET
            bind = HYTALE_BIND_RE.search(server["execution_command"] or "")
            if bind:
                used |= ports_needed(server_type, int(bind.group(2)))
        used |= ports_needed(server_type, port)
        used |= _property_ports(read_properties(server["path"]), server_type)
    return used


def next_free_port(server_type: str, port: int, used: t.Set[int]) -> int:
    """The first port from ``port`` upwards that this server type can use.

    Raises:
        NoFreePortError: If nothing is free up to 65535.
    """
    for candidate in range(port, MAX_PORT + 1):
        needed = ports_needed(server_type, candidate)
        if max(needed) <= MAX_PORT and not needed & used:
            return candidate
    raise NoFreePortError(f"No free port between {port} and {MAX_PORT}")


def write_port(server_dir: t.Union[str, Path], server_type: str, port: int) -> None:
    """Set the port in server.properties and leave every other line alone."""
    wanted = {"server-port": port}
    if server_type == "minecraft-bedrock":
        wanted["server-portv6"] = port + 1
    path = Path(server_dir, PROPERTIES_FILE)
    # Work on bytes so the line endings and encoding stay as they were
    lines = path.read_bytes().splitlines(keepends=True) if path.exists() else []
    result = []
    for line in lines:
        key = line.partition(b"=")[0].strip().decode("latin-1")
        if b"=" in line and key in wanted:
            ending = line[len(line.rstrip(b"\r\n")) :]
            line = f"{key}={wanted.pop(key)}".encode() + ending
        result.append(line)
    if wanted and result and not result[-1].endswith((b"\n", b"\r")):
        result[-1] += b"\n"
    result += [f"{key}={value}\n".encode() for key, value in wanted.items()]
    path.write_bytes(b"".join(result))


def apply_after_unpack(
    server_dir: t.Union[str, Path],
    server_type: str,
    assignment: PortAssignment,
    other_servers: t.Iterable[dict],
) -> None:
    """Put the assigned port in place once an archive has been unpacked.

    An archive brings its own server.properties. Its port is kept if the requested
    port was free and the archive's port does not clash with another server.
    """
    archive_ports = _property_ports(read_properties(server_dir), server_type)
    if (
        assignment.changed
        or not archive_ports
        or archive_ports & ports_in_use(other_servers)
    ):
        logger.info(f"Setting port {assignment.port} in {server_dir}")
        write_port(server_dir, server_type, assignment.port)
