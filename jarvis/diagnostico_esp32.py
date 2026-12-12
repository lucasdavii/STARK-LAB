"""Diagnóstico serial interativo; não usa IA nem voz paga."""
import argparse
import time
from threading import Event, Thread

from .eventos import GerenciadorEventos
from .serial_lab import ESP32Hardware, abrir_serial

CANAIS = {'vermelho': ('helmet_eyes', 'D2'), 'reator': ('arc', 'D23'),
          'branco': ('lab_lights', 'D13')}


def consultar(placa, dev, acao, dados=None):
    try:
        ident, futuro = placa.solicitar(dev, acao, dados or {})
        resposta = futuro.result(timeout=4)
        if resposta.get('success') is not True:
            print(f'{dev}: não confirmado ({resposta.get("code", "resposta negativa")}).')
            return None
        return resposta.get('payload', {})
    except (OSError, TimeoutError, ValueError) as erro:
        print(f'{dev}: sem confirmação ({type(erro).__name__}); não repita automaticamente.')
        return None


def main():
    p = argparse.ArgumentParser(description='Teste serial independente do JARVIS e da ElevenLabs.')
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument('--porta', help='Ex.: /dev/ttyUSB0')
    g.add_argument('--simular', action='store_true', help='Usa emulador local sem placa.')
    args = p.parse_args()
    parar = Event(); emulador = thread = None
    if args.simular:
        from .emulador_esp32 import Emulador
        emulador = Emulador()
        thread = Thread(target=emulador.rodar, args=(parar,), daemon=True); thread.start()
        porta = emulador.porta
    else:
        porta = args.porta
    placa = ESP32Hardware(lambda: abrir_serial(porta), GerenciadorEventos())
    try:
        limite = time.monotonic()+5
        while not placa.status()['conectado'] and time.monotonic()<limite:
            time.sleep(.05)
        if not placa.status()['conectado']:
            print('Não houve handshake. Verifique a porta, firmware de bancada e feche o Monitor Serial.')
            return 1
        print('SIMULAÇÃO' if args.simular else 'ESP32 conectada: resposta serial não comprova que o LED acendeu fisicamente.')
        print('Comandos: vermelho on/off, reator on/off, branco on/off, estado, ldr, sair')
        print('Após sair, o watchdog do firmware pode apagar os canais por segurança.')
        while True:
            try:
                entrada = input('teste> ').strip().lower().split()
            except (EOFError, KeyboardInterrupt):
                print(); break
            if not entrada: continue
            if entrada == ['sair']: break
            if entrada == ['estado']:
                for nome,(dev,pino) in CANAIS.items():
                    r=consultar(placa,dev,'read')
                    if r is not None: print(f'{nome} ({pino}): PWM {r.get("brightness", "indisponível")} / 255')
            elif entrada == ['ldr']:
                r=consultar(placa,'ldr','read')
                if r is not None: print('LDR: luminosidade',r.get('luminosidade','indisponível'),'%')
            elif len(entrada)==2 and entrada[0] in CANAIS and entrada[1] in ('on','off'):
                nome=entrada[0]; dev,pino=CANAIS[nome]; valor=255 if entrada[1]=='on' else 0
                r=consultar(placa,dev,'set_brightness',{'brightness':valor})
                if r is not None and r.get('brightness')==valor:
                    origem = 'Emulador' if placa.status().get('emulado') else 'ESP32'
                    print(f'{nome} ({pino}): {origem} confirmou PWM {valor}. Confira o LED visualmente.')
                elif r is not None:
                    print(f'{nome}: resposta divergente; estado não confirmado.')
            else: print('Comando inválido. Use: vermelho/reator/branco on/off, estado, ldr ou sair.')
    finally:
        placa.fechar(); parar.set()
        if thread: thread.join(2)
        if emulador: emulador.fechar()
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
