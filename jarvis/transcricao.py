import re

try:
    from .aprender import corrigir, corrigir_contextualmente
except ImportError:  # Compatibilidade com python jarvis/main.py
    from aprender import corrigir, corrigir_contextualmente


_INICIO_ATIVACAO = re.compile(
    r"^(?:(?P<saudacao>e\s+a[ií]|oi|ol[aá]|ei|hey|bom\s+dia|boa\s+tarde|boa\s+noite)"
    r"[\s,.:!?-]+)?(?P<nome>jarvis|javis|járvis|jervis|chaves|charles|charlie)"
    r"\b[\s,.:!?-]*",
    re.IGNORECASE,
)


def normalizar_termos_stark(texto):
    """Corrige grafias apenas em pedidos diretos ou menções claras ao laboratório."""
    if not texto:
        return texto
    comando = re.sub(r"^(?:(?:oi|olá|ei|hey|bom dia|boa tarde|boa noite)[\s,.:!?-]+)?(?:jarvis|javis|járvis|jervis|chaves|charlie)[\s,.:!?-]+", "", texto, flags=re.I)
    direto = re.match(r"^(?:(?:por favor|pode|consegue)\s+)?(?:lig(?:a|ar|ue)|deslig(?:a|ar|ue)|acend(?:a|er|e)|apag(?:a|ar|ue)|ativ(?:a|ar|e)|desativ(?:a|ar|e)|consult(?:a|ar|e)|verifi(?:ca|car|que)|ajuste|defina|aumente|diminua|reduza|como está|qual é o estado)\b", comando, flags=re.I)
    laboratorio = re.search(r"\b(?:stark\s+lab|laborat[oó]rio|maquete)\b", texto, flags=re.I)
    if not (direto or laboratorio):
        return texto
    texto = re.sub(r"\breator\s+arco\b", "reator ARC", texto, flags=re.I)
    texto = re.sub(r"\besp(?:ê)?\s+trinta\s+e\s+dois\b", "ESP32", texto, flags=re.I)
    return texto


def normalizar_ativacao(texto):
    """Corrige erros recorrentes do ASR no nome de ativação."""
    if not texto:
        return texto

    correspondencia = _INICIO_ATIVACAO.match(texto)
    if not correspondencia:
        return texto

    restante = texto[correspondencia.end("nome"):].lstrip()
    if not restante:
        return "Jarvis"
    separador = restante if restante[0] in ",.:!?-" else f" {restante}"
    return "Jarvis" + separador


def extrair_comando_ativacao(texto, *, preservar_saudacao=False):
    """Retorna o comando após Jarvis, inclusive com saudação inicial.

    Retorna ``None`` se a frase não começar por uma saudação opcional e o
    nome de ativação. Uma string vazia significa que só disseram o nome.
    """
    if not texto:
        return None

    correspondencia = _INICIO_ATIVACAO.match(texto)
    if not correspondencia:
        return None

    comando = texto[correspondencia.end():].strip()
    if not comando and preservar_saudacao:
        return correspondencia.group("saudacao") or ""
    return comando


def pedido_retomada(comando):
    """Reconhece formas completas e truncadas de pedir para voltar."""
    if comando in {
        "voltar",
        "volte",
        "volta",
        "volt",
        "bolt",
        "retc",
        "retornar",
        "retorne",
        "retomar",
        "retome",
        "continuar",
        "continue",
        "continuar conversa",
        "continue a conversa",
        "retomar conversa",
        "retome a conversa",
        "retomar o assunto",
        "retome o assunto",
        "continuar de onde paramos",
        "continue de onde paramos",
        "voltar ao assunto",
        "volte ao assunto",
    }:
        return True

    # O reconhecedor às vezes entrega a palavra incompleta seguida de pontuação
    # ou um pequeno complemento. Limita a tolerância ao comando de retomada.
    return bool(re.fullmatch(r"(?:volt|bolt|retc)(?:\s+agora)?", comando))


def selecionar_transcricao(resultado, retornar_original=False):
    sem_transcricao = (None, None) if retornar_original else None
    if not resultado or not isinstance(resultado, dict):
        return sem_transcricao

    alternativas = resultado.get("alternative", [])
    print("\nAlternativas brutas do reconhecimento (antes das correções):")

    for alternativa in alternativas:
        print("-", alternativa.get("transcript", ""))

    if not alternativas:
        return sem_transcricao

    textos = []

    for alternativa in alternativas:
        texto = alternativa.get("transcript", "")

        if texto:
            original = texto
            texto = corrigir(texto)
            texto = corrigir_contextualmente(texto)
            texto = normalizar_termos_stark(texto)
            textos.append((original, texto))

    # Prefere uma alternativa realmente transcrita como Jarvis.
    for original, texto in textos:
        if re.match(r"^jarvis\b", texto, re.IGNORECASE):
            normalizado = normalizar_ativacao(texto)
            return (normalizado, original) if retornar_original else normalizado

    # Se o ASR não trouxe essa forma, aceita erros conhecidos como Chaves.
    for original, texto in textos:
        if _INICIO_ATIVACAO.match(texto):
            normalizado = normalizar_ativacao(texto)
            return (normalizado, original) if retornar_original else normalizado

    if not textos:
        return sem_transcricao

    original, texto = textos[0]
    return (texto, original) if retornar_original else texto
