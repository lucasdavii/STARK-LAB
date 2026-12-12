import io,unittest
from contextlib import redirect_stdout
from threading import Event
from unittest.mock import patch
import numpy as np
from jarvis import falar
from jarvis.voz_elevenlabs import VozIndisponivel

class DaviExclusivo(unittest.TestCase):
    def setUp(self): self.config=falar.ConfiguracaoVoz(engine='elevenlabs',voice='davi')
    def test_preparo_nao_carrega_piper(self):
        with patch.object(falar,'_carregar_jeff') as piper:
            self.assertIsNone(falar.preparar_voz(self.config));piper.assert_not_called()
    def test_falha_no_modo_inteiro_nao_troca_a_voz(self):
        saida=io.StringIO()
        with patch('jarvis.voz_elevenlabs.gerar',side_effect=VozIndisponivel('Orçamento estimado excedido')), \
             patch.object(falar,'_gerar_piper') as piper, redirect_stdout(saida):
            with self.assertRaises(VozIndisponivel):falar.sintetizar('Boa tarde.',self.config)
        piper.assert_not_called();self.assertIn('Orçamento estimado excedido',saida.getvalue())
    def test_falha_no_stream_nao_troca_a_voz_nem_reenvia(self):
        saida=io.StringIO(); gravados=[]
        with patch('jarvis.voz_elevenlabs.gerar',side_effect=VozIndisponivel('Geração paga bloqueada')) as gerar, \
             patch.object(falar,'_gerar_piper') as piper, redirect_stdout(saida):
            with self.assertRaises(VozIndisponivel):falar.sintetizar_fluxo('Olá.',self.config,gravados.append,Event())
        gerar.assert_called_once();piper.assert_not_called();self.assertEqual(gravados,[])
        self.assertIn('Geração paga bloqueada',saida.getvalue())
    def test_erro_desconhecido_nao_expoe_texto_da_excecao(self):
        saida=io.StringIO()
        with patch('jarvis.voz_elevenlabs.gerar',side_effect=RuntimeError('segredo fictício')),redirect_stdout(saida):
            with self.assertRaises(RuntimeError):falar.sintetizar_fluxo('Olá.',self.config,lambda _:None,Event())
        self.assertNotIn('segredo fictício',saida.getvalue())
    def test_sucesso_permanece_davi(self):
        with patch('jarvis.voz_elevenlabs.gerar',return_value=(np.ones(2400,dtype=np.float32)*.1,24000)), \
             patch.object(falar,'_gerar_piper') as piper:
            r=falar.sintetizar('Olá.',self.config)
        self.assertEqual((r.engine,r.voice),('elevenlabs','davi'));piper.assert_not_called()

    def test_resposta_fisica_fixa_pode_reutilizar_cache(self):
        def gerar(*args, **kwargs):
            self.assertTrue(kwargs['estavel'])
            kwargs['ao_chunk'](b'\x00\x00' * 100)
            return np.zeros(100,dtype=np.float32),24000
        with patch('jarvis.voz_elevenlabs.gerar',side_effect=gerar) as remoto:
            saidas=[]
            falar.sintetizar_fluxo('Liguei as luzes, senhor.',self.config,saidas.append,Event())
        remoto.assert_called_once();self.assertTrue(saidas)
