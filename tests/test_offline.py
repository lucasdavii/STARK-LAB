"""Contingência e conversação em isolamento: nenhuma chamada externa ou microfone."""
import contextlib
import importlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from queue import Empty
from threading import Event
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import speech_recognition as sr
from jarvis.contingencia import GerenciadorContingencia, Modalidade
from jarvis.eventos import GerenciadorEventos
from jarvis.reconhecimento_local import MotorReconhecimento
from jarvis.sessao_offline import SessaoOffline
from jarvis.conhecimento_offline import BaseConhecimento
from jarvis.conversa_offline import ConversaOffline
from jarvis.comandos_locais import interpretar, executar
from jarvis.contexto import Contexto
from jarvis import laboratorio


class TestContingencia(unittest.TestCase):
    def setUp(self):
        self.agora = 100.
        self.bus = GerenciadorEventos()
        self.probe = Mock(return_value=True)
        self.g = GerenciadorContingencia(self.bus, relogio=lambda: self.agora, probe=self.probe)
        for nome in ('stt:google', 'ia:a', 'ia:b'):
            self.g.registrar_remoto(nome)

    def test_falha_independente_cooldown_e_recuperacao(self):
        self.g.sucesso('stt:google', remoto=True)
        self.g.sucesso('ia:a', remoto=True)
        self.g.falha('ia:b', 'RateLimitError')
        self.assertEqual(self.g.modalidade(), Modalidade.ONLINE)
        self.g.falha('stt:google', 'RequestError')
        self.assertEqual(self.g.modalidade(), Modalidade.DEGRADED)
        self.assertTrue(self.g.status()['servicos']['internet']['disponivel'])
        self.assertFalse(self.g.pode_tentar('stt:google', remoto=True))
        self.agora += 9
        self.assertTrue(self.g.pode_tentar('stt:google', remoto=True))
        self.g.sucesso('stt:google', remoto=True)
        self.assertEqual(self.g.modalidade(), Modalidade.ONLINE)

    def test_perda_retorno_internet_sem_reiniciar(self):
        self.probe.return_value = False
        self.g.verificar_internet()
        self.assertEqual(self.g.modalidade(), Modalidade.OFFLINE)
        self.assertFalse(self.g.pode_tentar('ia:a', remoto=True))
        self.probe.return_value = True
        self.g.verificar_internet()
        self.assertTrue(self.g.pode_tentar('ia:a', remoto=True))
        self.assertEqual(self.g.modalidade(), Modalidade.DEGRADED)

    def test_sem_ia_configurada_permanece_degradado_com_internet(self):
        g = GerenciadorContingencia(self.bus)
        g.registrar_remoto('stt:google')
        g.sucesso('stt:google',remoto=True)
        self.assertEqual(g.modalidade(),Modalidade.DEGRADED)

    def test_manual_nao_sonda_e_nao_tenta_remoto(self):
        self.g.definir_offline(True)
        self.g.verificar_internet()
        self.probe.assert_not_called()
        self.assertFalse(self.g.pode_tentar('ia:a', remoto=True))
        self.assertTrue(self.g.pode_tentar('ia:local'))
        self.g.definir_offline(False)
        self.assertTrue(self.g.pode_tentar('ia:a', remoto=True))

    def test_hud_fila_limitada_aplicada_na_thread_principal(self):
        s = SessaoOffline(self.bus, offline=True)
        self.assertTrue(s.solicitar({'acao':'offline', 'ativo':False})['pendente'])
        self.assertTrue(s.saude.manual_offline)
        s.proximo()
        self.assertFalse(s.saude.manual_offline)
        for i in range(8):
            self.assertTrue(s.solicitar({'acao':'texto', 'texto':str(i)})['sucesso'])
        self.assertFalse(s.solicitar({'acao':'texto', 'texto':'extra'})['sucesso'])
        self.assertEqual(s.proximo(), '0')
        self.assertFalse(s.solicitar({'acao':'texto', 'texto':'x'*1001})['sucesso'])


class TestSTTOffline(unittest.TestCase):
    def setUp(self):
        self.g = GerenciadorContingencia(GerenciadorEventos())
        self.m = MotorReconhecimento(self.g, preferencia='google')
        self.m.local = Mock(carregado=True, tempo_carga_s=.1)
        self.m.local.transcrever.return_value = {'alternative':[{'transcript':'Jarvis ligue as luzes'}]}
        self.r = Mock()

    def test_stt_cai_mas_ia_permanece_disponivel(self):
        self.r.recognize_google.side_effect = sr.RequestError('teste')
        self.g.sucesso('ia:a', remoto=True)
        resultado = self.m.transcrever(self.r, object())
        self.assertIn('Jarvis', resultado['alternative'][0]['transcript'])
        self.assertTrue(self.g.status()['servicos']['internet']['disponivel'])
        self.assertEqual(self.m.ativo, 'faster-whisper')
        self.m.transcrever(self.r, object())
        self.assertEqual(self.r.recognize_google.call_count, 1)

    def test_manual_offline_e_modelo_ausente(self):
        self.g.definir_offline(True)
        self.m.local.transcrever.side_effect = OSError('modelo ausente')
        self.assertIsNone(self.m.transcrever(self.r, object()))
        self.r.recognize_google.assert_not_called()
        self.assertEqual(self.m.ativo, 'indisponivel')

    def test_google_recupera_apos_cooldown(self):
        agora = [0.]
        self.g.relogio = lambda: agora[0]
        self.r.recognize_google.side_effect = [TimeoutError(), {'alternative':[{'transcript':'voltou'}]}]
        self.m.transcrever(self.r, object())
        agora[0] = 100
        self.assertEqual(self.m.transcrever(self.r, object())['alternative'][0]['transcript'], 'voltou')
        self.assertEqual(self.m.ativo, 'google')

    def test_whisper_cache_local_filtros_e_ausencia_de_confidence_inventada(self):
        import numpy as np
        from jarvis.reconhecimento_local import FasterWhisperLocal
        modelo = Mock()
        modelo.transcribe.return_value = iter([
            NS(text='Jarvis ligue as luzes',avg_logprob=-.4,no_speech_prob=.1,compression_ratio=1.1),
            NS(text='texto sem confiança',avg_logprob=-1.2,no_speech_prob=.1,compression_ratio=1.),
        ]), NS()
        construtor = Mock(return_value=modelo)
        motor = FasterWhisperLocal('small',threads=2)
        audio = sr.AudioData(np.full(1600,1234,dtype=np.int16).tobytes(),16000,2)
        with patch.dict(sys.modules,{'faster_whisper':NS(WhisperModel=construtor)}):
            resultado = motor.transcrever(audio)
            motor.preparar()
        construtor.assert_called_once()
        self.assertTrue(construtor.call_args.kwargs['local_files_only'])
        self.assertEqual(construtor.call_args.kwargs['compute_type'],'int8')
        self.assertNotIn('confidence',resultado['alternative'][0])
        self.assertEqual(resultado['alternative'][0]['transcript'],'Jarvis ligue as luzes')
        self.assertFalse(resultado['transcricao_incerta'])
        self.assertFalse(modelo.transcribe.call_args.kwargs['condition_on_previous_text'])

    def test_whisper_sinaliza_transcricao_incerta_sem_descartar_texto(self):
        import numpy as np
        from jarvis.reconhecimento_local import FasterWhisperLocal
        motor = FasterWhisperLocal()
        motor._motor = Mock()
        motor._motor.transcribe.return_value = iter([
            NS(text='Já, desligar os luzes.',avg_logprob=-.92,
               no_speech_prob=.17,compression_ratio=.74),
        ]), NS()
        audio=sr.AudioData(np.full(1600,1234,dtype=np.int16).tobytes(),16000,2)
        resultado=motor.transcrever(audio)
        self.assertTrue(resultado['transcricao_incerta'])
        self.assertIn('desligar',resultado['alternative'][0]['transcript'])

    def test_silencio_digital_nao_chega_ao_decodificador(self):
        from jarvis.reconhecimento_local import FasterWhisperLocal
        motor = FasterWhisperLocal()
        motor._motor = Mock()
        self.assertIsNone(motor.transcrever(sr.AudioData(b'\0'*32000,16000,2)))
        motor._motor.transcribe.assert_not_called()


class TestDialogoEComandos(unittest.TestCase):
    def setUp(self):
        self.c = Contexto()
        self.addCleanup(self.c.fechar)
        self.m = ConversaOffline()

    def test_conhecimento_continuacao_e_troca_de_sessao(self):
        self.assertEqual(self.m.base.buscar('Quem é JARVIS?')[0]['id'],'jarvis')
        a = self.m.responder('Explique PWM', self.c, permitir_operacoes=False)
        self.c.adicionar('Explique PWM', a)
        b = self.m.responder('continue', self.c, permitir_operacoes=False)
        self.assertNotEqual(a,b)
        self.assertIn('PWM', b)
        self.c.nova_conversa()
        c = self.m.responder('continue', self.c, permitir_operacoes=False)
        self.assertNotIn('PWM', c)

    def test_continuidade_de_assunto_online(self):
        self.c.adicionar('Fale do Tony Stark', 'É o inventor da armadura.')
        texto = self.m.responder('explique melhor', self.c, permitir_operacoes=False)
        self.assertIn('Tony Stark', texto)

    def test_perguntas_encadeadas_sobre_projeto_esp32_e_internet(self):
        perguntas = ['O que é o STARK LAB?', 'Como funciona o STARK LAB?',
                     'E o ESP32?', 'Como ele se comunica com você?',
                     'E se faltar internet?']
        respostas = []
        for pergunta in perguntas:
            resposta = self.m.responder(pergunta,self.c,permitir_operacoes=False)
            self.c.adicionar(pergunta,resposta)
            respostas.append(resposta)
        self.assertIn('laboratório virtual',respostas[0])
        self.assertIn('voz',respostas[1])
        self.assertIn('microcontroladores',respostas[2])
        self.assertIn('mensagens versionadas',respostas[3])
        self.assertIn('comandos locais',respostas[4])
        self.assertNotIn('Não tenho informação local', ' '.join(respostas))

    def test_opiniao_personalidade_e_fallback_honesto(self):
        self.assertIn('STARK LAB',self.m.responder('Você acha esse projeto legal?',self.c))
        self.assertIn('sentimentos',self.m.responder('Como você se sente hoje?',self.c))
        resposta=self.m.responder('Algum texto confuso sem intenção clara',self.c)
        self.assertIn('não entendi',resposta.lower())

    def test_explica_falha_de_voz_com_fatos_locais(self):
        resposta=self.m.responder('Por que meu notebook não reconhece Jarvis?',self.c)
        self.assertIn('ventilador',resposta.lower())
        self.assertIn('Jarvis',resposta)

    def test_revisita_assunto_depois_de_mudar_de_topico(self):
        self.m.responder('Explique Python',self.c)
        self.m.responder('Explique PWM',self.c)
        resposta=self.m.responder('O que é Python?',self.c)
        self.assertIn('Python é uma linguagem',resposta)

    def test_desconhecido_nao_inventa(self):
        for q in ['Qual é a capital de Nárnia?', 'Quem ganhou o jogo ontem?', 'Quanto custa uma passagem para Marte?',
                  'Qual é a temperatura na superfície do Sol?']:
            self.assertFalse(self.m.base.buscar(q), q)
            self.assertRegex(self.m.responder(q,self.c), r'Não|não|lacuna')

    def test_humor_varia_e_nao_anuncia_offline(self):
        textos = [self.m.responder('conte uma piada',self.c) for _ in range(3)]
        self.assertEqual(len(set(textos)),3)
        self.assertFalse(any('offline' in t for t in textos))

    def test_parametros_compostos_e_texto_lcd(self):
        self.assertEqual(interpretar('ajuste o brilho do reator para vinte e cinco por cento'),
                         [('ajustar_brilho', {'dispositivo':'arc','brightness':64})])
        self.assertIsNone(interpretar('escreva no lcd: ciência e tecnologia'))
        self.assertEqual(interpretar('diminua o brilho do reator em zero por cento')[0][1]['delta'],0)
        self.assertEqual(len(interpretar('ligue as luzes e consulte a telemetria')),2)
        self.assertEqual(interpretar('desliga o reator')[0][1]['brightness'],0)

    def test_negativas_hipoteticas_incompletas_e_invalida_no_fim_nao_executam(self):
        with patch('jarvis.comandos_locais.executar_ferramenta') as chamar:
            for q in ['não ligue as luzes','se eu pedir ligue as luzes','ligue',
                      'ligue as luzes e toque um bip de 9999 ms', 'ligue as luzes e depois faça qualquer coisa',
                      'eu não disse pra você desligar as luzes',
                      'se eu disse pra você desligar as luzes',
                      'eu disse pra você desligar as luzes amanhã']:
                self.assertIsNone(executar(q),q)
            chamar.assert_not_called()

    def test_reparo_explicito_de_luzes_e_fala_garbled(self):
        self.assertEqual(interpretar('Eu disse pra você desligar as luzes.'), [('desligar_luzes',{})])
        self.assertEqual(interpretar('Eu pedi para você acender a luz do laboratório.'), [('ligar_luzes',{})])
        resposta=self.m.responder('Já vi-se desligar, sluzi-se do laboratório.',self.c)
        self.assertIn('Não alterei nada',resposta)

    def test_pedidos_naturais_de_luzes_sem_perder_protecoes(self):
        for frase in ('quero desligar as luzes',
                      'eu quero que você desligue as luzes',
                      'você consegue desligar as luzes pra mim',
                      'preciso que você desligue a luz do laboratório'):
            with self.subTest(frase=frase):
                self.assertEqual(interpretar(frase), [('desligar_luzes', {})])
        for frase in ('eu não quero desligar as luzes',
                      'se eu quiser desligar as luzes',
                      'eu quero que você não desligue as luzes',
                      'quero desligar as luzes amanhã'):
            with self.subTest(frase=frase):
                self.assertIsNone(interpretar(frase))

    def test_stream_nunca_executa_operacoes(self):
        with patch('jarvis.conversa_offline.executar_comando') as chamar:
            self.m.responder('ligue as luzes',self.c,permitir_operacoes=False)
        chamar.assert_not_called()

    def test_sequencia_deduplica_e_para_apos_ack_pendente(self):
        with patch('jarvis.comandos_locais.executar_ferramenta', return_value={'pendente':True}) as chamar:
            texto = executar('ligue as luzes e ligue as luzes e consulte a telemetria')
        self.assertEqual(chamar.call_count,1)
        self.assertIn('aguarda confirmação',texto)


class TestIAOffline(unittest.TestCase):
    def setUp(self):
        with patch('dotenv.load_dotenv'), patch.dict('os.environ', {}, clear=True):
            self.ia = importlib.import_module('jarvis.ia')
        self.c = Contexto()
        self.addCleanup(self.c.fechar)
        for nome, valor in [('contexto',self.c),('historico',self.c.historico),
                            ('PROVEDORES',[]),('contingencia',None),('motor_offline',ConversaOffline()),
                            ('_foco_luzes_ate',0),('_confirmacao_luzes',None)]:
            self.enterContext(patch.object(self.ia,nome,valor))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def test_sem_provedores_conversa_e_memoria(self):
        self.assertIn('guardada',self.ia.conversar('lembre-se de que prefiro a voz Jeff'))
        self.assertIn('Jeff',self.ia.conversar('o que você lembra sobre voz'))
        texto = self.ia.conversar('Explique Python')
        self.assertIn('Python',texto)
        self.assertIn('Python',self.ia.conversar('continue'))

    def test_stream_cancelado_nao_emite(self):
        cancelar = Event()
        cancelar.set()
        emitir = Mock()
        self.ia.transmitir_conversa('fale do Tony Stark', emitir,cancelar)
        emitir.assert_not_called()

    def test_nao_repete_comando_apos_falha_de_provedor(self):
        from tests.test_personalidade import provedor, resposta, chamada
        p, criar = provedor('Teste', [resposta(None,chamada('ligar_luzes')), RuntimeError('queda')])
        p2, segundo = provedor('Outro', [])
        self.ia.PROVEDORES = [p,p2]
        with patch.object(self.ia,'executar_ferramenta',return_value={'sucesso':True,'simulado':True,'luzes':'ligadas'}) as chamar:
            texto = self.ia.conversar('ligue as luzes e consulte a temperatura')
        self.assertEqual(chamar.call_count,1)
        segundo.assert_not_called()
        self.assertIn('falha',texto)

    def test_manual_offline_nao_chama_provedor_e_nao_perde_contexto(self):
        from tests.test_personalidade import provedor
        p, criar = provedor('Teste', [])
        self.ia.PROVEDORES = [p]
        self.c.adicionar('Explique Python','Uma linguagem de programação.')
        g = GerenciadorContingencia(GerenciadorEventos(),offline=True)
        self.ia.configurar_inteligencia_offline(g)
        self.assertIn('Python',self.ia.conversar('continue'))
        criar.assert_not_called()

    def test_todas_ferramentas_encaminhadas_sincronamente_com_voz(self):
        for texto in ['toque um bip','consulte a distância','consulte as automações',
                      'ligue os indicadores do pedestal','desligue o reator',
                      'ligue a iluminação geral',
                      'Eu disse pra você desligar as luzes.']:
            self.assertFalse(self.ia.pode_transmitir(texto),texto)

    def test_reparo_de_luzes_executa_offline(self):
        laboratorio.configurar('VIRTUAL',proativo=False)
        self.addCleanup(laboratorio.fechar)
        laboratorio.ligar_luzes()
        resposta=self.ia.conversar('Eu disse pra você desligar as luzes.')
        self.assertIn('desligadas',resposta)
        self.assertFalse(laboratorio.consultar_estado()['luzes'])

    def test_contingencia_automaticamente_conversa_e_recupera(self):
        from tests.test_personalidade import provedor, resposta
        from openai import APIConnectionError
        erro = APIConnectionError(request=Mock(headers={}))
        p, criar = provedor('Teste',[erro,resposta('Continuamos falando de Python.')])
        self.ia.PROVEDORES = [p]
        agora = [10.]
        g = GerenciadorContingencia(GerenciadorEventos(),relogio=lambda:agora[0])
        self.ia.configurar_inteligencia_offline(g)
        self.assertIn('Python',self.ia.conversar('Explique Python'))
        self.assertEqual(criar.call_count,1)
        self.ia.conversar('continue')
        self.assertEqual(criar.call_count,1)
        agora[0] += 61
        self.assertIn('Continuamos',self.ia.conversar('continue'))
        self.assertEqual(criar.call_count,2)
        mensagens = criar.call_args.kwargs['messages']
        self.assertTrue(any(m.get('content')=='Explique Python' for m in mensagens))


class TestMainOfflineReal(unittest.TestCase):
    def test_texto_hud_atende_fila_com_terminal_fechado(self):
        script = '''
import sys,runpy,time,socket
from threading import Thread
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0,'jarvis')
class Simulador:
 def __init__(self,bus,lab):
  self.processo=SimpleNamespace(poll=lambda:None)
  def entradas():
   time.sleep(.2)
   for texto in ['Explique Python','encerrar sistema']:
    lab.controle_hud({'tipo':'inteligencia','acao':'texto','texto':texto})
  Thread(target=entradas,daemon=True).start()
 def fechar(self):pass
sys.argv=['main.py','--offline','--texto','--simulador','--sem-avisos','--sem-memoria-persistente']
with patch.dict(sys.modules,{'simulador_servico':SimpleNamespace(Simulador=Simulador)}), patch.object(socket.socket,'connect',side_effect=AssertionError('rede proibida')):
 runpy.run_path('jarvis/main.py',run_name='__main__')
'''
        r=subprocess.run([sys.executable,'-c',script],input='',text=True,capture_output=True,timeout=15)
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertIn('Python é uma linguagem',r.stdout)
        self.assertIn('Encerrando o sistema',r.stdout)

    def test_terminal_sem_chaves_sem_rede_reposo_memoria_e_ferramentas(self):
        # Processo isolado com todos os sockets de saída bloqueados por asserção.
        script = '''
import socket,runpy,sys
from unittest.mock import patch
sys.path.insert(0,'jarvis')
sys.argv=['main.py','--offline','--texto','--sem-avisos','--banco-memoria',sys.argv[1]]
with patch('dotenv.load_dotenv'), patch.dict('os.environ',{},clear=True), patch.object(socket.socket,'connect',side_effect=AssertionError('rede proibida')):
 runpy.run_path('jarvis/main.py',run_name='__main__')
'''
        with tempfile.TemporaryDirectory() as pasta:
            r=subprocess.run([sys.executable,'-c',script,str(Path(pasta,'memoria.sqlite'))],
                input='Boa noite\nExplique Python\nentre em repouso\nJarvis volte\nligue as luzes\ndesligue\n'
                      'lembre-se de que prefiro a voz Jeff\no que você lembra sobre voz\nencerrar sistema\n',
                text=True,capture_output=True,timeout=15)
        self.assertEqual(r.returncode,0,r.stderr)
        for trecho in ['Boa noite','Em Python, o projeto separa','luzes foram ligadas','luzes foram desligadas','Jeff','Encerrando o sistema']:
            self.assertIn(trecho,r.stdout)


class TestDiagnosticoOffline(unittest.TestCase):
    def test_wer_detecta_substituicao_exclusao_e_insercao(self):
        from jarvis.diagnostico_offline import distancia_palavras
        self.assertEqual(distancia_palavras('ligue as luzes','ligue o reator agora'),(3,3))
        self.assertEqual(distancia_palavras('Jarvis, boa noite!','jarvis boa noite'),(0,3))

    def test_inexistente_nao_se_transforma_em_telemetria(self):
        from jarvis.comandos_locais import _descrever
        t=_descrever('consultar_estado',{'luzes':None,'temperatura':None,'umidade':None,'simulado':False})
        self.assertNotIn('None',t)
        self.assertIn('indisponível',t)
        self.assertNotIn('Na simulação',t)


if __name__ == '__main__':
    unittest.main()
