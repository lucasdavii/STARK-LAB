"""Diagnóstico local da captura de voz do JARVIS.

Este programa nunca envia áudio para serviços externos. Uma gravação só é
iniciada quando ``--gravar`` é informado explicitamente.
"""

from __future__ import annotations

import argparse
import json
import math
import time
from datetime import datetime
from pathlib import Path

import numpy as np
from scipy.io import wavfile
from scipy.signal import resample_poly

try:
    from .processamento_audio import (
        ConfiguracaoAudio,
        DetectorFala,
        SegmentadorVoz,
    )
except ImportError:
    from processamento_audio import (
        ConfiguracaoAudio,
        DetectorFala,
        SegmentadorVoz,
    )


def converter_int16(audio: np.ndarray) -> np.ndarray:
    dados = np.asarray(audio)
    if np.issubdtype(dados.dtype, np.floating):
        normalizado = np.clip(dados.astype(np.float32), -1.0, 1.0)
    elif dados.dtype == np.uint8:
        # PCM de 8 bits é sem sinal e tem o zero em 128.
        normalizado = (dados.astype(np.float32) - 128.0) / 128.0
    elif np.issubdtype(dados.dtype, np.integer):
        limite = max(abs(np.iinfo(dados.dtype).min), np.iinfo(dados.dtype).max)
        normalizado = dados.astype(np.float32) / limite
    else:
        raise ValueError(f"Formato de áudio não suportado: {dados.dtype}")

    if normalizado.ndim > 1:
        normalizado = np.mean(normalizado, axis=1)
    return np.int16(np.clip(normalizado, -1.0, 1.0) * 32767)


def carregar_wav(caminho: Path, taxa_destino: int) -> np.ndarray:
    taxa_origem, audio = wavfile.read(caminho)
    audio = converter_int16(audio)
    if taxa_origem != taxa_destino:
        divisor = math.gcd(int(taxa_origem), taxa_destino)
        audio = resample_poly(
            audio.astype(np.float32),
            taxa_destino // divisor,
            int(taxa_origem) // divisor,
        )
        audio = np.int16(np.clip(audio, -32768, 32767))
    return audio


def salvar_wav(caminho: Path, taxa: int, audio: np.ndarray) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    wavfile.write(caminho, taxa, converter_int16(audio))


def gravar_local(caminho: Path, segundos: float, taxa: int) -> np.ndarray:
    # Importação tardia: analisar WAVs não deve inicializar o hardware de áudio.
    import sounddevice as sd

    print(f"Gravação local de {segundos:.1f}s. Não haverá envio pela rede.")
    print("Mantenha silêncio nos 2 primeiros segundos para a calibração.")
    audio = sd.rec(
        int(segundos * taxa),
        samplerate=taxa,
        channels=1,
        dtype="int16",
    )
    sd.wait()
    audio = audio.reshape(-1)
    salvar_wav(caminho, taxa, audio)
    print(f"Gravação salva em: {caminho}")
    return audio


def analisar_audio(
    audio: np.ndarray,
    config: ConfiguracaoAudio | None = None,
    inicio_real_s: float | None = None,
    fim_real_s: float | None = None,
) -> tuple[dict, np.ndarray]:
    config = config or ConfiguracaoAudio()
    tamanho = config.amostras_frame
    audio = converter_int16(audio)
    total_frames = len(audio) // tamanho
    frames = [
        audio[indice * tamanho : (indice + 1) * tamanho]
        for indice in range(total_frames)
    ]
    total_calibracao = math.ceil(config.calibracao_s * 1_000 / config.frame_ms)
    if len(frames) <= total_calibracao:
        raise ValueError("Áudio curto demais para calibração e análise")

    detector = DetectorFala(config)
    ruido = detector.calibrar(frames[:total_calibracao])
    segmentador = SegmentadorVoz(config)
    segmentos = []
    snrs = []
    positivos_vad = 0
    candidatos = 0
    filtrados = []
    tempos_frame_ms = []

    inicio_processamento = time.perf_counter()
    for indice, frame in enumerate(frames[total_calibracao:], total_calibracao):
        inicio_frame = time.perf_counter()
        analise = detector.processar(frame, falando=segmentador.falando)
        tempos_frame_ms.append((time.perf_counter() - inicio_frame) * 1_000)
        filtrados.append(analise.audio)
        snrs.append(analise.snr_db)
        positivos_vad += int(analise.vad)
        candidatos += int(analise.candidato_inicio)
        evento = segmentador.adicionar(analise)
        instante_s = (indice + 1) * config.frame_ms / 1_000

        if evento == "inicio":
            segmentos.append(
                {
                    "deteccao_inicio_s": round(instante_s, 3),
                    "captura_desde_s": round(
                        max(0.0, instante_s - config.pre_roll_ms / 1_000),
                        3,
                    ),
                }
            )
        elif evento == "fim":
            segmentos[-1]["deteccao_fim_s"] = round(instante_s, 3)
            segmentos[-1]["duracao_audio_s"] = round(
                len(segmentador.obter_audio()) / config.taxa,
                3,
            )
            segmentador = SegmentadorVoz(config)

    tempo_total = time.perf_counter() - inicio_processamento
    frames_analisados = len(snrs)
    duracao_analisada = frames_analisados * config.frame_ms / 1_000
    relatorio = {
        "gerado_em": datetime.now().astimezone().isoformat(timespec="seconds"),
        "processamento_local": True,
        "taxa_hz": config.taxa,
        "frame_ms": config.frame_ms,
        "backend_supressao": detector.backend,
        "corte_graves_hz": config.corte_graves_hz,
        "ruido_rms": round(ruido, 6),
        "duracao_analisada_s": round(duracao_analisada, 3),
        "vad_positivo_pct": round(100 * positivos_vad / frames_analisados, 2),
        "candidato_inicio_pct": round(100 * candidatos / frames_analisados, 2),
        "snr_db_mediana": round(float(np.median(snrs)), 2),
        "snr_db_p95": round(float(np.percentile(snrs, 95)), 2),
        "processamento_ms_por_frame_p95": round(
            float(np.percentile(tempos_frame_ms, 95)),
            3,
        ),
        "fator_tempo_real": round(tempo_total / max(duracao_analisada, 1e-9), 4),
        "segmentos": segmentos,
    }

    if segmentos and inicio_real_s is not None:
        primeiro = segmentos[0]
        primeiro["latencia_inicio_ms"] = round(
            (primeiro["deteccao_inicio_s"] - inicio_real_s) * 1_000,
            1,
        )
        primeiro["margem_pre_roll_ms"] = round(
            (inicio_real_s - primeiro["captura_desde_s"]) * 1_000,
            1,
        )
    if segmentos and fim_real_s is not None and "deteccao_fim_s" in segmentos[0]:
        segmentos[0]["latencia_fim_ms"] = round(
            (segmentos[0]["deteccao_fim_s"] - fim_real_s) * 1_000,
            1,
        )

    detector.fechar()
    audio_filtrado = (
        np.concatenate(filtrados) if filtrados else np.empty(0, dtype=np.int16)
    )
    return relatorio, audio_filtrado


def criar_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Mede localmente a supressão e a detecção de fala do JARVIS."
    )
    origem = parser.add_mutually_exclusive_group(required=True)
    origem.add_argument("--arquivo", type=Path, help="WAV local para analisar")
    origem.add_argument(
        "--gravar",
        type=float,
        metavar="SEGUNDOS",
        help="grava explicitamente do microfone e analisa localmente",
    )
    parser.add_argument(
        "--saida",
        type=Path,
        help="WAV local obrigatório com --gravar",
    )
    parser.add_argument("--relatorio", type=Path, help="salva as métricas em JSON")
    parser.add_argument("--fim-adaptativo", action="store_true",
                        help="reproduz o critério de fim de fala do modo de voz natural")
    parser.add_argument(
        "--salvar-filtrado",
        type=Path,
        help="salva o trecho pós-calibração já filtrado",
    )
    parser.add_argument(
        "--inicio-fala",
        type=float,
        help="instante real do início da fala, em segundos",
    )
    parser.add_argument(
        "--fim-fala",
        type=float,
        help="instante real do fim da fala, em segundos",
    )
    return parser


def main() -> int:
    parser = criar_parser()
    args = parser.parse_args()
    config = ConfiguracaoAudio(fim_adaptativo=args.fim_adaptativo)

    if args.gravar is not None:
        if args.gravar <= config.calibracao_s:
            parser.error("--gravar deve superar o período de calibração de 2s")
        if args.saida is None:
            parser.error("--saida é obrigatório com --gravar")
        audio = gravar_local(args.saida, args.gravar, config.taxa)
    else:
        audio = carregar_wav(args.arquivo, config.taxa)

    relatorio, filtrado = analisar_audio(
        audio,
        config,
        inicio_real_s=args.inicio_fala,
        fim_real_s=args.fim_fala,
    )
    texto = json.dumps(relatorio, ensure_ascii=False, indent=2)
    print(texto)

    if args.relatorio:
        args.relatorio.parent.mkdir(parents=True, exist_ok=True)
        args.relatorio.write_text(texto + "\n", encoding="utf-8")
    if args.salvar_filtrado:
        salvar_wav(args.salvar_filtrado, config.taxa, filtrado)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

