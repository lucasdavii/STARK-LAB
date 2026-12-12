import unittest
from collections import deque
from queue import Queue
from types import SimpleNamespace
from unittest.mock import patch

from jarvis.eventos import Estado
from jarvis.simulador_servico import Simulador


class TestQuadrosHUD(unittest.TestCase):
    def test_legenda_repassada_e_removida_em_interrupcao(self):
        evento = SimpleNamespace(tipo='legenda_audio', estado=Estado.SPEAKING,
            como_dict=lambda: {'dados': {'texto': 'Olá, senhor.', 'instante_s': 10., 'duracao_s': 3.}})
        falando = SimpleNamespace(estado=Estado.SPEAKING, rms=.2, onda=[])
        with patch('jarvis.simulador_servico.time.monotonic', return_value=10.):
            self.sim.publicar(falando, 10, [evento], True)
        self.assertEqual(self.sim._quadros.get_nowait()['legenda']['texto'], 'Olá, senhor.')
        abortou = SimpleNamespace(tipo='reproducao_aborto', estado=Estado.SPEAKING,
                                  como_dict=lambda: {'dados': {}})
        with patch('jarvis.simulador_servico.time.monotonic', return_value=10.01):
            self.sim.publicar(falando, 10, [abortou], True)
        self.assertIsNone(self.sim._quadros.get_nowait()['legenda'])
    def setUp(self):
        self.sim = Simulador.__new__(Simulador)
        self.sim.processo = SimpleNamespace(poll=lambda: None)
        self.sim.lab = SimpleNamespace(
            hardware=SimpleNamespace(diagnostico=lambda: {'dispositivos': {}}),
            automacoes=SimpleNamespace(estado=lambda: {}),
            virtual=SimpleNamespace(cenario_atual='normal'),
            sessao_offline=None, motor_rotinas=None, motor_apresentacao=None,
        )
        self.sim.transcricao = ''
        self.sim.status_controle = ''
        self.sim._painel = {}
        self.sim._proximo = 0
        self.sim._proximo_quadro = 0
        self.sim._recentes = deque(maxlen=6)
        self.sim._quadros = Queue(maxsize=1)
        self.idle = SimpleNamespace(estado=Estado.IDLE, rms=0, onda=[])

    def test_idle_limita_quadros_mas_evento_e_fala_saem_imediatamente(self):
        with patch('jarvis.simulador_servico.time.monotonic', return_value=10.0):
            self.sim.publicar(self.idle, 0, [], True)
        self.assertEqual(self.sim._quadros.get_nowait()['estado'], 'IDLE')
        with patch('jarvis.simulador_servico.time.monotonic', return_value=10.02):
            self.sim.publicar(self.idle, 0, [], True)
        self.assertTrue(self.sim._quadros.empty())

        evento=SimpleNamespace(tipo='estado', estado=Estado.LISTENING,
                                como_dict=lambda: {'dados': {}})
        with patch('jarvis.simulador_servico.time.monotonic', return_value=10.03):
            self.sim.publicar(self.idle, 0, [evento], True)
        self.assertIn('LISTENING',self.sim._quadros.get_nowait()['eventos'])

        falando=SimpleNamespace(estado=Estado.SPEAKING, rms=.3, onda=[.2])
        inicio=SimpleNamespace(tipo='reproducao_inicio', estado=Estado.SPEAKING,
                               como_dict=lambda: {'dados': {}})
        with patch('jarvis.simulador_servico.time.monotonic', return_value=10.08):
            self.sim.publicar(falando, 100, [inicio], True)
        self.assertEqual(self.sim._quadros.get_nowait()['pwm'],100)


if __name__ == '__main__':
    unittest.main()
