import base64
import importlib.util
import os
import uuid

import pytest
from sqlalchemy.engine import make_url

# The AI layer is optional. Without the 'ai' dependencies (the MCP SDK), only the SDK-based AI tests are
# skipped; the application tests and tests/test_ai_kill_switch.py still run.
collect_ignore = [] if importlib.util.find_spec("mcp") else ["test_ai_core.py", "test_ai_adapter.py"]

_IDENTIFIER_ENV = {
    "PAIRCLERK_IDENTIFIER_ENCRYPTION_KEY": base64.b64encode(bytes(range(32))).decode("ascii"),
    "PAIRCLERK_IDENTIFIER_HMAC_KEY": base64.b64encode(bytes(range(32, 64))).decode("ascii"),
    "PAIRCLERK_IDENTIFIER_KEY_ID": "test-key",
}


@pytest.fixture(scope="session")
def database_url():
    url = os.getenv("PAIRCLERK_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set PAIRCLERK_TEST_DATABASE_URL for PostgreSQL integration tests")
    if make_url(url).database != "pairclerk_test":
        raise ValueError("PAIRCLERK_TEST_DATABASE_URL must target an isolated pairclerk_test database")
    return url


@pytest.fixture
def fresh_db(database_url):
    from sqlalchemy.engine import make_url

    from pairclerk.repository import database, migrate

    db_name = "mpi_case_" + uuid.uuid4().hex[:12]
    endpoint = make_url(database_url)
    # Connection credentials must survive SQLAlchemy's default redacted string.
    # Only these test-fixture URLs opt into the explicit unredacted rendering.
    admin = database(
        endpoint.set(database="postgres").render_as_string(hide_password=False),
        isolation_level="AUTOCOMMIT",
    )
    test_engine = None
    try:
        with admin.connect() as conn:
            conn.exec_driver_sql(f'CREATE DATABASE "{db_name}"')  # uuid.uuid4().hex only.
        applied = migrate(endpoint.set(database=db_name).render_as_string(hide_password=False))
        assert applied == ["0001_identity.sql", "0002_provenance.sql", "0003_identifier_protection.sql"]
        for name, value in _IDENTIFIER_ENV.items():
            os.environ[name] = value
        if make_url(database_url).password:
            # Password authentication is checked on the enforced TLS or socket transport.
            checked = database(endpoint.set(database=db_name).render_as_string(hide_password=False))
            try:
                with checked.connect() as conn:
                    assert conn.exec_driver_sql("SELECT 1").scalar() == 1
            finally:
                checked.dispose()
        test_engine = database(endpoint.set(database=db_name).render_as_string(hide_password=False))
        yield test_engine
    finally:
        if test_engine is not None:
            test_engine.dispose()
        with admin.connect() as conn:
            conn.exec_driver_sql(f'DROP DATABASE IF EXISTS "{db_name}" WITH ( FORCE )')
        admin.dispose()
