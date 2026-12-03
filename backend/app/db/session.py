"""Conexão com o Postgres (spec, seção 6.2).

Uma `AsyncEngine` por processo, criada no lifespan. Cada requisição recebe uma
`AsyncSession` própria por `DbSession`: commit no fim da rota, rollback se ela
levantar exceção.

`DbSession` usa `Depends(..., scope="function")` de propósito. No escopo padrão
do FastAPI, o código depois do `yield` roda quando a resposta já foi montada, e
um commit que falha ali não muda o 200 que o cliente recebe (achado 32). No
escopo da função, o commit acontece antes, e a falha vira erro na resposta.
"""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

POOL_SIZE = 10


def create_engine(database_url: str, **kwargs) -> AsyncEngine:
    kwargs.setdefault("pool_size", POOL_SIZE)
    # Descarta conexões que o Postgres fechou (restart do container).
    kwargs.setdefault("pool_pre_ping", True)
    # Os erros do SQLAlchemy citam os parâmetros do comando, que podem ser o
    # texto de um resumo ou de um documento; os logs não podem ter isso (6.9).
    kwargs.setdefault("hide_parameters", True)
    return create_async_engine(database_url, **kwargs)


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    # expire_on_commit=False: depois do commit, a rota ainda lê os objetos para
    # montar a resposta sem nova ida ao banco.
    return async_sessionmaker(engine, expire_on_commit=False)


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    factory: async_sessionmaker[AsyncSession] = request.app.state.db_sessions
    async with factory() as session:
        try:
            yield session
        except BaseException:
            await session.rollback()
            raise
        await session.commit()


DbSession = Annotated[AsyncSession, Depends(get_db, scope="function")]
