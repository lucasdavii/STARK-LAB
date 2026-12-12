import contextlib
import importlib
import io
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from jarvis import laboratorio, personalidade
from jarvis.diagnostico_personalidade import ROTEIRO
from jarvis.eventos import GerenciadorEventos


def resposta(texto=None, *chamadas):
    return NS(choices=[NS(message=NS(content=texto, tool_calls=chamadas))])


def chamada(nome, argumentos="{}"):
    return NS(id=nome, function=NS(name=nome, arguments=argumentos))


def provedor(nome, eventos):
    criar = Mock(side_effect=eventos)
    return {"nome": nome, "modelo": nome + "-modelo", "parametros": {},
            "cliente": NS(chat=NS(completions=NS(create=criar)))}, criar


class TestPersonalidade(unittest.TestCase):
    def setUp(self):
        with patch("dotenv.load_dotenv"), patch.dict("os.environ", {"GROQ_API_KEY": "simulado"}, clear=True):
            self.ia = importlib.import_module("jarvis.ia")
        self.ia.historico.clear()
        from jarvis.contexto import Contexto
        contexto = Contexto(self.ia.historico)
        self.enterContext(patch.object(self.ia, "contexto", contexto))
        self.addCleanup(contexto.fechar)
        self.addCleanup(self.ia.historico.clear)
        self.enterContext(patch.object(self.ia, "_ultima_latencia_ia_s", None))
        self.enterContext(patch.object(self.ia, "_ultima_falha_ia", None))
        self.enterContext(patch.object(self.ia, "_foco_luzes_ate", 0.0))
        self.enterContext(patch.object(self.ia, "_confirmacao_luzes", None))
        self.enterContext(patch.object(self.ia, "eventos", GerenciadorEventos()))
        self.enterContext(patch.dict(laboratorio.estado, luzes=False))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))

    def test_conversa_longa_troca_assuntos_preserva_historico_e_limite(self):
        mensagens = [pergunta for _, pergunta, _ in ROTEIRO[:8]] + [
            "Por que salgamos a água da massa?", "Qual a origem do xadrez?",
            "Agora fale sobre discos de vinil.", "Voltando ao xadrez, como se move o cavalo?",
            "Qual a diferença entre um eclipse e as fases da Lua?", "Por que o mar é salgado?",
        ]
        candidato, criar = provedor("Local", [resposta(f"Resposta {i}.") for i in range(len(mensagens))])
        with patch.object(self.ia, "PROVEDORES", [candidato]):
            for mensagem in mensagens:
                self.ia.conversar(mensagem)
        turnos = [c.kwargs["messages"] for c in criar.call_args_list]
        self.assertEqual(len(turnos), 14)
        self.assertIn(personalidade.IDENTIDADE, turnos[0][0]["content"])
        self.assertIn(personalidade.COMUNICACAO, turnos[0][0]["content"])
        self.assertIn({"role": "user", "content": mensagens[1]}, turnos[5])
        self.assertIn({"role": "assistant", "content": "Resposta 1."}, turnos[5])
        self.assertEqual(len(self.ia.historico), 24)
        self.assertEqual(self.ia.historico[0]["content"], mensagens[2])
        self.ia.limpar_memoria()
        self.assertEqual(self.ia.historico, [])

    def test_boa_noite_sem_api_varia_e_fica_no_historico(self):
        candidato, criar = provedor("Local", [])
        with patch.object(self.ia, "PROVEDORES", [candidato]):
            primeira = self.ia.conversar("Boa noite, Jarvis!")
            segunda = self.ia.conversar("Boa noite")
        criar.assert_not_called()
        self.assertNotEqual(primeira, segunda)
        for texto in (primeira, segunda):
            self.assertTrue(texto.startswith("Boa noite"))
            self.assertLessEqual(len(texto.split()), 20)
            self.assertNotIn("laboratório", texto.lower())
        self.assertEqual(self.ia.historico[-1]["content"], segunda)

    def test_mudanca_para_assunto_casual_exclui_contexto_e_ferramentas(self):
        candidato, criar = provedor("Local", [resposta("Anotado.")] * 4)
        with patch.object(self.ia, "PROVEDORES", [candidato]):
            indisponivel = self.ia.conversar("Qual é a temperatura?")
            self.ia.conversar("E agora?")
            self.ia.conversar("Boa noite, Jarvis, você conhece o Batman?")
            self.ia.conversar("Qual é a temperatura na superfície do Sol?")
        retorno, casual, astronomia = [c.kwargs for c in criar.call_args_list]
        self.assertIn('retirado', indisponivel)
        self.assertNotIn("tools", casual)
        self.assertNotIn("tools", astronomia)
        prompt = casual["messages"][0]["content"]
        self.assertIn("ESP32", prompt)  # identidade do projeto permanece disponível
        self.assertNotIn("Laboratório virtual", prompt)
        self.assertIn("observação seca", prompt)

    def test_consulta_de_estado_nao_vira_confirmacao_de_acao(self):
        candidato, criar = provedor('Local', [resposta(None, chamada('consultar_estado')),
                                               resposta('Acendi todas as luzes, exceto o reator.')])
        with patch.object(self.ia, 'PROVEDORES', [candidato]):
            texto = self.ia.conversar('Confira o laboratório e me conte o resultado.')
        self.assertNotIn('Acendi', texto)
        self.assertIn('Não executei', texto)

    def test_fallback_mesma_identidade_provedor_atual_e_sem_repetir_acao(self):
        primeiro, criar1 = provedor("Primeiro", [RuntimeError("detalhe privado")])
        segundo, criar2 = provedor("Segundo", [resposta(None, chamada("ligar_luzes")),
                                              resposta("Iluminação simulada ativada.")])
        with patch.object(self.ia, "PROVEDORES", [primeiro, segundo]):
            self.ia.conversar("Ligue as luzes e consulte a temperatura.")
        self.assertTrue(laboratorio.estado["luzes"])
        prompt1 = criar1.call_args.kwargs["messages"][0]["content"]
        prompt2 = criar2.call_args.kwargs["messages"][0]["content"]
        self.assertIn(personalidade.IDENTIDADE, prompt1)
        self.assertIn(personalidade.IDENTIDADE, prompt2)
        self.assertIn("desta tentativa: Segundo", prompt2)
        self.assertIn("Última falha de IA: Primeiro", prompt2)
        self.assertNotIn("detalhe privado", prompt2)
        self.assertIn('"simulado": true', criar2.call_args.kwargs["messages"][-1]["content"])
        self.assertIn("Último turno de IA concluído em modo síncrono:",
                      self.ia.contexto_operacional("Segundo", "teste"))

        primeiro, _ = provedor("Primeiro", [resposta(None, chamada("desligar_luzes")), RuntimeError()])
        segundo, criar2 = provedor("Segundo", [resposta("Não deve ser chamada.")])
        with patch.object(self.ia, "PROVEDORES", [primeiro, segundo]):
            self.ia.conversar("Desligue as luzes e consulte a temperatura.")
        criar2.assert_not_called()
        self.assertFalse(laboratorio.estado["luzes"])

    def test_hipotese_bloqueia_mutacao_e_valida_argumentos_e_lista(self):
        for pergunta, funcao, argumentos, erro in [
            ("O que aconteceria se você ligasse as luzes?", "ligar_luzes", "{}", "não autorizada"),
            ("Qual foi o último pensamento dela?", "ligar_luzes", "{}", "não autorizada"),
            ("Caso alguém chegue, ligue as luzes.", "ligar_luzes", "{}", "não autorizada"),
            ("Ligue as luzes e consulte a temperatura.", "ligar_luzes", '{"extra": 1}', "Argumentos inválidos"),
            ("Ligue as luzes e consulte a temperatura.", "funcao_inexistente", "{}", "não autorizada"),
        ]:
            with self.subTest(pergunta=pergunta, funcao=funcao):
                candidato, criar = provedor("Local", [resposta(None, chamada(funcao, argumentos)),
                                                    resposta("A iluminação ficou como estava.")])
                with patch.object(self.ia, "PROVEDORES", [candidato]):
                    self.ia.conversar(pergunta)
                self.assertFalse(laboratorio.estado["luzes"])
                args = criar.call_args.kwargs
                self.assertIn(erro, args["messages"][-1]["content"])
                if pergunta.startswith("O que aconteceria"):
                    self.assertTrue(all(f["function"]["name"].startswith("consultar_") for f in args["tools"]))

    def test_ordens_de_luz_com_consulta_e_em_sequencia(self):
        from jarvis.ferramentas import comandos_de_iluminacao

        self.assertEqual(comandos_de_iluminacao("Apague as luzes e consulte a temperatura."),
                         {"desligar_luzes"})
        self.assertEqual(comandos_de_iluminacao("Pode acender as luzes e depois desligar as luzes?"),
                         {"ligar_luzes", "desligar_luzes"})
        self.assertEqual(comandos_de_iluminacao("Ligue as luzes e não apague as luzes."),
                         {"ligar_luzes"})

    def test_confirmacao_da_iluminacao_exige_resultado_real(self):
        candidato, _ = provedor("Local", [resposta("As luzes foram ligadas com sucesso.")])
        with patch.object(self.ia, "PROVEDORES", [candidato]):
            texto = self.ia.conversar("Ligue as luzes e consulte a temperatura.")
        self.assertIn("Não consegui confirmar", texto)
        self.assertFalse(laboratorio.estado["luzes"])

    def test_luzes_alternam_no_mesmo_assunto_sem_provedor(self):
        candidato, criar = provedor("Local", [])
        with patch.object(self.ia, "PROVEDORES", [candidato]):
            for pedido, ligado, trecho in (
                ("Ligar as luzes.", True, "foram ligadas"),
                ("Elas estão acesas?", True, "estão acesas"),
                ("Não precisa desligar agora.", True, "como estão"),
                ("Não desliga ainda.", True, "como estão"),
                ("Pode desligar agora?", False, "foram desligadas"),
                ("E agora?", False, "estão apagadas"),
                ("Ligar de novo", True, "foram ligadas"),
                ("Desliga elas", False, "foram desligadas"),
            ):
                with self.subTest(pedido=pedido):
                    self.assertIn(trecho, self.ia.conversar(pedido))
                    self.assertEqual(laboratorio.estado["luzes"], ligado)
        criar.assert_not_called()

    def test_contexto_ambiguo_expirado_e_troca_de_assunto(self):
        candidato, criar = provedor("Local", [resposta("Sim, conheço.")])
        with patch.object(self.ia, "PROVEDORES", [candidato]):
            self.ia.conversar("Ligar as luzes")
            self.ia.conversar("Você conhece o Batman?")
            self.assertIn("Você quer desligar", self.ia.conversar("Desligar"))
            self.assertTrue(laboratorio.estado["luzes"])
            with patch.object(self.ia.time, "monotonic", return_value=100):
                self.ia.conversar("Como estão as luzes?")
            with patch.object(self.ia.time, "monotonic", return_value=131):
                self.assertIn("Você quer desligar", self.ia.conversar("Desligar"))
            self.assertTrue(laboratorio.estado["luzes"])
            with patch.object(self.ia.time, "monotonic", return_value=132):
                self.assertIn("foram desligadas", self.ia.conversar("Sim, as luzes"))
            self.assertFalse(laboratorio.estado["luzes"])
        criar.assert_called_once()

    def test_confirmacao_cancelada_por_outro_assunto_ou_limpeza(self):
        candidato, criar = provedor("Local", [resposta("Certo.")] * 3)
        with patch.object(self.ia, "PROVEDORES", [candidato]):
            self.ia.conversar("Ligar")
            self.ia.conversar("Você conhece o Batman?")
            self.ia.conversar("Sim")
            self.assertFalse(laboratorio.estado["luzes"])
            self.ia.conversar("Ligar")
            self.ia.limpar_memoria()
            self.ia.conversar("Sim")
            self.assertFalse(laboratorio.estado["luzes"])
        self.assertEqual(criar.call_count, 3)

    def test_falha_local_nao_confirma_luzes(self):
        with patch.object(self.ia, "executar_ferramenta", return_value={"sucesso": False}):
            self.assertIn("Não consegui confirmar", self.ia.conversar("Ligue as luzes"))
        self.assertFalse(laboratorio.estado["luzes"])

    def test_ordem_curta_requer_contexto_e_respeita_negacao(self):
        from jarvis.ferramentas import comandos_de_iluminacao

        self.assertEqual(comandos_de_iluminacao("Desligar"), set())
        for texto in ("Não desliga", "Se puder, desliga", "Desligar o computador",
                      "Escreva um exemplo e desligar"):
            with self.subTest(texto=texto):
                self.assertEqual(comandos_de_iluminacao(texto, retoma_luzes=True), set())

    def test_sensor_consultado_na_origem_operacional(self):
        candidato, criar = provedor("Local", [resposta(None, chamada("consultar_temperatura")),
                                               resposta("A leitura é de vinte e sete vírgula três graus Celsius.")])
        self.ia.eventos.erro("tts", RuntimeError("privado"))
        with patch.object(self.ia, "PROVEDORES", [candidato]), patch.dict(laboratorio.estado, temperatura=27.3):
            texto = self.ia.conversar("Qual é a temperatura?")
        self.assertIn('retirado', texto)
        criar.assert_not_called()

    def test_streaming_ignora_reasoning_e_faz_fallback_antes_da_primeira_frase(self):
        from contextlib import nullcontext
        from threading import Event

        def pacote(conteudo, fim=None):
            return NS(choices=[NS(delta=NS(content=conteudo, reasoning_content="texto interno"),
                                  finish_reason=fim)])

        primeiro, criar1 = provedor("Primeiro", [RuntimeError()])
        segundo, criar2 = provedor("Segundo", [nullcontext(iter([
            pacote(None), pacote("Os polvos têm três"), pacote(" corações. "),
            pacote("Dois bombeiam sangue às brânquias."), pacote(None, "stop"),
        ]))])
        trechos = []
        with patch.object(self.ia, "PROVEDORES", [primeiro, segundo]):
            self.ia.transmitir_conversa("Fale dos polvos.", trechos.append, Event())
        self.assertEqual(trechos, ["Os polvos têm três corações.", "Dois bombeiam sangue às brânquias."])
        for criar in (criar1, criar2):
            self.assertTrue(criar.call_args.kwargs["stream"])
            self.assertNotIn("tools", criar.call_args.kwargs)
        self.assertEqual(self.ia.historico, [])

    def test_streaming_falha_depois_de_enviar_nao_reinicia_nem_envia_json(self):
        from contextlib import nullcontext
        from threading import Event

        def fluxo():
            yield NS(choices=[NS(delta=NS(content="Os polvos têm três corações. "), finish_reason=None)])
            yield NS(choices=[NS(delta=NS(content='{"tool_calls": []}'), finish_reason="stop")])

        primeiro, _ = provedor("Primeiro", [nullcontext(fluxo())])
        segundo, criar = provedor("Segundo", [])
        trechos = []
        with patch.object(self.ia, "PROVEDORES", [primeiro, segundo]):
            with self.assertRaisesRegex(RuntimeError, "perdeu a conexão"):
                self.ia.transmitir_conversa("Fale dos polvos.", trechos.append, Event())
        self.assertEqual(trechos, ["Os polvos têm três corações."])
        criar.assert_not_called()

    def test_correcao_e_negacao_nao_repetem_acao_e_preservam_contexto(self):
        candidato, criar = provedor("Local", [])
        with patch.object(self.ia, "PROVEDORES", [candidato]):
            self.ia.conversar("Ligue as luzes")
            self.ia.conversar("Não faça isso")
            self.assertTrue(laboratorio.estado["luzes"])
            self.ia.conversar("Na verdade apague as luzes")
            self.assertFalse(laboratorio.estado["luzes"])
            self.ia.conversar("Esqueça essa pergunta")
            self.assertFalse(laboratorio.estado["luzes"])
        criar.assert_not_called()

    def test_repeticao_de_function_call_nao_executa_mutacao_duas_vezes(self):
        candidato, _ = provedor("Local", [
            resposta(None, chamada("ligar_luzes"), chamada("ligar_luzes")),
            resposta("A iluminação está ligada."),
        ])
        with patch.object(self.ia, "PROVEDORES", [candidato]), \
             patch.object(self.ia, "executar_ferramenta", wraps=self.ia.executar_ferramenta) as executar:
            self.ia.conversar("Ligue as luzes e consulte a temperatura.")
        executar.assert_called_once_with("ligar_luzes", "{}")
