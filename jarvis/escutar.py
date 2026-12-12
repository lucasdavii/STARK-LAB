
import speech_recognition as sr
import time
import sys
import select
from dataclasses import replace
import numpy as np

try:
    from .eventos import Estado, eventos
except ImportError:
    from eventos import Estado, eventos

try:
    from .processamento_audio import (
        ConfiguracaoAudio,
        DetectorFala,
        SegmentadorVoz,
        calcular_rms,
    )
except ImportError:  # Permite executar diretamente: python jarvis/escutar.py
    from processamento_audio import (
        ConfiguracaoAudio,
        DetectorFala,
        SegmentadorVoz,
        calcular_rms,
    )


CONFIG = ConfiguracaoAudio()
TAXA = CONFIG.taxa
FRAME_MS = CONFIG.frame_ms
BLOCO = CONFIG.amostras_frame

reconhecedor = sr.Recognizer()
reconhecedor.operation_timeout = 6

ruido_ambiente = None
detector_fala = None
ultimo_snr_inicio = None


def calcular_volume(audio):
    """Compatibilidade com testes e ferramentas antigas."""
    return calcular_rms(audio)


def calibrar_microfone(stream, detector):
    frames = []

    print("Calibrando ruído ambiente...")
    print("Permaneça em silêncio por 2 segundos.")

    total = int(CONFIG.calibracao_s * 1_000 / FRAME_MS)
    for _ in range(total):
        audio, _ = stream.read(BLOCO)
        frames.append(audio)

    ruido = detector.calibrar(frames)

    print(f"Ruído ambiente: {ruido:.4f}")
    if ruido >= 0.1:
        print('Aviso: ruído muito alto na calibração. Se possível, reinicie e mantenha silêncio durante os 2 segundos iniciais.')
    total_amostras = sum(np.asarray(frame).size for frame in frames)
    saturadas = sum(np.count_nonzero(np.abs(np.asarray(frame, dtype=np.int32)) >= 32700) for frame in frames)
    if total_amostras and saturadas / total_amostras >= .01:
        print('Aviso: entrada do microfone saturada na calibração; reduza o volume de entrada e teste novamente.')

    return ruido


def capturar_audio(*, adaptativo=False, limite_espera_s=None, finalizar_manual=False, max_fala_s=None, fim_manual_obrigatorio=False):
    # O lock só é liberado após fechar o InputStream. A saída usa o mesmo lock.
    with eventos.audio_lock:
        with eventos.operacao(Estado.LISTENING):
            if finalizar_manual or max_fala_s is not None:
                return _capturar_audio(adaptativo=adaptativo, limite_espera_s=limite_espera_s,
                                      finalizar_manual=finalizar_manual, max_fala_s=max_fala_s,
                                      **({'fim_manual_obrigatorio': True} if fim_manual_obrigatorio else {}))
            if adaptativo or limite_espera_s is not None:
                return _capturar_audio(adaptativo=adaptativo, limite_espera_s=limite_espera_s)
            return _capturar_audio()


def _capturar_audio(*, adaptativo=False, limite_espera_s=None, finalizar_manual=False, max_fala_s=None, fim_manual_obrigatorio=False):
    import sounddevice as sd

    try:
        return _ler_microfone(sd, adaptativo, limite_espera_s, finalizar_manual, max_fala_s,
                              **({'fim_manual_obrigatorio': True} if fim_manual_obrigatorio else {}))
    except sd.PortAudioError as erro:
        raise OSError("O microfone não está disponível") from erro


def _enter_finalizar():
    try:
        if sys.stdin.isatty() and select.select([sys.stdin], [], [], 0)[0]:
            return sys.stdin.readline().strip() == ''
    except (OSError, ValueError):
        pass
    return False


def _ler_microfone(sd, adaptativo, limite_espera_s, finalizar_manual=False, max_fala_s=None, fim_manual_obrigatorio=False):
    global ultimo_snr_inicio

    global ruido_ambiente, detector_fala

    if detector_fala is None:
        detector_fala = DetectorFala(CONFIG)

    config = replace(CONFIG, fim_adaptativo=True) if adaptativo else CONFIG
    if max_fala_s is not None:
        if not 3 <= max_fala_s <= 30:
            raise ValueError('Limite de fala deve ficar entre 3 e 30 segundos')
        config = replace(config, tempo_maximo_s=max_fala_s)
    if fim_manual_obrigatorio:
        config = replace(config, fim_adaptativo=False, silencio_fim_ms=int(config.tempo_maximo_s * 1000) + 1000)
    segmentador = SegmentadorVoz(config)
    avisou_overflow = False
    amostras = saturadas = 0

    with sd.InputStream(
        samplerate=TAXA,
        channels=1,
        dtype="int16",
        blocksize=BLOCO
    ) as stream:

        # O detector e o perfil de ruído persistem entre interações.
        if detector_fala.ruido_rms is None:
            ruido_ambiente = calibrar_microfone(
                stream,
                detector_fala,
            )
        else:
            ruido_ambiente = detector_fala.ruido_rms

        print(f"Supressão de ruído: {detector_fala.backend}")
        print(f"Piso de ruído: {ruido_ambiente:.4f}")
        print("Aguardando sua voz...")
        inicio_candidato = None
        abertura = time.monotonic()
        proximo_nivel = abertura

        while True:
            if (limite_espera_s is not None and not segmentador.falando
                    and time.monotonic() - abertura >= limite_espera_s):
                return None

            audio, overflow = stream.read(BLOCO)
            bruto = np.asarray(audio, dtype=np.int32)
            amostras += bruto.size
            saturadas += int(np.count_nonzero(np.abs(bruto) >= 32700))
            if overflow and not avisou_overflow:
                print("Aviso: houve perda de quadros na entrada de áudio.")
                avisou_overflow = True

            analise = detector_fala.processar(
                audio,
                falando=segmentador.falando,
            )
            agora_nivel = time.monotonic()
            if agora_nivel >= proximo_nivel:
                eventos.emitir('microfone_nivel', rms=float(analise.rms))
                proximo_nivel = agora_nivel + .1
            evento = segmentador.adicionar(analise)

            if not segmentador.falando and not segmentador.tem_candidato:
                inicio_candidato = None
            if analise.candidato_inicio and inicio_candidato is None:
                inicio_candidato = time.perf_counter() - FRAME_MS / 1000
            if evento == "inicio":
                ultimo_snr_inicio = analise.snr_db
                eventos.emitir("fala_inicio", deteccao_s=time.perf_counter() - inicio_candidato,
                               snr_db=analise.snr_db)
                print(f"Fala detectada! SNR: {analise.snr_db:.1f} dB")
                if finalizar_manual:
                    print('Ao terminar de falar, pressione Enter para enviar.' if fim_manual_obrigatorio else
                          'Ao terminar de falar, pressione Enter para enviar; ou aguarde a detecção automática.')
            elif evento == "fim":
                eventos.emitir("fala_fim", cauda_s=segmentador.tempo_fim_ms / 1000,
                               motivo=segmentador.motivo_fim)
                if segmentador.motivo_fim == 'limite':
                    print('Gravação encerrada no limite de duração; a frase pode ter sido cortada.')
                break
            if finalizar_manual and _enter_finalizar():
                if segmentador.falando:
                    eventos.emitir('fala_fim', cauda_s=0, motivo='manual')
                    print('Gravação encerrada pelo Enter.')
                    break
                if fim_manual_obrigatorio:
                    print('Nenhuma fala detectada; gravação cancelada.')
                    return None

    if amostras and saturadas / amostras >= .01:
        print(f'Aviso: entrada do microfone saturou em {100*saturadas/amostras:.1f}% das amostras; reduza o volume de entrada.')
    ruido_ambiente = detector_fala.ruido_rms
    return segmentador.obter_audio()


def escutar(alternativas=False, *, adaptativo=False, ativacao=None, limite_espera_s=None,
            motor_stt=None, ao_iniciar_stt=None, finalizar_manual=False, max_fala_s=None, fim_manual_obrigatorio=False):

    global ultimo_snr_inicio
    ultimo_snr_inicio = None

    if finalizar_manual or max_fala_s is not None:
        audio = capturar_audio(adaptativo=adaptativo, limite_espera_s=limite_espera_s,
                               finalizar_manual=finalizar_manual, max_fala_s=max_fala_s,
                               **({'fim_manual_obrigatorio': True} if fim_manual_obrigatorio else {}))
    elif adaptativo or limite_espera_s is not None:
        audio = capturar_audio(adaptativo=adaptativo, limite_espera_s=limite_espera_s)
    else:
        audio = capturar_audio()
    if audio is None:
        return None
    dados = sr.AudioData(
        audio.tobytes(),
        TAXA,
        2
    )
    if ativacao is not None:
        try:
            autorizado = ativacao(dados)
        except Exception as erro:
            eventos.emitir("ativacao_local", autorizada=False, erro=type(erro).__name__)
            print("Falha na ativação local. Áudio mantido no computador.")
            return None
        eventos.emitir("ativacao_local", autorizada=autorizado)
        if not autorizado:
            return None

    if ao_iniciar_stt is not None:
        try:
            ao_iniciar_stt()
        except Exception as erro:
            eventos.erro('preconsulta_saldo', erro)
    print("JARVIS está processando...")
    inicio = time.perf_counter()

    try:

        with eventos.operacao(Estado.PROCESSING):
            resultado = (motor_stt.transcrever(reconhecedor, dados, alternativas=alternativas)
                         if motor_stt is not None else reconhecedor.recognize_google(
                             dados, language="pt-BR", show_all=alternativas))

        print(f"[Reconhecimento] provedor: {getattr(motor_stt, 'ativo', 'google')}; tempo: {time.perf_counter() - inicio:.2f} s")

        if not resultado:
            print("Nenhuma fala compreendida.")
            return None
        if isinstance(resultado, dict):
            resultado['snr_inicio_db'] = ultimo_snr_inicio
        return resultado

    except sr.UnknownValueError:

        print("Nenhuma fala compreendida.")

        return None

    except (sr.RequestError, TimeoutError):

        print("Não consegui transcrever. Confira a conexão e tente de novo.")

        return None
    finally:
        eventos.emitir("transcricao_fim", tempo_s=time.perf_counter() - inicio,
                       provedor=getattr(motor_stt, 'ativo', 'google'))


if __name__ == "__main__":

    try:

        while True:

            print(escutar(alternativas=True))

    except KeyboardInterrupt:

        print("\nReconhecimento encerrado.")
