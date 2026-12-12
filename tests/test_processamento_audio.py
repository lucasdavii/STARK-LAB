import ctypes.util
import unittest

import numpy as np

from jarvis.processamento_audio import (
    AnaliseFrame,
    ConfiguracaoAudio,
    DetectorFala,
    SegmentadorVoz,
    SupressorSpeexDSP,
    calcular_rms,
)


class SupressorIdentidade:
    nome = "identidade"

    def processar(self, audio, aprender_ruido=False):
        del aprender_ruido
        return np.asarray(audio, dtype=np.int16).reshape(-1).copy()

    def fechar(self):
        return None


class VadSempreAtivo:
    def is_speech(self, audio, taxa):
        del audio, taxa
        return True


def analise(frame, candidato=False, ativa=False):
    return AnaliseFrame(
        audio=frame,
        vad=candidato or ativa,
        rms=0.01,
        ruido_rms=0.005,
        snr_db=6.0,
        candidato_inicio=candidato,
        fala_ativa=ativa,
    )


class TestDetectorFala(unittest.TestCase):
    def test_voz_baixa_nao_depende_de_piso_absoluto(self):
        config = ConfiguracaoAudio(taxa=16_000, snr_inicio_db=1.5)
        detector = DetectorFala(
            config,
            supressor=SupressorIdentidade(),
            vad=VadSempreAtivo(),
        )
        detector.definir_ruido(0.003)
        amplitude = int(0.006 * 32768)
        tempo = np.arange(config.amostras_frame) / config.taxa
        frame = np.int16(amplitude * np.sin(2 * np.pi * 180 * tempo))

        resultado = detector.processar(frame)

        self.assertLess(resultado.rms, 0.012)  # O código antigo rejeitava.
        self.assertGreater(resultado.snr_db, config.snr_inicio_db)
        self.assertTrue(resultado.candidato_inicio)

    def test_passa_altas_atenuma_zumbido_sem_remover_voz_baixa(self):
        config = ConfiguracaoAudio(taxa=16_000)
        detector = DetectorFala(config, supressor=SupressorIdentidade(), vad=VadSempreAtivo())
        tempo = np.arange(config.amostras_frame) / config.taxa
        hum = np.int16(4000 * np.sin(2 * np.pi * 60 * tempo))
        voz = np.int16(4000 * np.sin(2 * np.pi * 180 * tempo))
        for _ in range(30):
            filtrado_hum = detector._filtrar_graves(hum)
        detector.fechar()
        detector = DetectorFala(config, supressor=SupressorIdentidade(), vad=VadSempreAtivo())
        for _ in range(30):
            filtrada_voz = detector._filtrar_graves(voz)
        detector.fechar()
        self.assertLess(calcular_rms(filtrado_hum), calcular_rms(hum) * .6)
        self.assertGreater(calcular_rms(filtrada_voz), calcular_rms(voz) * .9)

    @unittest.skipUnless(
        ctypes.util.find_library("speexdsp"),
        "SpeexDSP não está instalado",
    )
    def test_speex_reduz_ruido_estacionario(self):
        config = ConfiguracaoAudio()
        supressor = SupressorSpeexDSP(config)
        rng = np.random.default_rng(12)
        tempo = np.arange(config.amostras_frame) / config.taxa
        saidas = []
        entradas = []

        for _ in range(120):
            ruido = (
                0.018 * np.sin(2 * np.pi * 110 * tempo)
                + 0.008 * rng.normal(size=tempo.size)
            )
            frame = np.int16(np.clip(ruido, -1, 1) * 32767)
            entradas.append(calcular_rms(frame))
            saidas.append(calcular_rms(supressor.processar(frame, True)))

        supressor.fechar()
        self.assertLess(np.median(saidas[-20:]), np.median(entradas[-20:]) * 0.8)


class TestSegmentadorVoz(unittest.TestCase):
    def test_preserva_pre_roll_e_cauda(self):
        config = ConfiguracaoAudio(
            taxa=16_000,
            frame_ms=20,
            pre_roll_ms=100,
            janela_inicio_ms=60,
            votos_inicio=2,
            silencio_fim_ms=60,
        )
        segmentador = SegmentadorVoz(config)
        tamanho = config.amostras_frame
        eventos = []

        sequencia = [False] * 5 + [True] * 4 + [False] * 3
        for indice, falando in enumerate(sequencia):
            frame = np.full(tamanho, indice, dtype=np.int16)
            evento = segmentador.adicionar(
                analise(frame, candidato=falando, ativa=falando)
            )
            if evento:
                eventos.append((indice, evento))

        self.assertEqual(eventos, [(6, "inicio"), (11, "fim")])
        capturado = segmentador.obter_audio().reshape(-1, tamanho)
        self.assertEqual(int(capturado[0, 0]), 2)  # 60 ms antes da fala.
        self.assertEqual(int(capturado[-1, 0]), 11)  # 60 ms após a fala.


if __name__ == "__main__":
    unittest.main()

