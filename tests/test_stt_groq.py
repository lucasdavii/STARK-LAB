import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import speech_recognition as sr
from jarvis.contingencia import GerenciadorContingencia
from jarvis.eventos import GerenciadorEventos
from jarvis.reconhecimento_local import MotorReconhecimento


class TestGroqSTT(unittest.TestCase):
    def setUp(self):
        self.saude = GerenciadorContingencia(GerenciadorEventos())
        self.motor = MotorReconhecimento(self.saude, preferencia="groq")
        self.audio = sr.AudioData(b"\x00\x00" * 1600, 16000, 2)

    @patch.dict("os.environ", {"GROQ_API_KEY": "test-only"})
    @patch("openai.OpenAI")
    def test_auto_prefere_groq_sem_google(self, cliente):
        motor = MotorReconhecimento(self.saude, preferencia="auto")
        cliente.return_value.audio.transcriptions.create.return_value = SimpleNamespace(text="olá", segments=[])
        google = Mock()
        resultado = motor.transcrever(google, self.audio)
        self.assertEqual(resultado['motor'], 'groq')
        self.assertEqual(motor.ativo, 'groq')
        google.recognize_google.assert_not_called()

    @patch.dict("os.environ", {"GROQ_API_KEY": "test-only"})
    @patch("openai.OpenAI")
    def test_cliente_reutilizado_entre_turnos(self, cliente):
        cliente.return_value.audio.transcriptions.create.return_value = SimpleNamespace(text="olá", segments=[])
        self.motor.transcrever(Mock(), self.audio)
        self.motor.transcrever(Mock(), self.audio)
        self.assertEqual(cliente.call_count, 1)
        self.assertEqual(cliente.return_value.audio.transcriptions.create.call_count, 2)
        self.motor.fechar()
        cliente.return_value.close.assert_called_once()

    @patch.dict("os.environ", {"GROQ_API_KEY": "test-only"})
    @patch("openai.OpenAI")
    def test_transcricao_e_parametros(self, cliente):
        segmento = SimpleNamespace(text=" Jarvis ligue as luzes", avg_logprob=-.2,
                                   no_speech_prob=.02, compression_ratio=1.0)
        cliente.return_value.audio.transcriptions.create.return_value = SimpleNamespace(
            text=segmento.text, segments=[segmento])
        resultado = self.motor.transcrever(Mock(), self.audio)
        self.assertEqual(resultado["alternative"][0]["transcript"], "Jarvis ligue as luzes")
        args = cliente.return_value.audio.transcriptions.create.call_args.kwargs
        self.assertEqual(args["model"], "whisper-large-v3-turbo")
        self.assertEqual(args["language"], "pt")
        for termo in ("JARVIS", "STARK LAB", "reator ARC", "Homem de Ferro", "ESP32", "DHT22", "HC-SR04", "LDR", "LCD"):
            self.assertIn(termo, args['prompt'])
        self.assertEqual(resultado['transcricao_bruta'], segmento.text.strip())
        self.assertTrue(args["file"][1].startswith(b"RIFF"))

    @patch("openai.OpenAI")
    def test_offline_nao_envia_audio(self, cliente):
        self.saude.definir_offline(True)
        self.motor._local = Mock(return_value="local")
        self.assertEqual(self.motor.transcrever(Mock(), self.audio), "local")
        cliente.assert_not_called()

    @patch.dict("os.environ", {"GROQ_API_KEY": "test-only"})
    @patch("openai.OpenAI")
    def test_silencio_nao_dispara_fallback(self, cliente):
        cliente.return_value.audio.transcriptions.create.return_value = SimpleNamespace(text="", segments=[])
        self.motor._local = Mock()
        self.assertIsNone(self.motor.transcrever(Mock(), self.audio))
        self.motor._local.assert_not_called()


if __name__ == "__main__":
    unittest.main()
