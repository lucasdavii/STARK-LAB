"""Memória explícita local. Nenhum histórico de conversa ou áudio é persistido."""
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
from threading import RLock
import unicodedata
import uuid


def normalizar(texto):
    return " ".join(re.sub(r"[^a-z0-9%]+", " ", "".join(
        c for c in unicodedata.normalize("NFD", texto.casefold())
        if not unicodedata.combining(c))).split())


_GRUPOS = (
    "luz luzes iluminacao iluminar lampada lampadas", "reator arc reactor",
    "brilho intensidade luminosidade pwm", "padrao habitual normalmente default",
    "configuracao configuracoes ajuste ajustes configurar", "decisao decisoes decidimos decidido escolha escolhido",
    "voz vozes piper jeff sintetizador sintetizada sintese tts", "velocidade rapidez ritmo rapido lenta lento",
    "temperatura termico calor quente aquecimento", "umidade humidade umido",
    "presenca visitante visitantes aproximacao distancia ultrassonico",
    "automacao automacoes regra regras automatico automatica", "volume altura som audio",
    "olho olhos capacete helmet", "preferencia preferencias prefiro preferido gosto gostaria",
)
_SINONIMOS = {t: grupo.split()[0] for grupo in _GRUPOS for t in grupo.split()}
_VAZIAS = set("a o as os de do da dos das e em no na nos nas para por que qual quais como sobre "
              "um uma uns umas meu minha nosso nossa eu voce ele ela dele dela isso essa esse "
              "foi foram ser esta estar estou estao e eh se com sem ao aos anteriormente "
              "lembre lembrar lembre-se jarvis senhor usamos utilizada utilizados utilizadas".split())


def termos(texto):
    return {_SINONIMOS.get(t, t) for t in normalizar(texto).split() if len(t) > 1 and t not in _VAZIAS}


def sensivel(texto):
    """Recusa conservadora; não é um classificador universal de dados pessoais."""
    t = normalizar(texto)
    return bool(re.search(
        r"\b(senha|password|passwd|credencial|credenciais|segredo|token|api key|chave|cpf|rg|"
        r"telefone|celular|endereco|diagnostico medico|doenca|cartao|conta bancaria)\b", t)
        or re.search(r"(?:sk-|gsk_|ghp_|Bearer\s|-----BEGIN)|[\w.+-]+@[\w.-]+\.[a-z]{2,}"
                     r"|\d[\d .()-]{9,}\d|[A-Za-z0-9_+/=-]{32,}", texto, re.I))


def chave_informacao(texto):
    t, ts = normalizar(texto), termos(texto)
    alvo = next((a for a in ("reator", "luz", "olho", "voz", "automacao") if a in ts), None)
    # Só substitui propriedades reconhecidas. Sem inferência livre de contradições.
    if alvo and ("brilho" in ts or ("padrao" in ts and re.search(r"\d", t))):
        return f"{alvo}.brilho"
    if alvo == "voz":
        return "voz." + next((p for p in ("velocidade", "volume") if p in ts), "modelo")
    if alvo and "decisao" in ts:
        return f"{alvo}.decisao"
    sujeito = re.split(r"\s+(?:e|sera|deve ser|fica em)\s+", t, maxsplit=1)
    if len(sujeito) == 2 and 2 <= len(termos(sujeito[0])) <= 6:
        return "declaracao." + ".".join(sorted(termos(sujeito[0])))
    return "nota." + hashlib.sha256(t.encode()).hexdigest()[:24]


class BancoMemoria:
    CATEGORIAS = {"fato_declarado", "preferencia", "decisao", "configuracao"}

    def __init__(self, caminho=":memory:", *, habilitada=True):
        self.lock = RLock()
        self.habilitada = habilitada
        self.caminho = str(caminho)
        if self.caminho != ":memory:":
            path = Path(caminho)
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(self.caminho, check_same_thread=False, timeout=1)
        if self.caminho != ":memory:":
            Path(caminho).chmod(0o600)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA foreign_keys=ON;
            PRAGMA secure_delete=ON;
            CREATE TABLE IF NOT EXISTS memorias (
                id TEXT PRIMARY KEY, chave TEXT UNIQUE NOT NULL, categoria TEXT NOT NULL,
                conteudo TEXT NOT NULL, origem TEXT NOT NULL, geral INTEGER NOT NULL DEFAULT 0,
                criada TEXT NOT NULL, atualizada TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS indice (
                memoria_id TEXT REFERENCES memorias(id) ON DELETE CASCADE, termo TEXT,
                PRIMARY KEY(memoria_id, termo));
            CREATE INDEX IF NOT EXISTS indice_termo ON indice(termo);
            CREATE TABLE IF NOT EXISTS operacoes (
                id TEXT PRIMARY KEY, tipo TEXT NOT NULL, dados TEXT NOT NULL, criada TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS configuracoes (
                id TEXT PRIMARY KEY, dados TEXT NOT NULL, criada TEXT NOT NULL);
        """)

    @staticmethod
    def agora():
        return datetime.now(timezone.utc).isoformat(timespec="microseconds")

    def guardar(self, texto, categoria="fato_declarado", *, geral=False):
        if not self.habilitada:
            raise ValueError("A memória persistente está desativada.")
        if not isinstance(texto, str) or not 3 <= len(texto.strip()) <= 800:
            raise ValueError("Use uma informação de 3 a 800 caracteres.")
        if categoria not in self.CATEGORIAS or type(geral) is not bool:
            raise ValueError("Categoria ou autorização inválida.")
        if sensivel(texto):
            raise ValueError("Não guardo credenciais nem dados sensíveis. Remova esses dados.")
        texto = texto.strip()
        chave, agora = chave_informacao(texto), self.agora()
        with self.lock, self.db:
            antiga = self.db.execute("SELECT * FROM memorias WHERE chave=?", (chave,)).fetchone()
            if not antiga and self.db.execute("SELECT COUNT(*) FROM memorias").fetchone()[0] >= 500:
                raise ValueError("Limite de 500 memórias atingido; exclua informações antigas.")
            id = antiga["id"] if antiga else uuid.uuid4().hex
            self.db.execute("""INSERT INTO memorias VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(chave) DO UPDATE SET conteudo=excluded.conteudo,
                categoria=excluded.categoria, geral=excluded.geral, atualizada=excluded.atualizada""",
                (id, chave, categoria, texto, "pedido_explicito_usuario", int(geral), agora, agora))
            self.db.execute("DELETE FROM indice WHERE memoria_id=?", (id,))
            self.db.executemany("INSERT INTO indice VALUES(?,?)", ((id, t) for t in termos(texto)))
        return dict(id=id, atualizada=bool(antiga), conteudo=texto)

    def buscar(self, consulta="", *, limite=5, visitante=False):
        if not self.habilitada:
            return []
        limite = max(1, min(50, int(limite)))
        ts = sorted(termos(consulta[:1000]))[:40]
        filtro = " AND m.geral=1" if visitante else ""
        with self.lock:
            if not ts:
                if consulta.strip():
                    return []
                rows = self.db.execute("SELECT m.* FROM memorias m WHERE 1=1" + filtro +
                                       " ORDER BY atualizada DESC LIMIT ?", (limite,)).fetchall()
                return [dict(r) for r in rows]
            placeholders = ",".join("?" for _ in ts)
            rows = self.db.execute(f"""SELECT DISTINCT m.* FROM memorias m JOIN indice i ON m.id=i.memoria_id
                WHERE i.termo IN ({placeholders})""" + filtro, ts).fetchall()
            contagens = dict(self.db.execute(f"SELECT termo,COUNT(*) FROM indice WHERE termo IN ({placeholders}) GROUP BY termo", ts))
            total = self.db.execute("SELECT COUNT(*) FROM memorias").fetchone()[0]
        def score(r):
            palavras = termos(r["conteudo"])
            return sum(math.log(1 + total / contagens[t]) for t in set(ts) & palavras) / math.sqrt(max(1, len(palavras)))
        return [dict(r) for r in sorted(rows, key=lambda r: (score(r), r["atualizada"]), reverse=True)[:limite]]

    def excluir(self, id):
        with self.lock, self.db:
            return self.db.execute("DELETE FROM memorias WHERE id=?", (id,)).rowcount == 1

    def apagar_tudo(self):
        with self.lock, self.db:
            for tabela in ("memorias", "operacoes", "configuracoes"):
                self.db.execute(f"DELETE FROM {tabela}")
        # Sem WAL; secure_delete sobrescreve células liberadas. Backups externos não são controlados.

    def registrar_operacao(self, tipo, dados):
        if not self.habilitada:
            return
        # Nenhum texto de LCD, conversa ou mensagem arbitrária de exceção.
        permitidos = {"id", "dispositivo", "acao", "origem", "sucesso", "pendente", "simulado", "brightness",
                      "alerta_ms", "regra", "habilitada", "classe", "indisponiveis", "modo"}
        seguros = {k: v for k, v in dados.items() if k in permitidos and
                   (type(v) in (bool, int, float) or
                    (isinstance(v, str) and re.fullmatch(r"[A-Za-z_0-9.]{1,60}", v)) or
                    (k == "indisponiveis" and isinstance(v, list) and
                     all(isinstance(x, str) and re.fullmatch(r"[a-z_0-9]{1,30}", x) for x in v)))}
        with self.lock, self.db:
            self.db.execute("INSERT INTO operacoes VALUES(?,?,?,?)", (
                uuid.uuid4().hex, tipo[:60], json.dumps(seguros, allow_nan=False), self.agora()))
            self.db.execute("DELETE FROM operacoes WHERE id NOT IN (SELECT id FROM operacoes ORDER BY criada DESC LIMIT 500)")

    def operacoes(self, limite=20):
        if not self.habilitada:
            return []
        with self.lock:
            rows = self.db.execute("SELECT * FROM operacoes ORDER BY criada DESC LIMIT ?", (min(50, limite),)).fetchall()
        return [dict(r, dados=json.loads(r["dados"])) for r in rows]

    def salvar_configuracao(self, dados):
        if not self.habilitada:
            raise ValueError("A memória persistente está desativada.")
        with self.lock, self.db:
            id = uuid.uuid4().hex
            self.db.execute("INSERT INTO configuracoes VALUES(?,?,?)", (id, json.dumps(dados, allow_nan=False), self.agora()))
            self.db.execute("DELETE FROM configuracoes WHERE id NOT IN (SELECT id FROM configuracoes ORDER BY criada DESC LIMIT 20)")
        return id

    def configuracao(self):
        if not self.habilitada:
            return None
        with self.lock:
            row = self.db.execute("SELECT * FROM configuracoes ORDER BY criada DESC LIMIT 1").fetchone()
        return dict(row, dados=json.loads(row["dados"])) if row else None

    def fechar(self):
        with self.lock:
            self.db.close()
