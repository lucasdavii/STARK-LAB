import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from jarvis import falar, escutar, ferramentas
from jarvis.eventos import Estado, GerenciadorEventos


class Stop(Exception):
    pass


class SaidaVirtual:
    """Executa callbacks PortAudio sem acessar o dispositivo de saída."""
    amostras = []
    falhar = False

    def __init__(self, **args):
        self.args = args

    def __enter__(self):
        if self.falhar:
            raise OSError('dispositivo indisponivel')
        try:
            for i in range(100):
                saida = np.empty((self.args['blocksize'], 1), dtype=np.float32)
                try:
                    self.args['callback'](saida, len(saida),
                                          SimpleNamespace(outputBufferDacTime=i * .02), False)
                finally:
                    self.amostras.append(saida.copy())
        except Stop:
            self.args['finished_callback']()
        else:
            raise AssertionError('reproducao nao terminou')
        return self

    def __exit__(self, *args):
        return False


class TestEstadosAudio(unittest.TestCase):
    def setUp(self):
        self.bus = GerenciadorEventos()
        self.fila = self.bus.assinar()
        self.audio = falar.ResultadoSintese(np.full(55, .25, dtype=np.float32),
                                          1000, .01, 'teste', 'piper')
        SaidaVirtual.amostras = []
        SaidaVirtual.falhar = False
        self.sd = SimpleNamespace(OutputStream=SaidaVirtual, CallbackStop=Stop, CallbackAbort=Stop)

    def test_reproducao_continua_niveis_e_microfone_bloqueado_ate_cauda(self):
        blocos = []
        def conferir_lock(*args):
            self.assertFalse(self.bus.audio_lock.acquire(blocking=False))
            self.assertEqual(self.bus.estado, Estado.SPEAKING)
        with patch.object(falar, 'eventos', self.bus), patch.dict(sys.modules, {'sounddevice': self.sd}), \
             patch.object(falar.time, 'sleep', side_effect=conferir_lock) as pausa:
            def ao_bloco(bloco):
                conferir_lock()
                blocos.append(bloco)
            falar.reproduzir(self.audio, on_bloco=ao_bloco)
        pausa.assert_called_once_with(.65)
        pcm = np.concatenate(SaidaVirtual.amostras).reshape(-1)
        np.testing.assert_array_equal(pcm[:55], self.audio.audio)
        np.testing.assert_array_equal(pcm[55:], np.zeros(5))
        self.assertEqual([len(b.audio) for b in blocos], [20, 20, 15])
        self.assertAlmostEqual(blocos[0].rms, .25)
        eventos = [self.fila.get_nowait().como_dict() for _ in range(self.fila.qsize())]
        niveis = [e for e in eventos if e['tipo'] == 'audio_intensidade']
        self.assertEqual(len(niveis), 4)
        self.assertEqual(niveis[-1]['dados']['rms'], 0)
        self.assertEqual(niveis[2]['dados']['tempo_audio_s'], .04)
        self.assertEqual(self.bus.estado, Estado.IDLE)
        self.assertTrue(self.bus.audio_lock.acquire(blocking=False))
        self.bus.audio_lock.release()

    def test_falha_saida_apaga_leds_recupera_estado_e_lock(self):
        SaidaVirtual.falhar = True
        with patch.object(falar, 'eventos', self.bus), patch.dict(sys.modules, {'sounddevice': self.sd}):
            with self.assertRaises(OSError):
                falar.reproduzir(self.audio, pausa_final_s=0)
        eventos = [self.fila.get_nowait().como_dict() for _ in range(self.fila.qsize())]
        self.assertIn('ERROR', [e['estado'] for e in eventos])
        self.assertTrue(any(e['dados'].get('final') for e in eventos))
        self.assertEqual(self.bus.estado, Estado.IDLE)
        self.assertTrue(self.bus.audio_lock.acquire(blocking=False))
        self.bus.audio_lock.release()

    def test_captura_espera_saida_e_fecha_antes_de_processar(self):
        capturou = threading.Event()
        comecou = threading.Event()
        def entrada():
            self.assertEqual(self.bus.estado, Estado.LISTENING)
            capturou.set()
            return np.zeros(10, dtype=np.int16)
        def capturar():
            comecou.set()
            escutar.capturar_audio()
        with patch.object(escutar, 'eventos', self.bus), patch.object(escutar, '_capturar_audio', side_effect=entrada):
            self.bus.audio_lock.acquire()
            thread = threading.Thread(target=capturar)
            thread.start()
            try:
                self.assertTrue(comecou.wait(1))
                self.assertFalse(capturou.wait(.05))
            finally:
                self.bus.audio_lock.release()
            thread.join(2)
            self.assertFalse(thread.is_alive())
            self.assertTrue(capturou.is_set())
        self.assertEqual(self.bus.estado, Estado.IDLE)

    def test_ferramenta_executing_e_erro_preservam_contrato(self):
        self.bus.mudar(Estado.PROCESSING)
        def acao():
            self.assertEqual(self.bus.estado, Estado.EXECUTING)
            return {'sucesso': True, 'simulado': True}
        with patch.object(ferramentas, 'eventos', self.bus), patch.dict(ferramentas.FUNCOES, teste=acao):
            self.assertTrue(ferramentas.executar_ferramenta('teste', '{}')['sucesso'])
        self.assertEqual(self.bus.estado, Estado.PROCESSING)
        with patch.object(ferramentas, 'eventos', self.bus), \
             patch.dict(ferramentas.FUNCOES, teste=Mock(side_effect=RuntimeError('falha'))):
            self.assertFalse(ferramentas.executar_ferramenta('teste', '{}')['sucesso'])
        self.assertEqual(self.bus.estado, Estado.PROCESSING)

    def test_precarregamento_reutiliza_modelo_entre_configuracoes(self):
        modelo = Mock()
        with patch.object(falar, '_BACKENDS', {}), \
             patch.object(Path, 'is_file', return_value=True), \
             patch.object(falar, '_carregar_jeff', return_value=modelo) as carregar:
            a = falar.preparar_voz()
            b = falar.preparar_voz(falar.ConfiguracaoVoz(speed=1.2, volume=.6))
        self.assertIs(a, b)
        carregar.assert_called_once()

    def test_interrupcao_da_reproducao_libera_audio(self):
        def interromper(bloco):
            raise KeyboardInterrupt()
        with patch.object(falar, 'eventos', self.bus), patch.dict(sys.modules, {'sounddevice': self.sd}):
            with self.assertRaises(KeyboardInterrupt):
                falar.reproduzir(self.audio, on_bloco=interromper, pausa_final_s=0)
        self.assertEqual(self.bus.estado, Estado.IDLE)
        self.assertTrue(self.bus.audio_lock.acquire(blocking=False))
        self.bus.audio_lock.release()
        eventos = [self.fila.get_nowait().como_dict() for _ in range(self.fila.qsize())]
        self.assertTrue(any(e['dados'].get('final') for e in eventos))

    def test_sem_consumidor_de_blocos_tambem_emite_niveis(self):
        with patch.object(falar, 'eventos', self.bus), patch.dict(sys.modules, {'sounddevice': self.sd}):
            falar.reproduzir(self.audio, pausa_final_s=0)
        pcm = np.concatenate(SaidaVirtual.amostras).reshape(-1)
        np.testing.assert_array_equal(pcm[:55], self.audio.audio)
        niveis = [self.fila.get_nowait().tipo for _ in range(self.fila.qsize())]
        self.assertEqual(niveis.count('audio_intensidade'), 4)

    def test_transcricao_processing_sem_reabrir_microfone(self):
        def reconhecer(*args, **kwargs):
            self.assertEqual(self.bus.estado, Estado.PROCESSING)
            self.assertTrue(self.bus.audio_lock.acquire(blocking=False))
            self.bus.audio_lock.release()
            return 'Jarvis'
        with patch.object(escutar, 'eventos', self.bus), \
             patch.object(escutar, 'capturar_audio', return_value=np.zeros(100, dtype=np.int16)), \
             patch.object(escutar.reconhecedor, 'recognize_google', side_effect=reconhecer):
            self.assertEqual(escutar.escutar(), 'Jarvis')
        self.assertEqual(self.bus.estado, Estado.IDLE)
