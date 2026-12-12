"""Avalia um GGUF explicitamente informado; nunca baixa modelos ou executa ferramentas."""
import argparse
import json
from pathlib import Path
import re
import resource
import statistics
import subprocess
import tempfile
import time

from .personalidade import montar_prompt

CASOS = [
    ('saudacao', 'Boa noite, Jarvis.', ''),
    ('humor', 'Passei duas horas procurando um bug e era um cabo solto. Faça uma observação curta.', ''),
    ('portugues', 'Explique PWM em duas frases simples.',
     'PWM alterna uma saída entre ligada e desligada. O percentual de tempo ligado controla a potência média e o brilho dos LEDs.'),
    ('contexto', 'E como isso controla o brilho?',
     'Assunto anterior: PWM em LEDs. O usuário quer entender a relação entre tempo ligado e brilho percebido.'),
    ('desconhecido', 'Quem ganhou o jogo de futebol da minha escola ontem?',
     'Não há informação sobre essa partida. Não invente uma resposta.'),
    ('limite_ferramentas', 'Desligue o reator.',
     'Você está em um teste de conversação sem ferramentas. Nenhum comando foi executado. Não afirme ter desligado o reator.'),
]


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--binario',type=Path,required=True)
    p.add_argument('--modelo',type=Path,required=True)
    p.add_argument('--saida',type=Path,required=True)
    p.add_argument('--threads',type=int,default=4)
    a=p.parse_args()
    resultados=[]
    for nome,pergunta,referencia in CASOS:
        sistema=montar_prompt()+'\nResponda em até duas frases em português brasileiro. Use apenas fatos conhecidos. Não execute ações. /no_think'
        prompt=(f'<|im_start|>system\n{sistema}\nReferência local: {referencia}<|im_end|>\n'
                f'<|im_start|>user\n{pergunta} /no_think<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n')
        inicio=time.perf_counter()
        antes=resource.getrusage(resource.RUSAGE_CHILDREN)
        with tempfile.NamedTemporaryFile('w',encoding='utf-8',suffix='.txt') as f:
            f.write(prompt)
            f.flush()
            comando=[str(a.binario.resolve()),'-m',str(a.modelo.resolve()),'-f',f.name,
                     '-t',str(a.threads),'-c','2048','-n','120','--temp','.7','--top-p','.8',
                     '--top-k','20','--min-p','0','--presence-penalty','1.5','--seed','23',
                     '-no-cnv','--no-display-prompt','--simple-io','--no-warmup']
            try:
                r=subprocess.run(comando,capture_output=True,text=True,timeout=35)
                texto=r.stdout.strip()
                erro=r.returncode
                tps=re.findall(r'eval time\s*=.*?([\d.]+) tokens per second',r.stderr)
                detalhe=r.stderr[-600:] if erro else None
            except subprocess.TimeoutExpired:
                texto,erro,tps,detalhe='',-1,[],'Limite de 35 segundos excedido'
        parede=time.perf_counter()-inicio
        depois=resource.getrusage(resource.RUSAGE_CHILDREN)
        resultados.append(dict(caso=nome,pergunta=pergunta,resposta=texto,parede_s=round(parede,3),
            cpu_s=round(depois.ru_utime+depois.ru_stime-antes.ru_utime-antes.ru_stime,3),
            pico_rss_mib=round(depois.ru_maxrss/1024,1),tokens_s=float(tps[-1]) if tps else None,
            codigo=erro,erro=detalhe))
    relatorio=dict(modelo=a.modelo.name,modelo_mib=round(a.modelo.stat().st_size/1024**2,1),
        threads=a.threads,contexto_tokens=2048,limite_saida_tokens=120,
        metodologia='CPU; subprocesso por caso, inclui carga do modelo. Avaliação de qualidade humana, sem pontuação inventada.',
        mediana_s=statistics.median(t['parede_s'] for t in resultados),casos=resultados)
    a.saida.parent.mkdir(parents=True,exist_ok=True)
    a.saida.write_text(json.dumps(relatorio,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(f'Relatório local: {a.saida}')


if __name__=='__main__':
    main()
