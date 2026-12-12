import os

from pathlib import Path
from dotenv import load_dotenv
from openai import OpenAI

load_dotenv(Path(__file__).resolve().parents[1] / ".env")


cliente_zai = OpenAI(
    api_key=os.getenv("ZAI_API_KEY"),
    base_url="https://api.z.ai/api/paas/v4/",
    timeout=5,
    max_retries=0
)


PROVEDORES = [
    {
        "nome": "Z.ai",
        "cliente": cliente_zai,
        "modelo": "glm-4.5-flash",
        "extra_body": {
            "thinking": {"type": "disabled"}
        }
    },
    {
        "nome": "Z.ai",
        "cliente": cliente_zai,
        "modelo": "glm-4.7-flash",
        "extra_body": {
            "thinking": {"type": "disabled"}
        }
    }
]