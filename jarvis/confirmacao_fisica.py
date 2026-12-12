"""Espera limitada por confirmação serial; nunca envia outra operação."""
import json
import time
from queue import Empty


def executar_confirmado(executar, nome, argumentos, bus, prazo_s=1.5):
    fila = bus.assinar(tipos={'comando_fisico'})
    try:
        resultado = executar(nome, json.dumps(argumentos, ensure_ascii=False))
        ident = resultado.get('id')
        if not resultado.get('pendente') or not ident:
            return resultado
        fim = time.monotonic() + prazo_s
        while True:
            restante = fim - time.monotonic()
            if restante <= 0:
                return resultado
            try:
                dados = fila.get(timeout=restante).como_dict()['dados']
            except Empty:
                return resultado
            if dados.get('id') != ident:
                continue
            if dados.get('sucesso') is not True:
                return {'sucesso': False, 'erro': 'A ESP32 não confirmou o comando',
                        'simulado': resultado.get('simulado', False)}
            confirmado = {**resultado, **argumentos, 'pendente': False, 'sucesso': True,
                          'confirmado_fisico': not resultado.get('simulado', False)}
            if nome in ('ligar_luzes', 'desligar_luzes'):
                confirmado['luzes'] = 'ligadas' if nome == 'ligar_luzes' else 'desligadas'
            return confirmado
    finally:
        bus.desassinar(fila)
