"""Janela opcional de iluminação virtual, recebendo eventos pela entrada padrão."""
import json
import math
import re
import textwrap
import queue
import resource
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox
if __package__:
    from .gemeo import CENARIOS, PADRAO, REGISTRO
    from .componentes import ativo as componente_ativo
else:
    from gemeo import CENARIOS, PADRAO, REGISTRO
    from componentes import ativo as componente_ativo
from collections import deque


class CenaRetida:
    """Reaproveita os itens do Canvas entre quadros, sem limpar a tela."""
    def __init__(self, canvas):
        self.canvas = canvas
        self.itens = []
        self.posicao = 0
        self.reordenar = False

    def iniciar(self):
        self.posicao = 0

    def finalizar(self):
        for _, item, _, _ in self.itens[self.posicao:]:
            self.canvas.delete(item)
        del self.itens[self.posicao:]
        if self.reordenar:
            for _, item, _, _ in self.itens:
                self.canvas.tag_raise(item)
            self.reordenar = False

    def criar(self, tipo, *coordenadas, **opcoes):
        i = self.posicao
        self.posicao += 1
        if i < len(self.itens) and self.itens[i][0] != tipo:
            self.canvas.delete(self.itens[i][1])
            item = getattr(self.canvas, 'create_' + tipo)(*coordenadas, **opcoes)
            self.itens[i] = (tipo, item, coordenadas, opcoes.copy())
            self.reordenar = True
            return item
        if i >= len(self.itens):
            item = getattr(self.canvas, 'create_' + tipo)(*coordenadas, **opcoes)
            self.itens.append((tipo, item, coordenadas, opcoes.copy()))
        else:
            _, item, antigas, anteriores = self.itens[i]
            if coordenadas != antigas:
                self.canvas.coords(item, *coordenadas)
            if opcoes != anteriores:
                atualizadas = opcoes.copy()
                if 'tags' in anteriores and 'tags' not in atualizadas:
                    atualizadas['tags'] = ()
                self.canvas.itemconfigure(item, **atualizadas)
            self.itens[i] = (tipo, item, coordenadas, opcoes.copy())
        return item

    def __getattr__(self, nome):
        if nome.startswith('create_'):
            return lambda *args, **kw: self.criar(nome[7:], *args, **kw)
        return getattr(self.canvas, nome)


def pagina_legenda(texto, colunas, progresso=0.0):
    texto = re.sub(r'\[[^\]]*\]', '', str(texto)).strip()
    if texto.startswith(('{', '```')):
        texto = 'Conteúdo técnico oculto na legenda.'
    frases = re.split(r'(?<=[.!?])\s+', texto) if texto else ['']
    paginas = []
    for frase in frases:
        linhas = textwrap.wrap(frase, width=max(1, colunas), break_long_words=True,
                               break_on_hyphens=False) or ['']
        if len(linhas) <= 2 and paginas and len(paginas[-1]) + len(linhas) <= 2:
            paginas[-1].extend(linhas)
        else:
            paginas.extend(linhas[i:i+2] for i in range(0, len(linhas), 2))
    progresso = max(0.0, min(.999, float(progresso)))
    return '\n'.join(paginas[min(len(paginas)-1, int(progresso*len(paginas)))])


def main():
    janela = tk.Tk()
    janela.title("STARK OS — J.A.R.V.I.S. Interface 2.0")
    janela.configure(bg="#030B13")
    janela.geometry("1366x768")
    janela.minsize(680, 560)
    estilo = ttk.Style(janela)
    estilo.theme_use("clam")
    estilo.configure(".", background="#10202a", foreground="#c9f8ff", fieldbackground="#152d39")
    estilo.configure("TNotebook.Tab", padding=(8, 6))
    abas = ttk.Notebook(janela, width=375)
    abas.pack(side="right", fill="y", padx=10, pady=12)
    paineis = {}
    for nome in ("Ambiente", "Dispositivos", "Diagnóstico", "Automações", "Simulação", "Memória", "Serviços", "Rotinas", "Apresentação"):
        painel = ttk.Frame(abas, padding=10)
        abas.add(painel, text=nome)
        paineis[nome] = painel

    def enviar(tipo, **dados):
        print(json.dumps(dict(tipo=tipo, **dados), ensure_ascii=False), flush=True)

    def entrada(painel, titulo, opcoes):
        ttk.Label(painel, text=titulo).pack(anchor="w", pady=(8, 2))
        seletor = ttk.Combobox(painel, values=list(opcoes), state="readonly", width=26)
        seletor.current(0)
        seletor.pack(anchor="w")
        return seletor

    aba_rotinas=paineis['Rotinas']
    texto_rotinas=tk.StringVar(value='Nenhuma rotina em execução')
    ttk.Label(aba_rotinas,textvariable=texto_rotinas,wraplength=350,justify='left').pack(anchor='w',pady=8)
    ttk.Button(aba_rotinas,text='Cancelar rotina',command=lambda:enviar('rotina',acao='cancelar')).pack(anchor='w')

    aba_apresentacao=paineis['Apresentação']
    texto_apresentacao=tk.StringVar(value='Aguardando apresentação')
    ttk.Label(aba_apresentacao,textvariable=texto_apresentacao,wraplength=350,justify='left').pack(anchor='w',pady=8)
    formato_apresentacao=tk.StringVar(value='padrao')
    ttk.Combobox(aba_apresentacao,textvariable=formato_apresentacao,
                 values=('padrao','rapida','completa','livre'),state='readonly',width=16).pack(anchor='w',pady=3)
    ttk.Button(aba_apresentacao,text='Iniciar',
               command=lambda:enviar('apresentacao',acao='iniciar',formato=formato_apresentacao.get())).pack(anchor='w',pady=1)
    for rotulo,acao in [('Pausar','pausar'),('Continuar','continuar'),
                        ('Voltar','voltar'),('Avançar','avancar'),('Repetir','repetir'),
                        ('Pular','pular'),('Interação livre','interativo'),
                        ('Encerrar','encerrar'),('Cancelar','cancelar')]:
        ttk.Button(aba_apresentacao,text=rotulo,command=lambda a=acao:enviar('apresentacao',acao=a)).pack(anchor='w',pady=1)

    serv = paineis["Serviços"]
    serv_status = tk.StringVar(value="Aguardando diagnóstico dos serviços")
    ttk.Label(serv, textvariable=serv_status, wraplength=350).pack(anchor="w", pady=8)
    ttk.Button(serv, text="Forçar offline", command=lambda: enviar("inteligencia", acao="offline", ativo=True)).pack(anchor="w")
    ttk.Button(serv, text="Retomar automático", command=lambda: enviar("inteligencia", acao="offline", ativo=False)).pack(anchor="w", pady=5)
    ttk.Label(serv, text="Entrada textual de emergência").pack(anchor="w", pady=8)
    texto_entrada = ttk.Entry(serv, width=35)
    texto_entrada.pack(anchor="w")
    def enviar_texto(_=None):
        enviar("inteligencia", acao="texto", texto=texto_entrada.get())
        texto_entrada.delete(0, "end")
    texto_entrada.bind("<Return>", enviar_texto)
    ttk.Button(serv, text="Enviar", command=enviar_texto).pack(anchor="w", pady=5)

    mem = paineis["Memória"]
    memoria_status = tk.StringVar(value="Aguardando contexto")
    ttk.Label(mem, textvariable=memoria_status, wraplength=350).pack(anchor="w")
    busca = ttk.Entry(mem, width=32)
    busca.pack(anchor="w", pady=5)
    ttk.Button(mem, text="Buscar memórias", command=lambda: enviar("memoria", acao="buscar", consulta=busca.get())).pack(anchor="w")
    lista_mem = ttk.Treeview(mem, columns=("categoria", "conteudo"), show="headings", height=7)
    lista_mem.heading("categoria", text="Categoria")
    lista_mem.heading("conteudo", text="Informação")
    lista_mem.column("categoria", width=95)
    lista_mem.column("conteudo", width=240)
    lista_mem.pack(fill="x", pady=8)
    detalhe_mem = tk.StringVar()
    registros_mem = {}
    lista_mem.bind("<<TreeviewSelect>>", lambda e: detalhe_mem.set("\n".join(
        f"{registros_mem[id]['conteudo']}\nOrigem: {registros_mem[id]['origem']}\nAtualizada: {registros_mem[id]['atualizada']}"
        for id in lista_mem.selection() if id in registros_mem)))
    ttk.Label(mem, textvariable=detalhe_mem, wraplength=350).pack(anchor="w")
    def excluir_memoria():
        ids = lista_mem.selection()
        if len(ids) == 1 and messagebox.askyesno("Excluir memória", "Excluir a informação selecionada e limpar o contexto atual?"):
            enviar("memoria", acao="excluir", id=ids[0])
    ttk.Button(mem, text="Excluir selecionada", command=excluir_memoria).pack(anchor="w", pady=4)
    def apagar_memorias():
        if messagebox.askyesno("Apagar todas", "Apagar todas as memórias, configurações salvas e registros operacionais?"):
            enviar("memoria", acao="apagar_tudo", confirmacao="APAGAR")
    ttk.Button(mem, text="Apagar todas", command=apagar_memorias).pack(anchor="w")
    ttk.Button(mem, text="Nova conversa", command=lambda: enviar("memoria", acao="nova")).pack(anchor="w", pady=4)
    persistencia = tk.BooleanVar()
    ttk.Checkbutton(mem, text="Memória persistente", variable=persistencia,
                    command=lambda: enviar("memoria", acao="persistencia", habilitada=persistencia.get())).pack(anchor="w")
    operacoes_mem = tk.StringVar()
    ttk.Label(mem, textvariable=operacoes_mem, wraplength=350).pack(anchor="w", pady=6)

    resumos = {}
    for nome in ("Ambiente", "Dispositivos", "Diagnóstico", "Automações"):
        texto = tk.StringVar()
        ttk.Label(paineis[nome], textvariable=texto, justify="left", wraplength=350).pack(anchor="w")
        resumos[nome] = texto

    ctr = paineis["Dispositivos"]
    canais_controle = {"Iluminação vermelha D2": "helmet_eyes", "Reator ARC D23": "arc", "Indicadores brancos D13": "lab_lights"}
    alvo = entrada(ctr, "Saída luminosa", canais_controle)
    pwm = tk.IntVar(value=100)
    ttk.Spinbox(ctr, from_=0, to=255, textvariable=pwm, width=8).pack(anchor="w", pady=4)
    ttk.Button(ctr, text="Aplicar PWM", command=lambda: enviar("controle", dispositivo=canais_controle[alvo.get()],
               acao="set_brightness", dados={"brightness": pwm.get()})).pack(anchor="w")
    if componente_ativo('lcd'):
        lcd = ttk.Entry(ctr, width=26)
        lcd.pack(anchor="w", pady=(12, 2))
        ttk.Button(ctr, text="Enviar ao LCD", command=lambda: enviar("controle", dispositivo="lcd",
                   acao="set_text", dados={"texto": lcd.get()})).pack(anchor="w")

    autom = paineis["Automações"]
    regra = entrada(autom, "Regra", tuple(x for x in ("presenca", "iluminacao", "temperatura", "som", "diagnostico") if x != 'temperatura' or componente_ativo('dht22')))
    for habilitada in (True, False):
        ttk.Button(autom, text="Habilitar" if habilitada else "Desabilitar",
                   command=lambda a=habilitada: enviar("automacao", regra=regra.get(), habilitada=a)).pack(anchor="w", pady=3)

    sim = paineis["Simulação"]
    cenario = entrada(sim, "Cenário", [x for x in CENARIOS if x != 'calor' or componente_ativo('dht22')])
    ttk.Button(sim, text="Aplicar cenário", command=lambda: enviar("cenario", cenario=cenario.get())).pack(anchor="w", pady=4)
    campo = entrada(sim, "Leitura simulada", [x for x in PADRAO if x not in ('temperatura', 'umidade') or componente_ativo('dht22')])
    valor = ttk.Entry(sim, width=12)
    valor.pack(anchor="w", pady=4)
    status = tk.StringVar()
    def ajustar():
        try:
            numero = float(valor.get().replace(",", "."))
        except ValueError:
            status.set("Digite um número válido.")
        else:
            enviar("sensor", campo=campo.get(), valor=numero)
    ttk.Button(sim, text="Aplicar leitura", command=ajustar).pack(anchor="w")
    dev = entrada(sim, "Disponibilidade simulada", [x for x in REGISTRO if componente_ativo(x)])
    for ligado in (True, False):
        ttk.Button(sim, text="Disponível" if ligado else "Indisponível",
                   command=lambda a=ligado: enviar("disponibilidade", dispositivo=dev.get(), valor=a)).pack(anchor="w", pady=2)
        ttk.Button(sim, text="Conectar ESP32 virtual" if ligado else "Desconectar ESP32 virtual",
                   command=lambda a=ligado: enviar("conexao", valor=a)).pack(anchor="w", pady=2)
    ttk.Label(sim, textvariable=status, wraplength=335).pack(anchor="w", pady=8)
    apresentacao = False
    controles_visiveis = False
    vista = tk.StringVar(value='JARVIS')
    legenda_grande = tk.BooleanVar(value=False)
    baixo_desempenho = tk.BooleanVar(value=False)
    def apresentar(_=None):
        nonlocal apresentacao
        apresentacao = not apresentacao
        janela.attributes("-fullscreen", apresentacao)
        if apresentacao:
            abas.pack_forget()
        elif controles_visiveis:
            abas.pack(side="right", fill="y", padx=10, pady=12, before=superficie)
    janela.bind("<F11>", apresentar)
    janela.bind("<Escape>", lambda e: apresentar() if apresentacao else None)
    ttk.Button(sim, text="Apresentação (F11)", command=apresentar).pack(anchor="w")
    superficie = tk.Canvas(janela, bg="#030B13", highlightthickness=0)
    superficie.pack(fill="both", expand=True)
    canvas = CenaRetida(superficie)
    abas.pack_forget()
    def alternar_paineis(_=None):
        nonlocal controles_visiveis
        if apresentacao:
            return
        controles_visiveis = not controles_visiveis
        if controles_visiveis:
            abas.pack(side='right', fill='y', padx=10, pady=12, before=superficie)
        else:
            abas.pack_forget()
    janela.bind('<F2>', alternar_paineis)
    janela.bind('<F7>', lambda evento: legenda_grande.set(not legenda_grande.get()))
    janela.bind('<F8>', lambda evento: baixo_desempenho.set(not baixo_desempenho.get()))
    for tecla, nome in (('F3','JARVIS'), ('F4','MONITORAMENTO'), ('F5','ENGENHARIA'), ('F6','DIAGNÓSTICO')):
        janela.bind('<'+tecla+'>', lambda evento, n=nome: vista.set(n))
    mensagens = queue.Queue(maxsize=1)
    historico = deque(maxlen=6)
    forma = deque([0.0] * 192, maxlen=192)
    ultimo = {"estado": "BOOTING", "pwm": 0, "rms": 0, "hardware": False}
    iniciou_janela = time.monotonic()
    ultimo_quadro = iniciou_janela
    rms_suave = 0.0
    aberto = True
    painel_atual = {}
    paineis_recebidos = queue.Queue(maxsize=1)

    def ler():
        for linha in sys.stdin:
            try:
                dados = json.loads(linha)
                painel = dados.pop("painel", None)
                if painel is not None:
                    try:
                        paineis_recebidos.get_nowait()
                    except queue.Empty:
                        pass
                    paineis_recebidos.put_nowait(painel)
                if mensagens.full():
                    try:
                        mensagens.get_nowait()
                    except queue.Empty:
                        pass
                mensagens.put_nowait(dados)
            except (ValueError, queue.Full):
                pass
        if aberto:
            while True:
                try:
                    mensagens.put_nowait({"encerrar": True})
                    break
                except queue.Full:
                    try:
                        mensagens.get_nowait()
                    except queue.Empty:
                        pass

    threading.Thread(target=ler, daemon=True).start()

    def desenhar():
        nonlocal ultimo, painel_atual, ultimo_quadro, rms_suave
        try:
            while True:
                dados = mensagens.get_nowait()
                if dados.get("encerrar"):
                    fechar()
                    return
                ultimo = dados
                forma.extend(dados.get('onda') or ([max(0., min(1., float(dados.get('rms', 0))))] * 12
                             if dados.get('estado') == 'LISTENING' else [0.0] * 12))
                historico.clear()
                historico.extend(dados.get("eventos", []))
        except queue.Empty:
            pass
        try:
            painel_atual = paineis_recebidos.get_nowait()
            dispositivos = painel_atual["dispositivos"]
            ambiente = []
            for id in (x for x in ("dht22", "hc_sr04", "ldr", "ky") if x in dispositivos):
                for campo, leitura in dispositivos[id]["leituras"].items():
                    valor_atual = leitura["valor"] if leitura["valido"] else "Indisponível"
                    ambiente.append(f"{campo.capitalize()}  {valor_atual} {leitura.get('unidade') or ''} · {leitura['origem']}")
            resumos["Ambiente"].set("\n".join(ambiente))
            resumos["Dispositivos"].set("\n".join(
                f"{d['nome']} · {d['origem']} · " + ", ".join(str(r["valor"]) for r in d["leituras"].values())
                for d in dispositivos.values() if d["tipo"] in ("pwm", "display", "som")
            ))
            conexao = painel_atual["conexao"]
            ultima = conexao.get("ultima_comunicacao")
            heartbeat = conexao.get("heartbeat_em")
            resumos["Diagnóstico"].set(
                f"Modo: {painel_atual['modo']}\nProtocolo: {conexao.get('versao') or '—'}\n"
                f"Latência: {conexao.get('latencia_ms') or 0:.1f} ms\n"
                f"Última comunicação: {time.strftime('%H:%M:%S', time.localtime(ultima)) if ultima else '—'}\n"
                f"Heartbeat: {time.strftime('%H:%M:%S', time.localtime(heartbeat)) if heartbeat else '—'}\n"
                f"Falha serial: {conexao.get('falha') or '—'}\n\n"
                + "\n".join(f"{d['nome']}: {'disponível' if d['disponivel'] else 'indisponível'}"
                              for d in dispositivos.values())
            )
            resumos["Automações"].set("\n\n".join(
                f"{r['nome']} · {'ativa' if r['habilitada'] else 'desativada'}\n{r['condicao']} → {r['acao']}\n"
                f"{len(r['historico'])} execuções recentes"
                for r in painel_atual["regras"].values()
            ))
            status.set(f"{painel_atual['cenario']} · {painel_atual['controle']}")
            r=painel_atual.get('rotinas')
            if r:
                texto_rotinas.set('Ativa: '+str(r['ativa'] or 'nenhuma')+'\nAção: '+str(r['acao'] or '—')+
                    f"\nProgresso: {r['progresso']}/{r['total']}\nPróxima: {r['proxima'] or '—'}"+
                    '\nHistórico: '+', '.join(h['nome']+' ('+h['estado']+')' for h in r['historico']))
            a=painel_atual.get('apresentacao')
            if a:
                texto_apresentacao.set(f"{a['estado']} · {a['etapa'] or '—'}\nEtapa {a['indice']}/{a['total']} · {a['progresso']}%"+
                    '\n'+', '.join(x['etapa']+': '+x['resultado'] for x in a['resultados'][-3:]))
            saude = painel_atual.get("inteligencia", {})
            if saude:
                nomes = {True: 'disponível', False: 'indisponível', None: 'não testado'}
                linhas = [f"{n}: {nomes[s.get('disponivel')]}" for n, s in saude['servicos'].items()]
                serv_status.set(saude['modalidade'] + '\nSTT: ' + saude['reconhecimento']['ativo'] + '\n' + '\n'.join(linhas))
            memoria_painel = painel_atual.get("memoria")
            if memoria_painel:
                m = memoria_painel
                ctx = m["contexto"]
                memoria_status.set(f"Sessão: {(m['sessao'] or 'aguardando')[:12]} · "
                    f"{'visitante temporário' if m['visitante'] else 'responsável'}\n"
                    f"Contexto: ~{ctx['tokens_estimados']}/{ctx['limite']} tokens · {ctx['turnos']} turnos\n"
                    f"{ctx['resumos']} trechos resumidos · {ctx['recuperadas']} memórias recuperadas\n{m['retorno']}")
                persistencia.set(m["persistencia"])
                novos = {r["id"]: r for r in m["memorias"]}
                if novos != registros_mem:
                    selecionados = lista_mem.selection()
                    lista_mem.delete(*lista_mem.get_children())
                    registros_mem.clear()
                    registros_mem.update(novos)
                    for id, r in registros_mem.items():
                        lista_mem.insert("", "end", iid=id, values=(r["categoria"], r["conteudo"]))
                    lista_mem.selection_set([id for id in selecionados if id in registros_mem])
                    detalhe_mem.set("")
                operacoes_mem.set("Histórico operacional (não é telemetria atual)\n" + "\n".join(
                    f"{r['criada'][11:19]} · {r['tipo']} · {r['dados'].get('dispositivo', '')} "
                    f"{'confirmado' if r['dados'].get('sucesso') else 'evento / sem confirmação'}"
                    for r in m["operacional"][:5]))
        except queue.Empty:
            pass
        largura = max(1, canvas.winfo_width())
        altura = max(1, canvas.winfo_height())
        canvas.iniciar()
        cyan, muted, white = '#22d3ee', '#668c9a', '#d9f6ff'
        canvas.create_rectangle(0, 0, largura, altura, fill='#030b13', outline='')
        tela_cheia = bool(janela.attributes('-fullscreen'))
        canvas.create_line(24, 72, largura-24, 72, fill='#1b4b5c')
        canvas.create_text(30, 29, anchor='w', text='◈  STARK LAB', fill=white, font=('DejaVu Sans', 15, 'bold'))
        canvas.create_text(31, 53, anchor='w', text='J.A.R.V.I.S.  /  SISTEMA LOCAL', fill=muted, font=('DejaVu Sans Mono', 8))
        saude = painel_atual.get('inteligencia', {})
        servicos_ia = [s.get('disponivel') for n,s in saude.get('servicos', {}).items() if n.startswith('ia:')]
        estado_ia = ('DISPONÍVEL' if True in servicos_ia else 'INDISPONÍVEL' if servicos_ia and all(x is False for x in servicos_ia) else 'NÃO VERIFICADA')
        if largura > 900:
            canvas.create_text(265, 30, anchor='w', text='IA  /  '+estado_ia,
                               fill='#4ade80' if estado_ia == 'DISPONÍVEL' else '#f59e0b', font=('DejaVu Sans Mono', 9, 'bold'))
        modo = painel_atual.get('modo')
        origem = 'SIMULAÇÃO' if modo == 'VIRTUAL' else ('MISTO' if modo == 'HYBRID' else ('FÍSICO' if modo == 'PHYSICAL' else 'NÃO IDENTIFICADO'))
        ligado = painel_atual.get('conexao', {}).get('conectado')
        texto_conexao = ('SIMULADA' if modo == 'VIRTUAL' and ligado else 'CONECTADA' if ligado else 'DESCONECTADA')
        canvas.create_text(largura-30, 30, anchor='e', text=f'{origem}  /  ESP32 {texto_conexao}', fill='#4ade80' if ligado else '#f59e0b', font=('DejaVu Sans Mono', 9, 'bold'))
        canvas.create_text(largura-30, 51, anchor='e', text=time.strftime('%d %b %Y  •  %H:%M:%S').upper(), fill=muted, font=('DejaVu Sans Mono', 9))
        if not tela_cheia and largura > 1000:
            canvas.create_text(largura*.5, 54, text='F2 CONTROLES    ·    F11 TELA CHEIA', fill=muted, font=('DejaVu Sans Mono', 8), tags=('atalhos',))
        canvas.tag_bind('atalhos', '<Button-1>', alternar_paineis)
        cx, cy = largura*.5, altura*.41
        if vista.get() != 'JARVIS':
            canvas.create_text(cx, 94, text='J.A.R.V.I.S.  /  '+vista.get(), fill='#8fc3d0', font=('DejaVu Sans Mono', 9, 'bold'))
        if not tela_cheia and vista.get() != 'JARVIS':
            canvas.create_text(cx, 111, text='F3 CONVERSA  ·  F4 MONITOR  ·  F5 ENGENHARIA  ·  F6 DIAGNÓSTICO', fill=muted, font=('DejaVu Sans Mono', 7))
        raio = max(70, min(largura*.18, altura*.23, 190))
        if vista.get() == 'MONITORAMENTO':
            raio *= .82
        t = time.monotonic()
        animacao = 0 if baixo_desempenho.get() else t - iniciou_janela
        estado = ultimo.get('estado', 'BOOTING')
        cor_estado = '#ef4444' if estado == 'ERROR' else cyan
        rms = max(0, min(1, float(ultimo.get('rms',0)))) if estado in ('SPEAKING','LISTENING') else 0
        delta = min(.2, max(0., t - ultimo_quadro))
        ultimo_quadro = t
        rms_suave += (rms - rms_suave) * (1 - math.exp(-delta * 8))
        # Três contornos leves e orgânicos, em vez de ponteiros que giram aos saltos.
        for fator, cor, velocidade, fase in ((.89, '#123b4a', .42, 0),
                                             (.75, '#1b6678', -.56, 1.8),
                                             (.61, '#288a9b', .68, 3.1)):
            pontos = []
            for i in range(72):
                angulo = 2 * math.pi * i / 72
                ondulacao = .018 * math.sin(angulo*3 + animacao*velocidade + fase)
                ondulacao += (.012 + min(.035, rms_suave*.13)) * math.sin(angulo*5 - animacao*.8 + fase)
                r = raio * (fator + ondulacao)
                pontos.extend((cx + math.cos(angulo)*r, cy + math.sin(angulo)*r))
            canvas.create_polygon(*pontos, fill='', outline=cor_estado if estado == 'ERROR' else cor, width=1, smooth=True)
        nucleo = raio*(.25 + min(.035,rms_suave*.18))
        for tamanho, preenchimento in ((1.42,'#09212c'), (1.20,'#0b2c39'), (1.0,'#103b49')):
            r = nucleo*tamanho
            canvas.create_oval(cx-r,cy-r,cx+r,cy+r,fill=preenchimento,outline='')
        canvas.create_text(cx,cy-5,text='J.A.R.V.I.S.',fill=white,font=('DejaVu Sans',13,'bold'))
        estado_texto = ('PREPARANDO VOZ' if ultimo.get('preparando_voz') and estado == 'PROCESSING' else {'IDLE':'AGUARDANDO','LISTENING':'OUVINDO','PROCESSING':'PROCESSANDO','SPEAKING':'FALANDO','EXECUTING':'EXECUTANDO','ERROR':'ALERTA','BOOTING':'INICIANDO','SHUTDOWN':'ENCERRANDO'}.get(estado,estado))
        canvas.create_text(cx,cy+17,text=estado_texto,fill=cyan,font=('DejaVu Sans Mono',8,'bold'))
        largura_onda = min(raio*2.0, largura*.28)
        base_onda = cy + raio*1.31
        coords = []
        for i, valor in enumerate(forma):
            coords.extend((cx-largura_onda/2+i*largura_onda/191,
                           base_onda-max(-1.,min(1.,valor))*15))
        canvas.create_line(*coords,fill='#258da0',width=1)
        if largura > 700 and not tela_cheia and vista.get() != 'JARVIS':
            painel = painel_atual.get('dispositivos', {})
            lx, rx, y = 32, largura*.77, 118
            canvas.create_text(lx,y,anchor='w',text='01  /  TELEMETRIA',fill=cyan,font=('DejaVu Sans Mono',10,'bold'))
            canvas.create_text(rx,y,anchor='w',text='02  /  SISTEMAS',fill=cyan,font=('DejaVu Sans Mono',10,'bold'))
            for i, (nome, dispositivo, campos) in enumerate(x for x in [('TEMPERATURA','dht22',('temperatura',)),('UMIDADE','dht22',('umidade',)),('DISTÂNCIA','hc_sr04',('distancia',)),('LUMINOSIDADE','ldr',('luminosidade','valor'))] if x[1] in painel):
                dev = painel.get(dispositivo,{})
                leituras = dev.get('leituras',{})
                leitura = next((leituras[k] for k in campos if k in leituras), {})
                valor = str(leitura.get('valor')) + ' ' + str(leitura.get('unidade') or '') if leitura.get('valido') else 'INDISPONÍVEL'
                fonte = str(leitura.get('origem') or dev.get('origem') or '')
                yy = y+42+i*62
                canvas.create_text(lx,yy,anchor='w',text=nome,fill=muted,font=('DejaVu Sans Mono',8))
                canvas.create_text(lx,yy+22,anchor='w',text=valor[:22],fill=white,font=('DejaVu Sans',14,'bold'))
                canvas.create_text(lx,yy+39,anchor='w',text=fonte.upper()[:22],fill='#4c8895',font=('DejaVu Sans Mono',7))
            for i,(nome,ident) in enumerate(x for x in [('ILUMINAÇÃO VERMELHA','helmet_eyes'),('REATOR ARC','arc'),('INDICADORES BRANCOS','lab_lights')] if x[1] in painel):
                dev = painel.get(ident,{})
                leitura = dev.get('leituras',{}).get('brightness',{})
                disponivel = dev.get('disponivel')
                valor = leitura.get('valor')
                estado_dev = ('INDISPONÍVEL' if not disponivel else ('LIGADO' if valor else 'DESLIGADO') if leitura.get('valido') and valor is not None else 'DISPONÍVEL · ESTADO NÃO CONFIRMADO')
                yy=y+42+i*49
                origem_dev = str(dev.get('origem') or 'não identificada').upper()
                canvas.create_text(rx,yy,anchor='w',text=nome+'  ·  '+origem_dev,fill=muted,font=('DejaVu Sans Mono',8))
                canvas.create_text(rx,yy+18,anchor='w',text=estado_dev,fill='#4ade80' if disponivel and leitura.get('valido') else '#f59e0b',font=('DejaVu Sans Mono',8,'bold'))
            if vista.get() == 'DIAGNÓSTICO':
                canvas.create_text(lx, y+330, anchor='w', text='EVENTOS RECENTES', fill=cyan, font=('DejaVu Sans Mono', 9, 'bold'))
                for i, evento in enumerate(list(historico)[-4:]):
                    canvas.create_text(lx, y+350+i*18, anchor='w', text=str(evento)[:30], fill=white, font=('DejaVu Sans Mono', 8))
        legenda = ultimo.get('legenda')
        origem_legenda = 'VOCÊ'
        texto = ultimo.get('aviso_painel') or ultimo.get('transcricao') or 'Aguardando interação.'
        if ultimo.get('aviso_painel'):
            origem_legenda = 'SISTEMA'
        if estado == 'SPEAKING' and not legenda:
            origem_legenda = 'J.A.R.V.I.S.'
            texto = 'Áudio em reprodução; legenda indisponível neste modo.'
        if legenda:
            texto = legenda.get('texto','')
            origem_legenda = 'J.A.R.V.I.S.'
            colunas = max(25, int((largura*.8)/(22 if tela_cheia or legenda_grande.get() else 17)))
            duracao = max(.1, float(legenda.get('duracao') or .1))
            progresso = max(0,min(.999,(time.monotonic()-float(legenda.get('inicio') or t))/duracao))
            texto = pagina_legenda(texto, colunas, progresso)
        else:
            colunas = max(25, int((largura*.8)/(22 if tela_cheia or legenda_grande.get() else 17)))
            texto = pagina_legenda(texto, colunas)
        x1,x2 = largura*.075, largura*.925
        y1,y2 = altura-148, altura-26
        canvas.create_rectangle(x1,y1,x2,y2,fill='#06131c',outline='#143340',width=1)
        canvas.create_text(x1+18,y1+19,anchor='w',text=origem_legenda,fill=cyan,font=('DejaVu Sans Mono',9,'bold'))
        canvas.create_text((x1+x2)/2,y1+67,text=texto,fill=white,font=('DejaVu Sans', 30 if tela_cheia or legenda_grande.get() else 24, 'bold'),justify='center',width=x2-x1-32)
        canvas.finalizar()
        intervalo = 200 if baixo_desempenho.get() else 33
        janela.after(intervalo, desenhar)

    def fechar():
        nonlocal aberto
        aberto = False
        janela.destroy()

    janela.protocol("WM_DELETE_WINDOW", fechar)
    desenhar()
    janela.mainloop()


if __name__ == "__main__":
    main()
