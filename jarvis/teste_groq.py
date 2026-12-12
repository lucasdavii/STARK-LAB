import os
import time

from pathlib import Path
from dotenv import load_dotenv
from openai import OpenAI, APIError

load_dotenv(
    Path(__file__).resolve().parents[1] / ".env"
)

cliente = OpenAI(
    api_key=os.getenv("GROQ_API_KEY"),
    base_url="https://api.groq.com/openai/v1",
    timeout=10,
    max_retries=0
)

historico = [
    {
        "role": "system",
        "content": (
            "Você é JARVIS, assistente virtual do STARK LAB. "
            "Responda em português brasileiro. "
            "Seja inteligente, objetivo e discretamente bem-humorado. "
            "Responda de maneira curta e natural. "
            "Mantenha o conteúdo apropriado para adolescentes."
        )
    }
]

while True:

    pergunta = input("\nVocê: ").strip()

    if pergunta.lower() == "sair":
        break

    if not pergunta:
        continue

    mensagens = [
        *historico,
        {"role": "user", "content": pergunta}
    ]

    inicio = time.perf_counter()
    primeiro_token = None
    texto_completo = ""

    try:
        with cliente.chat.completions.create(
            model="openai/gpt-oss-20b",
            messages=mensagens,
            temperature=0.6,
            max_completion_tokens=512,
            reasoning_effort="low",
            stream=True,
            extra_body={
                "reasoning_format": "hidden"
            }
        ) as resposta:

            print("JARVIS: ", end="", flush=True)

            for parte in resposta:

                if not parte.choices:
                    continue

                texto = parte.choices[0].delta.content

                if texto:

                    if primeiro_token is None:
                        primeiro_token = (
                            time.perf_counter() - inicio
                        )

                    print(texto, end="", flush=True)
                    texto_completo += texto

        print()

        if primeiro_token is not None:

            print(f"Início: {primeiro_token:.2f}s")
            print(f"Total: {time.perf_counter() - inicio:.2f}s")

            historico.extend([
                {"role": "user", "content": pergunta},
                {
                    "role": "assistant",
                    "content": texto_completo
                }
            ])

            del historico[1:-12]

        else:
            print("Resposta vazia.")

    except APIError as erro:
        print("\nErro na API:", erro)