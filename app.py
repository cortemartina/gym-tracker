import os
import json
from flask import Flask, render_template, request, jsonify, redirect, url_for, session
import gspread
import hmac
from datetime import date, timedelta

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "dev-secret-key-cambiar-en-produccion")
app.config.update(
    PERMANENT_SESSION_LIFETIME=timedelta(days=90),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=bool(os.environ.get("RENDER_EXTERNAL_HOSTNAME")),
)

SPREADSHEET_NAME = "Gym Tracker"
SERVICE_ACCOUNT_FILE = "credentials.json"


# ── AUTH HELPERS ───────────────────────────────────────────────────────────────

def get_gspread_client():
    service_account_json = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
    if service_account_json:
        return gspread.service_account_from_dict(json.loads(service_account_json))
    return gspread.service_account(filename=SERVICE_ACCOUNT_FILE)

def get_sheet(sheet_name):
    client = get_gspread_client()
    spreadsheet_id = os.environ.get("SPREADSHEET_ID")
    spreadsheet = client.open_by_key(spreadsheet_id) if spreadsheet_id else client.open(SPREADSHEET_NAME)
    try:
        return spreadsheet.worksheet(sheet_name)
    except gspread.WorksheetNotFound:
        return spreadsheet.add_worksheet(title=sheet_name, rows=500, cols=20)

def is_logged_in():
    return session.get("authenticated") is True


# ── AUTH ROUTES ────────────────────────────────────────────────────────────────

@app.route("/login", methods=["GET", "POST"])
def login():
    if is_logged_in():
        return redirect(url_for("index"))

    error = None
    if request.method == "POST":
        configured_code = os.environ.get("APP_ACCESS_CODE", "")
        submitted_code = request.form.get("access_code", "")
        if not configured_code:
            error = "Falta configurar el código de acceso de la aplicación."
        elif hmac.compare_digest(submitted_code, configured_code):
            session.clear()
            session.permanent = True
            session["authenticated"] = True
            return redirect(url_for("index"))
        else:
            error = "El código de acceso no es correcto."

    return render_template("index.html", logged_in=False, login_error=error)

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))


# ── TEMPLATES ──────────────────────────────────────────────────────────────────

@app.route("/api/templates", methods=["GET"])
def get_templates():
    if not is_logged_in():
        return jsonify({"ok": False, "error": "no_auth"}), 401
    try:
        sheet = get_sheet("Templates")
        records = sheet.get_all_records()
        templates = {}
        for row in records:
            day = str(row.get("dia"))
            if day not in templates:
                templates[day] = {"activacion": [], "bloques": {"A": [], "B": [], "C": [], "D": []}}
            section = row.get("seccion")
            exercise = {
                "nombre": row.get("ejercicio"),
                "sets": row.get("sets"),
                "reps": row.get("reps")
            }
            if section == "activacion":
                templates[day]["activacion"].append(exercise)
            elif section in templates[day]["bloques"]:
                templates[day]["bloques"][section].append(exercise)
        return jsonify({"ok": True, "templates": templates})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/templates", methods=["POST"])
def save_templates():
    if not is_logged_in():
        return jsonify({"ok": False, "error": "no_auth"}), 401
    try:
        data = request.json
        sheet = get_sheet("Templates")
        all_records = sheet.get_all_values()

        # Borrar filas del día que se actualiza
        rows_to_delete = []
        for i, row in enumerate(all_records[1:], start=2):
            if row and str(row[0]) == str(data["dia"]):
                rows_to_delete.append(i)
        for row_idx in reversed(rows_to_delete):
            sheet.delete_rows(row_idx)

        # Asegurar header
        all_records = sheet.get_all_values()
        if not all_records or all_records[0] != ["dia", "seccion", "ejercicio", "sets", "reps"]:
            sheet.clear()
            sheet.append_row(["dia", "seccion", "ejercicio", "sets", "reps"])
        rows_to_insert = []
        for ex in data.get("activacion", []):
            sheet.append_row([data["dia"], "activacion", ex["nombre"], ex["sets"], ex["reps"]])
            rows_to_insert.append([str(date.today()), data["dia"], "activacion", ex["nombre"], ex["sets"], ex["reps"]])
        for bloque, ejercicios in data.get("bloques", {}).items():
            for ex in ejercicios:
                sheet.append_row([data["dia"], bloque, ex["nombre"], ex["sets"], ex["reps"]])
                rows_to_insert.append([str(date.today()), data["dia"], bloque, ex["nombre"], ex["sets"], ex["reps"]])

        history_sheet = get_sheet("Templates_history")
        all_values = history_sheet.get_all_values()
        if not all_values or all_values[0] != ["fecha", "dia", "seccion", "ejercicio", "sets", "reps"]:
            history_sheet.clear()
            history_sheet.append_row(["fecha", "dia", "seccion", "ejercicio", "sets", "reps"])
        for row in rows_to_insert:
            history_sheet.append_row(row)

        return jsonify({"ok": True})
        
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


# ── LOG ────────────────────────────────────────────────────────────────────────

@app.route("/api/log", methods=["POST"])
def save_log():
    if not is_logged_in():
        return jsonify({"ok": False, "error": "no_auth"}), 401
    try:
        data = request.json
        sheet = get_sheet("Log")
        all_values = sheet.get_all_values()
        header = ["session_id", "fecha", "semana", "dia", "seccion", "ejercicio", "sets", "reps", "peso", "comentario"]
        if not all_values:
            sheet.append_row(header)
        elif all_values[0] != header:
            sheet.update(range_name="A1", values=[header])
        for row in data["rows"]:
            sheet.append_row([
                data["session_id"], data["fecha"], data["semana"], data["dia"],
                row["seccion"], row["ejercicio"], row["sets"], row["reps"], row["peso"],
                row.get("comentario", "")
            ])
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/log", methods=["GET"])
def get_log():
    if not is_logged_in():
        return jsonify({"ok": False, "error": "no_auth"}), 401
    try:
        sheet = get_sheet("Log")
        records = sheet.get_all_records()
        return jsonify({"ok": True, "log": records})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/log/<session_id>", methods=["PUT"])
def update_log(session_id):
    if not is_logged_in():
        return jsonify({"ok": False, "error": "no_auth"}), 401
    try:
        data = request.json
        sheet = get_sheet("Log")
        all_values = sheet.get_all_values()
        header = all_values[0]
        sid_col = header.index("session_id")
        ej_col = header.index("ejercicio")
        sec_col = header.index("seccion")
        peso_col = header.index("peso")
        updated = False
        for i, row in enumerate(all_values[1:], start=2):
            if row[sid_col] == session_id and row[ej_col] == data["ejercicio"] and row[sec_col] == data["seccion"]:
                sheet.update_cell(i, peso_col + 1, data["peso"])
                updated = True
        return jsonify({"ok": updated})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/log/last/<int:dia>", methods=["GET"])
def get_last_log(dia):
    if not is_logged_in():
        return jsonify({"ok": False, "error": "no_auth"}), 401
    try:
        sheet = get_sheet("Log")
        records = sheet.get_all_records()
        last = {}
        for row in records:
            if str(row.get("dia")) == str(dia):
                key = f"{row['seccion']}-{row['ejercicio']}"
                last[key] = {
                    "peso": row.get("peso", ""),
                    "comentario": row.get("comentario", "")
                }
        return jsonify({"ok": True, "last": last})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500
    
@app.route("/api/log/last", methods=["GET"])
def get_all_last_logs():
    if not is_logged_in():
        return jsonify({"ok": False, "error": "no_auth"}), 401
    try:
        sheet = get_sheet("Log")
        records = sheet.get_all_records()
        last = {}
        for row in records:
            dia = str(row.get("dia"))
            if dia not in last:
                last[dia] = {}
            key = f"{row['seccion']}-{row['ejercicio']}"
            last[dia][key] = {
                "peso": row.get("peso", ""),
                "comentario": row.get("comentario", "")
            }
        return jsonify({"ok": True, "last": last})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500
    
# ── MÁXIMOS ────────────────────────────────────────────────────────────────────

MAXIMOS_HEADER = ["ejercicio", "fecha", "maximo", "tm"]
TRAINING_MAX_HEADER = ["ejercicio", "fecha", "tm"]

def normalize_legacy_tm(value):
    """Corrige los TM que Sheets interpretó sin separador decimal."""
    try:
        number = float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return value
    while number >= 250:
        number /= 10
    return f"{number:g}"

@app.route("/api/maximos", methods=["GET"])
def get_maximos():
    if not is_logged_in():
        return jsonify({"ok": False, "error": "no_auth"}), 401
    try:
        sheet = get_sheet("Máximos")
        records = sheet.get_all_records()
        # Conserva visibles los TM cargados con la versión anterior de la app.
        legacy_sheet = get_sheet("Training Max")
        for row in legacy_sheet.get_all_records():
            records.append({
                "ejercicio": row.get("ejercicio", ""),
                "fecha": row.get("fecha", ""),
                "maximo": "",
                "tm": normalize_legacy_tm(row.get("tm", "")),
            })
        return jsonify({"ok": True, "maximos": records})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/maximos", methods=["POST"])
def save_maximo():
    if not is_logged_in():
        return jsonify({"ok": False, "error": "no_auth"}), 401
    try:
        data = request.get_json(silent=True) or {}
        ejercicio = str(data.get("ejercicio", "")).strip()
        fecha = str(data.get("fecha", "")).strip()
        maximo = str(data.get("maximo", "")).strip().replace(",", ".")
        tm = str(data.get("tm", "")).strip().replace(",", ".")
        if not ejercicio or not fecha:
            return jsonify({"ok": False, "error": "Faltan el ejercicio o la fecha."}), 400
        if not maximo and not tm:
            return jsonify({"ok": False, "error": "Ingresá el máximo, el TM o ambos."}), 400
        for label, value in (("máximo", maximo), ("TM", tm)):
            if value:
                try:
                    if float(value) <= 0:
                        raise ValueError
                except ValueError:
                    return jsonify({"ok": False, "error": f"El {label} debe ser un número mayor que cero."}), 400
        sheet = get_sheet("Máximos")
        all_values = sheet.get_all_values()
        if not all_values:
            sheet.append_row(MAXIMOS_HEADER)
        elif all_values[0] != MAXIMOS_HEADER:
            sheet.update(range_name="A1", values=[MAXIMOS_HEADER])
        sheet.append_row([ejercicio, fecha, maximo, tm])
        return jsonify({"ok": True, "registro": {
            "ejercicio": ejercicio, "fecha": fecha, "maximo": maximo, "tm": tm
        }})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500    

# ── TRAINING MAX ───────────────────────────────────────────────────────────────

@app.route("/api/training-max", methods=["GET"])
def get_training_max():
    if not is_logged_in():
        return jsonify({"ok": False, "error": "no_auth"}), 401
    try:
        sheet = get_sheet("Training Max")
        records = sheet.get_all_records()
        return jsonify({"ok": True, "training_max": records})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

@app.route("/api/training-max", methods=["POST"])
def save_training_max():
    if not is_logged_in():
        return jsonify({"ok": False, "error": "no_auth"}), 401
    try:
        data = request.get_json(silent=True) or {}
        ejercicio = str(data.get("ejercicio", "")).strip()
        fecha = str(data.get("fecha", "")).strip()
        tm_raw = str(data.get("tm", "")).strip().replace(",", ".")
        if not ejercicio or not fecha:
            return jsonify({"ok": False, "error": "Faltan el ejercicio o la fecha."}), 400
        try:
            tm = float(tm_raw)
        except ValueError:
            return jsonify({"ok": False, "error": "El TM debe ser un número."}), 400
        if tm <= 0:
            return jsonify({"ok": False, "error": "El TM debe ser mayor que cero."}), 400

        sheet = get_sheet("Training Max")
        all_values = sheet.get_all_values()
        if not all_values:
            sheet.append_row(TRAINING_MAX_HEADER)
        elif all_values[0] != TRAINING_MAX_HEADER:
            sheet.update(range_name="A1", values=[TRAINING_MAX_HEADER])
        sheet.append_row([ejercicio, fecha, tm])
        return jsonify({"ok": True, "training_max": {
            "ejercicio": ejercicio, "fecha": fecha, "tm": tm
        }})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500

# ── MAIN ───────────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html", logged_in=is_logged_in())

if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5000)
