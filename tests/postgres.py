"""Run ONLY against a fresh disposable PostgreSQL server, e.g. the CI service."""
import os
import secrets
import sys
from pathlib import Path

import pg8000.dbapi

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from migrate import migrate
from storage import Store
from server import create_app


def run(port, admin_password):
    def connect(user, password, database="cloudscale"):
        return pg8000.dbapi.connect(host="127.0.0.1", port=port, database=database,
                                   user=user, password=password, timeout=5)

    bootstrap = connect("postgres", admin_password, "postgres")
    bootstrap.autocommit = True
    bootstrap.cursor().execute("CREATE ROLE cs_owner LOGIN CREATEROLE")
    owner_password = secrets.token_hex(24)
    bootstrap.cursor().execute("ALTER ROLE cs_owner PASSWORD '" + owner_password + "'")
    bootstrap.cursor().execute("CREATE DATABASE cloudscale OWNER cs_owner")
    bootstrap.close()
    admin = connect("cs_owner", owner_password)
    password = secrets.token_urlsafe(36)
    migrate(admin, password)
    migrate(admin, password)
    admin.close()

    def factory():
        conn = connect("cs_app", password)
        conn.autocommit = True
        return conn

    store = Store(factory=factory)
    api = create_app(store).test_client()
    assert api.get("/readyz").status_code == 200
    data = api.get("/api/overview").json
    assert data["database"] == "PostgreSQL" and data["count"] == 1 and sum(data["series"]) == 1
    assert api.get("/api/overview?minutes=15").json["nodes"] == 1
    for sql in ("DELETE FROM events", "CREATE TABLE denied(id integer)", "DROP TABLE events"):
        try:
            store.query(sql)
        except pg8000.dbapi.DatabaseError as error:
            assert error.args[0]["C"] == "42501", error
        else:
            raise AssertionError(f"Unexpected grant for {sql}")
    assert api.get("/readyz").status_code == 200
    store.close()
    print("PostgreSQL migration, repeat run, read/write API, denied DDL/delete and reconnect passed")


if __name__ == "__main__":
    run(int(os.getenv("PGPORT", 5432)), os.environ["PGPASSWORD"])
