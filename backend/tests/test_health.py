"""GET /api/health (spec, seções 6.2 e 7.7; T-DASH em 11.1)."""

from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.main import create_app

from .conftest import http_client, make_settings


async def test_health_com_banco_no_ar(client):
    response = await client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "database": "ok",
        "model": "Qwen/Qwen3.8-27B",
    }


async def test_health_com_banco_fora_do_ar_responde_503(caplog):
    # Porta 1 em 127.0.0.1: ninguém escuta, a conexão é recusada na hora.
    url = "postgresql+asyncpg://app:app@127.0.0.1:1/app"
    engine = create_async_engine(url, poolclass=NullPool)
    app = create_app(make_settings(database_url=url), engine=engine)

    async with app.router.lifespan_context(app), http_client(app) as client:
        response = await client.get("/api/health")

    await engine.dispose()
    assert response.status_code == 503
    assert response.json() == {
        "status": "error",
        "database": "error",
        "model": "Qwen/Qwen3.8-27B",
    }
    assert "health_database_error" in caplog.text
