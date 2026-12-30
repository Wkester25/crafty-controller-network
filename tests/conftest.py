"""Shared fixtures that run tests against real Crafty objects.

Each test gets its own migrated SQLite database, a ``Helpers`` whose config lives
under ``tmp_path``, and a real ``Controller``. ``api`` serves the real API routes
on a local port, so a test sends HTTP requests instead of mocking a handler.
"""

import asyncio
import json
import shutil
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import peewee
import pytest
import tornado.web
from tornado.httpclient import AsyncHTTPClient
from tornado.httpserver import HTTPServer
from tornado.testing import bind_unused_port

# Some of these modules build a Helpers() at import time, so import them all
# before any test changes the working directory.
from app.classes.helpers.file_helpers import FileHelpers
from app.classes.helpers.helpers import Helpers
from app.classes.models.base_model import database_proxy
from app.classes.models.management import HelpersManagement
from app.classes.models.servers import HelperServers
from app.classes.models.users import Users
from app.classes.shared.import_helper import ImportHelpers
from app.classes.shared.main_controller import Controller
from app.classes.shared.migration import MigrationManager
from app.classes.web.routes.api.api_handlers import api_handlers

ROOT_DIR = Path(__file__).resolve().parents[1]


def _build_helper(config_dir: Path) -> Helpers:
    """Build a real Helpers that keeps its config and data under ``config_dir``.

    Code, templates, translations and migrations still load from the repo.

    Args:
        config_dir (Path): The directory that replaces ``app/config``.

    Returns:
        Helpers: The helper, with a default ``config.json`` written.
    """
    helper = Helpers()
    helper.config_dir = str(config_dir)
    helper.settings_file = str(config_dir / "config.json")
    helper.session_file = str(config_dir / "session.lock")
    helper.db_path = str(config_dir / "db" / "crafty.sqlite")
    helper.servers_dir = str(config_dir / "servers")
    helper.backup_path = str(config_dir / "backups")
    (config_dir / "db").mkdir(parents=True, exist_ok=True)
    helper.set_settings(Helpers.get_master_config())
    return helper


@pytest.fixture(name="migrated_db_file", scope="session")
def fixture_migrated_db_file(tmp_path_factory) -> Path:
    """Run every migration once and return the resulting database file.

    Migrating takes about a second, so each test copies this file instead.
    """
    config_dir = tmp_path_factory.mktemp("migrated")
    helper = _build_helper(config_dir)
    database = peewee.SqliteDatabase(helper.db_path)
    database_proxy.initialize(database)
    # A migration writes its status file relative to the working directory.
    Path(ROOT_DIR, "app", "migrations", "status").mkdir(parents=True, exist_ok=True)
    MigrationManager(database, helper).up()
    HelpersManagement.create_crafty_row()
    database.close()
    database_proxy.initialize(None)
    return Path(helper.db_path)


@pytest.fixture(name="crafty_helper")
def fixture_crafty_helper(tmp_path) -> Helpers:
    """Give the test a real Helpers whose config lives under ``tmp_path``."""
    return _build_helper(tmp_path / "config")


@pytest.fixture(name="crafty_db")
def fixture_crafty_db(crafty_helper, migrated_db_file) -> peewee.SqliteDatabase:
    """Bind every model to a fresh copy of the fully migrated database."""
    shutil.copyfile(migrated_db_file, crafty_helper.db_path)
    database = peewee.SqliteDatabase(crafty_helper.db_path)
    database_proxy.initialize(database)
    database.connect()
    yield database
    database.close()
    database_proxy.initialize(None)


@pytest.fixture(name="crafty_controller")
def fixture_crafty_controller(crafty_db, crafty_helper) -> Controller:
    """Build the real Controller on the test database.

    Its background schedulers start here and stop at teardown.
    """
    file_helper = FileHelpers(crafty_helper)
    import_helper = ImportHelpers(crafty_helper, file_helper)
    controller = Controller(crafty_db, crafty_helper, file_helper, import_helper)
    controller.set_project_root(str(ROOT_DIR))
    yield controller
    controller.support_scheduler.shutdown(wait=False)
    controller.users.scheduler.shutdown(wait=False)


@pytest.fixture(name="make_user")
def fixture_make_user(crafty_controller):
    """Return a factory that adds a real user and returns its id.

    The factory takes ``username`` and, as keywords, ``superuser`` and ``password``.
    """

    def make_user(username, *, superuser=False, password="crafty-test-password"):
        user_id = crafty_controller.users.add_user(
            username,
            password=password,
            email=f"{username}@example.com",
            superuser=superuser,
            manager=None,
        )
        # Tokens are only valid if issued after this, so date it in the past.
        Users.update(
            valid_tokens_from=datetime.now(timezone.utc) - timedelta(days=1)
        ).where(Users.user_id == user_id).execute()
        return user_id

    return make_user


@pytest.fixture(name="superuser")
def fixture_superuser(make_user) -> int:
    """Add a superuser named ``admin`` and return its id."""
    return make_user("admin", superuser=True)


@pytest.fixture(name="make_server")
def fixture_make_server(crafty_helper, superuser):
    """Return a factory that adds a real server row and returns its id.

    The server directory exists under ``crafty_helper.servers_dir``. No process
    starts, and the server is not in the controller's running server list.
    """

    def make_server(name="test-server", *, server_type="minecraft-java"):
        server_id = str(uuid.uuid4())
        server_dir = Path(crafty_helper.servers_dir, server_id)
        server_dir.mkdir(parents=True)
        return HelperServers.create_server(
            server_id,
            name,
            str(server_dir),
            "java -jar server.jar nogui",
            "server.jar",
            str(server_dir / "logs" / "latest.log"),
            "stop",
            server_type,
            superuser,
        )

    return make_server


@dataclass
class ApiResponse:
    """The status code and decoded JSON body of one API response."""

    status: int
    body: dict


class ApiClient:
    """Send real HTTP requests to the API routes served on a local port."""

    def __init__(self, loop, port, controller):
        self._loop = loop
        self._base_url = f"http://127.0.0.1:{port}"
        self._controller = controller
        self._client = AsyncHTTPClient(force_instance=True)

    def token(self, user_id, api_key=None) -> str:
        """Issue a real token for ``user_id``.

        Args:
            user_id (int): The account the token authenticates as.
            api_key (Optional[ApiKeys]): The API key the token names. None for a
                session token.

        Returns:
            str: The signed token.
        """
        extra = {"token_id": api_key.token_id} if api_key else {}
        return self._controller.authentication.generate(user_id, extra)

    def request(
        self, method, path, *, token=None, body=None, raw_body=None
    ) -> ApiResponse:
        """Send one request and wait for the response.

        Args:
            method (str): The HTTP method.
            path (str): The path, starting with ``/api/v2``.
            token (Optional[str]): A bearer token from ``token``.
            body (Optional[dict]): A JSON body.
            raw_body (Optional[bytes]): Exact bytes, for invalid request tests.

        Returns:
            ApiResponse: The status code and decoded JSON body.
        """
        if body is not None and raw_body is not None:
            raise ValueError("Use either body or raw_body")
        request_body = (
            raw_body
            if raw_body is not None
            else (None if body is None else json.dumps(body))
        )
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        response = self._loop.run_until_complete(
            self._client.fetch(
                self._base_url + path,
                method=method,
                headers=headers,
                body=request_body,
                allow_nonstandard_methods=True,
                raise_error=False,
            )
        )
        return ApiResponse(response.code, json.loads(response.body or b"null"))

    def close(self) -> None:
        """Close the underlying HTTP client."""
        self._client.close()


@pytest.fixture(name="api")
def fixture_api(crafty_controller, crafty_helper) -> ApiClient:
    """Serve the real API routes on a local port and return a client for them."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    handler_args = {
        "helper": crafty_helper,
        "controller": crafty_controller,
        "tasks_manager": None,
        "translator": crafty_helper.translation,
        "file_helper": crafty_controller.file_helper,
    }
    app = tornado.web.Application(api_handlers(handler_args))
    sock, port = bind_unused_port()

    async def start() -> HTTPServer:
        server = HTTPServer(app)
        server.add_sockets([sock])
        return server

    server = loop.run_until_complete(start())
    client = ApiClient(loop, port, crafty_controller)
    yield client
    client.close()
    server.stop()
    loop.run_until_complete(server.close_all_connections())
    asyncio.set_event_loop(None)
    loop.close()
