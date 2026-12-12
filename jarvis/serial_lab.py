"""JSON Lines v1. Um worker possui a porta, o chamador recebe Future."""
from concurrent.futures import Future
from collections import deque
import json
import logging
import math
from queue import Empty, Full, PriorityQueue
from threading import Event, Lock, Thread
import time
from uuid import uuid4

if __package__:
    from .gemeo import REGISTRO, Telemetria, validar_acao
else:
    from gemeo import REGISTRO, Telemetria, validar_acao

VERSION = 1
MAX_LINHA = 2048
BAUD = 115200
LOG = logging.getLogger(__name__)


def mensagem(tipo, id=None, **campos):
    return dict(version=VERSION, type=tipo, id=id or uuid4().hex, **campos)


def codificar(dados):
    linha = json.dumps(dados, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if len(linha) > MAX_LINHA:
        raise ValueError("Mensagem muito grande")
    return linha + b"\n"


def decodificar(linha):
    if len(linha) > MAX_LINHA:
        raise ValueError("Mensagem muito grande")
    def rejeitar_constante(_):
        raise ValueError("Número não finito")
    try:
        d = json.loads(linha, parse_constant=rejeitar_constante)
    except RecursionError as erro:
        raise ValueError("Mensagem aninhada demais") from erro
    if not isinstance(d, dict) or type(d.get("version")) is not int or d["version"] != VERSION:
        raise ValueError("Versão incompatível")
    limites = {
        "handshake": (str, "id"), "heartbeat": (str, "id"), "request": (str, "action"),
        "response": (bool, "success"), "error": (str, "code"), "event": (str, "device"),
    }
    tipo = d.get("type")
    id = d.get("id")
    if not isinstance(tipo, str) or tipo not in limites or not isinstance(id, str) or not 1 <= len(id) <= 64:
        raise ValueError("Cabeçalho inválido")
    classe, campo = limites[tipo]
    if type(d.get(campo)) is not classe or not isinstance(d.get("payload", {}), dict):
        raise ValueError("Conteúdo inválido")
    if tipo == "request":
        if not isinstance(d.get("device"), str):
            raise ValueError("Dispositivo inválido")
        validar_acao(d["device"], d["action"], d.get("payload", {}))
    return d


class Linhas:
    def __init__(self):
        self.buffer = bytearray()
        self.descartando = False

    def alimentar(self, dados):
        for c in dados:
            if c == 10:
                if not self.descartando and self.buffer:
                    yield bytes(self.buffer)
                self.buffer.clear()
                self.descartando = False
            elif not self.descartando:
                self.buffer.append(c)
                if len(self.buffer) > MAX_LINHA:
                    self.buffer.clear()
                    self.descartando = True


class ESP32Hardware:
    origem = "física"

    def __init__(self, abrir, bus, timeout=.65, heartbeat=2.0):
        if any(type(v) not in (int, float) or not math.isfinite(v) or not .05 <= v <= 30
               for v in (timeout, heartbeat)):
            raise ValueError("Intervalos seriais devem ficar entre 0,05 e 30 segundos")
        self._abrir, self.bus = abrir, bus
        self.timeout, self.heartbeat = timeout, heartbeat
        self.telemetria = Telemetria(self.origem)
        self._fila, self._parar, self._lock = PriorityQueue(32), Event(), Lock()
        self._visual = {}
        self._capacidades = {}
        self._online = False
        self._ultima = self._latencia = None
        self._heartbeat_em = None
        self._falha = None
        self._seq = 0
        self._geracao_manual = {}
        self._respostas = deque(maxlen=128)
        self._worker = Thread(target=self._loop, name="stark-serial", daemon=True)
        self._worker.start()

    def status(self):
        with self._lock:
            return dict(conectado=self._online, versao=VERSION if self._online else None,
                        ultima_comunicacao=self._ultima, latencia_ms=self._latencia,
                        heartbeat_em=self._heartbeat_em, falha=self._falha,
                        emulado=self.origem == "emulada")

    def capacidades(self, dev):
        with self._lock:
            return self._capacidades.get(dev, ())

    def disponivel(self, dev):
        return bool(self.capacidades(dev))

    def ler(self, dev):
        disponivel = self.disponivel(dev)
        return {campo: self.telemetria.leitura(dev, campo, disponivel, ttl=10)
                for campo in REGISTRO[dev].campos}

    def solicitar(self, dev, acao, dados, *, origem="manual"):
        validar_acao(dev, acao, dados)
        futuro = Future()
        requisicao = mensagem("request", device=dev, action=acao, payload=dados)
        with self._lock:
            self._seq += 1
            if self._parar.is_set() or acao not in self._capacidades.get(dev, ()):
                raise OSError("Dispositivo físico indisponível")
            prioridade = 2 if acao == "read" else 1 if origem == "automacao" else 0
            geracao = self._geracao_manual.get(dev, 0)
            try:
                self._fila.put_nowait((prioridade, self._seq, requisicao, futuro, geracao))
            except Full as erro:
                raise OSError("Fila serial cheia") from erro
        return requisicao["id"], futuro

    def limpar_visual(self, dev):
        with self._lock:
            self._visual.pop(dev, None)
            self._geracao_manual[dev] = self._geracao_manual.get(dev, 0) + 1

    def geracao_visual(self, dev):
        with self._lock:
            return self._geracao_manual.get(dev, 0)

    def visual_condicional(self, dev, dados, geracao):
        with self._lock:
            if (geracao != self._geracao_manual.get(dev, 0) or
                    'set_brightness' not in self._capacidades.get(dev, ())):
                return False
            self._visual[dev] = dict(dados)
            return True

    def visual(self, dev, dados):
        with self._lock:
            if "set_brightness" not in self._capacidades.get(dev, ()):
                return {"sucesso": False, "simulado": False, "erro": "PWM físico indisponível"}
            self._visual[dev] = dict(dados)
        return {"pendente": True, "simulado": self.origem == "emulada"}

    def operar(self, dev, acao, dados, *, origem="manual"):
        if acao == "read":
            leituras = self.ler(dev)
            ok = all(item["valido"] for item in leituras.values())
            return {"sucesso": ok, "simulado": self.origem == "emulada", "leituras": leituras,
                    **({} if ok else {"erro": "Sem dados físicos atuais"})}
        try:
            id, futuro = self.solicitar(dev, acao, dados, origem=origem)
        except OSError as erro:
            return {"sucesso": False, "simulado": False, "erro": str(erro)}

        def resultado(concluido):
            try:
                resp = concluido.result()
                print(f'[ESP32] {dev} {acao}: ' + ('confirmado' if resp.get('success') is True else f"não confirmado ({resp.get('code', 'falha')})"), flush=True)
                self.bus.emitir("comando_fisico", id=id, dispositivo=dev, acao=acao,
                                simulado=self.origem == "emulada",
                                sucesso=resp.get("success") is True)
            except (OSError, TimeoutError):
                print(f'[ESP32] {dev} {acao}: sem confirmação', flush=True)
                self.bus.emitir("comando_fisico", id=id, dispositivo=dev, acao=acao,
                                sucesso=False, resultado="sem_confirmacao")
        futuro.add_done_callback(resultado)
        return {"pendente": True, "id": id, "simulado": self.origem == "emulada",
                "mensagem": "Comando enviado para a fila. Aguarde confirmação."}

    def _atualizar(self, dev, dados):
        if dev not in REGISTRO or not dados or dados.keys() - set(REGISTRO[dev].campos):
            return
        try:
            self.telemetria.guardar(dev, dados)
        except ValueError:
            self.telemetria.invalidar(dev, dados)
            LOG.warning("Telemetria serial inválida")
            return
        self.bus.emitir("telemetria_fisica", dispositivo=dev)

    def _troca(self, porta, linhas, pedido):
        inicio = time.monotonic()
        porta.write(codificar(pedido))
        while not self._parar.is_set() and time.monotonic() - inicio < self.timeout:
            correspondente = None
            for linha in linhas.alimentar(porta.read(max(1, min(1024, porta.in_waiting)))):
                try:
                    resp = decodificar(linha)
                except ValueError:
                    LOG.debug("Linha serial inválida descartada")
                    continue
                with self._lock:
                    self._ultima = time.time()
                if resp["type"] == "event":
                    self._atualizar(resp["device"], resp.get("payload", {}))
                elif resp["id"] == pedido["id"] and resp["id"] not in self._respostas:
                    esperado = "response" if pedido["type"] == "request" else pedido["type"]
                    if resp["type"] not in (esperado, "error"):
                        continue
                    self._respostas.append(resp["id"])
                    with self._lock:
                        self._latencia = (time.monotonic() - inicio) * 1000
                    correspondente = resp
            if correspondente is not None:
                return correspondente
        raise TimeoutError("ESP32 sem confirmação")

    def _sessao(self, porta):
        linhas = Linhas()
        resposta = self._troca(porta, linhas, mensagem("handshake", payload={"versions": [VERSION]}))
        payload = resposta.get("payload", {})
        caps = payload.get("devices", {})
        if resposta["type"] != "handshake" or payload.get("selected") != VERSION or not isinstance(caps, dict):
            raise OSError("Handshake incompatível")
        caps = {
            d: tuple(a for a in REGISTRO[d].capacidades if a in acoes)
            for d, acoes in caps.items() if d in REGISTRO and isinstance(acoes, list)
        }
        with self._lock:
            self._capacidades = caps
            self.origem = "emulada" if payload.get("emulated") is True else "física"
            self.telemetria = Telemetria(self.origem)
            self._online = True
            self._falha = None
            self._heartbeat_em = None
        self.bus.emitir("hardware_connected", versao=VERSION)
        print(f'[ESP32] conexão serial estabelecida ({self.origem}).', flush=True)
        self._atualizar("esp32", {"conectado": True})
        proximo_heartbeat = proximo_visual = proxima_consulta = 0.0
        sensores = deque(d for d, a in caps.items() if "read" in a)
        while not self._parar.is_set():
            agora = time.monotonic()
            futuro = None
            try:
                prioridade, _, pedido, futuro, geracao = self._fila.get_nowait()
                if not futuro.set_running_or_notify_cancel():
                    continue
                if prioridade == 1:
                    with self._lock:
                        invalido = geracao != self._geracao_manual.get(pedido["device"], 0)
                    if invalido:
                        futuro.set_exception(OSError("Substituído pelo controle manual"))
                        continue
            except Empty:
                with self._lock:
                    visual = self._visual.popitem() if self._visual and agora >= proximo_visual else None
                if agora >= proximo_heartbeat:
                    if visual:
                        with self._lock:
                            self._visual.setdefault(*visual)
                    pedido = mensagem("heartbeat")
                    proximo_heartbeat = agora + self.heartbeat
                elif visual:
                    dev, dados = visual
                    proximo_visual = agora + .05
                    atual = self.telemetria.leitura(dev, "brightness", True, ttl=10)["valor"]
                    if atual == dados["brightness"]:
                        continue
                    pedido = mensagem("request", device=dev, action="set_brightness", payload=dados)
                elif sensores and agora >= proxima_consulta:
                    dev = sensores[0]
                    sensores.rotate(-1)
                    pedido = mensagem("request", device=dev, action="read", payload={})
                    proxima_consulta = agora + .12
                else:
                    self._parar.wait(.02)
                    continue
            try:
                if futuro and pedido.get('action') != 'read':
                    print(f"[Serial] enviando {pedido['device']} {pedido['action']} {pedido['payload']} id={pedido['id']}", flush=True)
                resposta = self._troca(porta, linhas, pedido)
                if resposta["type"] == "heartbeat":
                    with self._lock:
                        self._heartbeat_em = time.time()
                if resposta.get("success") is True:
                    valores = resposta.get("payload", {})
                    if pedido.get("action") != "read" and any(
                        type(valores.get(k)) is not type(v) or valores[k] != v
                        for k, v in pedido["payload"].items()
                    ):
                        resposta = {"success": False, "code": "invalid_confirmation"}
                    else:
                        self._atualizar(pedido["device"], valores)
                elif pedido.get("action") == "read":
                    dev = pedido["device"]
                    self.telemetria.invalidar(dev, REGISTRO[dev].campos)
                if futuro:
                    futuro.set_result(resposta)
            except (OSError, TimeoutError) as erro:
                if futuro:
                    futuro.set_exception(erro)
                raise

    def _loop(self):
        espera = .1
        while not self._parar.is_set():
            try:
                with self._abrir() as porta:
                    self._sessao(porta)
            except (OSError, TimeoutError) as erro:
                with self._lock:
                    self._falha = type(erro).__name__
                LOG.debug("Sessão serial encerrada: %s", type(erro).__name__)
            finally:
                with self._lock:
                    caiu, self._online = self._online, False
                    self._capacidades.clear()
                    self._visual.clear()
                    pendentes = []
                    while not self._fila.empty():
                        pendentes.append(self._fila.get_nowait()[3])
                for futuro in pendentes:
                    if futuro.set_running_or_notify_cancel():
                        futuro.set_exception(OSError("Conexão encerrada antes do envio"))
                if caiu:
                    print('[ESP32] conexão serial encerrada.', flush=True)
                    self.bus.emitir("hardware_disconnected")
                    espera = .1
            self._parar.wait(espera)
            espera = min(4., espera * 2)

    def fechar(self):
        self._parar.set()
        self._worker.join(self.timeout + 1)


def abrir_serial(porta):
    import serial

    return serial.Serial(porta, BAUD, timeout=.025, write_timeout=.25)
