"""Database engines and sessions.

Two connections, two purposes:

* ``app_session`` connects as the application role. Every transaction first sets
  ``app.user_id`` and ``app.roles`` so PostgreSQL row-level security decides what the request
  may read or write. A bug in the API cannot leak another participant's portfolio.
* ``owner_session`` connects as the schema owner, for migrations, data loads, the daily batch
  and audited admin actions that run after the API has checked the caller's role.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from functools import lru_cache
from uuid import UUID

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from shadowpf.core.settings import get_settings


@lru_cache
def app_engine() -> Engine:
    return create_engine(get_settings().database_url.get_secret_value(), pool_pre_ping=True, pool_size=10)


@lru_cache
def owner_engine() -> Engine:
    return create_engine(get_settings().database_owner_url.get_secret_value(), pool_pre_ping=True, pool_size=5)


def reset_engines() -> None:
    for fn in (app_engine, owner_engine):
        if fn.cache_info().currsize:
            fn().dispose()
        fn.cache_clear()


@contextmanager
def app_session(user_id: UUID | None, roles: Sequence[str]) -> Iterator[Session]:
    factory = sessionmaker(app_engine(), expire_on_commit=False)
    with factory() as s, s.begin():
        s.execute(
            text("SELECT set_config('app.user_id', :u, true), set_config('app.roles', :r, true)"),
            {"u": str(user_id) if user_id else "", "r": ",".join(sorted(set(roles)))},
        )
        yield s


@contextmanager
def owner_session() -> Iterator[Session]:
    factory = sessionmaker(owner_engine(), expire_on_commit=False)
    with factory() as s, s.begin():
        yield s
