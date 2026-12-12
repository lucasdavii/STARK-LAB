import sys
import threading
import time
import unittest
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest.mock import patch

import numpy as np

from jarvis import escutar, falar, fluxo_voz
from jarvis.eventos import Estado, GerenciadorEventos
from jarvis.processamento_audio import AnaliseFrame, ConfiguracaoAudio, SegmentadorVoz
from jarvis.texto_falado import SegmentadorTexto, preparar_texto


class Para(Exception):
    pass


class Aborta(Exception):
    pass


class PortAudioVirtual:
    """Relógio e callback simulados, com stop, abort e PCM observável."""
    def __init__(self, **parametros):
        self.params = parametros
        self.blocos = []
        self.active = True
        self.fim = threading.Event()
        self.origem = time.perf_counter()
        self.worker = threading.Thread(target=self._executar, daemon=True)
        self.abortou = False

    @property
    def time(self):
        return time.perf_counter() - self.origem

    def _executar(self):
        while not self.fim.is_set():
            n = self.params["blocksize"]
            pcm = np.zeros((n, 1), dtype=np.float32)
            agora = self.time
            try:
                self.params["callback"](pcm, n, NS(outputBufferDacTime=agora, currentTime=agora), False)
            except Para:
                self.blocos.append(pcm.copy())
                self.fim.wait(.02)
                break
            except Aborta:
                break
            self.blocos.append(pcm.copy())
            self.fim.wait(.02)
        self.active = False
        self.params["finished_callback"]()

    def __enter__(self):
        self.worker.start()
        return self

    def abort(self):
        self.abortou = True
        self.fim.set()
        self.worker.join(.5)

    def __exit__(self, *args):
        self.fim.set()
        self.worker.join(.5)


class TestConversacaoNatural(unittest.TestCase):
    def test_proxima_frase_preparada_enquanto_primeira_aguarda_reproducao(self):
        proxima_iniciada = threading.Event()
        ordem = []
        def sintese(texto, config, emitir, cancelar):
            ordem.append(texto)
            if texto == 'Segunda frase.':
                proxima_iniciada.set()
            for _ in range(16):
                emitir(falar.ResultadoSintese(np.ones(2048, np.float32), 24000, .01, 'davi', 'elevenlabs'))
        def tocar(primeiro, *, proximo, chegou_ao_fim, **kwargs):
            self.assertTrue(proxima_iniciada.wait(2), 'A segunda frase aguardou o fim da reprodução')
            total = 1
            while True:
                bloco = proximo()
                if bloco is not None:
                    total += 1
                elif chegou_ao_fim.is_set():
                    break
                else:
                    time.sleep(.001)
            return total
        def gerar(emitir, cancelar):
            emitir('Primeira frase.')
            emitir('Segunda frase.')
        with patch.object(fluxo_voz, 'sintetizar_fluxo', side_effect=sintese), \
             patch.object(fluxo_voz, 'reproduzir', side_effect=tocar):
            resultado = fluxo_voz.tocar_resposta(gerar, falar.ConfiguracaoVoz(engine='elevenlabs', voice='davi'), pausa_final_s=0)
        self.assertFalse(resultado.falhou)
        self.assertEqual(ordem, ['Primeira frase.', 'Segunda frase.'])

    def test_abertura_da_apresentacao_e_estavel_no_cache(self):
        chamadas = []
        def remoto(texto, voz, velocidade, *, estavel, ao_chunk, cancelamento):
            chamadas.append((texto, voz, estavel))
            ao_chunk(np.ones(8000, dtype='<i2').tobytes())
        config = falar.ConfiguracaoVoz(engine='elevenlabs', voice='davi')
        fala = ('Bom dia, pessoal. Eu sou o JARVIS, assistente do STARK LAB. '
                'Posso controlar as luzes do laboratório. Vou demonstrar com os LEDs vermelhos.')
        with patch('jarvis.voz_elevenlabs.gerar', side_effect=remoto):
            falar.sintetizar_fluxo(fala, config, lambda bloco: None, threading.Event())
        self.assertEqual(chamadas[0][1:], ('davi', True))

    def test_cancelamento_externo_interrompe_stream_sem_alterar_sinal_externo(self):
        externo = threading.Event()
        iniciou = threading.Event()
        def stream(texto, config, emitir, cancelar):
            emitir(falar.ResultadoSintese(np.ones(2400, np.float32), 24000, .01, 'davi', 'elevenlabs'))
            iniciou.set()
            self.assertTrue(cancelar.wait(2))
        sd = NS(OutputStream=PortAudioVirtual, CallbackStop=Para, CallbackAbort=Aborta)
        def cancelar_depois():
            iniciou.wait(2)
            externo.set()
        thread = threading.Thread(target=cancelar_depois, daemon=True)
        thread.start()
        with patch.dict(sys.modules, {'sounddevice': sd}), patch.object(fluxo_voz, 'sintetizar_fluxo', stream):
            fluxo_voz.tocar_resposta(lambda emitir, cancelar: emitir('Teste'),
                falar.ConfiguracaoVoz(engine='elevenlabs', voice='davi'),
                pausa_final_s=0, cancelamento_externo=externo)
        thread.join(1)
        self.assertTrue(externo.is_set())

    def test_pcm_em_blocos_preserva_amostras_com_volume_normal(self):
        original = (np.sin(np.arange(25000) * .02) * 18000).astype('<i2')
        dados = original.tobytes()
        saidas = []
        def remoto(*args, ao_chunk, **kwargs):
            for posicao in range(0, len(dados), 4096):
                ao_chunk(dados[posicao:posicao + 4096])
        config = falar.ConfiguracaoVoz(engine='elevenlabs', voice='davi')
        with patch('jarvis.voz_elevenlabs.gerar', side_effect=remoto):
            falar.sintetizar_fluxo('Teste.', config, saidas.append, threading.Event())
        reproduzido = np.concatenate([bloco.audio for bloco in saidas])
        esperado = original.astype(np.float32) / 32768 * config.volume
        np.testing.assert_array_equal(reproduzido, esperado)
    def test_preconsulta_começa_antes_da_transcricao_sem_mudar_audio(self):
        ordem = []
        class Motor:
            def transcrever(self, reconhecedor, dados, alternativas=True):
                ordem.append('stt')
                return {'alternative': [{'transcript': 'Bom dia'}]}
        with patch.object(escutar, 'capturar_audio', return_value=np.zeros(960, dtype=np.int16)):
            resultado = escutar.escutar(alternativas=True, motor_stt=Motor(),
                                       ao_iniciar_stt=lambda: ordem.append('saldo'))
        self.assertEqual(ordem, ['saldo', 'stt'])
        self.assertEqual(resultado['alternative'][0]['transcript'], 'Bom dia')

    def test_stream_parcial_nao_repete_nem_gera_piper(self):
        config = falar.ConfiguracaoVoz(engine='elevenlabs', voice='davi')
        recebidos = []
        def remoto(*args, ao_chunk, **kwargs):
            ao_chunk(b'\x01\x00' * 7000)
            raise RuntimeError('falha depois do áudio')
        with patch('jarvis.voz_elevenlabs.gerar', side_effect=remoto), \
             patch.object(falar, '_gerar_piper') as piper:
            with self.assertRaises(RuntimeError):
                falar.sintetizar_fluxo('Olá.', config, recebidos.append, threading.Event())
        self.assertEqual(len(recebidos), 1)
        piper.assert_not_called()

    def test_eleven_stream_reproduz_antes_do_fim_e_protege_microfone(self):
        bus = GerenciadorEventos()
        streams = []
        iniciado = threading.Event()
        terminado = threading.Event()
        def fabrica(**params):
            dispositivo = PortAudioVirtual(**params)
            streams.append(dispositivo)
            iniciado.set()
            return dispositivo
        def stream(texto, config, emitir, cancelar):
            bloco = falar.ResultadoSintese(np.full(2400, .1, np.float32), 24000, .01, 'davi', 'elevenlabs')
            emitir(bloco)
            self.assertTrue(iniciado.wait(2), 'A reprodução aguardou o segundo bloco')
            emitir(bloco)
            self.assertTrue(iniciado.wait(2), 'A reprodução aguardou a geração terminar')
            self.assertFalse(bus.audio_lock.acquire(blocking=False))
            emitir(bloco)
            terminado.set()
        sd = NS(OutputStream=fabrica, CallbackStop=Para, CallbackAbort=Aborta)
        config = falar.ConfiguracaoVoz(engine='elevenlabs', voice='davi')
        with patch.dict(sys.modules, {'sounddevice': sd}), patch.object(falar, 'eventos', bus), \
             patch.object(fluxo_voz, 'eventos', bus), patch.object(fluxo_voz, 'sintetizar_fluxo', stream):
            resultado = fluxo_voz.tocar_resposta(lambda emitir, cancelar: emitir('Frase completa.'), config, pausa_final_s=0)
        self.assertTrue(terminado.is_set())
        self.assertFalse(resultado.falhou)
        self.assertEqual(resultado.trechos_ouvidos, ('Frase completa.',))
        self.assertEqual(np.count_nonzero(np.concatenate(streams[0].blocos)), 7200)
        self.assertGreaterEqual(np.flatnonzero(np.concatenate(streams[0].blocos))[0], 3600)

    def test_texto_segmentado_sem_cortar_decimal_palavra_ou_sigla(self):
        segmentador = SegmentadorTexto()
        self.assertFalse(segmentador.adicionar("Fale com a Dra. Ana."))
        self.assertEqual(segmentador.adicionar(" A temperatura é 26,"), ["Fale com a Dra. Ana."])
        self.assertEqual(segmentador.adicionar("5°C. O LED"), ["A temperatura é 26,5°C."])
        self.assertEqual(segmentador.finalizar(), ["O LED"])
        self.assertEqual(preparar_texto("26,5°C, 65% e 1 kg. ESP32 e LEDs."),
                         "26 vírgula 5 graus Celsius, 65 por cento e 1 quilo. ésse pê trinta e dois e léds.")
        self.assertEqual(preparar_texto("Paris, Jeff e OpenAI."), "Paris, Jeff e OpenAI.")

    def test_pausa_natural_e_fim_curto(self):
        config = replace(ConfiguracaoAudio(), fim_adaptativo=True)
        segmentador = SegmentadorVoz(config)
        audio = np.zeros(config.amostras_frame, dtype=np.int16)

        def quadros(n, rms, fala):
            return [segmentador.adicionar(AnaliseFrame(audio, fala, rms, .002, 10, fala, fala))
                    for _ in range(n)]

        quadros(35, .04, True)
        self.assertNotIn("fim", quadros(22, .001, False))
        quadros(10, .015, True)
        self.assertNotIn("fim", quadros(60, .001, False))
        self.assertIn("fim", quadros(1, .001, False))
        self.assertEqual(segmentador.tempo_fim_ms, 1220)

        segmentador = SegmentadorVoz(config)
        quadros(35, .04, True)
        quadros(6, .014, True)
        self.assertIn("fim", quadros(50, .001, False))
        self.assertEqual(segmentador.tempo_fim_ms, 1000)

    def test_ativacao_recusada_e_falha_mantem_pcm_local(self):
        for ativacao in (lambda dados: False, lambda dados: 1 / 0):
            pcm = np.zeros(960, dtype=np.int16)
            with patch.object(escutar, "capturar_audio", return_value=pcm), \
                 patch.object(escutar.reconhecedor, "recognize_google") as google:
                self.assertIsNone(escutar.escutar(ativacao=ativacao))
            google.assert_not_called()

    def test_stream_comeco_antes_da_geracao_completa_pcm_em_ordem_e_cancelamento(self):
        for interromper in (False, True):
            with self.subTest(interromper=interromper):
                bus = GerenciadorEventos()
                fila = bus.assinar()
                comecou = threading.Event()
                liberou = threading.Event()
                streams = []

                def fabrica(**parametros):
                    dev = PortAudioVirtual(**parametros)
                    streams.append(dev)
                    comecou.set()
                    return dev

                def gerar(emitir, cancelar):
                    emitir("Uma primeira frase completa.")
                    if not comecou.wait(1):
                        raise RuntimeError("A reprodução esperou a geração completa")
                    if interromper:
                        cancelar.wait(1)
                    else:
                        emitir("Uma segunda frase também completa.")
                    liberou.set()

                def sintetizar(texto, config):
                    amostras = 120 if "primeira" in texto else 70
                    return falar.ResultadoSintese(np.full(amostras, .1 if amostras == 120 else .2, np.float32),
                                                  1000, .01, "jeff", "piper")

                sd = NS(OutputStream=fabrica, CallbackStop=Para, CallbackAbort=Aborta)
                pressionou = lambda: interromper and bool(streams and len(streams[0].blocos) >= 2)
                with patch.dict(sys.modules, {"sounddevice": sd}), patch.object(falar, "eventos", bus), \
                     patch.object(fluxo_voz, "eventos", bus), patch.object(fluxo_voz, "sintetizar", sintetizar):
                    resultado = fluxo_voz.tocar_resposta(gerar, None, pressionou, pausa_final_s=0)
                self.assertFalse(resultado.falhou)
                self.assertTrue(liberou.wait(1))
                self.assertEqual(resultado.interrompido, interromper)
                self.assertEqual(len(streams), 1)
                pcm = np.concatenate(streams[0].blocos)[:, 0]
                if interromper:
                    self.assertIn("[A resposta parou aqui", resultado.texto_historico)
                    self.assertFalse(resultado.trechos_ouvidos)
                    self.assertLess(np.count_nonzero(pcm), 120)
                else:
                    np.testing.assert_array_equal(pcm[pcm != 0], np.repeat(np.float32([.1, .2]), [120, 70]))
                    self.assertEqual(len(resultado.trechos_ouvidos), 2)
                self.assertEqual(bus.estado, Estado.IDLE)
                self.assertFalse(bus.audio_lock.locked())
                eventos = [fila.get_nowait() for _ in range(fila.qsize())]
                self.assertTrue(any(e.tipo == "reproducao_inicio" for e in eventos))
                self.assertTrue(any(e.tipo == "audio_intensidade" and e.como_dict()["dados"].get("final")
                                    for e in eventos))

    def test_espaco_no_terminal_e_restauracao_apos_erro(self):
        import os
        import pty
        import termios

        escrita, leitura = pty.openpty()
        try:
            with os.fdopen(leitura, "r") as terminal:
                anterior = termios.tcgetattr(terminal)
                with self.assertRaises(RuntimeError):
                    with fluxo_voz.tecla_interromper(terminal) as pressionou:
                        self.assertFalse(pressionou())
                        os.write(escrita, b" ")
                        self.assertTrue(pressionou())
                        raise RuntimeError("simula falha")
                self.assertEqual(termios.tcgetattr(terminal), anterior)
        finally:
            os.close(escrita)
