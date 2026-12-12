import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from jarvis.falar import (
    BlocoAudio,
    ConfiguracaoVoz,
    ResultadoSintese,
    ajustar_audio,
    blocos_audio,
    _aparar_silencio_modelo,
    _gerar_piper,
)


class TestFalar(unittest.TestCase):
    def test_apara_espera_do_modelo_sem_cortar_inicio_e_fim(self):
        taxa = 10_000
        silencio = np.full(6_000, 0.0008, dtype=np.float32)
        fala = (0.01 * np.sin(2 * np.pi * 240 * np.arange(4_000) / taxa)).astype(np.float32)
        original = np.concatenate((silencio, fala, silencio))
        aparado = _aparar_silencio_modelo(original, taxa)
        self.assertGreaterEqual(len(aparado), len(fala) + 2_500)
        self.assertLess(len(aparado), len(original) - 6_000)
        inicio_fala = int(np.flatnonzero(aparado != silencio[0])[0])
        self.assertGreaterEqual(inicio_fala, 1_000)
        self.assertTrue(np.array_equal(aparado[inicio_fala:inicio_fala + len(fala)],
                                       fala.astype(np.float32)))

    def test_apara_somente_quando_ha_fala(self):
        silencio = np.zeros(3_000, dtype=np.float32)
        self.assertTrue(np.array_equal(_aparar_silencio_modelo(silencio, 10_000), silencio))

    def test_apara_espera_de_cada_sentenca(self):
        taxa = 10_000
        silencio = np.zeros(6_000, dtype=np.int16)
        fala = (6_000 * np.sin(2 * np.pi * 240 * np.arange(4_000) / taxa)).astype(np.int16)
        audio = np.concatenate((silencio, fala, silencio)).tobytes()
        parte = SimpleNamespace(audio_int16_bytes=audio, sample_rate=taxa)
        voz = SimpleNamespace(config=SimpleNamespace(sample_rate=taxa),
                              synthesize=lambda *_args, **_kwargs: (parte, parte))
        with patch('jarvis.falar.preparar_voz', return_value=voz):
            resultado, taxa_saida = _gerar_piper('Duas frases.', ConfiguracaoVoz())
        self.assertEqual(taxa_saida, taxa)
        self.assertLess(len(resultado) / taxa, 1.5)

    def test_configuracao_validada(self):
        with self.assertRaises(ValueError):
            ConfiguracaoVoz(speed=2.0)
        with self.assertRaises(ValueError):
            ConfiguracaoVoz(pitch=8.0)

    def test_pitch_preserva_duracao_e_volume_ajusta_amplitude(self):
        taxa = 24_000
        tempo = np.arange(taxa, dtype=np.float32) / taxa
        audio = 0.1 * np.sin(2 * np.pi * 220 * tempo)
        ajustado = ajustar_audio(audio, taxa, pitch=3.0, volume=0.5)

        self.assertAlmostEqual(len(ajustado) / taxa, 1.0, delta=0.01)
        self.assertLess(float(np.max(np.abs(ajustado))), 0.06)
        self.assertGreater(float(np.max(np.abs(ajustado))), 0.02)

    def test_blocos_reportam_intensidade_e_duracao(self):
        resultado = ResultadoSintese(
            audio=np.full(1_000, 0.25, dtype=np.float32),
            sample_rate=1_000,
            tempo_geracao_s=0.2,
            voice="teste",
            engine="piper",
        )
        blocos = list(blocos_audio(resultado, duracao_bloco_ms=250))

        self.assertEqual(len(blocos), 4)
        self.assertTrue(all(isinstance(bloco, BlocoAudio) for bloco in blocos))
        self.assertAlmostEqual(blocos[0].rms, 0.25, places=5)
        self.assertAlmostEqual(blocos[0].pico, 0.25, places=5)
        self.assertAlmostEqual(sum(bloco.duracao_s for bloco in blocos), 1.0)



if __name__ == "__main__":
    unittest.main()
