"""Janela opcional com canal local, isolada do áudio e do reconhecimento."""
import json
import os
from queue import Empty, Full, Queue
import subprocess
import sys
import threading
import time
from collections import deque

if __package__:
    from .iluminacao import executar
else:
    from iluminacao import executar


class Simulador:
    def __init__(self, eventos, laboratorio):
        self.eventos, self.lab = eventos, laboratorio
        self.parar = threading.Event()
        self.transcricao = ""
        self.status_controle = ""
        self._painel = {}
        self._proximo = 0.
        self._proximo_quadro = 0.
        self._recentes = deque(maxlen=6)
        self._legenda = None
        self._preparando_voz = False
        self._aviso_painel = None
        self._quadros = Queue(maxsize=1)
        self._envio_painel = 0.
        self.processo = subprocess.Popen(
            [sys.executable, os.path.join(os.path.dirname(__file__), "simulador_capacete.py")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        try:
            self.processo.wait(timeout=.15)
        except subprocess.TimeoutExpired:
            pass
        else:
            self.processo.stdin.close()
            self.processo.stdout.close()
            raise OSError("Não foi possível abrir a janela gráfica")
        self.thread = threading.Thread(target=executar, args=(
            eventos, laboratorio.OlhosReativos(), self.parar, self.publicar), daemon=True)
        self.controles = threading.Thread(target=self.ler_controles, daemon=True)
        self.saida = threading.Thread(target=self.enviar_quadros, daemon=True)
        self.thread.start()
        self.controles.start()
        self.saida.start()

    def enviar_quadros(self):
        while not self.parar.is_set():
            try:
                quadro = self._quadros.get(timeout=.1)
            except Empty:
                continue
            painel = quadro.pop("painel")
            if painel and time.monotonic() >= self._envio_painel:
                if self.lab.contexto is not None:
                    painel = dict(painel, memoria=self.lab.contexto.painel())
                quadro["painel"] = painel
                self._envio_painel = time.monotonic() + .35
            try:
                self.processo.stdin.write((json.dumps(quadro, ensure_ascii=False) + "\n").encode())
                self.processo.stdin.flush()
            except OSError:
                return

    def ler_controles(self):
        for linha in self.processo.stdout:
            try:
                pedido = json.loads(linha)
                resp = self.lab.controle_hud(pedido)
                if resp.get("pendente"):
                    self.status_controle = resp.get("mensagem", "Aguardando confirmação do ESP32")
                elif resp.get("sucesso"):
                    self.status_controle = "Controle aplicado"
                else:
                    self.status_controle = resp.get("erro", "Controle indisponível")
            except (ValueError, TypeError, KeyError):
                self.status_controle = "Entrada inválida"

    def publicar(self, reativo, pwm, recentes, hardware):
        if self.processo.poll() is not None:
            return
        evento_relevante = False
        for e in recentes:
            if e.tipo == 'apresentacao_painel':
                self._aviso_painel = (str(e.como_dict()['dados'].get('texto', ''))[:200], time.monotonic() + 10)
                evento_relevante = True
            if e.tipo == 'tts_requisicao_inicio':
                self._preparando_voz = True
                evento_relevante = True
            elif e.tipo in ('reproducao_inicio', 'erro', 'reproducao_fim'):
                self._preparando_voz = False
            if e.tipo == 'reproducao_inicio':
                self._legenda = None
            if e.tipo == 'reproducao_aborto' or (e.tipo == 'reproducao_fim' and e.como_dict()['dados'].get('interrompido')):
                self._legenda = None
                evento_relevante = True
            if e.tipo == 'legenda_audio':
                dados = e.como_dict()['dados']
                self._legenda = {'texto': str(dados.get('texto', ''))[:2000],
                                 'inicio': dados.get('instante_s', time.monotonic()),
                                 'duracao': dados.get('duracao_s', 0)}
                evento_relevante = True
            if e.tipo in ("estado", "erro", "reproducao_inicio", "reproducao_fim", 
                          "automacao", "hardware_connected", "hardware_disconnected", "comando_fisico",
                          "apresentacao_etapa", "apresentacao_falha"):
                evento_relevante = True
                dados = e.como_dict()["dados"]
                rotulo = e.estado.value if e.tipo == "estado" else e.tipo
                if e.tipo == "comando_fisico":
                    rotulo = f"{dados['dispositivo']} · " + ("confirmado" if dados["sucesso"] else "sem confirmação")
                self._recentes.append(rotulo)
        agora = time.monotonic()
        estado = reativo.estado.value
        intervalo = (.033 if estado == "SPEAKING" else
                     .05 if estado in ("LISTENING", "PROCESSING", "EXECUTING", "ERROR") else .1)
        if not evento_relevante and agora < self._proximo_quadro:
            return
        self._proximo_quadro = agora + intervalo
        legenda = getattr(self, '_legenda', None)
        if legenda and time.monotonic() > legenda['inicio'] + legenda['duracao'] + 3:
            self._legenda = legenda = None
        dados = {"estado": reativo.estado.value, "pwm": pwm, "rms": reativo.rms,
                 "eventos": list(self._recentes), "transcricao": self.transcricao, "onda": reativo.onda}
        dados['legenda'] = legenda
        dados['preparando_voz'] = getattr(self, '_preparando_voz', False)
        if getattr(self, '_aviso_painel', None) and time.monotonic() < self._aviso_painel[1]:
            dados['aviso_painel'] = self._aviso_painel[0]
        if agora >= self._proximo:
            self._proximo = agora + .35
            self._painel = self.lab.hardware.diagnostico()
            self._painel["regras"] = self.lab.automacoes.estado()
            self._painel["cenario"] = self.lab.virtual.cenario_atual
            self._painel["controle"] = self.status_controle
            if self.lab.sessao_offline is not None:
                self._painel["inteligencia"] = self.lab.sessao_offline.painel()
            if self.lab.motor_rotinas is not None:
                self._painel['rotinas'] = self.lab.motor_rotinas.painel()
            if self.lab.motor_apresentacao is not None:
                self._painel['apresentacao'] = self.lab.motor_apresentacao.painel()
        dados["painel"] = self._painel
        try:
            self._quadros.put_nowait(dados)
        except Full:
            try:
                self._quadros.get_nowait()
            except Empty:
                pass
            self._quadros.put_nowait(dados)

    def fechar(self):
        self.parar.set()
        self.thread.join(.25)
        self.saida.join(.25)
        if self.saida.is_alive() and self.processo.poll() is None:
            self.processo.terminate()
        self.saida.join(.5)
        self.processo.stdin.close()
        try:
            self.processo.wait(timeout=1)
        except subprocess.TimeoutExpired:
            self.processo.kill()
            self.processo.wait()
        self.controles.join(1)
        self.processo.stdout.close()
