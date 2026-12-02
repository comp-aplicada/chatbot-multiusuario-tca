"""Foto de perfil: validação e regravação (spec, seção 6.4)."""

import stat
from io import BytesIO
from uuid import uuid4

import pytest
from PIL import Image

from app.errors import ApiError
from app.users.avatar import (
    delete_avatar_file,
    process_avatar,
    save_avatar,
)


def encode(image: Image.Image, fmt: str, **kwargs) -> bytes:
    buffer = BytesIO()
    image.save(buffer, fmt, **kwargs)
    return buffer.getvalue()


def decode(data: bytes) -> Image.Image:
    image = Image.open(BytesIO(data))
    image.load()
    return image


@pytest.mark.parametrize("fmt", ["PNG", "JPEG", "WEBP"])
def test_aceita_png_jpeg_e_webp_e_devolve_webp(fmt):
    data = encode(Image.new("RGB", (100, 80), "green"), fmt)

    out = decode(process_avatar(data))

    assert out.format == "WEBP"
    assert out.size == (100, 80)  # menor que 512: não aumenta


@pytest.mark.parametrize(
    ("size", "expected"),
    [((2000, 1000), (512, 256)), ((300, 1200), (128, 512)), ((512, 512), (512, 512))],
)
def test_reduz_para_caber_em_512_mantendo_a_proporcao(size, expected):
    out = decode(process_avatar(encode(Image.new("RGB", size, "blue"), "PNG")))

    assert out.size == expected


def test_aplica_a_rotacao_do_exif_antes_de_descartar():
    exif = Image.Exif()
    exif[0x0112] = 6  # foto de celular "deitada": girar 90 graus
    data = encode(Image.new("RGB", (400, 200), "red"), "JPEG", exif=exif.tobytes())

    out = decode(process_avatar(data))

    assert out.size == (200, 400)
    assert dict(out.getexif()) == {}


def test_mantem_a_transparencia():
    data = encode(Image.new("RGBA", (50, 50), (0, 0, 255, 100)), "PNG")

    out = decode(process_avatar(data))

    assert out.mode == "RGBA"
    assert out.getpixel((10, 10))[3] < 255


def test_descarta_comentarios_e_metadados():
    data = encode(Image.new("RGB", (50, 50)), "JPEG", comment=b"segredo-escondido")
    assert b"segredo-escondido" in data

    assert b"segredo-escondido" not in process_avatar(data)


@pytest.mark.parametrize(
    "data",
    [
        encode(Image.new("RGB", (10, 10)), "GIF"),
        encode(Image.new("RGB", (10, 10)), "BMP"),
        encode(Image.new("RGB", (10, 10)), "TIFF"),
        b"%PDF-1.4 um pdf renomeado",
        b"",
        encode(Image.new("RGB", (200, 200)), "PNG")[:100],  # truncado
    ],
    ids=["gif", "bmp", "tiff", "pdf", "vazio", "truncado"],
)
def test_recusa_o_que_nao_e_png_jpeg_ou_webp_valido(data):
    with pytest.raises(ApiError) as caught:
        process_avatar(data)

    assert (caught.value.status, caught.value.code) == (415, "unsupported_image")


@pytest.mark.parametrize("size", [(5001, 5000), (7000, 7000)])
def test_recusa_imagem_acima_de_25_milhoes_de_pixels(size):
    """Bomba de descompressão: poucos KB no arquivo, milhões de pixels."""
    data = encode(Image.new("1", size), "PNG", optimize=True)
    assert len(data) < 200_000

    with pytest.raises(ApiError) as caught:
        process_avatar(data)

    assert caught.value.code == "unsupported_image"


def test_grava_com_permissao_0600_e_caminho_so_com_uuid(tmp_path):
    user_id = uuid4()

    relative = save_avatar(tmp_path, user_id, b"webp")

    assert relative == f"avatars/{user_id}.webp"
    path = tmp_path / relative
    assert path.read_bytes() == b"webp"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert not list(tmp_path.glob("avatars/*.tmp"))


def test_regravar_troca_o_arquivo(tmp_path):
    user_id = uuid4()
    save_avatar(tmp_path, user_id, b"antiga")

    relative = save_avatar(tmp_path, user_id, b"nova")

    assert (tmp_path / relative).read_bytes() == b"nova"


def test_apagar_foto_inexistente_nao_falha(tmp_path):
    delete_avatar_file(tmp_path, "avatars/nao-existe.webp")
    delete_avatar_file(tmp_path, None)
