"""Foto de perfil (spec, seção 6.4).

A imagem enviada nunca é guardada como veio. Ela é aberta com o Pillow, aceita
só se for PNG, JPEG ou WebP pelo conteúdo (não pela extensão nem pelo
Content-Type), reduzida para no máximo 512x512 e regravada como WebP. Regravar
descarta o EXIF (inclusive o GPS), o XMP e qualquer conteúdo escondido no
arquivo original.

`process_avatar` gasta CPU: as rotas chamam com `asyncio.to_thread`.
"""

import os
import warnings
from io import BytesIO
from pathlib import Path
from uuid import UUID

from PIL import Image, ImageOps, UnidentifiedImageError

from app.errors import ApiError

MAX_PIXELS = 25_000_000  # contra bombas de descompressão (6.4, item 2)
AVATAR_SIZE = 512
ACCEPTED_FORMATS = {"PNG", "JPEG", "WEBP"}
AVATARS_DIR = "avatars"

Image.MAX_IMAGE_PIXELS = MAX_PIXELS


def _unsupported() -> ApiError:
    return ApiError("unsupported_image")


def process_avatar(data: bytes) -> bytes:
    """Valida a imagem e devolve o WebP de até 512x512, sem metadados.

    Levanta 415 `unsupported_image` para formato não aceito, arquivo que não
    decodifica ou imagem acima de 25 milhões de pixels. O limite de bytes
    (413) é conferido antes, por quem lê o upload.
    """
    try:
        with warnings.catch_warnings():
            # Entre 1x e 2x o MAX_IMAGE_PIXELS o Pillow só avisa; aqui vira erro.
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data)) as image:
                if image.format not in ACCEPTED_FORMATS:
                    raise _unsupported()
                width, height = image.size
                if width * height > MAX_PIXELS:
                    raise _unsupported()
                image.load()
                # Aplica a rotação do EXIF antes de descartá-lo, para a foto
                # tirada no celular não sair deitada.
                upright = ImageOps.exif_transpose(image)
    except ApiError:
        raise
    except (
        UnidentifiedImageError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        OSError,
        SyntaxError,
        ValueError,
        EOFError,
    ):
        raise _unsupported() from None

    has_alpha = upright.mode in ("RGBA", "LA", "PA") or (
        upright.mode == "P" and "transparency" in upright.info
    )
    clean = upright.convert("RGBA" if has_alpha else "RGB")
    clean.info = {}  # nada do arquivo original passa para o novo
    clean.thumbnail((AVATAR_SIZE, AVATAR_SIZE), Image.Resampling.LANCZOS)

    output = BytesIO()
    clean.save(output, format="WEBP", quality=85, method=4)
    return output.getvalue()


def avatar_relative_path(user_id: UUID) -> str:
    """Caminho relativo ao UPLOAD_DIR, só com o UUID (sem nome do usuário)."""
    return f"{AVATARS_DIR}/{user_id}.webp"


def save_avatar(upload_dir: Path, user_id: UUID, webp: bytes) -> str:
    """Grava a foto com permissão 0600 e devolve o caminho relativo.

    Escreve num temporário e troca com `os.replace`, para uma leitura no meio
    da troca nunca ver o arquivo pela metade.
    """
    relative = avatar_relative_path(user_id)
    target = upload_dir / relative
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(webp)
        os.replace(temporary, target)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return relative


def delete_avatar_file(upload_dir: Path, relative: str | None) -> None:
    if relative:
        (upload_dir / relative).unlink(missing_ok=True)
