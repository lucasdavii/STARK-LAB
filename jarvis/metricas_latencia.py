"""Resumo por turno de eventos de latência; não armazena conteúdo de fala."""


class MedidorLatencia:
    def __init__(self):
        self.eventos = {}

    def adicionar(self, evento):
        tipo = evento['tipo']
        if tipo == 'fala_inicio':
            self.eventos = {}
        if tipo not in {'fala_fim', 'transcricao_fim', 'ia_inicio', 'ia_primeiro_token',
                        'ia_texto_fim', 'tts_preparacao_inicio', 'tts_saldo_fim', 'tts_requisicao_inicio', 'tts_requisicao_fim',
                        'tts_primeiro_bloco', 'tts_rede_primeiro_bloco', 'ia_interpretacao_fim', 'tts_cache', 'reproducao_inicio', 'reproducao_fim'}:
            return None
        if tipo in {'tts_preparacao_inicio', 'tts_saldo_fim', 'tts_requisicao_inicio', 'tts_requisicao_fim', 'tts_primeiro_bloco', 'tts_rede_primeiro_bloco', 'reproducao_inicio'}:
            self.eventos.setdefault(tipo, evento)
        else:
            self.eventos[tipo] = evento
        if tipo != 'reproducao_fim':
            return None
        e = self.eventos
        def dado(tipo, nome):
            return e.get(tipo, {}).get('dados', {}).get(nome)
        fala = e.get('fala_fim', {}).get('tempo_monotonico_s')
        cauda = dado('fala_fim', 'cauda_s')
        dac = dado('reproducao_inicio', 'instante_s')
        bloco = dado('tts_rede_primeiro_bloco', 'instante_s') or dado('tts_primeiro_bloco', 'instante_s')
        requisicao = dado('tts_requisicao_inicio', 'instante_s')
        preparacao = dado('tts_preparacao_inicio', 'instante_s')
        return {'fim_fala_cauda_s': cauda, 'transcricao_s': dado('transcricao_fim', 'tempo_s'),
                'provedor_stt': dado('transcricao_fim', 'provedor'),
                'primeiro_token_s': dado('ia_primeiro_token', 'tempo_s'),
                'texto_total_s': dado('ia_texto_fim', 'tempo_s'),
                'interpretacao_s': dado('ia_interpretacao_fim', 'tempo_s'),
                'espera_durante_fala_s': dado('reproducao_fim', 'espera_por_audio_s'),
                'saldo_s': dado('tts_saldo_fim', 'tempo_s'),
                'preparacao_tts_s': (max(0, requisicao-preparacao) if requisicao is not None and preparacao is not None else None),
                'elevenlabs_requisicao_s': dado('tts_requisicao_fim', 'tempo_s'),
                'primeiro_bloco_s': (max(0, bloco-requisicao) if bloco is not None and requisicao is not None else None),
                'ate_reproducao_s': (max(0, dac-requisicao) if dac is not None and requisicao is not None else None),
                'latencia_apos_deteccao_s': (max(0, dac-fala) if dac is not None and fala is not None else None),
                'latencia_percebida_estimada_s': (max(0, dac-fala+cauda) if dac is not None and fala is not None and cauda is not None else None),
                'cache': bool(dado('tts_cache', 'hit'))}


def formatar(resumo):
    def segundos(valor):
        return 'não medido' if valor is None else f'{valor:.2f} s'
    return ('[Latência] silêncio final: ' + segundos(resumo['fim_fala_cauda_s']) +
            '; transcrição (' + str(resumo['provedor_stt'] or 'não informado') + '): ' + segundos(resumo['transcricao_s']) +
            '; 1º token: ' + segundos(resumo['primeiro_token_s']) +
            '; texto total: ' + segundos(resumo['texto_total_s']) +
            '; interpretação: ' + segundos(resumo['interpretacao_s']) +
            '; preparação da voz: ' + segundos(resumo['preparacao_tts_s']) +
            '; consulta de saldo: ' + segundos(resumo['saldo_s']) +
            '; requisição ElevenLabs: ' + segundos(resumo['elevenlabs_requisicao_s']) +
            '; 1º áudio: ' + segundos(resumo['primeiro_bloco_s']) +
            '; até reprodução: ' + segundos(resumo['ate_reproducao_s']) +
            '; espera durante fala: ' + segundos(resumo['espera_durante_fala_s']) +
            '; após detecção: ' + segundos(resumo['latencia_apos_deteccao_s']) +
            '; desde fim da fala estimado: ' + segundos(resumo['latencia_percebida_estimada_s']) +
            ('; cache' if resumo['cache'] else ''))
