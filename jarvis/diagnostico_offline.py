"""Diagnóstico reproduzível local. Não grava microfone nem usa serviços externos."""
import argparse
from contextlib import redirect_stdout
import importlib.metadata
import io
import json
from pathlib import Path
import resource
import statistics
import subprocess
import sys
import tempfile
import time
import wave


def recursos():
    memoria = {}
    for linha in Path('/proc/meminfo').read_text().splitlines():
        nome, valor = linha.split(':',1)
        if nome in ('MemTotal', 'MemAvailable', 'SwapFree'):
            memoria[nome + '_mib'] = round(int(valor.split()[0])/1024, 1)
    return dict(memoria, pico_rss_mib=round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024, 1),
                cpu_s=round(time.process_time(),3))


def dependencias():
    pacotes = {}
    for nome in ('faster-whisper', 'ctranslate2', 'vosk', 'piper-tts', 'sounddevice', 'webrtcvad-wheels', 'pyserial'):
        try:
            pacotes[nome] = importlib.metadata.version(nome)
        except importlib.metadata.PackageNotFoundError:
            pacotes[nome] = None
    modelos = {}
    try:
        from huggingface_hub import try_to_load_from_cache
    except ImportError:
        modelos = dict(base=False, small=False)
    else:
        for nome in ('base','small'):
            modelos[nome] = all(isinstance(try_to_load_from_cache('Systran/faster-whisper-'+nome, arquivo),str)
                                for arquivo in ('model.bin','config.json','tokenizer.json'))
    from .falar import ConfiguracaoVoz
    return dict(pacotes=pacotes, modelos_whisper_em_cache=modelos,
                voz=ConfiguracaoVoz().voice, recursos=recursos(),
                aviso='Disponibilidade de pacotes/modelos; microfone, saída e ESP32 não são abertos por este diagnóstico.')


def distancia_palavras(referencia, hipotese):
    from .memoria import normalizar
    a,b = normalizar(referencia).split(),normalizar(hipotese).split()
    anterior = list(range(len(b)+1))
    for i, x in enumerate(a,1):
        atual = [i]
        for j,y in enumerate(b,1):
            atual.append(min(atual[-1]+1, anterior[j]+1, anterior[j-1]+(x!=y)))
        anterior = atual
    return anterior[-1], len(a)


def gerar_corpus(pasta):
    import numpy as np
    from .falar import sintetizar
    frases = ['Jarvis ligue as luzes', 'Jarvis desligue as luzes',
              'Qual é a temperatura atual', 'Ajuste o brilho do reator para vinte e cinco por cento',
              'Explique como funciona a programação em Python', 'Conte uma piada sobre tecnologia']
    dados = []
    rng = np.random.default_rng(23)
    for i,texto in enumerate(frases):
        sintese = sintetizar(texto)
        audio,taxa = sintese.audio,sintese.sample_rate
        ruido = rng.normal(0,1,len(audio)).astype('float32')
        # SNR nominal de 10 dB, ruído artificial; não representa uma sala real.
        ruido *= np.sqrt(np.mean(audio**2)) / (10**.5)
        for condicao,sinal in [('limpo',audio), ('ruido_10db',audio+ruido)]:
            sinal = np.concatenate((np.zeros(round(taxa*.6)), sinal, np.zeros(taxa)))
            caminho = Path(pasta)/f'{i}-{condicao}.wav'
            salvar_wav(caminho,sinal,taxa)
            dados.append(dict(wav=str(caminho),referencia=texto,condicao=condicao))
    for condicao,sinal in [('silencio',np.zeros(48000)),('ruido_sem_voz',rng.normal(0,.01,48000))]:
        caminho = Path(pasta)/(condicao+'.wav')
        salvar_wav(caminho,sinal,16000)
        dados.append(dict(wav=str(caminho),referencia='',condicao=condicao))
    Path(pasta,'corpus.json').write_text(json.dumps(dados,ensure_ascii=False))


def salvar_wav(caminho,audio,taxa):
    import numpy as np
    with wave.open(str(caminho),'wb') as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(taxa)
        f.writeframes((np.clip(audio,-1,1)*32767).astype('<i2').tobytes())


def medir_stt(modelo,corpus,threads):
    import speech_recognition as sr
    from .reconhecimento_local import FasterWhisperLocal
    cpu0, inicio = time.process_time(),time.perf_counter()
    if modelo.startswith('vosk:'):
        from vosk import Model, KaldiRecognizer, SetLogLevel
        SetLogLevel(-1)
        modelo_vosk = Model(modelo.removeprefix('vosk:'))
        carga_s = time.perf_counter()-inicio
        def transcrever(audio):
            motor = KaldiRecognizer(modelo_vosk,16000)
            pcm = audio.get_raw_data(convert_rate=16000,convert_width=2)
            trechos = []
            for inicio in range(0,len(pcm),4000):
                if motor.AcceptWaveform(pcm[inicio:inicio+4000]):
                    trechos.append(json.loads(motor.Result()).get('text',''))
            trechos.append(json.loads(motor.FinalResult()).get('text',''))
            return ' '.join(t for t in trechos if t)
    else:
        motor = FasterWhisperLocal(modelo,threads=threads)
        motor.preparar()
        carga_s = motor.tempo_carga_s
        def transcrever(audio):
            return motor.transcrever(audio,alternativas=False) or ''
    testes = []
    for amostra in json.loads(Path(corpus).read_text()):
        with sr.AudioFile(amostra['wav']) as fonte:
            audio = sr.Recognizer().record(fonte)
        antes = time.perf_counter()
        texto = transcrever(audio)
        tempo = time.perf_counter()-antes
        erros,total = distancia_palavras(amostra['referencia'],texto) if amostra['referencia'] is not None else (None,0)
        testes.append(dict(condicao=amostra['condicao'],referencia=amostra['referencia'],transcricao=texto,
                           tempo_s=round(tempo,4),erros=erros,palavras=total))
    agregado = {}
    for condicao in {t['condicao'] for t in testes}:
        grupo = [t for t in testes if t['condicao']==condicao]
        palavras = sum(t['palavras'] for t in grupo)
        agregado[condicao] = dict(wer=round(sum(t['erros'] or 0 for t in grupo)/palavras,4) if palavras else None,
            falsos_textos=sum(bool(t['transcricao']) for t in grupo) if all(t['referencia']=='' for t in grupo) else None,
            mediana_s=round(statistics.median(t['tempo_s'] for t in grupo),4))
    parede = time.perf_counter()-inicio
    cpu = time.process_time()-cpu0
    return dict(modelo=modelo,threads=threads,carga_s=round(carga_s,4),
                parede_s=round(parede,3),cpu_s=round(cpu,3),cpu_percent_um_nucleo=round(cpu/parede*100,1),
                pico_rss_mib=recursos()['pico_rss_mib'],agregado=agregado,testes=testes)


def medir_conversa():
    from . import ia, laboratorio
    from .contingencia import GerenciadorContingencia
    from .eventos import eventos
    ia.configurar_memoria(persistente=False)
    ia.configurar_inteligencia_offline(GerenciadorContingencia(eventos,offline=True))
    laboratorio.configurar('VIRTUAL',proativo=False)
    roteiro = ['Boa noite','Como você está','Conte uma piada','Explique PWM','continue',
               'Explique Python','Quem ganhou o jogo ontem?','ligue as luzes','desligue',
               'Qual a temperatura atual','e a umidade','ligue as luzes e consulte a temperatura',
               'ajuste o brilho do reator para vinte e cinco por cento',
               'escreva no lcd: STARK LAB','toque um bip','desative a automacao de som']
    resultados = []
    cpu,inicio = time.process_time(),time.perf_counter()
    try:
        for texto in roteiro:
            antes = time.perf_counter()
            with redirect_stdout(io.StringIO()):
                resposta = ia.conversar(texto)
            resultados.append(dict(entrada=texto,resposta=resposta,tempo_ms=round((time.perf_counter()-antes)*1000,3)))
    finally:
        laboratorio.fechar()
        ia.contexto.fechar()
    return dict(turnos=resultados,mediana_ms=statistics.median(t['tempo_ms'] for t in resultados),
                max_ms=max(t['tempo_ms'] for t in resultados),cpu_s=round(time.process_time()-cpu,4),
                parede_s=round(time.perf_counter()-inicio,4),pico_rss_mib=recursos()['pico_rss_mib'])


def medir_residencia(threads=4):
    """Mantém STT e Jeff residentes juntos, sem abrir microfone/alto-falante."""
    from .reconhecimento_local import FasterWhisperLocal
    from .falar import preparar_voz, sintetizar, blocos_audio
    cpu,inicio = time.process_time(),time.perf_counter()
    motor = FasterWhisperLocal('small',threads=threads)
    motor.preparar()
    preparar_voz()
    carga = time.perf_counter()-inicio
    audio = sintetizar('Boa noite. O laboratório virtual está pronto para a apresentação.')
    blocos = list(blocos_audio(audio))
    return dict(carga_conjunta_s=round(carga,4),tts_geracao_s=round(audio.tempo_geracao_s,4),
                audio_s=round(audio.duracao_s,3),blocos=len(blocos),
                rms_max=round(max(b.rms for b in blocos),4),
                pico_rss_mib=recursos()['pico_rss_mib'],cpu_s=round(time.process_time()-cpu,3),
                nota='STT small INT8 e Piper Jeff carregados simultaneamente; saída de áudio não aberta; não inclui HUD separado.')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--saida',type=Path)
    p.add_argument('--benchmark-stt',action='store_true',help='Piper sintético, sem reproduzir áudio, compara base e small')
    p.add_argument('--benchmark-conversa',action='store_true')
    p.add_argument('--benchmark-residencia',action='store_true',help='Mede STT small e Piper Jeff residentes juntos, sem reproduzir')
    p.add_argument('--threads',type=int,default=4)
    p.add_argument('--vosk-modelo',type=Path,help='Inclui modelo Vosk local no comparativo opcional')
    p.add_argument('--gerar-corpus',help=argparse.SUPPRESS)
    p.add_argument('--worker-stt',help=argparse.SUPPRESS)
    p.add_argument('--corpus',help='Manifesto local JSON: wav, referencia (null quando desconhecida), condicao')
    args = p.parse_args()
    if args.gerar_corpus:
        gerar_corpus(args.gerar_corpus)
        return
    if args.worker_stt:
        print(json.dumps(medir_stt(args.worker_stt,args.corpus,args.threads),ensure_ascii=False))
        return
    resultado = {'dependencias':dependencias()}
    if args.benchmark_stt:
        with tempfile.TemporaryDirectory(prefix='stark-stt-') as pasta:
            if not args.corpus:
                subprocess.run([sys.executable,'-m','jarvis.diagnostico_offline','--gerar-corpus',pasta],check=True,timeout=90)
            resultado['stt'] = []
            modelos = ['base','small'] + (['vosk:'+str(args.vosk_modelo)] if args.vosk_modelo else [])
            for modelo in modelos:
                filho = subprocess.run([sys.executable,'-m','jarvis.diagnostico_offline','--worker-stt',modelo,
                    '--corpus',args.corpus or str(Path(pasta,'corpus.json')),'--threads',str(args.threads)],
                    capture_output=True,text=True,check=True,timeout=240)
                resultado['stt'].append(json.loads(filho.stdout))
    if args.benchmark_conversa:
        resultado['conversa'] = medir_conversa()
    if args.benchmark_residencia:
        resultado['residencia'] = medir_residencia(args.threads)
    texto = json.dumps(resultado,ensure_ascii=False,indent=2)
    if args.saida:
        args.saida.parent.mkdir(parents=True,exist_ok=True)
        args.saida.write_text(texto+'\n',encoding='utf-8')
        print(f'Relatório local: {args.saida}')
    else:
        print(texto)


if __name__ == '__main__':
    main()
