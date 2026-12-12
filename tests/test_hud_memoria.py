"""Smoke test da janela real, pulado se o servidor gráfico não estiver acessível."""
import io
import json
from threading import Event
import time
import unittest
from unittest.mock import patch

from jarvis import laboratorio, simulador_capacete
from jarvis.contexto import Contexto
from jarvis.sessao_offline import SessaoOffline
from jarvis.eventos import GerenciadorEventos


class TestHUDMemoria(unittest.TestCase):
    def test_aba_busca_exclusao_sessao_e_persistencia(self):
        import tkinter as tk
        from tkinter import ttk
        try:
            janela = tk.Tk()
        except tk.TclError:
            self.skipTest("Servidor gráfico indisponível; rode este teste em uma sessão gráfica local.")
        contexto = Contexto()
        offline = SessaoOffline(GerenciadorEventos(), offline=True)
        self.addCleanup(contexto.fechar)
        contexto.banco.guardar("Prefiro a voz Jeff.")
        contexto.banco.guardar("O reator é azul.")
        contexto.adicionar("Pergunta temporária", "Resposta temporária")
        encerrar = Event()
        falhas, acoes, pedidos = [], [], []

        class Entrada:
            def __iter__(self):
                while not encerrar.is_set():
                    contexto.ciclo()
                    painel = laboratorio.hardware.diagnostico()
                    painel.update(regras=laboratorio.automacoes.estado(), cenario="normal", controle="teste",
                                   memoria=contexto.painel(), inteligencia=offline.painel())
                    yield json.dumps(dict(estado="IDLE", pwm=0, rms=0, onda=[], painel=painel)) + "\n"
                    encerrar.wait(.05)

        class Saida(io.StringIO):
            pendente = ""
            def write(self, texto):
                self.pendente += texto
                while "\n" in self.pendente:
                    linha, self.pendente = self.pendente.split("\n", 1)
                    pedido = json.loads(linha)
                    pedidos.append(pedido)
                    acoes.append(pedido["acao"])
                    if pedido['tipo'] == 'inteligencia':
                        offline.solicitar(pedido)
                    elif pedido['tipo'] == 'apresentacao':
                        pass
                    else:
                        contexto.solicitar_hud(pedido)
                return len(texto)

        def widgets(widget):
            for filho in widget.winfo_children():
                yield filho
                yield from widgets(filho)

        def botao(texto):
            return next(w for w in widgets(janela) if isinstance(w, ttk.Button) and w.cget("text") == texto)

        def verificar(callback):
            def rodar():
                try:
                    callback()
                except BaseException as erro:
                    falhas.append(erro)
            return rodar

        def buscar():
            abas = next(w for w in widgets(janela) if isinstance(w, ttk.Notebook))
            aba = next(id for id in abas.tabs() if abas.tab(id, "text") == "Memória")
            abas.select(aba)
            painel = janela.nametowidget(aba)
            campo = next(w for w in widgets(painel) if type(w) is ttk.Entry)
            campo.insert(0, "Jeff")
            botao("Buscar memórias").invoke()

        def excluir():
            lista = next(w for w in widgets(janela) if isinstance(w, ttk.Treeview))
            self.assertEqual(len(lista.get_children()), 1)
            lista.selection_set(lista.get_children()[0])
            botao("Excluir selecionada").invoke()

        sessao = contexto.sessao
        def nova():
            self.assertFalse(contexto.banco.buscar("Jeff"))
            self.assertFalse(contexto.historico)
            botao("Nova conversa").invoke()

        def persistencia():
            self.assertNotEqual(contexto.sessao, sessao)
            controle = next(w for w in widgets(janela) if isinstance(w, ttk.Checkbutton))
            controle.invoke()

        def finalizar():
            try:
                self.assertFalse(contexto.banco.habilitada)
            except BaseException as erro:
                falhas.append(erro)
            encerrar.set()
            janela.destroy()

        def servicos():
            abas = next(w for w in widgets(janela) if isinstance(w, ttk.Notebook))
            aba = next(id for id in abas.tabs() if abas.tab(id, 'text') == 'Serviços')
            abas.select(aba)
            painel = janela.nametowidget(aba)
            campo = next(w for w in widgets(painel) if type(w) is ttk.Entry)
            campo.insert(0,'Explique Python')
            botao('Enviar').invoke()
            self.assertEqual(offline.proximo(),'Explique Python')
            botao('Retomar automático').invoke()
            offline.proximo()
            self.assertFalse(offline.saude.manual_offline)

        def apresentacao():
            abas = next(w for w in widgets(janela) if isinstance(w, ttk.Notebook))
            aba = next(id for id in abas.tabs() if abas.tab(id, 'text') == 'Apresentação')
            abas.select(aba)
            painel = janela.nametowidget(aba)
            formato = next(w for w in widgets(painel) if isinstance(w, ttk.Combobox))
            formato.set('rapida')
            botao('Iniciar').invoke()
            self.assertEqual(pedidos[-1]['formato'],'rapida')

        janela.after(350, verificar(buscar))
        janela.after(800, verificar(excluir))
        janela.after(1300, verificar(nova))
        janela.after(1700, verificar(persistencia))
        janela.after(2100, verificar(servicos))
        janela.after(2450, verificar(apresentacao))
        janela.after(3000, finalizar)
        janela.report_callback_exception = lambda tipo, valor, traco: falhas.append(valor)
        with patch.object(tk, "Tk", return_value=janela), patch("sys.stdin", Entrada()), \
             patch("sys.stdout", Saida()), patch.object(simulador_capacete.messagebox, "askyesno", return_value=True):
            simulador_capacete.main()
        self.assertEqual(acoes, ["buscar", "excluir", "nova", "persistencia", "texto", "offline", "iniciar"])
        if falhas:
            raise falhas[0]


if __name__ == "__main__":
    unittest.main()
