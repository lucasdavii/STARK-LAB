"""Fluxo principal offline: nenhuma API, microfone ou alto-falante real."""
import contextlib
import io
import runpy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from jarvis import aprender, transcricao, falar, ferramentas, laboratorio, iluminacao
from jarvis.eventos import Estado, GerenciadorEventos
from jarvis.contexto import Contexto


class TestFluxoEstados(unittest.TestCase):
    def test_voz_natural_preserva_conversacao_e_captura(self):
        from jarvis.fluxo_voz import ResultadoVoz
        frases = iter(['Jarvis fale dos polvos', 'Jarvis encerrar sistema'])
        escutar = Mock(side_effect=lambda **kw: next(frases))
        falar_texto = Mock(return_value=ResultadoVoz(('Resposta.',), False, False))
        conversar = Mock(return_value='Resposta.')
        streaming_ia = Mock()
        modulos = {
            'escutar': SimpleNamespace(escutar=escutar),
            'transcricao': SimpleNamespace(selecionar_transcricao=lambda r, **kw: (r, r),
                pedido_retomada=transcricao.pedido_retomada, extrair_comando_ativacao=transcricao.extrair_comando_ativacao),
            'falar': SimpleNamespace(ConfiguracaoVoz=falar.ConfiguracaoVoz, preparar_voz=Mock(),
                falar=Mock(), sintetizar=Mock(), reproduzir=Mock()),
            'fluxo_voz': SimpleNamespace(tecla_interromper=lambda: contextlib.nullcontext(lambda: False), tocar_resposta=falar_texto),
            'ia': SimpleNamespace(conversar=conversar, limpar_memoria=Mock(), configurar_inteligencia_offline=Mock(),
                configurar_memoria=lambda **kw: Contexto(), limpar_contexto_operacional=Mock(), transmitir_conversa=streaming_ia,
                pode_transmitir=Mock(return_value=False), salvar_historico=Mock()),
            'aprender': aprender, 'laboratorio': laboratorio, 'iluminacao': iluminacao,
            'eventos': SimpleNamespace(Estado=Estado, eventos=GerenciadorEventos()),
        }
        with patch.dict(sys.modules, modulos), patch.dict('os.environ', {'ELEVENLABS_ALLOW_PAID': 'false'}), \
             patch.object(sys, 'argv', ['main.py', '--voz', '--tts-engine', 'elevenlabs', '--tts-voice', 'davi']), \
             contextlib.redirect_stdout(io.StringIO()):
            runpy.run_path(str(Path(__file__).resolve().parents[1] / 'jarvis/main.py'), run_name='__main__')
        conversar.assert_called_once_with('fale dos polvos')
        streaming_ia.assert_not_called()
        falar_texto.assert_called_once()
        self.assertTrue(escutar.call_args_list[0].kwargs['adaptativo'])
        self.assertTrue(callable(escutar.call_args_list[0].kwargs['ao_iniciar_stt']))

    def test_ativacao_continuacao_reposo_retomada_e_saida(self):
        bus = GerenciadorEventos()
        fila = bus.assinar()
        frases = iter(['Bom dia, Jarvis', 'Jarvis ligar as luzes', 'e a temperatura',
                       'entre em repouso', 'Jarvis volte', 'encerrar sistema'])
        def escutar(**kwargs):
            with bus.operacao(Estado.LISTENING):
                return next(frases)
        comandos = []
        def conversar(comando):
            self.assertEqual(bus.estado, Estado.PROCESSING)
            comandos.append(comando)
            ferramentas.executar_ferramenta('consultar_estado', '{}')
            return 'Resposta simulada.'
        def reproduzir(*args):
            with bus.audio_lock:
                with bus.operacao(Estado.SPEAKING):
                    pass
            return SimpleNamespace(engine='piper', voice='pt_BR-jeff-medium',
                                   tempo_geracao_s=.01, duracao_s=.1, fator_tempo_real=.1)
        sintetizar = Mock(side_effect=reproduzir)
        preparar = Mock()
        modulos = {
            'eventos': SimpleNamespace(Estado=Estado, eventos=bus),
            'escutar': SimpleNamespace(escutar=escutar),
            'ia': SimpleNamespace(conversar=conversar, limpar_memoria=Mock(),
                                  configurar_inteligencia_offline=Mock(),
                                  configurar_memoria=lambda **kw: Contexto(),
                                  limpar_contexto_operacional=Mock()),
            'transcricao': SimpleNamespace(
                selecionar_transcricao=lambda r, **kw: (transcricao.normalizar_ativacao(r), r),
                pedido_retomada=transcricao.pedido_retomada,
                extrair_comando_ativacao=transcricao.extrair_comando_ativacao),
            'aprender': aprender,
            'laboratorio': laboratorio, 'iluminacao': iluminacao,
            'falar': SimpleNamespace(ConfiguracaoVoz=falar.ConfiguracaoVoz,
                                    preparar_voz=preparar, falar=sintetizar,
                                    sintetizar=Mock(), reproduzir=Mock()),
        }
        with patch.dict(sys.modules, modulos), patch.object(ferramentas, 'eventos', bus), \
             patch.object(sys, 'argv', ['main.py', '--continuo', '--voz', '--voz-classica', '--tts-engine', 'piper',
                                        '--tts-speed', '1.1', '--tts-volume', '.7']), \
             contextlib.redirect_stdout(io.StringIO()):
            runpy.run_path(str(Path(__file__).resolve().parents[1] / 'jarvis/main.py'), run_name='__main__')
        modulos['ia'].limpar_contexto_operacional.assert_called_once()
        self.assertEqual(comandos[:3], ['Bom dia', 'ligar as luzes', 'e a temperatura'])
        self.assertIn('Retome nossa conversa', comandos[3])
        self.assertEqual(len(comandos), 4)
        preparar.assert_called_once()
        config = preparar.call_args.args[0]
        self.assertEqual(config.voice, 'pt_BR-jeff-medium')
        self.assertEqual((config.speed, config.volume), (1.1, .7))
        self.assertEqual(sintetizar.call_count, 5)
        estados = {fila.get_nowait().estado for _ in range(fila.qsize())}
        self.assertTrue({Estado.IDLE, Estado.LISTENING, Estado.PROCESSING,
                         Estado.EXECUTING, Estado.SPEAKING}.issubset(estados))
        self.assertEqual(bus.estado, Estado.IDLE)

    def test_interrupcao_vai_direto_para_proxima_fala_e_guarda_trecho_ouvido(self):
        from jarvis.fluxo_voz import ResultadoVoz

        frases = iter(["Jarvis fale dos polvos", "Explique melhor", "Jarvis encerrar sistema"])
        escutar = Mock(side_effect=lambda **kw: next(frases))
        historico = Mock()
        tocar = Mock(side_effect=[
            ResultadoVoz(("Polvos têm três corações.",), True, False),
            ResultadoVoz(("Dois deles bombeiam sangue para as brânquias.",), False, False),
        ])
        modulos = {
            "escutar": SimpleNamespace(escutar=escutar),
            "transcricao": SimpleNamespace(
                selecionar_transcricao=lambda r, **kw: (r, r),
                pedido_retomada=transcricao.pedido_retomada,
                extrair_comando_ativacao=transcricao.extrair_comando_ativacao,
            ),
            "falar": SimpleNamespace(ConfiguracaoVoz=falar.ConfiguracaoVoz,
                                     preparar_voz=Mock(), falar=Mock(),
                                     sintetizar=Mock(), reproduzir=Mock()),
            "fluxo_voz": SimpleNamespace(tecla_interromper=lambda: contextlib.nullcontext(lambda: False),
                                        tocar_resposta=tocar),
            "ia": SimpleNamespace(conversar=Mock(), limpar_memoria=Mock(),
                                  configurar_inteligencia_offline=Mock(),
                                  configurar_memoria=lambda **kw: Contexto(),
                                  limpar_contexto_operacional=Mock(),
                                  pode_transmitir=lambda cmd: True,
                                  salvar_historico=historico, transmitir_conversa=Mock()),
            "aprender": aprender,
            "laboratorio": laboratorio, "iluminacao": iluminacao,
            "eventos": SimpleNamespace(Estado=Estado, eventos=GerenciadorEventos()),
        }
        with patch.dict(sys.modules, modulos), patch.object(sys, "argv", ["main.py", "--voz", "--tts-engine", "piper"]), \
             contextlib.redirect_stdout(io.StringIO()):
            runpy.run_path(str(Path(__file__).resolve().parents[1] / "jarvis/main.py"), run_name="__main__")
        self.assertEqual(escutar.call_args_list[1].kwargs["limite_espera_s"], 8)
        self.assertEqual(historico.call_args_list[0].args[0], "fale dos polvos")
        trecho = historico.call_args_list[0].args[1]
        self.assertIn("Polvos têm três corações.", trecho)
        self.assertIn("A resposta parou aqui", trecho)
        self.assertEqual(historico.call_args_list[1].args[0], "Explique melhor")
        self.assertEqual(tocar.call_count, 2)
