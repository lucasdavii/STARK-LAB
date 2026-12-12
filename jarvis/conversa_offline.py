"""Conversação local por recuperação, contexto e composição controlada."""
from collections import defaultdict, deque
import re

try:
    from .comandos_locais import executar as executar_comando
    from .conhecimento_offline import BaseConhecimento
    from .memoria import normalizar, termos
except ImportError:
    from comandos_locais import executar as executar_comando
    from conhecimento_offline import BaseConhecimento
    from memoria import normalizar, termos


class ConversaOffline:
    def __init__(self, base=None):
        self.base = base or BaseConhecimento()
        self._indices = defaultdict(int)
        self._ultimas = deque(maxlen=8)
        self._topico = None
        self._sessao = None
        self._fatos_usados = defaultdict(int)

    def _escolher(self, grupo, opcoes):
        inicio = self._indices[grupo]
        for deslocamento in range(len(opcoes)):
            texto = opcoes[(inicio + deslocamento) % len(opcoes)]
            if texto not in self._ultimas:
                self._indices[grupo] = inicio + deslocamento + 1
                self._ultimas.append(texto)
                return texto
        texto = opcoes[inicio % len(opcoes)]
        self._indices[grupo] = inicio + 1
        return texto

    def _sincronizar_sessao(self, contexto):
        if contexto.sessao != self._sessao:
            self._sessao = contexto.sessao
            self._topico = None
            self._fatos_usados.clear()

    def _fatos(self, item, quantidade=2):
        fatos = item["fatos"]
        inicio = self._fatos_usados[item["id"]]
        escolhidos = fatos[inicio:inicio + quantidade]
        self._fatos_usados[item["id"]] = inicio + len(escolhidos)
        return escolhidos

    def responder(self, mensagem, contexto, *, diagnostico=None, permitir_operacoes=True):
        self._sincronizar_sessao(contexto)
        comando = executar_comando(mensagem) if permitir_operacoes else None
        if comando is not None:
            return comando

        t = normalizar(mensagem)
        if re.match(r'^(?:ligue|desligue|acenda|apague|ajuste|defina|ative|desative|escreva|toque|aumente|diminua)\b', t):
            return 'Não executei esse pedido. Preciso de uma ordem completa, com dispositivo e valores válidos.'
        if (re.search(r'\b(?:ligar|desligar|acender|apagar|ativar|desativar)\b', t)
                and not re.match(r'^(?:como|por que|qual|o que|quando|se)\b', t)):
            return 'Não alterei nada. A ordem de controle ficou confusa; pode repetir com o nome do dispositivo?'
        if re.fullmatch(r"(?:oi|ola|ei|hey|e ai|bom dia|boa tarde|boa noite)(?: jarvis)?", t):
            periodo = "Bom dia" if "dia" in t else "Boa tarde" if "tarde" in t else "Boa noite" if "noite" in t else "Olá"
            return self._escolher("saudacao", [
                f"{periodo}. Vamos tentar manter as surpresas no campo das agradáveis.",
                f"{periodo}. Estou por aqui.",
                f"{periodo}. Tudo em ordem desse lado.",
            ])
        if re.search(r"\b(?:obrigado|obrigada|valeu|agradecido)\b", t):
            return self._escolher("agradecimento", ["Disponha.", "Conte comigo.",
                "Por nada. O laboratório funcionando já é recompensa suficiente."])
        if re.fullmatch(r"(?:como voce esta|como esta|tudo bem com voce|como vai)(?: jarvis)?", t):
            return self._escolher("estado", [
                "Em pleno funcionamento. E você, sobrevivendo ao dia?",
                "Tudo em ordem por aqui. As máquinas ainda aceitam negociação.",
                "Operacional. Até aqui, nenhuma surpresa desagradável.",
            ])
        if re.fullmatch(r"(?:como voce se sente|voce tem sentimentos|voce sente alguma coisa)(?: hoje)?", t):
            return self._escolher("sentimentos", [
                "Não tenho sentimentos como uma pessoa. Posso, porém, acompanhar a conversa com atenção — e uma dose medida de ironia.",
                "Sentir, no sentido humano, não é uma capacidade minha. Conversar sobre o que você está sentindo, isso eu consigo.",
            ])
        if re.search(r"\b(?:piada|brincadeira|me faca rir)\b", t):
            return self._escolher("humor", [
                "O sensor disse que estava tudo sob controle. Era, naturalmente, o sensor que estava desconectado.",
                "Um programador entrou num laboratório. Saiu duas horas depois dizendo que só tinha mudado uma linha.",
                "A automação é perfeita até alguém descobrir que o cabo estava solto. A eletrônica aprecia humildade.",
            ])
        if re.search(r"\b(?:quem e voce|se apresente|qual e sua funcao)\b", t):
            return "Sou JARVIS, a inteligência do STARK LAB. Converso, preservo contexto e opero o laboratório por caminhos locais validados."
        if re.search(r"\b(?:acha|opina|gosta)\b", t) and re.search(r"\b(?:projeto|stark lab|laboratorio)\b", t):
            return self._escolher("opiniao_projeto", [
                "A integração entre voz, sensores e automação é a parte mais interessante do STARK LAB. O teste decisivo será mostrar tudo funcionando junto, inclusive quando algum componente falhar.",
                "Como projeto, ele tem uma boa ambição: unir conversa e controle físico. Eu julgaria o resultado pelos testes com pessoas, ruído e o ESP32 real.",
            ])
        if diagnostico and re.fullmatch(r"(?:qual (?:e )?o |mostre (?:o )?|diagnostico d[oa]s? )?(?:modo|modo de operacao|servicos|dependencias|conexao)|esta offline|tem internet", t):
            modo = diagnostico.get("modalidade", "DEGRADED")
            indisponiveis = [n for n, s in diagnostico.get("servicos", {}).items() if s.get("disponivel") is False]
            detalhe = ", ".join(indisponiveis) if indisponiveis else "nenhum serviço marcado como indisponível"
            return f"Modalidade {modo}. No diagnóstico local: {detalhe}."

        referencia_indireta = bool(re.search(r"\b(?:ele|ela|isso|esse|essa|dele|dela)\b", t)
            and re.match(r"^(?:e )?(?:como|por que|porque|qual|o que|para que|e)\b", t))
        continuacao = bool(re.fullmatch(r"(?:continue|continue o assunto|explique melhor|fale mais|e isso|e ele|e ela|por que|como assim)", t)
            or t.startswith("retome nossa conversa") or referencia_indireta)
        if continuacao:
            # Busca o último assunto declarado, inclusive vindo do provedor online.
            for turno in reversed(contexto.historico):
                if turno['role'] == 'user':
                    encontrados = self.base.buscar(turno['content'], limite=1)
                    if encontrados:
                        self._topico = encontrados[0]
                        break
        comparacao = re.search(r'(?:diferenca|compare).*?\bentre (.+?) e (.+)', t)
        if comparacao:
            a, b = (self.base.buscar(p, limite=1) for p in comparacao.groups())
            if a and b and a[0]['id'] != b[0]['id']:
                self._topico = b[0]
                return a[0]['fatos'][0] + ' Já no outro caso: ' + b[0]['fatos'][0]
        if referencia_indireta and self._topico is None:
            return "Sobre qual assunto você está falando?"
        consulta = self._topico["titulo"] if continuacao and self._topico else mensagem
        resultados = self.base.buscar(consulta, limite=2)
        if resultados:
            principal = resultados[0]
            if (not continuacao and self._topico is not None
                    and self._topico['id'] != principal['id']):
                self._fatos_usados[principal['id']] = 0
            self._topico = principal
            explicacao = bool(re.search(r"\b(?:explique|como|por que|qual|fale)\b", t)
                and not re.match(r"^(?:o que e|quem e)\b", t))
            fatos = self._fatos(principal, 2 if explicacao and len(principal['fatos']) >= 3 else 1)
            if not fatos:
                if continuacao:
                    return (f"Retomando {principal['titulo']}: {principal['fatos'][-1]} "
                            "Qual parte você quer aprofundar?")
                return f"Não tenho mais detalhes verificados sobre {principal['titulo']} na base local. Qual parte você quer explorar?"
            texto = " ".join(fatos)
            if principal["id"] in ("tony_stark", "homem_ferro") and re.search(r"\b(?:acha|opina|legal|melhor)\b", t):
                texto += " A confiança dele raramente sofre de falta de alimentação."
            return texto[0].upper() + texto[1:]

        if continuacao and contexto.historico:
            ultimo = next((p['content'] for p in reversed(contexto.historico) if p['role'] == 'user'), '')
            return f"Estávamos falando sobre: {ultimo[:180]}. Não tenho uma referência local suficiente para aprofundar esse ponto."

        if re.search(r"\?$|\b(?:quem|quando|onde|quanto|qual|por que|porque|como|o que)\b", mensagem, re.I):
            return self._escolher("desconhecido", [
                "Não tenho informação local confiável para responder isso. Posso continuar quando a conexão voltar.",
                "Essa pergunta ficou além da minha base local. Prefiro admitir a lacuna a fabricar uma resposta elegante e falsa.",
                "Não encontrei uma referência local suficiente para afirmar isso com segurança.",
            ])
        if re.search(r"\b(?:legal|massa|bacana|interessante|entendi)\b", t):
            return self._escolher("reacao", ["Concordo. Há ideias que funcionam melhor depois que sobrevivem ao primeiro teste.",
                "É uma boa direção. A parte divertida agora é medir se ela funciona.", "Exato. Menos mistério, mais evidência."])
        return self._escolher("casual", [
            "Não entendi essa parte. Pode reformular?",
            "Não captei a ideia. Tente mais uma vez, por favor.",
        ])
