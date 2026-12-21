from alembic import context
from sqlalchemy import create_engine, text
import os

URL = os.environ.get("DATABASE_URL", "sqlite:///data/store.sqlite")


def run_migrations_online():
    engine = create_engine(URL)
    with engine.begin() as conn:
        for i in range(6):
            conn.execute(text(f"CREATE TABLE IF NOT EXISTS dummy_{i} (id INTEGER PRIMARY KEY)"))


if context.is_offline_mode():
    pass
else:
    run_migrations_online()
