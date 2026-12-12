def interpretar(comando):
    comando = comando.lower().strip()

    ligar = [
    "ligue", "liga", "ligar",
    "acenda", "acende", "acender",
    "ative", "ativa", "ativar"
]

    desligar = [
    "desligue", "desliga", "desligar",
    "apague", "apaga", "apagar",
    "desative", "desativa", "desativar"
]
    iluminacao = ["luz", "luzes", "iluminação", "led", "leds"]

    palavras = comando.split()

    if "temperatura" in palavras:
        return "CONSULTAR_TEMPERATURA"

    elif "umidade" in palavras:
        return "CONSULTAR_UMIDADE"

    elif any(p in palavras for p in iluminacao):

        if any(p in palavras for p in desligar):
            return "DESLIGAR_LUZES"

        elif any(p in palavras for p in ligar):
            return "LIGAR_LUZES"

    return "CONVERSAR"