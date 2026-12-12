"""Gera amostras locais do Jeff em ritmos diferentes, sem reprodução nem rede."""
import argparse
import json
import resource
import time
from pathlib import Path

try:
    from .falar import ConfiguracaoVoz, preparar_voz, salvar_wav, sintetizar
except ImportError:
    from falar import ConfiguracaoVoz, preparar_voz, salvar_wav, sintetizar


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--texto", default=(
        "Boa noite. As luzes do laboratório estão acesas. "
        "Posso consultar a temperatura, se quiser."
    ))
    parser.add_argument("--saida", type=Path, default=Path("diagnosticos/ritmo_jeff"))
    args = parser.parse_args()
    args.saida.mkdir(parents=True, exist_ok=True)

    inicio = time.perf_counter()
    preparar_voz()
    carga = time.perf_counter() - inicio
    amostras = []
    for velocidade in (1.0, 1.1, 1.2):
        config = ConfiguracaoVoz(speed=velocidade)
        resultado = sintetizar(args.texto, config)
        caminho = args.saida / f"jeff_{int(velocidade * 100):03d}.wav"
        salvar_wav(caminho, resultado)
        amostras.append({
            "arquivo": str(caminho),
            "velocidade": velocidade,
            "geracao_s": round(resultado.tempo_geracao_s, 3),
            "audio_s": round(resultado.duracao_s, 3),
            "rtf": round(resultado.fator_tempo_real, 3),
        })
    relatorio = {
        "texto": args.texto,
        "carga_modelo_s": round(carga, 3),
        "pico_rss_mib_processo": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
        "amostras": amostras,
        "observacao": "Sintese local sem microfone, alto-falante, IA ou acesso a rede.",
    }
    caminho = args.saida / "relatorio.json"
    caminho.write_text(json.dumps(relatorio, ensure_ascii=False, indent=2), encoding="utf-8")
    print(caminho)
    for amostra in amostras:
        print(f"{amostra['arquivo']}: {amostra['audio_s']} s de audio em "
              f"{amostra['geracao_s']} s de geracao")


if __name__ == "__main__":
    main()
