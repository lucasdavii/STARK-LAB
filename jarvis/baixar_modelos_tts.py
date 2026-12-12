"""Baixa modelos TTS públicos para uso local, sem acessar credenciais."""

from __future__ import annotations

import shutil
import urllib.request
from pathlib import Path

from .falar import DIRETORIO_MODELOS


PIPER_VOZES = ("jeff",)


def baixar(url: str, destino: Path) -> None:
    if destino.is_file() and destino.stat().st_size > 0:
        print(f"Já existe: {destino}")
        return

    destino.parent.mkdir(parents=True, exist_ok=True)
    temporario = destino.with_suffix(destino.suffix + ".part")
    pedido = urllib.request.Request(
        url,
        headers={"User-Agent": "STARK-LAB-local-TTS/1.0"},
    )
    print(f"Baixando {destino.name}...")
    try:
        with urllib.request.urlopen(pedido, timeout=60) as origem:
            with temporario.open("wb") as saida:
                shutil.copyfileobj(origem, saida)
        temporario.replace(destino)
    except Exception:
        temporario.unlink(missing_ok=True)
        raise


def baixar_piper() -> None:
    pasta = DIRETORIO_MODELOS / "piper"
    for nome in PIPER_VOZES:
        base = f"pt_BR-{nome}-medium"
        prefixo = (
            "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/"
            f"pt/pt_BR/{nome}/medium/{base}.onnx"
        )
        baixar(prefixo, pasta / f"{base}.onnx")
        baixar(prefixo + ".json", pasta / f"{base}.onnx.json")


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    baixar_piper()

    print(f"Modelos guardados em {DIRETORIO_MODELOS}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

