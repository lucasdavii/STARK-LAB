"""ESP32 virtual em PTY Linux, com injeção de falhas por comando local."""
import argparse
from collections import deque
import os
import pty
import select
import time
import tty

from .gemeo import REGISTRO, VirtualHardware
from .componentes import ativo as componente_ativo
from .serial_lab import Linhas, VERSION, codificar, decodificar, mensagem


class Emulador:
    def __init__(self):
        self.master, self.slave = pty.openpty()
        tty.setraw(self.slave)
        os.set_blocking(self.master, False)
        self.porta = os.ttyname(self.slave)
        self.virtual = VirtualHardware()
        self.falha = "normal"
        self.latencia_s = 0.0
        self._respostas = deque(maxlen=64)
        self.execucoes = 0

    def rodar(self, parar):
        linhas = Linhas()
        while not parar.is_set():
            if not select.select([self.master], [], [], .04)[0]:
                continue
            for linha in linhas.alimentar(os.read(self.master, 1024)):
                try:
                    pedido = decodificar(linha)
                except ValueError:
                    continue
                falha = self.falha
                if falha in ("timeout", "desconectado"):
                    continue
                if parar.wait(self.latencia_s):
                    return
                id = pedido["id"]
                tipo = pedido["type"]
                if tipo == "handshake":
                    selecionada = 2 if falha == "versao" else VERSION
                    resp = mensagem(tipo, id, payload={"selected": selecionada, "emulated": True,
                                    "devices": {d: list(i.capacidades) for d, i in REGISTRO.items() if componente_ativo(d)}})
                elif tipo == "heartbeat":
                    resp = mensagem(tipo, id)
                elif tipo == "request":
                    resp = next((r for i, r in self._respostas if i == id), None)
                    if resp is None:
                        dev, acao = pedido["device"], pedido["action"]
                        resultado = (self.virtual.operar(dev, acao, pedido.get("payload", {}))
                                     if componente_ativo(dev) else {"sucesso": False})
                        if acao != "read":
                            self.execucoes += 1
                        if "leituras" in resultado:
                            dados = {k: v["valor"] for k, v in resultado["leituras"].items() if v["valido"]}
                        else:
                            dados = {k: v for k, v in resultado.items() if k in REGISTRO[dev].campos}
                        resp = mensagem("response", id, success=resultado["sucesso"], payload=dados)
                        self._respostas.append((id, resp))
                        if falha == "perder_confirmacao" and acao != "read":
                            continue
                else:
                    continue
                if falha == "invalido":
                    os.write(self.master, b"{corrompido\n")
                saida = codificar(resp)
                if falha == "parcial":
                    os.write(self.master, saida[:len(saida)//2])
                    if parar.wait(.01):
                        return
                    saida = saida[len(saida)//2:]
                os.write(self.master, saida)
                if falha == "duplicado":
                    os.write(self.master, saida)
                if tipo == "heartbeat" and componente_ativo('dht22'):
                    temp = self.virtual.ler("dht22")["temperatura"]
                    if temp["valido"]:
                        os.write(self.master, codificar(mensagem(
                            "event", device="dht22", payload={"temperatura": temp["valor"]},
                        )))

    def fechar(self):
        os.close(self.master)
        os.close(self.slave)


def main():
    from threading import Event, Thread
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--latencia", type=float, default=0, help="atraso em ms")
    args = parser.parse_args()
    emulador = Emulador()
    emulador.latencia_s = max(0, args.latencia) / 1000
    parar = Event()
    thread = Thread(target=emulador.rodar, args=(parar,))
    thread.start()
    print(emulador.porta, flush=True)
    falhas = {"normal", "timeout", "desconectado", "versao", "invalido", "parcial",
              "duplicado", "perder_confirmacao"}
    print("Digite um cenário ou uma falha: " + ", ".join(sorted(falhas)))
    try:
        while True:
            comando = input().strip()
            if comando in falhas:
                emulador.falha = comando
            else:
                try:
                    emulador.virtual.cenario(comando)
                except ValueError:
                    print("Comando desconhecido.")
    except (EOFError, KeyboardInterrupt):
        pass
    finally:
        parar.set()
        thread.join()
        emulador.fechar()


if __name__ == "__main__":
    main()
