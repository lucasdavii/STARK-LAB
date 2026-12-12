"""Recuperação local leve por termos, conceitos e similaridade de caracteres."""
from collections import Counter
from difflib import get_close_matches
import json
import math
from pathlib import Path

try:
    from .memoria import normalizar, termos
except ImportError:
    from memoria import normalizar, termos


def _trigramas(texto):
    texto = " " + normalizar(texto) + " "
    return {texto[i:i + 3] for i in range(max(0, len(texto) - 2))}


def _conceitos(texto):
    resultado = termos(texto)
    # Na memória, Jarvis é removido como vocativo; aqui também é um assunto.
    if 'jarvis' in normalizar(texto).split():
        resultado.add('jarvis')
    return resultado


class BaseConhecimento:
    def __init__(self, caminho=None):
        caminho = Path(caminho or Path(__file__).with_name("conhecimento_offline.json"))
        dados = json.loads(caminho.read_text(encoding="utf-8"))
        if not isinstance(dados, list) or not dados:
            raise ValueError("Base de conhecimento vazia")
        self.itens = []
        documentos = []
        for item in dados:
            if set(item) != {"id", "titulo", "tags", "fatos"} or not item["fatos"]:
                raise ValueError("Item de conhecimento inválido")
            texto = " ".join([item["titulo"], *item["tags"], *item["fatos"]])
            tokens = _conceitos(texto)
            documentos.append(tokens)
            self.itens.append(dict(item, _termos=tokens, _tri=_trigramas(texto),
                                   _titulo_termos=_conceitos(item["titulo"]),
                                   _tags_termos=_conceitos(" ".join(item["tags"]))))
        freq = Counter(t for doc in documentos for t in doc)
        self.idf = {t: math.log(1 + len(documentos) / n) for t, n in freq.items()}

    def buscar(self, consulta, limite=3):
        q = _conceitos(consulta) - set('explique fale conte diga melhor mais funciona pode poderia gostaria saber significa diferencia diferenca entre'.split())
        # Aproxima grafia somente na recuperação de conhecimento; nunca em comandos.
        q = {next(iter(get_close_matches(t, self.idf, n=1, cutoff=.86)), t)
             if len(t) >= 5 and t not in self.idf else t for t in q}
        tri = _trigramas(consulta)
        if not q:
            return []
        resultados = []
        for item in self.itens:
            comuns = q & item["_termos"]
            lexical = sum(self.idf.get(t, 1) for t in comuns) / math.sqrt(max(1, len(item["_termos"])))
            caracteres = len(tri & item["_tri"]) / max(1, len(tri | item["_tri"]))
            titulo = item["_titulo_termos"]
            tags = item["_tags_termos"]
            bonus = 2.5 * len(q & titulo) + 1.3 * len(q & (tags - titulo))
            score = lexical + caracteres * .7 + bonus
            # Exige um conceito do título/tags; palavras genéricas dos fatos não bastam.
            if score >= 1.3 and q & (titulo | tags) and len(q & item['_termos']) / len(q) >= .5:
                resultados.append((score, item))
        saida = []
        for score, item in sorted(resultados, key=lambda x: x[0], reverse=True)[:max(1, min(5, limite))]:
            saida.append({k: item[k] for k in ("id", "titulo", "tags", "fatos")} | {"score": round(score, 3)})
        return saida
