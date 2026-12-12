import time
import unittest
from threading import Event
from unittest.mock import Mock, patch

from jarvis import laboratorio
from jarvis.apresentacao import ControladorApresentacao
from jarvis.eventos import GerenciadorEventos
from jarvis.rotinas import GerenciadorRotinas


class TestApresentacao(unittest.TestCase):
    def setUp(self):
        audio = patch('jarvis.falar.reproduzir', return_value=1)
        audio.start()
        self.addCleanup(audio.stop)
        laboratorio.configurar('VIRTUAL',proativo=False)
        self.bus=GerenciadorEventos()
        self.rotinas=GerenciadorRotinas(self.bus,laboratorio)
        self.falas=[]
        self.a=ControladorApresentacao(self.bus,laboratorio,self.rotinas,
            falar=self.falas.append,configuracao={'duracoes':{'presenca':.2}})
        self.addCleanup(self.a.fechar)
        self.addCleanup(self.rotinas.fechar)
        self.addCleanup(laboratorio.fechar)

    def aguardar(self,estado,limite=5):
        fim=time.monotonic()+limite
        while time.monotonic()<fim:
            if self.a.painel()['estado']==estado:return
            time.sleep(.01)
        self.fail('Estado não atingido: '+estado+'; atual='+str(self.a.painel()))

    def test_fluxo_offline_telemetria_origem_e_interacao(self):
        self.assertIn('iniciada',self.a.comando('Inicie a apresentação'))
        self.aguardar('INTERATIVO')
        painel=self.a.painel()
        self.assertEqual(len(painel['resultados']),7)
        self.assertTrue(any('Luminosidade:' in fala and 'simulada' in fala for fala in self.falas))
        self.assertNotIn('lcd',laboratorio.hardware.diagnostico()['dispositivos'])
        self.assertNotIn('dht22',laboratorio.hardware.diagnostico()['dispositivos'])
        self.assertIn('interação',self.falas[-1])
        self.assertIsNotNone(painel['duracao_demo_s'])
        self.assertIn('encerrada',self.a.comando('Encerre a apresentação'))
        self.assertEqual(self.a.painel()['estado'],'ENCERRADO')

    def test_cancelar_pausar_navegar_e_reiniciar(self):
        self.a.iniciar('livre')
        self.assertIn('pausada',self.a.controlar('pausar'))
        self.assertEqual(self.a.painel()['estado'],'PAUSADO')
        self.assertIn('retomada',self.a.controlar('continuar'))
        self.assertIn('ajustada',self.a.controlar('avancar'))
        self.assertIn('ajustada',self.a.controlar('voltar'))
        self.assertIn('cancelada',self.a.controlar('cancelar'))
        self.aguardar('CANCELADO')
        self.assertIn('iniciada',self.a.iniciar('padrao'))

    def test_sensores_indisponiveis_e_falha_de_tts_seguem(self):
        laboratorio.virtual.disponiveis['ldr']=False
        self.addCleanup(laboratorio.virtual.disponiveis.__setitem__,'ldr',True)
        self.a.falar=Mock(side_effect=RuntimeError('tts'))
        self.a.iniciar('padrao')
        self.aguardar('INTERATIVO')
        self.assertEqual(len(self.a.painel()['resultados']),7)

    def test_hud_e_configuracao_rejeita_valores_invalidos(self):
        laboratorio.motor_apresentacao=self.a
        self.addCleanup(setattr,laboratorio,'motor_apresentacao',None)
        self.assertTrue(laboratorio.controle_hud({'tipo':'apresentacao','acao':'iniciar'})['sucesso'])
        self.assertTrue(laboratorio.controle_hud({'tipo':'apresentacao','acao':'cancelar'})['sucesso'])
        with self.assertRaises(ValueError):
            ControladorApresentacao(self.bus,laboratorio,self.rotinas,falar=lambda _:None,
                                    configuracao={'ordem':['abertura','abertura']})

    def test_controles_sem_palavra_de_ativacao_durante_apresentacao(self):
        self.assertEqual(self.a.interpretar_comando('Pule a demonstração'),('controle','pular'))
        self.assertEqual(self.a.interpretar_comando('Jarvis, volte a etapa'),('controle','voltar'))
        self.assertIsNone(self.a.interpretar_comando('Ligue as luzes'))

    def test_modo_livre_espera_comando_e_volta_da_interacao(self):
        self.a.iniciar('livre')
        self.aguardar('PAUSADO')
        self.assertEqual(self.a.painel()['resultados'][0]['etapa'],'abertura')
        self.a.controlar('interativo')
        self.aguardar('INTERATIVO')
        self.a.controlar('voltar')
        self.aguardar('PAUSADO')
        self.assertEqual(self.a.painel()['resultados'][-1]['etapa'],'diagnostico')

    def test_hardware_fisico_ausente_nao_declara_atuacao(self):
        laboratorio.configurar('PHYSICAL',proativo=False)
        self.a.iniciar('padrao')
        self.aguardar('INTERATIVO')
        self.assertTrue(any('sem confirmação física' in fala for fala in self.falas))
        self.assertTrue(any('indisponível' in fala.lower() for fala in self.falas))

    def test_configuracao_intensidade_e_sem_bip(self):
        self.a.fechar()
        self.a=ControladorApresentacao(self.bus,laboratorio,self.rotinas,falar=self.falas.append,
            configuracao={'intensidade':.5,'volume_efeitos':0,'duracoes':{'presenca':0}})
        self.a.iniciar()
        self.aguardar('INTERATIVO')
        registros=[x for h in self.rotinas.historico for x in h['acoes']]
        self.assertFalse(any(x['funcao']=='alerta_sonoro' for x in registros))
        self.assertTrue(any(x['resultado'].get('brightness')==110 for x in registros))

    def test_pular_interrompe_audio_e_nao_gera_fala_extra_da_rotina(self):
        iniciou=Event()
        interrompeu=Event()
        extras=[]
        self.rotinas.resposta=extras.append
        def fala(_texto):
            iniciou.set()
            if self.a.cancelamento_audio.wait(1):interrompeu.set()
        self.a.falar=fala
        self.a.iniciar('padrao')
        self.assertTrue(iniciou.wait(2))
        self.a.controlar('pular')
        self.assertTrue(interrompeu.wait(1))
        self.aguardar('INTERATIVO',limite=9)
        self.assertEqual(extras,[])

    def test_pausa_interrompe_e_retoma_etapa_atual(self):
        iniciou=Event()
        def fala(_texto):
            iniciou.set()
            self.a.cancelamento_audio.wait(.5)
        self.a.falar=fala
        self.a.iniciar('padrao')
        self.assertTrue(iniciou.wait(2))
        self.a.controlar('pausar')
        self.aguardar('PAUSADO')
        self.assertTrue(self.a.cancelamento_audio.is_set())
        self.a.controlar('continuar')
        self.aguardar('INTERATIVO',limite=9)
        etapas=[r['etapa'] for r in self.a.painel()['resultados']]
        self.assertEqual(etapas[:2],['abertura','abertura'])

    def test_encerramento_mantem_efeitos_configurados_sem_fala_extra(self):
        self.a.fechar()
        extras=[]
        self.rotinas.resposta=extras.append
        self.a=ControladorApresentacao(self.bus,laboratorio,self.rotinas,
            falar=lambda _:self.a.parar.wait(.5),configuracao={'intensidade':.5,'volume_efeitos':0})
        self.a.iniciar()
        self.assertIn('encerrada',self.a.controlar('encerrar'))
        limite=time.monotonic()+3
        while not any(h['nome']=='encerramento visual' for h in self.rotinas.historico) and time.monotonic()<limite:
            time.sleep(.01)
        fim=next(h for h in self.rotinas.historico if h['nome']=='encerramento visual')
        self.assertFalse(any(x['funcao']=='alerta_sonoro' for x in fim['acoes']))
        self.assertTrue(any(x['resultado'].get('brightness')==35 for x in fim['acoes']))
        self.assertEqual(extras,[])


if __name__=='__main__':unittest.main()
