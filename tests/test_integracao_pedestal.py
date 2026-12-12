import time, unittest
from threading import Event, Thread
from unittest.mock import patch
from jarvis import laboratorio, ferramentas
from jarvis.eventos import GerenciadorEventos
from jarvis.gemeo import GerenciadorHardware, VirtualHardware
from jarvis.emulador_esp32 import Emulador
from jarvis.serial_lab import ESP32Hardware, abrir_serial

class IntegracaoPedestal(unittest.TestCase):
    def test_animacao_da_voz_nao_altera_canais(self):
        with patch.object(laboratorio, 'hardware') as hw:
            visual=laboratorio.OlhosReativos()
            for valor in (0, 50, 255, 0): visual.atualizar(valor)
            visual.fechar()
            hw.operar.assert_not_called()
    def test_destinos_dos_comandos(self):
        self.assertEqual(ferramentas.ordem_dispositivo('ligue o reator')[1]['dispositivo'],'arc')
        self.assertEqual(ferramentas.ordem_dispositivo('ligue as luzes brancas')[1]['dispositivo'],'lab_lights')
        self.assertEqual(ferramentas.ordem_dispositivo('ligue as luzes vermelhas')[1]['dispositivo'],'helmet_eyes')
        hw=GerenciadorHardware(VirtualHardware())
        with patch.object(laboratorio,'hardware',hw):
            self.assertTrue(laboratorio.ligar_luzes()['sucesso'])
            self.assertEqual(hw.operar('helmet_eyes','read',{})['leituras']['brightness']['valor'],255)
            self.assertEqual(hw.operar('lab_lights','read',{})['leituras']['brightness']['valor'],0)
    def test_alerta_sonoro_usa_audio_local(self):
        with patch('jarvis.falar.reproduzir',return_value=1) as reproduzir, patch.object(laboratorio,'hardware') as hw:
            r=laboratorio.alerta_sonoro(100)
            self.assertTrue(r['sucesso']); reproduzir.assert_called_once(); hw.operar.assert_not_called()
    def test_serial_pty_preserva_tres_estados_e_resposta(self):
        emu=Emulador(); parar=Event(); th=Thread(target=emu.rodar,args=(parar,),daemon=True);th.start()
        placa=ESP32Hardware(lambda:abrir_serial(emu.porta),GerenciadorEventos(),timeout=.3,heartbeat=.3)
        try:
            fim=time.monotonic()+4
            while not placa.status()['conectado'] and time.monotonic()<fim: time.sleep(.02)
            self.assertTrue(placa.status()['conectado'])
            for i,dev in enumerate(('helmet_eyes','arc','lab_lights')):
                _,f=placa.solicitar(dev,'set_brightness',{'brightness':50+i*40});r=f.result(timeout=3)
                self.assertTrue(r['success']);self.assertEqual(r['payload']['brightness'],50+i*40)
            for dev,valor in (('helmet_eyes',50),('arc',90),('lab_lights',130)):
                _,f=placa.solicitar(dev,'read',{});self.assertEqual(f.result(timeout=3)['payload']['brightness'],valor)
            _,f=placa.solicitar('ldr','read',{});self.assertIn('luminosidade',f.result(timeout=3)['payload'])
        finally:
            placa.fechar();parar.set();th.join(2);emu.fechar()
