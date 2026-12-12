"""Apresentação curta, interrompível, sobre o motor de rotinas e a telemetria existente."""
from datetime import datetime
from threading import Condition, Event, RLock, Thread
import time

try:
    from .memoria import normalizar
    from .confirmacao_fisica import executar_confirmado
    from .ferramentas import executar_ferramenta
except ImportError:
    from memoria import normalizar
    from confirmacao_fisica import executar_confirmado
    from ferramentas import executar_ferramenta


PADRAO = ('abertura','iluminacao','ambiente','presenca','som','diagnostico','interacao')
FALAS = {
    'abertura': 'Bem-vindos ao STARK LAB. Sou JARVIS. Os alunos apresentam o projeto; eu demonstro voz, sensores e automação.',
    'iluminacao': 'A iluminação vermelha, o reator azul e os indicadores brancos do pedestal têm controle independente.',
    'ambiente': 'Agora, as condições do ambiente. Consultei as leituras disponíveis neste instante. ',
    'presenca': 'O sensor de distância percebe uma aproximação sem identificar a pessoa. Alguém gostaria de chegar perto do laboratório para testar?',
    'som': 'Minha escuta usa o microfone do notebook e a transcrição.',
    'diagnostico': 'Verificação final. ',
    'interacao': 'Os sistemas estão disponíveis para interação. Podem pedir outra demonstração ou fazer perguntas.',
    'encerramento': 'Concluímos a demonstração do STARK LAB. Obrigado pela atenção. Continuarei disponível.',
}
DETALHES = {
    'iluminacao': 'A luz do ambiente e os sinais visuais podem ser ajustados sem mudar os outros componentes. Isso ajuda a observar, com clareza, qual saída recebeu a ordem.',
    'ambiente': 'As medidas são consultadas no momento da demonstração. Quando um sensor não responde, a leitura aparece como indisponível em vez de receber um valor inventado.',
    'presenca': 'A distância é uma medida aproximada. O sistema usa confirmações consecutivas e um intervalo entre cumprimentos para não repetir a saudação a cada leitura.',
    'som': 'O microfone do notebook capta a fala; a transcrição interpreta as palavras.',
    'diagnostico': 'A interface mostra a origem de cada leitura e o estado da comunicação. Assim, fica visível quando o laboratório está em simulação ou quando um componente físico não confirmou uma ação.',
}
DETALHES_COMPLETOS = {
    'abertura': 'A demonstração reúne programas em Python, um gêmeo digital e um protocolo serial para o microcontrolador. O objetivo é deixar decisões e resultados observáveis, inclusive quando a rede não estiver disponível.',
    'iluminacao': 'As luzes vermelhas, o reator e os indicadores brancos são canais independentes. Um comando manual recente tem prioridade sobre a automação.',
    'ambiente': 'A interface mostra a luminosidade quando houver uma leitura válida e identifica sua origem.',
    'presenca': 'O sensor ultrassônico estima distância medindo o tempo entre emitir um pulso e receber seu retorno. Aproximação não é identidade: o sistema não sabe quem chegou. Duas leituras ajudam a evitar avisos causados por uma oscilação isolada.',
    'som': 'O reconhecimento de voz usa microfone, redução de ruído, detecção de fala e transcrição. Em ambiente ruidoso, o terminal continua disponível como alternativa.',
    'diagnostico': 'O controlador acompanha os serviços de internet, transcrição e inteligência separadamente. A perda de um serviço não transforma os demais automaticamente em falha. O modo offline mantém ferramentas locais, memória e respostas baseadas no conhecimento presente no computador.',
}
FORMATOS = {
    'padrao':dict(ordem=PADRAO,presenca_s=6),
    'rapida':dict(ordem=PADRAO,presenca_s=4),
    'completa':dict(ordem=PADRAO,presenca_s=12),
    'livre':dict(ordem=PADRAO,presenca_s=0),
    'vitrine':dict(ordem=('abertura','iluminacao'),presenca_s=0),
}


class ControladorApresentacao:
    def __init__(self, bus, lab, rotinas, *, falar, configuracao=None, relogio=time.monotonic,
                 voz_ativada=False):
        self.bus,self.lab,self.rotinas,self.falar,self.relogio=bus,lab,rotinas,falar,relogio
        self.voz_ativada=voz_ativada
        self.configuracao=configuracao or {}
        self._validar_config()
        self.lock=RLock()
        self.cond=Condition(self.lock)
        self.parar=Event()
        self.thread=None
        self.estado='INATIVO'
        self.formato='padrao'
        self.ordem=[]
        self.indice=0
        self.etapa=None
        self.relatorio=[]
        self.inicio=None
        self.fim_demo=None
        self._salto=None
        self._sair_interacao=False
        self.cancelamento_audio=Event()
        self._etapa_ativa=False

    def _validar_config(self):
        c=self.configuracao
        if set(c)-{'falas','ordem','duracoes','intensidade','volume_efeitos','habilitadas','automatico'}:
            raise ValueError('Configuração de apresentação desconhecida')
        if any(k not in FALAS or not isinstance(v,str) or len(v)>450 for k,v in c.get('falas',{}).items()):
            raise ValueError('Fala inválida')
        if any(k not in PADRAO or type(v) not in (int,float) or not 0<=v<=30 for k,v in c.get('duracoes',{}).items()):
            raise ValueError('Duração inválida')
        if 'ordem' in c and (set(c['ordem'])!=set(PADRAO) or len(c['ordem'])!=len(PADRAO)):
            raise ValueError('Ordem inválida')
        if any(k not in PADRAO or type(v) is not bool for k,v in c.get('habilitadas',{}).items()):
            raise ValueError('Etapa inválida')
        for campo in ('intensidade','volume_efeitos'):
            if campo in c and (type(c[campo]) not in (int,float) or not 0<=c[campo]<=1):
                raise ValueError('Intensidade inválida')
        if 'automatico' in c and type(c['automatico']) is not bool:
            raise ValueError('Modo automático inválido')

    def iniciar(self,formato='padrao'):
        if formato not in FORMATOS: return 'Formato desconhecido.'
        with self.cond:
            if self.estado not in ('INATIVO','ENCERRADO','CANCELADO'):
                return 'Apresentação já está em andamento.'
            if self.thread is not None and self.thread.is_alive():
                return 'A apresentação anterior ainda está terminando.'
            if formato == 'vitrine' and self.rotinas.painel().get('ativa'):
                return 'Aguarde a rotina atual terminar antes de iniciar a apresentação.'
            self.formato=formato
            ordem = FORMATOS[formato]['ordem'] if formato == 'vitrine' else self.configuracao.get('ordem', FORMATOS[formato]['ordem'])
            self.ordem=[e for e in ordem
                        if self.configuracao.get('habilitadas',{}).get(e,True)]
            self.indice=0;self.relatorio=[];self.inicio=self.relogio();self.fim_demo=None
            self._salto=None;self._sair_interacao=False;self.parar=Event()
            self.cancelamento_audio=Event();self._etapa_ativa=False
            self.estado='EXECUTANDO'
            self.thread=Thread(target=self._ciclo_vitrine if formato == 'vitrine' else self._ciclo,
                               daemon=True,name='stark-apresentacao')
            self.thread.start()
        self.bus.emitir('apresentacao_inicio',formato=formato)
        return 'Apresentação iniciada.'

    def _ciclo_vitrine(self):
        """Abertura curta e uma única transição lenta dos LEDs vermelhos."""
        def falar_com_seguranca(texto):
            try:
                self._falar(texto)
            except Exception as erro:
                print('[Apresentação] Voz indisponível; texto mantido no terminal.', flush=True)
                self.bus.emitir('apresentacao_falha', componente='voz', classe=type(erro).__name__)

        def vermelho(valor):
            args = {'dispositivo': 'helmet_eyes', 'brightness': valor}
            resultado = executar_confirmado(executar_ferramenta, 'ajustar_brilho', args, self.bus)
            confirmado = (resultado.get('sucesso') is True and
                          (resultado.get('simulado') is True or resultado.get('confirmado_fisico') is True))
            return confirmado

        try:
            self.etapa = 'abertura'
            hora = datetime.now().hour
            saudacao = 'Bom dia' if 5 <= hora < 12 else 'Boa tarde' if 12 <= hora < 18 else 'Boa noite'
            apresentacao = f'{saudacao}, pessoal. Eu sou o JARVIS, assistente do STARK LAB. Posso controlar as luzes do laboratório. Vou demonstrar com os LEDs vermelhos.'
            if self.lab.hardware.modo.value == 'VIRTUAL':
                apresentacao += ' Esta demonstração está em simulação.'
            falar_com_seguranca(apresentacao)
            if self.parar.is_set(): return
            self.etapa = 'iluminacao'
            if not vermelho(0):
                falar_com_seguranca('Não consegui confirmar o comando das luzes. Vamos continuar sem a demonstração dos LEDs.')
                return
            if self.parar.wait(3): return
            if not vermelho(255):
                falar_com_seguranca('Não consegui confirmar que as luzes voltaram a acender.')
                return
            falar_com_seguranca('Demonstração concluída. Estou à disposição para perguntas.')
        except Exception as erro:
            self.bus.emitir('apresentacao_falha', componente='iluminacao', classe=type(erro).__name__)
            falar_com_seguranca('Não consegui concluir a demonstração das luzes.')
        finally:
            with self.cond:
                self.fim_demo = self.relogio()
                self.estado = 'CANCELADO' if self.parar.is_set() else 'ENCERRADO'
                self.etapa = None
                self.cond.notify_all()


    def _falar(self,texto):
        if self.parar.is_set():return
        try:
            self.falar(texto)
        except (OSError,RuntimeError,ValueError) as erro:
            self.bus.emitir('apresentacao_falha',componente='voz',classe=type(erro).__name__)

    def _rotina(self,chave, fala=None):
        if self.parar.is_set():return 'cancelada'
        inicio=self.relogio()
        aviso=self.rotinas.iniciar(chave,intensidade=self.configuracao.get('intensidade',1),
            efeito_sonoro=self.configuracao.get('volume_efeitos',1)>0,silenciosa=True)
        if 'iniciada' not in aviso:
            return aviso
        if fala:
            self._falar(fala)
        while not self.parar.wait(.05) and self.relogio()-inicio<10:
            with self.cond:
                if self._salto is not None:return 'interrompida'
                if not self.rotinas.painel()['ativa']:
                    historico=self.rotinas.painel()['historico']
                    return historico[0]['estado'] if historico else 'sem resultado'
        if self.parar.is_set():return 'cancelada'
        self.rotinas.cancelar()
        return 'cancelada ou excedeu tempo'

    def _sensores(self):
        d=self.lab.hardware.diagnostico()['dispositivos']
        def ler(dev,campo):
            v=d.get(dev,{}).get('leituras',{}).get(campo,{})
            if v.get('valido'):
                return f"{v['valor']} {v.get('unidade') or ''} ({v.get('origem','origem desconhecida')})"
            return 'indisponível'
        return d,ler

    def _etapa(self,nome):
        fala=self.configuracao.get('falas',{}).get(nome,FALAS[nome])
        if nome not in self.configuracao.get('falas',{}):
            if self.formato=='completa' or self.formato=='rapida' and nome in ('ambiente','presenca','diagnostico'):
                fala += ' '+DETALHES.get(nome,'')
            if self.formato=='completa':
                fala += ' '+DETALHES_COMPLETOS.get(nome,'')
        if nome=='abertura':
            hora=datetime.now().hour
            saudacao='Bom dia' if 5<=hora<12 else 'Boa tarde' if 12<=hora<18 else 'Boa noite'
            self.bus.emitir('apresentacao_transicao',etapa=nome)
            if self.lab.hardware.modo.value=='VIRTUAL':
                fala+=' O laboratório está em simulação.'
            efeito_inicial=self._rotina('inicializacao',saudacao+'. '+fala)
            if self.parar.is_set():return 'cancelada'
            efeito=self._rotina('apresentacao_boas_vindas')
            if efeito_inicial!='concluida':
                efeito=efeito_inicial
            return efeito
        if nome=='iluminacao':
            dispositivos=self.lab.hardware.diagnostico()['dispositivos']
            faltas=[dispositivos[d]['nome'] for d in ('helmet_eyes','arc','lab_lights') if not dispositivos[d]['disponivel']]
            if faltas:
                fala='Vou demonstrar os canais luminosos disponíveis. Ainda sem confirmação física de: '+', '.join(faltas)+'.'
            elif self.lab.hardware.modo.value=='VIRTUAL':
                fala='Na simulação, '+fala[0].lower()+fala[1:]
            efeito=self._rotina('apresentacao_luzes',fala)
            return efeito
        if nome=='ambiente':
            d,ler=self._sensores()
            leitura=ler('ldr','luminosidade')
            self.bus.emitir('apresentacao_painel', texto='Luminosidade: '+leitura)
            self._falar(fala+'Luminosidade: '+leitura+'.')
            return 'consultado'
        if nome=='presenca':
            d,_=self._sensores()
            sensor=d.get('hc_sr04',{})
            if not sensor.get('disponivel'):
                self._falar('O sensor de distância está indisponível. Seguimos para a próxima etapa.')
                return 'indisponível'
            if self.lab.hardware.modo.value=='VIRTUAL':
                virtual=('O sensor de distância está simulado; uma aproximação real exige o módulo físico. '
                    'O HUD mostra a origem e a validade da leitura. Quando conectado, posso convidar alguém '
                    'a se aproximar e mostrar a detecção em tempo real.')
                if nome not in self.configuracao.get('falas',{}):
                    if self.formato in ('rapida','completa'):virtual+=' '+DETALHES['presenca']
                    if self.formato=='completa':virtual+=' '+DETALHES_COMPLETOS['presenca']
                self._falar(self.configuracao.get('falas',{}).get(nome,virtual))
                return 'simulado'
            self._falar(fala)
            limite=self.configuracao.get('duracoes',{}).get(nome,FORMATOS[self.formato]['presenca_s'])
            inicio=self.relogio()
            confirmacoes=0
            while self.relogio()-inicio<limite:
                if self.parar.wait(.2):return 'cancelada'
                with self.cond:
                    if self._salto is not None:return 'pulada'
                d,ler=self._sensores()
                valor=d.get('hc_sr04',{}).get('leituras',{}).get('distancia',{})
                confirmacoes=confirmacoes+1 if valor.get('valido') and valor.get('valor',999)<=75 else 0
                if confirmacoes>=2:
                    self._falar('Presença detectada '+('na simulação' if valor.get('origem') in ('simulada','emulada') else 'pelo sensor')+'. Bem-vindo!')
                    return 'detectada'
            self._falar('Sem aproximação confirmada. Podemos seguir.')
            return 'sem detecção'
        if nome=='som':
            _,ler=self._sensores()
            self._falar(fala+' Leitura do sensor: '+ler('ky','som')+'.')
            return 'consultado'
        if nome=='diagnostico':
            efeito=self._rotina('diagnostico')
            d=self.lab.hardware.diagnostico()
            faltas=[v['nome'] for v in d['dispositivos'].values() if not v['disponivel']]
            servicos=self.lab.sessao_offline.painel() if self.lab.sessao_offline else {}
            modo=servicos.get('modalidade','não verificado')
            resumo=('Dispositivos indisponíveis: '+', '.join(faltas[:3]) if faltas else 'Dispositivos registrados disponíveis')
            audio='voz ativada, saída em teste' if self.voz_ativada else 'voz desativada'
            memoria='disponível' if self.lab.contexto is not None else 'não verificada'
            self._falar(fala+resumo+'. Serviços: '+modo+'. Memória: '+memoria+'. Áudio: '+audio+'.')
            return resumo+'; rotina '+efeito
        if nome=='interacao':
            with self.cond:
                self.fim_demo=self.relogio()
                self.estado='INTERATIVO'
            self._falar(fala)
            return 'interação livre'
        return 'pulada'

    def _ciclo(self):
        while not self.parar.is_set():
            with self.cond:
                while self.estado=='PAUSADO' and not self.parar.is_set():self.cond.wait(.2)
                if self.parar.is_set():break
                if self.indice>=len(self.ordem):
                    self.estado='INTERATIVO';self.fim_demo=self.relogio();break
                nome=self.ordem[self.indice]
                self.etapa=nome
                self._etapa_ativa=True
                self.cancelamento_audio=Event()
            self.bus.emitir('apresentacao_etapa',etapa=nome,indice=self.indice+1,total=len(self.ordem))
            self.bus.emitir('apresentacao_transicao',etapa=nome)
            inicio_etapa=self.relogio()
            try:resultado=self._etapa(nome)
            except Exception as erro:
                resultado='falha: '+type(erro).__name__
                self.bus.emitir('apresentacao_falha',componente=nome,classe=type(erro).__name__)
            minimo=self.configuracao.get('duracoes',{}).get(nome,0)
            if nome!='presenca' and minimo and not self.parar.is_set():
                while self.relogio()-inicio_etapa<minimo and not self.parar.is_set():
                    with self.cond:
                        if self._salto is not None:break
                    self.parar.wait(min(.05,minimo-(self.relogio()-inicio_etapa)))
            with self.cond:
                self._etapa_ativa=False
                self.relatorio.append({'etapa':nome,'resultado':resultado})
                if nome=='interacao':break
                if self._salto is None:self.indice+=1
                else:self.indice=max(0,min(len(self.ordem)-1,self._salto));self._salto=None
                if self.formato=='livre' or not self.configuracao.get('automatico',True):
                    self.estado='PAUSADO'
        if self.parar.is_set():
            with self.cond:
                if self.estado!='ENCERRADO':self.estado='CANCELADO'
                self.etapa=None

    def _encerrar(self):
        with self.cond:
            if self.estado in ('INATIVO','ENCERRADO','CANCELADO'):
                return 'Nenhuma apresentação em andamento.'
            self.parar.set();self.cancelamento_audio.set();self.rotinas.cancelar();self.cond.notify_all()
            self.estado='ENCERRADO';self.etapa=None
        self.rotinas.iniciar('apresentacao_fim',
            intensidade=self.configuracao.get('intensidade',1),
            efeito_sonoro=self.configuracao.get('volume_efeitos',1)>0,silenciosa=True)
        try:self.falar(self.configuracao.get('falas',{}).get('encerramento',FALAS['encerramento']))
        except (OSError,RuntimeError,ValueError) as erro:
            self.bus.emitir('apresentacao_falha',componente='voz',classe=type(erro).__name__)
        return 'Apresentação encerrada. JARVIS disponível.'

    def controlar(self,acao):
        if self.formato == 'vitrine' and self.estado == 'EXECUTANDO' and acao != 'cancelar':
            return 'A demonstração curta está em andamento; use cancelar para interromper.'
        if acao=='encerrar':return self._encerrar()
        with self.cond:
            if self.estado in ('INATIVO','ENCERRADO','CANCELADO'):
                return 'Nenhuma apresentação em andamento.'
            if acao=='cancelar':
                self.parar.set();self.cancelamento_audio.set();self.rotinas.cancelar();self.cond.notify_all()
                return 'Apresentação cancelada.'
            if acao=='pausar':
                if self._etapa_ativa:
                    self._salto=self.indice
                    self.cancelamento_audio.set()
                    self.rotinas.cancelar()
                self.estado='PAUSADO';self.cond.notify_all()
                return 'Apresentação pausada.'
            if acao=='continuar':self.estado='EXECUTANDO';self.cond.notify_all();return 'Apresentação retomada.'
            if acao in ('avancar','pular','voltar','repetir','interativo'):
                destino={'avancar':self.indice+1,'pular':self.indice+1,'voltar':self.indice-1,
                         'repetir':self.indice,'interativo':len(self.ordem)-1}[acao]
                self._salto=max(0,min(len(self.ordem)-1,destino))
                self.cancelamento_audio.set()
                if self.estado=='INTERATIVO':
                    self.indice=self._salto;self._salto=None;self.estado='EXECUTANDO'
                    self.thread=Thread(target=self._ciclo,daemon=True,name='stark-apresentacao')
                    self.thread.start()
                elif self.estado=='PAUSADO':
                    self.indice=self._salto;self._salto=None;self.estado='EXECUTANDO'
                self.rotinas.cancelar();self.cond.notify_all()
                return 'Próxima etapa ajustada.'
        return 'Controle desconhecido.'

    @staticmethod
    def interpretar_comando(texto):
        t=normalizar(texto).removeprefix('jarvis ')
        if t in ('ativar modo apresentacao','ative o modo apresentacao','ative modo apresentacao',
                 'ativar o modo apresentacao','iniciar modo apresentacao','inicie o modo apresentacao',
                 'ativar modo de apresentacao','ative o modo de apresentacao','ativar o modo de apresentacao'):
            return ('iniciar','vitrine')
        if t in ('inicie a apresentacao','iniciar apresentacao','apresente o laboratorio','inicie o protocolo de demonstracao'):
            return ('iniciar','padrao')
        for prefixo,formato in [('apresentacao rapida','rapida'),('apresentacao completa','completa'),('apresentacao livre','livre')]:
            if t in ('inicie a '+prefixo,'iniciar '+prefixo):return ('iniciar',formato)
        controles={'pause a apresentacao':'pausar','continue a apresentacao':'continuar',
                   'avance a etapa':'avancar','volte a etapa':'voltar',
                   'repita a demonstracao':'repetir','pule a demonstracao':'pular',
                   'entre no modo interativo':'interativo','encerre a apresentacao':'encerrar',
                   'cancele a apresentacao':'cancelar'}
        return ('controle',controles[t]) if t in controles else None

    def comando(self,texto):
        interpretado=self.interpretar_comando(texto)
        if interpretado is None:return None
        tipo,valor=interpretado
        return self.iniciar(valor) if tipo=='iniciar' else self.controlar(valor)

    def painel(self):
        with self.lock:
            return dict(estado=self.estado,etapa=self.etapa,indice=self.indice+1 if self.etapa else 0,
                        total=len(self.ordem),progresso=round(100*(self.indice+1)/len(self.ordem)) if self.ordem and self.etapa else 0,
                        resultados=list(self.relatorio)[-8:],duracao_demo_s=round((self.fim_demo-self.inicio),1) if self.fim_demo else None)

    def fechar(self):
        self.parar.set()
        self.cancelamento_audio.set()
        with self.cond:self.cond.notify_all()
        if self.thread:self.thread.join(2)
