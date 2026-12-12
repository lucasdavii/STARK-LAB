import unittest
from unittest.mock import patch

from jarvis import comandos_locais, ia, laboratorio, personalidade
from jarvis.eventos import GerenciadorEventos


class TestAjustesApresentacao(unittest.TestCase):
    def test_identidade_presente_na_conversa_e_na_operacao(self):
        for prompt in (personalidade.montar_prompt(), personalidade.montar_prompt(operacao='VIRTUAL')):
            self.assertIn('principal diferencial tecnológico', prompt)
            self.assertIn('memória contextual', prompt)
            self.assertIn('ESP32', prompt)

    def test_excecao_nao_altera_reator_com_confirmacoes(self):
        bus = GerenciadorEventos()
        chamadas = []
        def executar(nome, argumentos):
            import json
            args = json.loads(argumentos)
            chamadas.append(args)
            bus.emitir('comando_fisico', id=str(len(chamadas)), sucesso=True)
            return {'pendente': True, 'id': str(len(chamadas)), 'simulado': False}
        frase = 'Acenda tudo, menos o reator'
        self.assertFalse(ia.pode_transmitir(frase))
        with patch.object(comandos_locais, 'eventos', bus), patch.object(comandos_locais, 'executar_ferramenta', side_effect=executar):
            resposta = ia.conversar(frase)
        self.assertEqual([a['dispositivo'] for a in chamadas], ['helmet_eyes', 'lab_lights'])
        self.assertTrue(all(a['brightness'] == 255 for a in chamadas))
        self.assertIn('Liguei', resposta)

    def test_excecao_nao_declara_sucesso_sem_ack(self):
        with patch.object(comandos_locais, 'executar_ferramenta', return_value={'pendente': True}):
            resposta = ia.conversar('acenda tudo menos o reator')
        self.assertNotIn('Liguei', resposta)
        self.assertIn('confirmação', resposta)

    def test_negacao_e_hipotese_nao_viram_excecao(self):
        for frase in ('Não acenda tudo menos o reator', 'Se eu acender tudo menos o reator, o que ocorre?'):
            self.assertIsNone(comandos_locais.interpretar(frase))
