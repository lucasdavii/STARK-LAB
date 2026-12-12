import json,unittest
from unittest.mock import patch
from jarvis import comandos_locais,ia

class ConceitoLuzes(unittest.TestCase):
    def test_jeitos_de_pedir(self):
        exemplos={
            'Pode acender pra mim os leds vermelhos e brancos da maquete?': [('helmet_eyes',255),('lab_lights',255)],
            'Jarvis, apaga aí o azul do reator': [('arc',0)],
            'liga todas as luzes de led do laboratório': [('helmet_eyes',255),('arc',255),('lab_lights',255)],
            'deixa aceso o LED azul': [('arc',255)],
            'deixa o LED azul apagado': [('arc',0)],
            'por favor desativa os leds vermelhos': [('helmet_eyes',0)],
            'acenda os brancos e os vermelhos': [('helmet_eyes',255),('lab_lights',255)],
        }
        for frase, esperado in exemplos.items():
            with self.subTest(frase=frase):
                p=comandos_locais.preparar_comando(frase)
                plano=comandos_locais.interpretar(p)
                self.assertEqual([(a['dispositivo'],a['brightness']) for _,a in plano],esperado)
                self.assertFalse(ia.pode_transmitir(frase))
                with patch.object(comandos_locais,'executar_ferramenta',return_value={'pendente':True}) as executar, \
                     patch.object(ia,'executar_ferramenta',return_value={'pendente':True}) as executar_ia:
                    resposta=ia.conversar(frase)
                    self.assertEqual(executar.call_count+executar_ia.call_count,len(esperado))
                    self.assertIn('confirmação',resposta)
    def test_conversas_hipoteses_e_negacoes_nao_viram_ordens(self):
        for frase in ('Não acenda os LEDs vermelhos', 'Se eu ligar os LEDs vermelhos, o que acontece?',
                      'Como ligar o reator?', 'Imagine acender os LEDs vermelhos',
                      'A história dos LEDs vermelhos', 'liga os LEDs vermelhos amanhã',
                      'liga o led para outra pessoa', 'ligue o LED vermelho do reator'):
            with self.subTest(frase=frase):
                self.assertIsNone(comandos_locais.interpretar(comandos_locais.preparar_comando(frase)))
