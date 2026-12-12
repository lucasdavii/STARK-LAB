"""Benchmark reproduzível, offline e com dados sintéticos em SQLite temporário."""
import argparse
import gc
import json
import math
from pathlib import Path
import resource
import statistics
import tempfile
import time
import tracemalloc

from .contexto import Contexto, estimar_tokens
from .memoria import BancoMemoria
from .personalidade import montar_prompt


def medidas(valores):
    valores = sorted(valores)
    return dict(media_ms=round(statistics.mean(valores) * 1000, 3),
                p95_ms=round(valores[math.ceil(.95 * len(valores)) - 1] * 1000, 3),
                max_ms=round(max(valores) * 1000, 3))


def medir():
    rss_inicio = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    cpu_inicio, inicio = time.process_time(), time.perf_counter()
    tracemalloc.start()
    with tempfile.TemporaryDirectory(prefix="stark-memoria-") as pasta:
        caminho = Path(pasta) / "benchmark.sqlite3"
        banco = BancoMemoria(caminho)
        contexto = Contexto(banco=banco)
        gravacoes = []
        try:
            exemplos = ["A iluminação padrão é de 60%.", "Decidimos usar acabamento azul no reator.",
                        "Prefiro a voz Jeff em ritmo lento."]
            exemplos.extend(f"Ensaio {i}: bancada experimental utiliza acabamento cobre." for i in range(497))
            for texto in exemplos:
                inicio_op = time.perf_counter()
                banco.guardar(texto)
                gravacoes.append(time.perf_counter() - inicio_op)
            consultas = ["escolha sobre reactor", "lâmpadas habituais", "velocidade do sintetizador", "acabamento da bancada"]
            buscas, montagem = [], []
            tamanho_sem_limite = []
            for i in range(1000):
                pergunta = f"Explique o reator, turno sintético {i}."
                resposta = "O teste usa apenas dados sintéticos do laboratório virtual. " * 12
                contexto.adicionar(pergunta, resposta)
                tamanho_sem_limite.extend([{"role": "user", "content": pergunta},
                                          {"role": "assistant", "content": resposta}])
            estimativa_completa = estimar_tokens(tamanho_sem_limite)
            del tamanho_sem_limite
            gc.collect()
            ram_1000 = tracemalloc.get_traced_memory()[0]
            for i in range(9000):
                contexto.adicionar(f"Explique o reator, turno sintético {i}.", resposta)
            gc.collect()
            ram_10000 = tracemalloc.get_traced_memory()[0]
            # Sem tracemalloc na janela de latência para não distorcer o custo de busca.
            pico_python = tracemalloc.get_traced_memory()[1]
            tracemalloc.stop()
            for i in range(200):
                consulta = consultas[i % len(consultas)]
                inicio_op = time.perf_counter()
                banco.buscar(consulta)
                buscas.append(time.perf_counter() - inicio_op)
                inicio_op = time.perf_counter()
                contexto.contexto_mensagens(montar_prompt(), consulta)
                montagem.append(time.perf_counter() - inicio_op)
            banco_bytes = caminho.stat().st_size
            ids = [r["id"] for r in banco.buscar("lâmpadas")]
        finally:
            contexto.fechar()
        reaberto = BancoMemoria(caminho)
        try:
            persistencia = ids == [r["id"] for r in reaberto.buscar("lâmpadas")]
        finally:
            reaberto.fechar()
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return dict(
        protocolo="SQLite temporário; 500 memórias, 10000 turnos sintéticos, 200 consultas; sem rede/voz/ESP32",
        busca=medidas(buscas), montagem_contexto=medidas(montagem),
        gravacao_com_tracemalloc=medidas(gravacoes),
        contexto_tokens_estimados=contexto.metricas["tokens_estimados"], limite_tokens=contexto.limite_tokens,
        contexto_sem_limite_1000_turnos_estimado=estimativa_completa,
        reducao_estimada_percentual=round(100 * (1 - contexto.metricas["tokens_estimados"] / estimativa_completa), 2),
        memorias_recuperadas=contexto.metricas["recuperadas"],
        turnos_em_ram=len(contexto.historico) // 2, resumo_trechos=len(contexto.resumo),
        python_retido_1000_turnos_kib=round(ram_1000 / 1024, 1),
        python_retido_10000_turnos_kib=round(ram_10000 / 1024, 1),
        pico_python_kib=round(pico_python / 1024, 1),
        pico_rss_processo_mib=round(rss / 1024, 2), aumento_pico_rss_mib=round((rss - rss_inicio) / 1024, 2),
        banco_kib=round(banco_bytes / 1024, 1), persistencia_reabertura=persistencia,
        tempo_total_s=round(time.perf_counter() - inicio, 3), cpu_total_s=round(time.process_time() - cpu_inicio, 3),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--saida", type=Path, help="Relatório JSON sem dados pessoais")
    args = parser.parse_args()
    resultado = medir()
    texto = json.dumps(resultado, ensure_ascii=False, indent=2)
    if args.saida:
        args.saida.parent.mkdir(parents=True, exist_ok=True)
        args.saida.write_text(texto + "\n", encoding="utf-8")
    print(texto)


if __name__ == "__main__":
    main()
