"""Set up MediTrust's PostgreSQL database in one command: the login, the database, the tables and the demo data.

  python -m app.setup_db                 # everything, including the demo accounts
  python -m app.setup_db --no-demo       # login, database and tables only

It reads DATABASE_URL (backend/.env) and makes what is missing:
1. the login (role) and password named in DATABASE_URL, allowed to create databases;
2. the database named in DATABASE_URL, owned by that login;
3. the tables (schema.create);
4. the demo data (seed.demo): the admin, hospitals, physicians with slots, and the demo patient, child and elder.

A PostgreSQL superuser ("postgres" by default) is needed only when the login is missing. Its password comes
from --admin-password, then PGPASSWORD, then a prompt. Nothing that exists is changed or dropped, so the
command can be run again at any time.
"""
import argparse
import getpass
import os
import sys
from dataclasses import dataclass, replace

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from sqlalchemy.engine import make_url

from .config import settings

MAINTENANCE_DB = "postgres"   # every PostgreSQL server has it; used to create the app's database


@dataclass(frozen=True)
class Server:
    """Where and as whom to connect: one PostgreSQL server, one login, one database."""
    host: str
    port: int
    user: str
    password: str | None
    dbname: str

    @classmethod
    def from_url(cls, url: str) -> "Server":
        u = make_url(url)
        if not u.drivername.startswith("postgresql") or not u.username or not u.database:
            raise SystemExit("DATABASE_URL must be a PostgreSQL URL with a login and a database, for example "
                             "postgresql+psycopg://meditrust:meditrust@localhost:5432/meditrust")
        return cls(u.host or "localhost", u.port or 5432, u.username, u.password, u.database)

    def connect(self) -> psycopg.Connection:
        # Autocommit: CREATE DATABASE cannot run inside a transaction.
        return psycopg.connect(make_conninfo(host=self.host, port=self.port, user=self.user, password=self.password,
                                             dbname=self.dbname, connect_timeout=10), autocommit=True)

    def can_connect(self) -> bool:
        try:
            self.connect().close()
            return True
        except psycopg.OperationalError:
            return False

    def on(self, dbname: str) -> "Server":
        return replace(self, dbname=dbname)


class AdminLogin:
    """The superuser connection, opened only when the app's login has to be created."""

    def __init__(self, app: Server, user: str, password: str | None):
        self.server = replace(app, user=user, password=password, dbname=MAINTENANCE_DB)

    def connect(self) -> psycopg.Connection:
        server = self.server
        if server.password is None:
            server = replace(server, password=os.getenv("PGPASSWORD") or self._ask())
        try:
            return server.connect()
        except psycopg.OperationalError as e:
            raise SystemExit(f"Cannot sign in to PostgreSQL at {server.host}:{server.port} as {server.user}: "
                             f"{str(e).strip()}\nIs PostgreSQL running, and is that the superuser's password? "
                             "Use --admin-user / --admin-password, or set PGPASSWORD.") from None

    def _ask(self) -> str:
        if not sys.stdin.isatty():
            raise SystemExit(f"Creating the login needs the password of the PostgreSQL user {self.server.user}: "
                             "pass --admin-password or set PGPASSWORD.")
        return getpass.getpass(f"Password of the PostgreSQL superuser {self.server.user} "
                               "(set when PostgreSQL was installed): ")


# ------------------------------------------------------------------ 1-2. login and database
def ensure_login_and_database(app: Server, admin: AdminLogin) -> None:
    """An existing login with CREATEDB creates its own database; the superuser is used only when the login is
    missing or may not create databases."""
    if app.can_connect():
        print(f"  login {app.user} and database {app.dbname} already exist")
        return
    if app.on(MAINTENANCE_DB).can_connect():
        print(f"  login {app.user} already exists")
        try:
            with app.on(MAINTENANCE_DB).connect() as conn:
                _create_database(conn, app)
            return
        except psycopg.errors.InsufficientPrivilege:
            print(f"  login {app.user} may not create databases: using the superuser")
    with admin.connect() as conn:
        if conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (app.user,)).fetchone():
            print(f"  login {app.user} already exists")
        else:
            conn.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {} CREATEDB").format(
                sql.Identifier(app.user), sql.Literal(app.password or "")))
            print(f"  created login {app.user}")
        _create_database(conn, app)
    if not app.can_connect():
        raise SystemExit(f"The login {app.user} exists but does not accept the password in DATABASE_URL. Fix it as "
                         f"the superuser: ALTER ROLE {app.user} PASSWORD '...'; (or change DATABASE_URL)")


def _create_database(conn: psycopg.Connection, app: Server) -> None:
    if conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (app.dbname,)).fetchone():
        print(f"  database {app.dbname} already exists")
        return
    conn.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(sql.Identifier(app.dbname), sql.Identifier(app.user)))
    print(f"  created database {app.dbname} (owner {app.user})")


# ------------------------------------------------------------------ 3-4. tables and demo data
def create_tables() -> None:
    from . import schema   # imported here: connecting needs the database from the step before
    schema.create()
    print("  tables are in place")


def load_demo_data() -> None:
    from . import seed
    from .db import SessionLocal
    with SessionLocal() as db:
        seed.demo(db)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Create MediTrust's PostgreSQL login, database, tables and demo data.")
    ap.add_argument("--no-demo", action="store_true", help="do not load the demo accounts, hospitals and slots")
    ap.add_argument("--admin-user", default="postgres", help="PostgreSQL superuser (default: postgres)")
    ap.add_argument("--admin-password", help="its password (default: PGPASSWORD, or a prompt)")
    args = ap.parse_args(argv)

    app = Server.from_url(settings.database_url)
    print(f"PostgreSQL at {app.host}:{app.port}, database {app.dbname}")
    print("1. Login and database")
    ensure_login_and_database(app, AdminLogin(app, args.admin_user, args.admin_password))
    print("2. Tables")
    create_tables()
    if args.no_demo:
        print("3. Demo data skipped (--no-demo)")
    else:
        print("3. Demo data")
        load_demo_data()
    print("\nDone. Start the server: uvicorn app.main:app --reload --host 0.0.0.0 --port 8000")


if __name__ == "__main__":
    main()
