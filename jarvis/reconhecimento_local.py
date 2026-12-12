"""STT remoto/local com fallback, modelo local carregado sob demanda."""
from pathlib import Path
from threading import RLock
import time
import os

import numpy as np
import speech_recognition as sr

# Vocabulário de apoio, não são instruções nem frases a serem inventadas.
VOCABULARIO_STARK = "JARVIS, STARK LAB, reator ARC, Homem de Ferro, ESP32, DHT22, HC-SR04, LDR, LCD."


class FasterWhisperLocal:
    def __init__(self, modelo="small", *, threads=4, bus=None):
        self.modelo = str(modelo)
        self.threads = max(1, min(8, int(threads)))
        self.bus = bus
        self._motor = None
        self._lock = RLock()
        self.tempo_carga_s = None

    @property
    def carregado(self):
        return self._motor is not None

    def preparar(self):
        with self._lock:
            if self._motor is not None:
                return self
            from faster_whisper import WhisperModel
            inicio = time.perf_counter()
            origem = self.modelo if not Path(self.modelo).exists() else str(Path(self.modelo).resolve())
            self._motor = WhisperModel(origem, device="cpu", compute_type="int8",
                                       cpu_threads=self.threads, local_files_only=True)
            self.tempo_carga_s = time.perf_counter() - inicio
            if self.bus:
                self.bus.emitir("stt_local_carregado", modelo=Path(self.modelo).name,
                                tempo_s=self.tempo_carga_s, threads=self.threads)
            return self

    def transcrever(self, dados, *, alternativas=True):
        self.preparar()
        pcm = np.frombuffer(dados.get_raw_data(convert_rate=16000, convert_width=2), dtype=np.int16)
        audio = pcm.astype(np.float32) / 32768.0
        if not len(audio) or float(np.max(np.abs(audio))) < 1e-5:
            return None
        inicio = time.perf_counter()
        with self._lock:
            segmentos, info = self._motor.transcribe(
                audio, language="pt", task="transcribe", beam_size=3, temperature=0,
                condition_on_previous_text=False, vad_filter=False, initial_prompt=VOCABULARIO_STARK,
            )
            segmentos = list(segmentos)
        aceitos = [s for s in segmentos if s.avg_logprob >= -1.0 and s.no_speech_prob < .65
                   and s.compression_ratio <= 2.4]
        texto = " ".join(s.text.strip() for s in aceitos if s.text.strip()).strip()
        if self.bus:
            self.bus.emitir("stt_local_fim", modelo=Path(self.modelo).name,
                tempo_s=time.perf_counter() - inicio, compreendida=bool(texto),
                logprob=round(min((s.avg_logprob for s in segmentos), default=-99), 3))
        if not texto:
            return None
        resultado = {"alternative": [{"transcript": texto}],
                     "motor": "faster-whisper", "modelo": Path(self.modelo).name,
                     "transcricao_bruta": " ".join(s.text.strip() for s in segmentos if s.text.strip()),
                     "transcricao_incerta": min(s.avg_logprob for s in aceitos) < -.85}
        return resultado if alternativas else texto


class MotorReconhecimento:
    def __init__(self, contingencia, *, preferencia="auto", modelo="small", threads=4, bus=None):
        if preferencia not in ("auto", "google", "groq", "faster-whisper"):
            raise ValueError("Motor STT inválido")
        self.contingencia, self.preferencia, self.bus = contingencia, preferencia, bus
        self.local = FasterWhisperLocal(modelo, threads=threads, bus=bus)
        self.ativo = "aguardando"
        self._cliente_groq = None
        self._chave_groq = None
        if preferencia == "google":
            contingencia.registrar_remoto("stt:google")
        if preferencia in ("auto", "groq"):
            contingencia.registrar_remoto("stt:groq")

    def preparar_local(self):
        try:
            self.local.preparar()
            self.contingencia.dependencia("faster-whisper", True, "CPU INT8; modelo local carregado")
            self.contingencia.sucesso("stt:faster-whisper")
        except (ImportError, OSError, RuntimeError, ValueError) as erro:
            self.contingencia.dependencia("faster-whisper", False, type(erro).__name__)
            self.contingencia.falha("stt:faster-whisper", erro)
            raise

    def _local(self, dados, alternativas):
        if not self.contingencia.pode_tentar("stt:faster-whisper"):
            return None
        try:
            resultado = self.local.transcrever(dados, alternativas=alternativas)
        except (ImportError, OSError, RuntimeError, ValueError) as erro:
            self.contingencia.falha("stt:faster-whisper", erro)
            self.contingencia.dependencia("faster-whisper", False, type(erro).__name__)
            self.ativo = "indisponivel"
            return None
        self.ativo = "faster-whisper"
        self.contingencia.dependencia("faster-whisper", True, "CPU INT8; modelo local carregado")
        self.contingencia.sucesso("stt:faster-whisper")
        return resultado

    def transcrever(self, reconhecedor, dados, *, alternativas=True):
        if self.preferencia in ("auto", "groq"):
            if self.contingencia.pode_tentar("stt:groq", remoto=True):
                try:
                    from openai import OpenAI, APIError
                    chave = os.environ.get("GROQ_API_KEY")
                    if not chave:
                        raise ValueError("Chave Groq não configurada")
                    if self._cliente_groq is None or self._chave_groq != chave:
                        if self._cliente_groq is not None:
                            self._cliente_groq.close()
                        self._cliente_groq = OpenAI(api_key=chave, base_url="https://api.groq.com/openai/v1",
                                                     timeout=8, max_retries=0)
                        self._chave_groq = chave
                    cliente = self._cliente_groq
                    resultado = cliente.audio.transcriptions.create(
                        model="whisper-large-v3-turbo", file=("fala.wav", dados.get_wav_data()),
                        language="pt", response_format="verbose_json", temperature=0,
                        prompt=VOCABULARIO_STARK)
                    self.contingencia.sucesso("stt:groq", remoto=True)
                    self.ativo = "groq"
                    segmentos = getattr(resultado, "segments", None) or []
                    texto = (getattr(resultado, "text", "") or "").strip()
                    bruto = texto
                    if segmentos:
                        aceitos = [s for s in segmentos if getattr(s, "no_speech_prob", 0) < .65
                                   and getattr(s, "avg_logprob", 0) >= -1.0
                                   and getattr(s, "compression_ratio", 0) <= 2.4]
                        texto = " ".join((getattr(s, "text", "") or "").strip() for s in aceitos).strip()
                    if not texto:
                        return None
                    incerta = any(getattr(s, "avg_logprob", 0) < -.85 for s in segmentos)
                    retorno = {"alternative": [{"transcript": texto}], "motor": "groq", "transcricao_bruta": bruto,
                               "modelo": "whisper-large-v3-turbo", "transcricao_incerta": incerta}
                    return retorno if alternativas else texto
                except (APIError, OSError, TimeoutError, ValueError) as erro:
                    self.contingencia.falha("stt:groq", erro)
            return self._local(dados, alternativas)
        usar_remoto = self.preferencia != "faster-whisper" and self.contingencia.pode_tentar(
            "stt:google", remoto=True)
        if usar_remoto:
            try:
                resultado = reconhecedor.recognize_google(dados, language="pt-BR", show_all=alternativas)
                self.contingencia.sucesso("stt:google", remoto=True)
                if resultado:
                    self.ativo = "google"
                    self.contingencia.sucesso("stt:google", remoto=True)
                    return resultado
            except sr.UnknownValueError:
                # O serviço respondeu; o motor local pode compreender melhor a mesma fala.
                self.contingencia.sucesso("stt:google", remoto=True)
            except (sr.RequestError, OSError, TimeoutError) as erro:
                self.contingencia.falha("stt:google", erro)
        return self._local(dados, alternativas)

    def diagnostico(self):
        return {"ativo": self.ativo, "preferencia": self.preferencia,
                "modelo_local": self.local.modelo, "local_carregado": self.local.carregado,
                "tempo_carga_s": self.local.tempo_carga_s}

    def fechar(self):
        if self._cliente_groq is not None:
            self._cliente_groq.close()
            self._cliente_groq = None
            self._chave_groq = None
