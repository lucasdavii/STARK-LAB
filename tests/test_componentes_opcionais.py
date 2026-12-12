import os
import unittest
import subprocess
import sys
import tempfile
import json
from pathlib import Path
from unittest.mock import patch
from jarvis import laboratorio, ferramentas
from jarvis.eventos import GerenciadorEventos
from jarvis.gemeo import GerenciadorHardware, VirtualHardware
from jarvis.automacoes import Automacoes
from jarvis.apresentacao import ControladorApresentacao
from jarvis.rotinas import GerenciadorRotinas, PREDEFINIDAS

class TestMontagemReduzida(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {'STARK_DHT22_ATIVO':'false','STARK_LCD_ATIVO':'false'})
        self.env.start(); self.addCleanup(self.env.stop)
        self.bus=GerenciadorEventos(); self.hw=GerenciadorHardware(VirtualHardware(bus=self.bus))
    def test_componentes_desativados_bloqueados_e_sem_diagnostico(self):
        for dev, action, data in [('dht22','read',{}), ('lcd','set_text',{'texto':'teste'})]:
            self.assertFalse(self.hw.operar(dev, action, data)['sucesso'])
            self.assertNotIn(dev,self.hw.diagnostico()['dispositivos'])
        self.assertTrue(self.hw.operar('arc','set_brightness',{'brightness':30})['sucesso'])
    def test_reintegracao_por_configuracao(self):
        with patch.dict(os.environ, {'STARK_DHT22_ATIVO':'true','STARK_LCD_ATIVO':'true'}):
            self.assertTrue(self.hw.operar('dht22','read',{})['sucesso'])
            self.assertTrue(self.hw.operar('lcd','set_text',{'texto':'teste'})['sucesso'])
        env=dict(os.environ, STARK_DHT22_ATIVO='true', STARK_LCD_ATIVO='true')
        code="from jarvis.ferramentas import FUNCOES; assert 'escrever_lcd' in FUNCOES and 'consultar_temperatura' in FUNCOES"
        subprocess.run([sys.executable,'-c',code],env=env,check=True,timeout=10)
    def test_automacao_e_rotinas_sem_componentes(self):
        autom=Automacoes(self.hw,self.bus);self.assertNotIn('temperatura',autom.regras);autom.ciclo()
        for rotina in PREDEFINIDAS.values():
            self.assertNotIn('escrever_lcd',[p['funcao'] for p in rotina['acoes']])
        self.assertNotIn('escrever_lcd', ferramentas.FUNCOES)
    def test_rotina_antiga_fica_preservada_ao_salvar_outras(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'rotinas.json'
            original={'nome':'modo antigo','descricao':'teste','frases':['modo antigo'],
                'prioridade':40,'acoes':[{'funcao':'escrever_lcd','argumentos':{'texto':'oi'},
                                            'espera_s':0,'condicao':None}]}
            path.write_text(json.dumps({'modo antigo':original}))
            g=GerenciadorRotinas(self.bus,laboratorio,path)
            self.addCleanup(g.fechar)
            self.assertNotIn('modo antigo',g.personalizadas)
            g._salvar()
            self.assertEqual(json.loads(path.read_text())['modo antigo'],original)
    def test_apresentacao_publica_leitura_sem_lcd(self):
        fila=self.bus.assinar(tipos={'apresentacao_painel'})
        fala=[]; rotinas=GerenciadorRotinas(self.bus,laboratorio)
        self.addCleanup(rotinas.fechar)
        with patch.object(laboratorio,'hardware',self.hw):
            a=ControladorApresentacao(self.bus,laboratorio,rotinas,falar=fala.append)
            self.addCleanup(a.fechar)
            self.assertEqual(a._etapa('ambiente'),'consultado')
        evento=fila.get_nowait().como_dict()['dados']['texto']
        self.assertIn('Luminosidade:',evento)
        self.assertIn('simulada',evento)
        self.assertNotIn('temperatura', ' '.join(fala).lower())
