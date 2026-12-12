"""Interpretação determinística offline; nunca delega mutações a texto gerado."""
import json
import re
try:
    from .componentes import ativo as componente_ativo
except ImportError:
    from componentes import ativo as componente_ativo

try:
    from .confirmacao_fisica import executar_confirmado
    from .eventos import eventos
    from .ferramentas import comandos_de_iluminacao, executar_ferramenta, ordem_dispositivo, argumentos_validos
    from .memoria import normalizar
except ImportError:
    from confirmacao_fisica import executar_confirmado
    from eventos import eventos
    from ferramentas import comandos_de_iluminacao, executar_ferramenta, ordem_dispositivo, argumentos_validos
    from memoria import normalizar


_INSEGURO = re.compile(r"\b(?:se|caso|quando|imagine|suponha|hipoteticamente|exemplo|diga|fale|não|nao)\b|[\"“”'`;{}]", re.I)


def preparar_comando(texto):
    """Normaliza apenas formas reconhecidas de ordens ao laboratório."""
    # Correção explícita em duas partes: a primeira é negada e nunca executada.
    # Exige separador, objeto conhecido e uma segunda ordem inequívoca.
    partes = re.split(r'\s*(?:,|\bmas\b)\s*', texto, maxsplit=1, flags=re.I)
    if len(partes) == 2 and not re.search(r'["“”\'`;{}]', texto):
        primeira = normalizar(partes[0])
        alvo_negado = re.fullmatch(
            r'nao (?:ligue|liga|ligar|acenda|acende|desligue|desliga|desligar|apague|apaga) '
            r'(?:o |a |os |as )?(?:laboratorio|laboratorios|luz|luzes|iluminacao|led|leds|reator|reator arc|indicadores|luzes vermelhas|luzes brancas)', primeira)
        if alvo_negado and not _INSEGURO.search(partes[1]):
            segunda = preparar_comando(partes[1].strip())
            if interpretar(segunda):
                return segunda
    if _INSEGURO.search(texto):
        return texto
    candidato = normalizar(texto).strip(' ,.!?')
    # A referência ao laboratório virtual só é removida no próprio modo virtual.
    if re.search(r'\b(?:laboratorio|stark lab) virtual\b', candidato):
        try:
            if __package__:
                from . import laboratorio
            else:
                import laboratorio
            if laboratorio.hardware.modo.value == 'VIRTUAL':
                candidato = re.sub(r'\b(laboratorio|stark lab) virtual\b', r'\1', candidato)
        except (AttributeError, ImportError):
            pass
    candidato = re.sub(r'^jarvis[, ]+', '', candidato)
    candidato = re.sub(r'[, ]+jarvis[,.!? ]*$', '', candidato).strip(' ,.!?')
    candidato = re.sub(r'^(?:voce )?(?:pode|poderia|consegue) (?:por favor )?', '', candidato)
    candidato = re.sub(r'^(?:eu )?quero que (?:voce )?', '', candidato)
    candidato = re.sub(r'(?:\s+(?:ja|agora|por favor|para mim))+$', '', candidato).strip()
    candidato = re.sub(r'\s+d[ao] (?:maquete|laboratorio|stark lab)$', '', candidato)
    candidato = re.sub(r'^(?:deixe|deixa) (?:aces[oa]s?|ligad[oa]s?) ', 'ligue ', candidato)
    candidato = re.sub(r'^(?:deixe|deixa) (?:apagad[oa]s?|desligad[oa]s?) ', 'desligue ', candidato)
    m = re.fullmatch(r'(?:deixe|deixa) (.+) (aces[oa]s?|ligad[oa]s?|apagad[oa]s?|desligad[oa]s?)', candidato)
    if m:
        candidato = ('desligue ' if m[2].startswith(('apag', 'deslig')) else 'ligue ') + m[1]
    candidato = re.sub(r'^(acende|acender)\b', 'acenda', candidato)
    candidato = re.sub(r'^(apaga|apagar)\b', 'apague', candidato)
    candidato = re.sub(r'^(ligue|liga|ligar|acenda|apague|desligue|desliga|desligar) (?:so|somente|apenas) ', r'\1 ', candidato)
    candidato = re.sub(r'^(ligue|liga|ligar|acenda|apague|desligue|desliga|desligar) los leds$', r'\1 os leds', candidato)
    candidato = re.sub(r'\b(?:(?:os|as|o|a|um|uma) )?(?:leds?|laetes) branc[oa]s?\b', 'as luzes brancas', candidato)
    candidato = re.sub(r'\b(?:(?:os|as|o|a|um|uma) )?(?:leds?|laetes) vermelh[oa]s?\b', 'as luzes vermelhas', candidato)
    candidato = re.sub(r'\b(?:(?:os|as|o|a) )?(?:leds?|laetes) azu(?:l|is)(?: do reator)?\b', 'o reator arc', candidato)
    candidato = re.sub(r'\b(?:a )?luz branca\b', 'as luzes brancas', candidato)
    candidato = re.sub(r'\b(?:a )?luz vermelha\b', 'as luzes vermelhas', candidato)
    candidato = re.sub(r'\b(?:o )?led do reator\b', 'o reator arc', candidato)
    candidato = re.sub(r'^(ligue|liga|ligar|acenda|apague|desligue|desliga|desligar) (?:os )?brancos$', r'\1 as luzes brancas', candidato)
    candidato = re.sub(r'^(ligue|liga|ligar|acenda|apague|desligue|desliga|desligar) (?:os )?vermelhos$', r'\1 as luzes vermelhas', candidato)
    return candidato if interpretar(candidato) else texto


def _consulta(texto):
    t = normalizar(texto)
    if componente_ativo('dht22') and re.fullmatch(r"(?:qual (?:e )?|consulte |verifique |informe |e )?(?:a )?temperatura(?: atual| agora| do laboratorio)?", t):
        return "consultar_temperatura", {}
    if componente_ativo('dht22') and re.fullmatch(r"(?:qual (?:e )?|consulte |verifique |informe |e )?(?:a )?(?:umidade|humidade)(?: atual| agora| do laboratorio)?", t):
        return "consultar_umidade", {}
    if re.fullmatch(r"(?:como esta|qual e o estado d[oa]|consulte o estado d[oa]) (?:laboratorio|stark lab)|estado geral", t):
        return "consultar_estado", {}
    if re.fullmatch(r"(?:faca |execute |mostre |qual e o )?(?:um )?diagnostico(?: do laboratorio| geral)?|(?:consulte|mostre) a telemetria", t):
        return "consultar_telemetria", {}
    if re.fullmatch(r"(?:quais sao |mostre |consulte )?(?:as )?automacoes(?: ativas| do laboratorio)?", t):
        return "consultar_automacoes", {}
    m = re.fullmatch(r"(?:qual (?:e )?|consulte |verifique |e )?(?:a |o )?(distancia|presenca|luminosidade|intensidade sonora|nivel de som|som)(?: atual| agora| do ambiente| do laboratorio)?", t)
    if m:
        dev = {"distancia": "hc_sr04", "presenca": "hc_sr04", "luminosidade": "ldr",
               "intensidade sonora": "ky", "nivel de som": "ky", "som": "ky"}[m[1]]
        return "consultar_dispositivo", {"dispositivo": dev}
    m = re.fullmatch(r"(?:como esta|qual e o estado d[oe]s?|consulte|verifique) (?:o |os |as |a )?(reator|reator arc|indicadores|indicadores do pedestal|luzes brancas|luzes vermelhas|luzes|iluminacao)", t)
    if m:
        dev = {"reator": "arc", "reator arc": "arc", "indicadores": "lab_lights",
               "indicadores do pedestal": "lab_lights", "luzes brancas": "lab_lights",
               "luzes vermelhas": "helmet_eyes", "luzes": "helmet_eyes", "iluminacao": "helmet_eyes"}[m[1]]
        if not componente_ativo(dev):
            return None
        return "consultar_dispositivo", {"dispositivo": dev}
    return None


def _uma(parte):
    ordem = ordem_dispositivo(parte) or _consulta(parte)
    if ordem:
        return ordem
    luzes = comandos_de_iluminacao(parte, ordem_unica=True)
    if len(luzes) == 1:
        return next(iter(luzes)), {}


def _conceito_luzes(texto):
    """Entende pedidos claros de iluminação; rejeita frases desconhecidas ou condicionais."""
    t = normalizar(texto).strip(' ,.!?')
    if re.search(r'\b(?:nao|nunca|jamais|sem|se|caso|quando|depois|amanha|imagine|suponha|exemplo|como|porque|historia)\b', t):
        return None
    t = re.sub(r'^jarvis[, ]+', '', t)
    t = re.sub(r'[, ]+jarvis$', '', t).strip(' ,.!?')
    t = re.sub(r'^(?:(?:voce )?(?:pode|poderia|consegue|conseguiria)|por favor|eu quero que voce|quero que voce) +', '', t)
    m = re.fullmatch(r'(ligue|liga|ligar|acenda|acende|acender|ative|ativa|ativar|desligue|desliga|desligar|apague|apaga|apagar|desative|desativa|desativar) +(.+)', t)
    if not m:
        return None
    tokens = re.findall(r'[a-z0-9]+', m[2])
    permitidas = {'o','a','os','as','um','uma','de','da','do','das','dos','e','so','somente','apenas',
        'por','favor','pra','para','mim','agora','ja','ai','aqui','la','no','na','todos','todas','tudo',
        'led','leds','laetes','luz','luzes','iluminacao','lampada','lampadas','reator','arc','arco',
        'azul','azuis','branco','branca','brancos','brancas','vermelho','vermelha','vermelhos','vermelhas',
        'indicador','indicadores','pedestal','geral','ambiente','laboratorio','maquete','stark','lab'}
    if not tokens or any(p not in permitidas for p in tokens):
        return None
    palavras = set(tokens)
    branco = bool(palavras & {'branco','branca','brancos','brancas','indicador','indicadores'})
    vermelho = bool(palavras & {'vermelho','vermelha','vermelhos','vermelhas'})
    reator = bool(palavras & {'azul','azuis','reator','arc','arco'})
    if reator and (branco or vermelho) and not re.search(r'\b(?:reator(?: arc)?\s+e|e\s+(?:o\s+)?reator)\b', m[2]):
        return None
    alvos = []
    if vermelho: alvos.append('helmet_eyes')
    if reator: alvos.append('arc')
    if branco: alvos.append('lab_lights')
    if not alvos:
        if palavras & {'tudo','todos','todas','leds','laetes'}:
            alvos = ['helmet_eyes','arc','lab_lights']
        elif palavras & {'luz','luzes','iluminacao','lampada','lampadas','geral'}:
            alvos = ['helmet_eyes']
        else:
            return None
    valor = 0 if m[1] in {'desligue','desliga','desligar','apague','apaga','apagar','desative','desativa','desativar'} else 255
    return [('ajustar_brilho', {'dispositivo': d, 'brightness': valor}) for d in alvos]


def interpretar(mensagem):
    if _INSEGURO.search(mensagem):
        return None
    excecao = re.fullmatch(r'(ligue|liga|ligar|acenda|acende|desligue|desliga|desligar|apague|apaga) '
                           r'(?:tudo|todos os leds|os leds|todas as luzes) '
                           r'(?:menos|exceto|tirando) (?:o |a |os |as )?'
                           r'(reator(?: arc)?|luzes vermelhas|luzes brancas|indicadores)', normalizar(mensagem))
    if excecao:
        omitido = {'reator':'arc', 'reator arc':'arc', 'luzes vermelhas':'helmet_eyes',
                    'luzes brancas':'lab_lights', 'indicadores':'lab_lights'}[excecao[2]]
        brilho = 0 if excecao[1].startswith(('deslig', 'apag')) else 255
        return [('ajustar_brilho', {'dispositivo': dev, 'brightness': brilho})
                for dev in ('helmet_eyes', 'arc', 'lab_lights') if dev != omitido]
    geral = re.fullmatch(r"(ligue|liga|ligar|acenda|desligue|desliga|desligar|apague) (?:todos os leds|os leds|leds|todas as luzes|tudo)[.!? ]*", normalizar(mensagem))
    if geral:
        valor = 255 if geral[1] in ('ligue', 'liga', 'ligar', 'acenda') else 0
        return [('ajustar_brilho', {'dispositivo': dev, 'brightness': valor}) for dev in ('helmet_eyes', 'arc', 'lab_lights')]
    unica = _uma(mensagem)
    if unica:
        return [unica] if argumentos_validos(*unica) else None
    conceito = _conceito_luzes(mensagem)
    if conceito:
        return conceito
    # Divide apenas antes de outro verbo/consulta; preserva números e texto de LCD.
    partes = [p.strip() for p in re.split(
        r"(?:,\s*|\s+(?:e depois|depois|em seguida|e)\s+)(?=(?:lig|deslig|acend|apag|ativ|desativ|ajust|defin|mud|coloqu|deix|aument|dimin|reduz|consult|verifiqu|inform|mostr|exib|escrev|emit|toqu|habilit|desabilit|qual|como)\w*\b)",
        mensagem, flags=re.I) if p.strip()]
    if not partes or len(partes) > 6:
        return None
    operacoes = []
    for parte in partes:
        ordem = _uma(parte)
        if not ordem or not argumentos_validos(*ordem):
            return None
        operacoes.append(ordem)
    unicas = []
    for nome, argumentos in operacoes:
        chave = (nome, json.dumps(argumentos, ensure_ascii=False, sort_keys=True))
        if chave not in {(n, a) for n, a, _ in unicas}:
            unicas.append((chave[0], chave[1], argumentos))
    return [(nome, argumentos) for nome, _, argumentos in unicas]


def _prefixo(resultado):
    return "Na simulação, " if resultado.get("simulado") else ""


def _descrever(nome, resultado):
    if resultado.get("pendente"):
        return "O comando foi enviado e aguarda confirmação do ESP32."
    if resultado.get("sucesso") is False:
        return "Não consegui concluir: " + resultado.get("erro", "dispositivo indisponível") + "."
    p = _prefixo(resultado)
    if nome in ("ligar_luzes", "desligar_luzes"):
        return f"{p}as luzes foram {resultado['luzes']}."
    if nome == "consultar_temperatura":
        if resultado.get('temperatura') is None:
            return "A leitura de temperatura está indisponível."
        return f"{p}a temperatura é {resultado['temperatura']} graus Celsius."
    if nome == "consultar_umidade":
        if resultado.get('umidade') is None:
            return "A leitura de umidade está indisponível."
        return f"{p}a umidade é {resultado['umidade']} por cento."
    if nome == "consultar_estado":
        luzes = "acesas" if resultado.get("luzes") else "apagadas" if resultado.get("luzes") is False else "indisponíveis"
        if not componente_ativo('dht22'):
            if resultado.get('luzes') is None:
                return f"{p}a iluminação está indisponível."
            return f"{p}as luzes estão {luzes}."
        temp, umid = resultado.get('temperatura'), resultado.get('umidade')
        origens = resultado.get('origens', {})
        origem = (" Origens: iluminação " + origens.get('luzes','desconhecida') +
                  "; sensores " + origens.get('dht22','desconhecida') + ".") if origens else ""
        return (f"{p}as luzes estão {luzes}. " +
                (f"Temperatura: {temp} graus. " if temp is not None else "Temperatura indisponível. ") +
                (f"Umidade: {umid} por cento." if umid is not None else "Umidade indisponível.") + origem)
    if nome == "consultar_dispositivo":
        leituras = resultado.get("leituras", {})
        valores = [f"{campo}: {dado.get('valor')} {dado.get('unidade') or ''}" for campo, dado in leituras.items() if dado.get("valido")]
        return p + ("; ".join(valores) + "." if valores else "o dispositivo não tem uma leitura válida agora.")
    if nome == "consultar_telemetria":
        dispositivos = resultado.get("dispositivos", {})
        indisponiveis = [d["nome"] for d in dispositivos.values() if not d["disponivel"]]
        modo = resultado.get("modo", "desconhecido")
        return f"Modo {modo}. " + ("Indisponíveis: " + ", ".join(indisponiveis) + "." if indisponiveis else "Todos os dispositivos registrados estão disponíveis.")
    if nome == "consultar_automacoes":
        regras = resultado.get("regras", {})
        ativas = [r["nome"] for r in regras.values() if r.get("habilitada")]
        return "Automações habilitadas: " + (", ".join(ativas) if ativas else "nenhuma") + "."
    if nome in ("ajustar_brilho", "variar_brilho"):
        if 'brightness' not in resultado:
            return p + 'ajustei o brilho.'
        if resultado.get('confirmado_fisico'):
            valor = resultado.get('brightness')
            if valor in (0, 255):
                alvo = {'helmet_eyes':'as luzes vermelhas', 'arc':'o reator', 'lab_lights':'as luzes brancas'}.get(resultado.get('dispositivo'), 'o dispositivo')
                return f"{'Liguei' if valor else 'Desliguei'} {alvo}, senhor."
            return 'Ajustei o brilho, senhor.'
        return f"{p}brilho ajustado para {resultado['brightness']} de 255."
    if nome == "escrever_lcd":
        return p + "texto atualizado no LCD."
    if nome == "alerta_sonoro":
        return p + "alerta sonoro acionado."
    if nome == "configurar_automacao":
        return f"Automação {resultado['regra']} {'habilitada' if resultado['habilitada'] else 'desabilitada'}."
    return p + "operação concluída."


def executar(mensagem):
    operacoes = interpretar(mensagem)
    if not operacoes:
        return None
    respostas = []
    resultados = []
    todos = (len(operacoes) > 1 and all(nome == 'ajustar_brilho' for nome, _ in operacoes) and
             len({a['brightness'] for _, a in operacoes}) == 1 and
             len({a['dispositivo'] for _, a in operacoes}) == len(operacoes))
    for indice, (nome, argumentos) in enumerate(operacoes):
        print(f'[Intenção] {nome}: {argumentos}', flush=True)
        resultado = executar_confirmado(executar_ferramenta, nome, argumentos, eventos)
        resultados.append(resultado)
        respostas.append(_descrever(nome, resultado))
        if resultado.get("sucesso") is False or (resultado.get("pendente") and not todos):
            if indice + 1 < len(operacoes):
                respostas.append('As demais ações não foram enviadas; peça-as separadamente.')
            break
    if (todos and len(operacoes) == 3 and len(resultados) == 3 and
            all(r.get('confirmado_fisico') for r in resultados)):
        return ('Liguei' if operacoes[0][1]['brightness'] else 'Desliguei') + ' todos os LEDs, senhor.'
    return " ".join(dict.fromkeys(respostas))
