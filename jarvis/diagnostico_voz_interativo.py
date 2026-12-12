"""Diagnóstico manual de voz; não usa ElevenLabs nem controla a ESP32."""
import argparse
import json
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import sounddevice as sd
import speech_recognition as sr
from dotenv import load_dotenv

from . import escutar
from .ativacao_local import AtivacaoLocal
from .contingencia import GerenciadorContingencia
from .eventos import eventos
from .reconhecimento_local import MotorReconhecimento
from .transcricao import extrair_comando_ativacao, selecionar_transcricao


def nivel(device, segundos=3):
    print('Fale normalmente durante 3 segundos; os níveis aparecem em seguida...')
    dados = sd.rec(int(segundos * 16000), samplerate=16000, channels=1,
                   dtype='float32', device=device, blocking=True).reshape(-1)
    for quadro in np.array_split(dados, segundos * 5):
        rms = float(np.sqrt(np.mean(quadro ** 2)))
        print(f"Nível {rms:.4f} " + '█' * min(40, int(rms * 200)))
    return {'rms': float(np.sqrt(np.mean(dados ** 2))),
            'pico': float(np.max(np.abs(dados)))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stt', choices=['auto', 'groq', 'google', 'faster-whisper'], default='auto')
    parser.add_argument('--ativacao-local', help='pasta dos modelos openWakeWord, opcional')
    parser.add_argument('--relatorio', default='diagnosticos/voz_interativo.json')
    args = parser.parse_args()
    load_dotenv(Path(__file__).resolve().parents[1] / '.env')
    print('Microfones disponíveis:')
    for i, d in enumerate(sd.query_devices()):
        if d['max_input_channels']:
            print(f"{i}: {d['name']} (entradas: {d['max_input_channels']})")
    escolhido = input('Número do microfone (Enter = padrão): ').strip()
    device = int(escolhido) if escolhido else None
    if device is not None:
        sd.default.device = (device, sd.default.device[1])
    rel = {'gerado_em': datetime.now().astimezone().isoformat(), 'microfone': device,
           'modo': args.stt, 'turnos': [], 'eco': 'não testado', 'erros': []}
    try:
        rel['nivel'] = nivel(device)
        motor = MotorReconhecimento(GerenciadorContingencia(eventos), preferencia=args.stt)
        ativacao = AtivacaoLocal(args.ativacao_local) if args.ativacao_local else None
        print('Na primeira captura fique em silêncio durante a calibração de 2 segundos.')
        print('Faça uma fala com JARVIS e duas perguntas consecutivas. Enter inicia; vazio na resposta encerra.')
        while input('Enter para testar fala; q para finalizar: ').strip().lower() != 'q':
            inicio = time.perf_counter()
            audio = escutar.capturar_audio(limite_espera_s=12)
            if audio is None:
                print('Nenhuma fala detectada.')
                rel['turnos'].append({'detectada': False})
                continue
            dados = sr.AudioData(audio.tobytes(), escutar.TAXA, 2)
            ativado = ativacao(dados) if ativacao else None
            inicio_stt = time.perf_counter()
            resultado = motor.transcrever(sr.Recognizer(), dados, alternativas=True)
            tempo_stt = time.perf_counter() - inicio_stt
            alternativas = resultado.get('alternative', []) if isinstance(resultado, dict) else []
            texto = alternativas[0].get('transcript', '') if alternativas else ''
            bruto = resultado.get('transcricao_bruta', texto) if isinstance(resultado, dict) else texto
            normalizado = selecionar_transcricao(resultado) if alternativas else ''
            print(f"Provedor: {motor.ativo}; transcrição original: {bruto or '(vazia)'}; {tempo_stt:.2f}s")
            print(f"Texto normalizado: {normalizado or '(vazio)'}")
            print(f"JARVIS no texto: {extrair_comando_ativacao(texto) is not None}; detector local: {ativado}")
            if input('Ouvir a captura para conferir cortes? (s/n): ').strip().lower() == 's':
                sd.play(audio, escutar.TAXA, blocking=True)
            corte = input('O início ou o final foi cortado? (inicio/fim/ambos/nao/nao sei): ').strip()
            rel['turnos'].append({'detectada': True, 'duracao_s': len(audio) / escutar.TAXA,
                'provedor': motor.ativo, 'transcricao_original': bruto, 'texto_normalizado': normalizado, 'stt_s': tempo_stt,
                'total_s': time.perf_counter() - inicio, 'ativacao_local': ativado, 'corte_relato': corte})
        print('Teste manual: --ativacao-manual mantém o microfone fechado até Enter.')
        print('Eco: o fluxo usa lock compartilhado e espera após falar; a ausência de eco real precisa de ensaio com alto-falante.')
        rel['eco'] = input('Ao ensaiar reprodução com Piper, houve autoativação? (sim/nao/nao testado): ').strip()
    except (OSError, ValueError, RuntimeError, ImportError) as erro:
        print('Falha no diagnóstico:', type(erro).__name__)
        rel['erros'].append(type(erro).__name__)
    finally:
        destino = Path(args.relatorio)
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(json.dumps(rel, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print('Relatório local:', destino)


if __name__ == '__main__':
    main()
