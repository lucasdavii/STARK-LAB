import sys
import unittest
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
from jarvis import falar
from jarvis.eventos import GerenciadorEventos
from jarvis.simulador_capacete import pagina_legenda


class Fim(Exception): pass


class Saida:
    def __init__(self, **kw): self.kw = kw
    def __enter__(self):
        try:
            while True:
                a = np.zeros((self.kw['blocksize'], 1), dtype=np.float32)
                self.kw['callback'](a, len(a), SimpleNamespace(outputBufferDacTime=0, currentTime=0), False)
        except Fim:
            self.kw['finished_callback']()
        return self
    def __exit__(self, *args): pass


class TestLegendas(unittest.TestCase):
    def test_trechos_seguidos_anunciam_as_legendas_em_ordem(self):
        bus = GerenciadorEventos()
        fila = bus.assinar()
        primeiro = falar.ResultadoSintese(np.ones(50, np.float32)*.1, 1000, .01, 'davi', 'teste', 'Um.', 1.)
        segundo = falar.ResultadoSintese(np.ones(50, np.float32)*.1, 1000, .01, 'davi', 'teste', 'Dois.', 1.)
        outros = iter([segundo])
        fim = Event(); fim.set()
        sd = SimpleNamespace(OutputStream=Saida, CallbackStop=Fim, CallbackAbort=Fim)
        with patch.object(falar, 'eventos', bus), patch.dict(sys.modules, {'sounddevice': sd}):
            falar.reproduzir(primeiro, proximo=lambda: next(outros, None), chegou_ao_fim=fim, pausa_final_s=0)
        textos = [e.como_dict()['dados']['texto'] for e in list(fila.queue) if e.tipo == 'legenda_audio']
        self.assertEqual(textos, ['Um.', 'Dois.'])
    def test_legenda_de_audio_em_partes_so_aparece_ao_tocar_o_trecho(self):
        bus = GerenciadorEventos()
        fila = bus.assinar()
        audio = falar.ResultadoSintese(np.ones(50, np.float32)*.1, 1000, .01, 'davi', 'teste',
                                      'Texto falado.', 1.2)
        sd = SimpleNamespace(OutputStream=Saida, CallbackStop=Fim, CallbackAbort=Fim)
        with patch.object(falar, 'eventos', bus), patch.dict(sys.modules, {'sounddevice': sd}):
            falar.reproduzir(audio, pausa_final_s=0)
        eventos = [fila.get_nowait().como_dict() for _ in range(fila.qsize())]
        tipos = [e['tipo'] for e in eventos]
        self.assertLess(tipos.index('reproducao_inicio'), tipos.index('legenda_audio'))
        dados = next(e['dados'] for e in eventos if e['tipo'] == 'legenda_audio')
        self.assertEqual(dados['texto'], 'Texto falado.')
        self.assertTrue(dados['aproximada'])
    def test_paginas_limitadas_e_sem_tags(self):
        texto = '[curious] Olá senhor. Este é um teste de uma mensagem longa que precisa de várias páginas na tela.'
        for progresso in (0, .3, .7, 1):
            pagina = pagina_legenda(texto, 18, progresso)
            self.assertLessEqual(len(pagina.splitlines()), 2)
            self.assertNotIn('[curious]', pagina)
            self.assertTrue(all(len(linha) <= 18 for linha in pagina.splitlines()))
        self.assertEqual(pagina_legenda('{"segredo": 1}', 70), 'Conteúdo técnico oculto na legenda.')
    def test_legenda_so_apos_inicio_real_de_reproducao(self):
        bus = GerenciadorEventos()
        fila = bus.assinar()
        audio = falar.ResultadoSintese(np.ones(50, np.float32)*.1, 1000, .01, 'davi', 'teste')
        sd = SimpleNamespace(OutputStream=Saida, CallbackStop=Fim, CallbackAbort=Fim)
        with patch.object(falar, 'eventos', bus), patch.dict(sys.modules, {'sounddevice': sd}):
            falar.reproduzir(audio, legenda='Olá, senhor.', pausa_final_s=0)
        eventos = [fila.get_nowait().como_dict() for _ in range(fila.qsize())]
        tipos = [e['tipo'] for e in eventos]
        self.assertLess(tipos.index('reproducao_inicio'), tipos.index('legenda_audio'))
        legenda = next(e['dados'] for e in eventos if e['tipo'] == 'legenda_audio')
        self.assertEqual(legenda['texto'], 'Olá, senhor.')
        self.assertAlmostEqual(legenda['duracao_s'], .05)
