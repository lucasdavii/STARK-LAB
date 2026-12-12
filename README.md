# STARK LAB — JARVIS

Projeto escolar que integra um assistente de voz em português brasileiro a uma maquete controlada por ESP32. O JARVIS combina reconhecimento de fala, conversação contextual e comandos para LEDs, com uma interface visual local.

## Componentes da maquete

| Função | ESP32 |
|---|---|
| Iluminação geral: dois LEDs vermelhos | GPIO 2 |
| Reator ARC: LED azul | GPIO 23 |
| Indicadores: dois LEDs brancos | GPIO 13 |
| Sensor de luminosidade LDR | GPIO 34 |

Cada LED usa um resistor individual. Os LEDs foram testados separadamente com a placa. Na última verificação, a leitura do LDR permaneceu em 100% mesmo coberto; sua montagem precisa ser revisada antes de confiar nas leituras. O firmware de bancada está em `firmware/stark_lab_bancada/`.

## Configuração

O projeto foi desenvolvido em Linux com Python 3.11. Os arquivos `requirements-*.txt` listam dependências específicas de hardware, voz e reconhecimento local. Também são necessários os pacotes Python `openai`, `python-dotenv`, `SpeechRecognition`, `sounddevice`, `webrtcvad-wheels`, `numpy`, `scipy` e `soundfile`; a captura e reprodução dependem do PortAudio. Os modelos locais não acompanham este repositório.

Crie um ambiente virtual, instale as dependências necessárias e copie `.env.example` para `.env`. Preencha suas próprias credenciais, sem publicar o arquivo. Groq e ElevenLabs dependem de rede e credenciais; a geração ElevenLabs pode consumir créditos e é desativada por padrão.

O código oferece reconhecimento Groq Whisper Turbo e voz Davi com Eleven v4 quando configurados. A qualidade e a disponibilidade dependem dos serviços e do ambiente. Na apresentação, a transcrição apresentou dificuldades em ambiente com outras pessoas conversando.

Exemplo de inicialização para um teste por voz em modo virtual, após configurar as dependências:

```bash
python jarvis/main.py --voz --continuo --enter-cada-fala --stt auto --tts-engine elevenlabs --tts-voice davi --modo-lab VIRTUAL --simulador
```

Para autorizar geração paga na própria sessão, a configuração de orçamento e conta também precisa estar adequada. No Linux, pode-se iniciar com `ELEVENLABS_ALLOW_PAID=true` antes do comando; confira o saldo e as condições da conta. Em modo físico, selecione a porta correta com `--modo-lab PHYSICAL --porta-esp32 /dev/ttyUSB0` e feche outros monitores seriais.

No terminal, Enter inicia uma fala e outro Enter a encerra. Diga “JARVIS, ativar modo apresentação” para a demonstração curta. Os testes automatizados podem ser executados com `python -m unittest discover -s tests`, após instalar as dependências de desenvolvimento.

O projeto é experimental. Testes simulados não comprovam o funcionamento da montagem física. Confira as ligações e os níveis de tensão antes de conectar componentes.
