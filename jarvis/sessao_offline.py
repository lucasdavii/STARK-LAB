"""Integração da contingência e fila limitada de entrada de emergência."""
from queue import Queue, Full, Empty
try:
    from .contingencia import GerenciadorContingencia
    from .reconhecimento_local import MotorReconhecimento
except ImportError:
    from contingencia import GerenciadorContingencia
    from reconhecimento_local import MotorReconhecimento


class SessaoOffline:
    def __init__(self, bus, *, offline=False, stt="auto", modelo="small", threads=4):
        self.saude = GerenciadorContingencia(bus, offline=offline)
        self.stt = MotorReconhecimento(self.saude, preferencia=stt, modelo=modelo,
                                      threads=threads, bus=bus)
        self.fila = Queue(maxsize=8)

    def solicitar(self, pedido):
        acao = pedido.get("acao")
        if acao == "offline" and type(pedido.get("ativo")) is bool:
            item = (acao, pedido['ativo'])
        elif acao == "texto" and isinstance(pedido.get("texto"), str) and 0 < len(pedido['texto'].strip()) <= 1000:
            item = (acao, pedido['texto'].strip())
        else:
            return {"sucesso": False, "erro": "Entrada inválida"}
        try:
            self.fila.put_nowait(item)
        except Full:
            return {"sucesso": False, "erro": "Fila cheia; aguarde a resposta atual"}
        return {"sucesso": True, "pendente": True, "mensagem": "Entrada recebida; aguardando o turno atual"}

    def proximo(self):
        while True:
            try:
                acao, valor = self.fila.get_nowait()
            except Empty:
                return None
            if acao == "offline":
                self.saude.definir_offline(valor)
            else:
                return valor

    def painel(self):
        return dict(self.saude.status(), reconhecimento=self.stt.diagnostico(),
                    fila_entrada=self.fila.qsize())

    def fechar(self):
        try:
            self.stt.fechar()
        finally:
            self.saude.fechar()
