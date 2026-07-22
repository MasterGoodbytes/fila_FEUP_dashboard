from flask import Flask, request, jsonify, render_template
from pathlib import Path
import json
import os
from datetime import datetime
import sys

app = Flask(__name__)

# Temporary demonstration values shown by the dashboard.
SIMULATION_MODE = False
SIMULATION_PEOPLE_COUNT = 12
SIMULATION_WAIT_TIME_MINUTES = 6

# Arquivo de log
LOG_FILE = Path(__file__).resolve().parent / "data" / "server.log"

def log_event(message: str):
    """Registra eventos em arquivo e console"""
    timestamp = datetime.utcnow().isoformat() + "Z"
    log_msg = f"[{timestamp}] {message}"
    print(log_msg, file=sys.stderr)  # stderr para garantir que aparece
    try:
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(log_msg + "\n")
    except Exception as e:
        print(f"Erro ao escrever log: {e}", file=sys.stderr)

# Desabilitar cache para APIs
@app.after_request
def add_cache_headers(response):
    if request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)
CSV_DIR = DATA_DIR / "csv"
CSV_DIR.mkdir(exist_ok=True)

LATEST_FILE = DATA_DIR / "latest.json"
HISTORY_FILE = DATA_DIR / "history.jsonl"


def save_latest(state: dict) -> None:
    try:
        temp_file = LATEST_FILE.with_suffix(".tmp")
        log_event(f"save_latest: Escrevendo para {temp_file}")
        temp_file.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        log_event(f"save_latest: Arquivo temp escrito")
        temp_file.replace(LATEST_FILE)
        log_event(f"save_latest: Arquivo movido para {LATEST_FILE}")
    except Exception as e:
        log_event(f"save_latest ERRO: {e}")
        raise


def append_history(state: dict) -> None:
    try:
        with HISTORY_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(state, ensure_ascii=False) + "\n")
        log_event(f"append_history: Adicionado à {HISTORY_FILE}")
    except Exception as e:
        log_event(f"append_history ERRO: {e}")
        raise


def load_history(limit: int | None = None) -> list[dict]:
    if not HISTORY_FILE.exists():
        return []

    try:
        lines = HISTORY_FILE.read_text(encoding="utf-8").splitlines()
    except Exception:
        return []

    if limit is not None:
        lines = lines[-limit:]

    history = []
    for line in lines:
        if not line.strip():
            continue
        try:
            history.append(json.loads(line))
        except Exception:
            continue
    return history


@app.route("/", methods=["GET"])
def dashboard():
    return render_template("index.html")


@app.route("/api/queue", methods=["POST"])
def receive_queue():
    try:
        payload = request.get_json(force=True)
        log_event(f"POST recebido. Payload keys: {list(payload.keys())}")
    except Exception as e:
        log_event(f"POST ERRO ao parsear JSON: {e}")
        return jsonify({"ok": False, "error": "invalid_json"}), 400

    required_fields = ["seq", "timestamp", "total_count", "estimated_wait_time", "status"]
    missing = [field for field in required_fields if field not in payload]
    if missing:
        log_event(f"POST ERRO: Campos faltando: {missing}")
        return jsonify({"ok": False, "error": "missing_fields", "fields": missing}), 400

    state = {
        "seq": payload["seq"],
        "timestamp": payload["timestamp"],
        "total_count": payload["total_count"],
        "estimated_wait_time": payload["estimated_wait_time"],
        "status": payload["status"],
        "message": payload.get("message"),
        "camera1_count": payload.get("camera1_count"),
        "camera2_count": payload.get("camera2_count"),
        "processed_at": datetime.utcnow().isoformat() + "Z",
    }

    log_event(f"POST: Salvando estado. Seq: {payload['seq']}, Total: {payload['total_count']}, Status: {payload['status']}")
    
    try:
        save_latest(state)
    except Exception as e:
        log_event(f"POST ERRO ao salvar: {e}")
    
    try:
        append_history(state)
    except Exception as e:
        log_event(f"POST ERRO ao adicionar histórico: {e}")

    return jsonify({"ok": True}), 200


@app.route("/api/queue/latest", methods=["GET"])
def get_latest():
    """Retorna os dados mais recentes salvos em latest.json"""
    if SIMULATION_MODE:
        return jsonify({
            "seq": "simulation",
            "timestamp": datetime.utcnow().isoformat() + "Z",
            "total_count": SIMULATION_PEOPLE_COUNT,
            "estimated_wait_time": SIMULATION_WAIT_TIME_MINUTES,
            "status": "active",
            "message": None,
            "processed_at": datetime.utcnow().isoformat() + "Z",
        }), 200

    default_state = {
        "seq": None,
        "timestamp": None,
        "total_count": None,
        "estimated_wait_time": None,
        "status": "no_data",
        "message": None,
        "processed_at": None,
    }
    
    if not LATEST_FILE.exists():
        return jsonify(default_state), 200
    
    try:
        data = json.loads(LATEST_FILE.read_text(encoding="utf-8"))
        return jsonify(data), 200
    except Exception as e:
        print(f"Erro ao carregar latest.json: {e}")
        return jsonify(default_state), 200


@app.route("/api/debug", methods=["GET"])
def debug_info():
    """Endpoint de debug para verificar estado do servidor"""
    latest = {}
    if LATEST_FILE.exists():
        try:
            latest = json.loads(LATEST_FILE.read_text(encoding="utf-8"))
        except Exception as e:
            latest = {"error": str(e)}
    
    history = load_history(limit=5)
    
    return jsonify({
        "latest_file_exists": LATEST_FILE.exists(),
        "history_file_exists": HISTORY_FILE.exists(),
        "latest_state": latest,
        "last_5_records": history,
    }), 200


@app.route("/api/logs", methods=["GET", "POST"])
def get_logs():
    limit_param = request.args.get("limit")
    if request.method == "POST":
        payload = request.get_json(silent=True) or {}
        if "limit" in payload and not limit_param:
            limit_param = payload.get("limit")

        if "csv" in payload:
            log_type = (payload.get("log_type") or "unknown").strip()
            month = (payload.get("month") or "unknown").strip()
            csv_text = payload.get("csv")
            if not isinstance(csv_text, str):
                return jsonify({"ok": False, "error": "csv_must_be_string"}), 400

            safe_log_type = "".join(ch for ch in log_type if ch.isalnum() or ch in ("-", "_")) or "unknown"
            safe_month = "".join(ch for ch in month if ch.isalnum() or ch in ("-", "_")) or "unknown"

            target_dir = CSV_DIR / safe_log_type
            target_dir.mkdir(parents=True, exist_ok=True)

            filename = f"{safe_log_type}_{safe_month}_{datetime.utcnow().strftime('%Y%m%dT%H%M%SZ')}.csv"
            file_path = target_dir / filename
            file_path.write_text(csv_text, encoding="utf-8")

            return jsonify({"ok": True, "saved_to": str(file_path.relative_to(BASE_DIR))}), 200
    limit = None
    if limit_param:
        try:
            limit = max(1, min(int(limit_param), 1000))
        except Exception:
            return jsonify({"ok": False, "error": "invalid_limit"}), 400

    history = load_history(limit=limit)
    return jsonify({"ok": True, "count": len(history), "logs": history}), 200


if __name__ == "__main__":
    debug_enabled = os.environ.get("APP_DEBUG", "").lower() in {"1", "true", "yes", "on"}
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, debug=debug_enabled)
