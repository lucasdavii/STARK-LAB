"""Coordena geração, síntese e saída de uma resposta por voz."""
from contextlib import contextmanager
from dataclasses import dataclass, replace
from queue import Empty, Full, Queue
import os
import select
import sys
import termios
import time
import tty
from threading import Event, Semaphore, Thread
import numpy as np

try:
    from .eventos import eventos
    from .falar import reproduzir, sintetizar, sintetizar_fluxo
except ImportError:
    from eventos import eventos
    from falar import reproduzir, sintetizar, sintetizar_fluxo

_PRODUTORES_ATIVOS = Semaphore(2)


@dataclass
class ResultadoVoz:
    trechos_ouvidos: tuple[str, ...]
    interrompido: bool
    falhou: bool

    @property
    def texto_historico(self):
        texto = " ".join(self.trechos_ouvidos)
        if self.interrompido or self.falhou:
            aviso = "[A resposta parou aqui. O restante não foi reproduzido por completo.]"
            return f"{texto} {aviso}".strip()
        return texto


@contextmanager
def tecla_interromper(entrada=None):
    """Lê Espaço só no terminal em primeiro plano, sem deixar cbreak ativo."""
    entrada = sys.stdin if entrada is None else entrada
    if not entrada.isatty():
        yield lambda: False
        return

    fd = entrada.fileno()
    anterior = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        print("[Espaço interrompe a resposta]")
        def pressionou():
            return bool(select.select([fd], [], [], 0)[0] and b" " in os.read(fd, 128))
        yield pressionou
    finally:
        termios.tcsetattr(fd, termios.TCSAFLUSH, anterior)


def tocar_resposta(gerar, configuracao, pressionou=lambda: False, *, pausa_final_s=0.65, cancelamento_externo=None):
    """O produtor envia texto; uma segunda thread prepara até dois trechos à frente."""
    textos = Queue(maxsize=4)
    # Cerca de 10 s em blocos PCM comuns (4096 bytes), com limite de memória.
    # A síntese pode terminar e preparar a frase seguinte enquanto esta toca.
    audios = Queue(maxsize=128)
    cancelar = Event()
    produtor_fim = Event()
    sintese_fim = Event()
    erros = Queue()
    trechos_submetidos = []
    trechos_gerados = []
    interrupcao = None
    inicio = time.perf_counter()
    primeira_sintese = True

    def colocar(fila, item):
        while not cancelar.is_set():
            try:
                fila.put(item, timeout=0.02)
                return
            except Full:
                continue

    def produzir():
        entrou = _PRODUTORES_ATIVOS.acquire(timeout=.25)
        try:
            if not entrou:
                raise TimeoutError("Ainda há respostas de rede encerrando")
            if cancelar.is_set():
                return
            def emitir_texto(trecho):
                trechos_gerados.append(trecho)
                colocar(textos, trecho)
            gerar(emitir_texto, cancelar)
        except Exception as erro:
            erros.put(erro)
        finally:
            if entrou:
                _PRODUTORES_ATIVOS.release()
            produtor_fim.set()

    def sintetizar_fila():
        nonlocal primeira_sintese
        try:
            while not cancelar.is_set():
                try:
                    trecho = textos.get(timeout=0.02)
                except Empty:
                    if produtor_fim.is_set() and textos.empty():
                        break
                    continue
                antes = time.perf_counter()
                if configuracao is not None and configuracao.engine == 'elevenlabs':
                    ultimo = None
                    def parte(audio):
                        nonlocal ultimo, primeira_sintese
                        if primeira_sintese and not cancelar.is_set():
                            eventos.emitir('tts_primeiro_trecho', tempo_s=time.perf_counter() - antes)
                            print(f'[Latência] Primeiro bloco da voz: {time.perf_counter()-inicio:.2f} s após iniciar a resposta.', flush=True)
                            primeira_sintese = False
                        ultimo = audio
                        # Limita também os blocos vindos do cache, que podem
                        # conter a frase inteira em um único array.
                        for posicao in range(0, len(audio.audio), 2048):
                            parte_audio = replace(audio, audio=audio.audio[posicao:posicao + 2048],
                                texto_legenda=audio.texto_legenda if posicao == 0 else None,
                                duracao_legenda=audio.duracao_legenda if posicao == 0 else None)
                            colocar(audios, (None, parte_audio))
                            if cancelar.is_set():
                                break
                    sintetizar_fluxo(trecho, configuracao, parte, cancelar)
                    if ultimo is not None and not cancelar.is_set():
                        # Marca a frase concluída depois do último bloco de áudio,
                        # sem segurar o primeiro bloco enquanto a rede continua.
                        marca = replace(ultimo, audio=np.empty(0, dtype=np.float32),
                                        texto_legenda=None, duracao_legenda=None)
                        colocar(audios, (trecho, marca))
                else:
                    audio = sintetizar(trecho, configuracao)
                    audio = replace(audio, texto_legenda=trecho, duracao_legenda=audio.duracao_s)
                    if primeira_sintese and not cancelar.is_set():
                        eventos.emitir("tts_primeiro_trecho", tempo_s=time.perf_counter() - antes)
                        primeira_sintese = False
                    colocar(audios, (trecho, audio))
        except Exception as erro:
            erros.put(erro)
        finally:
            sintese_fim.set()

    def vigiar():
        nonlocal interrupcao
        if cancelamento_externo is not None and cancelamento_externo.is_set():
            cancelar.set()
            return
        if interrupcao is None and pressionou():
            interrupcao = time.perf_counter()
            cancelar.set()
            eventos.emitir("interrupcao_manual", instante_s=interrupcao)
        if not sintese_fim.is_set() and time.perf_counter() - inicio > 45:
            raise TimeoutError("A produção do áudio excedeu o prazo")

    def tirar_audio():
        try:
            trecho, audio = audios.get_nowait()
        except Empty:
            return None
        trechos_submetidos.append(trecho)
        return audio

    produtores = [Thread(target=produzir, daemon=True), Thread(target=sintetizar_fila, daemon=True)]
    for thread in produtores:
        thread.start()
    concluidos = 0
    falhou = False
    try:
        primeiro = None
        while primeiro is None:
            vigiar()
            if cancelar.is_set():
                break
            primeiro = tirar_audio()
            if primeiro is not None or (sintese_fim.is_set() and audios.empty()):
                break
            if time.perf_counter() - inicio > 22:
                raise TimeoutError("O primeiro áudio excedeu o prazo")
            time.sleep(0.01)
        if primeiro is not None:
            if configuracao is not None and configuracao.engine == 'elevenlabs' and configuracao.voice == 'davi':
                # Dá tempo ao dispositivo de saída de acordar antes da primeira sílaba.
                silencio = np.zeros(round(primeiro.sample_rate * .15), dtype=np.float32)
                primeiro = replace(primeiro, audio=np.concatenate((silencio, primeiro.audio)))
            concluidos = reproduzir(primeiro, pausa_final_s=pausa_final_s, proximo=tirar_audio,
                                    chegou_ao_fim=sintese_fim, cancelamento=cancelar, vigiar=vigiar)
        if not erros.empty() and interrupcao is None:
            raise erros.get_nowait()
    except Exception as erro:
        falhou = True
        estado = eventos.estado
        eventos.erro("fluxo_voz", erro)
        eventos.mudar(estado)
        print("JARVIS: A resposta por voz parou antes do fim.", type(erro).__name__)
        if type(erro).__name__ == 'PortAudioError':
            print('[Áudio] Falha na saída de som. Confira o dispositivo selecionado e se outro programa o está usando.', flush=True)
        if configuracao is not None and configuracao.engine == 'elevenlabs' and trechos_gerados:
            print('JARVIS (texto gerado):', ' '.join(trechos_gerados), flush=True)
    finally:
        cancelar.set()
    return ResultadoVoz(tuple(t for t in trechos_submetidos[:concluidos] if t is not None), interrupcao is not None, falhou)
