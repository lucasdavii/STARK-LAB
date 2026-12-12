import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from jarvis import laboratorio
from jarvis.eventos import GerenciadorEventos
from jarvis.rotinas import GerenciadorRotinas, passo


class TestRotinas(unittest.TestCase):
    def setUp(self):
        self.bus=GerenciadorEventos()
        laboratorio.configurar('VIRTUAL',proativo=False)
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.g=GerenciadorRotinas(self.bus,laboratorio,Path(self.tmp.name,'rotinas.json'))
        self.addCleanup(self.g.fechar)
        self.addCleanup(laboratorio.fechar)

    def aguardar(self):
        for _ in range(200):
            if not self.g.painel()['ativa']:return
            time.sleep(.01)
        self.fail('Rotina não terminou')

    def test_frases_execucao_e_estado(self):
        self.assertIn('iniciada',self.g.comando('Prepare o laboratório.'))
        self.aguardar()
        self.assertEqual(self.g.historico[0]['estado'],'concluida')
        self.assertEqual([x['funcao'] for x in self.g.historico[0]['acoes']][-1],'consultar_telemetria')
        self.assertIn('iniciada',self.g.comando('Coloque o laboratório em modo noturno'))
        self.aguardar()
        self.assertFalse(laboratorio.automacoes.regras['som'].habilitada)

    def test_cancelamento_prioridade_e_sem_repetir_acoes(self):
        acoes=[passo('ligar_luzes'),passo('desligar_luzes',espera=1)]
        self.g.criar('teste longo','teste',['execute a rotina teste longo'],acoes,prioridade=70)
        self.g.comando('execute a rotina teste longo')
        time.sleep(.05)
        self.assertIn('prioridade',self.g.comando('modo noturno'))
        self.assertIn('Cancelamento',self.g.comando('cancele essa rotina'))
        self.aguardar()
        self.assertEqual(self.g.historico[0]['estado'],'cancelada')
        self.assertEqual(len(self.g.historico[0]['acoes']),1)

    def test_persistencia_edicao_exclusao_e_guarda(self):
        frase='crie uma rotina chamada modo trabalho que ligue as luzes e consulte a telemetria'
        self.assertIn('salva',self.g.comando(frase))
        self.assertIn('modo trabalho',self.g.comando('quais rotinas estão disponíveis'))
        self.assertIn('salva',self.g.comando('adicione a frase vamos trabalhar para a rotina modo trabalho'))
        outro=GerenciadorRotinas(self.bus,laboratorio,Path(self.tmp.name,'rotinas.json'))
        self.addCleanup(outro.fechar)
        self.assertIn('iniciada',outro.comando('ative modo trabalho'))
        for _ in range(100):
            if not outro.ativa:break
            time.sleep(.01)
        self.assertEqual(len(outro.historico[0]['acoes']),2)
        self.assertIn('excluída',outro.comando('exclua a rotina modo trabalho'))
        self.assertNotIn('modo trabalho',outro.personalizadas)
        self.assertIsNone(self.g.comando('não prepare o laboratório'))
        self.assertIn('Não salvei',self.g.comando('crie uma rotina chamada perigosa que execute Python'))

    def test_falha_sensor_e_esp32_nao_declaram_sucesso(self):
        self.g.criar('sensor','teste',['execute a rotina sensor'],[
            passo('ligar_luzes',condicao={'dispositivo':'ldr','campo':'luminosidade','operador':'<','valor':20})])
        laboratorio.virtual.disponiveis['ldr']=False
        try:
            self.g.comando('execute a rotina sensor');self.aguardar()
            self.assertEqual(self.g.historico[0]['estado'],'falha')
        finally:
            laboratorio.virtual.disponiveis['ldr']=True
        with patch('jarvis.rotinas.executar_ferramenta',return_value={'sucesso':False,'erro':'Sem ESP32'}):
            self.g.comando('modo noturno');self.aguardar()
        self.assertEqual(self.g.historico[0]['estado'],'falha')
        self.assertEqual(len(self.g.historico[0]['acoes']),1)

    def test_hud_cancela_e_indica_progresso(self):
        laboratorio.motor_rotinas=self.g
        self.addCleanup(setattr,laboratorio,'motor_rotinas',None)
        self.assertTrue(laboratorio.controle_hud({'tipo':'rotina','acao':'iniciar','nome':'inicializacao'})['sucesso'])
        painel=self.g.painel()
        self.assertIn('historico',painel)
        self.assertIn('proxima',painel)
        self.assertTrue(laboratorio.controle_hud({'tipo':'rotina','acao':'cancelar'})['sucesso'])
        self.aguardar()

    def test_maior_prioridade_espera_cancelamento_sem_threads_simultaneas(self):
        self.g.criar('demorada','teste',['execute a rotina demorada'],
                     [passo('ligar_luzes'),passo('desligar_luzes',espera=1)],prioridade=30)
        self.g.iniciar('demorada')
        time.sleep(.05)
        self.assertIn('maior prioridade',self.g.iniciar('encerramento'))
        for _ in range(200):
            if len(self.g.historico)>=2:break
            time.sleep(.01)
        self.assertEqual([h['estado'] for h in list(self.g.historico)[:2]],['concluida','cancelada'])
        self.assertEqual(len(self.g.historico[1]['acoes']),1)


if __name__=='__main__':unittest.main()
