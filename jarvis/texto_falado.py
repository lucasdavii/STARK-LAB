"""Segmentação incremental e preparação conservadora do texto para o Jeff."""

import re

_SIGLAS = {"IA": "i a", "CPU": "cê pê u", "USB": "u ésse bê",
           "ESP32": "ésse pê trinta e dois", "LED": "léd", "LEDs": "léds"}
_UNIDADES = {"°C": ("grau Celsius", "graus Celsius"), "%": ("por cento", "por cento"),
             "ms": ("milissegundo", "milissegundos"), "kg": ("quilo", "quilos"),
             "km": ("quilômetro", "quilômetros")}
_ABREVIACOES = {"sr", "sra", "dr", "dra", "prof", "ex", "etc", "aprox"}
_LIMITE = re.compile(r"(?P<ponto>[.!?…]+|[;:])(?:[”\"')]*)(?=\s)")


def preparar_texto(texto):
    # Só operações de apresentação. A conversa e os logs guardam o texto original.
    texto = re.sub(r"\[([^\]\n]+)\]\(https?://[^)]+\)", r"\1", texto)
    texto = re.sub(r"(?m)^\s*(?:#{1,6}\s+|[-•]\s+)", "", texto)
    texto = texto.replace("**", "").replace("`", "")
    texto = re.sub(r"(?<=\d),(?=\d)", " vírgula ", texto)
    texto = re.sub(
        r"(?P<numero>\d+(?: vírgula \d+)?)\s*(?P<unidade>°C|%|ms\b|kg\b|km\b)",
        lambda m: f"{m['numero']} {_UNIDADES[m['unidade']][m['numero'] != '1']}",
        texto,
    )
    texto = re.sub(r"\b(?:IA|CPU|USB|ESP32|LEDs?)\b", lambda m: _SIGLAS[m[0]], texto)
    return " ".join(texto.split())


class SegmentadorTexto:
    def __init__(self):
        self._pendente = ""

    def adicionar(self, fragmento):
        self._pendente += fragmento
        trechos = []
        while self._pendente:
            corte = self._fim_natural()
            if corte is None:
                break
            trechos.append(self._pendente[:corte].strip())
            self._pendente = self._pendente[corte:].lstrip()
        return trechos

    def _fim_natural(self):
        for match in _LIMITE.finditer(self._pendente):
            anterior = self._pendente[:match.start()].split()
            ultima = anterior[-1].casefold() if anterior else ""
            if match["ponto"] == "." and (ultima in _ABREVIACOES or len(ultima) == 1):
                continue
            minimo = 12 if match["ponto"] in (";", ":") else 4
            if len(anterior) >= minimo:
                return match.end()
        return None

    def finalizar(self):
        resto, self._pendente = self._pendente.strip(), ""
        return [resto] if resto else []
