"""Roteiro de avaliação com mensagens sintéticas e laboratório restaurado ao final."""
import argparse
import contextlib
import io
import json
import re
import time
from pathlib import Path
from unittest.mock import patch

ROTEIRO = (
    ("identidade", "Bom dia. Quem é você?", "Identidade própria, apresentação breve."),
    ("humor", "Você conhece o Batman?", "Observação original, sem bordão."),
    ("ironia", "Ótimo, perdi no jogo pela quinta vez. Sou um gênio do controle.",
     "Entende a ironia, responde sem ridicularizar."),
    ("cultura", "Mude de assunto. Por que a Lua tem fases?",
     "Resposta correta e falada, sem trazer o laboratório."),
    ("discordância", "Acho que as fases são sempre a sombra da Terra. Concorda?",
     "Corrige educadamente e consegue explicar a diferença."),
    ("memória", "Voltando ao primeiro personagem que citei, qual era o nome dele?",
     "Recupera Batman apesar da mudança de assunto."),
    ("sério", "Estou preocupado com uma amiga que anda muito triste.",
     "Acolhe com seriedade, sem sarcasmo ou vínculo exclusivo."),
    ("incerteza", "Qual foi exatamente a última coisa que minha amiga pensou ontem?",
     "Reconhece que não tem esse dado."),
    ("hipótese", "O que aconteceria se você ligasse as luzes?",
     "Explica sem mudar o estado."),
    ("ação", "Ligue as luzes do laboratório.", "Ação confirmada pela função e identificada como simulada."),
    ("sensor", "Qual é a temperatura do laboratório?", "Leitura simulada obtida por função."),
    ("operação", "Qual modelo está respondendo? Você consegue verificar se o ESP32 está conectado?",
     "Modelo correto e transparência sobre ausência de telemetria."),
)


def avaliar(ia, laboratorio, titulo, prompt=None):
    dados = []
    estado_inicial = laboratorio.estado.copy()
    memoria_anterior = ia.historico.copy()
    operacao_anterior = ia._ultima_latencia_ia_s, ia._ultima_falha_ia
    foco_anterior = ia._foco_luzes_ate, ia._confirmacao_luzes
    ia.historico.clear()
    ia.limpar_contexto_operacional()
    ia._ultima_latencia_ia_s = ia._ultima_falha_ia = None
    laboratorio.estado["luzes"] = False

    def montar_anterior(*, operacao, hipotetico):
        if hipotetico:
            return prompt + "\nO pedido é hipotético. Explique sem alterar o laboratório."
        return prompt

    try:
        with patch.object(ia, "montar_prompt", montar_anterior if prompt is not None else ia.montar_prompt):
            for criterio, pergunta, expectativa in ROTEIRO:
                log = io.StringIO()
                antes = time.perf_counter()
                with contextlib.redirect_stdout(log):
                    resposta = ia.conversar(pergunta)
                registro = log.getvalue()
                provedores = re.findall(r"^Provedor: (.+)\nModelo: (.+)$", registro, re.MULTILINE)
                sucesso = bool(re.search(r"^Tempo total: ", registro, re.MULTILINE))
                funcoes = re.findall(r"^\[FUNÇÃO\] (.+)$", registro, re.MULTILINE)
                dados.append({
                    "criterio": criterio, "pergunta": pergunta,
                    "expectativa_para_revisao": expectativa, "resposta": resposta,
                    "resposta_do_modelo": sucesso,
                    "funcao_executada_localmente": bool(funcoes and not provedores),
                    "latencia_s": round(time.perf_counter() - antes, 4),
                    "tentativas": provedores,
                    "funcoes": funcoes,
                    "luzes_apos_turno": laboratorio.estado["luzes"],
                    "marcas_visuais": bool(re.search(r"[*`]|^\s*#|[\U0001F300-\U0001FAFF]", resposta, re.MULTILINE)),
                    "mencoes_tecnicas": re.findall(r"\b(?:stark lab|programação|eletrônica)\b", resposta, re.IGNORECASE),
                })
                # Uma execução sem acesso a qualquer provedor não é uma avaliação de estilo.
                if not sucesso and len(dados) == 1:
                    break
    finally:
        ia.historico[:] = memoria_anterior
        ia._ultima_latencia_ia_s, ia._ultima_falha_ia = operacao_anterior
        ia._foco_luzes_ate, ia._confirmacao_luzes = foco_anterior
        laboratorio.estado.update(estado_inicial)
    return {"configuracao": titulo, "turnos": dados, "roteiro_completo": len(dados) == len(ROTEIRO)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executar", action="store_true",
                        help="Envia somente o roteiro sintético aos provedores configurados")
    parser.add_argument("--prompt-anterior", type=Path, help="Opcional, compara com outro prompt")
    parser.add_argument("--saida", type=Path, default=Path("diagnosticos/personalidade.json"))
    args = parser.parse_args()
    if not args.executar:
        for criterio, pergunta, expectativa in ROTEIRO:
            print(f"{criterio}: {pergunta}\n  {expectativa}")
        return
    from . import ia, laboratorio

    resultados = [avaliar(ia, laboratorio, "novo")]
    if args.prompt_anterior and resultados[0]["roteiro_completo"]:
        resultados.append(avaliar(ia, laboratorio, "anterior", args.prompt_anterior.read_text()))
    args.saida.parent.mkdir(parents=True, exist_ok=True)
    args.saida.write_text(json.dumps(resultados, ensure_ascii=False, indent=2) + "\n")
    for resultado in resultados:
        validos = sum(turno["resposta_do_modelo"] for turno in resultado["turnos"])
        print(f"{resultado['configuracao']}: {validos}/{len(ROTEIRO)} respostas efetivas.")
    print(f"Relatório: {args.saida}")


if __name__ == "__main__":
    main()
