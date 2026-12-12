import json,unittest
import time
from threading import Event,Thread
from unittest.mock import patch
from jarvis.confirmacao_fisica import executar_confirmado
from jarvis.eventos import GerenciadorEventos
from jarvis import ia,comandos_locais,laboratorio,ferramentas
from jarvis.emulador_esp32 import Emulador
from jarvis.serial_lab import ESP32Hardware,abrir_serial
from jarvis.gemeo import GerenciadorHardware,VirtualHardware

class TestRespostasConfirmadas(unittest.TestCase):
    def test_sucesso_so_depois_do_ack_correto(self):
        bus=GerenciadorEventos()
        def executar(nome, argumentos):
            bus.emitir('comando_fisico',id='outro',sucesso=True)
            bus.emitir('comando_fisico',id='certo',sucesso=True)
            return {'pendente':True,'id':'certo','simulado':False}
        r=executar_confirmado(executar,'ligar_luzes',{},bus,prazo_s=.2)
        self.assertTrue(r['confirmado_fisico']);self.assertEqual(r['luzes'],'ligadas')
    def test_timeout_e_rejeicao_nao_inventam_sucesso(self):
        bus=GerenciadorEventos()
        r=executar_confirmado(lambda *a:{'pendente':True,'id':'x'},'ligar_luzes',{},bus,prazo_s=.01)
        self.assertTrue(r['pendente']);self.assertFalse(r.get('sucesso',False))
        def negar(*a):
            bus.emitir('comando_fisico',id='x',sucesso=False)
            return {'pendente':True,'id':'x'}
        self.assertFalse(executar_confirmado(negar,'ligar_luzes',{},bus,prazo_s=.1)['sucesso'])
    def test_fala_natural_apos_confirmacao(self):
        bus=GerenciadorEventos()
        def executar(nome,args):
            bus.emitir('comando_fisico',id='x',sucesso=True)
            return {'pendente':True,'id':'x','simulado':False}
        with patch.object(ia,'eventos',bus),patch.object(ia,'executar_ferramenta',side_effect=executar):
            self.assertEqual(ia._responder_iluminacao('ligar_luzes'),'Liguei as luzes, senhor.')
        with patch.object(comandos_locais,'eventos',bus),patch.object(comandos_locais,'executar_ferramenta',side_effect=executar):
            self.assertEqual(comandos_locais.executar('ligue todos os leds'),'Liguei todos os LEDs, senhor.')

    def test_fluxo_serial_emulado_gera_respostas_apos_ack(self):
        bus=GerenciadorEventos();emu=Emulador();parar=Event()
        thread=Thread(target=emu.rodar,args=(parar,),daemon=True);thread.start()
        placa=ESP32Hardware(lambda:abrir_serial(emu.porta),bus,timeout=.3,heartbeat=.3)
        try:
            fim=time.monotonic()+4
            while not placa.status()['conectado'] and time.monotonic()<fim:time.sleep(.02)
            self.assertTrue(placa.status()['conectado'])
            hw=GerenciadorHardware(VirtualHardware(bus=bus),fisico=placa,modo='PHYSICAL')
            # O emulador é explicitamente simulado, mesmo percorrendo a serial real.
            with patch.object(laboratorio,'hardware',hw),patch.object(ia,'eventos',bus), \
                 patch.object(comandos_locais,'eventos',bus),patch.object(ferramentas,'eventos',bus):
                resposta=ia.conversar('ligue as luzes')
                self.assertIn('laboratório virtual',resposta.lower())
                self.assertEqual(placa.ler('helmet_eyes')['brightness']['valor'],255)
                anterior = placa.ler('arc')['brightness']['valor']
                resposta = ia.conversar('acenda tudo, menos o reator')
                self.assertIn('simula', resposta.lower())
                self.assertEqual(placa.ler('helmet_eyes')['brightness']['valor'],255)
                self.assertEqual(placa.ler('lab_lights')['brightness']['valor'],255)
                self.assertEqual(placa.ler('arc')['brightness']['valor'],anterior)
                resposta=ia.conversar('desligue tudo')
                self.assertNotIn('aguarda confirmação',resposta)
                for dev in ('helmet_eyes','arc','lab_lights'):
                    self.assertEqual(placa.ler(dev)['brightness']['valor'],0)
        finally:
            placa.fechar();parar.set();thread.join(2);emu.fechar()
