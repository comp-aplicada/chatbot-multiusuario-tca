"""Checagem de Origin contra CSRF (spec, seção 6.3; T-SEC em 11.1).

Ainda não há rota que mude estado (elas entram na #59, #60, #67 e #68). O
middleware roda antes do roteamento, então um POST em `/api/users/me`, que só
aceita GET, mostra o efeito: com origem errada, 403; com a certa, chega ao
roteamento e recebe 405.
"""

import pytest

from .conftest import ORIGIN

FORBIDDEN = {
    "error": {
        "code": "forbidden_origin",
        "message": "Origem da requisição não permitida.",
    }
}


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
async def test_metodo_que_muda_estado_sem_origin_e_sem_referer_responde_403(
    client, method
):
    del client.headers["Origin"]

    response = await client.request(method, "/api/users/me")

    assert response.status_code == 403
    assert response.json() == FORBIDDEN


@pytest.mark.parametrize(
    "origin",
    [
        "https://site-malicioso.example",
        "http://test.example",  # sufixo não vale
        "https://test",  # esquema diferente
        "http://test:8080",  # porta diferente
        "null",  # iframe sandbox, arquivo local
    ],
)
async def test_origin_diferente_de_app_origin_responde_403(client, origin):
    response = await client.post("/api/users/me", headers={"Origin": origin})

    assert response.status_code == 403
    assert response.json() == FORBIDDEN


async def test_origin_certo_passa_pelo_middleware(client):
    response = await client.post("/api/users/me")

    assert response.status_code == 405  # chegou ao roteamento


async def test_origin_compara_sem_diferenciar_maiusculas_nem_barra_final(client):
    response = await client.post(
        "/api/users/me", headers={"Origin": ORIGIN.upper() + "/"}
    )

    assert response.status_code == 405


async def test_sem_origin_vale_a_origem_do_referer(client):
    del client.headers["Origin"]

    certo = await client.post(
        "/api/users/me", headers={"Referer": f"{ORIGIN}/documentos?x=1"}
    )
    errado = await client.post(
        "/api/users/me", headers={"Referer": "https://outro.example/pagina"}
    )

    assert certo.status_code == 405
    assert errado.status_code == 403


async def test_origin_tem_prioridade_sobre_o_referer(client):
    response = await client.post(
        "/api/users/me",
        headers={"Origin": "https://outro.example", "Referer": f"{ORIGIN}/"},
    )

    assert response.status_code == 403


async def test_get_nao_exige_origin(client):
    del client.headers["Origin"]

    response = await client.get("/api/health")

    assert response.status_code == 200


async def test_fora_de_api_nao_e_checado(client):
    del client.headers["Origin"]

    response = await client.post("/outra-coisa")

    assert response.status_code == 404
