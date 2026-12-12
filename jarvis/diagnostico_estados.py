"""Diagnóstico virtual offline. Não abre dispositivos, APIs nem arquivo .env."""
from __future__ import annotations

import argparse
import json
import resource
import time
from pathlib import Path

import numpy as np

from .eventos import Estado, GerenciadorEventos
from .falar import ConfiguracaoVoz, ResultadoSintese, blocos_audio, preparar_voz, sintetizar


def diagnosticar(usar_piper=False):
    bus = GerenciadorEventos()
    fila = bus.assinar(4096)
    medidas = {}
    with bus.operacao(Estado.LISTENING):
        bus.emitir('entrada_simulada')
    with bus.operacao(Estado.PROCESSING):
        if usar_piper:
            config = ConfiguracaoVoz()
            inicio = time.perf_counter()
            primeira = preparar_voz(config)
            medidas['carregamento_s'] = time.perf_counter() - inicio
            medidas['modelo_reutilizado'] = primeira is preparar_voz(config)
            medidas['sinteses'] = []
            for _ in range(2):
                audio = sintetizar('Estou ouvindo, senhor. Como posso ajudar?', config)
                medidas['sinteses'].append({'geracao_s': audio.tempo_geracao_s,
                                           'duracao_s': audio.duracao_s,
                                           'rtf': audio.fator_tempo_real})
            medidas['pico_rss_mb'] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
        else:
            audio = ResultadoSintese(np.full(1000, .2, dtype=np.float32),
                                      1000, 0, 'virtual', 'piper')
        with bus.operacao(Estado.EXECUTING, ferramenta='virtual'):
            bus.emitir('resultado_simulado', sucesso=True)
        with bus.operacao(Estado.SPEAKING):
            for bloco in blocos_audio(audio, 20):
                bus.emitir('audio_intensidade', indice=bloco.indice, rms=bloco.rms,
                           pico=bloco.pico, duracao_s=bloco.duracao_s)
            bus.emitir('audio_intensidade', rms=0, pico=0, final=True)
    try:
        with bus.operacao(Estado.EXECUTING):
            raise RuntimeError('falha virtual de diagnostico')
    except RuntimeError:
        pass
    return {'modo': 'virtual_sem_dispositivos', 'voz_real_sintetizada': usar_piper,
            'reproducao_real_testada': False, 'medidas': medidas,
            'estado_final': bus.estado.value,
            'eventos': [fila.get_nowait().como_dict() for _ in range(fila.qsize())]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sintetizar', action='store_true', help='Mede Piper local; não reproduz áudio')
    parser.add_argument('--saida', type=Path, default=Path('diagnosticos/estados.json'))
    args = parser.parse_args()
    relatorio = diagnosticar(args.sintetizar)
    args.saida.parent.mkdir(parents=True, exist_ok=True)
    args.saida.write_text(json.dumps(relatorio, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(relatorio['medidas'], ensure_ascii=False, indent=2))
    print(f'Relatório virtual: {args.saida}')


if __name__ == '__main__':
    main()
