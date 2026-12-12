import unittest
from unittest.mock import patch
from jarvis import comandos_locais, laboratorio, ia, transcricao

class VozTextoESP32(unittest.TestCase):
    def setUp(self):
        laboratorio.configurar('VIRTUAL', proativo=False)
        self.addCleanup(laboratorio.fechar)
        ia.limpar_contexto_operacional()
    def test_mesmas_intencoes_voz_e_texto(self):
        exemplos = {
            'Ligue a iluminação.': [('ligar_luzes', {})],
            'Desligue a iluminação.': [('desligar_luzes', {})],
            'Ligue o reator ARC.': [('ajustar_brilho', {'dispositivo':'arc','brightness':255})],
            'Desligue o reator.': [('ajustar_brilho', {'dispositivo':'arc','brightness':0})],
            'Ligue os indicadores brancos.': [('ajustar_brilho', {'dispositivo':'lab_lights','brightness':255})],
            'Ligue todos os LEDs.': [('ajustar_brilho', {'dispositivo':d,'brightness':255}) for d in ('helmet_eyes','arc','lab_lights')],
            'Ligue os LEDs.': [('ajustar_brilho', {'dispositivo':d,'brightness':255}) for d in ('helmet_eyes','arc','lab_lights')],
            'Desligue tudo.': [('ajustar_brilho', {'dispositivo':d,'brightness':0}) for d in ('helmet_eyes','arc','lab_lights')],
            'Qual é a luminosidade do ambiente?': [('consultar_dispositivo', {'dispositivo':'ldr'})],
            'Qual a luminosidade agora?': [('consultar_dispositivo', {'dispositivo':'ldr'})],
        }
        for texto, esperado in exemplos.items():
            with self.subTest(texto=texto):
                falado, original = transcricao.selecionar_transcricao(
                    {'alternative': [{'transcript': texto}]}, retornar_original=True)
                self.assertEqual(original, texto)
                for entrada in (texto, falado):
                    ia.limpar_contexto_operacional()
                    self.assertEqual(comandos_locais.interpretar(entrada), esperado)
                    self.assertFalse(ia.pode_transmitir(entrada))
                    with patch.object(comandos_locais, 'executar_ferramenta', return_value={'pendente': True}) as executar, \
                         patch.object(ia, 'executar_ferramenta', return_value={'pendente': True}) as executar_ia:
                        ia.conversar(entrada)
                        self.assertEqual(executar.call_count + executar_ia.call_count, len(esperado))
    def test_hipotese_nao_executa(self):
        with patch.object(comandos_locais, 'executar_ferramenta') as executar:
            ia.conversar('Imagine se eu ligar todos os LEDs')
            executar.assert_not_called()
