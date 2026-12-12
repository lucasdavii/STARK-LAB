import json
import unittest
import time
from types import SimpleNamespace
from threading import Event, Thread
from unittest.mock import Mock, patch

from jarvis import ia, interpretacao_semantica as sem, laboratorio, ferramentas
from jarvis.emulador_esp32 import Emulador
from jarvis.serial_lab import ESP32Hardware, abrir_serial
from jarvis.gemeo import GerenciadorHardware, VirtualHardware
from jarvis.eventos import GerenciadorEventos


def provedor_responde(dados):
    cliente = Mock()
    cliente.chat.completions.create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(dados)))])
    return {'nome': 'Groq', 'cliente': cliente, 'modelo': 'modelo-mock', 'parametros': {}}


class TestIntencaoSemantica(unittest.TestCase):
    def setUp(self):
        ia.limpar_contexto_operacional()
        ia.contexto.foco.clear()
        ia.contexto.foco_ate = 0

    def test_varios_pedidos_naturais_vao_para_serial_apos_interpretacao(self):
        exemplos = [
            ('Poderia colocar a iluminação do laboratório pra funcionar?', 'helmet_eyes'),
            ('Queria ver o reator aceso por favor', 'arc'),
            ('Quero os indicadores funcionando por gentileza', 'lab_lights'),
        ]
        for frase, alvo in exemplos:
            with self.subTest(frase=frase):
                p = provedor_responde({'tipo': 'acao', 'acoes': [{'alvo': alvo, 'estado': 'ligar'}]})
                bus = GerenciadorEventos()
                def executar(nome, argumentos):
                    self.assertEqual(json.loads(argumentos)['dispositivo'], alvo)
                    bus.emitir('comando_fisico', id='ack', sucesso=True)
                    return {'pendente': True, 'id': 'ack', 'simulado': False}
                with patch.object(ia, 'PROVEDORES', [p]), patch.object(ia, 'eventos', bus), \
                     patch.object(ia, 'executar_ferramenta', side_effect=executar) as ferramenta:
                    self.assertFalse(ia.pode_transmitir(frase))
                    self.assertIn('Liguei', ia.conversar(frase))
                    ferramenta.assert_called_once()
                    p['cliente'].chat.completions.create.assert_called_once()

    def test_contexto_da_ultima_acao_resolve_pronome(self):
        ia.contexto.foco = {'arc'}
        ia.contexto.foco_ate = ia.contexto.relogio() + 30
        p = provedor_responde({'tipo': 'acao', 'acoes': [{'alvo': 'arc', 'estado': 'desligar'}]})
        bus = GerenciadorEventos()
        def executar(nome, argumentos):
            self.assertEqual(json.loads(argumentos), {'dispositivo': 'arc', 'brightness': 0})
            bus.emitir('comando_fisico', id='ack', sucesso=True)
            return {'pendente': True, 'id': 'ack', 'simulado': False}
        with patch.object(ia, 'PROVEDORES', [p]), patch.object(ia, 'eventos', bus), \
             patch.object(ia, 'executar_ferramenta', side_effect=executar):
            self.assertEqual(ia.conversar('Pode deixar ele apagado para mim?'), 'Desliguei o reator, senhor.')

    def test_contexto_de_luz_branca_nao_vira_luz_vermelha(self):
        ia.salvar_historico('Ligue as luzes brancas', 'Liguei as luzes brancas, senhor.')
        self.assertEqual(ia.contexto.foco, {'lab_lights'})
        p = provedor_responde({'tipo': 'acao', 'acoes': [{'alvo': 'lab_lights', 'estado': 'desligar'}]})
        self.assertEqual(sem.interpretar('Pode deixar elas apagadas para mim?', ia.contexto.foco, p)[1],
                         [('ajustar_brilho', {'dispositivo': 'lab_lights', 'brightness': 0})])

    def test_modelo_nao_pode_inventar_alvo_ou_inverter_acao(self):
        for resposta in [
            {'tipo': 'acao', 'acoes': [{'alvo': 'arc', 'estado': 'ligar'}]},
            {'tipo': 'acao', 'acoes': [{'alvo': 'lab_lights', 'estado': 'desligar'}]},
            {'tipo': 'acao', 'acoes': [{'alvo': 'lab_lights', 'estado': 'ligar'}, {'alvo': 'lab_lights', 'estado': 'ligar'}]},
        ]:
            with self.subTest(resposta=resposta):
                p = provedor_responde(resposta)
                self.assertEqual(sem.interpretar('Pode ligar as luzes brancas para mim?', set(), p), ('duvida', []))

    def test_falha_json_hipotese_e_conversa_nao_acionam(self):
        p = provedor_responde({'tipo': 'acao', 'acoes': [{'alvo': 'arc', 'estado': 'ligar'}]})
        self.assertEqual(sem.interpretar('Se eu puder ligar o reator?', set(), p), ('duvida', []))
        self.assertEqual(sem.interpretar('Pode explicar como ligar o reator?', set(), p), ('conversa', []))
        p['cliente'].chat.completions.create.assert_not_called()
        p['cliente'].chat.completions.create.return_value.choices[0].message.content = 'invalido'
        self.assertEqual(sem.interpretar('Queria ver o reator aceso', set(), p), ('duvida', []))

    def test_sem_confirmacao_nao_afirma_acao(self):
        p = provedor_responde({'tipo': 'acao', 'acoes': [{'alvo': 'arc', 'estado': 'ligar'}]})
        with patch.object(ia, 'PROVEDORES', [p]), \
             patch.object(ia, 'executar_ferramenta', return_value={'pendente': True}) as ferramenta:
            resposta = ia.conversar('Queria ver o reator aceso por favor')
            self.assertIn('confirmação', resposta)
            self.assertNotIn('Liguei', resposta)
            ferramenta.assert_called_once()

    def test_pedido_semantico_atravessa_serial_emulada(self):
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
            p = provedor_responde({'tipo': 'acao', 'acoes': [{'alvo': 'arc', 'estado': 'ligar'}]})
            anteriores = {d: placa.ler(d)['brightness']['valor'] for d in ('helmet_eyes', 'lab_lights')}
            with patch.object(ia, 'PROVEDORES', [p]), patch.object(laboratorio, 'hardware', hw), \
                 patch.object(ia, 'eventos', bus), patch.object(ferramentas, 'eventos', bus):
                resposta = ia.conversar('Queria ver o reator aceso por favor')
                self.assertIn('simulação', resposta.lower())
                self.assertEqual(placa.ler('arc')['brightness']['valor'], 255)
                for dispositivo, anterior in anteriores.items():
                    self.assertEqual(placa.ler(dispositivo)['brightness']['valor'], anterior)
        finally:
            placa.fechar()
            parar.set()
            thread.join(2)
            emu.fechar()
