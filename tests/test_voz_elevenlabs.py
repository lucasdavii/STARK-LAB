import os
import tempfile
import unittest
import time
import threading
import tracemalloc
import sqlite3
import json
from urllib.error import HTTPError
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from jarvis.voz_elevenlabs import gerar, consultar_saldo, VozIndisponivel, preparar_pedido, estimar_consumo, estimar_reserva, tom_contextual
from jarvis import voz_elevenlabs


class Resposta:
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def read(self, tamanho): return b'\x00\x00' * 100


class TestElevenLabs(unittest.TestCase):
    def test_apresentacao_reutiliza_saldo_antecipado_sem_geracao_extra(self):
        os.environ.update(ELEVENLABS_PHASE='apresentacao', ELEVENLABS_PRESENTATION_AUTH='true',
                          ELEVENLABS_PRESENTATION_UNCAPPED='true')
        with patch.object(voz_elevenlabs, '_PREFETCH', None):
            voz_elevenlabs.antecipar_saldo()
            self.assertTrue(voz_elevenlabs._PREFETCH['fim'].wait(2))
            chamadas=[]
            gerar('olá', 'well', transporte=lambda *a,**kw:(chamadas.append(1) or Resposta()))
            self.assertEqual(len(chamadas),1)
            self.assertEqual(self.saldo_mock.call_count,1)

    def test_apresentacao_revalida_saldo_se_outra_reserva_surgiu(self):
        os.environ.update(ELEVENLABS_PHASE='apresentacao', ELEVENLABS_PRESENTATION_AUTH='true',
                          ELEVENLABS_PRESENTATION_UNCAPPED='true')
        with patch.object(voz_elevenlabs, '_PREFETCH', None):
            gerar('um', 'well', transporte=lambda *a,**kw:Resposta())
            voz_elevenlabs.antecipar_saldo()
            self.assertTrue(voz_elevenlabs._PREFETCH['fim'].wait(2))
            with sqlite3.connect(os.path.join(self.tmp.name,'voice.sqlite3')) as db:
                db.execute("INSERT INTO uso(fase,estimado,chave,status) VALUES ('apresentacao',1,'outra','concluido')")
            gerar('dois', 'well', transporte=lambda *a,**kw:Resposta())
            self.assertEqual(self.saldo_mock.call_count,3)
    def test_erro_http_e_identificado_sem_repetir_a_geracao(self):
        chamadas=[]
        def falha(*args, **kwargs):
            chamadas.append(1)
            raise HTTPError('https://exemplo.invalid', 429, 'detalhes privados', {}, None)
        with self.assertRaises(VozIndisponivel) as erro:
            gerar('oi', 'well', transporte=falha)
        self.assertEqual(str(erro.exception), 'ElevenLabs HTTP 429; reserva mantida')
        self.assertEqual(len(chamadas),1)
        with sqlite3.connect(os.path.join(self.tmp.name, 'voice.sqlite3')) as db:
            self.assertEqual(db.execute('SELECT status FROM uso').fetchone()[0], 'pendente')
    def test_duas_antecipacoes_reutilizam_consulta_recente(self):
        with patch.object(voz_elevenlabs, '_PREFETCH', None):
            voz_elevenlabs.antecipar_saldo()
            self.assertTrue(voz_elevenlabs._PREFETCH['fim'].wait(2))
            voz_elevenlabs.antecipar_saldo()
            gerar('oi', 'well', transporte=lambda *a, **k: Resposta())
            self.assertEqual(self.saldo_mock.call_count, 1)

    def test_preconsulta_reutilizada_sem_requisicao_paga_extra(self):
        with patch.object(voz_elevenlabs, '_PREFETCH', None):
            voz_elevenlabs.antecipar_saldo()
            trabalho = voz_elevenlabs._PREFETCH
            self.assertTrue(trabalho['fim'].wait(2))
            gerar('oi', 'well', transporte=lambda *a, **k: Resposta())
            self.assertEqual(self.saldo_mock.call_count, 1)

    def test_preconsulta_expirada_e_conferida_novamente(self):
        pronto = threading.Event()
        pronto.set()
        registro = {'chave': 'fake', 'fim': pronto, 'saldo': {'restante_informado': 999999},
                    'instante': time.monotonic() - 2}
        with patch.object(voz_elevenlabs, '_PREFETCH', registro):
            gerar('oi', 'well', transporte=lambda *a, **k: Resposta())
            self.assertEqual(self.saldo_mock.call_count, 1)

    def test_preconsulta_recente_preserva_piso_financeiro(self):
        pronto = threading.Event()
        pronto.set()
        registro = {'chave': 'fake', 'fim': pronto, 'saldo': {
            'restante_informado': 32001, 'proxima_renovacao': int(time.time()) + 86400,
            'limite_cobranca_adicional': 0}, 'instante': time.monotonic()}
        with patch.object(voz_elevenlabs, '_PREFETCH', registro):
            with self.assertRaises(VozIndisponivel):
                gerar('oi', 'well', transporte=lambda *a, **k: self.fail('geração indevida'))
    def test_integral_mede_primeiro_bloco_sem_reproduzir_antes_do_fim(self):
        class Integral(Resposta):
            def __init__(self): self.partes = iter([b'\x01\x00', b'\x02\x00', b''])
            def read1(self, n): return next(self.partes)
        with patch('jarvis.voz_elevenlabs.eventos.emitir') as evento:
            audio, taxa = gerar('oi', 'well', transporte=lambda *a, **k: Integral())
        self.assertEqual((len(audio), taxa), (2, 24000))
        tipos = [chamada.args[0] for chamada in evento.call_args_list]
        self.assertEqual(tipos, ['tts_preparacao_inicio', 'tts_saldo_fim', 'tts_requisicao_inicio', 'tts_primeiro_bloco', 'tts_requisicao_fim'])
    def test_v4_padrao_neutro_e_parametros_aprovados(self):
        pedidos = []
        def transporte(req, **kw):
            pedidos.append(json.loads(req.data))
            return Resposta()
        gerar('oi', 'well', transporte=transporte)
        self.assertEqual(pedidos[0]['model_id'], 'eleven_v4')
        self.assertEqual(pedidos[0]['text'], 'oi')
        self.assertEqual(pedidos[0]['voice_settings'], {'stability': .5, 'similarity_boost': .75})
    def test_tom_contextual_discreto(self):
        self.assertEqual(tom_contextual('Atenção, sensor indisponível.'), 'calmo')
        self.assertEqual(tom_contextual('Boa tarde, senhor.'), 'confiante')
        self.assertEqual(tom_contextual('Por exemplo, a luz varia.'), 'reflexivo')
        self.assertEqual(tom_contextual('O céu é azul.'), 'neutro')

    def test_apresentacao_exige_autorizacao_propria(self):
        os.environ['ELEVENLABS_PHASE'] = 'apresentacao'
        with self.assertRaises(VozIndisponivel):
            gerar('oi', 'well', transporte=lambda *a, **k: self.fail('rede indevida'))
        os.environ['ELEVENLABS_PRESENTATION_AUTH'] = 'true'
        gerar('oi', 'well', transporte=lambda *a, **k: Resposta())

    def test_apresentacao_livre_usa_saldo_e_nao_os_tetos_locais(self):
        os.environ.update(ELEVENLABS_PHASE='apresentacao', ELEVENLABS_PRESENTATION_AUTH='true',
                          ELEVENLABS_PRESENTATION_UNCAPPED='true', ELEVENLABS_SESSION_LIMIT='1',
                          ELEVENLABS_TOTAL_LIMIT='1', ELEVENLABS_EMERGENCY_RESERVE='35000')
        self.saldo_mock.return_value = {'restante_informado': 20, 'proxima_renovacao': int(time.time())+86400,
                                       'limite_cobranca_adicional': 0}
        chamadas=[]
        gerar('olá', 'well', transporte=lambda *a, **k: (chamadas.append(1) or Resposta()))
        self.assertEqual(len(chamadas),1)
        with self.assertRaises(VozIndisponivel):
            gerar('texto maior que o saldo disponível', 'well', transporte=lambda *a, **k: self.fail('geração indevida'))

    def test_apresentacao_livre_conserva_reservas_incertas(self):
        os.environ.update(ELEVENLABS_PHASE='apresentacao', ELEVENLABS_PRESENTATION_AUTH='true',
                          ELEVENLABS_PRESENTATION_UNCAPPED='true')
        self.saldo_mock.return_value = {'restante_informado': 8, 'proxima_renovacao': int(time.time())+86400,
                                       'limite_cobranca_adicional': 0}
        with self.assertRaises(VozIndisponivel):
            gerar('123456', 'well', transporte=lambda *a, **k: (_ for _ in ()).throw(TimeoutError()))
        with self.assertRaises(VozIndisponivel):
            gerar('123', 'well', transporte=lambda *a, **k: self.fail('saldo reservado indevidamente'))

    def test_liberacao_nao_funciona_sem_autorizacao_e_sem_fase(self):
        os.environ['ELEVENLABS_PRESENTATION_UNCAPPED']='true'
        self.saldo_mock.return_value = {'restante_informado': 20, 'proxima_renovacao': int(time.time())+86400,
                                       'limite_cobranca_adicional': 0}
        with self.assertRaises(VozIndisponivel):
            gerar('oi', 'well', transporte=lambda *a, **k: self.fail('liberação em fase errada'))
        os.environ['ELEVENLABS_PHASE']='apresentacao'
        with self.assertRaises(VozIndisponivel):
            gerar('oi', 'well', transporte=lambda *a, **k: self.fail('liberação sem autorização'))

    def test_teto_1500_preserva_reservas_existentes(self):
        os.environ['ELEVENLABS_BUDGET_DESENVOLVIMENTO'] = '1500'
        gerar('x' * 299, 'well', transporte=lambda *a, **k: Resposta())
        gerar('oi', 'well', transporte=lambda *a, **k: Resposta())
        with sqlite3.connect(os.path.join(self.tmp.name, 'voice.sqlite3')) as db:
            self.assertEqual(db.execute('SELECT sum(estimado) FROM uso').fetchone()[0], 301)
    def test_perfis_modelo_tags_e_tarifas(self):
        for modelo in ('eleven_v4', 'eleven_v4_turbo'):
            pedido = preparar_pedido('Olá.', modelo, .95, .5, .75, 'curioso')
            self.assertEqual(pedido['text'], '[curious] Olá.')
            self.assertEqual(pedido['voice_settings'], {'stability': .5, 'similarity_boost': .75})
        flash = preparar_pedido('Olá.', 'eleven_flash_v2_5', .95, .55, .8)
        self.assertEqual(flash['voice_settings']['speed'], .95)
        with self.assertRaises(VozIndisponivel):
            preparar_pedido('Olá.', 'eleven_flash_v2_5', .95, .5, .75, 'curioso')
        self.assertEqual(estimar_consumo('123456', 'eleven_v4'), 6)
        self.assertEqual(estimar_consumo('123456', 'eleven_v4_turbo'), 3)
        self.assertEqual(estimar_reserva('123456', .5), 6)

    def test_cache_separa_modelos_e_tons(self):
        chamadas = []
        def transporte(*a, **k): chamadas.append(1); return Resposta()
        os.environ['ELEVENLABS_BUDGET_DESENVOLVIMENTO'] = '100'
        os.environ['ELEVENLABS_MODEL_ID'] = 'eleven_v4'
        gerar('oi', 'well', estavel=True, transporte=transporte)
        gerar('oi', 'well', estavel=True, transporte=transporte)
        os.environ['ELEVENLABS_MODEL_ID'] = 'eleven_v4_turbo'
        gerar('oi', 'well', estavel=True, transporte=transporte)
        os.environ['ELEVENLABS_AUDIO_TONE'] = 'calmo'
        gerar('oi', 'well', estavel=True, transporte=transporte)
        self.assertEqual(len(chamadas), 3)
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = patch.dict(os.environ, {'ELEVENLABS_STATE_DIR': self.tmp.name,
            'ELEVENLABS_API_KEY': 'fake', 'ELEVENLABS_VOICE_WELL': 'fake',
            'ELEVENLABS_ALLOW_PAID': 'true', 'ELEVENLABS_BUDGET_DESENVOLVIMENTO': '8'}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        self.saldo = patch('jarvis.voz_elevenlabs.consultar_saldo', return_value={
            'restante_informado': 40000, 'proxima_renovacao': int(time.time()) + 86400, 'limite_cobranca_adicional': 0})
        self.saldo_mock = self.saldo.start()
        self.addCleanup(self.saldo.stop)

    def test_cache_e_orcamento(self):
        chamadas = []
        def transporte(*args, **kwargs):
            chamadas.append(1)
            return Resposta()
        a, taxa = gerar('oi', 'well', estavel=True, transporte=transporte)
        gerar('oi', 'well', estavel=True, transporte=transporte)
        self.assertEqual((len(chamadas), taxa, len(a)), (1, 24000, 100))
        with self.assertRaises(VozIndisponivel):
            gerar('texto muito longo', 'well', transporte=transporte)
        self.assertEqual(len(chamadas), 1)

    def test_bloqueado_por_padrao(self):
        os.environ.pop('ELEVENLABS_ALLOW_PAID')
        with self.assertRaises(VozIndisponivel): gerar('oi', 'well')

    def test_piso_apresentacao_nao_pode_ser_contornado(self):
        self.saldo.stop()
        os.environ['ELEVENLABS_PHASE'] = 'reserva'
        with patch('jarvis.voz_elevenlabs.consultar_saldo', return_value={
                'restante_informado': 32001, 'proxima_renovacao': int(time.time()) + 86400,
                'limite_cobranca_adicional': 0}):
            with self.assertRaises(VozIndisponivel):
                gerar('oi', 'well', transporte=lambda *a, **k: self.fail('geração inesperada'))

    def test_stream_entrega_pcm_incremental_e_cache_completo(self):
        class Stream(Resposta):
            def __init__(self): self.partes = iter([b'\x01', b'\x00\x02\x00', b''])
            def read(self, tamanho): return next(self.partes)
        blocos = []
        def transporte(req, **kw):
            self.assertIn('/stream?', req.full_url)
            return Stream()
        audio, taxa = gerar('oi', 'well', estavel=True, transporte=transporte, ao_chunk=blocos.append)
        self.assertEqual(b''.join(blocos), b'\x01\x00\x02\x00')
        self.assertEqual((len(audio), taxa), (2, 24000))
        repetidos = []
        gerar('oi', 'well', estavel=True, ao_chunk=repetidos.append,
              transporte=lambda *a, **k: self.fail('requisição indevida'))
        self.assertEqual(b''.join(repetidos), b''.join(blocos))

    def test_stream_usa_leitura_disponivel_sem_esperar_bloco_cheio(self):
        class Stream(Resposta):
            def __init__(self): self.partes=iter([b'\x01', b'\x00\x02\x00', b''])
            def read1(self,tamanho): return next(self.partes)
            def read(self,tamanho): self.fail('read deve ser evitado quando existe read1')
        blocos=[]
        audio,taxa=gerar('oi','well',transporte=lambda *a,**k:Stream(),ao_chunk=blocos.append)
        self.assertEqual(b''.join(blocos),b'\x01\x00\x02\x00')
        self.assertEqual((len(audio),taxa),(2,24000))

    def test_stream_cancelado_nao_tenta_novamente(self):
        cancelado = threading.Event()
        cancelado.set()
        with self.assertRaises(VozIndisponivel):
            gerar('oi', 'well', transporte=lambda *a, **k: Resposta(),
                  ao_chunk=lambda x: None, cancelamento=cancelado)
        with self.assertRaises(VozIndisponivel):
            gerar('oi', 'well', transporte=lambda *a, **k: self.fail('tentativa duplicada'))

    def test_limite_da_sessao(self):
        os.environ['ELEVENLABS_SESSION_LIMIT'] = '3'
        gerar('oi', 'well', transporte=lambda *a, **k: Resposta())
        with self.assertRaises(VozIndisponivel):
            gerar('mais', 'well', transporte=lambda *a, **k: Resposta())

    def test_saldo_simulado(self):
        self.saldo.stop()
        class Saldo(Resposta):
            def read(self, tamanho): return b'{"character_count": 20, "character_limit": 100}'
        resultado = consultar_saldo(transporte=lambda *a, **k: Saldo())
        self.assertEqual(resultado['restante_informado'], 80)

    def test_saldo_indisponivel_impede_geracao(self):
        self.saldo.stop()
        with self.assertRaises(VozIndisponivel):
            gerar('oi', 'well', transporte=lambda *a, **k: Resposta(), transporte_saldo=lambda *a, **k: (_ for _ in ()).throw(TimeoutError()))

    def test_saldo_recupera_falha_transitoria_sem_duplicar_geracao(self):
        self.saldo.stop()
        consultas, geracoes = [], []
        class Saldo(Resposta):
            def read(self, tamanho):
                return json.dumps({'character_count': 20, 'character_limit': 40000,
                    'next_character_count_reset_unix': int(time.time()) + 86400,
                    'max_credit_limit_extension': 0}).encode()
        def consultar(*args, **kwargs):
            consultas.append(1)
            if len(consultas) == 1:
                raise TimeoutError('falha simulada')
            return Saldo()
        def gerar_audio(*args, **kwargs):
            geracoes.append(1)
            return Resposta()
        gerar('oi', 'well', transporte=gerar_audio, transporte_saldo=consultar)
        self.assertEqual((len(consultas), len(geracoes)), (2, 1))

    def test_saldo_sem_autorizacao_nao_repete_nem_gera(self):
        self.saldo.stop()
        consultas = []
        def consultar(*args, **kwargs):
            consultas.append(1)
            raise HTTPError('https://example.invalid', 401, 'negado', {}, None)
        with self.assertRaises(VozIndisponivel):
            gerar('oi', 'well', transporte=lambda *a, **k: self.fail('geração inesperada'),
                  transporte_saldo=consultar)
        self.assertEqual(len(consultas), 1)

    def test_cobranca_adicional_ativa_impede_geracao(self):
        self.saldo.stop()
        with patch('jarvis.voz_elevenlabs.consultar_saldo', return_value={
                'restante_informado': 30000, 'proxima_renovacao': int(time.time()) + 86400,
                'limite_cobranca_adicional': 100}):
            with self.assertRaises(VozIndisponivel):
                gerar('oi', 'well', transporte=lambda *a, **k: self.fail('geração inesperada'))

    def test_requisicoes_concorrentes_respeitam_limite(self):
        os.environ['ELEVENLABS_SESSION_LIMIT'] = '3'
        def executar(texto):
            try:
                gerar(texto, 'well', transporte=lambda *a, **k: Resposta())
                return True
            except VozIndisponivel:
                return False
        with ThreadPoolExecutor(max_workers=2) as pool:
            resultados = list(pool.map(executar, ['oi', 'ok']))
        self.assertEqual(sum(resultados), 1)

    def test_cache_sem_geracao_ativada(self):
        gerar('oi', 'well', estavel=True, transporte=lambda *a, **k: Resposta())
        os.environ.pop('ELEVENLABS_ALLOW_PAID')
        gerar('oi', 'well', estavel=True, transporte=lambda *a, **k: self.fail('requisição inesperada'))

    def test_renovacao_expirada_bloqueia(self):
        self.saldo.stop()
        with patch('jarvis.voz_elevenlabs.consultar_saldo', return_value={
                'restante_informado': 30000, 'proxima_renovacao': int(time.time()) - 1, 'limite_cobranca_adicional': 0}):
            with self.assertRaises(VozIndisponivel):
                gerar('oi', 'well', transporte=lambda *a, **k: self.fail('requisição inesperada'))

    def test_300_acessos_cache_sem_novas_chamadas_ou_threads(self):
        chamadas = []
        def transporte(*a, **k):
            chamadas.append(1)
            return Resposta()
        gerar('oi', 'well', estavel=True, transporte=transporte)
        inicial = len(threading.enumerate())
        tracemalloc.start()
        antes = tracemalloc.get_traced_memory()[0]
        for _ in range(300):
            gerar('oi', 'well', estavel=True, transporte=transporte)
        depois = tracemalloc.get_traced_memory()[0]
        tracemalloc.stop()
        self.assertEqual(len(chamadas), 1)
        self.assertEqual(len(threading.enumerate()), inicial)
        self.assertLess(depois - antes, 2_000_000)

    def test_falha_reserva_e_bloqueia_duplicata(self):
        def falha(*args, **kwargs): raise TimeoutError()
        with self.assertRaises(VozIndisponivel): gerar('oi', 'well', transporte=falha)
        with self.assertRaises(VozIndisponivel): gerar('oi', 'well', transporte=lambda *a, **k: Resposta())
