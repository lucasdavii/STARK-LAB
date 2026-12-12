"""Síntese ElevenLabs opt-in, orçamento conservador e cache PCM local."""
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3
import urllib.parse
import urllib.request
import urllib.error
import uuid
import time
import re
from threading import Event, Lock, Thread

import numpy as np

try:
    from .eventos import eventos
except ImportError:
    from eventos import eventos

_SESSAO = uuid.uuid4().hex
_PREFETCH_LOCK = Lock()
_PREFETCH = None


class VozIndisponivel(Exception):
    pass


MODELOS = {'eleven_flash_v2_5', 'eleven_v4', 'eleven_v4_turbo'}
TARIFAS_API = {'eleven_flash_v2_5': 0.5, 'eleven_v4': 1.0, 'eleven_v4_turbo': 0.5}
TONS = {'neutro': '', 'calmo': '[calm]', 'curioso': '[curious]',
        'reflexivo': '[thoughtful]', 'enfase': '[emphasizing]', 'confiante': '[confident]'}


def tom_contextual(texto):
    """Direção discreta: nenhum efeito sonoro nem tags propostas pelo modelo."""
    t = texto.casefold().strip()
    if re.search(r'\b(?:alerta|perigo|atenção|emergência)\b', t):
        return 'calmo'
    if re.match(r'^(?:bom dia|boa tarde|boa noite|olá|à sua disposição)', t):
        return 'confiante'
    if re.search(r'\b(?:não consegui|indisponível|falhou|desconectad[oa])\b', t):
        return 'calmo'
    if re.match(r'^(?:em resumo|por exemplo|basicamente|isso significa)', t):
        return 'reflexivo'
    return 'neutro'


def preparar_pedido(texto, modelo, velocidade, estabilidade, similaridade, tom='neutro'):
    """Tags são inseridas apenas na síntese, nunca no texto da conversa."""
    if modelo not in MODELOS or tom not in TONS:
        raise VozIndisponivel('Modelo ou tom não permitido')
    if tom != 'neutro' and modelo not in {'eleven_v4', 'eleven_v4_turbo'}:
        raise VozIndisponivel('Audio tags não disponíveis para este modelo')
    texto_api = (TONS[tom] + ' ' + texto).strip()
    configuracoes = {'stability': estabilidade, 'similarity_boost': similaridade}
    if modelo == 'eleven_flash_v2_5':
        configuracoes.update(speed=velocidade, style=0.0, use_speaker_boost=True)
    return {'text': texto_api, 'model_id': modelo, 'voice_settings': configuracoes}


def estimar_reserva(texto_api, multiplicador=1.0):
    # Tarifa conservadora de pelo menos 1 crédito/caractere; nunca tratar estimativa como custo efetivo.
    return math.ceil(len(texto_api) * max(1.0, multiplicador))


def estimar_consumo(texto_api, modelo, multiplicador=1.0):
    if modelo not in TARIFAS_API or not 0 < multiplicador <= 100:
        raise VozIndisponivel('Tarifa ou multiplicador inválido')
    return math.ceil(len(texto_api) * TARIFAS_API[modelo] * multiplicador)


def consultar_saldo(*, transporte=None):
    """Consulta sob demanda; não é uma autorização para gerar áudio pago."""
    chave = os.getenv('ELEVENLABS_API_KEY', '')
    if not chave:
        raise VozIndisponivel('Chave ElevenLabs não configurada')
    req = urllib.request.Request('https://api.elevenlabs.io/v1/user/subscription',
                                 headers={'xi-api-key': chave})
    try:
        with (transporte or urllib.request.urlopen)(req, timeout=8) as resposta:
            dados = json.loads(resposta.read(65536))
        usado, limite = dados['character_count'], dados['character_limit']
        if type(usado) is not int or type(limite) is not int or usado < 0 or limite < 0:
            raise ValueError('Resposta inválida')
        return {'consumo_informado': usado, 'limite_informado': limite,
                'restante_informado': max(0, limite - usado),
                'proxima_renovacao': dados.get('next_character_count_reset_unix'),
                'limite_cobranca_adicional': dados.get('max_credit_limit_extension')}
    except Exception as erro:
        raise VozIndisponivel('Consulta de assinatura indisponível') from erro


def _consultar_saldo_com_recuperacao(transporte=None):
    """Uma nova tentativa somente para falhas rápidas da consulta gratuita."""
    inicio = time.monotonic()
    try:
        return consultar_saldo(transporte=transporte)
    except VozIndisponivel as erro:
        causa = erro.__cause__
        transitoria = isinstance(causa, (TimeoutError, OSError, urllib.error.URLError))
        if isinstance(causa, urllib.error.HTTPError):
            transitoria = causa.code == 429 or 500 <= causa.code <= 599
        if not transitoria or time.monotonic() - inicio > 1.5:
            raise
        print('[TTS] Consulta de saldo falhou; tentando novamente sem gerar áudio.', flush=True)
        return consultar_saldo(transporte=transporte)


def antecipar_saldo():
    """Consulta gratuita em paralelo à resposta; nunca gera áudio."""
    global _PREFETCH
    chave = os.getenv('ELEVENLABS_API_KEY', '')
    if not chave or os.getenv('ELEVENLABS_ALLOW_PAID', '').lower() != 'true':
        return
    with _PREFETCH_LOCK:
        if _PREFETCH is not None and _PREFETCH['chave'] == chave:
            if not _PREFETCH['fim'].is_set():
                return
            if _PREFETCH['saldo'] is not None and 0 <= time.monotonic() - _PREFETCH['instante'] < 1.0:
                return
        caminho = Path(os.getenv('ELEVENLABS_STATE_DIR', str(Path.home() / '.cache' / 'stark-lab-voice'))) / 'voice.sqlite3'
        ultimo_id = 0
        if caminho.exists():
            try:
                with sqlite3.connect(f'file:{caminho}?mode=ro', uri=True, timeout=.3) as db:
                    ultimo_id = db.execute('SELECT coalesce(max(id),0) FROM uso').fetchone()[0]
            except sqlite3.Error:
                ultimo_id = None
        trabalho = {'chave': chave, 'fim': Event(), 'saldo': None, 'instante': None,
                    'ultimo_id': ultimo_id}
        _PREFETCH = trabalho
    def executar():
        try:
            trabalho['saldo'] = consultar_saldo()
            trabalho['instante'] = time.monotonic()
        except Exception:
            pass
        finally:
            trabalho['fim'].set()
    Thread(target=executar, name='saldo-elevenlabs', daemon=True).start()


def _saldo_para_geracao(transporte=None, ultimo_id=None):
    """Usa uma pré-consulta por vez e somente se tiver menos de um segundo."""
    global _PREFETCH
    with _PREFETCH_LOCK:
        trabalho, _PREFETCH = _PREFETCH, None
    if transporte is None and trabalho and trabalho['chave'] == os.getenv('ELEVENLABS_API_KEY', ''):
        if not trabalho['fim'].wait(8):
            raise VozIndisponivel('Consulta antecipada indisponível')
        if (trabalho['saldo'] is not None and 0 <= time.monotonic() - trabalho['instante'] < 1.0
                and (ultimo_id is None or trabalho.get('ultimo_id') == ultimo_id)):
            return trabalho['saldo']
    return _consultar_saldo_com_recuperacao(transporte=transporte)


def gerar(texto, voz, velocidade=1.0, *, estavel=False, transporte=None, transporte_saldo=None,
          ao_chunk=None, cancelamento=None):
    """Retorna PCM 24 kHz; o chamador decide como informar falhas.

    Uma reserva é registrada antes da chamada e mantida mesmo em falha de rede,
    pois o servidor pode ter cobrado. Sem tentativas automáticas.
    """
    eventos.emitir('tts_preparacao_inicio', instante_s=time.perf_counter())
    chave = os.getenv('ELEVENLABS_API_KEY', '')
    voice_id = os.getenv({'well': 'ELEVENLABS_VOICE_WELL', 'davi': 'ELEVENLABS_VOICE_DAVI'}.get(voz, ''), '')
    if not voice_id:
        raise VozIndisponivel('Voice ID não configurado')
    modelo = os.getenv('ELEVENLABS_MODEL_ID', 'eleven_v4')
    v4 = modelo in {'eleven_v4', 'eleven_v4_turbo'}
    estabilidade = float(os.getenv('ELEVENLABS_STABILITY', '0.5' if v4 else '0.55'))
    similaridade = float(os.getenv('ELEVENLABS_SIMILARITY', '0.75' if v4 else '0.80'))
    multiplicador = float(os.getenv('ELEVENLABS_CREDIT_MULTIPLIER', '1'))
    if not (0 <= estabilidade <= 1 and 0 <= similaridade <= 1 and 0.7 <= velocidade <= 1.2 and 0 < multiplicador <= 100):
        raise VozIndisponivel('Configuração de voz ou multiplicador inválido')
    fase = os.getenv('ELEVENLABS_PHASE', 'desenvolvimento')
    limites = {'desenvolvimento': 3000, 'ensaios': 4500, 'apresentacao': 18000, 'reserva': 4500}
    if fase not in limites:
        raise VozIndisponivel('Fase de orçamento inválida')
    if fase == 'apresentacao' and os.getenv('ELEVENLABS_PRESENTATION_AUTH', '').lower() != 'true':
        raise VozIndisponivel('Orçamento de apresentação requer autorização explícita')
    apresentacao_sem_teto = (fase == 'apresentacao' and
        os.getenv('ELEVENLABS_PRESENTATION_UNCAPPED', '').lower() == 'true')
    limite = int(os.getenv('ELEVENLABS_BUDGET_' + fase.upper(), str(limites[fase])))
    limite_total = int(os.getenv('ELEVENLABS_TOTAL_LIMIT', '30000'))
    limite_sessao = int(os.getenv('ELEVENLABS_SESSION_LIMIT', '1500' if fase != 'apresentacao' else str(limite_total)))
    tom = os.getenv('ELEVENLABS_AUDIO_TONE', 'neutro')
    if tom == 'auto':
        tom = tom_contextual(texto) if modelo in {'eleven_v4', 'eleven_v4_turbo'} else 'neutro'
    corpo = preparar_pedido(texto, modelo, velocidade, estabilidade, similaridade, tom)
    custo = estimar_reserva(corpo['text'], multiplicador)
    ident = hashlib.sha256(json.dumps([voice_id, corpo, 'pcm_24000'], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    caminho = Path(os.getenv('ELEVENLABS_STATE_DIR', str(Path.home() / '.cache' / 'stark-lab-voice')))
    caminho.mkdir(parents=True, exist_ok=True, mode=0o700)
    with sqlite3.connect(caminho / 'voice.sqlite3', timeout=10) as db:
        db.execute('CREATE TABLE IF NOT EXISTS cache (id TEXT PRIMARY KEY, audio BLOB NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS uso (id INTEGER PRIMARY KEY, fase TEXT, estimado INTEGER, chave TEXT, status TEXT)')
        db.execute('CREATE TABLE IF NOT EXISTS sessoes (uso_id INTEGER PRIMARY KEY, sessao TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS periodos (chave TEXT PRIMARY KEY, valor INTEGER NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS uso_periodo (uso_id INTEGER PRIMARY KEY, renovacao INTEGER NOT NULL)')
        db.execute('BEGIN IMMEDIATE')
        if estavel:
            linha = db.execute('SELECT audio FROM cache WHERE id=?', (ident,)).fetchone()
            if linha:
                db.commit()
                eventos.emitir('tts_cache', hit=True)
                if ao_chunk is not None:
                    ao_chunk(linha[0])
                return np.frombuffer(linha[0], dtype='<i2').astype(np.float32) / 32768, 24000
        if not chave or os.getenv('ELEVENLABS_ALLOW_PAID', '').lower() != 'true':
            raise VozIndisponivel('Geração paga bloqueada')
        inicio_saldo = time.perf_counter()
        try:
            ultimo_id = db.execute('SELECT coalesce(max(id),0) FROM uso').fetchone()[0]
            saldo = _saldo_para_geracao(transporte_saldo, ultimo_id if apresentacao_sem_teto else None)
        finally:
            eventos.emitir('tts_saldo_fim', tempo_s=time.perf_counter()-inicio_saldo)
        if saldo.get('limite_cobranca_adicional') != 0:
            raise VozIndisponivel('Cobrança adicional não está comprovadamente desativada')
        renovacao = saldo['proxima_renovacao']
        agora = time.time()
        if type(renovacao) is not int or renovacao <= agora:
            raise VozIndisponivel('Período de cobrança não confirmado')
        anterior = db.execute("SELECT valor FROM periodos WHERE chave='renovacao'").fetchone()
        if anterior and anterior[0] != renovacao:
            if agora < anterior[0] or renovacao <= anterior[0] or db.execute("SELECT 1 FROM uso WHERE status='pendente'").fetchone():
                raise VozIndisponivel('Renovação ou reservas pendentes exigem revisão')
        if not anterior:
            # Inclui os registros antigos no primeiro período observado, conservadoramente.
            db.execute('INSERT OR IGNORE INTO uso_periodo SELECT id, ? FROM uso', (renovacao,))
        db.execute("INSERT OR REPLACE INTO periodos VALUES ('renovacao', ?)", (renovacao,))
        if db.execute("SELECT 1 FROM uso WHERE chave=? AND status='pendente'", (ident,)).fetchone():
            raise VozIndisponivel('Solicitação duplicada ou resultado anterior incerto')
        usado = db.execute('SELECT coalesce(sum(u.estimado),0) FROM uso u JOIN uso_periodo p ON u.id=p.uso_id WHERE u.fase=? AND p.renovacao=?', (fase, renovacao)).fetchone()[0]
        total = db.execute('SELECT coalesce(sum(u.estimado),0) FROM uso u JOIN uso_periodo p ON u.id=p.uso_id WHERE p.renovacao=?', (renovacao,)).fetchone()[0]
        # O teto de teste é persistente no período; reiniciar não restaura créditos.
        sessao = total
        if apresentacao_sem_teto:
            # Conserva reservas incertas; consumos concluídos já constam no saldo consultado.
            pendente = db.execute("SELECT coalesce(sum(u.estimado),0) FROM uso u JOIN uso_periodo p ON u.id=p.uso_id WHERE u.status='pendente' AND p.renovacao=?", (renovacao,)).fetchone()[0]
            if custo <= 0 or saldo['restante_informado'] - pendente < custo:
                raise VozIndisponivel('Saldo insuficiente ou reservado')
        else:
            reserva = max(32000, int(os.getenv('ELEVENLABS_EMERGENCY_RESERVE', '4500')))
            if custo <= 0 or usado + custo > limite or total + custo > limite_total or sessao + custo > limite_sessao or saldo['restante_informado'] - total - custo < reserva:
                raise VozIndisponivel('Orçamento estimado excedido')
        registro = db.execute("INSERT INTO uso(fase,estimado,chave,status) VALUES(?,?,?,'pendente')", (fase, custo, ident)).lastrowid
        db.execute('INSERT INTO sessoes(uso_id,sessao) VALUES (?,?)', (registro, _SESSAO))
        db.execute('INSERT INTO uso_periodo(uso_id,renovacao) VALUES (?,?)', (registro, renovacao))
        db.commit()
        endpoint = '/stream' if ao_chunk is not None else ''
        url = 'https://api.elevenlabs.io/v1/text-to-speech/' + urllib.parse.quote(voice_id, safe='') + endpoint + '?output_format=pcm_24000'
        req = urllib.request.Request(url, data=json.dumps(corpo).encode(), headers={'xi-api-key': chave, 'Content-Type': 'application/json'}, method='POST')
        tempo_requisicao = time.perf_counter()
        eventos.emitir('tts_requisicao_inicio', instante_s=tempo_requisicao)
        try:
            with (transporte or urllib.request.urlopen)(req, timeout=15) as resposta:
                if ao_chunk is None:
                    # read1 permite medir a chegada real sem alterar a reprodução integral.
                    if callable(getattr(resposta, 'read1', None)):
                        partes, total = [], 0
                        while True:
                            bloco = resposta.read1(4096)
                            if not bloco:
                                break
                            if not partes:
                                eventos.emitir('tts_primeiro_bloco', tempo_s=time.perf_counter()-tempo_requisicao,
                                               instante_s=time.perf_counter(), modo='integral')
                            partes.append(bloco)
                            total += len(bloco)
                            if total > 24000 * 2 * 120:
                                raise VozIndisponivel('Áudio excedeu o limite')
                        audio = b''.join(partes)
                    else:
                        audio = resposta.read(24000 * 2 * 120 + 1)
                else:
                    partes, resto, total = [], b'', 0
                    while True:
                        if cancelamento is not None and cancelamento.is_set():
                            raise VozIndisponivel('Geração interrompida; reserva mantida')
                        # read1 libera os bytes disponíveis sem aguardar completar 4096.
                        leitor = getattr(resposta, 'read1', None)
                        bloco = leitor(4096) if callable(leitor) else resposta.read(4096)
                        if not bloco:
                            break
                        if not partes:
                            eventos.emitir('tts_rede_primeiro_bloco', instante_s=time.perf_counter(),
                                           tempo_s=time.perf_counter()-tempo_requisicao)
                        total += len(bloco)
                        if total > 24000 * 2 * 120:
                            raise VozIndisponivel('Áudio excedeu o limite')
                        partes.append(bloco)
                        bloco = resto + bloco
                        resto = bloco[-1:] if len(bloco) % 2 else b''
                        bloco = bloco[:len(bloco) - len(resto)] if resto else bloco
                        if bloco:
                            ao_chunk(bloco)
                    audio = b''.join(partes)
            if not audio or len(audio) % 2 or len(audio) > 24000 * 2 * 120:
                raise VozIndisponivel('Áudio inválido')
        except Exception as erro:
            # Pendência conserva a reserva e bloqueia duplicata até revisão manual.
            if isinstance(erro, urllib.error.HTTPError) and 100 <= erro.code <= 599:
                raise VozIndisponivel(f'ElevenLabs HTTP {erro.code}; reserva mantida') from erro
            raise VozIndisponivel('Falha na síntese remota; reserva mantida') from erro
        finally:
            eventos.emitir('tts_requisicao_fim', tempo_s=time.perf_counter()-tempo_requisicao)
        with db:
            db.execute("UPDATE uso SET status='concluido' WHERE id=?", (registro,))
            if estavel:
                db.execute('INSERT OR REPLACE INTO cache(id,audio) VALUES (?,?)', (ident, audio))
        return np.frombuffer(audio, dtype='<i2').astype(np.float32) / 32768, 24000
