import json
import unittest
from queue import Empty

from jarvis.eventos import Estado, GerenciadorEventos


class TestEventos(unittest.TestCase):
    def test_filas_independentes_limite_e_json(self):
        bus = GerenciadorEventos()
        pequeno = bus.assinar(2)
        grande = bus.assinar(10)
        for estado in (Estado.LISTENING, Estado.PROCESSING, Estado.EXECUTING):
            bus.mudar(estado)
        self.assertEqual(pequeno.qsize(), 2)
        self.assertEqual(grande.qsize(), 3)
        evento = pequeno.get_nowait()
        self.assertEqual(evento.sequencia, 2)
        serializado = json.loads(json.dumps(evento.como_dict()))
        self.assertEqual(serializado['estado'], 'PROCESSING')
        self.assertEqual(serializado['dados']['anterior'], 'LISTENING')
        bus.desassinar(pequeno)
        pequeno.get_nowait()
        bus.mudar(Estado.IDLE)
        with self.assertRaises(Empty):
            pequeno.get_nowait()

    def test_erro_retorna_ao_estado_anterior_sem_expor_mensagem(self):
        bus = GerenciadorEventos()
        fila = bus.assinar()
        bus.mudar(Estado.PROCESSING)
        with self.assertRaises(ValueError):
            with bus.operacao(Estado.EXECUTING):
                raise ValueError('conteudo privado')
        eventos = [fila.get_nowait().como_dict() for _ in range(fila.qsize())]
        self.assertIn('ERROR', [e['estado'] for e in eventos])
        self.assertNotIn('conteudo privado', json.dumps(eventos))
        self.assertEqual(bus.estado, Estado.PROCESSING)
