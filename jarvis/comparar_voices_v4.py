"""Comparação opcional Davi: sem --executar apenas imprime o plano."""
import argparse
import json
import os
import sqlite3
import time
import wave
from pathlib import Path
import numpy as np
from dotenv import load_dotenv
from .voz_elevenlabs import gerar, consultar_saldo, estimar_consumo, estimar_reserva

FRASE = 'Olá, senhor.'
MODELOS = ('eleven_v4', 'eleven_v4_turbo')

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--executar', action='store_true', help='Autoriza até duas gerações pagas')
    args = parser.parse_args()
    load_dotenv(Path(__file__).resolve().parents[1] / '.env')
    multiplicador = float(os.getenv('ELEVENLABS_CREDIT_MULTIPLIER', '1'))
    plano = {m: {'estimativa': estimar_consumo(FRASE, m, multiplicador), 'reserva': estimar_reserva(FRASE, multiplicador)} for m in MODELOS}
    print(json.dumps({'frase': FRASE, 'modelos': plano, 'reserva_maxima': sum(v['reserva'] for v in plano.values())}, ensure_ascii=False), flush=True)
    if not args.executar:
        return
    banco = Path(os.getenv('ELEVENLABS_STATE_DIR', str(Path.home() / '.cache/stark-lab-voice'))) / 'voice.sqlite3'
    with sqlite3.connect('file:' + str(banco) + '?mode=ro', uri=True) as db:
        total = db.execute("SELECT coalesce(sum(u.estimado),0) FROM uso u JOIN uso_periodo p ON p.uso_id=u.id WHERE p.renovacao=(SELECT valor FROM periodos WHERE chave='renovacao')").fetchone()[0]
    limite = min(300, int(os.getenv('ELEVENLABS_SESSION_LIMIT', '300')))
    if sum(v['reserva'] for v in plano.values()) > 24 or total + sum(v['reserva'] for v in plano.values()) > limite:
        raise SystemExit('Orçamento inicial insuficiente; nenhuma geração iniciada.')
    os.environ.update(ELEVENLABS_ALLOW_PAID='true', ELEVENLABS_SESSION_LIMIT=str(limite), ELEVENLABS_AUDIO_TONE='neutro', ELEVENLABS_STABILITY='0.5', ELEVENLABS_SIMILARITY='0.75')
    antes = consultar_saldo()
    pasta = Path(__file__).resolve().parents[1] / 'diagnosticos' / 'comparacao_v4'
    pasta.mkdir(parents=True, exist_ok=True, mode=0o700)
    resultados = []
    for modelo in MODELOS:
        os.environ['ELEVENLABS_MODEL_ID'] = modelo
        inicio = time.perf_counter()
        audio, taxa = gerar(FRASE, 'davi', 1.0, estavel=True)
        latencia = time.perf_counter() - inicio
        caminho = pasta / (modelo + '.wav')
        with wave.open(str(caminho), 'wb') as saida:
            saida.setnchannels(1); saida.setsampwidth(2); saida.setframerate(taxa)
            saida.writeframes(np.clip(audio * 32768, -32768, 32767).astype('<i2').tobytes())
        resultados.append({'modelo': modelo, 'latencia_s': round(latencia, 3), 'arquivo': str(caminho)})
        print(json.dumps(resultados[-1], ensure_ascii=False), flush=True)
    depois = consultar_saldo()
    print(json.dumps({'saldo_antes': antes['restante_informado'], 'saldo_depois': depois['restante_informado'],
        'diferenca_informada': depois['consumo_informado'] - antes['consumo_informado'],
        'aviso': 'Diferença pode estar atrasada ou incluir outras utilizações; cache pode evitar gerações.'}, ensure_ascii=False))

if __name__ == '__main__':
    main()
