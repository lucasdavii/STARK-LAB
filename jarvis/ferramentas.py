
import json
import re
import unicodedata
try:
    from .componentes import ativo as componente_ativo
except ImportError:
    from componentes import ativo as componente_ativo
try:
    from . import laboratorio
    from .eventos import Estado, eventos
except ImportError:
    import laboratorio
    from eventos import Estado, eventos


# Funções que a IA tem autorização para executar
FUNCOES = {
    "ligar_luzes": laboratorio.ligar_luzes,
    "desligar_luzes": laboratorio.desligar_luzes,
    "consultar_temperatura": laboratorio.consultar_temperatura,
    "consultar_umidade": laboratorio.consultar_umidade,
    "consultar_estado": laboratorio.consultar_estado
}


DESCRICOES = {
    "ligar_luzes": (
        "Liga a iluminação geral quando o usuário "
        "solicita claramente essa ação."
    ),

    "desligar_luzes": (
        "Desliga a iluminação geral quando o usuário "
        "solicita claramente essa ação."
    ),

    "consultar_temperatura": (
        "Consulta a temperatura simulada do laboratório."
    ),

    "consultar_umidade": (
        "Consulta a umidade simulada do laboratório."
    ),

    "consultar_estado": (
        "Consulta o estado geral do laboratório, incluindo "
        "iluminação, temperatura e umidade."
    )
}

if not componente_ativo('dht22'):
    for _nome in ('consultar_temperatura', 'consultar_umidade'):
        FUNCOES.pop(_nome, None)
        DESCRICOES.pop(_nome, None)
    DESCRICOES['consultar_estado'] = 'Consulta o estado atual da iluminação do laboratório.'


FERRAMENTAS = []

_ORDENS_LUZ = {
    "ligar_luzes": r"ligue|liga|ligar|acenda|acende|acender|ative|ativa|ativar",
    "desligar_luzes": r"desligue|desliga|desligar|apague|apaga|apagar|desative|desativa|desativar",
}


def _normalizar_comando(mensagem):
    texto = "".join(
        letra for letra in unicodedata.normalize("NFD", mensagem.casefold())
        if not unicodedata.combining(letra)
    )
    texto = re.sub(r"\bpor favor\b,?", " ", texto)
    return re.sub(r"^jarvis[\s,:]+", "", " ".join(texto.split())).strip(" ,")


def _numero_falado(texto):
    texto = texto.strip()
    if texto.isdigit():
        return int(texto)
    unidades = {"zero": 0, "um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3,
                "quatro": 4, "cinco": 5, "seis": 6, "sete": 7, "oito": 8, "nove": 9,
                "dez": 10, "onze": 11, "doze": 12, "treze": 13, "catorze": 14,
                "quatorze": 14, "quinze": 15, "dezesseis": 16, "dezessete": 17,
                "dezoito": 18, "dezenove": 19}
    dezenas = {"vinte": 20, "trinta": 30, "quarenta": 40, "cinquenta": 50,
               "sessenta": 60, "setenta": 70, "oitenta": 80, "noventa": 90}
    if texto in ("cem", "cento"):
        return 100
    partes = [p for p in texto.split() if p != "e"]
    if len(partes) == 1:
        return unidades.get(partes[0], dezenas.get(partes[0]))
    if len(partes) == 2 and partes[0] in dezenas and partes[1] in unidades and unidades[partes[1]] < 10:
        return dezenas[partes[0]] + unidades[partes[1]]
    return None


def comandos_de_iluminacao(mensagem, *, retoma_luzes=False, ordem_unica=False):
    """Reconhece ordens sobre luzes, incluindo retomadas curtas autorizadas."""
    texto = _normalizar_comando(mensagem)
    if re.search(r"\b(?:se|caso|quando|imagine|suponha|exemplo|hipoteticamente)\b|[\"“”]", texto):
        return set()
    if ordem_unica:
        reparo = re.fullmatch(r"eu (?:disse|pedi) (?:pra|para) (?:voce )?(.+)", texto)
        if reparo:
            texto = reparo[1]
    pedido = (r"(?:(?:voce )?(?:pode|poderia|consegue|conseguiria) |"
              r"(?:eu )?quero (?:que (?:voce )?)?|"
              r"(?:eu )?preciso que (?:voce )?)?")
    objeto = r"(?:as? |a minha )?(?:luz|luzes|iluminacao)(?: do laboratorio)?"
    final = r"(?: agora| de novo| novamente)?(?: pra mim| para mim| por gentileza)?[?!.\s]*"
    if ordem_unica:
        partes = [texto]
    else:
        partes = re.split(r"\s+(?:e(?: depois)?|depois|em seguida)\s+|[;.!]+", texto)
    if retoma_luzes:
        for nome, verbos in _ORDENS_LUZ.items():
            if re.fullmatch(
                rf"(?:e )?{pedido}(?:{verbos})(?: elas|-as)?{final}",
                texto,
            ):
                return {nome}
    return {
        nome for nome, verbos in _ORDENS_LUZ.items()
        if any(re.fullmatch(
            rf"\s*{pedido}(?:{verbos}) {objeto}{final}",
            parte,
        ) for parte in partes)
    }


def consulta_iluminacao(mensagem, *, retoma_luzes=False):
    texto = _normalizar_comando(mensagem).rstrip("?!. ")
    if re.fullmatch(
        r"(?:e |como (?:esta|estao) |qual (?:e )?o estado d)(?:a luz|as luzes|a iluminacao)"
        r"|(?:a luz|as luzes|a iluminacao) (?:esta|estao) (?:aces[ao]s?|apagad[ao]s?|ligad[ao]s?|desligad[ao]s?)",
        texto,
    ):
        return True
    return retoma_luzes and bool(re.fullmatch(
        r"(?:e )?(?:agora|elas|deu certo|como ficou|(?:elas )?(?:esta|estao) "
        r"(?:aces[ao]s?|apagad[ao]s?|ligad[ao]s?|desligad[ao]s?)(?: agora)?)",
        texto,
    ))


def pedido_manter_iluminacao(mensagem, *, retoma_luzes=False):
    texto = _normalizar_comando(mensagem)
    if not texto.startswith("nao "):
        return False
    ordem = re.sub(r"^nao (?:precisa )?", "", texto)
    ordem = re.sub(r" ainda(?=[?!.]*$)", "", ordem)
    return bool(comandos_de_iluminacao(
        ordem, retoma_luzes=retoma_luzes, ordem_unica=True,
    ))

for nome, descricao in DESCRICOES.items():

    FERRAMENTAS.append({
        "type": "function",
        "function": {
            "name": nome,
            "description": descricao,
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False
            }
        }
    })


_EXTRAS = {
    "consultar_dispositivo": (laboratorio.consultar_dispositivo, "Consulta um dispositivo pelo identificador.",
                             {"dispositivo": {"type": "string", "enum": list(laboratorio.virtual.disponiveis)}}),
    "consultar_telemetria": (laboratorio.consultar_telemetria, "Diagnóstico, disponibilidade e leituras atuais.", {}),
    "consultar_automacoes": (laboratorio.consultar_automacoes, "Regras automáticas e histórico.", {}),
    "ajustar_brilho": (laboratorio.ajustar_brilho, "Ajusta PWM de um dispositivo.",
                      {"dispositivo": {"enum": ["helmet_eyes", "arc", "lab_lights"], "type": "string"},
                       "brightness": {"type": "integer", "minimum": 0, "maximum": 255}}),
    "variar_brilho": (laboratorio.variar_brilho, "Ajusta o brilho em relação ao valor atual.",
                      {"dispositivo": {"enum": ["helmet_eyes", "arc", "lab_lights"], "type": "string"},
                       "delta": {"type": "integer", "minimum": -255, "maximum": 255}}),
    "escrever_lcd": (laboratorio.escrever_lcd, "Exibe texto no LCD 16×2.",
                     {"texto": {"type": "string", "maxLength": 33}}),
    "alerta_sonoro": (laboratorio.alerta_sonoro, "Emite um alerta curto no áudio do notebook.",
                      {"alerta_ms": {"type": "integer", "minimum": 1, "maximum": 1000}}),
    "configurar_automacao": (laboratorio.configurar_automacao, "Habilita ou desabilita uma regra.",
                            {"regra": {"type": "string", "enum": list(laboratorio.automacoes.regras)},
                             "habilitada": {"type": "boolean"}}),
}

if not componente_ativo('lcd'):
    _EXTRAS.pop('escrever_lcd', None)
_EXTRAS['consultar_dispositivo'][2]['dispositivo']['enum'] = [
    d for d in laboratorio.virtual.disponiveis if componente_ativo(d)]

for nome, (funcao, descricao, propriedades) in _EXTRAS.items():
    FUNCOES[nome] = funcao
    FERRAMENTAS.append({"type": "function", "function": {
        "name": nome, "description": descricao, "parameters": {
            "type": "object", "properties": propriedades,
            "required": list(propriedades), "additionalProperties": False,
        },
    }})


def ordem_dispositivo(mensagem):
    """Reconhece operações completas; valores e alvos vêm do pedido, não do modelo."""
    pedido = _normalizar_comando(mensagem).rstrip("?.! ")
    dispositivos = {"luzes": "helmet_eyes", "iluminacao": "helmet_eyes", "iluminacao geral": "helmet_eyes",
                    "luzes vermelhas": "helmet_eyes", "reator": "arc", "reator arc": "arc",
                    "indicadores": "lab_lights", "indicadores brancos": "lab_lights", "indicadores do pedestal": "lab_lights",
                    "luzes brancas": "lab_lights"}
    match = re.fullmatch(r"(ligue|liga|ligar|ativar|ative|acenda|desligue|desliga|desligar|desative|apague) "
                         r"(?:o |os |as |a )?(reator(?: arc)?|indicadores(?: brancos| do pedestal)?|luzes brancas|luzes vermelhas|iluminacao geral)", pedido)
    if match:
        return "ajustar_brilho", dict(dispositivo=dispositivos[match[2]],
                                     brightness=255 if match[1] in {"ligue", "liga", "ligar", "ativar", "ative", "acenda"} else 0)
    match = re.fullmatch(r"(?:ajuste|defina|mude|coloque|deixe) (?:o brilho|a intensidade) d[oe]s? "
                         r"(reator(?: arc)?|luzes brancas|luzes vermelhas|indicadores(?: do pedestal)?|iluminacao geral|luzes|iluminacao) (?:para|em) "
                         r"([a-z0-9 ]{1,24}?)( por cento|%)?", pedido)
    if match:
        valor = _numero_falado(match[2])
        if valor is not None and 0 <= valor <= (100 if match[3] else 255):
            brilho = round(valor * 255 / 100) if match[3] else valor
            return "ajustar_brilho", dict(dispositivo=dispositivos[match[1]], brightness=brilho)
    match = re.fullmatch(r"(aumente|diminua|reduza) (?:o brilho|a intensidade) d[oe]s? "
                         r"(reator(?: arc)?|luzes brancas|luzes vermelhas|indicadores(?: do pedestal)?|iluminacao geral|luzes|iluminacao)"
                         r"(?: em ([a-z0-9 ]{1,24}?)( por cento|%))?", pedido)
    if match:
        valor = _numero_falado(match[3]) if match[3] else None
        if match[3] and (valor is None or not 0 <= valor <= 100):
            return None
        return "variar_brilho", dict(dispositivo=dispositivos[match[2]],
                                     delta=(round((12.5 if valor is None else valor) * 255 / 100)) *
                                     (1 if match[1] == "aumente" else -1))
    match = re.fullmatch(r"(ative|desative|habilite|desabilite) (?:a )?(iluminacao automatica|automacao de presenca|"
                         r"automacao de temperatura|automacao de som|diagnostico automatico)", pedido)
    if match:
        regra = {"iluminacao automatica": "iluminacao", "automacao de presenca": "presenca",
                 "automacao de temperatura": "temperatura", "automacao de som": "som",
                 "diagnostico automatico": "diagnostico"}
        if regra[match[2]] not in laboratorio.automacoes.regras:
            return None
        return "configurar_automacao", dict(regra=regra[match[2]],
                                           habilitada=match[1] in {"ative", "habilite"})
    match = re.fullmatch(r"(?i)(?:escreva|exiba|mostre) no lcd[: ]+(.{1,33})", mensagem.strip())
    if match and componente_ativo('lcd'):
        return "escrever_lcd", dict(texto=match[1])
    match = re.fullmatch(r"(?:emita|toque) (?:um )?(?:alerta|bip)(?: de ([0-9]{1,4}) (?:ms|milissegundos))?", pedido)
    if match:
        return "alerta_sonoro", dict(alerta_ms=int(match[1] or 200))
    return None


def argumentos_validos(nome, argumentos):
    if nome not in FUNCOES or not isinstance(argumentos, dict):
        return False
    propriedades = _EXTRAS[nome][2] if nome in _EXTRAS else {}
    tipos = {"string": str, "integer": int, "boolean": bool}
    return argumentos.keys() == propriedades.keys() and all(
        type(argumentos[k]) is tipos[spec["type"]] and
        ("enum" not in spec or argumentos[k] in spec["enum"]) and
        ("maxLength" not in spec or len(argumentos[k]) <= spec["maxLength"]) and
        ("minimum" not in spec or spec["minimum"] <= argumentos[k] <= spec["maximum"])
        for k, spec in propriedades.items()
    )


def executar_ferramenta(nome, argumentos, *, origem="manual"):

    if nome not in FUNCOES:
        return {
            "sucesso": False,
            "erro": "Função não autorizada."
        }

    try:
        argumentos = json.loads(argumentos or "{}")

        if not argumentos_validos(nome, argumentos):
            return {
                "sucesso": False,
                "erro": "Argumentos inválidos."
            }

        with eventos.operacao(Estado.EXECUTING, ferramenta=nome):
            if origem == 'rotina' and nome in ('ajustar_brilho','escrever_lcd','ligar_luzes','desligar_luzes'):
                dispositivo, acao, dados = {
                    'ajustar_brilho':(argumentos.get('dispositivo'),'set_brightness',{'brightness':argumentos.get('brightness')}),
                    'escrever_lcd':('lcd','set_text',argumentos),
                    'alerta_sonoro':('buzzer','beep',argumentos),
                    'ligar_luzes':('helmet_eyes','set_brightness',{'brightness':255}),
                    'desligar_luzes':('helmet_eyes','set_brightness',{'brightness':0}),
                }[nome]
                resultado = laboratorio.hardware.operar(dispositivo,acao,dados,'rotina')
            else:
                resultado = FUNCOES[nome](**argumentos)
            if nome.startswith('consultar_') and 'sucesso' not in resultado:
                resultado=dict(resultado,sucesso=True)

        print(f"[FUNÇÃO] {nome}")
        if not argumentos and nome not in _EXTRAS:
            print(f"[RESULTADO] {resultado}")

        return resultado

    except Exception as erro:

        return {
            "sucesso": False,
            "erro": "Operação inválida ou indisponível.",
            "classe": type(erro).__name__
        }
