"""Regras locais e avisos limitados que não chamam provedores de IA."""
from collections import deque
from dataclasses import dataclass, field
from threading import Event, RLock, Thread
import math
import time
try:
    from .componentes import ativo as componente_ativo
except ImportError:
    from componentes import ativo as componente_ativo


@dataclass
class Regra:
    nome: str
    condicao: str
    acao: str
    prioridade: int
    cooldown: float
    habilitada: bool = True
    ativo: bool = False
    ultimo: float = float("-inf")
    historico: deque = field(default_factory=lambda: deque(maxlen=24))


class Automacoes:
    def __init__(self, hardware, bus, relogio=time.monotonic):
        self.hardware, self.bus, self.relogio = hardware, bus, relogio
        self.lock = RLock()
        self.avisos = deque(maxlen=8)
        self.proativo = True
        self._confirmacoes = 0
        self._ausencias = 0
        self._falhas = set()
        self.limite_presenca, self.limite_calor, self.limite_som, self.limite_escuro = 75, 33, 75, 20
        self.regras = {
            "presenca": Regra("Presença", "2 leituras próximas", "evento e cumprimento", 30, 30),
            "iluminacao": Regra("Iluminação automática", "luminosidade baixa", "PWM do laboratório", 20, 2, False),
            "temperatura": Regra("Monitoramento térmico", "acima do limite", "alerta", 80, 45),
            "som": Regra("Monitoramento sonoro", "intensidade elevada", "alerta", 25, 40),
            "diagnostico": Regra("Diagnóstico", "falha nova", "evento", 70, 15),
        }
        if not componente_ativo('dht22'):
            self.regras.pop('temperatura')
        self.parar = Event()
        self.worker = None

    def configurar(self, regra, habilitada):
        if type(habilitada) is not bool or regra not in self.regras:
            raise ValueError("Regra ou estado inválido")
        with self.lock:
            self.regras[regra].habilitada = habilitada

    def carregar(self, config):
        limites = {"presenca": (1, 400), "calor": (-40, 80), "som": (0, 100), "escuro": (0, 100)}
        with self.lock:
            for nome, valor in config.get("limites", {}).items():
                minimo, maximo = limites.get(nome, (1, 0))
                if type(valor) not in (int, float) or not math.isfinite(valor) or not minimo <= valor <= maximo:
                    raise ValueError("Limite de automação inválido")
                setattr(self, f"limite_{nome}", valor)
            for nome, dados in config.get("regras", {}).items():
                if nome == 'temperatura' and not componente_ativo('dht22'):
                    continue
                if nome not in self.regras or not isinstance(dados, dict) or dados.keys() - {
                    "habilitada", "cooldown_s", "prioridade",
                }:
                    raise ValueError("Configuração de regra inválida")
                regra = self.regras[nome]
                if "habilitada" in dados:
                    self.configurar(nome, dados["habilitada"])
                cooldown = dados.get("cooldown_s", regra.cooldown)
                prioridade = dados.get("prioridade", regra.prioridade)
                if type(cooldown) not in (int, float) or not 0 <= cooldown <= 3600 or (
                    type(prioridade) is not int or not 0 <= prioridade <= 100
                ):
                    raise ValueError("Cooldown ou prioridade inválida")
                regra.cooldown, regra.prioridade = cooldown, prioridade

    def estado(self):
        with self.lock:
            return {id: {"nome": r.nome, "condicao": r.condicao, "acao": r.acao,
                         "prioridade": r.prioridade, "cooldown_s": r.cooldown,
                         "habilitada": r.habilitada, "historico": list(r.historico)}
                    for id, r in self.regras.items()}

    def _registrar(self, id, agora, aviso=None, simulado=False):
        regra = self.regras[id]
        regra.ultimo = agora
        regra.historico.append({"horario": time.time(), "aviso": aviso})
        self.bus.emitir("automacao", regra=id, prioridade=regra.prioridade, simulado=simulado)
        if aviso and self.proativo:
            prefixo = "Na simulação, " if simulado else ""
            self.avisos.append((regra.prioridade, agora, prefixo + aviso))

    def aviso(self):
        with self.lock:
            self.avisos = deque((a for a in self.avisos if self.relogio() - a[1] < 30), maxlen=8)
            if not self.proativo or not self.avisos:
                return None
            selecionado = max(self.avisos)
            self.avisos.clear()
            return selecionado[2]

    def ciclo(self):
        dados = self.hardware.diagnostico()["dispositivos"]
        agora = self.relogio()
        with self.lock:
            def valor(dev, campo):
                r = dados.get(dev, {}).get("leituras", {}).get(campo, {})
                return r.get("valor") if r.get("valido") else None

            def pronto(id):
                r = self.regras[id]
                return r.habilitada and agora - r.ultimo >= r.cooldown

            distancia = valor("hc_sr04", "distancia")
            presenca = self.regras["presenca"]
            if distancia is not None:
                if distancia <= self.limite_presenca:
                    self._confirmacoes = min(2, self._confirmacoes + 1)
                    self._ausencias = 0
                elif distancia > self.limite_presenca + 15:
                    self._ausencias = min(2, self._ausencias + 1)
                    self._confirmacoes = 0
                else:
                    self._ausencias = self._confirmacoes = 0
                if self._ausencias >= 2:
                    if presenca.ativo:
                        self.bus.emitir("presenca", detectada=False,
                                       simulado=dados["hc_sr04"]["origem"] in ("simulada", "emulada"))
                    presenca.ativo = False
                if not presenca.ativo and self._confirmacoes >= 2 and pronto("presenca"):
                    presenca.ativo = True
                    simulado = dados["hc_sr04"]["origem"] in ("simulada", "emulada")
                    self.bus.emitir("presenca", detectada=True, simulado=simulado)
                    self._registrar("presenca", agora, "detectei um visitante. Bem-vindo ao laboratório.", simulado)
            else:
                self._confirmacoes = self._ausencias = 0

            for id, dev, campo, limite, margem, aviso in (
                ("temperatura", "dht22", "temperatura", self.limite_calor, 2, "a temperatura está acima do limite."),
                ("som", "ky", "som", self.limite_som, 10, "o nível de som subiu acima do limite."),
            ):
                if id not in self.regras:
                    continue
                leitura, regra = valor(dev, campo), self.regras[id]
                if leitura is not None and leitura <= limite - margem:
                    regra.ativo = False
                if leitura is not None and leitura >= limite and not regra.ativo and pronto(id):
                    regra.ativo = True
                    self._registrar(id, agora, aviso, dados[dev]["origem"] in ("simulada", "emulada"))

            escuro = valor("ldr", "luminosidade")
            if escuro is not None and self.regras["iluminacao"].habilitada:
                atual = valor("helmet_eyes", "brightness")
                alvo = 190 if escuro < self.limite_escuro else 0 if escuro >= self.limite_escuro + 8 else None
                if alvo is not None and atual != alvo and pronto("iluminacao"):
                    resp = self.hardware.operar("helmet_eyes", "set_brightness", {"brightness": alvo}, "automacao")
                    if resp.get("sucesso") or resp.get("pendente"):
                        self._registrar("iluminacao", agora, simulado=resp.get("simulado", False))

            falhas = {id for id, d in dados.items() if id != "hc_sr04" and (not d["disponivel"] or
                      any(not r["valido"] for r in d["leituras"].values()))}
            self._falhas &= falhas
            if falhas - self._falhas and pronto("diagnostico"):
                self.bus.emitir("diagnostico_automatico", indisponiveis=sorted(falhas))
                self._falhas = falhas
                self._registrar("diagnostico", agora)

    def iniciar(self):
        def rodar():
            while not self.parar.wait(.5):
                try:
                    self.ciclo()
                except (ValueError, OSError) as erro:
                    self.bus.emitir("falha_automacao", classe=type(erro).__name__)
        self.worker = Thread(target=rodar, name="stark-automacoes", daemon=True)
        self.worker.start()

    def fechar(self):
        self.parar.set()
        if self.worker is not None:
            self.worker.join(1)
