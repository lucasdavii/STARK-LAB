import unittest
from jarvis.metricas_latencia import MedidorLatencia, formatar


class TestMetricasLatencia(unittest.TestCase):
    def test_turno_completo_e_tempo_percebido_estimado(self):
        medidor = MedidorLatencia()
        def evento(tipo, tempo, **dados):
            return medidor.adicionar({'tipo': tipo, 'tempo_monotonico_s': tempo, 'dados': dados})
        evento('fala_inicio', 1)
        evento('fala_fim', 4, cauda_s=1)
        evento('transcricao_fim', 5, tempo_s=.6, provedor='groq')
        evento('ia_texto_fim', 7, tempo_s=2.0, modo='integral')
        evento('tts_preparacao_inicio', 7.5, instante_s=7.5)
        evento('tts_saldo_fim', 7.9, tempo_s=.4)
        evento('tts_requisicao_inicio', 8, instante_s=8)
        evento('tts_primeiro_bloco', 9, instante_s=9)
        evento('tts_requisicao_fim', 10, tempo_s=2)
        evento('reproducao_inicio', 11, instante_s=11.2)
        resumo = evento('reproducao_fim', 15)
        self.assertAlmostEqual(resumo['latencia_apos_deteccao_s'], 7.2)
        self.assertAlmostEqual(resumo['latencia_percebida_estimada_s'], 8.2)
        self.assertAlmostEqual(resumo['primeiro_bloco_s'], 1)
        self.assertAlmostEqual(resumo['preparacao_tts_s'], .5)
        self.assertAlmostEqual(resumo['saldo_s'], .4)
        self.assertIsNone(resumo['primeiro_token_s'])
        self.assertIn('não medido', formatar(resumo))

    def test_cache_nao_inventa_requisicao(self):
        medidor = MedidorLatencia()
        medidor.adicionar({'tipo':'tts_cache','tempo_monotonico_s':1,'dados':{'hit':True}})
        medidor.adicionar({'tipo':'reproducao_inicio','tempo_monotonico_s':2,'dados':{'instante_s':2}})
        resumo = medidor.adicionar({'tipo':'reproducao_fim','tempo_monotonico_s':3,'dados':{}})
        self.assertTrue(resumo['cache'])
        self.assertIsNone(resumo['primeiro_bloco_s'])
        self.assertIsNone(resumo['latencia_percebida_estimada_s'])
