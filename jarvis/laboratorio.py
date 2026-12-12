"""Fachada usada pelas ferramentas, HUD e automações."""
if __package__:
    from .eventos import eventos
    from .gemeo import GerenciadorHardware, Modo, VirtualHardware
    from .automacoes import Automacoes
else:
    from eventos import eventos
    from gemeo import GerenciadorHardware, Modo, VirtualHardware
    from automacoes import Automacoes

estado = {"luzes": False, "temperatura": 26.5, "umidade": 65}
virtual = VirtualHardware(estado)
hardware = GerenciadorHardware(virtual)
automacoes = Automacoes(hardware, eventos)
contexto = None


def configurar(modo, porta=None, virtuais=(), proativo=True, config=None):
    global hardware, automacoes
    modo = Modo(modo)
    fisico = None
    config = {} if config is None else config
    if porta and modo != Modo.VIRTUAL:
        import serial  # valida a dependência antes de iniciar o worker

        if __package__:
            from .serial_lab import ESP32Hardware, abrir_serial
        else:
            from serial_lab import ESP32Hardware, abrir_serial
        fisico = ESP32Hardware(lambda: abrir_serial(porta), eventos, **config.get("serial", {}))
    try:
        novo_hardware = GerenciadorHardware(virtual, fisico, modo, virtuais)
        novas_automacoes = Automacoes(novo_hardware, eventos)
        novas_automacoes.proativo = proativo
        novas_automacoes.carregar(config.get("automacoes", {}))
    except Exception:
        if fisico:
            fisico.fechar()
        raise
    fechar()
    hardware, automacoes = novo_hardware, novas_automacoes
    automacoes.iniciar()


def fechar():
    automacoes.fechar()
    if hardware.fisico:
        hardware.fisico.fechar()


def _luzes(brilho):
    resp = hardware.operar("helmet_eyes", "set_brightness", {"brightness": brilho})
    if resp.get("sucesso"):
        return {"sucesso": True, "simulado": resp["simulado"],
                "luzes": "ligadas" if brilho else "desligadas"}
    return resp


def ligar_luzes():
    return _luzes(255)


def desligar_luzes():
    return _luzes(0)


def _medicao(campo, unidade):
    resp = hardware.operar("dht22", "read", {})
    leitura = resp.get("leituras", {}).get(campo, {})
    if not leitura.get("valido"):
        return {"sucesso": False, "erro": "Sem leitura atual", "simulado": resp.get("simulado", False)}
    return {"simulado": resp["simulado"], campo: leitura["valor"], "unidade": unidade}


def consultar_temperatura():
    return _medicao("temperatura", "Celsius")


def consultar_umidade():
    return _medicao("umidade", "%")


def consultar_estado():
    pwm = hardware.operar("helmet_eyes", "read", {})
    try:
        from .componentes import ativo
    except ImportError:
        from componentes import ativo
    if not ativo('dht22'):
        brilho = pwm.get('leituras', {}).get('brightness', {}).get('valor')
        return {'simulado': pwm.get('simulado', False),
                'luzes': None if brilho is None else bool(brilho)}
    dht = hardware.operar("dht22", "read", {})
    brilho = pwm.get("leituras", {}).get("brightness", {}).get("valor")
    simulacoes = [pwm.get("simulado", False), dht.get("simulado", False)]
    leituras = dht.get("leituras", {})
    resposta = {"simulado": all(simulacoes),
                "luzes": None if brilho is None else bool(brilho),
                "temperatura": leituras.get("temperatura", {}).get("valor"),
                "umidade": leituras.get("umidade", {}).get("valor")}
    if not all(simulacoes):
        resposta["origens"] = dict(luzes="simulada" if simulacoes[0] else "física",
                                  dht22="simulada" if simulacoes[1] else "física")
    return resposta


def consultar_telemetria():
    return hardware.diagnostico()


def consultar_automacoes():
    return {"regras": automacoes.estado()}


def consultar_dispositivo(dispositivo):
    return hardware.operar(dispositivo, "read", {})


def ajustar_brilho(dispositivo, brightness):
    return hardware.operar(dispositivo, "set_brightness", {"brightness": brightness})


def variar_brilho(dispositivo, delta):
    with hardware.lock:
        leitura = hardware.operar(dispositivo, "read", {})
        brilho = leitura.get("leituras", {}).get("brightness", {}).get("valor")
        if brilho is None:
            return {"sucesso": False, "simulado": leitura.get("simulado", False),
                    "erro": "Brilho atual indisponível"}
        return ajustar_brilho(dispositivo, max(0, min(255, brilho + delta)))


def escrever_lcd(texto):
    return hardware.operar("lcd", "set_text", {"texto": texto})


def alerta_sonoro(alerta_ms):
    if type(alerta_ms) is not int or not 1 <= alerta_ms <= 1000:
        return {'sucesso': False, 'erro': 'Duração inválida'}
    try:
        import numpy as np
        if __package__:
            from .falar import ResultadoSintese, reproduzir
        else:
            from falar import ResultadoSintese, reproduzir
        taxa = 24000
        t = np.arange(round(taxa * alerta_ms / 1000)) / taxa
        onda = (0.15 * np.sin(2*np.pi*880*t) * np.minimum(1, np.minimum(t*100, (alerta_ms/1000-t)*100))).astype('float32')
        if not reproduzir(ResultadoSintese(onda, taxa, 0, 'alerta', 'local'), pausa_final_s=.2):
            return {'sucesso': False, 'erro': 'Áudio do notebook não foi reproduzido'}
        return {'sucesso': True, 'simulado': False, 'origem': 'notebook'}
    except Exception as erro:
        return {'sucesso': False, 'erro': 'Áudio do notebook indisponível', 'classe': type(erro).__name__}


def configurar_automacao(regra, habilitada):
    automacoes.configurar(regra, habilitada)
    eventos.emitir("configuracao_automacao", regra=regra, habilitada=habilitada, sucesso=True)
    return {"sucesso": True, "regra": regra, "habilitada": habilitada}


sessao_offline = None
motor_rotinas = None
motor_apresentacao = None


def controle_hud(pedido):
    """Canal local com operações explícitas, sem execução arbitrária."""
    tipo = pedido["tipo"]
    if tipo == "inteligencia" and sessao_offline is not None:
        return sessao_offline.solicitar(pedido)
    if tipo == 'rotina' and motor_rotinas is not None:
        if pedido.get('acao')=='cancelar':
            return {'sucesso':True,'mensagem':motor_rotinas.cancelar()}
        if pedido.get('acao')=='iniciar' and isinstance(pedido.get('nome'),str):
            return {'sucesso':True,'mensagem':motor_rotinas.iniciar(pedido['nome'])}
        return {'sucesso':False,'erro':'Pedido de rotina inválido'}
    if tipo == 'apresentacao' and motor_apresentacao is not None:
        acao=pedido.get('acao')
        if acao=='iniciar':
            mensagem=motor_apresentacao.iniciar(pedido.get('formato','padrao'))
        elif acao in ('pausar','continuar','avancar','voltar','repetir','pular','interativo','encerrar','cancelar'):
            mensagem=motor_apresentacao.controlar(acao)
        else:
            return {'sucesso':False,'erro':'Controle inválido'}
        return {'sucesso':True,'mensagem':mensagem}
    if tipo == "memoria" and contexto is not None:
        return contexto.solicitar_hud(pedido)
    if tipo in ("cenario", "sensor", "disponibilidade", "conexao"):
        with virtual.lock:
            if tipo == "cenario":
                virtual.cenario(pedido["cenario"])
            elif tipo == "sensor":
                virtual.ajustar(pedido["campo"], pedido["valor"])
            elif tipo == "disponibilidade":
                dev, valor = pedido["dispositivo"], pedido["valor"]
                if dev not in virtual.disponiveis or type(valor) is not bool:
                    raise ValueError("Dispositivo ou estado inválido")
                virtual.disponiveis[dev] = valor
            elif tipo == "conexao":
                if type(pedido["valor"]) is not bool:
                    raise ValueError("Estado inválido")
                virtual.conexao(pedido["valor"])
        return {"sucesso": True, "simulado": True}
    if tipo == "automacao":
        return configurar_automacao(pedido["regra"], pedido["habilitada"])
    if tipo == "controle":
        return hardware.operar(pedido["dispositivo"], pedido["acao"], pedido["dados"])
    raise ValueError("Controle desconhecido")


class OlhosReativos:
    """Reator reage apenas durante reprodução; comandos manuais têm prioridade."""
    conectado = False

    def __init__(self):
        self._ativo = False
        self._backend = None
        self._geracao = None
        self._leitura = None
        self._original = None

    def sincronizar(self, ativo):
        if ativo and not self._ativo:
            self._ativo = True
            self._backend = hardware.backend('arc')
            b = self._backend
            if b is not None and hasattr(b, 'geracao_visual') and b.disponivel('arc'):
                try:
                    self._geracao = b.geracao_visual('arc')
                    _, self._leitura = b.solicitar('arc', 'read', {})
                except (OSError, ValueError):
                    self._leitura = None
        elif not ativo and self._ativo:
            self._restaurar()
            self._ativo = False

    def _restaurar(self):
        if self._backend is not None and self._original is not None:
            self._backend.visual_condicional('arc', {'brightness': self._original}, self._geracao)
        self._backend = self._leitura = self._original = self._geracao = None

    def atualizar(self, pwm):
        b = self._backend
        if self._ativo and b is not None and self._leitura is not None and self._original is None and self._leitura.done():
            try:
                resp = self._leitura.result()
                valor = resp.get('payload', {}).get('brightness')
                if resp.get('success') is True and type(valor) is int and 0 <= valor <= 255:
                    self._original = valor
                else:
                    self._leitura = None
            except (OSError, TimeoutError):
                self._leitura = None
        if self._ativo and b is not None and self._original is not None:
            if not b.visual_condicional('arc', {'brightness': max(24, pwm)}, self._geracao):
                self._backend = self._leitura = self._original = None
        return pwm

    def fechar(self):
        self._restaurar()
