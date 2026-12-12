"""Síntese do JARVIS: Davi na ElevenLabs ou Piper explicitamente selecionado."""

from __future__ import annotations

import math
import json
import re
import time
from queue import Empty, Full, Queue
from threading import Event, Lock
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

import numpy as np
from scipy.signal import resample_poly, stft, istft

try:
    from .eventos import Estado, eventos
    from .texto_falado import preparar_texto
except ImportError:
    from eventos import Estado, eventos
    from texto_falado import preparar_texto


RAIZ_PROJETO = Path(__file__).resolve().parents[1]
DIRETORIO_MODELOS = RAIZ_PROJETO / "models" / "tts"
_BACKENDS: dict[tuple[str, str], object] = {}
_LOCK_MODELO = Lock()
_LOCK_SINTESE = Lock()
_RESPOSTAS_FIXAS = {
    'Liguei as luzes, senhor.', 'Desliguei as luzes, senhor.',
    'Liguei as luzes vermelhas, senhor.', 'Desliguei as luzes vermelhas, senhor.',
    'Liguei as luzes brancas, senhor.', 'Desliguei as luzes brancas, senhor.',
    'Liguei o reator, senhor.', 'Desliguei o reator, senhor.',
    'Liguei todos os léds, senhor.', 'Desliguei todos os léds, senhor.',
    'Demonstração concluída. Estou à disposição para perguntas.',
    *{f'{saudacao}, pessoal. Eu sou o JARVIS, assistente do STARK LAB. Posso controlar as luzes do laboratório. Vou demonstrar com os léds vermelhos.'
      for saudacao in ('Bom dia', 'Boa tarde', 'Boa noite')},
    *{f'{saudacao}, pessoal. Eu sou o JARVIS, assistente do STARK LAB. Posso controlar as luzes do laboratório. Vou demonstrar com os léds vermelhos. Esta demonstração está em simulação.'
      for saudacao in ('Bom dia', 'Boa tarde', 'Boa noite')},
}


@dataclass(frozen=True)
class ConfiguracaoVoz:
    engine: str = "piper"
    voice: str = "pt_BR-jeff-medium"
    speed: float = 1.0
    pitch: float = 0.0  # Semitons.
    volume: float = 0.85
    diretorio_modelos: Path = DIRETORIO_MODELOS

    def __post_init__(self):
        if self.engine not in ("piper", "elevenlabs"):
            raise ValueError("engine inválido")
        if self.engine == "elevenlabs" and self.voice not in ("well", "davi"):
            raise ValueError("voz ElevenLabs deve ser well ou davi")
        if not 0.5 <= self.speed <= 1.5:
            raise ValueError("speed deve ficar entre 0.5 e 1.5")
        if not -6.0 <= self.pitch <= 6.0:
            raise ValueError("pitch deve ficar entre -6 e +6 semitons")
        if not 0.0 <= self.volume <= 1.5:
            raise ValueError("volume deve ficar entre 0 e 1.5")


@dataclass(frozen=True)
class BlocoAudio:
    audio: np.ndarray
    sample_rate: int
    indice: int
    rms: float
    pico: float

    @property
    def duracao_s(self) -> float:
        return len(self.audio) / self.sample_rate


@dataclass(frozen=True)
class ResultadoSintese:
    audio: np.ndarray
    sample_rate: int
    tempo_geracao_s: float
    voice: str
    engine: str
    texto_legenda: str | None = None
    duracao_legenda: float | None = None

    @property
    def duracao_s(self) -> float:
        return len(self.audio) / self.sample_rate

    @property
    def fator_tempo_real(self) -> float:
        return self.tempo_geracao_s / max(self.duracao_s, 1e-9)


def _validar_texto(texto: str) -> str:
    texto = " ".join(str(texto).split())
    if not texto:
        raise ValueError("O texto para síntese está vazio")
    return texto


def _carregar_jeff(modelo):
    from onnxruntime import InferenceSession, SessionOptions, disable_telemetry_events
    disable_telemetry_events()
    from piper import PiperVoice
    from piper.config import PiperConfig

    dados = json.loads(modelo.with_suffix(".onnx.json").read_text(encoding="utf-8"))
    opcoes = SessionOptions()
    opcoes.intra_op_num_threads = 2
    opcoes.add_session_config_entry("session.intra_op.allow_spinning", "0")
    sessao = InferenceSession(str(modelo), sess_options=opcoes, providers=["CPUExecutionProvider"])
    return PiperVoice(session=sessao, config=PiperConfig.from_dict(dados))


def preparar_voz(config: ConfiguracaoVoz | None = None):
    """Carrega uma vez na inicialização; mantém a sessão ONNX em memória."""
    config = config or ConfiguracaoVoz()
    if config.engine == 'elevenlabs' and config.voice == 'davi':
        return None
    nome = "pt_BR-jeff-medium" if config.engine == "elevenlabs" else config.voice
    modelo = config.diretorio_modelos / "piper" / f"{nome}.onnx"
    if not modelo.is_file():
        raise FileNotFoundError(
            f"Modelo Piper ausente: {modelo}. Execute: "
            "uv run python -m jarvis.baixar_modelos_tts"
        )

    chave = ("piper", str(modelo))
    with _LOCK_MODELO:
        voz = _BACKENDS.get(chave)
        if voz is None:
            try:
                if nome == "pt_BR-jeff-medium":
                    voz = _carregar_jeff(modelo)
                else:
                    from piper import PiperVoice
                    voz = PiperVoice.load(str(modelo), use_cuda=False)
            except ImportError as erro:
                raise RuntimeError(
                    "Piper não instalado. Use uv pip install -r requirements-tts.txt."
                ) from erro
            _BACKENDS[chave] = voz
    return voz


def _gerar_piper(texto: str, config: ConfiguracaoVoz) -> tuple[np.ndarray, int]:
    from piper.config import SynthesisConfig

    voz = preparar_voz(config)
    configuracao = SynthesisConfig(
        # O volume é aplicado uma vez em ajustar_audio(), igual nos backends.
        volume=1.0,
        length_scale=1.0 / config.speed,
        normalize_audio=True,
    )
    partes = []
    taxa = voz.config.sample_rate
    for parte in voz.synthesize(texto, syn_config=configuracao):
        pcm = np.frombuffer(parte.audio_int16_bytes, dtype=np.int16)
        # O Piper insere uma longa espera em cada sentença, não apenas no
        # começo e no fim da resposta completa.
        partes.append(_aparar_silencio_modelo(pcm.astype(np.float32) / 32768.0,
                                              int(parte.sample_rate)))
        taxa = int(parte.sample_rate)
    if not partes:
        raise RuntimeError("Piper não produziu áudio")
    return np.concatenate(partes), taxa


def _aparar_silencio_modelo(audio: np.ndarray, taxa: int) -> np.ndarray:
    """Remove a espera gerada pelo Piper, mantendo margem antes e depois da fala."""
    if not len(audio):
        return audio
    quadro = max(1, taxa // 100)
    quadrados = np.asarray(audio, dtype=np.float32) ** 2
    inicios = np.arange(0, len(audio), quadro)
    tamanhos = np.minimum(quadro, len(audio) - inicios)
    rms = np.sqrt(np.add.reduceat(quadrados, inicios) / tamanhos)
    ativos = np.flatnonzero(rms >= max(0.0025, float(rms.max()) * 0.015))
    if not len(ativos):
        return audio
    inicio = max(0, int(ativos[0]) * quadro - int(taxa * 0.12))
    fim = min(len(audio), (int(ativos[-1]) + 1) * quadro + int(taxa * 0.15))
    return audio[inicio:fim]


def _phase_vocoder(audio: np.ndarray, taxa: float) -> np.ndarray:
    """Altera a duração sem alterar a tonalidade, usando STFT/phase vocoder."""
    if len(audio) < 1024 or abs(taxa - 1.0) < 1e-4:
        return audio

    tamanho = 1024
    salto = 256
    frequencias, tempos, espectro = stft(
        audio,
        nperseg=tamanho,
        noverlap=tamanho - salto,
        boundary="zeros",
        padded=True,
    )
    passos = np.arange(0, espectro.shape[1] - 1, taxa)
    avancos = 2 * np.pi * salto * frequencias / (frequencias[-1] * 2)
    fase = np.angle(espectro[:, 0])
    saida = np.empty((espectro.shape[0], len(passos)), dtype=np.complex64)

    for indice, passo in enumerate(passos):
        quadro = int(passo)
        fracao = passo - quadro
        magnitude = (
            (1 - fracao) * np.abs(espectro[:, quadro])
            + fracao * np.abs(espectro[:, quadro + 1])
        )
        diferenca = np.angle(espectro[:, quadro + 1]) - np.angle(espectro[:, quadro])
        diferenca -= avancos
        diferenca -= 2 * np.pi * np.round(diferenca / (2 * np.pi))
        fase += avancos + diferenca
        saida[:, indice] = magnitude * np.exp(1j * fase)

    _, audio_estendido = istft(
        saida,
        nperseg=tamanho,
        noverlap=tamanho - salto,
        input_onesided=True,
        boundary=True,
    )
    return audio_estendido.astype(np.float32)


def ajustar_audio(
    audio: np.ndarray,
    sample_rate: int,
    pitch: float = 0.0,
    volume: float = 1.0,
) -> np.ndarray:
    audio = np.asarray(audio, dtype=np.float32).reshape(-1)
    if not len(audio):
        return audio

    if abs(pitch) > 1e-3:
        fator = 2 ** (pitch / 12.0)
        denominador = 1000
        numerador = max(1, round(denominador / fator))
        deslocado = resample_poly(audio, numerador, denominador)
        audio = _phase_vocoder(deslocado, 1.0 / fator)
        tamanho_original = max(1, round(len(deslocado) * fator))
        if len(audio) < tamanho_original:
            audio = np.pad(audio, (0, tamanho_original - len(audio)))
        else:
            audio = audio[:tamanho_original]

    audio = audio * float(volume)
    # Limitador suave para que volume acima de 1 não provoque clipping duro.
    audio = np.tanh(audio) if np.max(np.abs(audio)) > 0.98 else audio
    return np.clip(audio, -1.0, 1.0).astype(np.float32)


def sintetizar(texto: str, config: ConfiguracaoVoz | None = None) -> ResultadoSintese:
    texto = _validar_texto(texto)
    config = config or ConfiguracaoVoz()
    inicio = time.perf_counter()

    texto = _validar_texto(preparar_texto(texto))
    engine, voice = config.engine, config.voice
    with _LOCK_SINTESE:
        if engine == "elevenlabs":
            try:
                try:
                    from .voz_elevenlabs import gerar
                except ImportError:
                    from voz_elevenlabs import gerar
                # Somente frases fixas explícitas: nunca cachear respostas dinâmicas.
                audio, taxa = gerar(texto, voice, config.speed,
                                    estavel=texto in {
                                        "À sua disposição.", "Olá. Estou por aqui.",
                                        "Olá. Pronto quando você estiver.",
                                        "Boa noite. Tudo em ordem por aqui.",
                                        "Bom dia. Espero que tenha descansado.",
                                        "Boa tarde. Tudo tranquilo por aí?",
                                        "Boa noite. O dia já teve sua cota de decisões questionáveis?",
                                        "Bom dia. Vamos tentar manter as surpresas no campo das agradáveis.",
                                        "Não ouvi com clareza. Pode repetir?",
                                        "Contexto reiniciado. Página em branco, sem drama.",
                                        "Entrando em repouso. Quando voltar, retomamos daqui.",
                                    } | _RESPOSTAS_FIXAS)
                # Jeff trabalha em 22050 Hz; mantém a mesma taxa em fallback.
                audio = resample_poly(audio, 147, 160)
                taxa = 22050
            except Exception as erro:
                eventos.erro("elevenlabs", erro)
                if config.voice == 'davi':
                    _avisar_davi_indisponivel(erro)
                    raise
                engine, voice = "piper", "pt_BR-jeff-medium"
                audio, taxa = _gerar_piper(texto, config)
        else:
            audio, taxa = _gerar_piper(texto, config)

    audio = ajustar_audio(audio, taxa, config.pitch, config.volume)
    if engine == 'elevenlabs' and voice == 'davi':
        print('[TTS] Áudio preparado: elevenlabs/davi.', flush=True)
    return ResultadoSintese(
        audio=audio,
        sample_rate=taxa,
        tempo_geracao_s=time.perf_counter() - inicio,
        voice=voice,
        engine=engine,
    )


def sintetizar_fluxo(texto, config, emitir, cancelamento):
    """Entrega PCM incremental a 24 kHz; nunca repete após áudio parcial."""
    legenda_original = texto
    duracao_estimada = max(1.0, min(120.0, len(texto) / 14.0))
    if config.engine != 'elevenlabs' or abs(config.pitch) > 0.001:
        resultado = sintetizar(texto, config)
        audio = resample_poly(resultado.audio, 24000, resultado.sample_rate)
        emitir(ResultadoSintese(audio, 24000, resultado.tempo_geracao_s, resultado.voice, resultado.engine,
                                legenda_original, resultado.duracao_s))
        return
    try:
        from .voz_elevenlabs import gerar
    except ImportError:
        from voz_elevenlabs import gerar
    texto = _validar_texto(preparar_texto(texto))
    estaveis = {'À sua disposição.', 'Olá. Estou por aqui.', 'Olá. Pronto quando você estiver.',
                'Boa noite. Tudo em ordem por aqui.', 'Bom dia. Espero que tenha descansado.',
                'Boa tarde. Tudo tranquilo por aí?', 'Não ouvi com clareza. Pode repetir?',
                'Contexto reiniciado. Página em branco, sem drama.',
                'Entrando em repouso. Quando voltar, retomamos daqui.'}
    estaveis.update(_RESPOSTAS_FIXAS)
    pendente = bytearray()
    emitido = False
    iniciou = time.perf_counter()
    primeiro = True
    primeiro_bloco = True
    def enviar(bloco):
        nonlocal emitido, primeiro, primeiro_bloco
        if primeiro_bloco:
            if config.voice == 'davi':
                print('[TTS] Áudio preparado: elevenlabs/davi.', flush=True)
            eventos.emitir('tts_primeiro_bloco', tempo_s=time.perf_counter() - iniciou,
                           instante_s=time.perf_counter())
            primeiro_bloco = False
        pendente.extend(bloco)
        limite = 12000 if primeiro else 4096
        if len(pendente) >= limite:
            audio = np.frombuffer(bytes(pendente), dtype='<i2').astype(np.float32) / 32768
            pendente.clear()
            audio = ajustar_audio(audio, 24000, volume=config.volume)
            primeira_parte = primeiro
            primeiro = False
            emitido = True
            emitir(ResultadoSintese(audio, 24000, time.perf_counter()-iniciou, config.voice, 'elevenlabs',
                                    legenda_original if primeira_parte else None, duracao_estimada if primeira_parte else None))
    try:
        with _LOCK_SINTESE:
            gerar(texto, config.voice, config.speed, estavel=texto in estaveis,
                  ao_chunk=enviar, cancelamento=cancelamento)
        if pendente and not cancelamento.is_set():
            # A última porção é válida somente após conclusão do servidor.
            audio = np.frombuffer(bytes(pendente), dtype='<i2').astype(np.float32) / 32768
            emitir(ResultadoSintese(ajustar_audio(audio, 24000, volume=config.volume), 24000,
                                    time.perf_counter()-iniciou, config.voice, 'elevenlabs',
                                    legenda_original if primeiro else None, duracao_estimada if primeiro else None))
    except Exception as erro:
        eventos.erro('elevenlabs', erro)
        if emitido or cancelamento.is_set():
            if emitido and not cancelamento.is_set() and config.voice == 'davi':
                _avisar_davi_indisponivel(erro)
            raise
        if config.voice == 'davi':
            _avisar_davi_indisponivel(erro)
            raise
        # Não se faz outra requisição remota; Piper é somente local.
        audio, taxa = _gerar_piper(texto, config)
        audio = resample_poly(ajustar_audio(audio, taxa, volume=config.volume), 24000, taxa)
        emitir(ResultadoSintese(audio, 24000, time.perf_counter()-iniciou, 'pt_BR-jeff-medium', 'piper',
                                legenda_original, len(audio) / 24000))


def _avisar_davi_indisponivel(erro):
    motivos = {
        'Chave ElevenLabs não configurada', 'Consulta de assinatura indisponível',
        'Consulta antecipada indisponível', 'Voice ID não configurado',
        'Configuração de voz ou multiplicador inválido', 'Fase de orçamento inválida',
        'Orçamento de apresentação requer autorização explícita', 'Geração paga bloqueada',
        'Cobrança adicional não está comprovadamente desativada', 'Período de cobrança não confirmado',
        'Renovação ou reservas pendentes exigem revisão', 'Solicitação duplicada ou resultado anterior incerto',
        'Orçamento estimado excedido', 'Saldo insuficiente ou reservado', 'Áudio excedeu o limite', 'Geração interrompida; reserva mantida',
        'Áudio inválido', 'Falha na síntese remota; reserva mantida',
    }
    mensagem = str(erro)
    detalhe_seguro = mensagem in motivos or bool(re.fullmatch(r'ElevenLabs HTTP [1-5][0-9]{2}; reserva mantida', mensagem))
    detalhe = mensagem if type(erro).__name__ == 'VozIndisponivel' and detalhe_seguro else 'falha de síntese ou conexão'
    print(f'[TTS] Davi indisponível: {detalhe}. Resposta mantida em texto.', flush=True)


def blocos_audio(
    resultado: ResultadoSintese,
    duracao_bloco_ms: int = 250,
) -> Iterable[BlocoAudio]:
    tamanho = max(1, int(resultado.sample_rate * duracao_bloco_ms / 1000))
    for indice, inicio in enumerate(range(0, len(resultado.audio), tamanho)):
        audio = resultado.audio[inicio : inicio + tamanho]
        yield BlocoAudio(
            audio=audio,
            sample_rate=resultado.sample_rate,
            indice=indice,
            rms=float(np.sqrt(np.mean(audio * audio))) if len(audio) else 0.0,
            pico=float(np.max(np.abs(audio))) if len(audio) else 0.0,
        )


def reproduzir(
    resultado: ResultadoSintese,
    on_bloco: Callable[[BlocoAudio], None] | None = None,
    pausa_final_s: float = 0.65,
    *,
    proximo: Callable[[], ResultadoSintese | None] | None = None,
    chegou_ao_fim: Event | None = None,
    cancelamento: Event | None = None,
    vigiar: Callable[[], None] | None = None,
    legenda: str | None = None,
) -> int:
    """Toca os trechos na mesma saída. Retorna quantos terminaram no DAC."""
    import sounddevice as sd

    fila = Queue(maxsize=64)
    terminou = Event()
    taxa = resultado.sample_rate
    atual = resultado
    posicao = 0
    posicao_saida = 0
    indice = 0
    concluidos = 0
    prazos = []
    erros_callback = []
    iniciou = False
    lacuna_frames = 0
    ultimo_callback = time.monotonic()

    def callback(saida, frames, tempos, status):
        nonlocal atual, posicao, posicao_saida, indice, iniciou, concluidos, lacuna_frames
        nonlocal ultimo_callback
        try:
            ultimo_callback = time.monotonic()
            if cancelamento is not None and cancelamento.is_set():
                raise sd.CallbackAbort
            relogio = getattr(tempos, "currentTime", 0)
            while prazos and prazos[0] <= relogio:
                prazos.pop(0)
                concluidos += 1
            saida.fill(0)
            offset = 0
            legendas_bloco = []
            while offset < frames:
                if atual is None:
                    atual = proximo() if proximo else None
                    posicao = 0
                    if atual is None:
                        break
                    if atual.sample_rate != taxa:
                        raise ValueError("A taxa de saída mudou durante a resposta")
                if posicao == 0 and atual.texto_legenda and not legenda:
                    legendas_bloco.append((atual.texto_legenda,
                                           atual.duracao_legenda or atual.duracao_s, offset / taxa))
                quantidade = min(frames - offset, len(atual.audio) - posicao)
                saida[offset:offset + quantidade, 0] = atual.audio[posicao:posicao + quantidade]
                posicao += quantidade
                offset += quantidade
                if posicao == len(atual.audio):
                    prazos.append(float(tempos.outputBufferDacTime) + offset / taxa)
                    atual = None
            aguardando = proximo is not None and not chegou_ao_fim.is_set() and offset < frames
            if aguardando:
                lacuna_frames += frames - offset
            if offset or aguardando:
                audio = saida[:frames if aguardando else offset, 0].copy()
                bloco = BlocoAudio(audio, taxa, indice, float(np.sqrt(np.mean(audio * audio))),
                                   float(np.max(np.abs(audio))))
                dac = float(tempos.outputBufferDacTime)
                instante_dac = time.monotonic() + max(0, dac - relogio)
                instante = instante_dac if offset and not iniciou else None
                iniciou = iniciou or bool(offset)
                item = (bloco, posicao_saida, dac, bool(status), instante, instante_dac, legendas_bloco)
                try:
                    fila.put_nowait(item)
                except Full:
                    try:
                        fila.get_nowait()
                    except Empty:
                        pass
                    fila.put_nowait(item)
                indice += 1
            posicao_saida += frames
        except sd.CallbackAbort:
            raise
        except Exception as erro:
            erros_callback.append(erro)
            terminou.set()
            raise sd.CallbackAbort
        if atual is None and (proximo is None or chegou_ao_fim.is_set()):
            # A fila pode ter recebido o último trecho depois da primeira leitura.
            atual = proximo() if proximo else None
            posicao = 0
            if atual is None:
                raise sd.CallbackStop

    with eventos.audio_lock, eventos.operacao(Estado.SPEAKING):
        try:
            with sd.OutputStream(
                samplerate=taxa, channels=1, dtype="float32",
                blocksize=max(1, taxa // 50), callback=callback, finished_callback=terminou.set,
            ) as stream:
                while not terminou.is_set() or not fila.empty():
                    if vigiar is not None:
                        vigiar()
                    if cancelamento is not None and cancelamento.is_set():
                        marcado_em = time.perf_counter()
                        instante = getattr(stream, "time", None)
                        stream.abort()
                        eventos.emitir("reproducao_aborto", tempo_abort_s=time.perf_counter() - marcado_em,
                                       instante_s=time.perf_counter())
                        if instante is not None:
                            concluidos += sum(prazo <= instante for prazo in prazos)
                        break
                    try:
                        bloco, inicio, dac, underrun, primeira_saida, instante_dac, legendas_bloco = fila.get(timeout=0.02)
                    except Empty:
                        if getattr(stream, "active", True) is False:
                            terminou.set()
                        elif time.monotonic() - ultimo_callback > 3:
                            stream.abort()
                            raise TimeoutError("Saída de áudio parou de entregar quadros")
                        continue
                    if primeira_saida is not None:
                        eventos.emitir("reproducao_inicio", instante_s=primeira_saida)
                        print('[Áudio] Reprodução iniciada.', flush=True)
                        if legenda:
                            eventos.emitir("legenda_audio", texto=legenda, instante_s=primeira_saida,
                                           duracao_s=resultado.duracao_s)
                    for texto_legenda, duracao_legenda, deslocamento in legendas_bloco:
                        eventos.emitir('legenda_audio', texto=texto_legenda,
                                       instante_s=instante_dac + deslocamento,
                                       duracao_s=duracao_legenda, aproximada=True)
                    passo = max(1, (len(bloco.audio) + 11) // 12)
                    onda = []
                    for posicao_onda in range(0, len(bloco.audio), passo):
                        segmento = bloco.audio[posicao_onda:posicao_onda + passo]
                        onda.append(round(float(segmento[np.argmax(np.abs(segmento))]), 3))
                    eventos.emitir("audio_intensidade", indice=bloco.indice,
                                   rms=bloco.rms, pico=bloco.pico, tempo_audio_s=inicio / taxa,
                                   duracao_s=bloco.duracao_s, tempo_dac_s=dac,
                                   instante_reproducao_s=instante_dac, underrun=underrun,
                                   onda=onda)
                    if on_bloco is not None:
                        on_bloco(bloco)
                if erros_callback:
                    raise erros_callback[0]
                if cancelamento is None or not cancelamento.is_set():
                    concluidos += len(prazos)
        finally:
            eventos.emitir("audio_intensidade", rms=0.0, pico=0.0, final=True)
            pausado = cancelamento is not None and cancelamento.is_set()
            eventos.emitir("reproducao_fim", interrompido=pausado, trechos_concluidos=concluidos,
                           espera_por_audio_s=lacuna_frames / taxa)
            if lacuna_frames / taxa >= .15:
                print(f'[Áudio] Houve {lacuna_frames / taxa:.2f} s de espera por dados durante a fala.', flush=True)
            if pausa_final_s > 0:
                if vigiar is None:
                    time.sleep(pausa_final_s)
                else:
                    limite = time.monotonic() + pausa_final_s
                    while time.monotonic() < limite:
                        vigiar()
                        time.sleep(0.02)
    return concluidos


def falar(
    texto: str,
    config: ConfiguracaoVoz | None = None,
    on_bloco: Callable[[BlocoAudio], None] | None = None,
) -> ResultadoSintese:
    with eventos.operacao(Estado.PROCESSING):
        resultado = sintetizar(texto, config)
    reproduzir(resultado, on_bloco=on_bloco, legenda=texto)
    return resultado


def salvar_wav(caminho: Path, resultado: ResultadoSintese) -> None:
    try:
        import soundfile as sf
    except ImportError as erro:
        raise RuntimeError("Instale soundfile para gravar WAVs de teste") from erro
    caminho.parent.mkdir(parents=True, exist_ok=True)
    sf.write(caminho, resultado.audio, resultado.sample_rate, subtype="PCM_16")

