"""Saúde independente dos serviços e transição automática entre modalidades."""
from dataclasses import dataclass
from enum import Enum
import socket
from threading import Event, RLock, Thread
import time


class Modalidade(str, Enum):
    ONLINE = "ONLINE"
    DEGRADED = "DEGRADED"
    OFFLINE = "OFFLINE"


@dataclass
class Saude:
    disponivel: bool | None = None
    falhas: int = 0
    proxima_tentativa: float = 0.0
    ultima_classe: str | None = None
    atualizado_em: float = 0.0


class GerenciadorContingencia:
    """Circuit breakers locais. Nunca repete uma mutação do laboratório."""
    def __init__(self, bus, *, offline=False, relogio=time.monotonic,
                 probe=None, intervalo_s=15, cooldown_s=8):
        self.bus, self.relogio = bus, relogio
        self.manual_offline = bool(offline)
        self.intervalo_s, self.cooldown_s = intervalo_s, cooldown_s
        self._probe = probe or self._probe_padrao
        self._lock = RLock()
        self._servicos = {"internet": Saude(False if offline else None)}
        self._dependencias = {}
        self._remotos = set()
        self._parar = Event()
        self._sondar = Event()
        self._worker = None
        self._ultima_modalidade = None

    @staticmethod
    def _probe_padrao():
        # Testa transporte IP sem DNS e sem transmitir áudio, texto ou credenciais.
        with socket.create_connection(("1.1.1.1", 443), timeout=.8):
            return True

    def dependencia(self, nome, disponivel, detalhe=""):
        with self._lock:
            self._dependencias[nome] = {"disponivel": bool(disponivel), "detalhe": str(detalhe)[:160]}

    def _saude(self, nome):
        return self._servicos.setdefault(nome, Saude())

    def registrar_remoto(self, nome):
        with self._lock:
            self._remotos.add(nome)
            self._saude(nome)

    def sucesso(self, nome, *, remoto=False):
        agora = self.relogio()
        with self._lock:
            s = self._saude(nome)
            mudou = s.disponivel is not True
            s.disponivel, s.falhas, s.proxima_tentativa = True, 0, 0
            s.ultima_classe, s.atualizado_em = None, agora
            if remoto:
                self._remotos.add(nome)
                internet = self._saude("internet")
                internet.disponivel, internet.falhas = True, 0
                internet.ultima_classe, internet.atualizado_em = None, agora
            if mudou:
                self.bus.emitir("servico_recuperado", servico=nome)
            self._publicar_modalidade()

    def falha(self, nome, erro, *, sem_internet=False):
        agora = self.relogio()
        classe = erro if isinstance(erro, str) else type(erro).__name__
        with self._lock:
            s = self._saude(nome)
            s.disponivel, s.falhas = False, s.falhas + 1
            s.ultima_classe, s.atualizado_em = classe[:80], agora
            s.proxima_tentativa = agora + min(60, self.cooldown_s * 2 ** min(3, s.falhas - 1))
            if sem_internet:
                internet = self._saude("internet")
                internet.disponivel, internet.falhas = False, internet.falhas + 1
                internet.ultima_classe, internet.atualizado_em = classe[:80], agora
                internet.proxima_tentativa = agora + self.cooldown_s
            self.bus.emitir("servico_indisponivel", servico=nome, classe=classe[:80])
            if nome in self._remotos:
                self._sondar.set()
            self._publicar_modalidade()

    def pode_tentar(self, nome, *, remoto=False):
        with self._lock:
            if remoto and self.manual_offline:
                return False
            internet = self._saude("internet")
            if remoto and internet.disponivel is False and self.relogio() < internet.proxima_tentativa:
                return False
            s = self._saude(nome)
            return s.disponivel is not False or self.relogio() >= s.proxima_tentativa

    def definir_offline(self, ativo):
        if type(ativo) is not bool:
            raise ValueError("Modo offline inválido")
        with self._lock:
            if self.manual_offline == ativo:
                return
            self.manual_offline = ativo
            if ativo:
                self._saude("internet").disponivel = False
            else:
                self._saude("internet").disponivel = None
                self._saude("internet").proxima_tentativa = 0
            self.bus.emitir("modo_operacao", modalidade=self.modalidade().value, manual=ativo)
            self._sondar.set()
            self._publicar_modalidade()

    def modalidade(self):
        with self._lock:
            if self.manual_offline:
                return Modalidade.OFFLINE
            internet = self._saude("internet").disponivel
            if internet is False:
                return Modalidade.OFFLINE
            grupos = [[self._saude(n) for n in self._remotos if n.startswith(prefixo)]
                      for prefixo in ("ia:", "stt:")]
            ia_disponivel = any(s.disponivel is True for s in grupos[0])
            stt_disponivel = not grupos[1] or any(s.disponivel is True for s in grupos[1])
            if internet is True and ia_disponivel and stt_disponivel:
                return Modalidade.ONLINE
            return Modalidade.DEGRADED

    def _publicar_modalidade(self):
        atual = self.modalidade()
        if atual != self._ultima_modalidade:
            anterior = self._ultima_modalidade
            self._ultima_modalidade = atual
            self.bus.emitir("modalidade", modalidade=atual.value,
                            anterior=anterior.value if anterior else None)

    def verificar_internet(self):
        if self.manual_offline:
            return False
        try:
            ok = bool(self._probe())
        except (OSError, TimeoutError):
            ok = False
        with self._lock:
            s = self._saude("internet")
            mudou = s.disponivel is not ok
            s.disponivel, s.atualizado_em = ok, self.relogio()
            s.proxima_tentativa = 0 if ok else self.relogio() + self.cooldown_s
            s.ultima_classe = None if ok else "ConnectionError"
            if mudou:
                self.bus.emitir("internet", disponivel=ok)
            self._publicar_modalidade()
        return ok

    def iniciar(self):
        if self._worker is not None:
            return
        def rodar():
            while not self._parar.is_set():
                self.verificar_internet()
                self._sondar.wait(self.intervalo_s)
                self._sondar.clear()
        self._worker = Thread(target=rodar, daemon=True, name="stark-contingencia")
        self._worker.start()

    def status(self):
        with self._lock:
            return {
                "modalidade": self.modalidade().value,
                "offline_manual": self.manual_offline,
                "servicos": {nome: {
                    "disponivel": s.disponivel, "falhas": s.falhas,
                    "ultima_classe": s.ultima_classe,
                    "retentativa_em_s": round(max(0, s.proxima_tentativa - self.relogio()), 1),
                } for nome, s in self._servicos.items()},
                "dependencias": dict(self._dependencias),
            }

    def fechar(self):
        self._parar.set()
        self._sondar.set()
        if self._worker is not None:
            self._worker.join(1)

