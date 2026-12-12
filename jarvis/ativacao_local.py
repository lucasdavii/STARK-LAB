"""Filtro opcional e local para a frase de ativação Hey Jarvis."""
from pathlib import Path

import numpy as np


class AtivacaoLocal:
    def __init__(self, diretorio):
        from openwakeword.model import Model

        pasta = Path(diretorio)
        modelos = [pasta / arquivo for arquivo in (
            "hey_jarvis_v0.1.onnx", "melspectrogram.onnx", "embedding_model.onnx",
        )]
        if any(not arquivo.is_file() for arquivo in modelos):
            raise FileNotFoundError("Copie os três arquivos ONNX para o diretório de ativação.")
        palavra, espectro, representacao = map(str, modelos)
        self._modelo = Model(
            wakeword_models=[palavra], inference_framework="onnx",
            melspec_model_path=espectro, embedding_model_path=representacao,
        )
        # Experimental; perfis de fala e distâncias requerem validação local.
        self.limiar = 0.25

    def pontuacao(self, dados):
        pcm = np.frombuffer(dados.get_raw_data(convert_rate=16000, convert_width=2), dtype=np.int16)
        # Examina só o começo do turno, incluindo o pré-roll do VAD.
        pcm = np.pad(pcm[:48000], (4800, 2560))
        self._modelo.reset()
        return max(
            max(self._modelo.predict(pcm[i:i+1280]).values(), default=0.0)
            for i in range(0, len(pcm) - 1279, 1280)
        )

    def __call__(self, dados):
        return bool(self.pontuacao(dados) >= self.limiar)
