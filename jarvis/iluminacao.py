"""Iluminação reativa local a partir dos eventos de reprodução."""
from __future__ import annotations

import heapq
import math
import queue
import time
from dataclasses import dataclass

try:
    from .eventos import Estado
except ImportError:
    from eventos import Estado


@dataclass(frozen=True)
class ConfiguracaoIluminacao:
    limiar: float = 0.012
    referencia_inicial: float = 0.15
    ataque_s: float = 0.04
    decaimento_s: float = 0.18
    ajuste_s: float = 4.0
    gamma: float = 0.7

    def __post_init__(self):
        if not 0 <= self.limiar < 1 or not self.limiar < self.referencia_inicial <= 1:
            raise ValueError("Limiar ou referência inválida")
        if min(self.ataque_s, self.decaimento_s, self.ajuste_s, self.gamma) <= 0:
            raise ValueError("Tempos e gama devem ser positivos")


class IluminacaoVirtual:
    conectado = False

    def atualizar(self, pwm):
        self.pwm = pwm

    def fechar(self):
        self.pwm = 0


class IluminacaoSerial:
    """Adaptador preparado para um transporte e protocolo fornecidos pelo firmware."""

    def __init__(self, transporte, codificar):
        self.transporte = transporte
        self.codificar = codificar
        self.conectado = True

    def atualizar(self, pwm):
        try:
            self.transporte.write(self.codificar(pwm))
        except (OSError, IOError):
            self.conectado = False
            raise

    def fechar(self):
        self.transporte.close()
        self.conectado = False


class Reativo:
    def __init__(self, config=None):
        self.config = config or ConfiguracaoIluminacao()
        self.referencia = self.config.referencia_inicial
        self.nivel = 0.0
        self.estado = Estado.IDLE
        self.desde = 0.0
        self.ultimo = None
        self.rms = 0.0
        self.onda = ()
        self.duracao = .02
        self.pendentes = []
        self.rodando = False
        self.inicio = 0.0

    def evento(self, evento, agora):
        dados = evento.como_dict()["dados"]
        if evento.tipo == "estado":
            self.estado = evento.estado
            self.desde = agora
            if self.estado != Estado.SPEAKING:
                self.rodando = False
                self.pendentes.clear()
                self.rms = 0.0
                self.onda = ()
        elif evento.tipo == "reproducao_inicio":
            self.rodando = True
            self.pendentes.clear()
            self.rms = 0.0
            self.onda = ()
        elif evento.tipo == 'microfone_nivel' and self.estado == Estado.LISTENING:
            self.rms = max(0.0, min(1.0, float(dados.get('rms', 0))))
            self.inicio = agora
            self.duracao = .1
            self.onda = ()
        elif evento.tipo == "audio_intensidade" and not dados.get("final"):
            instante = dados.get("instante_reproducao_s")
            if self.rodando and instante is not None and math.isfinite(instante):
                if instante >= agora - 0.12 and instante <= agora + 1:
                    heapq.heappush(self.pendentes, (instante, evento.sequencia,
                                                    float(dados["rms"]), float(dados["duracao_s"]),
                                                    tuple(dados.get("onda", ()))))
                    if len(self.pendentes) > 100:
                        heapq.heappop(self.pendentes)
        elif evento.tipo in ("reproducao_aborto", "reproducao_fim") or (
            evento.tipo == "audio_intensidade" and dados.get("final")
        ):
            self.rodando = False
            self.pendentes.clear()
            self.rms = 0.0
            self.onda = ()

    def atualizar(self, agora):
        dt = .02 if self.ultimo is None else max(0, min(.2, agora - self.ultimo))
        self.ultimo = agora
        while self.pendentes and self.pendentes[0][0] <= agora:
            self.inicio, _, self.rms, self.duracao, self.onda = heapq.heappop(self.pendentes)
        if agora > self.inicio + self.duracao + .04:
            self.rms = 0.0
            self.onda = ()
        rms = max(0., min(1., self.rms))
        if self.estado == Estado.SPEAKING and self.rodando:
            if rms > self.config.limiar:
                alvo_ref = max(self.config.limiar * 2, rms * 1.8)
                alfa = 1 - math.exp(-dt / self.config.ajuste_s)
                self.referencia += alfa * (alvo_ref - self.referencia)
            normalizado = max(0., min(1., (rms - self.config.limiar) /
                                          max(.001, self.referencia - self.config.limiar)))
            alvo = normalizado ** self.config.gamma
        else:
            tempo = max(0, agora - self.desde)
            alvo = {
                Estado.BOOTING: min(.55, tempo * .5),
                Estado.IDLE: 0.0,
                Estado.LISTENING: .18,
                Estado.PROCESSING: .17 + .12 * math.sin(tempo * 2 * math.pi / 2),
                Estado.EXECUTING: .28 + .18 * math.sin(tempo * 2 * math.pi / .7),
                Estado.ERROR: .16 + .22 * (math.sin(tempo * 2 * math.pi / 1.4) > 0),
                Estado.SHUTDOWN: 0.0,
                Estado.SPEAKING: 0.0,
            }[self.estado]
        constante = self.config.ataque_s if alvo > self.nivel else self.config.decaimento_s
        self.nivel += (alvo - self.nivel) * (1 - math.exp(-dt / constante))
        self.nivel = max(0.0, min(1.0, self.nivel))
        return round(self.nivel * 255)

    def limpar(self):
        self.pendentes.clear()
        self.rodando = False
        self.rms = 0


def executar(bus, dispositivo, parar, publicar=None):
    """Consumidor limitado, fora do callback de áudio, atualização máxima 50 Hz."""
    fila = bus.assinar(capacidade=128, tipos={"estado", "reproducao_inicio",
        "audio_intensidade", "microfone_nivel", "tts_requisicao_inicio", "reproducao_aborto", "reproducao_fim", "legenda_audio", "erro",
        "automacao", "hardware_connected", "hardware_disconnected", "comando_fisico",
        "diagnostico_automatico", "apresentacao_painel"})
    reativo = Reativo()
    reativo.estado = bus.estado
    reativo.desde = time.monotonic()
    hardware_ok = bool(dispositivo.conectado)
    try:
        while not parar.is_set():
            inicio = time.monotonic()
            recentes = []
            while True:
                try:
                    recentes.append(fila.get_nowait())
                except queue.Empty:
                    break
            for evento in recentes:
                reativo.evento(evento, inicio)
            pwm = reativo.atualizar(inicio)
            try:
                if hasattr(dispositivo, 'sincronizar'):
                    dispositivo.sincronizar(reativo.estado == Estado.SPEAKING and reativo.rodando)
                efetivo = dispositivo.atualizar(pwm)
                if efetivo is not None:
                    pwm = efetivo
            except (OSError, IOError):
                if hardware_ok:
                    hardware_ok = False
                    bus.emitir("hardware_disconnected")
            if publicar:
                publicar(reativo, pwm, recentes, hardware_ok)
            parar.wait(max(0, .02 - (time.monotonic() - inicio)))
    finally:
        bus.desassinar(fila)
        try:
            dispositivo.atualizar(0)
        except (OSError, IOError):
            pass
        dispositivo.fechar()
