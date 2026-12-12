def executar(acao):
    match acao:
        case "LIGAR_LUZES":
            return "Iluminação do laboratório ativada, senhor."

        case "DESLIGAR_LUZES":
            return "Iluminação do laboratório desativada, senhor."

        case "CONSULTAR_TEMPERATURA":
            return "A temperatura do laboratório é de 26 graus."

        case "CONSULTAR_UMIDADE":
            return "A umidade do ambiente é de 65 por cento."

        case "CONVERSAR":
            return "Meu sistema de inteligência artificial ainda está em desenvolvimento."

        case _:
            return "Comando não identificado."