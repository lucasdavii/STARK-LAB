import json
import re
import unicodedata
from pathlib import Path

ARQUIVO = Path(__file__).with_name("memoria.json")
ARQUIVO_CONTEXTO = Path(__file__).with_name("correcoes_contextuais.json")


def _normalizar_palavra(palavra):
    palavra = unicodedata.normalize("NFD", palavra.lower())
    return "".join(
        caractere for caractere in palavra
        if unicodedata.category(caractere) != "Mn"
    )


def _palavras(texto):
    return [
        (correspondencia.group(), _normalizar_palavra(correspondencia.group()))
        for correspondencia in re.finditer(r"\b[\w]+\b", texto)
    ]


def carregar_correcoes_contextuais():
    if not ARQUIVO_CONTEXTO.exists():
        return {"inicio": {}, "regras": []}

    with ARQUIVO_CONTEXTO.open("r", encoding="utf-8") as arquivo:
        dados = json.load(arquivo)

    # Mantém compatibilidade se o arquivo for editado ou criado parcialmente.
    return {
        "inicio": dados.get("inicio", {}),
        "regras": dados.get("regras", []),
    }


def corrigir_contextualmente(texto):
    palavras = list(re.finditer(r"\b[\w]+\b", texto))
    if not palavras:
        return texto

    correcoes = carregar_correcoes_contextuais()
    substituicoes = []

    for indice, correspondencia in enumerate(palavras):
        palavra = correspondencia.group()
        normalizada = _normalizar_palavra(palavra)
        nova = None

        if indice == 0:
            nova = correcoes["inicio"].get(normalizada)

        if nova is None:
            esquerda = (
                _normalizar_palavra(palavras[indice - 1].group())
                if indice > 0 else "^"
            )
            direita = (
                _normalizar_palavra(palavras[indice + 1].group())
                if indice + 1 < len(palavras) else "$"
            )
            for regra in correcoes["regras"]:
                if (
                    regra.get("errado") == normalizada
                    and regra.get("esquerda") == esquerda
                    and regra.get("direita") == direita
                ):
                    nova = regra.get("correto")
                    break

        if nova:
            substituicoes.append((correspondencia.start(), correspondencia.end(), nova))

    for inicio, fim, nova in reversed(substituicoes):
        texto = texto[:inicio] + nova + texto[fim:]
    return texto


def _aprender_correcao_contextual(texto_errado, texto_correto):
    erradas = _palavras(texto_errado)
    corretas = _palavras(texto_correto)
    if len(erradas) != len(corretas):
        return False

    diferencas = [
        indice for indice, (errada, correta) in enumerate(zip(erradas, corretas))
        if errada[1] != correta[1]
    ]
    if len(diferencas) != 1:
        return False

    indice = diferencas[0]
    palavra_errada = erradas[indice][1]
    palavra_correta = corretas[indice][0]
    correcoes = carregar_correcoes_contextuais()

    # O nome de ativação é corrigido apenas no início da transcrição.
    if indice == 0 and _normalizar_palavra(palavra_correta) == "jarvis":
        correcoes["inicio"][palavra_errada] = "Jarvis"
    else:
        regra = {
            "esquerda": erradas[indice - 1][1] if indice > 0 else "^",
            "errado": palavra_errada,
            "direita": erradas[indice + 1][1]
            if indice + 1 < len(erradas) else "$",
            "correto": palavra_correta,
        }
        correcoes["regras"] = [
            existente for existente in correcoes["regras"]
            if not (
                existente.get("esquerda") == regra["esquerda"]
                and existente.get("errado") == regra["errado"]
                and existente.get("direita") == regra["direita"]
            )
        ]
        correcoes["regras"].append(regra)

    with ARQUIVO_CONTEXTO.open("w", encoding="utf-8") as arquivo:
        json.dump(correcoes, arquivo, ensure_ascii=False, indent=2)
    return True


def carregar_memoria():
    if not ARQUIVO.exists():
        return {}

    with ARQUIVO.open("r", encoding="utf-8") as arquivo:
        return json.load(arquivo)


def aprender(texto_errado, texto_correto):
    memoria = carregar_memoria()

    memoria[texto_errado.lower().strip()] = texto_correto

    with ARQUIVO.open("w", encoding="utf-8") as arquivo:
        json.dump(
            memoria,
            arquivo,
            ensure_ascii=False,
            indent=4
        )

    contextual = _aprender_correcao_contextual(texto_errado, texto_correto)

    print("JARVIS: Aprendizado registrado.")
    if contextual:
        print("JARVIS: Também aprendi uma correção contextual.")


def corrigir(texto):
    memoria = carregar_memoria()

    return memoria.get(
        texto.lower().strip(),
        texto
    )


if __name__ == "__main__":
    errado = input("O que JARVIS entendeu: ")
    correto = input("O que você realmente disse: ")

    aprender(errado, correto)

    print("Resultado corrigido:", corrigir(errado))
