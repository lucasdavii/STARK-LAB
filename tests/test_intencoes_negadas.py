import unittest
from unittest.mock import patch

from jarvis import comandos_locais, ia
from jarvis.eventos import GerenciadorEventos


class TestIntencoesNegadas(unittest.TestCase):
    def setUp(self):
        ia.limpar_contexto_operacional()
        ia.contexto.foco.clear()
        ia.contexto.referencia_pendente = None

    def test_correcao_oral_executa_so_a_ordem_positiva_apos_ack(self):
        bus = GerenciadorEventos()
        chamadas = []
        def executar(nome, argumentos):
            chamadas.append(nome)
            bus.emitir('comando_fisico', id='unico', sucesso=True)
            return {'pendente': True, 'id': 'unico', 'simulado': False}
        frase = 'Não desliga os laboratórios, liga a luz do laboratório.'
        self.assertFalse(ia.pode_transmitir(frase))
        with patch.object(ia, 'eventos', bus), patch.object(ia, 'executar_ferramenta', side_effect=executar):
            resposta = ia.conversar(frase)
        self.assertEqual(chamadas, ['ligar_luzes'])
        self.assertEqual(resposta, 'Liguei as luzes, senhor.')

    def test_negacao_ambigua_nunca_envia_ordem(self):
        for frase in ('Não desligue o laboratório e ligue algo',
                      'Não ligue o reator quando eu disser',
                      'Não desliga as luzes, liga algo'):
            with self.subTest(frase=frase), patch.object(ia, 'executar_ferramenta') as ferramenta, \
                 patch.object(comandos_locais, 'executar_ferramenta') as local:
                self.assertFalse(ia.pode_transmitir(frase))
                resposta = ia.conversar(frase)
                ferramenta.assert_not_called()
                local.assert_not_called()
                self.assertIn('Não alterei', resposta)

    def test_sem_ack_nao_afirma_que_ligou(self):
        frase = 'Não desliga as luzes, liga o reator.'
        with patch.object(ia, 'executar_ferramenta', return_value={'pendente': True}):
            resposta = ia.conversar(frase)
        self.assertIn('confirmação', resposta.lower())
        self.assertNotIn('Liguei', resposta)

    def test_referencia_continua_com_alvo_confirmado(self):
        bus = GerenciadorEventos()
        chamadas = []
        def executar(nome, argumentos):
            chamadas.append((nome, argumentos))
            bus.emitir('comando_fisico', id=str(len(chamadas)), sucesso=True)
            return {'pendente': True, 'id': str(len(chamadas)), 'simulado': False}
        with patch.object(ia, 'eventos', bus), patch.object(ia, 'executar_ferramenta', side_effect=executar):
            self.assertEqual(ia.conversar('Ligue o reator'), 'Liguei o reator, senhor.')
            self.assertEqual(ia.conversar('Agora desligue ele'), 'Desliguei o reator, senhor.')
        self.assertEqual(len(chamadas), 2)

    def test_laboratorio_sem_alvo_pergunta_e_entende_resposta(self):
        bus = GerenciadorEventos()
        def executar(nome, argumentos):
            bus.emitir('comando_fisico', id='luz', sucesso=True)
            return {'pendente': True, 'id': 'luz', 'simulado': False}
        with patch.object(ia, 'eventos', bus), patch.object(ia, 'executar_ferramenta', side_effect=executar) as ferramenta:
            self.assertFalse(ia.pode_transmitir('Liga o laboratório'))
            self.assertIn('luzes', ia.conversar('Liga o laboratório'))
            ferramenta.assert_not_called()
            self.assertEqual(ia.conversar('as luzes'), 'Liguei as luzes, senhor.')
            ferramenta.assert_called_once()

    def test_esclarecimento_dos_indicadores_tem_alvo_correto(self):
        bus = GerenciadorEventos()
        chamadas = []
        def executar(nome, argumentos):
            chamadas.append((nome, argumentos))
            bus.emitir('comando_fisico', id='ind', sucesso=True)
            return {'pendente': True, 'id': 'ind', 'simulado': False}
        with patch.object(ia, 'eventos', bus), patch.object(ia, 'executar_ferramenta', side_effect=executar):
            ia.conversar('Desliga o laboratório')
            self.assertEqual(ia.conversar('os indicadores'), 'Desliguei as luzes brancas, senhor.')
        self.assertEqual(len(chamadas), 1)
        self.assertIn('lab_lights', chamadas[0][1])
