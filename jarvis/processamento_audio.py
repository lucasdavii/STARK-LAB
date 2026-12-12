"""Processamento local e leve para captura de fala.

O módulo não faz chamadas de rede. A supressão preferencial usa a biblioteca
SpeexDSP do sistema e recorre a um filtro espectral NumPy quando ela não está
disponível. O WebRTC VAD continua responsável por classificar fala.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import math
from collections import deque
from dataclasses import dataclass
from typing import Protocol

import numpy as np
import webrtcvad
from scipy.signal import butter, sosfilt


INT16_MAX = 32768.0
EPSILON = 1e-7


@dataclass(frozen=True)
class ConfiguracaoAudio:
    taxa: int = 48_000
    frame_ms: int = 20
    calibracao_s: float = 2.0
    pre_roll_ms: int = 600
    janela_inicio_ms: int = 120
    votos_inicio: int = 3
    silencio_fim_ms: int = 1_000
    fim_adaptativo: bool = False
    tempo_maximo_s: float = 15.0
    # Modo 0 é o menos agressivo. A supressão e o limiar de SNR seguram o
    # ruído, enquanto o VAD preserva vozes baixas.
    modo_vad: int = 0
    snr_inicio_db: float = 1.5
    snr_continuacao_db: float = -1.0
    supressao_db: int = -18
    corte_graves_hz: int = 80

    @property
    def amostras_frame(self) -> int:
        return int(self.taxa * self.frame_ms / 1_000)

    def frames_para_ms(self, duracao_ms: int) -> int:
        return max(1, math.ceil(duracao_ms / self.frame_ms))


@dataclass(frozen=True)
class AnaliseFrame:
    audio: np.ndarray
    vad: bool
    rms: float
    ruido_rms: float
    snr_db: float
    candidato_inicio: bool
    fala_ativa: bool


class SupressorRuido(Protocol):
    nome: str

    def processar(
        self,
        audio: np.ndarray,
        aprender_ruido: bool = False,
    ) -> np.ndarray: ...

    def fechar(self) -> None: ...


def normalizar_frame(audio: np.ndarray, tamanho: int) -> np.ndarray:
    frame = np.asarray(audio, dtype=np.int16).reshape(-1)
    if frame.size != tamanho:
        raise ValueError(
            f"Frame inválido: {frame.size} amostras; esperado {tamanho}."
        )
    return np.ascontiguousarray(frame)


def calcular_rms(audio: np.ndarray) -> float:
    normalizado = np.asarray(audio, dtype=np.float32).reshape(-1) / INT16_MAX
    if normalizado.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(normalizado * normalizado)))


class SupressorSpeexDSP:
    """Wrapper mínimo do pré-processador SpeexDSP instalado no sistema."""

    nome = "speexdsp"

    _SET_DENOISE = 0
    _SET_AGC = 2
    _SET_NOISE_SUPPRESS = 18

    def __init__(self, config: ConfiguracaoAudio):
        caminho = ctypes.util.find_library("speexdsp")
        if not caminho:
            raise RuntimeError("libspeexdsp não encontrada")

        self._lib = ctypes.CDLL(caminho)
        self._lib.speex_preprocess_state_init.restype = ctypes.c_void_p
        self._lib.speex_preprocess_state_init.argtypes = [
            ctypes.c_int,
            ctypes.c_int,
        ]
        self._lib.speex_preprocess_run.restype = ctypes.c_int
        self._lib.speex_preprocess_run.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_int16),
        ]
        self._lib.speex_preprocess_ctl.restype = ctypes.c_int
        self._lib.speex_preprocess_ctl.argtypes = [
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_void_p,
        ]
        self._lib.speex_preprocess_state_destroy.argtypes = [ctypes.c_void_p]

        self._tamanho = config.amostras_frame
        self._estado = self._lib.speex_preprocess_state_init(
            self._tamanho,
            config.taxa,
        )
        if not self._estado:
            raise RuntimeError("Não foi possível inicializar SpeexDSP")

        self._configurar(self._SET_DENOISE, 1)
        self._configurar(self._SET_AGC, 0)
        self._configurar(self._SET_NOISE_SUPPRESS, config.supressao_db)

    def _configurar(self, operacao: int, valor: int) -> None:
        argumento = ctypes.c_int(valor)
        resultado = self._lib.speex_preprocess_ctl(
            self._estado,
            operacao,
            ctypes.byref(argumento),
        )
        if resultado != 0:
            raise RuntimeError(f"Falha ao configurar SpeexDSP ({operacao})")

    def processar(
        self,
        audio: np.ndarray,
        aprender_ruido: bool = False,
    ) -> np.ndarray:
        del aprender_ruido  # O estimador interno do Speex é sempre adaptativo.
        frame = normalizar_frame(audio, self._tamanho).copy()
        ponteiro = frame.ctypes.data_as(ctypes.POINTER(ctypes.c_int16))
        self._lib.speex_preprocess_run(self._estado, ponteiro)
        return frame

    def fechar(self) -> None:
        if getattr(self, "_estado", None):
            self._lib.speex_preprocess_state_destroy(self._estado)
            self._estado = None

    def __del__(self) -> None:
        self.fechar()


class SupressorEspectral:
    """Fallback NumPy para máquinas sem SpeexDSP.

    É um filtro de Wiener simples com piso de ganho conservador. O objetivo é
    ajudar o VAD sem apagar consoantes fracas ou introduzir uma dependência de
    rede/modelo.
    """

    nome = "espectral-numpy"

    def __init__(self, config: ConfiguracaoAudio):
        self._config = config
        self._tamanho = config.amostras_frame
        self._ruido_potencia: np.ndarray | None = None
        self._ganho_anterior: np.ndarray | None = None
        frequencias = np.fft.rfftfreq(self._tamanho, 1 / config.taxa)
        self._mascara_fala = (frequencias >= 70) & (frequencias <= 10_000)

    def processar(
        self,
        audio: np.ndarray,
        aprender_ruido: bool = False,
    ) -> np.ndarray:
        frame = normalizar_frame(audio, self._tamanho)
        flutuante = frame.astype(np.float32) / INT16_MAX
        espectro = np.fft.rfft(flutuante)
        potencia = np.abs(espectro) ** 2

        if self._ruido_potencia is None:
            self._ruido_potencia = potencia.copy()
        elif aprender_ruido:
            alfa = 0.08
            self._ruido_potencia = (
                (1 - alfa) * self._ruido_potencia + alfa * potencia
            )

        ruido = self._ruido_potencia
        snr_posterior = potencia / (ruido + EPSILON)
        ganho = np.clip(1.0 - 1.15 / (snr_posterior + EPSILON), 0.18, 1.0)
        ganho[~self._mascara_fala] *= 0.35

        if self._ganho_anterior is not None:
            ganho = 0.65 * self._ganho_anterior + 0.35 * ganho
        self._ganho_anterior = ganho

        filtrado = np.fft.irfft(espectro * ganho, n=self._tamanho)
        return np.int16(np.clip(filtrado, -1.0, 1.0) * 32767)

    def fechar(self) -> None:
        return None


def criar_supressor(config: ConfiguracaoAudio) -> SupressorRuido:
    try:
        return SupressorSpeexDSP(config)
    except (OSError, RuntimeError):
        return SupressorEspectral(config)


class DetectorFala:
    """Combina supressão local, WebRTC VAD e SNR relativo ao ambiente."""

    def __init__(
        self,
        config: ConfiguracaoAudio | None = None,
        supressor: SupressorRuido | None = None,
        vad: object | None = None,
    ):
        self.config = config or ConfiguracaoAudio()
        self.supressor = supressor or criar_supressor(self.config)
        self.vad = vad or webrtcvad.Vad(self.config.modo_vad)
        self.ruido_rms: float | None = None
        self._passa_altas = (butter(2, self.config.corte_graves_hz,
            btype="highpass", fs=self.config.taxa, output="sos")
            if self.config.corte_graves_hz else None)
        self._estado_filtro = (np.zeros((len(self._passa_altas), 2))
            if self._passa_altas is not None else None)

    def _filtrar_graves(self, frame: np.ndarray) -> np.ndarray:
        if self._passa_altas is None:
            return frame
        filtrado, self._estado_filtro = sosfilt(
            self._passa_altas, np.asarray(frame, dtype=np.float32).reshape(-1),
            zi=self._estado_filtro,
        )
        return np.int16(np.clip(filtrado, -32768, 32767))

    @property
    def backend(self) -> str:
        return self.supressor.nome

    def calibrar(self, frames: list[np.ndarray]) -> float:
        if not frames:
            raise ValueError("A calibração precisa de pelo menos um frame")

        volumes = [
            calcular_rms(self.supressor.processar(self._filtrar_graves(frame), aprender_ruido=True))
            for frame in frames
        ]
        estabilizados = volumes[len(volumes) // 2 :] or volumes
        self.ruido_rms = max(
            float(np.percentile(estabilizados, 80)),
            EPSILON,
        )
        return self.ruido_rms

    def definir_ruido(self, ruido_rms: float) -> None:
        self.ruido_rms = max(float(ruido_rms), EPSILON)

    def processar(
        self,
        audio: np.ndarray,
        falando: bool = False,
    ) -> AnaliseFrame:
        if self.ruido_rms is None:
            raise RuntimeError("Detector usado antes da calibração")

        filtrado = self.supressor.processar(
            self._filtrar_graves(audio),
            aprender_ruido=not falando,
        )
        rms = calcular_rms(filtrado)
        detectado_vad = bool(
            self.vad.is_speech(filtrado.tobytes(), self.config.taxa)
        )
        snr_db = 20 * math.log10(
            (rms + EPSILON) / (self.ruido_rms + EPSILON)
        )
        candidato = detectado_vad and snr_db >= self.config.snr_inicio_db
        fala_ativa = detectado_vad and snr_db >= self.config.snr_continuacao_db

        # Acompanha mudanças lentas do ventilador, sem aprender transientes ou fala.
        if not falando and not detectado_vad and rms <= self.ruido_rms * 3:
            self.ruido_rms = 0.98 * self.ruido_rms + 0.02 * max(rms, EPSILON)

        return AnaliseFrame(
            audio=filtrado,
            vad=detectado_vad,
            rms=rms,
            ruido_rms=self.ruido_rms,
            snr_db=snr_db,
            candidato_inicio=candidato,
            fala_ativa=fala_ativa,
        )

    def fechar(self) -> None:
        self.supressor.fechar()


class SegmentadorVoz:
    """Máquina de estados que preserva o começo e o fim de uma frase."""

    def __init__(self, config: ConfiguracaoAudio | None = None):
        self.config = config or ConfiguracaoAudio()
        self._pre_roll = deque(
            maxlen=self.config.frames_para_ms(self.config.pre_roll_ms)
        )
        self._votos = deque(
            maxlen=self.config.frames_para_ms(self.config.janela_inicio_ms)
        )
        self._frames: list[np.ndarray] = []
        self._silencio = 0
        self._frames_apos_inicio = 0
        self._pausa_interna = 0
        self.tempo_fim_ms = 0
        self.motivo_fim = None
        self.falando = False
        self.finalizado = False

    @property
    def tem_candidato(self):
        return any(self._votos)

    def adicionar(self, analise: AnaliseFrame) -> str | None:
        if self.finalizado:
            raise RuntimeError("Segmento já finalizado")

        if not self.falando:
            self._pre_roll.append(analise.audio.copy())
            self._votos.append(analise.candidato_inicio)

            janela_completa = len(self._votos) == self._votos.maxlen
            if janela_completa and sum(self._votos) >= self.config.votos_inicio:
                self.falando = True
                self._frames.extend(self._pre_roll)
                return "inicio"
            return None

        self._frames.append(analise.audio.copy())
        self._frames_apos_inicio += 1

        if analise.fala_ativa:
            self._pausa_interna = max(self._pausa_interna, self._silencio)
            self._silencio = 0
        else:
            self._silencio += 1

        limite_silencio = self.config.frames_para_ms(self._limite_silencio_ms())
        limite_duracao = math.ceil(
            self.config.tempo_maximo_s * 1_000 / self.config.frame_ms
        )
        if (
            self._silencio >= limite_silencio
            or self._frames_apos_inicio >= limite_duracao
        ):
            self.finalizado = True
            self.motivo_fim = 'silencio' if self._silencio >= limite_silencio else 'limite'
            self.tempo_fim_ms = self._silencio * self.config.frame_ms
            return "fim"
        return None

    def _limite_silencio_ms(self):
        base = self.config.silencio_fim_ms
        if not self.config.fim_adaptativo:
            return base
        duracao = self._frames_apos_inicio - self._silencio
        # Ritmo anterior e duração são pistas acústicas; não inferem sintaxe.
        duracao_ms = duracao * self.config.frame_ms
        pausa_ms = self._pausa_interna * self.config.frame_ms
        if pausa_ms >= 400:
            return base + min(350, pausa_ms // 2)
        return base + 120 if duracao_ms > 3800 else base

    def obter_audio(self) -> np.ndarray:
        if not self._frames:
            return np.empty(0, dtype=np.int16)
        return np.concatenate(self._frames).astype(np.int16, copy=False)

