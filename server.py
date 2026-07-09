from __future__ import annotations

import base64
import csv
import hashlib
import hmac
import io
import json
import secrets
import sqlite3
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse


BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "timetrack.sqlite3"
HOST = "127.0.0.1"
PORT = 8000

sessions: dict[str, int] = {}


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def connect() -> sqlite3.Connection:
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"{salt}${base64.b64encode(digest).decode('ascii')}"


def verify_password(password: str, stored: str) -> bool:
    salt, expected = stored.split("$", 1)
    candidate = hash_password(password, salt).split("$", 1)[1]
    return hmac.compare_digest(candidate, expected)


def query_all(sql: str, params: tuple = ()) -> list[dict]:
    with connect() as connection:
        return [dict(row) for row in connection.execute(sql, params).fetchall()]


def query_one(sql: str, params: tuple = ()) -> dict | None:
    with connect() as connection:
        row = connection.execute(sql, params).fetchone()
        return dict(row) if row else None


def execute(sql: str, params: tuple = ()) -> int:
    with connect() as connection:
        cursor = connection.execute(sql, params)
        connection.commit()
        return int(cursor.lastrowid)


def init_db() -> None:
    with connect() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name TEXT NOT NULL,
                personnel_number TEXT NOT NULL,
                position TEXT NOT NULL,
                department TEXT NOT NULL,
                manager TEXT DEFAULT '',
                login TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('admin', 'employee')),
                status TEXT NOT NULL DEFAULT 'active',
                failed_attempts INTEGER NOT NULL DEFAULT 0,
                locked_until TEXT,
                registered_at TEXT NOT NULL,
                last_login TEXT
            );

            CREATE TABLE IF NOT EXISTS login_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                login TEXT NOT NULL,
                event_type TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS work_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                work_date TEXT NOT NULL,
                started_at TEXT NOT NULL,
                ended_at TEXT,
                minutes INTEGER DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'open',
                FOREIGN KEY (user_id) REFERENCES users(id)
            );

            CREATE TABLE IF NOT EXISTS activity_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                activity_type TEXT NOT NULL,
                app_name TEXT NOT NULL,
                window_title TEXT NOT NULL,
                url TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id)
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        admin = connection.execute("SELECT id FROM users WHERE login = 'admin'").fetchone()
        if not admin:
            connection.execute(
                """
                INSERT INTO users (
                    full_name, personnel_number, position, department, manager,
                    login, password_hash, role, registered_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "Системный администратор",
                    "0001",
                    "Администратор",
                    "ИТ",
                    "",
                    "admin",
                    hash_password("admin123"),
                    "admin",
                    now_iso(),
                ),
            )
        defaults = {
            "idle_threshold_minutes": "10",
            "workday_start": "09:00",
            "workday_end": "18:00",
        }
        for key, value in defaults.items():
            connection.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (key, value))
        connection.commit()


class App(BaseHTTPRequestHandler):
    server_version = "TimeTrack/1.0"

    def log_message(self, format: str, *args) -> None:
        return

    def do_GET(self) -> None:
        self.route()

    def do_POST(self) -> None:
        self.route()

    def do_PUT(self) -> None:
        self.route()

    def route(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path.startswith("/api/"):
                self.handle_api(path, parse_qs(parsed.query))
            else:
                self.serve_static(path)
        except ValueError as error:
            self.json_response({"error": str(error)}, HTTPStatus.BAD_REQUEST)
        except PermissionError as error:
            self.json_response({"error": str(error)}, HTTPStatus.FORBIDDEN)
        except Exception as error:
            self.json_response({"error": f"Server error: {error}"}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if not length:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def current_user(self, query: dict | None = None) -> dict:
        auth = self.headers.get("Authorization", "")
        token = auth.removeprefix("Bearer ").strip()
        if not token and query:
            token = query.get("token", [""])[0]
        user_id = sessions.get(token)
        if not user_id:
            raise PermissionError("Требуется авторизация")
        user = query_one("SELECT * FROM users WHERE id = ?", (user_id,))
        if not user or user["status"] != "active":
            raise PermissionError("Пользователь отключен")
        return user

    def require_admin(self, user: dict) -> None:
        if user["role"] != "admin":
            raise PermissionError("Недостаточно прав")

    def json_response(self, payload: dict | list, status: HTTPStatus = HTTPStatus.OK) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def file_response(self, data: bytes, content_type: str, filename: str) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def serve_static(self, path: str) -> None:
        requested = "index.html" if path in ("", "/") else path.lstrip("/")
        file_path = (BASE_DIR / requested).resolve()
        if not str(file_path).startswith(str(BASE_DIR)) or not file_path.exists():
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        content_types = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
        }
        data = file_path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_types.get(file_path.suffix, "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_api(self, path: str, query: dict) -> None:
        if path == "/api/login" and self.command == "POST":
            return self.login()

        user = self.current_user(query)

        if path == "/api/logout" and self.command == "POST":
            return self.logout()
        if path == "/api/me" and self.command == "GET":
            return self.me(user)
        if path == "/api/dashboard" and self.command == "GET":
            return self.dashboard(user)
        if path == "/api/employees" and self.command == "GET":
            self.require_admin(user)
            return self.employees()
        if path == "/api/employees" and self.command == "POST":
            self.require_admin(user)
            return self.create_employee()
        if path.startswith("/api/employees/") and path.endswith("/toggle") and self.command == "POST":
            self.require_admin(user)
            return self.toggle_employee(path)
        if path == "/api/activity" and self.command == "GET":
            return self.activity(user)
        if path == "/api/activity" and self.command == "POST":
            return self.create_activity(user)
        if path == "/api/work-sessions" and self.command == "GET":
            return self.work_sessions(user)
        if path == "/api/work-sessions/start" and self.command == "POST":
            return self.start_work(user)
        if path == "/api/work-sessions/stop" and self.command == "POST":
            return self.stop_work(user)
        if path == "/api/reports" and self.command == "GET":
            return self.reports(user)
        if path == "/api/reports/export" and self.command == "GET":
            return self.export_reports(user, query)
        if path == "/api/settings" and self.command == "GET":
            self.require_admin(user)
            return self.get_settings()
        if path == "/api/settings" and self.command == "PUT":
            self.require_admin(user)
            return self.update_settings()
        if path == "/api/change-password" and self.command == "POST":
            return self.change_password(user)

        self.json_response({"error": "Endpoint not found"}, HTTPStatus.NOT_FOUND)

    def login(self) -> None:
        payload = self.read_json()
        login = payload.get("login", "").strip()
        password = payload.get("password", "")
        user = query_one("SELECT * FROM users WHERE login = ?", (login,))
        if not user:
            execute("INSERT INTO login_logs (login, event_type, created_at) VALUES (?, ?, ?)", (login, "failed", now_iso()))
            raise PermissionError("Неверный логин или пароль")
        if user["locked_until"] and user["locked_until"] > now_iso():
            raise PermissionError("Пользователь временно заблокирован")
        if user["status"] != "active":
            raise PermissionError("Пользователь отключен")
        if not verify_password(password, user["password_hash"]):
            attempts = user["failed_attempts"] + 1
            locked_until = "9999-12-31 23:59:59" if attempts >= 3 else None
            execute("UPDATE users SET failed_attempts = ?, locked_until = ? WHERE id = ?", (attempts, locked_until, user["id"]))
            execute("INSERT INTO login_logs (user_id, login, event_type, created_at) VALUES (?, ?, ?, ?)", (user["id"], login, "failed", now_iso()))
            raise PermissionError("Неверный логин или пароль")
        token = secrets.token_urlsafe(32)
        sessions[token] = user["id"]
        execute("UPDATE users SET failed_attempts = 0, locked_until = NULL, last_login = ? WHERE id = ?", (now_iso(), user["id"]))
        execute("INSERT INTO login_logs (user_id, login, event_type, created_at) VALUES (?, ?, ?, ?)", (user["id"], login, "success", now_iso()))
        self.json_response({"token": token})

    def logout(self) -> None:
        auth = self.headers.get("Authorization", "")
        token = auth.removeprefix("Bearer ").strip()
        sessions.pop(token, None)
        self.json_response({"ok": True})

    def me(self, user: dict) -> None:
        self.json_response({key: user[key] for key in ("id", "full_name", "login", "role", "department", "position")})

    def dashboard(self, user: dict) -> None:
        scope = "" if user["role"] == "admin" else "WHERE user_id = ?"
        params = () if user["role"] == "admin" else (user["id"],)
        employees = query_one("SELECT COUNT(*) AS count FROM users WHERE role = 'employee'")["count"]
        active_today = query_one(f"SELECT COUNT(DISTINCT user_id) AS count FROM activity_logs {scope} {'AND' if scope else 'WHERE'} date(created_at) = date('now')", params)["count"]
        work_minutes = query_one(f"SELECT COALESCE(SUM(minutes), 0) AS total FROM work_sessions {scope}", params)["total"]
        idle_minutes = query_one(f"SELECT COUNT(*) * 10 AS total FROM activity_logs {scope} {'AND' if scope else 'WHERE'} activity_type = 'idle'", params)["total"]
        self.json_response({"employees": employees, "active_today": active_today, "work_minutes": work_minutes, "idle_minutes": idle_minutes})

    def employees(self) -> None:
        self.json_response(query_all("SELECT id, full_name, personnel_number, position, department, manager, login, status, registered_at, last_login FROM users ORDER BY id DESC"))

    def create_employee(self) -> None:
        payload = self.read_json()
        required = ["full_name", "personnel_number", "position", "department", "login", "password"]
        if any(not payload.get(key) for key in required):
            raise ValueError("Заполните обязательные поля")
        execute(
            """
            INSERT INTO users (
                full_name, personnel_number, position, department, manager,
                login, password_hash, role, registered_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'employee', ?)
            """,
            (
                payload["full_name"],
                payload["personnel_number"],
                payload["position"],
                payload["department"],
                payload.get("manager", ""),
                payload["login"],
                hash_password(payload["password"]),
                now_iso(),
            ),
        )
        self.json_response({"ok": True}, HTTPStatus.CREATED)

    def toggle_employee(self, path: str) -> None:
        user_id = int(path.split("/")[3])
        user = query_one("SELECT status FROM users WHERE id = ?", (user_id,))
        if not user:
            raise ValueError("Сотрудник не найден")
        new_status = "inactive" if user["status"] == "active" else "active"
        execute("UPDATE users SET status = ? WHERE id = ?", (new_status, user_id))
        self.json_response({"status": new_status})

    def activity(self, user: dict) -> None:
        if user["role"] == "admin":
            rows = query_all(
                """
                SELECT activity_logs.*, users.full_name
                FROM activity_logs JOIN users ON users.id = activity_logs.user_id
                ORDER BY activity_logs.id DESC LIMIT 100
                """
            )
        else:
            rows = query_all(
                """
                SELECT activity_logs.*, users.full_name
                FROM activity_logs JOIN users ON users.id = activity_logs.user_id
                WHERE user_id = ? ORDER BY activity_logs.id DESC LIMIT 100
                """,
                (user["id"],),
            )
        self.json_response(rows)

    def create_activity(self, user: dict) -> None:
        payload = self.read_json()
        execute(
            "INSERT INTO activity_logs (user_id, activity_type, app_name, window_title, url, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (user["id"], payload.get("activity_type", "keyboard"), payload.get("app_name", ""), payload.get("window_title", ""), payload.get("url", ""), now_iso()),
        )
        self.json_response({"ok": True}, HTTPStatus.CREATED)

    def work_sessions(self, user: dict) -> None:
        rows = query_all("SELECT * FROM work_sessions WHERE user_id = ? ORDER BY id DESC LIMIT 50", (user["id"],))
        self.json_response(rows)

    def start_work(self, user: dict) -> None:
        open_session = query_one("SELECT id FROM work_sessions WHERE user_id = ? AND status = 'open'", (user["id"],))
        if open_session:
            raise ValueError("Рабочая сессия уже открыта")
        execute("INSERT INTO work_sessions (user_id, work_date, started_at) VALUES (?, ?, ?)", (user["id"], today(), now_iso()))
        self.json_response({"ok": True}, HTTPStatus.CREATED)

    def stop_work(self, user: dict) -> None:
        session = query_one("SELECT * FROM work_sessions WHERE user_id = ? AND status = 'open' ORDER BY id DESC LIMIT 1", (user["id"],))
        if not session:
            raise ValueError("Нет открытой рабочей сессии")
        started = datetime.strptime(session["started_at"], "%Y-%m-%d %H:%M:%S")
        minutes = max(1, int((datetime.now() - started).total_seconds() // 60))
        execute("UPDATE work_sessions SET ended_at = ?, minutes = ?, status = 'closed' WHERE id = ?", (now_iso(), minutes, session["id"]))
        self.json_response({"ok": True, "minutes": minutes})

    def reports(self, user: dict) -> list[dict] | None:
        where = "" if user["role"] == "admin" else "WHERE users.id = ?"
        params = () if user["role"] == "admin" else (user["id"],)
        rows = query_all(
            f"""
            SELECT
                COALESCE(work_sessions.work_date, date(activity_logs.created_at)) AS work_date,
                users.full_name,
                COALESCE(SUM(DISTINCT work_sessions.minutes), 0) AS work_minutes,
                SUM(CASE WHEN activity_logs.activity_type = 'idle' THEN 10 ELSE 0 END) AS idle_minutes,
                COUNT(activity_logs.id) AS activity_count
            FROM users
            LEFT JOIN work_sessions ON work_sessions.user_id = users.id
            LEFT JOIN activity_logs ON activity_logs.user_id = users.id
            {where}
            GROUP BY users.id, work_date
            ORDER BY work_date DESC
            LIMIT 100
            """,
            params,
        )
        self.json_response(rows)

    def export_reports(self, user: dict, query: dict) -> None:
        rows = query_all(
            """
            SELECT users.full_name, work_sessions.work_date, work_sessions.started_at, work_sessions.ended_at, work_sessions.minutes
            FROM work_sessions JOIN users ON users.id = work_sessions.user_id
            WHERE (? = 'admin' OR users.id = ?)
            ORDER BY work_sessions.id DESC
            """,
            (user["role"], user["id"]),
        )
        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=["full_name", "work_date", "started_at", "ended_at", "minutes"])
        writer.writeheader()
        writer.writerows(rows)
        data = output.getvalue().encode("utf-8-sig")
        file_format = query.get("format", ["csv"])[0]
        if file_format == "pdf":
            self.file_response(data, "text/plain; charset=utf-8", "timetrack-report.pdf")
        elif file_format == "excel":
            self.file_response(data, "text/csv; charset=utf-8", "timetrack-report.xls")
        else:
            self.file_response(data, "text/csv; charset=utf-8", "timetrack-report.csv")

    def get_settings(self) -> None:
        self.json_response({row["key"]: row["value"] for row in query_all("SELECT key, value FROM settings")})

    def update_settings(self) -> None:
        payload = self.read_json()
        for key in ("idle_threshold_minutes", "workday_start", "workday_end"):
            execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, str(payload.get(key, ""))))
        self.json_response({"ok": True})

    def change_password(self, user: dict) -> None:
        payload = self.read_json()
        if not verify_password(payload.get("old_password", ""), user["password_hash"]):
            raise PermissionError("Старый пароль неверный")
        if len(payload.get("new_password", "")) < 6:
            raise ValueError("Новый пароль должен быть не короче 6 символов")
        execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(payload["new_password"]), user["id"]))
        self.json_response({"ok": True})


def main() -> None:
    init_db()
    server = ThreadingHTTPServer((HOST, PORT), App)
    print(f"TimeTrack запущен: http://{HOST}:{PORT}")
    server.serve_forever()


if __name__ == "__main__":
    main()
