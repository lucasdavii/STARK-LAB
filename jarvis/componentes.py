"""Componentes opcionais retirados da montagem atual; opt-in para reintegração."""
import os


def ativo(nome):
    if nome in ('ky', 'buzzer'):
        return False
    chave = {'dht22': 'STARK_DHT22_ATIVO', 'lcd': 'STARK_LCD_ATIVO'}.get(nome)
    return chave is None or os.getenv(chave, '').strip().lower() in ('1', 'true', 'sim')
