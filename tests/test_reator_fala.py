import time
import unittest
from threading import Event, Thread
from unittest.mock import patch
from jarvis import laboratorio, comandos_locais
from jarvis.emulador_esp32 import Emulador
from jarvis.eventos import GerenciadorEventos
from jarvis.gemeo import GerenciadorHardware, VirtualHardware
from jarvis.serial_lab import ESP32Hardware, abrir_serial
from jarvis.iluminacao import executar
from jarvis.eventos import Estado

class ReatorFala(unittest.TestCase):
    def test_variacao_falada_los_leds(self):
        p=comandos_locais.preparar_comando('acenda los leds')
        plano=comandos_locais.interpretar(p)
        self.assertEqual([(d['dispositivo'], d['brightness']) for _,d in plano], [('helmet_eyes',255),('arc',255),('lab_lights',255)])

    def test_restauracao_e_prioridade_manual(self):
        emu=Emulador(); parar=Event(); th=Thread(target=emu.rodar,args=(parar,),daemon=True);th.start()
        b=ESP32Hardware(lambda:abrir_serial(emu.porta),GerenciadorEventos(),timeout=.3,heartbeat=.3)
        def read():
            _,f=b.solicitar('arc','read',{});return f.result(timeout=3)['payload']['brightness']
        def waitval(v):
            end=time.monotonic()+3
            while time.monotonic()<end:
                if read()==v:return
                time.sleep(.04)
            self.fail(f'Não chegou ao PWM {v}')
        try:
            end=time.monotonic()+4
            while not b.status()['conectado'] and time.monotonic()<end:time.sleep(.02)
            self.assertTrue(b.status()['conectado'])
            hw=GerenciadorHardware(VirtualHardware(),fisico=b,modo='PHYSICAL')
            with patch.object(laboratorio,'hardware',hw):
                _,f=b.solicitar('arc','set_brightness',{'brightness':70});self.assertTrue(f.result(timeout=3)['success'])
                visual=laboratorio.OlhosReativos();visual.sincronizar(True)
                end=time.monotonic()+3
                while visual._original is None and time.monotonic()<end:
                    visual.atualizar(210);time.sleep(.03)
                self.assertEqual(visual._original,70);waitval(210)
                visual.sincronizar(False);waitval(70)
                visual.sincronizar(True)
                end=time.monotonic()+3
                while visual._original is None and time.monotonic()<end:
                    visual.atualizar(190);time.sleep(.03)
                waitval(190)
                resposta=hw.operar('arc','set_brightness',{'brightness':33})
                self.assertTrue(resposta.get('pendente'));waitval(33)
                visual.atualizar(240);visual.sincronizar(False);time.sleep(.15)
                self.assertEqual(read(),33)
        finally:
            b.fechar();parar.set();th.join(2);emu.fechar()

    def test_eventos_de_audio_acendem_e_restauram(self):
        emu=Emulador(); parar_emu=Event(); emu_thread=Thread(target=emu.rodar,args=(parar_emu,),daemon=True);emu_thread.start()
        bus=GerenciadorEventos(); b=ESP32Hardware(lambda:abrir_serial(emu.porta),bus,timeout=.3,heartbeat=.3)
        parar=Event(); thread=None
        try:
            fim=time.monotonic()+4
            while not b.status()['conectado'] and time.monotonic()<fim:time.sleep(.02)
            self.assertTrue(b.status()['conectado'])
            hw=GerenciadorHardware(VirtualHardware(),fisico=b,modo='PHYSICAL')
            with patch.object(laboratorio,'hardware',hw):
                thread=Thread(target=executar,args=(bus,laboratorio.OlhosReativos(),parar),daemon=True);thread.start()
                time.sleep(.1);bus.mudar(Estado.SPEAKING);bus.emitir('reproducao_inicio')
                bus.emitir('audio_intensidade',rms=.3,duracao_s=.7,instante_reproducao_s=time.monotonic())
                fim=time.monotonic()+3; leituras=[]
                while time.monotonic()<fim:
                    _,f=b.solicitar('arc','read',{});leituras.append(f.result(timeout=3)['payload']['brightness'])
                    if leituras[-1]>0:break
                    time.sleep(.03)
                self.assertTrue(any(v>0 for v in leituras),leituras)
                bus.emitir('reproducao_fim');bus.mudar(Estado.IDLE)
                fim=time.monotonic()+3
                while time.monotonic()<fim:
                    _,f=b.solicitar('arc','read',{})
                    if f.result(timeout=3)['payload']['brightness']==0:break
                    time.sleep(.03)
                else:self.fail('Reator não voltou ao valor anterior')
                parar.set();thread.join(2)
        finally:
            parar.set()
            if thread:thread.join(2)
            b.fechar();parar_emu.set();emu_thread.join(2);emu.fechar()
