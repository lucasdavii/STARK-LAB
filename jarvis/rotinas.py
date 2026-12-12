"""Rotinas locais validadas; execução sequencial em uma única thread interrompível."""
from collections import deque
from copy import deepcopy
import json
import os
from pathlib import Path
import re
from threading import Event, RLock, Thread
import time

try:
    from .componentes import ativo as componente_ativo
    from .memoria import normalizar
    from .comandos_locais import interpretar
    from .ferramentas import argumentos_validos, executar_ferramenta
except ImportError:
    from componentes import ativo as componente_ativo
    from memoria import normalizar
    from comandos_locais import interpretar
    from ferramentas import argumentos_validos, executar_ferramenta


def passo(funcao, argumentos=None, *, espera=0, condicao=None):
    return dict(funcao=funcao, argumentos=argumentos or {}, espera_s=espera, condicao=condicao)


PREDEFINIDAS = {
    'inicializacao': dict(nome='inicialização do laboratório', descricao='Liga reator e iluminação e consulta sensores.',
        frases=['prepare o laboratorio','inicie o laboratorio','inicialize o laboratorio'], prioridade=60,
        acoes=[passo('ajustar_brilho',{'dispositivo':'arc','brightness':80}),
               passo('ajustar_brilho',{'dispositivo':'arc','brightness':160},espera=.25),
               passo('ajustar_brilho',{'dispositivo':'arc','brightness':255},espera=.25),
               passo('ligar_luzes'),passo('consultar_telemetria')]),
    'noturno': dict(nome='modo noturno', descricao='Reduz luz e silencia avisos sonoros automáticos.',
        frases=['modo noturno','coloque o laboratorio em modo noturno','esta muito escuro aqui'], prioridade=55,
        acoes=[passo('ajustar_brilho',{'dispositivo':'helmet_eyes','brightness':45}),
               passo('configurar_automacao',{'regra':'som','habilitada':False})]),
    'recepcao': dict(nome='modo recepção', descricao='Ativa presença e mostra boas-vindas sem repetir o cumprimento.',
        frases=['modo recepcao','ative a recepcao','receba os visitantes'], prioridade=45,
        acoes=[passo('configurar_automacao',{'regra':'presenca','habilitada':True}),
               passo('escrever_lcd',{'texto':'Bem-vindo!'}),
               passo('ajustar_brilho',{'dispositivo':'arc','brightness':160})]),
    'diagnostico': dict(nome='modo diagnóstico', descricao='Consulta disponibilidade e estado atual.',
        frases=['modo diagnostico','verifique o laboratorio','diagnostique o laboratorio'], prioridade=70,
        acoes=[passo('consultar_telemetria'),passo('consultar_automacoes')]),
    'automatico': dict(nome='modo automático', descricao='Ativa automações ambientais existentes.',
        frases=['modo automatico','volte ao funcionamento normal','ative as automacoes'], prioridade=50,
        acoes=[passo('configurar_automacao',{'regra':regra,'habilitada':True})
               for regra in ('iluminacao','temperatura','presenca','som','diagnostico')]),
    'encerramento': dict(nome='encerramento do laboratório', descricao='Apaga iluminação e reator; JARVIS continua disponível.',
        frases=['encerre o laboratorio','desative o laboratorio','feche o laboratorio'], prioridade=90,
        acoes=[passo('configurar_automacao',{'regra':'iluminacao','habilitada':False}),
               *[passo('ajustar_brilho',{'dispositivo':d,'brightness':b},espera=.25)
                 for b in (160,80,0) for d in ('lab_lights','arc')]]),
    'apresentacao_luzes': dict(nome='efeitos de iluminação',descricao='Demonstra canais luminosos.',
        frases=['demonstre a iluminacao'],prioridade=65,acoes=[
            passo('ajustar_brilho',{'dispositivo':'helmet_eyes','brightness':90}),
            passo('ajustar_brilho',{'dispositivo':'arc','brightness':180}),
            passo('ajustar_brilho',{'dispositivo':'lab_lights','brightness':120}),
            passo('ajustar_brilho',{'dispositivo':'helmet_eyes','brightness':220})]),
    'apresentacao_boas_vindas': dict(nome='boas-vindas visuais',descricao='Exibe saudação curta.',
        frases=['demonstre as boas vindas'],prioridade=65,acoes=[
            passo('escrever_lcd',{'texto':'STARK LAB'}),
            passo('alerta_sonoro',{'alerta_ms':100})]),
    'apresentacao_fim': dict(nome='encerramento visual',descricao='Conclui a demonstração.',
        frases=['conclua a demonstracao visual'],prioridade=95,acoes=[
            passo('alerta_sonoro',{'alerta_ms':100}),
            passo('ajustar_brilho',{'dispositivo':'lab_lights','brightness':60}),
            passo('ajustar_brilho',{'dispositivo':'arc','brightness':70},espera=.2),
            passo('ajustar_brilho',{'dispositivo':'lab_lights','brightness':0},espera=.2),
            passo('ajustar_brilho',{'dispositivo':'arc','brightness':0})]),
}

if not componente_ativo('lcd'):
    for _rotina in PREDEFINIDAS.values():
        _rotina['acoes'] = [a for a in _rotina['acoes'] if a['funcao'] != 'escrever_lcd']
if not componente_ativo('dht22'):
    PREDEFINIDAS['automatico']['acoes'] = [a for a in PREDEFINIDAS['automatico']['acoes']
        if a.get('argumentos', {}).get('regra') != 'temperatura']


class GerenciadorRotinas:
    def __init__(self, bus, laboratorio, caminho=None, *, resposta=None):
        self.bus, self.lab = bus, laboratorio
        self.caminho = Path(caminho) if caminho else None
        self.resposta = resposta
        self.lock = RLock()
        self._cancelar = Event()
        self._thread = None
        self.ativa = None
        self._pendente = None
        self.indice = 0
        self.acao_atual = None
        self.historico = deque(maxlen=30)
        self.personalizadas = {}
        self._rotinas_inativas = {}
        self._recepcao_ultimo = 0.
        self.recepcao_habilitada = False
        self._eventos = bus.assinar(capacidade=32, tipos={'presenca'})
        if self.caminho and self.caminho.exists():
            dados = json.loads(self.caminho.read_text(encoding='utf-8'))
            if not isinstance(dados, dict) or len(dados)>50:
                raise ValueError('Arquivo de rotinas inválido')
            # Rotinas antigas que dependem dos componentes ficam preservadas,
            # mas indisponíveis até sua reintegração.
            for chave, rotina in list(dados.items()):
                if not isinstance(rotina, dict) or not isinstance(rotina.get('acoes'), list):
                    continue
                def retirada(a):
                    if not isinstance(a, dict): return False
                    cond = a.get('condicao') if isinstance(a.get('condicao'), dict) else {}
                    args = a.get('argumentos') if isinstance(a.get('argumentos'), dict) else {}
                    return (not componente_ativo('lcd') and a.get('funcao') == 'escrever_lcd') or (
                        not componente_ativo('dht22') and (a.get('funcao') in ('consultar_temperatura','consultar_umidade')
                            or cond.get('dispositivo') == 'dht22' or args.get('regra') == 'temperatura'))
                if any(retirada(a) for a in rotina['acoes']):
                    self._rotinas_inativas[chave] = dados.pop(chave)
            for chave, rotina in dados.items():
                self._validar(rotina)
                if chave != normalizar(rotina['nome']) or chave in PREDEFINIDAS:
                    raise ValueError('Rotina persistida inválida')
            self.personalizadas = dados

    def _validar(self, rotina):
        if not isinstance(rotina,dict) or set(rotina) != {'nome','descricao','frases','prioridade','acoes'}:
            raise ValueError('Estrutura da rotina inválida')
        if not isinstance(rotina['nome'],str) or not 2<=len(rotina['nome'])<=50 or not isinstance(rotina['descricao'],str) or len(rotina['descricao'])>200:
            raise ValueError('Nome ou descrição inválida')
        if type(rotina['prioridade']) is not int or not 1<=rotina['prioridade']<=80:
            raise ValueError('Prioridade inválida')
        if not isinstance(rotina['frases'],list) or not 1<=len(rotina['frases'])<=8 or any(not isinstance(f,str) or not 3<=len(f)<=100 for f in rotina['frases']):
            raise ValueError('Frases inválidas')
        if not isinstance(rotina['acoes'],list) or not 1<=len(rotina['acoes'])<=12:
            raise ValueError('Ações inválidas')
        for acao in rotina['acoes']:
            if not isinstance(acao,dict) or set(acao)!={'funcao','argumentos','espera_s','condicao'}:
                raise ValueError('Ação inválida')
            if not argumentos_validos(acao['funcao'],acao['argumentos']):
                raise ValueError('Função ou argumentos não permitidos')
            if type(acao['espera_s']) not in (int,float) or not 0<=acao['espera_s']<=30:
                raise ValueError('Intervalo inválido')
            cond = acao['condicao']
            if cond is not None and (not isinstance(cond,dict) or set(cond)!={'dispositivo','campo','operador','valor'} or
                cond['dispositivo'] not in ('dht22','hc_sr04','ldr','ky') or
                cond['campo'] not in ('temperatura','umidade','distancia','luminosidade','som') or
                cond['operador'] not in ('<','>','<=','>=') or type(cond['valor']) not in (int,float)):
                raise ValueError('Condição inválida')

    def _salvar(self):
        if not self.caminho:
            return
        self.caminho.parent.mkdir(parents=True,exist_ok=True)
        temporario = self.caminho.with_suffix('.tmp')
        with open(temporario,'w',encoding='utf-8') as arquivo:
            json.dump(self._rotinas_inativas | self.personalizadas,arquivo,ensure_ascii=False,indent=2)
            arquivo.flush(); os.fsync(arquivo.fileno())
        os.chmod(temporario,0o600)
        os.replace(temporario,self.caminho)

    def adicionar_frase(self,chave,frase):
        with self.lock:
            rotina=self.personalizadas.get(chave)
            if not rotina:return 'Rotina personalizada não encontrada.'
            frase=frase.strip()
            if len(rotina['frases'])>=8 or not 3<=len(frase)<=100:
                return 'Limite ou frase inválida.'
            for outra in (PREDEFINIDAS | self.personalizadas).values():
                if normalizar(frase) in set(map(normalizar,outra['frases'])):
                    return 'Frase já utilizada.'
            rotina['frases'].append(frase)
            self._salvar()
        return 'Frase alternativa salva.'

    def criar(self, nome, descricao, frases, acoes, prioridade=40):
        chave=normalizar(nome)
        with self.lock:
            if chave in PREDEFINIDAS or chave in self._rotinas_inativas or len(self.personalizadas)>=50 and chave not in self.personalizadas:
                raise ValueError('Nome reservado ou limite de rotinas')
            rotina=dict(nome=nome,descricao=descricao,frases=frases,acoes=acoes,prioridade=prioridade)
            self._validar(rotina)
            for outra in list(PREDEFINIDAS.values())+list(self.personalizadas.values()):
                if outra is not self.personalizadas.get(chave) and set(map(normalizar,frases)) & set(map(normalizar,outra['frases'])):
                    raise ValueError('Frase de ativação já utilizada')
            self.personalizadas[chave]=rotina
            self._salvar()
        self.bus.emitir('rotina_salva',nome=nome)
        return 'Rotina '+nome+' salva com '+str(len(acoes))+' ações. Não a executei.'

    def excluir(self, chave):
        with self.lock:
            if chave not in self.personalizadas:
                return 'Rotina personalizada não encontrada.'
            if self.ativa == chave:
                return 'Cancele a rotina antes de excluí-la.'
            del self.personalizadas[chave]
            self._salvar()
        return 'Rotina excluída.'

    def _condicao(self, cond):
        if cond is None:
            return True
        leitura=self.lab.hardware.operar(cond['dispositivo'],'read',{}).get('leituras',{}).get(cond['campo'],{})
        if not leitura.get('valido'):
            return None
        valor=leitura['valor']; alvo=cond['valor']
        return {'<':lambda:valor<alvo,'>':lambda:valor>alvo,'<=':lambda:valor<=alvo,'>=':lambda:valor>=alvo}[cond['operador']]()

    def iniciar(self, chave, *, intensidade=1.0, efeito_sonoro=True, silenciosa=False):
        with self.lock:
            rotina=(PREDEFINIDAS | self.personalizadas).get(chave)
            if not rotina:
                return 'Rotina não encontrada.'
            if self.ativa:
                if rotina['prioridade']<= (PREDEFINIDAS | self.personalizadas)[self.ativa]['prioridade']:
                    return 'Já existe uma rotina de prioridade igual ou maior. Cancele-a primeiro.'
                self._cancelar.set()
                self._pendente = (chave, dict(intensidade=intensidade,
                    efeito_sonoro=efeito_sonoro,silenciosa=silenciosa))
                return 'Rotina anterior em cancelamento. A rotina de maior prioridade começará em seguida.'
            self._cancelar=Event()
            if chave == 'recepcao':
                self.recepcao_habilitada = True
            elif chave in ('noturno','automatico','encerramento'):
                self.recepcao_habilitada = False
            self.ativa,self.indice,self.acao_atual=chave,0,None
            copia=deepcopy(rotina)
            if chave.startswith('apresentacao_') or chave=='inicializacao':
                for acao in copia['acoes']:
                    if acao['funcao']=='ajustar_brilho':
                        acao['argumentos']['brightness']=round(acao['argumentos']['brightness']*intensidade)
                if not efeito_sonoro:
                    copia['acoes']=[a for a in copia['acoes'] if a['funcao']!='alerta_sonoro']
            self._thread=Thread(target=self._executar,args=(chave,copia,self._cancelar,silenciosa),daemon=True,name='stark-rotina')
            self._thread.start()
        return 'Rotina '+rotina['nome']+' iniciada.'

    def _executar(self,chave,rotina,cancelar,silenciosa=False):
        resultados=[]
        estado='concluida'
        for indice,acao in enumerate(rotina['acoes']):
            if cancelar.wait(acao['espera_s']):
                estado='cancelada'; break
            with self.lock:
                self.indice=indice
                self.acao_atual=acao['funcao']
            try:
                cond=self._condicao(acao['condicao'])
                if cond is not True:
                    resultado={'sucesso':False if cond is None else True,'ignorada':cond is False,
                               'erro':'Sensor indisponível' if cond is None else 'Condição não atendida'}
                else:
                    resultado=executar_ferramenta(acao['funcao'],json.dumps(acao['argumentos'],ensure_ascii=False),origem='rotina')
            except (OSError,ValueError,TypeError) as erro:
                resultado={'sucesso':False,'erro':type(erro).__name__}
            resultados.append(dict(funcao=acao['funcao'],resultado=resultado))
            self.bus.emitir('rotina_passo',nome=chave,indice=indice+1,total=len(rotina['acoes']),
                            sucesso=resultado.get('sucesso',False),simulado=resultado.get('simulado',False))
            if not resultado.get('sucesso') or resultado.get('pendente'):
                estado='falha' if not resultado.get('pendente') else 'aguardando_confirmacao'
                break
        with self.lock:
            if cancelar.is_set(): estado='cancelada'
            registro=dict(nome=rotina['nome'],estado=estado,acoes=resultados,horario=time.time())
            self.historico.appendleft(registro)
            self.ativa,self.acao_atual=None,None
            pendente=self._pendente
            self._pendente=None
        self.bus.emitir('rotina_fim',nome=chave,estado=estado,executadas=len(resultados))
        if pendente:
            self.iniciar(pendente[0],**pendente[1])
        if self.resposta and not silenciosa:
            if chave=='diagnostico':
                diag=self.lab.hardware.diagnostico()
                faltam=[d['nome'] for d in diag['dispositivos'].values() if not d['disponivel']]
                saude=self.lab.sessao_offline.painel() if self.lab.sessao_offline else {}
                memoria='ativa' if self.lab.contexto and self.lab.contexto.banco.habilitada else 'não verificada'
                ia=saude.get('modalidade','não verificada')
                mensagem=('Diagnóstico: '+('dispositivos indisponíveis: '+', '.join(faltam) if faltam else 'dispositivos registrados disponíveis')+
                    '. Internet: '+str(saude.get('servicos',{}).get('internet',{}).get('disponivel','não verificada'))+
                    '. STT: '+str(saude.get('reconhecimento',{}).get('ativo','não verificado'))+
                    '. IA: '+str(ia)+'. Memória: '+memoria+'. Áudio: não testado nesta rotina.')
            else:
                mensagem='Rotina '+rotina['nome']+' '+estado.replace('_',' ')+'. '
            self.resposta(mensagem)

    def cancelar(self):
        with self.lock:
            if not self.ativa: return 'Nenhuma rotina em execução.'
            self._cancelar.set()
            self._pendente=None
            return 'Cancelamento solicitado. A ação atual pode terminar antes de parar.'

    def painel(self):
        with self.lock:
            rot=(PREDEFINIDAS | self.personalizadas).get(self.ativa)
            return dict(ativa=rot['nome'] if rot else None,acao=self.acao_atual,
                        progresso=self.indice+1 if rot and self.acao_atual else 0,
                        total=len(rot['acoes']) if rot else 0,
                        proxima=rot['acoes'][self.indice+1]['funcao'] if rot and self.indice+1<len(rot['acoes']) else None,
                        historico=[{'nome':h['nome'],'estado':h['estado'],'horario':h['horario'],
                                   'executadas':len(h['acoes'])} for h in list(self.historico)[:8]],
                        disponiveis=[r['nome'] for k,r in (PREDEFINIDAS | self.personalizadas).items()
                                      if not k.startswith('apresentacao_')])

    def eventos_presenca(self):
        from queue import Empty
        while True:
            try: evento=self._eventos.get_nowait()
            except Empty: break
            if self.recepcao_habilitada and evento.como_dict()['dados'].get('detectada') and time.monotonic()-self._recepcao_ultimo>45:
                self._recepcao_ultimo=time.monotonic()
                self.iniciar('recepcao')

    def comando(self,texto):
        t=normalizar(texto).removeprefix('jarvis ')
        if re.search(r'\b(se|caso|imagine|suponha|nao|nunca|hipoteticamente)\b',t): return None
        if t in ('cancele essa rotina','cancele a rotina','pare a rotina','interrompa a rotina'):
            return self.cancelar()
        if t in ('quais rotinas estao disponiveis','liste as rotinas','quais sao as rotinas'):
            return 'Rotinas: '+', '.join(self.painel()['disponiveis'])+'.'
        if t in ('qual rotina esta ativa','como esta a rotina'):
            p=self.painel();return 'Rotina ativa: '+(p['ativa'] or 'nenhuma')+'.'
        m=re.fullmatch(r'(?:crie|criar|atualize|edite|editar) (?:uma |a )?rotina chamada ([\w ]{2,50}),? (?:que |para )(.+)',t)
        if m:
            nome=m[1].strip(); descricao=m[2]
            descricao=re.sub(r'\b(informe|me diga) a temperatura\b','consulte a temperatura',descricao)
            operacoes=interpretar(descricao)
            if not operacoes: return 'Não salvei: alguma ação não foi compreendida ou não é permitida.'
            acoes=[passo(funcao,args) for funcao,args in operacoes]
            try: return self.criar(nome,descricao,['execute a rotina '+nome,'ative '+nome],acoes)
            except ValueError as erro:return 'Não salvei: '+str(erro)+'.'
        m=re.fullmatch(r'(?:consulte|mostre|descreva) (?:a )?rotina (.+)',t)
        if m:
            rot=(PREDEFINIDAS | self.personalizadas).get(normalizar(m[1]))
            return (rot['nome']+': '+rot['descricao']+' '+str(len(rot['acoes']))+' ações.') if rot else 'Rotina não encontrada.'
        m=re.fullmatch(r'(?:exclua|apague|remova) (?:a )?rotina (.+)',t)
        if m:return self.excluir(normalizar(m[1]))
        m=re.fullmatch(r'adicione (?:a )?frase (.+) (?:para|a) (?:a )?rotina (.+)',t)
        if m:return self.adicionar_frase(normalizar(m[2]),m[1])
        for chave,rot in (PREDEFINIDAS | self.personalizadas).items():
            if t in map(normalizar,rot['frases']) or t in ('execute a rotina '+normalizar(rot['nome']),'ative '+normalizar(rot['nome'])):
                return self.iniciar(chave)
        return None

    def fechar(self):
        with self.lock:
            self._pendente=None
            self._cancelar.set()
            thread=self._thread
        if thread:thread.join(2)
        self.bus.desassinar(self._eventos)
