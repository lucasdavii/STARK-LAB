"""Estados e eventos locais, sem dependências de hardware ou rede.

Cada consumidor recebe sua própria fila limitada. Consumidores lentos perdem
os eventos mais antigos; sequência e estado atual permitem ressincronizar.
"""
from __future__ import annotations

import json
import time
from contextlib import contextmanager
from dataclasses import dataclass
from enum import Enum
from queue import Empty, Full, Queue
from threading import Lock, RLock


class Estado(str, Enum):
    BOOTING = "BOOTING"
    IDLE = "IDLE"
    LISTENING = "LISTENING"
    PROCESSING = "PROCESSING"
    EXECUTING = "EXECUTING"
    SPEAKING = "SPEAKING"
    ERROR = "ERROR"
    SHUTDOWN = "SHUTDOWN"


@dataclass(frozen=True)
class Evento:
    sequencia: int
    tipo: str
    estado: Estado
    tempo_monotonico_s: float
    dados_json: str

    def como_dict(self):
        return {"versao": 1, "sequencia": self.sequencia, "tipo": self.tipo,
                "estado": self.estado.value, "tempo_monotonico_s": self.tempo_monotonico_s,
                "dados": json.loads(self.dados_json)}


class GerenciadorEventos:
    def __init__(self):
        self._estado = Estado.IDLE
        self._sequencia = 0
        self._filas = []
        self._lock = RLock()
        self._ultima_falha = None
        # Uma única sessão de entrada OU saída, incluindo a cauda acústica.
        self.audio_lock = Lock()

    @property
    def estado(self):
        with self._lock:
            return self._estado

    @property
    def ultima_falha(self):
        with self._lock:
            return self._ultima_falha

    def assinar(self, capacidade=256, *, tipos=None):
        if capacidade < 1:
            raise ValueError("capacidade deve ser positiva")
        fila = Queue(maxsize=capacidade)
        with self._lock:
            self._filas.append((fila, frozenset(tipos) if tipos is not None else None))
        return fila

    def desassinar(self, fila):
        with self._lock:
            for assinatura in self._filas:
                if assinatura[0] is fila:
                    self._filas.remove(assinatura)
                    return
            raise ValueError("Fila sem assinatura")

    def emitir(self, tipo, **dados):
        # Cópia imutável e serializável; nunca inclui áudio bruto ou credenciais.
        serializado = json.dumps(dados, ensure_ascii=False, allow_nan=False)
        with self._lock:
            self._sequencia += 1
            evento = Evento(self._sequencia, tipo, self._estado, time.monotonic(), serializado)
            for fila, tipos in self._filas:
                if tipos is not None and tipo not in tipos:
                    continue
                try:
                    fila.put_nowait(evento)
                except Full:
                    try:
                        fila.get_nowait()
                    except Empty:
                        pass
                    fila.put_nowait(evento)
            return evento

    def mudar(self, estado, **dados):
        estado = Estado(estado)
        with self._lock:
            if estado != self._estado:
                anterior = self._estado
                self._estado = estado
                self.emitir("estado", anterior=anterior.value, **dados)

    def erro(self, origem, erro):
        # Só a classe da exceção: mensagens externas podem conter dados privados.
        with self._lock:
            self._ultima_falha = (origem, time.monotonic())
            self.mudar(Estado.ERROR)
            self.emitir("erro", origem=origem, classe=type(erro).__name__)

    @contextmanager
    def operacao(self, estado, **dados):
        anterior = self.estado
        self.mudar(estado, **dados)
        try:
            yield
        except BaseException as erro:
            if isinstance(erro, Exception):
                self.erro(estado.value, erro)
            raise
        finally:
            self.mudar(anterior)


eventos = GerenciadorEventos()
