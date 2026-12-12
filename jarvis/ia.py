import json

import os
import time
import re
from pathlib import Path
import sqlite3
from dotenv import load_dotenv
from openai import (
    OpenAI,
    RateLimitError,
    APITimeoutError,
    APIConnectionError,
    APIStatusError,
    APIError
)

if __package__:
    from .confirmacao_fisica import executar_confirmado
    from .conversa_offline import ConversaOffline
    from .comandos_locais import interpretar as interpretar_local, executar as executar_local, preparar_comando, _descrever as comandos_locais_descrever
    from .contexto import Contexto
    from .memoria import BancoMemoria, normalizar
    from . import laboratorio
    from .eventos import eventos
    from .ferramentas import (
        FERRAMENTAS, comandos_de_iluminacao, consulta_iluminacao,
        executar_ferramenta, ordem_dispositivo, pedido_manter_iluminacao,
    )
    from .personalidade import montar_prompt, responder_saudacao
    from .texto_falado import SegmentadorTexto
    from . import interpretacao_semantica
else:
    from confirmacao_fisica import executar_confirmado
    from conversa_offline import ConversaOffline
    from comandos_locais import interpretar as interpretar_local, executar as executar_local, preparar_comando, _descrever as comandos_locais_descrever
    from contexto import Contexto
    from memoria import BancoMemoria, normalizar
    import laboratorio
    from eventos import eventos
    from ferramentas import (
        FERRAMENTAS, comandos_de_iluminacao, consulta_iluminacao,
        executar_ferramenta, ordem_dispositivo, pedido_manter_iluminacao,
    )
    from personalidade import montar_prompt, responder_saudacao
    from texto_falado import SegmentadorTexto
    import interpretacao_semantica


# Carregamento das chaves
load_dotenv(Path(__file__).resolve().parents[1] / ".env")

PROVEDORES = []

# Configuração da Groq
if os.getenv("GROQ_API_KEY"):

    cliente_groq = OpenAI(
        api_key=os.getenv("GROQ_API_KEY"),
        base_url="https://api.groq.com/openai/v1",
        timeout=5,
        max_retries=0
    )

    PROVEDORES.append({
        "nome": "Groq",
        "cliente": cliente_groq,
        "modelo": "openai/gpt-oss-20b",
        "parametros": {
            "max_completion_tokens": 512,
            "reasoning_effort": "low",
            "extra_body": {
                "reasoning_format": "hidden"
            }
        }
    })

# Configuração da Z.ai
if os.getenv("ZAI_API_KEY"):

    cliente_zai = OpenAI(
        api_key=os.getenv("ZAI_API_KEY"),
        base_url="https://api.z.ai/api/paas/v4/",
        timeout=5,
        max_retries=0
    )

    for modelo in ["glm-4.5-flash", "glm-4.7-flash"]:

        PROVEDORES.append({
            "nome": "Z.ai",
            "cliente": cliente_zai,
            "modelo": modelo,
            "parametros": {
                "max_tokens": 200,
                "extra_body": {
                    "thinking": {
                        "type": "disabled"
                    }
                }
            }
        })

historico = []
contexto = Contexto(historico)
contingencia = None
motor_offline = ConversaOffline()
_ultima_latencia_ia_s = None
_ultima_falha_ia = None
_foco_luzes_ate = 0.0
_confirmacao_luzes = None
_DURACAO_FOCO_LUZES_S = 30


def configurar_inteligencia_offline(gerenciador):
    global contingencia
    contingencia = gerenciador
    for provedor in PROVEDORES:
        gerenciador.registrar_remoto(_servico_provedor(provedor))
        gerenciador.dependencia("ia:" + provedor["nome"], True, provedor["modelo"])
    gerenciador.dependencia("conversa-offline", True, "recuperação textual e composição local")


def _servico_provedor(provedor):
    return f"ia:{provedor['nome']}/{provedor['modelo']}"


def _pode_provedor(provedor):
    return contingencia is None or contingencia.pode_tentar(_servico_provedor(provedor), remoto=True)


def _falha_provedor(provedor, erro, *, sem_internet=False):
    if contingencia is not None:
        contingencia.falha(_servico_provedor(provedor), erro, sem_internet=sem_internet)


def _sucesso_provedor(provedor):
    if contingencia is not None:
        contingencia.sucesso(_servico_provedor(provedor), remoto=True)


def _gerar_offline(mensagem, *, permitir_operacoes=True):
    status = contingencia.status() if contingencia is not None else None
    texto = motor_offline.responder(mensagem, contexto, diagnostico=status,
                                  permitir_operacoes=permitir_operacoes)
    if contingencia is not None:
        contingencia.sucesso("ia:local")
    eventos.emitir("ia_offline", conhecimento=True)
    return texto


def _emitir_offline(mensagem, emitir_trecho, cancelamento):
    if cancelamento.is_set():
        return
    texto = _gerar_offline(mensagem, permitir_operacoes=False)
    segmentador = SegmentadorTexto()
    for trecho in [*segmentador.adicionar(texto), *segmentador.finalizar()]:
        if cancelamento.is_set():
            return
        emitir_trecho(trecho)

_ASSUNTO_OPERACIONAL = re.compile(
    r"\b(?:stark lab|laborat[oó]rio|esp32|dht22|sensores?|telemetria|provedor|"
    r"reator|lcd|buzzer|olhos do capacete|automa[çc][ãa]o|automa[çc][õo]es|diagn[oó]stico|luminosidade|"
    r"qual modelo|modelo (?:atual|em uso)|lat[eê]ncia|demorou|falha recente|"
    r"(?:consulte|verifique) o estado|"
    r"(?:ligasse|desligasse|acendesse|apagasse) as luzes|"
    r"(?:elas?|est[aá]|est[aã]o) (?:aces[ao]s?|apagad[ao]s?|ligad[ao]s?|desligad[ao]s?))\b",
    re.IGNORECASE,
)
_CONSULTA_LOCAL = re.compile(
    r"(?:(?:qual (?:[ée] )?|consulte |verifique |e )?(?:a )?(?:temperatura|umidade)"
    r"(?: (?:atual|agora|aqui))?|quantos graus(?: (?:est[aá]|estamos|faz))?"
    r"|(?:como est[aá]o|e) as luzes)[?!.]*",
    re.IGNORECASE,
)
_RETORNO_OPERACIONAL = re.compile(
    r"\s*(?:e )?(?:agora|elas|eles|mudou|continua(?:m)? igual|deu certo|"
    r"qual (?:[ée] )?o valor|como (?:est[aá]|ficou))\s*[?!.]*\s*",
    re.IGNORECASE,
)
_PAUSA = re.compile(
    r"(?:espere|espera|aguarde|um momento|s[oó] um momento|"
    r"n[aã]o fa[çc]a isso|esque[çc]a (?:essa|esta|a [uú]ltima) pergunta)[.!?\s]*",
    re.IGNORECASE,
)
_REPARO = re.compile(
    r"(?:na verdade|eu quis dizer|n[aã]o era isso|voltando ao assunto anterior)\b",
    re.IGNORECASE,
)
_INTRO_CORRECAO = re.compile(
    r"^(?:(?:na verdade|n[aã]o era isso)(?:\s*[,.:;-]\s*|\s+)|"
    r"eu quis dizer(?:\s+que)?\s*[:,]?\s+)+",
    re.IGNORECASE,
)


def _assunto_operacional(mensagem):
    return bool(
        _ASSUNTO_OPERACIONAL.search(mensagem)
        or _CONSULTA_LOCAL.fullmatch(mensagem.strip())
        or comandos_de_iluminacao(mensagem)
        or ordem_dispositivo(mensagem)
        or re.fullmatch(r"(?:qual (?:é )?a |e a )?(?:distância|presença|intensidade sonora)[?!.]*", mensagem.strip(), re.I)
    )


def _identificar_simulacao(texto, resultados):
    simulado = any(item["resultado"].get("simulado") for item in resultados)
    if simulado and laboratorio.hardware.modo.value == "HYBRID":
        return texto.strip()
    if simulado and not re.search(r"\bsimula(?:ção|do|da|dos|das)\b", texto, re.IGNORECASE):
        return "No laboratório virtual. " + texto.strip()
    return texto.strip()


def _confirmar_iluminacao(texto, mutacoes, resultados):
    if not mutacoes:
        return texto
    executadas = [
        item for item in resultados
        if item["funcao"] in mutacoes and item["resultado"].get("sucesso") is True
    ]
    if {item["funcao"] for item in executadas} == mutacoes:
        return texto
    if executadas:
        estado = executadas[-1]["resultado"]["luzes"]
        return f"No laboratório virtual, as luzes ficaram {estado}. Parte do pedido ficou sem confirmação."
    return "Não consegui confirmar a alteração das luzes no laboratório virtual."


def contexto_operacional(nome, modelo):
    partes = [
        f"Modo {laboratorio.hardware.modo.value}. Consulte as ferramentas para disponibilidade. "
        "Respeite a origem de cada leitura. Comandos pendentes aguardam confirmação.",
        f"Provedor desta tentativa: {nome}, modelo {modelo}.",
    ]
    if _ultima_latencia_ia_s is not None:
        partes.append(f"Último turno de IA concluído em modo síncrono: {_ultima_latencia_ia_s:.2f} s (sem voz).")
    if _ultima_falha_ia:
        origem, instante = _ultima_falha_ia
        idade = time.monotonic() - instante
        partes.append(f"Última falha de IA: {origem}, há {idade:.0f} s; causa não diagnosticada.")
    falha = eventos.ultima_falha
    if falha:
        origem, instante = falha
        partes.append(f"Último erro operacional local em {origem} há {time.monotonic() - instante:.0f} s.")
    return " ".join(partes)


def salvar_historico(mensagem, resposta):
    contexto.adicionar(mensagem, resposta)
    # Prefere o alvo já interpretado à simples presença da palavra "luz".
    plano = interpretar_local(preparar_comando(mensagem))
    if plano:
        alvos = {args['dispositivo'] for nome, args in plano
                 if nome in ('ajustar_brilho', 'variar_brilho') and args.get('dispositivo') in interpretacao_semantica.ALVOS}
        if any(nome in ('ligar_luzes', 'desligar_luzes') for nome, _ in plano):
            alvos.add('helmet_eyes')
        if alvos:
            contexto.foco = alvos
    # Uma menção casual (por exemplo, o reator de um personagem) não define alvo de atuação.
    if len(contexto.foco) == 1 and not (
        ordem_dispositivo(mensagem) or comandos_de_iluminacao(mensagem) or consulta_iluminacao(mensagem)
    ):
        contexto.foco.clear()


def marcar_resposta_interrompida(mensagem, resposta, trecho_ouvido):
    if historico[-2:] == [
        {"role": "user", "content": mensagem},
        {"role": "assistant", "content": resposta},
    ]:
        historico[-1]["content"] = trecho_ouvido


def _dizer_local(mensagem, texto):
    salvar_historico(mensagem, texto)
    print("JARVIS:", texto)
    return texto


def _responder_iluminacao(funcao):
    resultado = executar_confirmado(executar_ferramenta, funcao, {}, eventos) if funcao != 'consultar_estado' else executar_ferramenta(funcao, "{}")
    if funcao == "consultar_estado":
        luzes = resultado.get("luzes")
        if isinstance(luzes, bool):
            estado = "acesas" if luzes else "apagadas"
            prefixo = "No laboratório virtual, as" if resultado.get("simulado") else "As"
            return f"{prefixo} luzes estão {estado}."
        return "Não consegui consultar o estado das luzes."
    if resultado.get("sucesso") is True:
        if resultado.get('confirmado_fisico'):
            return 'Liguei as luzes, senhor.' if funcao == 'ligar_luzes' else 'Desliguei as luzes, senhor.'
        return f"No laboratório virtual, as luzes foram {resultado['luzes']}."
    if resultado.get("pendente"):
        return "Enviei o comando das luzes. A confirmação da placa ainda está pendente."
    return "Não consegui confirmar a alteração das luzes."


def limpar_contexto_operacional():
    global _foco_luzes_ate, _confirmacao_luzes
    _foco_luzes_ate = 0.0
    _confirmacao_luzes = None
    contexto.foco.clear()
    contexto.referencia_pendente = None


def pode_transmitir(mensagem):
    """Ferramentas e confirmações percorrem o caminho síncrono já validado."""
    texto = preparar_comando(mensagem.strip())
    return not (
        interpretar_local(texto)
        or _ordem_negada(mensagem)
        or _laboratorio_sem_alvo(mensagem)
        or interpretacao_semantica.candidato(texto, contexto.foco if contexto.relogio() < contexto.foco_ate else ())
        or
        contexto.comando_memoria(texto)
        or contexto.resolver(texto) != (texto, None)
        or
        _confirmacao_luzes
        or _PAUSA.fullmatch(texto)
        or _REPARO.match(texto)
        or _assunto_operacional(texto)
        or _RETORNO_OPERACIONAL.fullmatch(texto)
        or comandos_de_iluminacao(texto, retoma_luzes=True, ordem_unica=True)
        or consulta_iluminacao(texto, retoma_luzes=True)
        or pedido_manter_iluminacao(texto, retoma_luzes=True)
        or re.fullmatch(r"(?:oi|ol[aá]|ei|hey|e a[ií]|boa noite|boa tarde|bom dia)[.!?\s]*", texto, re.I)
        or re.match(r"^(?:se|e se|imagine|suponha|hipoteticamente)\b", texto, re.I)
    )


def _ordem_negada(mensagem):
    """Reserva frases de negação com ordem física para tratamento local seguro."""
    return bool(re.search(r'\bn[aã]o\b', mensagem, re.I) and re.search(
        r'\b(?:ligue|liga|ligar|acenda|acende|desligue|desliga|desligar|apague|apaga|ativar|desativar)\b', mensagem, re.I))


def _laboratorio_sem_alvo(mensagem):
    return bool(re.fullmatch(r'(?:jarvis )?(?:ligue|liga|ligar|desligue|desliga|desligar) '
                             r'(?:o |os |a |as )?(?:laboratorio|laboratorios|stark lab)',
                             normalizar(mensagem)))


def transmitir_conversa(mensagem, emitir_trecho, cancelamento):
    """Streaming apenas de diálogo, sem ferramentas nem gravação do histórico."""
    limpar_contexto_operacional()
    contexto.selecionadas.clear()
    contexto.pendente_apagar = 0.
    if contexto.restauracao_pendente:
        contexto.restauracao_pendente = None
        contexto.retorno_hud = "Restauração das automações cancelada pelo novo pedido; consulte as saídas já enviadas."
    contexto.atividade()
    if not any(_pode_provedor(p) for p in PROVEDORES):
        _emitir_offline(mensagem, emitir_trecho, cancelamento)
        return
    try:
        mensagens = contexto.contexto_mensagens(montar_prompt() +
         "\nAo ler uma marca de interrupção no histórico, considere apenas o trecho ouvido. "
         "Se pedirem para continuar, retome dali. Para resumir ou explicar melhor, use o assunto em curso.", mensagem)
    except ValueError as erro:
        emitir_trecho(str(erro))
        return
    inicio = time.perf_counter()
    prazo = inicio + 18
    bloqueados = set()
    for provedor in PROVEDORES:
        if cancelamento.is_set() or time.perf_counter() >= prazo:
            return
        nome = provedor["nome"]
        if nome in bloqueados or not _pode_provedor(provedor):
            continue
        cliente = provedor["cliente"]
        argumentos = dict(model=provedor["modelo"], messages=mensagens,
                          temperature=0.3, **provedor["parametros"])
        primeiro = True
        enviado = False
        segmentador = SegmentadorTexto()
        try:
            with cliente.chat.completions.create(stream=True, **argumentos) as fluxo:
                for pacote in fluxo:
                    if cancelamento.is_set():
                        return
                    if time.perf_counter() >= prazo:
                        raise RuntimeError("Prazo da resposta atingido")
                    if not pacote.choices:
                        continue
                    escolha = pacote.choices[0]
                    delta = escolha.delta
                    if getattr(delta, "tool_calls", None) or getattr(delta, "function_call", None):
                        raise RuntimeError("Chamada de função inesperada em diálogo")
                    if delta.content:
                        if primeiro:
                            eventos.emitir("ia_primeiro_token", tempo_s=time.perf_counter() - inicio,
                                           provedor=nome)
                            primeiro = False
                        for trecho in segmentador.adicionar(delta.content):
                            if not _trecho_publico(trecho):
                                raise RuntimeError("Conteúdo interno em resposta de diálogo")
                            if cancelamento.is_set():
                                return
                            emitir_trecho(trecho)
                            enviado = True
                    if escolha.finish_reason == "stop":
                        for trecho in segmentador.finalizar():
                            if not _trecho_publico(trecho):
                                raise RuntimeError("Conteúdo interno em resposta de diálogo")
                            if cancelamento.is_set():
                                return
                            emitir_trecho(trecho)
                            enviado = True
                        if enviado:
                            _sucesso_provedor(provedor)
                            return
            raise RuntimeError("Streaming terminou sem resposta completa")
        except (APIError, RuntimeError) as erro:
            _falha_provedor(provedor, erro)
            if cancelamento.is_set():
                return
            if enviado:
                # Evita concatenar outra resposta depois do que já tocou.
                raise RuntimeError("A resposta em andamento perdeu a conexão.") from erro
            if isinstance(erro, APIStatusError) and erro.status_code in (401, 403, 429):
                bloqueados.add(nome)
            eventos.emitir("ia_fluxo_falha", provedor=nome, classe=type(erro).__name__)
    if not cancelamento.is_set():
        _emitir_offline(mensagem, emitir_trecho, cancelamento)


def _trecho_publico(trecho):
    return not re.search(r"[{}]|```|<\s*/?\s*(?:think|tool_call|function)\b|\btool_calls\b",
                         trecho, re.IGNORECASE)


def conversar(mensagem):
    global _ultima_latencia_ia_s, _ultima_falha_ia, _foco_luzes_ate, _confirmacao_luzes

    candidato = preparar_comando(mensagem)
    if candidato != mensagem and interpretar_local(candidato):
        print(f'[Comando normalizado] {candidato}', flush=True)
        mensagem = candidato
    elif _ordem_negada(mensagem) and pedido_manter_iluminacao(mensagem, retoma_luzes=True):
        return _dizer_local(mensagem, 'Certo. Vou deixar as luzes como estão.')
    elif _ordem_negada(mensagem):
        return _dizer_local(mensagem, 'Não alterei os dispositivos. Pode repetir qual deles você quer ligar ou desligar?')
    if _laboratorio_sem_alvo(mensagem):
        contexto.referencia_pendente = (mensagem, time.monotonic() + 30)
        return _dizer_local(mensagem, 'Você quer alterar as luzes, o reator ou os indicadores do pedestal?')

    inicio = time.perf_counter()
    try:
        from .componentes import ativo as componente_ativo
    except ImportError:
        from componentes import ativo as componente_ativo
    if not componente_ativo('dht22') and re.search(r'\b(?:temperatura|umidade|humidade|dht22)\b', mensagem, re.I) and (re.search(r'\b(?:laborat[oó]rio|stark|ambiente|sensor|atual|agora|dht22)\b', mensagem, re.I) or _CONSULTA_LOCAL.fullmatch(mensagem.strip())):
        return _dizer_local(mensagem, 'O sensor de temperatura e umidade foi retirado da montagem; não tenho uma leitura atual.')
    if not componente_ativo('lcd') and re.search(r'\blcd\b', mensagem, re.I) and re.search(r'\b(?:escreva|exiba|mostre|ligue|desligue|estado)\b', mensagem, re.I):
        return _dizer_local(mensagem, 'O display foi retirado da montagem. As informações aparecem na interface.')
    if contexto.atividade():
        limpar_contexto_operacional()
    try:
        resposta_memoria = contexto.tratar(mensagem)
    except ValueError as erro:
        resposta_memoria = str(erro)
    except (OSError, sqlite3.DatabaseError, KeyError, TypeError):
        resposta_memoria = "Não consegui realizar a operação de memória. Confira os dados e a disponibilidade do armazenamento local."
    if resposta_memoria is not None:
        limpar_contexto_operacional()
        # Operações de memória não reintroduzem informações excluídas no histórico.
        print("JARVIS:", resposta_memoria)
        return resposta_memoria
    resolvida, esclarecimento = contexto.resolver(mensagem)
    if esclarecimento:
        limpar_contexto_operacional()
        contexto.referencia_pendente = (mensagem, time.monotonic() + 30)
        return _dizer_local(mensagem, esclarecimento)
    mensagem = resolvida
    foco_semantico = set(contexto.foco) if contexto.relogio() < contexto.foco_ate else set()
    agora = time.monotonic()
    retoma_luzes = agora < _foco_luzes_ate
    confirmacao = _confirmacao_luzes
    limpar_contexto_operacional()

    if confirmacao and agora < confirmacao[1] and re.fullmatch(
        r"\s*(?:sim|isso|(?:sim,? )?(?:as luzes|a luz))[.!?\s]*",
        mensagem,
        re.IGNORECASE,
    ):
        texto = _responder_iluminacao(confirmacao[0])
        _foco_luzes_ate = time.monotonic() + _DURACAO_FOCO_LUZES_S
        return _dizer_local(mensagem, texto)

    saudacao = responder_saudacao(mensagem)
    if saudacao is not None:
        return _dizer_local(mensagem, saudacao)

    if _PAUSA.fullmatch(mensagem.strip()):
        esqueceu = mensagem.casefold().lstrip().startswith(("esqueça", "esqueca"))
        if esqueceu and historico:
            del historico[-2:]
        texto = "Certo. Essa pergunta fica de lado." if esqueceu else "Certo. Vou aguardar."
        if re.match(r"\s*n[aã]o", mensagem, re.I):
            texto = "Certo. Não vou iniciar outra ação."
        print("JARVIS:", texto)
        return texto

    pedido = _INTRO_CORRECAO.sub("", mensagem.strip(), count=1)

    # Identifica perguntas hipotéticas
    hipotetico = bool(re.search(
        r"^(?:jarvis[\s,]+)?"
        r"(?:(?:e\s+)?se|imagine|suponha|"
        r"hipoteticamente)\b"
        r"|\b(o que acontece|o que aconteceria|"
        r"como seria)\s+se\b",
        pedido,
        re.IGNORECASE
    ))

    # Identifica perguntas hipotéticas incompletas
    if hipotetico and re.search(
        r"\b(o que|como|qual|se|para|porque|"
        r"por que|quando)[?.!\s]*$",
        pedido,
        re.IGNORECASE
    ):

        texto = (
            "Não ouvi a pergunta completa, "
            "senhor. Poderia repetir?"
        )

        print("JARVIS:", texto)

        return texto

    operacoes_locais = interpretar_local(pedido) if not hipotetico else None
    if operacoes_locais and (len(operacoes_locais) > 1 or
            (len(operacoes_locais) == 1 and operacoes_locais[0] == ('consultar_dispositivo', {'dispositivo': 'ldr'})) or
            (len(operacoes_locais) == 1 and operacoes_locais[0][0] == 'ajustar_brilho' and not ordem_dispositivo(pedido))):
        return _dizer_local(mensagem, executar_local(pedido))

    # Uma chamada do provedor não autoriza uma mutação por si só.
    anterior = historico[-2]["content"] if historico else ""
    mutacoes = set()
    ordem_extra = None if hipotetico else ordem_dispositivo(pedido)
    if ordem_extra:
        nome, argumentos = ordem_extra
        print(f'[Intenção] {nome}: {argumentos}', flush=True)
        resultado = executar_confirmado(executar_ferramenta, nome, argumentos, eventos)
        if resultado.get("pendente"):
            resposta = "O comando aguarda confirmação do ESP32."
        elif not resultado.get("sucesso"):
            resposta = "Não consegui executar o comando. " + resultado.get("erro", "")
        elif nome in ("ajustar_brilho", "variar_brilho"):
            if resultado.get('confirmado_fisico') and nome == 'ajustar_brilho' and argumentos.get('brightness') in (0, 255):
                alvo = {'helmet_eyes':'as luzes vermelhas', 'arc':'o reator', 'lab_lights':'as luzes brancas'}[argumentos['dispositivo']]
                resposta = f"{'Liguei' if argumentos['brightness'] else 'Desliguei'} {alvo}, senhor."
            elif 'brightness' not in resultado:
                resposta = 'Ajustei o brilho, senhor.'
            else:
                resposta = f"Brilho ajustado para {resultado['brightness']} de 255."
        else:
            resposta = {"escrever_lcd": "Texto atualizado no LCD.", "alerta_sonoro": "Alerta acionado.",
                        "configurar_automacao": "Automação habilitada." if argumentos.get("habilitada")
                        else "Automação desabilitada."}[nome]
        if resultado.get("simulado"):
            resposta = "No laboratório virtual. " + resposta
        return _dizer_local(mensagem, resposta)
    if not hipotetico:
        if pedido_manter_iluminacao(pedido, retoma_luzes=retoma_luzes):
            _foco_luzes_ate = time.monotonic() + _DURACAO_FOCO_LUZES_S
            return _dizer_local(mensagem, "Certo. Vou deixar as luzes como estão.")
        ordem = comandos_de_iluminacao(pedido, retoma_luzes=retoma_luzes, ordem_unica=True)
        consulta = consulta_iluminacao(pedido, retoma_luzes=retoma_luzes)
        if ordem or consulta:
            funcao = next(iter(ordem)) if ordem else "consultar_estado"
            print(f'[Intenção] {funcao}', flush=True)
            texto = _responder_iluminacao(funcao)
            _foco_luzes_ate = time.monotonic() + _DURACAO_FOCO_LUZES_S
            return _dizer_local(mensagem, texto)
        sem_objeto = comandos_de_iluminacao(pedido, retoma_luzes=True, ordem_unica=True)
        if sem_objeto:
            funcao = next(iter(sem_objeto))
            verbo = "ligar" if funcao == "ligar_luzes" else "desligar"
            _confirmacao_luzes = (funcao, agora + _DURACAO_FOCO_LUZES_S)
            return _dizer_local(mensagem, f"Você quer {verbo} as luzes do laboratório?")
        if interpretacao_semantica.candidato(pedido, foco_semantico):
            provedor = next((p for p in PROVEDORES if p['nome'] == 'Groq' and _pode_provedor(p)), None)
            inicio_interpretacao = time.perf_counter()
            tipo, plano = interpretacao_semantica.interpretar(pedido, foco_semantico, provedor) if provedor else ('duvida', [])
            eventos.emitir('ia_interpretacao_fim', tempo_s=time.perf_counter()-inicio_interpretacao)
            if tipo == 'acao':
                resultados = []
                for nome, argumentos in plano:
                    print(f'[Intenção contextual] {nome}: {argumentos}', flush=True)
                    resultado = executar_confirmado(executar_ferramenta, nome, argumentos, eventos)
                    if resultado.get('sucesso') is True and not resultado.get('simulado') and not resultado.get('confirmado_fisico'):
                        resultado = {'pendente': True}
                    elif resultado.get('sucesso') is not True and not resultado.get('pendente'):
                        resultado = {'sucesso': False, 'erro': 'o resultado não confirmou a operação'}
                    resultados.append(comandos_locais_descrever(nome, resultado))
                    if resultado.get('pendente') or resultado.get('sucesso') is False:
                        break
                resposta = _dizer_local(mensagem, ' '.join(resultados))
                contexto.foco = {args['dispositivo'] for _, args in plano}
                contexto.foco_ate = contexto.relogio() + 30
                return resposta
            if tipo == 'duvida':
                return _dizer_local(mensagem, 'Não consegui identificar o comando com segurança. Qual luz ou componente devo ligar ou desligar?')
        mutacoes = comandos_de_iluminacao(pedido)
    operacional = bool(
        mutacoes
        or _assunto_operacional(mensagem)
        or (_RETORNO_OPERACIONAL.fullmatch(mensagem) and _assunto_operacional(anterior))
    )
    if not any(_pode_provedor(p) for p in PROVEDORES):
        return _dizer_local(mensagem, _gerar_offline(mensagem))
    ferramentas_permitidas = [
        ferramenta
        for ferramenta in FERRAMENTAS
        if operacional and (
            ferramenta["function"]["name"].startswith("consultar_")
            or ferramenta["function"]["name"] in mutacoes
        )
    ]
    parametros_ferramentas = (
        {"tools": ferramentas_permitidas, "tool_choice": "auto"}
        if ferramentas_permitidas else {}
    )

    nomes_permitidos = {
        ferramenta["function"]["name"]
        for ferramenta in ferramentas_permitidas
    }

    provedores_bloqueados = set()

    for provedor in PROVEDORES:

        nome = provedor["nome"]
        modelo = provedor["modelo"]
        cliente = provedor["cliente"]

        if nome in provedores_bloqueados:
            continue
        if not _pode_provedor(provedor):
            continue

        try:
            mensagens = contexto.contexto_mensagens(montar_prompt(
                operacao=contexto_operacional(nome, modelo) if operacional else None,
                hipotetico=hipotetico,
            ), mensagem, ferramentas_permitidas)
        except ValueError as erro:
            return _dizer_local(mensagem, str(erro))
        resultados = []
        chamadas_executadas = {}
        ultima_mutacao = None

        print(f"\nProvedor: {nome}")
        print(f"Modelo: {modelo}")

        try:

            for rodada in range(6):

                contexto.validar_orcamento(mensagens, ferramentas_permitidas)

                resposta = cliente.chat.completions.create(
                    model=modelo,
                    messages=mensagens,
                    temperature=0.3,
                    stream=False,
                    **provedor["parametros"],
                    **parametros_ferramentas,
                )

                mensagem_ia = resposta.choices[0].message

                # Resposta sem chamada de funções
                if not mensagem_ia.tool_calls:

                    texto = mensagem_ia.content or ""

                    if not texto.strip():
                        raise RuntimeError("Resposta vazia.")

                    # Uma consulta ou resposta da IA não comprova execução física.
                    if operacional and re.search(r'\b(?:liguei|acendi|desliguei|apaguei|ativei|desativei|foram ligad[oa]s?|foram aces[oa]s?)\b', texto, re.I):
                        confirmadas = any(item['funcao'] in ('ligar_luzes', 'desligar_luzes', 'ajustar_brilho', 'variar_brilho')
                                          and item['resultado'].get('sucesso') is True
                                          and (item['resultado'].get('simulado') or item['resultado'].get('confirmado_fisico'))
                                          for item in resultados)
                        if not confirmadas:
                            texto = 'Não executei nem confirmei essa alteração. Pode repetir o comando?'

                    texto = _identificar_simulacao(texto, resultados)
                    if any(item["resultado"].get("pendente") for item in resultados):
                        texto = "Enviei o comando. A confirmação do ESP32 ainda está pendente."
                    else:
                        texto = _confirmar_iluminacao(texto, mutacoes, resultados)
                    salvar_historico(mensagem, texto)

                    print("JARVIS:", texto)

                    _ultima_latencia_ia_s = time.perf_counter() - inicio
                    _sucesso_provedor(provedor)

                    print(f"Tempo total: {_ultima_latencia_ia_s:.2f}s")

                    return texto

                chamadas = []

                for chamada in mensagem_ia.tool_calls:

                    chamadas.append({
                        "id": chamada.id,
                        "type": "function",
                        "function": {
                            "name": chamada.function.name,
                            "arguments": chamada.function.arguments
                        }
                    })

                mensagens.append({
                    "role": "assistant",
                    "content": mensagem_ia.content,
                    "tool_calls": chamadas
                })

                # Executa as funções solicitadas
                for chamada in mensagem_ia.tool_calls:

                    nome_funcao = chamada.function.name
                    argumentos = chamada.function.arguments

                    # Proteção contra ações indevidas
                    if nome_funcao not in nomes_permitidos:

                        resultado = {
                            "sucesso": False,
                            "erro": (
                                "Ação não autorizada "
                                "neste contexto."
                            )
                        }

                        print(
                            f"[BLOQUEADO] {nome_funcao}"
                        )

                    elif chamada.id in chamadas_executadas:
                        resultado = chamadas_executadas[chamada.id]
                    elif nome_funcao in mutacoes and ultima_mutacao and ultima_mutacao[0] == (nome_funcao, argumentos):
                        resultado = ultima_mutacao[1]
                    else:

                        resultado = executar_ferramenta(
                            nome_funcao,
                            argumentos
                        )
                        chamadas_executadas[chamada.id] = resultado
                        if nome_funcao in mutacoes and (resultado.get("sucesso") or resultado.get("pendente")):
                            ultima_mutacao = ((nome_funcao, argumentos), resultado)

                    resultados.append({
                        "funcao": nome_funcao,
                        "resultado": resultado
                    })

                    mensagens.append({
                        "role": "tool",
                        "tool_call_id": chamada.id,
                        "content": json.dumps(
                            resultado,
                            ensure_ascii=False
                        )
                    })

            raise RuntimeError(
                "Limite de chamadas atingido."
            )

        except RateLimitError as erro:
            _falha_provedor(provedor, erro)

            print("Servidor sobrecarregado ou limite atingido.")

            if "overloaded" not in str(erro).lower():
                provedores_bloqueados.add(nome)

        except APITimeoutError as erro:
            _falha_provedor(provedor, erro)

            print("Tempo de resposta excedido.")

        except APIConnectionError as erro:
            _falha_provedor(provedor, erro)

            print("Falha na conexão.")

        except APIStatusError as erro:
            _falha_provedor(provedor, erro)

            print(f"Erro HTTP: {erro.status_code}")

            if erro.status_code in [401, 403]:
                provedores_bloqueados.add(nome)

        except (APIError, RuntimeError) as erro:
            _falha_provedor(provedor, erro)

            print("Falha:", type(erro).__name__)

        _ultima_falha_ia = (nome, time.monotonic())

        # Evita repetir ações já processadas
        if resultados:

            texto = (
                "Houve uma falha de comunicação após "
                "o processamento das funções. "
                "Recomendo verificar o estado do laboratório."
            )

            print("[RESULTADOS]", resultados)

            salvar_historico(mensagem, texto)

            print("JARVIS:", texto)

            return texto

        print("Verificando próximo modelo...")

    return _dizer_local(mensagem, _gerar_offline(mensagem))
def limpar_memoria():
    limpar_contexto_operacional()
    contexto.nova_conversa()
    print("Memória da conversa reiniciada.")


def configurar_memoria(*, caminho=None, persistente=True, visitantes=False,
                      limite_tokens=4096, turnos=12, inatividade_s=60):
    global contexto
    caminho = caminho or Path(__file__).resolve().parents[1] / "dados" / "memoria.sqlite3"
    banco = BancoMemoria(caminho, habilitada=persistente)
    try:
        novo = Contexto(historico, banco, limite_tokens=limite_tokens, turnos=turnos,
                       visitantes=visitantes, inatividade_s=inatividade_s)
    except ValueError:
        banco.fechar()
        raise
    contexto.fechar()
    contexto = novo
    contexto.nova_conversa()
    contexto.conectar(laboratorio, eventos)
    laboratorio.contexto = contexto
    return contexto


if __name__ == "__main__":

    print("Sistema JARVIS inicializado.")
    configurar_memoria()

    try:
        while True:

            pergunta = input("\nVocê: ").strip()

            if not pergunta:
                continue

            if pergunta.lower() == "sair":
                break

            if pergunta.lower() == "limpar":
                limpar_memoria()
                continue

            conversar(pergunta)

    except KeyboardInterrupt:
        print("\nSistema JARVIS encerrado.")
    finally:
        contexto.fechar()
