"""Alembic environment. Migrations always run as the schema owner (SHADOWPF_DATABASE_OWNER_URL)."""

from alembic import context
from sqlalchemy import create_engine

from shadowpf.core.settings import get_settings
from shadowpf.db.models import Base

target_metadata = Base.metadata


def run_migrations_online() -> None:
    url = context.config.attributes.get("url") or get_settings().database_owner_url.get_secret_value()
    engine = create_engine(url)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


run_migrations_online()
