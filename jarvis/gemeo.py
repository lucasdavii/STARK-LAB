"""Registro dos dispositivos, dados com origem e backends do laboratório."""
from collections import deque
from dataclasses import dataclass
from enum import Enum
from threading import RLock
import math
try:
    from .componentes import ativo as componente_ativo
except ImportError:
    from componentes import ativo as componente_ativo
import time

if __package__:
    from .eventos import eventos
else:
    from eventos import eventos


class Modo(str, Enum):
    VIRTUAL = "VIRTUAL"
    PHYSICAL = "PHYSICAL"
    HYBRID = "HYBRID"


@dataclass(frozen=True)
class Dispositivo:
    nome: str
    tipo: str
    campos: tuple[str, ...]
    capacidades: tuple[str, ...] = ("read",)
    pinos: tuple[int, ...] = ()


REGISTRO = {
    # Identificadores seriais históricos preservados para compatibilidade.
    "helmet_eyes": Dispositivo("Iluminação geral vermelha", "pwm", ("brightness",), ("read", "set_brightness"), (2,)),
    "lab_lights": Dispositivo("Indicadores brancos do pedestal", "pwm", ("brightness",), ("read", "set_brightness"), (13,)),
    "arc": Dispositivo("Reator ARC", "pwm", ("brightness",), ("read", "set_brightness"), (23,)),
    "dht22": Dispositivo("DHT22", "sensor", ("temperatura", "umidade"), pinos=(15,)),
    "hc_sr04": Dispositivo("HC-SR04", "sensor", ("distancia", "presenca"), pinos=(18, 19)),
    "ldr": Dispositivo("LDR", "sensor", ("luminosidade",), pinos=(34,)),
    "ky": Dispositivo("Sensor KY", "sensor", ("som",), pinos=(35,)),
    "lcd": Dispositivo("LCD 16×2", "display", ("texto",), ("read", "set_text"), (21,22,25,26,27,32)),
    "buzzer": Dispositivo("Buzzer", "som", ("alerta_ms",), ("read", "beep"), (33,)),
    "esp32": Dispositivo("ESP32", "controlador", ("conectado",)),
}
FAIXAS = {
    "temperatura": (-40, 80, "°C"), "umidade": (0, 100, "%"), "distancia": (0, 400, "cm"),
    "luminosidade": (0, 100, "%"), "som": (0, 100, "%"), "brightness": (0, 255, "PWM"),
    "alerta_ms": (0, 1000, "ms"),
}
PADRAO = dict(temperatura=26.5, umidade=65, distancia=300, luminosidade=55, som=25)
CENARIOS = {
    "normal": {}, "vazio": {"distancia": 400}, "visitante": {"distancia": 45},
    "escuro": {"luminosidade": 8}, "calor": {"temperatura": 38},
    "ruido": {"som": 85}, "sensor_desconectado": {}, "falha_comunicacao": {}, "reconexao": {},
}


def validar_campo(campo, valor):
    if campo in FAIXAS:
        minimo, maximo, _ = FAIXAS[campo]
        if type(valor) not in (int, float) or not math.isfinite(valor) or not minimo <= valor <= maximo:
            raise ValueError(f"{campo} fora do intervalo")
        if campo in ("brightness", "alerta_ms") and type(valor) is not int:
            raise ValueError(f"{campo} deve ser inteiro")
    elif campo in ("presenca", "conectado"):
        if type(valor) is not bool:
            raise ValueError(f"{campo} deve ser booleano")
    elif campo == "texto":
        if not isinstance(valor, str) or len(valor.split("\n")) > 2 or any(
            len(linha) > 16 or any(ord(c) < 32 for c in linha) for linha in valor.split("\n")
        ):
            raise ValueError("LCD aceita duas linhas de até 16 caracteres")
    else:
        raise ValueError("Campo desconhecido")
    return valor


def validar_acao(dispositivo, acao, dados):
    if dispositivo not in REGISTRO or acao not in REGISTRO[dispositivo].capacidades:
        raise ValueError("Ação indisponível")
    campo = {"set_brightness": "brightness", "set_text": "texto", "beep": "alerta_ms"}.get(acao)
    if not isinstance(dados, dict) or set(dados) != ({campo} if campo else set()):
        raise ValueError("Argumentos inválidos")
    if campo:
        validar_campo(campo, dados[campo])


class Telemetria:
    def __init__(self, origem, relogio=time.monotonic):
        self.origem, self.relogio = origem, relogio
        self._historico = {}
        self._invalidos = set()
        self._lock = RLock()

    def guardar(self, dispositivo, valores):
        with self._lock:
            for campo, valor in valores.items():
                validar_campo(campo, valor)
            for campo, valor in valores.items():
                chave = (dispositivo, campo)
                self._invalidos.discard(chave)
                self._historico.setdefault(chave, deque(maxlen=64)).append({
                    "valor": valor, "unidade": FAIXAS.get(campo, (None, None, None))[2],
                    "origem": self.origem, "horario": time.time(), "monotonic": self.relogio(),
                })

    def leitura(self, dispositivo, campo, disponivel, ttl=None):
        with self._lock:
            chave = (dispositivo, campo)
            historico = self._historico.get(chave)
            ultima = dict(historico[-1]) if historico else {}
            invalido = chave in self._invalidos
        idade = self.relogio() - ultima.pop("monotonic") if ultima else None
        valido = disponivel and not invalido and idade is not None and (ttl is None or idade <= ttl)
        return dict(ultima, valor=ultima.get("valor") if valido else None, idade_s=idade,
                    disponivel=disponivel, valido=valido, origem=self.origem)

    def historico(self, dispositivo, campo):
        with self._lock:
            return [dict(item) for item in self._historico.get((dispositivo, campo), ())]

    def invalidar(self, dispositivo, campos):
        with self._lock:
            self._invalidos.update((dispositivo, campo) for campo in campos)


class VirtualHardware:
    origem = "simulada"

    def __init__(self, legado=None, bus=eventos, relogio=time.monotonic):
        self.bus, self.relogio = bus, relogio
        self.lock = RLock()
        self.telemetria = Telemetria(self.origem, relogio)
        self.legado = legado if legado is not None else dict(luzes=False, temperatura=26.5, umidade=65)
        self.disponiveis = dict.fromkeys(REGISTRO, True)
        self.conectado = True
        self._buzzer_ate = 0.0
        self.cenario_atual = "normal"
        self.cenario("normal")
        for dev in ("helmet_eyes", "lab_lights", "arc"):
            self.telemetria.guardar(dev, {"brightness": 0})
        self.telemetria.guardar("lcd", {"texto": ""})
        self.telemetria.guardar("buzzer", {"alerta_ms": 0})

    def disponivel(self, dev):
        return self.disponiveis.get(dev, False) and (self.conectado or dev == "esp32")

    def ajustar(self, campo, valor):
        if campo not in PADRAO:
            raise ValueError("Sensor não configurável")
        validar_campo(campo, valor)
        dev = next(d for d, info in REGISTRO.items() if campo in info.campos)
        dados = {campo: valor}
        with self.lock:
            if campo in self.legado:
                self.legado[campo] = valor
            if campo == "distancia":
                dados["presenca"] = valor <= 75
            self.telemetria.guardar(dev, dados)
        self.bus.emitir("telemetria_virtual", dispositivo=dev, campos=list(dados))

    def cenario(self, nome):
        if nome not in CENARIOS:
            raise ValueError("Cenário desconhecido")
        with self.lock:
            for campo, valor in (PADRAO | CENARIOS[nome]).items():
                self.ajustar(campo, valor)
            self.disponiveis.update(dict.fromkeys(REGISTRO, True))
            if nome == "sensor_desconectado":
                self.disponiveis["dht22" if componente_ativo('dht22') else "hc_sr04"] = False
            self.conexao(nome != "falha_comunicacao")
            self.cenario_atual = nome
            self.bus.emitir("cenario", nome=nome, origem=self.origem)

    def conexao(self, conectado):
        self.conectado = bool(conectado)
        self.telemetria.guardar("esp32", {"conectado": self.conectado})
        self.bus.emitir("conexao_virtual", conectado=self.conectado)

    def ler(self, dev):
        with self.lock:
            disponivel = self.disponivel(dev)
            if dev == "buzzer" and self._buzzer_ate and self.relogio() >= self._buzzer_ate:
                self.telemetria.guardar("buzzer", {"alerta_ms": 0})
                self._buzzer_ate = 0.0
            leituras = {c: self.telemetria.leitura(dev, c, disponivel) for c in REGISTRO[dev].campos}
            for campo, chave in (("temperatura", "temperatura"), ("umidade", "umidade"), ("brightness", "luzes")):
                if campo in leituras and (campo != "brightness" or dev == "helmet_eyes") and disponivel:
                    valor = self.legado.get(chave)
                    if campo == "brightness":
                        if bool(valor) == bool(leituras[campo]["valor"]):
                            continue
                        valor = 255 if valor else 0
                    if valor is not None and valor != leituras[campo]["valor"]:
                        self.telemetria.guardar(dev, {campo: valor})
                        leituras[campo] = self.telemetria.leitura(dev, campo, True)
            return leituras

    def operar(self, dev, acao, dados, *, origem="manual"):
        validar_acao(dev, acao, dados)
        with self.lock:
            if not self.disponivel(dev):
                return {"sucesso": False, "erro": "Dispositivo simulado indisponível", "simulado": True}
            if acao == "read":
                return {"sucesso": True, "leituras": self.ler(dev), "simulado": True}
            self.telemetria.guardar(dev, dados)
            if dev == "helmet_eyes":
                self.legado["luzes"] = bool(dados["brightness"])
            if dev == "buzzer":
                self._buzzer_ate = self.relogio() + dados["alerta_ms"] / 1000
            return {"sucesso": True, "simulado": True, **dados}

    def visual(self, dev, dados):
        with self.lock:
            if self.disponivel(dev) and self.telemetria.leitura(dev, "brightness", True)["valor"] == dados["brightness"]:
                return {"sucesso": True, "simulado": True}
            return self.operar(dev, "set_brightness", dados)


class GerenciadorHardware:
    def __init__(self, virtual, fisico=None, modo=Modo.VIRTUAL, virtuais=(), relogio=time.monotonic):
        self.virtual, self.fisico, self.modo = virtual, fisico, Modo(modo)
        self.virtuais, self.relogio = frozenset(virtuais), relogio
        if self.virtuais - REGISTRO.keys():
            raise ValueError("Identificador virtual desconhecido")
        self.lock = RLock()
        self._manual_ate = {}

    def backend(self, dev):
        if self.modo == Modo.VIRTUAL or (self.modo == Modo.HYBRID and dev in self.virtuais):
            return self.virtual
        return self.fisico

    def operar(self, dev, acao, dados, origem="manual"):
        resp = self._operar(dev, acao, dados, origem)
        if acao != "read" and origem != "visual":
            self.virtual.bus.emitir("operacao_hardware", dispositivo=dev, acao=acao, origem=origem,
                id=resp.get("id"),
                sucesso=resp.get("sucesso", False), pendente=resp.get("pendente", False),
                simulado=resp.get("simulado", False),
                **{k: v for k, v in dados.items() if k in ("brightness", "alerta_ms")})
        return resp

    def _operar(self, dev, acao, dados, origem="manual"):
        validar_acao(dev, acao, dados)
        if not componente_ativo(dev):
            return {"sucesso": False, "simulado": False, "erro": "Componente desativado na configuração"}
        with self.lock:
            agora = self.relogio()
            backend = self.backend(dev)
            if backend is None:
                return {"sucesso": False, "simulado": False, "erro": "Dispositivo físico indisponível"}
            if acao != "read":
                if origem != "manual" and agora < self._manual_ate.get(dev, 0):
                    return {"sucesso": False, "erro": "Controle manual ativo"}
                if origem == "manual":
                    self._manual_ate[dev] = agora + 60
                    if hasattr(backend, "limpar_visual"):
                        backend.limpar_visual(dev)
            if origem == "visual" and hasattr(backend, "visual"):
                return backend.visual(dev, dados)
            return backend.operar(dev, acao, dados, origem=origem)

    def diagnostico(self):
        dispositivos = {}
        for dev, info in REGISTRO.items():
            if not componente_ativo(dev):
                continue
            backend = self.backend(dev)
            leituras = backend.ler(dev) if backend else {}
            capacidades = backend.capacidades(dev) if hasattr(backend, "capacidades") else info.capacidades
            dispositivos[dev] = {
                "nome": info.nome, "tipo": info.tipo, "pinos": info.pinos,
                "capacidades": capacidades,
                "origem": backend.origem if backend else "física",
                "disponivel": backend.disponivel(dev) if backend else False,
                "leituras": leituras,
            }
        return {"modo": self.modo.value, "dispositivos": dispositivos,
                "conexao": self.fisico.status() if self.fisico else {"conectado": False}}
