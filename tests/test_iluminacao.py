import math
import threading
import time
import unittest
from unittest.mock import Mock

import numpy as np

from jarvis.eventos import Estado, GerenciadorEventos
from jarvis.iluminacao import ConfiguracaoIluminacao, IluminacaoSerial, Reativo, executar
from jarvis.falar import ResultadoSintese, blocos_audio


class TestIluminacao(unittest.TestCase):
    def test_microfone_real_atualiza_nivel_sem_inventar_onda(self):
        self.reativo.evento(self.bus.mudar(Estado.LISTENING) or self.bus.emitir('estado'), 11.)
        self.reativo.estado = Estado.LISTENING
        self.reativo.evento(self.bus.emitir('microfone_nivel', rms=.12), 11.)
        self.assertAlmostEqual(self.reativo.rms, .12)
        self.assertEqual(self.reativo.onda, ())
    def setUp(self):
        self.bus = GerenciadorEventos()
        self.fila = self.bus.assinar()
        self.reativo = Reativo()
        self.bus.mudar(Estado.SPEAKING)
        self.reativo.evento(self.fila.get_nowait(), 10.0)
        self.reativo.evento(self.bus.emitir("reproducao_inicio"), 10.0)

    def evento_audio(self, instante, rms, duracao=.02):
        self.reativo.evento(self.bus.emitir(
            "audio_intensidade", instante_reproducao_s=instante, rms=rms,
            duracao_s=duracao), 10.0)

    def test_audio_real_rms_sincronizado_com_tempo_de_saida(self):
        audio = np.full(20, .25, dtype=np.float32)
        resultado = ResultadoSintese(audio, 1000, .1, "teste", "piper")
        bloco = next(iter(blocos_audio(resultado, 20)))
        self.assertAlmostEqual(bloco.rms, .25)
        self.evento_audio(10.1, bloco.rms)
        self.assertEqual(self.reativo.atualizar(10.08), 0)
        self.assertGreater(self.reativo.atualizar(10.10), 0)
        alto = self.reativo.atualizar(10.12)
        self.assertGreater(alto, 0)
        for i in range(50):
            baixo = self.reativo.atualizar(10.14 + i * .02)
        self.assertLess(baixo, 3)

    def test_silencio_ataque_decaimento_e_limites(self):
        self.evento_audio(10.0, .001)
        self.assertEqual(self.reativo.atualizar(10.0), 0)
        self.evento_audio(10.02, .5, .4)
        subiu = self.reativo.atualizar(10.02)
        self.assertGreater(subiu, 0)
        self.assertLess(subiu, 255)
        pico = self.reativo.atualizar(10.04)
        self.assertGreater(pico, subiu)
        self.evento_audio(10.05, 0)
        descida = self.reativo.atualizar(10.05)
        self.assertLess(descida, pico)
        self.assertGreater(descida, 0)
        self.assertLessEqual(self.reativo.atualizar(10.06), 255)

    def test_interrupcao_elimina_eventos_futuros_e_resposta_nova(self):
        self.evento_audio(10.2, .8)
        self.reativo.evento(self.bus.emitir("reproducao_aborto"), 10.1)
        self.assertEqual(self.reativo.atualizar(10.2), 0)
        self.reativo.evento(self.bus.emitir("reproducao_inicio"), 10.21)
        self.assertEqual(self.reativo.atualizar(10.22), 0)
        novo = self.bus.emitir("audio_intensidade", instante_reproducao_s=10.24, rms=.2, duracao_s=.02)
        self.reativo.evento(novo, 10.22)
        self.assertGreater(self.reativo.atualizar(10.24), 0)
        self.reativo.evento(self.bus.emitir("reproducao_fim"), 10.25)
        self.assertFalse(self.reativo.pendentes)

    def test_normalizacao_ajusta_lentamente_e_rejeita_configuracao_invalida(self):
        with self.assertRaises(ValueError):
            ConfiguracaoIluminacao(ataque_s=0)
        inicial = self.reativo.referencia
        for i in range(200):
            instante = 10 + i * .02
            evento = self.bus.emitir("audio_intensidade", instante_reproducao_s=instante, rms=.4, duracao_s=.02)
            self.reativo.evento(evento, instante)
            self.reativo.atualizar(instante)
        self.assertGreater(self.reativo.referencia, inicial)
        self.assertLessEqual(self.reativo.nivel, 1)

    def test_estados_e_falha_serial_nao_travam_consumidor(self):
        transporte = Mock()
        transporte.write.side_effect = OSError("desconectado")
        serial = IluminacaoSerial(transporte, lambda pwm: bytes([pwm]))
        parar = threading.Event()
        atualizado = threading.Event()
        def publicar(*_):
            atualizado.set()
        thread = threading.Thread(target=executar, args=(self.bus, serial, parar, publicar))
        thread.start()
        self.assertTrue(atualizado.wait(1))
        self.assertFalse(serial.conectado)
        for estado in Estado:
            self.bus.mudar(estado)
        parar.set()
        thread.join(1)
        self.assertFalse(thread.is_alive())
        transporte.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
