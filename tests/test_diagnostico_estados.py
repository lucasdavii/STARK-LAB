import unittest
from jarvis.diagnostico_estados import diagnosticar


class TestDiagnosticoEstados(unittest.TestCase):
    def test_cenario_virtual_cobre_seis_estados_e_termina_sem_intensidade(self):
        relatorio = diagnosticar()
        self.assertFalse(relatorio['reproducao_real_testada'])
        self.assertEqual(relatorio['estado_final'], 'IDLE')
        self.assertEqual({e['estado'] for e in relatorio['eventos']},
                         {'IDLE', 'LISTENING', 'PROCESSING', 'EXECUTING', 'SPEAKING', 'ERROR'})
        niveis = [e for e in relatorio['eventos'] if e['tipo'] == 'audio_intensidade']
        self.assertEqual(len(niveis), 51)
        self.assertEqual(niveis[-1]['dados']['rms'], 0)
