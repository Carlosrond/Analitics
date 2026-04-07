"""
Market Analyzer - Flask Web Application
Análise diária de Café Conilon 7/8, Bitcoin e Altcoins com Claude AI
"""

import os
import json
import sqlite3
import logging
from datetime import datetime
from flask import Flask, render_template, jsonify, request, Response, stream_with_context
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"), override=True)

logging.basicConfig(
    level=getattr(logging, os.getenv("LOG_LEVEL", "INFO")),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

app = Flask(__name__)
app.config["SECRET_KEY"] = os.urandom(24)

DB_PATH = os.path.join(os.path.dirname(__file__), "market_analysis.db")
PORT = int(os.getenv("PORT", 5001))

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
    return render_template("index.html", products=PRODUCTS)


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


if __name__ == "__main__":
    init_db()
    setup_scheduler()
    logger.info(f"Market Analyzer iniciando na porta {PORT}")
    logger.info(f"Acesse: http://localhost:{PORT}")
    app.run(host="0.0.0.0", port=PORT, debug=False, use_reloader=False)
