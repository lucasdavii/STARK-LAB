import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

from jarvis import aprender as modulo_aprender
from jarvis.comandos_locais import interpretar
from jarvis.transcricao import (
    extrair_comando_ativacao,
    pedido_retomada,
    selecionar_transcricao,
    normalizar_termos_stark,
)


class TestNormalizacaoTranscricao(unittest.TestCase):
    def test_reator_arco_em_comando_preserva_original_e_ordem(self):
        texto, original = selecionar_transcricao({'alternative': [{'transcript': 'Jarvis ligue o reator arco'}]}, retornar_original=True)
        self.assertEqual(original, 'Jarvis ligue o reator arco')
        self.assertEqual(texto, 'Jarvis ligue o reator ARC')
        self.assertEqual(interpretar(extrair_comando_ativacao(texto)), [('ajustar_brilho', {'dispositivo': 'arc', 'brightness': 255})])

    def test_nao_muda_conversa_comum_ou_hipotese(self):
        for texto in ('O arco da ponte é bonito', 'Conte uma história sobre o reator arco', 'Se eu ligar o reator arco, o que acontece?'):
            self.assertEqual(normalizar_termos_stark(texto), texto)
        self.assertIsNone(interpretar(normalizar_termos_stark('Se eu ligar o reator arco, o que acontece?')))

    def test_alias_nao_muda_intencao_desligar_ou_ajustar(self):
        for frase, brilho in [('desligue o reator arco', 0), ('ajuste o brilho do reator arco para 50 por cento', 128)]:
            with self.subTest(frase=frase):
                ordem = interpretar(normalizar_termos_stark(frase))
                self.assertEqual(ordem, [('ajustar_brilho', {'dispositivo': 'arc', 'brightness': brilho})])

    def test_termos_com_contexto_laboratorio(self):
        self.assertEqual(normalizar_termos_stark('No STARK LAB, o reator arco usa esp trinta e dois?'),
                         'No STARK LAB, o reator ARC usa ESP32?')
        self.assertEqual(normalizar_termos_stark('Explique esp trinta e dois em outra história'),
                         'Explique esp trinta e dois em outra história')
    def test_ativacao_aceita_saudacao_antes_do_nome(self):
        self.assertEqual(
            extrair_comando_ativacao("E aí Jarvis como é que você tá"),
            "como é que você tá",
        )
        self.assertEqual(
            extrair_comando_ativacao("Oi, Chaves liga as luzes"),
            "liga as luzes",
        )

    def test_ativacao_sem_comando_e_frase_sem_nome(self):
        self.assertEqual(extrair_comando_ativacao("Boa noite, Jarvis"), "")
        self.assertIsNone(extrair_comando_ativacao("Como o Jarvis está?"))

    def test_sem_transcricao_retorna_par_vazio_quando_pede_original(self):
        self.assertEqual(
            selecionar_transcricao(None, retornar_original=True),
            (None, None),
        )
        self.assertEqual(
            selecionar_transcricao({"alternative": []}, retornar_original=True),
            (None, None),
        )

    def test_corrige_jarvis_transcrito_como_chaves(self):
        resultado = {
            "alternative": [
                {"transcript": "Chaves, ligar as luzes"}
            ]
        }
        self.assertEqual(
            selecionar_transcricao(resultado),
            "Jarvis, ligar as luzes",
        )

    def test_charlie_no_inicio_e_normalizado_sem_mudar_mencao_interna(self):
        texto = selecionar_transcricao({"alternative": [
            {"transcript": "Charlie, desliga as luzes do laboratório."}
        ]})
        self.assertEqual(texto, "Jarvis, desliga as luzes do laboratório.")
        self.assertEqual(extrair_comando_ativacao(texto), "desliga as luzes do laboratório.")
        self.assertEqual(interpretar(extrair_comando_ativacao(texto)), [("desligar_luzes", {})])
        self.assertIsNone(extrair_comando_ativacao("Fale sobre Charlie"))

    def test_normaliza_nome_de_ativacao_apos_saudacao(self):
        resultado = {
            "alternative": [
                {"transcript": "E aí Chaves como você está"}
            ]
        }
        self.assertEqual(
            selecionar_transcricao(resultado),
            "Jarvis como você está",
        )

    def test_prioriza_alternativa_com_nome_de_ativacao(self):
        resultado = {
            "alternative": [
                {"transcript": "Chaves você consegue me ouvir"},
                {"transcript": "Jarvis você consegue me ouvir"},
            ]
        }
        texto, original = selecionar_transcricao(
            resultado,
            retornar_original=True,
        )
        self.assertEqual(texto, "Jarvis você consegue me ouvir")
        self.assertEqual(original, "Jarvis você consegue me ouvir")

    def test_retorna_origem_da_alternativa_corrigida(self):
        resultado = {
            "alternative": [
                {"transcript": "Chaves, ligar as luzes"},
            ]
        }
        texto, original = selecionar_transcricao(
            resultado,
            retornar_original=True,
        )
        self.assertEqual(texto, "Jarvis, ligar as luzes")
        self.assertEqual(original, "Chaves, ligar as luzes")

    def test_corrige_variantes_truncadas_de_volte(self):
        for texto in ["volte", "volt", "bolt", "retc"]:
            with self.subTest(texto=texto):
                self.assertTrue(pedido_retomada(texto))

    def test_nao_trata_qualquer_frase_como_retomada(self):
        self.assertFalse(pedido_retomada("consulte a temperatura"))

    def test_aprende_palavra_corrigida_com_contexto(self):
        with tempfile.TemporaryDirectory() as temporario:
            pasta = Path(temporario)
            with (
                patch.object(modulo_aprender, "ARQUIVO", pasta / "memoria.json"),
                patch.object(
                    modulo_aprender,
                    "ARQUIVO_CONTEXTO",
                    pasta / "correcoes_contextuais.json",
                ),
            ):
                modulo_aprender.aprender("Jarvis bolt", "Jarvis volte")
                self.assertEqual(
                    modulo_aprender.corrigir_contextualmente("Jarvis bolt"),
                    "Jarvis volte",
                )
                self.assertEqual(
                    modulo_aprender.corrigir_contextualmente("O bolt caiu"),
                    "O bolt caiu",
                )


if __name__ == "__main__":
    unittest.main()
