import unittest
from unittest.mock import patch
from jarvis import ia, comandos_locais, transcricao

class FrasesReais(unittest.TestCase):
    def test_pedido_do_laboratorio_virtual_usa_controle_simulado(self):
        from jarvis import laboratorio
        from jarvis.gemeo import Modo
        with patch.object(laboratorio.hardware, 'modo', Modo.VIRTUAL):
            for frase, nome in [('Liga as luzes do laboratório virtual.', 'ligar_luzes'),
                                ('Desliga as luzes do laboratório virtual.', 'desligar_luzes')]:
                with self.subTest(frase=frase):
                    plano = comandos_locais.interpretar(comandos_locais.preparar_comando(frase))
                    self.assertEqual(plano, [(nome, {})])
                    self.assertFalse(ia.pode_transmitir(frase))
                    with patch.object(comandos_locais, 'executar_ferramenta', return_value={'sucesso': True, 'simulado': True, 'luzes': 'ligadas'}) as local, \
                         patch.object(ia, 'executar_ferramenta', return_value={'sucesso': True, 'simulado': True, 'luzes': 'ligadas'}) as principal:
                        ia.conversar(frase)
                        self.assertEqual(local.call_count + principal.call_count, 1)
                        self.assertEqual((local if local.called else principal).call_args.args[0], nome)

    def test_virtual_nao_e_reinterpretado_como_ordem_fisica(self):
        from jarvis import laboratorio
        from jarvis.gemeo import Modo
        with patch.object(laboratorio.hardware, 'modo', Modo.PHYSICAL):
            frase = 'Liga as luzes do laboratório virtual.'
            self.assertIsNone(comandos_locais.interpretar(comandos_locais.preparar_comando(frase)))

    def test_frases_do_relato_vao_ao_controle(self):
        frases = {
            'Ligue os laetes brancos.': [('lab_lights', 255)],
            'Liga os LEDs brancos da maquete JARVIS.': [('lab_lights', 255)],
            'Ligue todos os LEDs já.': [('helmet_eyes',255),('arc',255),('lab_lights',255)],
            'Liga o reator ARC, JARVIS.': [('arc',255)],
            'Ligue só o LED branco.': [('lab_lights',255)],
            'Acende o LED azul do reator.': [('arc',255)],
            'Apaga os LEDs vermelhos, Jarvis.': [('helmet_eyes',0)],
            'Liga os LEDs.': [('helmet_eyes',255),('arc',255),('lab_lights',255)],
            'Jarvis, pode ligar o LED branco, por favor?': [('lab_lights',255)],
            'Acende a luz vermelha agora.': [('helmet_eyes',255)],
            'Liga o LED do reator.': [('arc',255)],
            'Ligue um LED branco.': [('lab_lights',255)],
            'Ligar os vermelhos.': [('helmet_eyes',255)],
        }
        for frase, esperado in frases.items():
            with self.subTest(frase=frase):
                ia.limpar_contexto_operacional()
                texto, original = transcricao.selecionar_transcricao({'alternative':[{'transcript':frase}]}, retornar_original=True)
                self.assertEqual(original,frase)
                self.assertFalse(ia.pode_transmitir(texto))
                plano = comandos_locais.interpretar(comandos_locais.preparar_comando(texto))
                self.assertEqual([(args['dispositivo'],args['brightness']) for _,args in plano],esperado)
                with patch.object(comandos_locais,'executar_ferramenta',return_value={'pendente':True}) as a, patch.object(ia,'executar_ferramenta',return_value={'pendente':True}) as b:
                    resposta=ia.conversar(texto)
                    self.assertEqual(a.call_count+b.call_count,len(esperado))
                    self.assertIn('confirm',resposta.lower())
    def test_contextos_nao_autorizam_ordem(self):
        for frase in ('Não ligue os LEDs brancos, Jarvis.', 'Explique os LEDs brancos.', 'Se eu ligar os LEDs brancos, o que acontece?'):
            self.assertIsNone(comandos_locais.interpretar(comandos_locais.preparar_comando(frase)))
