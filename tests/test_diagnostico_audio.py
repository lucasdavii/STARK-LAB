import unittest

import numpy as np

from jarvis.diagnostico_audio import converter_int16


class TestDiagnosticoAudio(unittest.TestCase):
    def test_converte_estereo_float_para_mono_int16(self):
        audio = np.array([[0.5, 0.5], [-0.5, -0.5]], dtype=np.float32)
        convertido = converter_int16(audio)
        self.assertEqual(convertido.dtype, np.int16)
        self.assertEqual(convertido.shape, (2,))
        self.assertGreater(convertido[0], 16_000)
        self.assertLess(convertido[1], -16_000)

    def test_converte_estereo_int16_sem_saturar(self):
        audio = np.array([[8_000, 4_000], [-8_000, -4_000]], dtype=np.int16)
        convertido = converter_int16(audio)
        self.assertAlmostEqual(int(convertido[0]), 6_000, delta=2)
        self.assertAlmostEqual(int(convertido[1]), -6_000, delta=2)


if __name__ == "__main__":
    unittest.main()

