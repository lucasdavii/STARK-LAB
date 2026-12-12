import json
import unittest
import time
from types import SimpleNamespace
from threading import Event, Thread
from unittest.mock import Mock, patch

from jarvis import apresentacao, laboratorio, ferramentas
from jarvis.emulador_esp32 import Emulador
from jarvis.serial_lab import ESP32Hardware, abrir_serial
from jarvis.gemeo import GerenciadorHardware, VirtualHardware
from jarvis.eventos import GerenciadorEventos


class TestApresentacaoCurta(unittest.TestCase):
    def setUp(self):
        self.bus = GerenciadorEventos()
        self.falas = []
        lab = SimpleNamespace(hardware=SimpleNamespace(modo=SimpleNamespace(value='PHYSICAL')))
        self.rotinas = Mock()
        self.rotinas.painel.return_value = {'ativa': None}
        self.controller = apresentacao.ControladorApresentacao(
            self.bus, lab, self.rotinas, falar=self.falas.append, voz_ativada=True)

    def test_ordem_espera_e_confirmacao_sem_piscar(self):
        chamadas = []
        def executar(nome, dados):
            args = json.loads(dados)
            chamadas.append((nome, args))
            self.bus.emitir('comando_fisico', id=str(len(chamadas)), sucesso=True)
            return {'pendente': True, 'id': str(len(chamadas)), 'simulado': False}
        self.assertEqual(self.controller.interpretar_comando('Jarvis, ativar modo apresentação'), ('iniciar', 'vitrine'))
        with patch.object(apresentacao, 'executar_ferramenta', side_effect=executar), \
             patch.object(self.controller.parar, 'wait', return_value=False) as espera:
            self.controller._ciclo_vitrine()
        self.assertEqual(chamadas, [
            ('ajustar_brilho', {'dispositivo': 'helmet_eyes', 'brightness': 0}),
            ('ajustar_brilho', {'dispositivo': 'helmet_eyes', 'brightness': 255})])
        espera.assert_called_once_with(3)
        self.assertIn('sou o JARVIS', self.falas[0])
        self.assertIn('Demonstração concluída', self.falas[-1])
        self.assertEqual(self.controller.estado, 'ENCERRADO')
        self.rotinas.iniciar.assert_not_called()

    def test_sem_confirmacao_para_e_nao_afirma_conclusao(self):
        with patch.object(apresentacao, 'executar_ferramenta', return_value={'pendente': True}) as enviar:
            self.controller._ciclo_vitrine()
        enviar.assert_called_once()
        self.assertTrue(any('Não consegui confirmar' in f for f in self.falas))
        self.assertFalse(any('Demonstração concluída' in f for f in self.falas))

    def test_cancelamento_depois_de_desligar_nao_religa(self):
        def executar(nome, dados):
            self.bus.emitir('comando_fisico', id='1', sucesso=True)
            return {'pendente': True, 'id': '1', 'simulado': False}
        with patch.object(apresentacao, 'executar_ferramenta', side_effect=executar) as enviar, \
             patch.object(self.controller.parar, 'wait', return_value=True):
            self.controller._ciclo_vitrine()
        enviar.assert_called_once()

    def test_falha_de_voz_nao_bloqueia_o_programa(self):
        self.controller.falar = Mock(side_effect=Exception('voz indisponível'))
        with patch.object(apresentacao, 'executar_ferramenta', return_value={'sucesso': False}) as enviar:
            self.controller._ciclo_vitrine()
        enviar.assert_called_once()
        self.assertEqual(self.controller.estado, 'ENCERRADO')

    def test_comando_inicia_thread_e_permite_repetir(self):
        with patch.object(self.controller, '_ciclo_vitrine', side_effect=lambda: setattr(self.controller, 'estado', 'ENCERRADO')):
            self.assertEqual(self.controller.comando('Ativar modo apresentação'), 'Apresentação iniciada.')
            self.controller.thread.join(1)
            self.assertEqual(self.controller.comando('Ative o modo apresentação'), 'Apresentação iniciada.')
            self.controller.thread.join(1)

    def test_duas_ordens_passam_pela_serial_emulada(self):
        bus, emu, parar = GerenciadorEventos(), Emulador(), Event()
        thread = Thread(target=emu.rodar, args=(parar,), daemon=True)
        thread.start()
        placa = ESP32Hardware(lambda: abrir_serial(emu.porta), bus, timeout=.3, heartbeat=.3)
        try:
            limite = time.monotonic() + 4
            while not placa.status()['conectado'] and time.monotonic() < limite:
                time.sleep(.02)
            self.assertTrue(placa.status()['conectado'])
            hw = GerenciadorHardware(VirtualHardware(bus=bus), fisico=placa, modo='PHYSICAL')
            outros = {d: placa.ler(d)['brightness']['valor'] for d in ('arc', 'lab_lights')}
            controlador = apresentacao.ControladorApresentacao(bus, SimpleNamespace(hardware=hw),
                                                               self.rotinas, falar=self.falas.append)
            with patch.object(laboratorio, 'hardware', hw), patch.object(ferramentas, 'eventos', bus), \
                 patch.object(controlador.parar, 'wait', return_value=False):
                controlador._ciclo_vitrine()
            self.assertEqual(placa.ler('helmet_eyes')['brightness']['valor'], 255)
            for dispositivo, anterior in outros.items():
                self.assertEqual(placa.ler(dispositivo)['brightness']['valor'], anterior)
            self.assertIn('Demonstração concluída', self.falas[-1])
        finally:
            placa.fechar()
            parar.set()
            thread.join(2)
            emu.fechar()
