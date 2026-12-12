import sys
import threading
import time
import unittest
from unittest.mock import patch

from jarvis import ferramentas, laboratorio
from jarvis.automacoes import Automacoes
from jarvis.emulador_esp32 import Emulador
from jarvis.eventos import GerenciadorEventos
from jarvis.gemeo import GerenciadorHardware, Telemetria, VirtualHardware
from jarvis.serial_lab import ESP32Hardware, Linhas, abrir_serial, codificar, decodificar, mensagem


def esperar(condicao, prazo=3):
    fim = time.monotonic() + prazo
    while time.monotonic() < fim:
        if condicao():
            return True
        time.sleep(.015)
    return False


class TestGemeoDigital(unittest.TestCase):
    def setUp(self):
        self.agora = 0
        self.bus = GerenciadorEventos()
        self.virtual = VirtualHardware(bus=self.bus, relogio=lambda: self.agora)
        self.hardware = GerenciadorHardware(self.virtual, relogio=lambda: self.agora)

    def test_registro_cenarios_disponibilidade_e_operacoes(self):
        self.assertEqual(len(self.hardware.diagnostico()["dispositivos"]), 6)
        for dev, acao, campo, valor in [
            ("helmet_eyes", "set_brightness", "brightness", 80),
            ("arc", "set_brightness", "brightness", 149),
            ("lab_lights", "set_brightness", "brightness", 100),
        ]:
            r = self.hardware.operar(dev, acao, {campo: valor})
            self.assertTrue(r["sucesso"] and r["simulado"])
            self.assertEqual(self.virtual.ler(dev)[campo]["valor"], valor)
        self.agora = 1
        self.assertFalse(self.hardware.operar("buzzer", "beep", {"alerta_ms":100})["sucesso"])
        self.virtual.ajustar("umidade", 79.5)
        self.assertEqual(self.virtual.ler("dht22")["umidade"]["valor"], 79.5)
        self.virtual.cenario("sensor_desconectado")
        self.assertIsNone(self.virtual.ler("hc_sr04")["distancia"]["valor"])
        self.virtual.cenario("falha_comunicacao")
        self.assertFalse(self.virtual.ler("esp32")["conectado"]["valor"])
        self.assertFalse(self.hardware.operar("arc", "set_brightness", {"brightness": 0})["sucesso"])
        self.virtual.cenario("reconexao")
        self.assertTrue(self.virtual.ler("dht22")["umidade"]["valido"])

    def test_ferramentas_validam_e_preservam_facade_antiga(self):
        with patch.object(laboratorio, "hardware", self.hardware):
            erro = ferramentas.executar_ferramenta("ajustar_brilho", '{"dispositivo":"arc","brightness":true}')
            self.assertFalse(erro["sucesso"])
            self.assertFalse(ferramentas.executar_ferramenta("consultar_temperatura", "{}")["sucesso"])
            self.assertTrue(ferramentas.executar_ferramenta("ligar_luzes", "{}")["sucesso"])
            self.assertTrue(laboratorio.consultar_estado()["luzes"])
            nome, argumentos = ferramentas.ordem_dispositivo("Diminua a intensidade do reator.")
            self.hardware.operar("arc", "set_brightness", {"brightness": 200})
            self.assertEqual(ferramentas.FUNCOES[nome](**argumentos)["brightness"], 168)

    def test_hibrido_sem_fallback_e_dados_vencidos(self):
        hw = GerenciadorHardware(self.virtual, modo="HYBRID", virtuais=("ldr",))
        self.assertTrue(hw.operar("ldr", "read", {})["simulado"])
        self.assertFalse(hw.operar("dht22", "read", {})["sucesso"])
        self.assertFalse(hw.operar("dht22", "read", {})["simulado"])
        telemetria = Telemetria("física", lambda: self.agora)
        for i in range(300):
            telemetria.guardar("dht22", {"temperatura": 35})
        self.assertEqual(len(telemetria.historico("dht22", "temperatura")), 64)
        self.agora = 11
        self.assertIsNone(telemetria.leitura("dht22", "temperatura", True, ttl=10)["valor"])

    def test_presenca_histerese_cooldown_prioridade_manual_e_alertas(self):
        automacoes = Automacoes(self.hardware, self.bus, lambda: self.agora)
        automacoes.configurar("iluminacao", True)
        self.virtual.cenario("visitante")
        automacoes.ciclo()
        self.assertEqual(len(automacoes.regras["presenca"].historico), 0)
        for _ in range(15):
            automacoes.ciclo()
        self.assertEqual(len(automacoes.regras["presenca"].historico), 1)
        self.assertIn("Na simulação", automacoes.aviso())
        self.virtual.cenario("escuro")
        self.hardware.operar("helmet_eyes", "set_brightness", {"brightness": 1})
        automacoes.ciclo()
        self.assertEqual(self.virtual.ler("helmet_eyes")["brightness"]["valor"], 1)
        self.agora = 61
        automacoes.ciclo()
        self.assertEqual(self.virtual.ler("helmet_eyes")["brightness"]["valor"], 190)
        self.assertNotIn("temperatura", automacoes.regras)
        self.virtual.cenario("sensor_desconectado")
        automacoes.ciclo()
        self.assertEqual(len(automacoes.regras["diagnostico"].historico), 0)
        self.virtual.disponiveis["ldr"] = False
        automacoes.ciclo()
        self.assertEqual(len(automacoes.regras["diagnostico"].historico), 1)


@unittest.skipUnless(sys.platform.startswith("linux"), "PTY requer Linux")
class TestSerial(unittest.TestCase):
    def setUp(self):
        self.emulador = Emulador()
        self.parar = threading.Event()
        self.emu_thread = threading.Thread(target=self.emulador.rodar, args=(self.parar,))
        self.emu_thread.start()
        self.addCleanup(self.emulador.fechar)
        self.addCleanup(self.emu_thread.join, 2)
        self.addCleanup(self.parar.set)
        self.bus = GerenciadorEventos()
        self.fila = self.bus.assinar()

    def iniciar(self):
        fisico = ESP32Hardware(lambda: abrir_serial(self.emulador.porta), self.bus,
                              timeout=.18, heartbeat=.08)
        self.addCleanup(fisico.fechar)
        return fisico

    def test_pty_versao_parcial_invalido_duplicado_e_timeout_sem_repetir(self):
        self.emulador.falha = "versao"
        cliente = self.iniciar()
        time.sleep(.25)
        self.assertFalse(cliente.status()["conectado"])
        for falha in ("parcial", "invalido", "duplicado"):
            self.emulador.falha = falha
            self.assertTrue(esperar(lambda: cliente.status()["conectado"]))
            id, futuro = cliente.solicitar("helmet_eyes", "set_brightness", {"brightness": 99})
            r = futuro.result(2)
            self.assertTrue(r["success"])
            self.assertEqual(r["id"], id)
        self.assertEqual(self.emulador.execucoes, 3)
        self.assertTrue(cliente.status()["emulado"])
        self.emulador.falha = "perder_confirmacao"
        _, futuro = cliente.solicitar("helmet_eyes", "set_brightness", {"brightness": 55})
        with self.assertRaises((OSError, TimeoutError)):
            futuro.result(2)
        self.assertTrue(esperar(lambda: not cliente.status()["conectado"]))
        self.emulador.falha = "normal"
        self.assertTrue(esperar(lambda: cliente.status()["conectado"]))
        self.assertEqual(self.emulador.execucoes, 4)
        self.assertEqual(self.emulador.virtual.ler("helmet_eyes")["brightness"]["valor"], 55)
        self.assertEqual(cliente.ler("esp32")["conectado"]["origem"], "emulada")
        cliente.fechar()
        self.assertFalse(cliente._worker.is_alive())

    def test_valida_limite_recupera_linha_e_ignora_tipo_invalido(self):
        parser = Linhas()
        msg = codificar(mensagem("heartbeat"))
        self.assertEqual(list(parser.alimentar(msg[:-3])), [])
        self.assertEqual(decodificar(list(parser.alimentar(msg[-3:]))[0])["type"], "heartbeat")
        self.assertEqual(list(parser.alimentar(b"Z" * 2500 + b"\n" + msg)), [msg[:-1]])
        with self.assertRaises(ValueError):
            decodificar(b'{"version":1,"type":[],"id":"a"}')
