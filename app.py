"""
Market Analyzer - Flask Web Application
Análise diária de Café Conilon 7/8, Bitcoin e Altcoins com Claude AI,
mais a carteira cripto com sinais técnicos (crypto_engine.py).
"""

import os
import re
import json
import math
import hmac
import sqlite3
import time
import hashlib
import logging
from datetime import datetime, timedelta
from urllib.parse import urlsplit
from flask import (Flask, render_template, jsonify, request, Response, stream_with_context,
                   session, redirect, url_for)
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"), override=True)

logging.basicConfig(
    level=getattr(logging, os.getenv("LOG_LEVEL", "INFO")),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

DB_PATH = os.getenv("DB_PATH") or os.path.join(os.path.dirname(__file__), "market_analysis.db")
PORT = int(os.getenv("PORT", 5001))


def _chave_sessao() -> bytes:
    """Chave que assina o cookie de login. Precisa ser a mesma em todos os workers e
    sobreviver a reinícios, senão o celular pede a senha de novo.
    Usa SECRET_KEY do .env, se houver; senão cria uma vez o arquivo .secret_key ao lado do banco."""
    do_env = os.getenv("SECRET_KEY", "").strip()
    if do_env:
        return do_env.encode()
    caminho = os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), ".secret_key")
    try:
        fd = os.open(caminho, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(os.urandom(32))
    except FileExistsError:
        pass  # outro worker já criou: só lê
    except OSError as e:
        logger.warning("Não foi possível gravar %s (%s). O login vale só até o app reiniciar.", caminho, e)
        return os.urandom(32)
    for _ in range(20):  # espera o outro worker terminar de gravar
        with open(caminho, "rb") as f:
            chave = f.read()
        if len(chave) >= 32:
            return chave
        time.sleep(0.05)
    return chave


app = Flask(__name__)
app.config.update(
    SECRET_KEY=_chave_sessao(),
    SESSION_COOKIE_NAME="analitics_sessao",
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("COOKIE_SEGURO", "") == "1",  # ligado na VPS/Render (HTTPS)
    PERMANENT_SESSION_LIFETIME=timedelta(days=int(os.getenv("SESSAO_DIAS", "365"))),
    SESSION_REFRESH_EACH_REQUEST=True,  # cada uso renova o prazo
)

# Produto padrão para análise agendada
DEFAULT_PRODUCT = "cafe_conilon"


# ─────────────────────────────────────────────────────────────
#  BANCO DE DADOS
# ─────────────────────────────────────────────────────────────

def init_db():
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS analyses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                produto TEXT NOT NULL,
                preco REAL,
                texto_limpo TEXT,
                estruturado TEXT,
                technicals TEXT,
                criado_em TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS carteira (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                coingecko_id TEXT NOT NULL,
                simbolo TEXT NOT NULL,
                nome TEXT,
                quantidade REAL NOT NULL,
                preco_medio REAL,
                observacao TEXT,
                criado_em TEXT NOT NULL,
                atualizado_em TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS scheduler_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                evento TEXT NOT NULL,
                produto TEXT,
                status TEXT,
                mensagem TEXT,
                criado_em TEXT NOT NULL
            )
        """)
        conn.commit()


def save_analysis(produto: str, preco: float, texto_limpo: str, estruturado: dict, technicals: dict):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """INSERT INTO analyses (produto, preco, texto_limpo, estruturado, technicals, criado_em)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                produto,
                preco,
                texto_limpo,
                json.dumps(estruturado, ensure_ascii=False),
                json.dumps(technicals, ensure_ascii=False),
                datetime.now().isoformat(),
            ),
        )
        conn.commit()


def get_history(produto: str, limit: int = 10):
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """SELECT id, produto, preco, estruturado, technicals, criado_em
               FROM analyses WHERE produto = ?
               ORDER BY criado_em DESC LIMIT ?""",
            (produto, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def get_analysis_by_id(analysis_id: int):
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM analyses WHERE id = ?", (analysis_id,)
        ).fetchone()
    return dict(row) if row else None


def log_scheduler_event(evento: str, produto: str, status: str, mensagem: str = ""):
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """INSERT INTO scheduler_log (evento, produto, status, mensagem, criado_em)
               VALUES (?, ?, ?, ?, ?)""",
            (evento, produto, status, mensagem, datetime.now().isoformat()),
        )
        conn.commit()


# ─────────────────────────────────────────────────────────────
#  SCHEDULER
# ─────────────────────────────────────────────────────────────

scheduler = BackgroundScheduler(timezone="America/Sao_Paulo")
analysis_in_progress = {}  # produto -> bool
last_run_info = {}  # produto -> timestamp


def run_scheduled_analysis(produto: str = DEFAULT_PRODUCT):
    """Executada pelo scheduler ou chamada manualmente."""
    from analyzer import run_analysis_stream

    if analysis_in_progress.get(produto):
        logger.info(f"Análise de {produto} já em andamento, pulando...")
        return

    logger.info(f"Iniciando análise agendada: {produto}")
    analysis_in_progress[produto] = True
    log_scheduler_event("inicio", produto, "running")

    try:
        full_text = ""
        structured = {}
        technicals = {}
        preco = None
        texto_limpo = ""

        for event_str in run_analysis_stream(produto):
            try:
                event = json.loads(event_str)
                tipo = event.get("tipo")

                if tipo == "preco":
                    preco = event.get("valor")
                elif tipo == "completo":
                    save_data = event.get("save_data", {})
                    preco = save_data.get("preco") or preco
                    texto_limpo = save_data.get("texto_limpo", "")
                    structured = save_data.get("estruturado", {})
                    technicals = save_data.get("technicals", {})
                elif tipo == "erro":
                    raise Exception(event.get("mensagem", "Erro desconhecido"))
            except json.JSONDecodeError:
                continue

        if texto_limpo:
            save_analysis(produto, preco, texto_limpo, structured, technicals)
            last_run_info[produto] = datetime.now().isoformat()
            log_scheduler_event("conclusao", produto, "success", f"Preço: {preco}")
            logger.info(f"Análise de {produto} concluída e salva")
        else:
            log_scheduler_event("conclusao", produto, "empty", "Sem texto gerado")

    except Exception as e:
        logger.error(f"Erro na análise agendada de {produto}: {e}")
        log_scheduler_event("erro", produto, "error", str(e))
    finally:
        analysis_in_progress[produto] = False


def get_next_run():
    jobs = scheduler.get_jobs()
    if jobs:
        job = jobs[0]
        next_run = job.next_run_time
        if next_run:
            return next_run.strftime("%d/%m/%Y %H:%M")
    return "N/D"


# ─────────────────────────────────────────────────────────────
#  ROTAS FLASK
# ─────────────────────────────────────────────────────────────

@app.route("/")
def index():
    from analyzer import PRODUCTS
    return render_template("index.html", products=PRODUCTS, com_senha=bool(_senha_app()))


@app.route("/api/products")
def api_products():
    from analyzer import PRODUCTS
    return jsonify(PRODUCTS)


@app.route("/api/status")
def api_status():
    from analyzer import PRODUCTS
    produto = request.args.get("produto", DEFAULT_PRODUCT)
    return jsonify({
        "em_andamento": analysis_in_progress.get(produto, False),
        "ultimo_run": last_run_info.get(produto),
        "proximo_run": get_next_run(),
        "scheduler_ativo": scheduler.running,
        "produto_padrao": DEFAULT_PRODUCT,
        "produtos_disponiveis": list(PRODUCTS.keys()),
    })


@app.route("/api/analysis/stream")
def api_analysis_stream():
    """SSE endpoint para streaming da análise em tempo real."""
    from analyzer import run_analysis_stream

    produto = request.args.get("produto", DEFAULT_PRODUCT)

    if analysis_in_progress.get(produto):
        def gen_busy():
            yield f"data: {json.dumps({'tipo': 'erro', 'mensagem': 'Análise já em andamento para este produto'})}\n\n"
        return Response(gen_busy(), mimetype="text/event-stream")

    analysis_in_progress[produto] = True

    def generate():
        try:
            for event_str in run_analysis_stream(produto):
                yield f"data: {event_str}\n\n"

                # Salvar quando completo
                try:
                    event = json.loads(event_str)
                    if event.get("tipo") == "completo":
                        sd = event.get("save_data", {})
                        save_analysis(
                            sd.get("produto", produto),
                            sd.get("preco"),
                            sd.get("texto_limpo", ""),
                            sd.get("estruturado", {}),
                            sd.get("technicals", {}),
                        )
                        last_run_info[produto] = datetime.now().isoformat()
                except (json.JSONDecodeError, Exception):
                    pass

        except Exception as e:
            yield f"data: {json.dumps({'tipo': 'erro', 'mensagem': str(e)})}\n\n"
        finally:
            analysis_in_progress[produto] = False
            yield f"data: {json.dumps({'tipo': 'fim_stream'})}\n\n"

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@app.route("/api/history")
def api_history():
    produto = request.args.get("produto", DEFAULT_PRODUCT)
    limit = int(request.args.get("limit", 10))
    history = get_history(produto, limit)
    # Parse JSON fields
    for item in history:
        if item.get("estruturado"):
            try:
                item["estruturado"] = json.loads(item["estruturado"])
            except Exception:
                item["estruturado"] = {}
        if item.get("technicals"):
            try:
                item["technicals"] = json.loads(item["technicals"])
            except Exception:
                item["technicals"] = {}
    return jsonify(history)


@app.route("/api/analysis/<int:analysis_id>")
def api_analysis_detail(analysis_id: int):
    analysis = get_analysis_by_id(analysis_id)
    if not analysis:
        return jsonify({"erro": "Análise não encontrada"}), 404
    for field in ["estruturado", "technicals"]:
        if analysis.get(field):
            try:
                analysis[field] = json.loads(analysis[field])
            except Exception:
                pass
    return jsonify(analysis)


@app.route("/api/run", methods=["POST"])
def api_run_manual():
    """Dispara análise manual (sem streaming - executa em background)."""
    import threading
    produto = request.json.get("produto", DEFAULT_PRODUCT) if request.json else DEFAULT_PRODUCT

    if analysis_in_progress.get(produto):
        return jsonify({"status": "erro", "mensagem": "Análise já em andamento"}), 409

    thread = threading.Thread(target=run_scheduled_analysis, args=(produto,), daemon=True)
    thread.start()

    return jsonify({
        "status": "iniciado",
        "mensagem": f"Análise de {produto} iniciada em background. Use /api/analysis/stream para análise com streaming.",
        "produto": produto,
    })


@app.route("/api/scheduler/toggle", methods=["POST"])
def api_scheduler_toggle():
    """Liga/desliga o scheduler."""
    if scheduler.running:
        scheduler.pause()
        return jsonify({"status": "pausado", "running": False})
    else:
        scheduler.resume()
        return jsonify({"status": "ativo", "running": True})


# ─────────────────────────────────────────────────────────────
#  SENHA OPCIONAL (APP_PASSWORD) - login uma vez, o app lembra
# ─────────────────────────────────────────────────────────────

ROTAS_LIVRES = {"/healthz", "/login"}


def _senha_app() -> str:
    return os.getenv("APP_PASSWORD", "")


def _marca_da_senha(senha: str) -> str:
    """Guardada no cookie: se a APP_PASSWORD mudar, todos os aparelhos saem."""
    return hmac.new(app.secret_key, b"senha:" + senha.encode(), hashlib.sha256).hexdigest()[:32]


def _senha_confere(digitada: str, senha: str) -> bool:
    return bool(digitada) and hmac.compare_digest(digitada.encode(), senha.encode())


def _destino_seguro(destino: str) -> str:
    """Só volta para uma página deste app (evita redirecionar para outro site)."""
    partes = urlsplit(destino or "")
    if not destino or partes.scheme or partes.netloc or not destino.startswith("/") or destino.startswith("//"):
        return "/"
    return destino


@app.before_request
def require_password():
    """Se APP_PASSWORD estiver definida, exige login. Depois do login, um cookie
    lembra o aparelho por SESSAO_DIAS (padrão 365), renovado a cada uso."""
    senha = _senha_app()
    if not senha or request.path in ROTAS_LIVRES:
        return None
    if session.get("auth") and hmac.compare_digest(session["auth"], _marca_da_senha(senha)):
        return None
    auth = request.authorization  # compatível com scripts que mandam usuário/senha (HTTP Basic)
    if auth and _senha_confere(auth.password or "", senha):
        return None
    session.clear()
    if request.path.startswith("/api/"):
        return jsonify({"erro": "Sua sessão expirou. Entre de novo.", "login": True}), 401
    return redirect(url_for("login", proximo=request.full_path.rstrip("?")))


@app.route("/login", methods=["GET", "POST"])
def login():
    senha = _senha_app()
    proximo = _destino_seguro(request.values.get("proximo", "/"))
    if not senha:
        return redirect(proximo)
    erro = None
    if request.method == "POST":
        if _senha_confere(request.form.get("senha", ""), senha):
            session.clear()
            session.permanent = True
            session["auth"] = _marca_da_senha(senha)
            return redirect(proximo)
        time.sleep(1)  # freia quem tenta adivinhar a senha
        erro = "Senha incorreta. Tente de novo."
    return render_template("login.html", erro=erro, proximo=proximo), (401 if erro else 200)


@app.route("/sair", methods=["POST"])
def sair():
    session.clear()
    return redirect(url_for("login"))


@app.route("/healthz")
def healthz():
    return jsonify({"ok": True})


# ─────────────────────────────────────────────────────────────
#  CARTEIRA CRIPTO
# ─────────────────────────────────────────────────────────────

ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,99}$")
SIMBOLO_RE = re.compile(r"^[A-Z0-9.$-]{1,15}$")


def _limpo(obj):
    """Troca NaN/Infinito por None para o JSON ser válido."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _limpo(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_limpo(v) for v in obj]
    if hasattr(obj, "item"):  # tipos numpy
        return _limpo(obj.item())
    return obj


def _json(obj, status=200):
    return app.response_class(json.dumps(_limpo(obj), ensure_ascii=False), status=status,
                              mimetype="application/json")


def _validar_posicao(dados, parcial=False):
    """Valida e normaliza os campos de uma posição. Devolve (campos, erro)."""
    campos = {}
    if not parcial or "coingecko_id" in dados:
        cid = str(dados.get("coingecko_id") or "").strip().lower()
        if not ID_RE.match(cid):
            return None, "Escolha a moeda pela busca (identificador inválido)."
        campos["coingecko_id"] = cid
    if not parcial or "simbolo" in dados:
        sym = str(dados.get("simbolo") or "").strip().upper()
        if not SIMBOLO_RE.match(sym):
            return None, "Símbolo inválido."
        campos["simbolo"] = sym
    if "nome" in dados:
        campos["nome"] = str(dados.get("nome") or "").strip()[:80]
    if not parcial or "quantidade" in dados:
        try:
            q = float(str(dados.get("quantidade")).replace(",", "."))
        except (TypeError, ValueError):
            return None, "Quantidade precisa ser um número."
        if not math.isfinite(q) or q <= 0:
            return None, "Quantidade precisa ser maior que zero."
        campos["quantidade"] = q
    if "preco_medio" in dados:
        bruto = dados.get("preco_medio")
        if bruto in (None, ""):
            campos["preco_medio"] = None
        else:
            try:
                pm = float(str(bruto).replace(",", "."))
            except (TypeError, ValueError):
                return None, "Preço médio precisa ser um número."
            if not math.isfinite(pm) or pm < 0:
                return None, "Preço médio não pode ser negativo."
            campos["preco_medio"] = pm
    if "observacao" in dados:
        campos["observacao"] = str(dados.get("observacao") or "").strip()[:200]
    return campos, None


def listar_carteira():
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM carteira ORDER BY criado_em").fetchall()
    return [dict(r) for r in rows]


@app.route("/api/carteira", methods=["GET"])
def api_carteira():
    from crypto_engine import analyze_portfolio
    itens = listar_carteira()
    posicoes = [{
        "db_id": r["id"], "id": r["coingecko_id"], "simbolo": r["simbolo"], "nome": r["nome"] or r["simbolo"],
        "quantidade": r["quantidade"], "preco_medio": r["preco_medio"], "observacao": r["observacao"],
    } for r in itens]
    if request.args.get("analise") == "0" or not posicoes:
        from crypto_engine import get_market_overview
        return _json({"linhas": [{"posicao": p} for p in posicoes], "totais": {},
                      "mercado": get_market_overview(), "sem_analise": True})
    return _json(analyze_portfolio(posicoes))


@app.route("/api/carteira", methods=["POST"])
def api_carteira_criar():
    campos, erro = _validar_posicao(request.get_json(silent=True) or {})
    if erro:
        return _json({"erro": erro}, 400)
    agora = datetime.now().isoformat()
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.execute(
            """INSERT INTO carteira (coingecko_id, simbolo, nome, quantidade, preco_medio, observacao,
               criado_em, atualizado_em) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (campos["coingecko_id"], campos["simbolo"], campos.get("nome"), campos["quantidade"],
             campos.get("preco_medio"), campos.get("observacao"), agora, agora),
        )
        conn.commit()
        novo = cur.lastrowid
    return _json({"id": novo, **campos}, 201)


@app.route("/api/carteira/<int:pos_id>", methods=["PUT"])
def api_carteira_editar(pos_id):
    campos, erro = _validar_posicao(request.get_json(silent=True) or {}, parcial=True)
    if erro:
        return _json({"erro": erro}, 400)
    if not campos:
        return _json({"erro": "Nada para atualizar."}, 400)
    campos["atualizado_em"] = datetime.now().isoformat()
    sets = ", ".join(f"{k} = ?" for k in campos)
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.execute(f"UPDATE carteira SET {sets} WHERE id = ?", (*campos.values(), pos_id))
        conn.commit()
    if cur.rowcount == 0:
        return _json({"erro": "Posição não encontrada."}, 404)
    return _json({"id": pos_id, **campos})


@app.route("/api/carteira/<int:pos_id>", methods=["DELETE"])
def api_carteira_excluir(pos_id):
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.execute("DELETE FROM carteira WHERE id = ?", (pos_id,))
        conn.commit()
    if cur.rowcount == 0:
        return _json({"erro": "Posição não encontrada."}, 404)
    return _json({"ok": True})


@app.route("/api/cripto/buscar")
def api_cripto_buscar():
    from crypto_engine import search_assets
    try:
        return _json(search_assets(request.args.get("q", "")))
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Busca falhou: {e}")
        return _json({"erro": "Busca indisponível no momento. Tente de novo em 1 minuto."}, 503)


@app.route("/api/cripto/mercado")
def api_cripto_mercado():
    from crypto_engine import get_market_overview, top_markets
    dados = get_market_overview()
    try:
        dados["top"] = top_markets(20)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Top 20 indisponível: {e}")
        dados["top"] = []
    return _json(dados)


@app.route("/api/cripto/ativo")
def api_cripto_ativo():
    from crypto_engine import analyze_asset, get_market_overview, get_news, get_quotes
    cid = (request.args.get("id") or "").strip().lower()
    sym = (request.args.get("simbolo") or "").strip().upper()
    if not ID_RE.match(cid) or not SIMBOLO_RE.match(sym):
        return _json({"erro": "Ativo inválido."}, 400)
    mercado = get_market_overview()
    try:
        noticias = get_news()
    except Exception:  # noqa: BLE001
        noticias = None
    quote = get_quotes([{"id": cid, "simbolo": sym}]).get(cid)
    try:
        analise = analyze_asset(sym, cid, quote, mercado, noticias, include_series=True)
    except Exception as e:  # noqa: BLE001
        logger.exception(f"Análise de {sym} falhou")
        return _json({"erro": f"Falha ao analisar {sym}: {e}"}, 502)
    if noticias:
        analise["noticias"] = [n for n in noticias["itens"] if sym in n.get("moedas", [])][:12]
    analise["mercado"] = {k: mercado.get(k) for k in ("dominancia_btc", "fear_greed", "usd_brl")}
    return _json(analise, 404 if analise.get("erro") else 200)


@app.route("/api/cripto/noticias")
def api_cripto_noticias():
    from crypto_engine import get_news
    aliases = {r["simbolo"]: [(r["nome"] or "").lower()] for r in listar_carteira() if r.get("nome")}
    try:
        return _json(get_news(aliases))
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Notícias falharam: {e}")
        return _json({"itens": [], "falhas": ["todas"], "erro": "Notícias indisponíveis agora."}, 503)


# ─────────────────────────────────────────────────────────────
#  INICIALIZAÇÃO
# ─────────────────────────────────────────────────────────────

def setup_scheduler():
    """Configura o job de análise diária: Seg-Sex às 09:00 (Brasília)."""
    scheduler.add_job(
        func=run_scheduled_analysis,
        trigger=CronTrigger(
            day_of_week="mon-fri",
            hour=9,
            minute=0,
            timezone="America/Sao_Paulo",
        ),
        id="daily_analysis",
        name=f"Análise Diária - {DEFAULT_PRODUCT}",
        replace_existing=True,
        kwargs={"produto": DEFAULT_PRODUCT},
    )
    scheduler.start()
    logger.info("Scheduler iniciado: análise diária Seg-Sex às 09:00 (Brasília)")


# Cria as tabelas também quando o app sobe pelo gunicorn (Render/Docker)
init_db()

if __name__ == "__main__":
    setup_scheduler()
    logger.info(f"Market Analyzer iniciando na porta {PORT}")
    logger.info(f"Acesse: http://localhost:{PORT}")
    app.run(host="0.0.0.0", port=PORT, debug=False, use_reloader=False)
