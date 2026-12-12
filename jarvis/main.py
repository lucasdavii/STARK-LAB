
import sys
import os
import re
import time
import unicodedata
import argparse
import json
import resource
import sqlite3
import select
from contextlib import nullcontext
from queue import Empty
from queue import Queue, Full

from escutar import escutar
from transcricao import (
    selecionar_transcricao,
    pedido_retomada,
    extrair_comando_ativacao,
)
from aprender import aprender
from ia import conversar, limpar_contexto_operacional, limpar_memoria, configurar_memoria
import ia as inteligencia
try:
    from sessao_offline import SessaoOffline
except ModuleNotFoundError:
    from jarvis.sessao_offline import SessaoOffline
from eventos import Estado, eventos
try:
    from rotinas import GerenciadorRotinas
except ModuleNotFoundError:
    from jarvis.rotinas import GerenciadorRotinas
try:
    from apresentacao import ControladorApresentacao
except ModuleNotFoundError:
    from jarvis.apresentacao import ControladorApresentacao


MODO_TREINO = "--treino" in sys.argv
MODO_CONTINUO = "--continuo" in sys.argv

_parser = argparse.ArgumentParser(add_help=False)
_parser.add_argument("--voz", action="store_true")
_parser.add_argument("--offline", action="store_true", help="Impede STT, IA e sondagens remotas")
_parser.add_argument("--texto", action="store_true", help="Conversa pelo terminal, sem microfone")
_parser.add_argument("--stt", choices=["auto", "google", "faster-whisper"], default="auto")
_parser.add_argument("--stt-modelo", default="small", help="Nome em cache ou diretório local do modelo")
_parser.add_argument("--stt-threads", type=int, choices=range(1, 9), default=4)
_parser.add_argument('--max-fala', type=int, choices=range(3, 31), default=None,
                     help='Limita cada gravação a 3–30 segundos; pode cortar frases mais longas')
_parser.add_argument("--tts-engine", choices=["piper", "elevenlabs"], default="elevenlabs")
_parser.add_argument("--tts-voice", default=None)
_parser.add_argument("--tts-speed", type=float, default=1.0)
_parser.add_argument("--tts-pitch", type=float, default=0.0)
_parser.add_argument("--tts-volume", type=float, default=0.85)
_parser.add_argument("--voz-classica", action="store_true",
                     help="Usa geração e reprodução inteiras, com fim de fala fixo")
_parser.add_argument("--ativacao-local", metavar="PASTA_MODELOS",
                     help="Exige a palavra de ativação local antes de enviar áudio em repouso")
_parser.add_argument("--ativacao-manual", action="store_true",
                     help="Em repouso, mantém o microfone fechado até pressionar Enter")
_parser.add_argument("--enter-cada-fala", action="store_true",
                     help="Enter inicia cada gravação e outro Enter a encerra")
_parser.add_argument("--metricas-voz", metavar="JSONL",
                     help="Registra tempos e estados sem áudio nem texto da conversa")
_parser.add_argument("--modo-lab", choices=["VIRTUAL", "PHYSICAL", "HYBRID"], default="VIRTUAL")
_parser.add_argument("--porta-esp32")
_parser.add_argument("--dispositivo-virtual", action="append", default=[])
_parser.add_argument("--sem-avisos", action="store_true")
_parser.add_argument("--config-lab", metavar="JSON")
_parser.add_argument("--banco-memoria", metavar="SQLITE")
_parser.add_argument("--sem-memoria-persistente", action="store_true")
_parser.add_argument("--contexto-tokens", type=int, default=4096,
                     help="Orçamento estimado de entrada, incluindo ferramentas")
_parser.add_argument("--contexto-turnos", type=int, default=12)
_parser.add_argument("--visitantes", action="store_true", help="Sessões anônimas temporárias para apresentação")
_parser.add_argument("--sessao-inatividade", type=float, default=60)
_parser.add_argument("--simulador", action="store_true",
                     help="Abre a janela de iluminação virtual")
_args, _ = _parser.parse_known_args()
if _args.tts_voice is None:
    _args.tts_voice = 'davi' if _args.tts_engine == 'elevenlabs' else 'pt_BR-jeff-medium'
if _args.voz and os.getenv('JARVIS_SOMENTE_DAVI', '').lower() == 'true':
    if (_args.tts_engine, _args.tts_voice) != ('elevenlabs', 'davi'):
        print('[TTS] Modo Davi exclusivo: configuração antiga substituída por elevenlabs/davi.')
    _args.tts_engine, _args.tts_voice = 'elevenlabs', 'davi'
if _args.porta_esp32 and not any(a == '--modo-lab' or a.startswith('--modo-lab=') for a in sys.argv):
    _args.modo_lab = 'PHYSICAL'
MODO_VOZ = _args.voz
MODO_NATURAL = MODO_VOZ and not _args.voz_classica

if MODO_VOZ:
    from falar import ConfiguracaoVoz, preparar_voz, falar as sintetizar_e_falar
    from falar import sintetizar as sintetizar_apresentacao, reproduzir as reproduzir_apresentacao

    CONFIG_VOZ = ConfiguracaoVoz(
        engine=_args.tts_engine,
        voice=_args.tts_voice,
        speed=_args.tts_speed,
        pitch=_args.tts_pitch,
        volume=_args.tts_volume,
    )
else:
    CONFIG_VOZ = None

if MODO_NATURAL:
    from fluxo_voz import tecla_interromper, tocar_resposta
    from ia import pode_transmitir, salvar_historico, transmitir_conversa

ativacao_local = None
if _args.ativacao_local:
    from ativacao_local import AtivacaoLocal
    try:
        ativacao_local = AtivacaoLocal(_args.ativacao_local)
    except (ImportError, RuntimeError, OSError, ValueError):
        _parser.error("Ativação local indisponível. Confira a instalação do openWakeWord e o caminho do modelo.")

TEMPO_CONVERSA = 30

ultima_interacao = None
aguardando_comando = False
em_reposo = False
interrupcao_pendente = False
fila_metricas = None
arquivo_metricas = None
simulador = None
laboratorio = None
parar_olhos = None
motor_memoria = None
motor_rotinas = None
motor_apresentacao = None
respostas_rotina = Queue(maxsize=8)


def resposta_assincrona_rotina(texto):
    try:
        respostas_rotina.put_nowait(texto)
    except Full:
        pass


def falar_na_apresentacao(texto):
    print('JARVIS:', texto)
    if not MODO_VOZ:
        return
    if MODO_NATURAL:
        resultado = tocar_resposta(lambda emitir, cancelar: emitir(texto), CONFIG_VOZ,
                                   pausa_final_s=.1,
                                   cancelamento_externo=(motor_apresentacao.cancelamento_audio
                                       if motor_apresentacao else None))
        if resultado.falhou:
            print('[Apresentação] Voz indisponível; fala mantida no terminal.', flush=True)
        return
    audio = sintetizar_apresentacao(texto, CONFIG_VOZ)
    reproduzir_apresentacao(audio, pausa_final_s=.1,
        cancelamento=(motor_apresentacao.cancelamento_audio if motor_apresentacao and
                      motor_apresentacao.estado!='ENCERRADO' else None))
sessao_offline = None
modo_texto = _args.texto
prompt_texto_visivel = False
stdin_disponivel = True


def normalizar(texto):

    texto = texto.lower().strip()

    texto = unicodedata.normalize("NFD", texto)

    texto = "".join(
        caractere for caractere in texto
        if unicodedata.category(caractere) != "Mn"
    )

    texto = re.sub(r"[^\w\s]", "", texto)

    return " ".join(texto.split())


def conversa_ativa():

    if ultima_interacao is None:
        return False

    return (
        time.monotonic() - ultima_interacao
        <= TEMPO_CONVERSA
    )


def modo_espera(comando):

    return bool(re.fullmatch(
        r"(modo espera|modo de espera|"
        r"entre em modo de espera|"
        r"encerrar conversa|encerre a conversa|"
        r"entre em repouso|pode descansar|"
        r"descanse|ate mais|va descansar|"
        r"pode repousar)"
        r"( agora| por enquanto| um pouco)?",
        comando
    ))


def dizer(texto):
    if not MODO_VOZ or not texto:
        return

    if MODO_NATURAL:
        return dizer_em_fluxo(lambda emitir, cancelar: emitir(texto))

    try:
        resultado = sintetizar_e_falar(texto, CONFIG_VOZ)
    except Exception as erro:
        eventos.erro("tts", erro)
        print("[TTS] Não foi possível reproduzir a resposta:", type(erro).__name__)
        return
    print(
        f"[TTS] {resultado.engine}/{resultado.voice}: "
        f"{resultado.tempo_geracao_s:.2f}s para "
        f"{resultado.duracao_s:.2f}s de áudio "
        f"(RTF {resultado.fator_tempo_real:.2f})"
    )


def dizer_em_fluxo(gerar):
    global interrupcao_pendente
    # Espaços digitados no próximo comando não devem interromper o áudio.
    controle = nullcontext(lambda: False) if modo_texto else tecla_interromper()
    with controle as pressionou, eventos.operacao(Estado.PROCESSING):
        resultado = tocar_resposta(gerar, CONFIG_VOZ, pressionou)
    if resultado.interrompido:
        interrupcao_pendente = True
    return resultado


def preparar_saldo_voz():
    """Inicia somente uma consulta gratuita, sem gerar áudio."""
    offline_manual = getattr(getattr(sessao_offline, 'saude', None), 'manual_offline', False) is True
    if MODO_VOZ and CONFIG_VOZ.engine == 'elevenlabs' and not _args.offline and not offline_manual:
        try:
            from voz_elevenlabs import antecipar_saldo
            antecipar_saldo()
        except (ImportError, OSError, RuntimeError, ValueError):
            pass


def escrever_metricas():
    if fila_metricas is None:
        return
    while True:
        try:
            evento = fila_metricas.get_nowait()
        except Empty:
            break
        arquivo_metricas.write(json.dumps(evento.como_dict(), ensure_ascii=False) + "\n")
    arquivo_metricas.flush()


def atualizar_memoria():
    global ultima_interacao, aguardando_comando, em_reposo
    if motor_memoria.ciclo():
        limpar_contexto_operacional()
        ultima_interacao = None
        aguardando_comando = em_reposo = False
        if simulador is not None:
            simulador.transcricao = ""


print("=" * 45)
print("       STARK LAB - J.A.R.V.I.S.")
print("=" * 45)

print("Inteligência artificial inicializada.")
print("Entrada textual ativada." if modo_texto else "Reconhecimento de voz ativado. Aguardando palavra de ativação.")

if MODO_TREINO:
    print("Treinamento desativado na sessão de visitantes." if _args.visitantes else "Modo de treinamento ativado.")

if MODO_CONTINUO:
    print("Conversação contínua ativada.")

if MODO_VOZ:
    print(
        f"Síntese de voz ativada: {_args.tts_engine}/{_args.tts_voice} "
        "(padrão selecionado pelo usuário)."
    )


try:

    eventos.mudar(Estado.BOOTING)
    import laboratorio
    try:
        config_lab = None
        if _args.config_lab:
            with open(_args.config_lab, encoding="utf-8") as arquivo:
                config_lab = json.load(arquivo)
        laboratorio.configurar(_args.modo_lab, _args.porta_esp32, _args.dispositivo_virtual,
                               proativo=not _args.sem_avisos, config=config_lab)
        print(f'[Laboratório] modo={_args.modo_lab}; porta={_args.porta_esp32 or "não informada"}.', flush=True)
        motor_memoria = configurar_memoria(caminho=_args.banco_memoria,
            persistente=not _args.sem_memoria_persistente, visitantes=_args.visitantes,
            limite_tokens=_args.contexto_tokens, turnos=_args.contexto_turnos,
            inatividade_s=_args.sessao_inatividade)
    except (ValueError, TypeError, OSError, ImportError, AttributeError, sqlite3.DatabaseError):
        _parser.error("Configuração do laboratório/memória inválida ou dependência indisponível.")
    caminho_rotinas = None if _args.visitantes or _args.sem_memoria_persistente else 'dados/rotinas.json'
    motor_rotinas = GerenciadorRotinas(eventos, laboratorio, caminho=caminho_rotinas,
                                       resposta=resposta_assincrona_rotina)
    laboratorio.motor_rotinas = motor_rotinas
    motor_apresentacao = ControladorApresentacao(eventos,laboratorio,motor_rotinas,
        falar=falar_na_apresentacao,
        configuracao=(config_lab or {}).get('apresentacao',{}),voz_ativada=MODO_VOZ)
    laboratorio.motor_apresentacao = motor_apresentacao
    sessao_offline = SessaoOffline(eventos, offline=_args.offline, stt=_args.stt,
                                  modelo=_args.stt_modelo, threads=_args.stt_threads)
    inteligencia.configurar_inteligencia_offline(sessao_offline.saude)
    laboratorio.sessao_offline = sessao_offline
    sessao_offline.saude.iniciar()
    if not modo_texto and (_args.offline or _args.stt == "faster-whisper"):
        try:
            sessao_offline.stt.preparar_local()
        except (ImportError, OSError, RuntimeError, ValueError):
            print("STT local indisponível. Entrada textual ativada; use /diagnostico para detalhes.")
            modo_texto = True
    if _args.simulador:
        try:
            from simulador_servico import Simulador
            simulador = Simulador(eventos, laboratorio)
        except (OSError, ImportError):
            print("Não foi possível iniciar o simulador.")

    if simulador is None:
        from threading import Event, Thread
        from iluminacao import executar

        parar_olhos = Event()
        olhos = Thread(target=executar, args=(eventos, laboratorio.OlhosReativos(), parar_olhos),
                       daemon=True, name="stark-olhos")
        olhos.start()

    if _args.metricas_voz:
        arquivo_metricas = open(_args.metricas_voz, "a", encoding="utf-8")
        fila_metricas = eventos.assinar(tipos={
            "estado", "fala_inicio", "fala_fim", "ativacao_local", "transcricao_fim",
            "ia_primeiro_token", "ia_fluxo_falha", "ia_interpretacao_fim", "tts_primeiro_trecho", "tts_rede_primeiro_bloco",
            "reproducao_inicio", "reproducao_aborto", "reproducao_fim", "interrupcao_manual",
            "recursos_turno",
            "modalidade", "servico_recuperado", "servico_indisponivel", "stt_local_fim", "ia_offline",
            "hardware_connected", "hardware_disconnected", "comando_fisico",
            "cenario", "automacao", "falha_automacao", "diagnostico_automatico", "erro",
        })

    if MODO_VOZ:
        try:
            with eventos.operacao(Estado.PROCESSING):
                preparar_voz(CONFIG_VOZ)
        except Exception as erro:
            eventos.erro("preparar_voz", erro)
            print("[TTS] Falha no pré-carregamento:", type(erro).__name__)

    while True:

        escrever_metricas()
        atualizar_memoria()
        motor_rotinas.eventos_presenca()
        try:
            aviso_rotina = respostas_rotina.get_nowait()
        except Empty:
            aviso_rotina = None
        if aviso_rotina:
            print('JARVIS:', aviso_rotina)
            dizer(aviso_rotina)
        if eventos.estado != Estado.SPEAKING:
            eventos.mudar(Estado.IDLE)
        interrompeu = interrupcao_pendente
        interrupcao_pendente = False
        esperando_ativacao = not interrompeu and not (
            conversa_ativa() and (aguardando_comando or MODO_CONTINUO)
        )
        if esperando_ativacao and not em_reposo and eventos.estado == Estado.IDLE and motor_apresentacao.estado in ('INATIVO','CANCELADO','ENCERRADO'):
            aviso = laboratorio.automacoes.aviso()
            if aviso:
                print("JARVIS:", aviso)
                dizer(aviso)
        texto_entrada = sessao_offline.proximo()
        ativado_por_tecla = ((_args.enter_cada_fala or (esperando_ativacao and _args.ativacao_manual))
                             and not modo_texto and texto_entrada is None)
        if ativado_por_tecla:
            try:
                input("Pressione Enter para falar. ")
            except EOFError:
                break
        cpu_inicio = time.process_time()
        limite_espera = None
        if interrompeu or ativado_por_tecla:
            limite_espera = 30 if _args.enter_cada_fala else 8
        elif not _args.sem_avisos or _args.visitantes:
            limite_espera = 4 if esperando_ativacao else max(
                1, TEMPO_CONVERSA - (time.monotonic() - ultima_interacao),
            )
        if _args.visitantes:
            limite_espera = min(limite_espera or 4, 4)
        if simulador is not None:
            limite_espera = min(limite_espera or 2, 2)
        if motor_apresentacao.estado in ('EXECUTANDO','PAUSADO','INTERATIVO'):
            limite_espera = min(limite_espera or 2, 2)
        try:
            if modo_texto and texto_entrada is None:
                if simulador is not None:
                    if simulador.processo.poll() is not None:
                        break
                    if not prompt_texto_visivel and stdin_disponivel:
                        print('Você> ', end='', flush=True)
                        prompt_texto_visivel = True
                    # Continua atendendo a fila do HUD mesmo sem entrada no terminal.
                    prontos, _, _ = select.select([sys.stdin] if stdin_disponivel else [], [], [], .15)
                    if not prontos:
                        continue
                try:
                    texto_entrada = input('' if prompt_texto_visivel else "Você> ").strip()
                    prompt_texto_visivel = False
                except EOFError:
                    if simulador is not None:
                        stdin_disponivel = False
                        continue
                    break
            entrada_textual = texto_entrada is not None
            if entrada_textual:
                if texto_entrada == '/microfone':
                    try:
                        if sessao_offline.saude.manual_offline or _args.stt == 'faster-whisper':
                            sessao_offline.stt.preparar_local()
                    except (ImportError, OSError, RuntimeError, ValueError):
                        print('STT local indisponível; permanecendo na entrada textual.')
                        continue
                    modo_texto = False
                    print('Reconhecimento por microfone reativado.')
                    continue
                if texto_entrada in ("/offline", "/online", "/diagnostico"):
                    if texto_entrada != "/diagnostico":
                        sessao_offline.saude.definir_offline(texto_entrada == "/offline")
                    print(json.dumps(sessao_offline.painel(), ensure_ascii=False, indent=2))
                    continue
                resultado = {"alternative": [{"transcript": texto_entrada}]}
            else:
                resultado = escutar(
                    alternativas=True,
                    adaptativo=MODO_NATURAL,
                    ativacao=ativacao_local if esperando_ativacao and not ativado_por_tecla else None,
                    limite_espera_s=limite_espera,
                    motor_stt=sessao_offline.stt,
                    **({'ao_iniciar_stt': preparar_saldo_voz} if MODO_VOZ and not _args.offline else {}),
                    **({'finalizar_manual': True} if _args.ativacao_manual or _args.enter_cada_fala else {}),
                    **({'fim_manual_obrigatorio': True} if _args.enter_cada_fala else {}),
                    **({'max_fala_s': _args.max_fala} if _args.max_fala is not None else {}),
                )
        except OSError:
            print("Microfone indisponível. Entrada textual de emergência ativada.")
            modo_texto = True
            continue
        if not entrada_textual and sessao_offline.stt.ativo == "indisponivel":
            print("Reconhecimento indisponível. Entrada textual de emergência ativada.")
            modo_texto = True
            continue

        if eventos.estado != Estado.SPEAKING:
            eventos.mudar(Estado.PROCESSING)
        atualizar_memoria()
        if entrada_textual:
            texto, transcricao_original = texto_entrada, texto_entrada
        else:
            texto, transcricao_original = selecionar_transcricao(resultado, retornar_original=True)

        if not texto:
            continue

        texto = texto.strip()

        if (not entrada_textual and isinstance(resultado, dict)
                and isinstance(resultado.get('snr_inicio_db'), (int, float))
                and resultado['snr_inicio_db'] < 6
                and normalizar(texto) == 'e ai'):
            print('Reconhecimento incerto: cumprimento curto com sinal baixo; peça para repetir.')
            dizer('Não ouvi com clareza. Pode repetir?')
            continue

        if (not entrada_textual and isinstance(resultado, dict)
                and resultado.get('motor') == 'faster-whisper'
                and resultado.get('transcricao_incerta')):
            print('Reconhecimento local incerto; peça para repetir a frase.')
            dizer('Não ouvi com clareza. Pode repetir?')
            continue

        print("\nTranscrição usada pelo JARVIS:", texto)
        if simulador is not None:
            simulador.transcricao = texto[:160]

        # Treinamento
        if MODO_TREINO and not _args.visitantes:

            correcao = input(
                "Corrija a frase ou pressione Enter: "
            ).strip()

            if correcao:
                aprender(transcricao_original, correcao)
                texto = correcao

        # Verifica a expiração da conversa
        if not conversa_ativa():

            ultima_interacao = None
            aguardando_comando = False

        # Palavra de ativação
        comando_ativacao = extrair_comando_ativacao(texto)

        if comando_ativacao is not None:

            print("JARVIS ativado!")

            comando = comando_ativacao
            if not comando:
                comando = (
                    extrair_comando_ativacao(
                        transcricao_original, preservar_saudacao=True
                    ) or ""
                )

            ultima_interacao = time.monotonic()

            if not comando:

                aguardando_comando = True

                print("JARVIS: À sua disposição.")
                dizer("À sua disposição.")

                continue

        elif (motor_apresentacao.estado in ('EXECUTANDO','PAUSADO','INTERATIVO') and
              motor_apresentacao.interpretar_comando(texto) is not None):

            comando = texto

        elif entrada_textual or interrompeu or ativado_por_tecla or (aguardando_comando and conversa_ativa()):

            comando = texto

        elif MODO_CONTINUO and conversa_ativa():

            comando = texto

            print("Continuação da conversa.")

        else:
            print("Aguardando ativação.")

            continue

        aguardando_comando = False
        if motor_memoria.atividade():
            limpar_contexto_operacional()

        comando_normalizado = normalizar(comando)

        # Modo de espera
        if modo_espera(comando_normalizado):

            limpar_contexto_operacional()
            ultima_interacao = None
            aguardando_comando = False
            em_reposo = True

            resposta_reposo = ("Entrando em repouso. A sessão temporária será limpa após a inatividade."
                              if _args.visitantes else "Entrando em repouso. Quando voltar, retomamos daqui.")
            print("JARVIS:", resposta_reposo)
            dizer(resposta_reposo)

            continue

        # Limpeza de memória
        if comando_normalizado in [
            "limpar memoria",
            "esquecer conversa",
            "reiniciar conversa",
            "esqueca a conversa"
        ]:

            limpar_memoria()
            em_reposo = False

            print("JARVIS: Contexto reiniciado. Página em branco, sem drama.")
            dizer("Contexto reiniciado. Página em branco, sem drama.")

            ultima_interacao = (
                time.monotonic()
                if MODO_CONTINUO else None
            )

            continue

        # Uma solicitação explícita de retorno recupera o assunto anterior.
        if em_reposo:
            em_reposo = False

            if pedido_retomada(comando_normalizado):
                comando = (
                    "Retome nossa conversa de onde paramos. "
                    "Use o histórico para lembrar o assunto e continue "
                    "a conversa sem recomeçar."
                )

            print("JARVIS: Retomando de onde paramos.")

        # Encerramento do programa
        if comando_normalizado in [
            "encerrar sistema",
            "desligar sistema",
            "encerrar programa",
            "encerre o sistema"
        ]:

            print("JARVIS: Encerrando o sistema.")

            break

        # Envia a solicitação para a IA
        print("Comando:", comando)

        preparar_saldo_voz()

        resposta_apresentacao = motor_apresentacao.comando(comando)
        if resposta_apresentacao is not None:
            print('JARVIS:', resposta_apresentacao)
            if (resposta_apresentacao == 'Apresentação iniciada.' and
                    getattr(motor_apresentacao, 'formato', None) == 'vitrine' and motor_apresentacao.thread):
                # Não inicia outra captura de microfone enquanto a apresentação fala.
                motor_apresentacao.thread.join()
            ultima_interacao = time.monotonic() if MODO_CONTINUO else None
            continue

        resposta_rotina = motor_rotinas.comando(comando)
        if resposta_rotina is not None:
            print('JARVIS:', resposta_rotina)
            dizer(resposta_rotina)
            ultima_interacao = time.monotonic() if MODO_CONTINUO else None
            continue

        if MODO_NATURAL and pode_transmitir(comando):
            def gerar(emitir, cancelar, pedido=comando):
                transmitir_conversa(pedido, emitir, cancelar)

            falado = dizer_em_fluxo(gerar)
            salvar_historico(comando, falado.texto_historico)
            if falado.trechos_ouvidos:
                print("JARVIS:", " ".join(falado.trechos_ouvidos))
        else:
            # respostas locais e de ferramentas só chegam ao Piper depois da execução
            with eventos.operacao(Estado.PROCESSING):
                resposta = conversar(comando)
            falado = dizer(resposta)
            if MODO_NATURAL and falado and (falado.interrompido or falado.falhou):
                from ia import marcar_resposta_interrompida
                marcar_resposta_interrompida(comando, resposta, falado.texto_historico)

        # Renova o período de conversação
        ultima_interacao = (
            time.monotonic()
            if MODO_CONTINUO else None
        )

        print("\nAguardando próxima interação...")
        if fila_metricas is not None:
            eventos.emitir("recursos_turno", cpu_s=time.process_time() - cpu_inicio,
                           pico_rss_mib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024)


except KeyboardInterrupt:

    print("\nSistema JARVIS encerrado.")

except Exception as erro:
    eventos.erro("main", erro)
    raise

finally:
    eventos.mudar(Estado.SHUTDOWN)
    if motor_apresentacao is not None:
        motor_apresentacao.fechar()
    if motor_rotinas is not None:
        motor_rotinas.fechar()
    if sessao_offline is not None:
        sessao_offline.fechar()
        inteligencia.contingencia = None
    if simulador is not None:
        time.sleep(.35)
        simulador.fechar()
    if parar_olhos is not None:
        parar_olhos.set()
        olhos.join(1)
    if laboratorio is not None:
        laboratorio.fechar()
        laboratorio.sessao_offline = None
        laboratorio.motor_rotinas = None
        laboratorio.motor_apresentacao = None
    if motor_memoria is not None:
        motor_memoria.ciclo()
        motor_memoria.fechar()
        laboratorio.contexto = None
    eventos.mudar(Estado.IDLE)
    if arquivo_metricas is not None:
        try:
            escrever_metricas()
        finally:
            arquivo_metricas.close()
