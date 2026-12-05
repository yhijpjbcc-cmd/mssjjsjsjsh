import os
import json
import subprocess
import re
from urllib.parse import quote, unquote, urljoin, urlparse
from html.parser import HTMLParser
import sys
import hashlib
import secrets
import time
import threading
import requests
import shutil
import zipfile
import signal
import psutil
import socket
import tempfile
import ast
import unicodedata
import stat
from datetime import datetime, timedelta
from flask import Flask, send_from_directory, send_file, request, jsonify, session, redirect, make_response
from werkzeug.middleware.proxy_fix import ProxyFix
from website_runtime_engine import analyze_website_project, install_extra_runtime, extra_start_command

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# التخزين الدائم: نستخدم مسار Railway Volume إذا كان موجوداً.
# مهم: لا نستخدم db.json الموجود داخل المشروع كمصدر لبيانات المستخدمين.
DATA_DIR = (os.environ.get("MAZAGI_DATA_DIR") or
            os.environ.get("RAILWAY_VOLUME_MOUNT_PATH") or
            "/data")
try:
    os.makedirs(DATA_DIR, exist_ok=True)
except Exception:
    DATA_DIR = BASE_DIR
USERS_DIR = os.path.join(DATA_DIR, "USERS")
os.makedirs(USERS_DIR, exist_ok=True)

# مجلد PHP
PHP_DIR = os.path.join(DATA_DIR, "php_files")
os.makedirs(PHP_DIR, exist_ok=True)

app = Flask(__name__, static_folder=BASE_DIR)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
# Keep the hosting platform session separate from cookies used by customer websites.
app.secret_key = os.environ.get("MAZAGI_SECRET_KEY") or "MERO_HOST_STABLE_SECRET_2026_XK9"
app.config["SESSION_COOKIE_NAME"] = "mazaji_session"
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=30)
app.config['MAX_CONTENT_LENGTH'] = 500 * 1024 * 1024
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'

# ============== بيانات المسؤول ==============
ADMIN_USERNAME = "zzmmkj"
ADMIN_PASSWORD_RAW = "AASS1122@@"

# ============== إعدادات البوت والإشعارات ==============
BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
BOT_USERNAME = os.environ.get("BOT_USERNAME", "@sjsjjskbbot")
ADMIN_TELEGRAM_ID = 8394089237
ADMIN_TELEGRAM_USERNAME = "@zzmmkj"

# ============== دوال الإشعارات ==============
def notify_admin(message: str):
    try:
        requests.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
            json={"chat_id": ADMIN_TELEGRAM_ID, "text": message, "parse_mode": "Markdown"},
            timeout=10
        )
    except Exception:
        pass

def notify_user(telegram_id: str, message: str):
    if not telegram_id:
        return
    try:
        requests.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
            json={"chat_id": telegram_id, "text": message, "parse_mode": "Markdown"},
            timeout=10
        )
    except Exception:
        pass

def get_user_telegram_id(username: str):
    user = db["users"].get(username)
    if user:
        return user.get("telegram_id")
    return None

def get_pending_users_list():
    pending = []
    for username, data in db["users"].items():
        if data.get("status") == "pending" and username != ADMIN_USERNAME:
            pending.append({
                "username": username,
                "created_at": data.get("created_at"),
                "telegram_id": data.get("telegram_id")
            })
    return pending

# ============== قاعدة البيانات ==============
DB_FILE = os.path.join(DATA_DIR, "db.json")
BUNDLED_DB_FILE = os.path.join(BASE_DIR, "db.json")

def load_db():
    # القاعدة الدائمة هي الأساس. إذا لم توجد، نستخدم فقط لقطة portable_data/db.json إن وُجدت.
    # وجود DB_FILE يعني أن بيانات Railway الحالية لها الأولوية ولا يتم استبدالها.
    if not os.path.exists(DB_FILE):
        portable_db = os.path.join(BASE_DIR, "portable_data", "db.json")
        if os.path.exists(portable_db):
            try:
                os.makedirs(os.path.dirname(DB_FILE), exist_ok=True)
                shutil.copy2(portable_db, DB_FILE)
            except Exception:
                pass
    if os.path.exists(DB_FILE):
        try:
            with open(DB_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
                # ضمان وجود بنية قاعدة البيانات والخطط الافتراضية حتى لو كانت db.json جديدة أو فارغة.
                default_plans = {
                    "free": {"name": "🎁 مجاني", "storage": 512000, "ram": 256, "cpu": 0.5, "max_servers": 2, "price": 0},
                    "4gb": {"name": "💎 4 جيجا", "storage": 4096000, "ram": 1024, "cpu": 1, "max_servers": 5, "price": 5},
                    "10gb": {"name": "💎 10 جيجا", "storage": 10240000, "ram": 2048, "cpu": 2, "max_servers": 10, "price": 10},
                    "40gb": {"name": "💎 40 جيجا", "storage": 40960000, "ram": 4096, "cpu": 4, "max_servers": 20, "price": 25}
                }
                data.setdefault("users", {})
                data.setdefault("servers", {})
                data.setdefault("logs", [])
                data.setdefault("plans", {})
                for plan_id, plan_data in default_plans.items():
                    data["plans"].setdefault(plan_id, plan_data)

                # إصلاح حساب الأدمن تلقائياً إذا كانت قاعدة البيانات القديمة لا تحتويه.
                # لا يتم حذف أو تعديل أي مستخدم موجود.
                if ADMIN_USERNAME not in data.get("users", {}):
                    admin_hash = hashlib.sha256(ADMIN_PASSWORD_RAW.encode()).hexdigest()
                    data.setdefault("users", {})[ADMIN_USERNAME] = {
                        "password": admin_hash,
                        "is_admin": True,
                        "created_at": str(datetime.now()),
                        "max_servers": 999999,
                        "expiry_days": 3650,
                        "last_login": None,
                        "telegram_id": None,
                        "api_key": None,
                        "storage_limit": 10240,
                        "plan": "admin",
                        "status": "approved"
                    }
                    save_db(data)
                else:
                    # ضمان صلاحيات الأدمن بدون تغيير كلمة مرور الحساب الموجود.
                    data["users"][ADMIN_USERNAME]["is_admin"] = True
                    data["users"][ADMIN_USERNAME].setdefault("status", "approved")
                return data
        except Exception:
            pass
    admin_hash = hashlib.sha256(ADMIN_PASSWORD_RAW.encode()).hexdigest()
    default_db = {
        "users": {
            ADMIN_USERNAME: {
                "password": admin_hash,
                "is_admin": True,
                "created_at": str(datetime.now()),
                "max_servers": 999999,
                "expiry_days": 3650,
                "last_login": None,
                "telegram_id": None,
                "api_key": None,
                "storage_limit": 10240,
                "plan": "admin",
                "status": "approved"
            }
        },
        "servers": {},
        "logs": [],
        "plans": {
            "free": {"name": "🎁 مجاني", "storage": 512000, "ram": 256, "cpu": 0.5, "max_servers": 2, "price": 0},
            "4gb": {"name": "💎 4 جيجا", "storage": 4096000, "ram": 1024, "cpu": 1, "max_servers": 5, "price": 5},
            "10gb": {"name": "💎 10 جيجا", "storage": 10240000, "ram": 2048, "cpu": 2, "max_servers": 10, "price": 10},
            "40gb": {"name": "💎 40 جيجا", "storage": 40960000, "ram": 4096, "cpu": 4, "max_servers": 20, "price": 25}
        }
    }
    save_db(default_db)
    return default_db

def save_db(db_data):
    try:
        os.makedirs(os.path.dirname(DB_FILE), exist_ok=True)
        tmp_file = DB_FILE + '.tmp'
        with open(tmp_file, 'w', encoding='utf-8') as f:
            json.dump(db_data, f, indent=4, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_file, DB_FILE)
        # نسخة داخل المشروع للاحتفاظ بلقطة من قاعدة البيانات عند نقل/رفع المشروع.
        # لا تُستخدم إذا كانت قاعدة /data موجودة، ولا تستبدلها أبداً.
        try:
            portable_dir = os.path.join(BASE_DIR, "portable_data")
            os.makedirs(portable_dir, exist_ok=True)
            portable_tmp = os.path.join(portable_dir, "db.json.tmp")
            with open(portable_tmp, 'w', encoding='utf-8') as pf:
                json.dump(db_data, pf, indent=4, ensure_ascii=False)
                pf.flush(); os.fsync(pf.fileno())
            os.replace(portable_tmp, os.path.join(portable_dir, "db.json"))
        except Exception:
            pass
        return True
    except Exception as e:
        print(f"❌ خطأ في حفظ DB: {e}")
        return False

def safe_user_filename(filename):
    """يحافظ على الأسماء العربية/Unicode ويمنع مسارات الهروب."""
    if not filename:
        return ''
    name = unicodedata.normalize('NFC', str(filename)).replace('\\', '/').split('/')[-1]
    name = ''.join(ch for ch in name if ch >= ' ' and ch not in '\x7f')
    if name in ('', '.', '..') or '..' in name:
        return ''
    return name[:255]

def safe_child_path(base, name):
    """مسار آمن لملف/مجلد داخل مجلد السيرفر."""
    clean = safe_user_filename(name)
    if not clean:
        return None
    base_abs = os.path.abspath(base)
    path_abs = os.path.abspath(os.path.join(base_abs, clean))
    if os.path.commonpath([base_abs, path_abs]) != base_abs:
        return None
    return path_abs

def safe_relative_path(base, name):
    """مسار آمن يسمح بمجلدات فرعية مثل ملفات ZIP المفكوكة، بدون path traversal."""
    if not name:
        return None
    raw = unicodedata.normalize('NFC', str(name)).replace('\\', '/')
    parts = []
    for part in raw.split('/'):
        part = ''.join(ch for ch in part if ch >= ' ' and ch not in '\x7f')
        if part in ('', '.'):
            continue
        if part == '..':
            return None
        parts.append(part)
    if not parts:
        return None
    base_abs = os.path.abspath(base)
    path_abs = os.path.abspath(os.path.join(base_abs, *parts))
    if os.path.commonpath([base_abs, path_abs]) != base_abs:
        return None
    return path_abs

db = load_db()

def _backup_current_db_once():
    """ينشئ نسخة احتياطية غير مدمرة من قاعدة البيانات الحالية قبل أي إصلاح."""
    try:
        if not os.path.exists(DB_FILE):
            return
        backup_dir = os.path.join(DATA_DIR, "backups")
        os.makedirs(backup_dir, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        target = os.path.join(backup_dir, f"db_before_update_{stamp}.json")
        if not os.path.exists(target):
            shutil.copy2(DB_FILE, target)
    except Exception as exc:
        print(f"⚠️ تعذر إنشاء نسخة DB احتياطية: {exc}")

def _safe_server_dir(owner, folder):
    owner = safe_user_filename(owner)
    folder = safe_user_filename(folder)
    if not owner or not folder:
        return None
    return os.path.join(USERS_DIR, owner, "SERVERS", folder)

def _copy_tree_if_needed(src, dst):
    try:
        if not src or not os.path.exists(src) or os.path.exists(dst):
            return False
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.isdir(src):
            shutil.copytree(src, dst, dirs_exist_ok=True)
        else:
            shutil.copy2(src, dst)
        return True
    except Exception as exc:
        print(f"⚠️ تعذر استرجاع الملفات من {src}: {exc}")
        return False

def migrate_server_storage():
    """يربط السيرفرات القديمة بمسار /data بدون حذف أي ملف.
    إذا كانت الملفات ما زالت في المسار القديم، يتم نسخها إلى التخزين الدائم.
    """
    changed = False
    for folder, srv in db.get("servers", {}).items():
        owner = srv.get("owner")
        persistent = _safe_server_dir(owner, folder)
        if not persistent:
            continue
        os.makedirs(os.path.dirname(persistent), exist_ok=True)
        current = srv.get("path") or ""
        if os.path.abspath(current) != os.path.abspath(persistent):
            candidates = [current,
                          os.path.join(BASE_DIR, "USERS", str(owner), "SERVERS", str(folder)),
                          os.path.join("/app", "USERS", str(owner), "SERVERS", str(folder))]
            for candidate in candidates:
                if candidate and os.path.exists(candidate):
                    _copy_tree_if_needed(candidate, persistent)
                    break
            srv["path"] = persistent
            changed = True
        else:
            os.makedirs(persistent, exist_ok=True)
    if changed:
        save_db(db)

_backup_current_db_once()
migrate_server_storage()

# ============== كشف تلقائي لنوع السيرفر ==============
def auto_detect_server_type(srv_path: str, srv: dict):
    """كشف تلقائي لنوع السيرفر من الملفات الموجودة"""
    if srv.get("website_mode"):
        return False
    if not os.path.exists(srv_path):
        return
    
    try:
        files = os.listdir(srv_path)
        php_files = [f for f in files if f.endswith('.php')]
        js_files = [f for f in files if f.endswith('.js')]
        py_files = [f for f in files if f.endswith('.py')]
        
        if php_files:
            changed = srv.get("type") != "PHP" or not srv.get("startup_file") or not os.path.exists(os.path.join(srv_path, srv.get("startup_file", "")))
            if changed:
                srv["type"] = "PHP"; srv["startup_file"] = srv.get("startup_file") if srv.get("startup_file") in php_files else php_files[0]; save_db(db)
                return True
        if js_files:
            changed = srv.get("type") != "Node.js" or not srv.get("startup_file") or not os.path.exists(os.path.join(srv_path, srv.get("startup_file", "")))
            if changed:
                srv["type"] = "Node.js"; srv["startup_file"] = srv.get("startup_file") if srv.get("startup_file") in js_files else js_files[0]; save_db(db)
                return True
        if py_files:
            changed = srv.get("type") != "Python" or not srv.get("startup_file") or not os.path.exists(os.path.join(srv_path, srv.get("startup_file", "")))
            if changed:
                srv["type"] = "Python"; srv["startup_file"] = srv.get("startup_file") if srv.get("startup_file") in py_files else py_files[0]; save_db(db)
                return True
    except Exception as e:
        print(f"⚠️ خطأ في الكشف التلقائي: {e}")
    
    return False

# ============== تصحيح تلقائي لأنواع السيرفرات ==============
def fix_server_types():
    """تصحيح تلقائي للسيرفرات اللي نوعها غلط"""
    updated = False
    for folder, srv in db["servers"].items():
        if srv.get("website_mode"):
            continue
        srv_path = srv.get("path", "")
        if os.path.exists(srv_path):
            try:
                files = os.listdir(srv_path)
                php_files = [f for f in files if f.endswith('.php')]
                js_files = [f for f in files if f.endswith('.js')]
                py_files = [f for f in files if f.endswith('.py')]
                
                if php_files and srv.get("type") != "PHP":
                    srv["type"] = "PHP"
                    if not srv.get("startup_file"):
                        srv["startup_file"] = php_files[0]
                    updated = True
                    print(f"✅ تم تصحيح نوع السيرفر {srv['name']} إلى PHP")
                elif js_files and srv.get("type") != "Node.js":
                    srv["type"] = "Node.js"
                    if not srv.get("startup_file"):
                        srv["startup_file"] = js_files[0]
                    updated = True
                    print(f"✅ تم تصحيح نوع السيرفر {srv['name']} إلى Node.js")
                elif py_files and srv.get("type") != "Python":
                    srv["type"] = "Python"
                    if not srv.get("startup_file"):
                        srv["startup_file"] = py_files[0]
                    updated = True
                    print(f"✅ تم تصحيح نوع السيرفر {srv['name']} إلى Python")
            except Exception:
                pass
    if updated:
        save_db(db)
        print("✅ تم حفظ التغييرات في قاعدة البيانات")

fix_server_types()

# ============== المنافذ ==============
PORT_RANGE_START = 8100
PORT_RANGE_END = 9100

def get_assigned_port():
    used = set()
    for srv in db.get("servers", {}).values():
        if srv.get("port"):
            used.add(srv["port"])
    for port in range(PORT_RANGE_START, PORT_RANGE_END):
        if port not in used:
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                s.settimeout(0.1)
                result = s.connect_ex(('127.0.0.1', port))
                s.close()
                if result != 0:
                    return port
            except Exception:
                return port
    return PORT_RANGE_START

# ============== كشف الملف الرئيسي ==============
def detect_main_file(srv_path: str, server_type: str) -> str:
    if server_type == "Node.js":
        pkg = os.path.join(srv_path, "package.json")
        if os.path.exists(pkg):
            try:
                with open(pkg, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                main = data.get("main", "")
                if main and os.path.exists(os.path.join(srv_path, main)):
                    return main
                scripts = data.get("scripts", {})
                start_cmd = scripts.get("start", "")
                m = re.search(r'node\s+(\S+\.js)', start_cmd)
                if m and os.path.exists(os.path.join(srv_path, m.group(1))):
                    return m.group(1)
            except Exception:
                pass
        for candidate in ["index.js", "bot.js", "app.js", "main.js", "server.js"]:
            if os.path.exists(os.path.join(srv_path, candidate)):
                return candidate
        js_files = [f for f in os.listdir(srv_path) if f.endswith('.js')]
        return js_files[0] if js_files else ""
    elif server_type == "PHP":
        for candidate in ["index.php", "main.php", "bot.php", "app.php", "start.php", "run.php"]:
            if os.path.exists(os.path.join(srv_path, candidate)):
                return candidate
        php_files = [f for f in os.listdir(srv_path) if f.endswith('.php')]
        return php_files[0] if php_files else ""
    else:
        for candidate in ["main.py", "bot.py", "app.py", "index.py", "run.py", "start.py"]:
            if os.path.exists(os.path.join(srv_path, candidate)):
                return candidate
        py_files = [f for f in os.listdir(srv_path) if f.endswith('.py')]
        return py_files[0] if py_files else ""

# ============== تثبيت تلقائي للمكتبات ==============
# أسماء الاستيراد الشائعة التي تختلف عن اسم الحزمة في PyPI.
PYTHON_PACKAGE_MAP = {
    "telebot": "pyTelegramBotAPI",
    "telegram": "python-telegram-bot",
    "bs4": "beautifulsoup4",
    "Crypto": "pycryptodome",
    "PIL": "Pillow",
    "cv2": "opencv-python",
    "dotenv": "python-dotenv",
    "yaml": "PyYAML",
    "dns": "dnspython",
    "jwt": "PyJWT",
    "google": "google-api-python-client",
    "googleapiclient": "google-api-python-client",
    "selenium": "selenium",
    "discord": "discord.py",
    "discord_webhook": "discord-webhook",
    "flask": "Flask",
    "fastapi": "fastapi",
    "uvicorn": "uvicorn",
    "aiohttp": "aiohttp",
    "httpx": "httpx",
    "bs4": "beautifulsoup4",
    "lxml": "lxml",
    "pandas": "pandas",
    "numpy": "numpy",
    "openpyxl": "openpyxl",
    "qrcode": "qrcode",
    "rich": "rich",
    "colorama": "colorama",
    "fake_useragent": "fake-useragent",
    "user_agent": "user-agent",
    "jwt": "PyJWT",
    "cryptography": "cryptography",
}

PYTHON_STDLIB = set(getattr(sys, "stdlib_module_names", set())) | {
    "__future__", "typing_extensions"
}


def _python_imports_from_file(py_file):
    """استخراج أسماء المكتبات الخارجية من ملف Python بدون تشغيله."""
    modules = set()
    try:
        with open(py_file, "r", encoding="utf-8", errors="ignore") as f:
            tree = ast.parse(f.read(), filename=py_file)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    modules.add(alias.name.split('.')[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules.add(node.module.split('.')[0])
    except Exception:
        # إذا كان الملف فيه خطأ صياغة، التشغيل نفسه سيعرض الخطأ للمستخدم.
        return set()
    return modules


def detect_python_packages(srv_path):
    """يحدد المكتبات الخارجية من كل ملفات .py الموجودة في السيرفر."""
    imports = set()
    for root, dirs, files in os.walk(srv_path):
        # لا نفحص البيئة الافتراضية أو مجلدات cache.
        dirs[:] = [d for d in dirs if d not in {".venv", "venv", "__pycache__", ".git"}]
        for name in files:
            if name.endswith(".py"):
                imports.update(_python_imports_from_file(os.path.join(root, name)))

    local_modules = set()
    for root, dirs, files in os.walk(srv_path):
        dirs[:] = [d for d in dirs if d not in {".venv", "venv", "__pycache__", ".git"}]
        for name in files:
            if name.endswith(".py"):
                local_modules.add(name[:-3])
        for d in dirs:
            if os.path.exists(os.path.join(root, d, "__init__.py")):
                local_modules.add(d)

    packages = []
    for module in sorted(imports):
        if module in PYTHON_STDLIB or module in local_modules:
            continue
        packages.append(PYTHON_PACKAGE_MAP.get(module, module))
    # إزالة التكرار مع الحفاظ على الترتيب.
    return list(dict.fromkeys(packages))


def ensure_python_environment(srv_path, log_file=None, strict=False, env=None):
    """Create an isolated Python environment and install declared or detected imports.

    With strict=True, a failed dependency installation is a hard failure; callers must
    not report a successful start when requirements are still missing.
    """
    def write_log(message):
        if log_file:
            log_file.write(message + "\n")
            log_file.flush()

    try:
        venv_dir = os.path.join(srv_path, ".venv")
        venv_python = os.path.join(venv_dir, "Scripts", "python.exe") if os.name == "nt" else os.path.join(venv_dir, "bin", "python")

        if not os.path.exists(venv_python):
            write_log("\n🧰 إنشاء بيئة Python خاصة بالمشروع...")
            create = subprocess.run(
                [sys.executable, "-m", "venv", venv_dir], cwd=srv_path,
                stdout=log_file or subprocess.DEVNULL, stderr=subprocess.STDOUT,
                timeout=180, check=False, env=env
            )
            if create.returncode != 0:
                message = "تعذر إنشاء البيئة الافتراضية للمشروع"
                write_log("❌ " + message)
                if strict:
                    raise RuntimeError(message)

        if not os.path.exists(venv_python):
            venv_python = sys.executable

        req_file = os.path.join(srv_path, "requirements.txt")
        if not os.path.exists(req_file):
            with open(req_file, "w", encoding="utf-8") as rf:
                rf.write("")
            write_log("📦 لم يوجد requirements.txt؛ سيتم إنشاؤه من المكتبات المكتشفة")

        # Repair incomplete dependency manifests by adding imports that are not
        # represented by existing requirement names. Never overwrite user pins.
        detected_packages = detect_python_packages(srv_path)
        try:
            with open(req_file, "r", encoding="utf-8", errors="ignore") as rf:
                existing_lines = rf.read().splitlines()
        except OSError:
            existing_lines = []
        existing_names = set()
        for line in existing_lines:
            line = line.strip()
            if not line or line.startswith(("#", "-")):
                continue
            name = re.split(r"[<>=!~;\[]", line, maxsplit=1)[0].strip().lower().replace("_", "-")
            if name:
                existing_names.add(name)
        missing_packages = []
        for package_name in detected_packages:
            normalized = package_name.split("[")[0].lower().replace("_", "-")
            if normalized not in existing_names:
                missing_packages.append(package_name)
                existing_names.add(normalized)
        if missing_packages:
            with open(req_file, "a", encoding="utf-8") as rf:
                if existing_lines and existing_lines[-1].strip():
                    rf.write("\n")
                rf.write("\n".join(missing_packages) + "\n")
            write_log("🧰 تمت إضافة المكتبات المكتشفة وغير الموجودة في requirements.txt: " + ", ".join(missing_packages))

        with open(req_file, "r", encoding="utf-8", errors="ignore") as rf:
            requirements_text = rf.read().strip()

        if requirements_text:
            write_log("📦 تثبيت مكتبات Python داخل البيئة المعزولة...")
            proc = subprocess.run(
                [venv_python, "-m", "pip", "install", "--disable-pip-version-check", "-r", req_file],
                cwd=srv_path, stdout=log_file or subprocess.DEVNULL,
                stderr=subprocess.STDOUT, timeout=600, check=False, env=env
            )
            if proc.returncode != 0:
                message = "فشل تثبيت مكتبات Python؛ راجع سجل الأخطاء أو أسماء الحزم في requirements.txt"
                write_log("❌ " + message)
                if strict:
                    raise RuntimeError(message)
            else:
                write_log("✅ اكتمل تثبيت مكتبات Python بنجاح")
        else:
            write_log("ℹ️ لم تُكتشف مكتبات خارجية مطلوبة")
        return venv_python
    except Exception as e:
        write_log("\n❌ خطأ في تجهيز Python: " + str(e))
        if strict:
            raise
        return sys.executable


def _install_node_dependencies(srv_path, log_file, env=None):
    """Install/repair Node dependencies with npm, pnpm, or Yarn based on the lockfile."""
    package_json = os.path.join(srv_path, "package.json")
    if not os.path.isfile(package_json):
        return True

    npm = shutil.which("npm")
    corepack = shutil.which("corepack")
    lock_candidates = {
        "pnpm": os.path.join(srv_path, "pnpm-lock.yaml"),
        "yarn": os.path.join(srv_path, "yarn.lock"),
        "npm": os.path.join(srv_path, "package-lock.json"),
    }
    present_locks = [name for name, path in lock_candidates.items() if os.path.isfile(path)]
    if len(present_locks) > 1:
        raise RuntimeError("وجدت أكثر من ملف قفل للحزم (npm/pnpm/yarn)؛ اترك ملف قفل واحداً فقط لتجنب تثبيت متضارب")
    manager = present_locks[0] if present_locks else "npm"
    if not present_locks:
        try:
            with open(package_json, "r", encoding="utf-8") as package_stream:
                package_data = json.load(package_stream)
            package_hint = str(package_data.get("packageManager", "")).split("@", 1)[0].lower()
            if package_hint in {"npm", "pnpm", "yarn"}:
                manager = package_hint
        except Exception:
            pass

    if manager == "pnpm":
        executable = shutil.which("pnpm")
        command_prefix = [executable] if executable else ([corepack, "pnpm"] if corepack else None)
        install_args = ["install", "--frozen-lockfile"]
    elif manager == "yarn":
        executable = shutil.which("yarn")
        command_prefix = [executable] if executable else ([corepack, "yarn"] if corepack else None)
        install_args = ["install", "--frozen-lockfile", "--non-interactive"]
    else:
        if not npm:
            raise RuntimeError("npm غير مثبت على بيئة الاستضافة")
        command_prefix = [npm]
        install_args = ["ci", "--no-audit", "--no-fund"] if manager == "npm" and present_locks else ["install", "--no-audit", "--no-fund"]

    if not command_prefix:
        raise RuntimeError(f"المشروع يستخدم {manager} لكن {manager}/Corepack غير مثبت على بيئة الاستضافة")

    digest = hashlib.sha256()
    for key in ("package_json", manager):
        path = package_json if key == "package_json" else lock_candidates.get(key)
        if path and os.path.isfile(path):
            with open(path, "rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
    fingerprint = digest.hexdigest()
    marker = os.path.join(srv_path, ".mazaji_npm_fingerprint")
    old_fingerprint = ""
    try:
        with open(marker, "r", encoding="ascii") as stream:
            old_fingerprint = stream.read().strip()
    except OSError:
        pass
    modules_dir = os.path.join(srv_path, "node_modules")
    if os.path.isdir(modules_dir) and old_fingerprint == fingerprint:
        log_file.write(f"✅ مكتبات Node.js مثبتة ومطابقة لملفات {manager}؛ تخطّي التثبيت\n")
        return True

    log_file.write(f"\n📦 تثبيت/إصلاح مكتبات Node.js باستخدام {manager}...\n")
    log_file.flush()
    proc = subprocess.run(command_prefix + install_args, cwd=srv_path, stdout=log_file,
                          stderr=subprocess.STDOUT, timeout=900, check=False, env=env)
    if proc.returncode != 0 and manager == "npm":
        log_file.write("⚠️ تعذر تثبيت npm ci المطابق لملف القفل؛ محاولة إصلاح آمنة واحدة عبر npm install...\n")
        log_file.flush()
        repair = subprocess.run(command_prefix + ["install", "--no-audit", "--no-fund"], cwd=srv_path,
                                stdout=log_file, stderr=subprocess.STDOUT, timeout=900, check=False, env=env)
        proc = repair
    if proc.returncode != 0:
        raise RuntimeError(f"فشل تثبيت مكتبات Node.js عبر {manager} حتى بعد محاولة الإصلاح؛ راجع سجل out.log")
    with open(marker, "w", encoding="ascii") as stream:
        stream.write(fingerprint)
    log_file.write(f"✅ تم تثبيت مكتبات Node.js عبر {manager} والتحقق من نجاح الأمر\n")
    return True


def auto_install_deps(srv_path: str, server_type: str, log_file, strict=False):
    """Install project dependencies and return True only when installation succeeded."""
    try:
        if server_type == "Node.js":
            _install_node_dependencies(srv_path, log_file)
        elif server_type == "Python":
            ensure_python_environment(srv_path, log_file, strict=True)
        elif server_type == "PHP":
            composer_json = os.path.join(srv_path, "composer.json")
            if os.path.exists(composer_json):
                composer = shutil.which("composer")
                if not composer:
                    raise RuntimeError("Composer غير مثبت على بيئة الاستضافة")
                log_file.write("\n📦 تثبيت مكتبات PHP تلقائياً...\n"); log_file.flush()
                proc = subprocess.run([composer, "install", "--no-dev", "--prefer-dist", "--no-interaction"],
                                      cwd=srv_path, stdout=log_file, stderr=subprocess.STDOUT,
                                      timeout=600, check=False)
                if proc.returncode != 0:
                    raise RuntimeError("فشل composer install")
                log_file.write("✅ تم تثبيت مكتبات PHP\n")
        log_file.flush()
        return True
    except Exception as e:
        log_file.write(f"\n❌ فشل تثبيت الاعتماديات: {e}\n")
        log_file.flush()
        if strict:
            raise
        return False

# يمنع طلبين متزامنين من تشغيل المشروع نفسه أكثر من مرة.
_SERVER_START_LOCKS = {}
_SERVER_START_LOCKS_GUARD = threading.Lock()
_FILE_REPLACE_LOCKS = {}
_FILE_REPLACE_LOCKS_GUARD = threading.Lock()


def _file_replace_lock(folder):
    with _FILE_REPLACE_LOCKS_GUARD:
        return _FILE_REPLACE_LOCKS.setdefault(folder, threading.Lock())


class _WebsiteHTMLInspector(HTMLParser):
    """Collect same-origin page assets, navigation links and form actions."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.assets = []
        self.links = []
        self.forms = []
        self.script_count = 0
        self.text_parts = []
        self._in_script = False
        self._in_style = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        tag = tag.lower()
        if tag == "script":
            self.script_count += 1
        src = attrs.get("src")
        href = attrs.get("href")
        if src and tag in {"script", "img", "source", "iframe", "audio", "video"}:
            self.assets.append((src, "critical" if tag == "script" else "optional"))
        if href and tag == "link":
            rel = (attrs.get("rel") or "").lower()
            if "stylesheet" in rel or "modulepreload" in rel or "preload" in rel:
                self.assets.append((href, "critical"))
            elif "icon" in rel:
                self.assets.append((href, "optional"))
        if href and tag == "a":
            self.links.append(href)
        if tag == "form":
            self.forms.append(attrs.get("action") or "")
        if tag == "script":
            self._in_script = True
        if tag == "style":
            self._in_style = True

    def handle_endtag(self, tag):
        if tag.lower() == "script":
            self._in_script = False
        elif tag.lower() == "style":
            self._in_style = False

    def handle_data(self, data):
        if not self._in_script and not self._in_style and data and data.strip():
            self.text_parts.append(data.strip())



def _server_start_lock(folder):
    with _SERVER_START_LOCKS_GUARD:
        return _SERVER_START_LOCKS.setdefault(folder, threading.Lock())


def _process_is_alive(pid):
    if not pid:
        return False
    try:
        proc = psutil.Process(int(pid))
        return proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE
    except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError, TypeError):
        return False


def _server_process_is_alive(srv):
    """Verify PID identity using creation time and the expected project cwd."""
    pid = srv.get("pid")
    if not _process_is_alive(pid):
        return False
    try:
        process = psutil.Process(int(pid))
        expected_created = srv.get("pid_create_time")
        if expected_created is not None:
            # Creation time is a stable identity check; applications may legitimately chdir.
            return abs(process.create_time() - float(expected_created)) <= 0.1
        # Backward compatibility for records created before PID timestamps were stored.
        expected_cwd = srv.get("process_cwd")
        if not expected_cwd:
            project_path = os.path.abspath(srv.get("path", ""))
            if srv.get("website_mode"):
                expected_cwd = os.path.abspath(os.path.join(project_path, srv.get("site_root") or ""))
            else:
                expected_cwd = project_path
        if expected_cwd:
            actual = os.path.normcase(os.path.realpath(process.cwd()))
            expected = os.path.normcase(os.path.realpath(expected_cwd))
            return actual == expected
        return False
    except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError, TypeError, OSError):
        return False


def _terminate_pid_tree(pid, timeout=3):
    """Terminate one process and all children, returning True only if it is gone."""
    if not pid:
        return True
    try:
        parent = psutil.Process(int(pid))
        targets = parent.children(recursive=True) + [parent]
        for process in targets:
            try:
                process.terminate()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        _, alive = psutil.wait_procs(targets, timeout=timeout)
        for process in alive:
            try:
                process.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        psutil.wait_procs(alive, timeout=2)
    except (psutil.NoSuchProcess, psutil.AccessDenied, ValueError, TypeError):
        pass
    return not _process_is_alive(pid)


def _tcp_port_is_open(port, timeout=0.4):
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout):
            return True
    except Exception:
        return False


def _website_http_is_ready(port, runtime="static", timeout=0.8):
    """Check an actual HTTP response, not only an open TCP socket."""
    paths = ["/"]
    if runtime == "python-fastapi":
        paths.extend(["/docs", "/openapi.json"])
    last_status = None
    for path in paths:
        try:
            response = requests.get(
                f"http://127.0.0.1:{int(port)}{path}",
                timeout=timeout, allow_redirects=False, stream=True,
            )
            last_status = response.status_code
            response.close()
            if 200 <= last_status < 500 and last_status != 404:
                return True, f"HTTP {last_status}"
        except Exception:
            continue
    return False, (f"HTTP {last_status}" if last_status is not None else "لا توجد استجابة HTTP")


def _tail_file(path, max_lines=25):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return "\n".join(f.read().splitlines()[-max_lines:])
    except Exception:
        return ""


def _current_run_log(path, max_lines=120):
    """Read only log lines written since the most recent Mazaji run marker."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as stream:
            stream.seek(0, os.SEEK_END)
            size = stream.tell()
            stream.seek(max(0, size - 2 * 1024 * 1024), os.SEEK_SET)
            text = stream.read()
        marker = text.rfind("===== MAZAGI_RUN_START ")
        if marker >= 0:
            text = text[marker:]
        return "\n".join(text.splitlines()[-max_lines:])
    except Exception:
        return ""


def _python_site_module(entrypoint):
    module = os.path.splitext(str(entrypoint).replace("\\", "/"))[0]
    return module.replace("/", ".").strip(".")


def _website_start_command(srv, python_bin, port):
    """Build a production-ish command for the selected website runtime."""
    root = srv.get("site_root") or srv["path"]
    root = os.path.abspath(root if os.path.isabs(root) else os.path.join(srv["path"], root))
    runtime = srv.get("website_runtime", "static")

    extended_command = extra_start_command(srv, int(port), BASE_DIR)
    if extended_command is not None:
        return extended_command

    if runtime == "static":
        runner = os.path.join(BASE_DIR, "website_static_runner.py")
        return [python_bin, runner, str(port), root], root
    if runtime == "php":
        php = shutil.which("php")
        if not php:
            raise RuntimeError("PHP غير مثبت على الاستضافة؛ تأكد من إعداد PHP CLI في Railpack")
        if srv.get("website_framework") == "laravel" and os.path.isfile(os.path.join(root, "artisan")):
            return [php, "artisan", "serve", "--host=0.0.0.0", f"--port={port}"], root
        router = os.path.join(BASE_DIR, "website_php_router.php")
        return [php, "-S", f"0.0.0.0:{port}", "-t", root, router], root
    if runtime == "node":
        npm = shutil.which("npm")
        node = shutil.which("node")
        if not node:
            raise RuntimeError("Node.js غير مثبت على الاستضافة")
        package_path = os.path.join(root, "package.json")
        package = {}
        if os.path.exists(package_path):
            with open(package_path, "r", encoding="utf-8") as f:
                package = json.load(f)
        scripts = package.get("scripts", {}) if isinstance(package, dict) else {}
        if isinstance(scripts, dict) and scripts.get("start") and npm:
            return [npm, "run", "start"], root
        if isinstance(scripts, dict) and scripts.get("dev") and npm:
            return [npm, "run", "dev", "--", "--host", "0.0.0.0", "--port", str(port)], root
        main = package.get("main") if isinstance(package, dict) else None
        main = main if main and os.path.isfile(os.path.join(root, main)) else None
        if not main:
            for candidate in ("server.js", "index.js", "app.js", "main.js"):
                if os.path.isfile(os.path.join(root, candidate)):
                    main = candidate; break
        if not main:
            raise RuntimeError("تعذر العثور على ملف تشغيل Node.js أو scripts.start في package.json")
        return [node, main], root
    if runtime == "python":
        entry = srv.get("site_entrypoint") or "app.py"
        entry_path = os.path.join(root, entry)
        if not os.path.isfile(entry_path):
            raise RuntimeError(f"ملف تشغيل الموقع غير موجود: {entry}")
        framework = srv.get("website_framework", "python")
        if framework == "django":
            return [python_bin, entry, "runserver", f"0.0.0.0:{port}"], root
        module = _python_site_module(entry)
        if framework == "fastapi":
            return [python_bin, "-m", "uvicorn", f"{module}:app", "--host", "0.0.0.0", "--port", str(port)], root
        if framework == "flask":
            return [python_bin, "-m", "gunicorn", f"{module}:app", "--bind", f"0.0.0.0:{port}", "--workers", "1", "--threads", "4"], root
        return [python_bin, "-u", entry], root
    raise RuntimeError(f"نوع موقع غير مدعوم: {runtime}")


def _project_uses_telegram_api(project_path):
    needles = ("telebot", "telegram.ext", "telegram.bot", "aiogram", "pyrogram", "telethon", "ApplicationBuilder", "CommandHandler")
    try:
        for root, dirs, files in os.walk(project_path):
            dirs[:] = [d for d in dirs if d not in {".venv", "venv", "node_modules", "__pycache__", ".git"}]
            for filename in files:
                if not filename.endswith(".py"):
                    continue
                path = os.path.join(root, filename)
                try:
                    if os.path.getsize(path) > 2 * 1024 * 1024:
                        continue
                    with open(path, "r", encoding="utf-8", errors="ignore") as source:
                        text = source.read().lower()
                    if any(needle.lower() in text for needle in needles):
                        return True
                except OSError:
                    continue
    except OSError:
        pass
    return False


def _verify_telegram_token(token, timeout=8):
    if not token:
        return None, "لم يتم العثور على توكن داخل ملفات المشروع أو متغير BOT_TOKEN"
    try:
        response = requests.get(f"https://api.telegram.org/bot{token}/getMe", timeout=timeout)
        data = response.json()
        if response.ok and data.get("ok") and (data.get("result") or {}).get("id"):
            bot = data["result"]
            return True, f"تم التحقق من تيليجرام: @{bot.get('username', 'bot')}"
        return False, (data.get("description") or "رفض Telegram التوكن")
    except Exception as exc:
        return False, f"تعذر التحقق من Telegram API: {exc}"


# ============== تشغيل السيرفر ==============
def _load_project_env_values(project_root, env, extra_root=None, log_file=None):
    """Load simple KEY=VALUE pairs from project .env files without logging secrets.

    Variables supplied by Railway/the hosting environment take precedence over .env.
    This lets edited .env files take effect on redeploy when a key is not set by the host.
    """
    roots = []
    for root in (project_root, extra_root):
        if root:
            real_root = os.path.abspath(root)
            if real_root not in roots:
                roots.append(real_root)
    loaded = []
    for root in roots:
        env_path = os.path.join(root, ".env")
        if not os.path.isfile(env_path) or os.path.islink(env_path):
            continue
        try:
            with open(env_path, "r", encoding="utf-8-sig") as stream:
                for raw_line in stream:
                    line = raw_line.strip()
                    if not line or line.startswith("#"):
                        continue
                    if line.startswith("export "):
                        line = line[7:].lstrip()
                    if "=" not in line:
                        continue
                    key, value = line.split("=", 1)
                    key = key.strip()
                    value = value.strip()
                    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
                        continue
                    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
                        value = value[1:-1]
                    elif " #" in value:
                        value = value.split(" #", 1)[0].rstrip()
                    # Existing platform variables intentionally take precedence.
                    if key not in env:
                        env[key] = value
                        loaded.append(key)
        except Exception as exc:
            if log_file:
                log_file.write(f"⚠️ تعذر قراءة ملف إعدادات .env في {root}: {exc}\n")
    if log_file and loaded:
        log_file.write("✅ تم تحميل إعدادات .env للمفاتيح غير المحددة في متغيرات الاستضافة (دون عرض القيم)\n")
    return loaded


def _website_runtime_environment(project_path, port=None):
    """Build a minimal environment for uploaded sites; do not leak Mazaji/Railway secrets.

    Per-site values belong in that site's .env file or a future per-site secrets UI.
    Uploaded build scripts and runtime processes must not inherit the host control-plane
    environment (BOT_TOKEN, database credentials, session keys, etc.).
    """
    allowed = {
        "PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ", "SSL_CERT_FILE", "SSL_CERT_DIR",
        "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "JAVA_HOME", "DOTNET_ROOT",
        "LD_LIBRARY_PATH", "MISE_DATA_DIR", "MISE_INSTALLS_DIR", "MISE_SHIMS_DIR",
        "RAILPACK_HOME", "NIX_PROFILES", "NIX_SSL_CERT_FILE",
    }
    env = {key: value for key, value in os.environ.items() if key in allowed and value}
    env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    env.setdefault("LANG", "C.UTF-8")
    env.setdefault("LC_ALL", "C.UTF-8")
    safe_home = os.path.join(os.path.abspath(project_path), ".mazagi-home")
    safe_tmp = os.path.join(os.path.abspath(project_path), ".mazagi-tmp")
    os.makedirs(safe_home, exist_ok=True)
    os.makedirs(safe_tmp, exist_ok=True)
    env["HOME"] = safe_home
    env["TMPDIR"] = safe_tmp
    env["TEMP"] = safe_tmp
    env["TMP"] = safe_tmp
    env["PYTHONUNBUFFERED"] = "1"
    if port is not None:
        env["PORT"] = str(port)
        env["SERVER_PORT"] = str(port)
        env["HOST"] = "0.0.0.0"
    return env


def start_server_process(folder):
    lock = _server_start_lock(folder)
    if not lock.acquire(blocking=False):
        return False, "هناك عملية تشغيل أخرى لهذا المشروع؛ انتظر انتهائها"
    proc = None
    try:
        srv = db["servers"].get(folder)
        if not srv:
            return False, "السيرفر غير موجود"

        existing_pid = srv.get("pid")
        if _server_process_is_alive(srv):
            if srv.get("website_mode"):
                if not _tcp_port_is_open(srv.get("port")):
                    return False, "العملية موجودة لكن منفذ الموقع لا يستجيب؛ لم أعتبره يعمل"
                runtime = srv.get("website_runtime", "static")
                readiness_runtime = "python-fastapi" if srv.get("website_framework") == "fastapi" else runtime
                http_ok, http_detail = _website_http_is_ready(srv.get("port"), readiness_runtime)
                if not http_ok:
                    return False, f"العملية موجودة لكن الصفحة لا تعطي استجابة HTTP صالحة ({http_detail})"
            elif srv.get("type") == "Python" and _project_uses_telegram_api(srv.get("path", "")):
                existing_token = (os.environ.get("BOT_TOKEN") or os.environ.get("TELEGRAM_BOT_TOKEN") or
                                  find_telegram_bot_token(srv.get("path", "")))
                token_ok, token_message = _verify_telegram_token(existing_token)
                if not token_ok:
                    stopped = _terminate_pid_tree(existing_pid)
                    if stopped:
                        srv["status"] = "Stopped"
                        srv["pid"] = None
                        srv.pop("pid_create_time", None)
                        srv.pop("process_cwd", None)
                    else:
                        srv["provision_status"] = "failed"
                        srv["provision_message"] = "فشل فحص Telegram API وتعذر إيقاف العملية الحالية"
                    save_db(db)
                    return False, "العملية موجودة لكن تحقق تيليجرام فشل: " + token_message
            srv["status"] = "Running"
            save_db(db)
            return True, "✅ المشروع يعمل بالفعل؛ تم التحقق من العملية" + (" وTelegram API" if srv.get("type") == "Python" and _project_uses_telegram_api(srv.get("path", "")) else "")
        srv["pid"] = None
        srv.pop("pid_create_time", None)
        srv.pop("process_cwd", None)
        srv["status"] = "Stopped"

        srv_path = os.path.abspath(srv.get("path", ""))
        if not os.path.isdir(srv_path):
            return False, "مجلد المشروع غير موجود"

        is_website = bool(srv.get("website_mode")) or srv.get("type") == "Website"
        if not is_website:
            auto_detect_server_type(srv_path, srv)
        server_type = srv.get("type", "Python")
        main_file = srv.get("startup_file", "")

        if not is_website:
            if not main_file:
                main_file = detect_main_file(srv_path, server_type)
                if main_file:
                    srv["startup_file"] = main_file
                    save_db(db)
                else:
                    labels = {"Python": "Python (.py)", "PHP": "PHP (.php)", "Node.js": "Node.js (.js)"}
                    return False, f"لا يوجد ملف تشغيل {labels.get(server_type, server_type)}"
            file_path = safe_relative_path(srv_path, main_file)
            if not file_path or not os.path.isfile(file_path):
                return False, f"ملف التشغيل '{main_file}' غير موجود"

        is_bot_candidate = (not is_website and server_type == "Python")
        telegram_project = is_bot_candidate and _project_uses_telegram_api(srv_path)
        token = (os.environ.get("BOT_TOKEN") or os.environ.get("TELEGRAM_BOT_TOKEN") or find_telegram_bot_token(srv_path)) if telegram_project else None
        if telegram_project and not token:
            srv["status"] = "Stopped"
            srv["pid"] = None
            srv["provision_status"] = "failed"
            srv["provision_message"] = "لم يتم العثور على توكن Telegram"
            save_db(db)
            return False, "تم اكتشاف مشروع Telegram لكن لم يتم العثور على BOT_TOKEN أو TELEGRAM_BOT_TOKEN داخل متغيرات Railway أو ملفات المشروع"

        port = int(srv.get("port") or get_assigned_port())
        srv["port"] = port
        log_path = os.path.join(srv_path, "out.log")
        error_path = os.path.join(srv_path, "errors.log")
        os.makedirs(srv_path, exist_ok=True)

        run_marker = f"===== MAZAGI_RUN_START {datetime.now().isoformat(timespec='seconds')} ====="
        with open(log_path, "a", encoding="utf-8") as log_file:
            log_file.write(f"\n{run_marker}\n{'='*60}\n🚀 بدء التشغيل - {datetime.now()}\n📁 {main_file or srv.get('name')}\n🔌 المنفذ: {port}\n🏷 النوع: {server_type}\n{'='*60}\n")
            log_file.flush()
            env = _website_runtime_environment(srv_path, port) if is_website else os.environ.copy()
            env["PORT"] = str(port)
            env["SERVER_PORT"] = str(port)
            env["HOST"] = "0.0.0.0"
            if is_website:
                runtime_name = srv.get("website_runtime")
                if runtime_name == "dotnet":
                    env["ASPNETCORE_URLS"] = f"http://0.0.0.0:{port}"
                    env.setdefault("ASPNETCORE_ENVIRONMENT", "Production")
                elif runtime_name == "java":
                    existing_java_opts = env.get("JAVA_TOOL_OPTIONS", "").strip()
                    env["JAVA_TOOL_OPTIONS"] = (existing_java_opts + " " if existing_java_opts else "") + f"-Dserver.port={port}"
                elif runtime_name == "ruby":
                    env.setdefault("RAILS_ENV", "production")
                    env.setdefault("RACK_ENV", "production")
                elif runtime_name == "elixir":
                    env.setdefault("MIX_ENV", "prod")
                    env["PHX_SERVER"] = "true"
            dotenv_root = os.path.abspath(os.path.join(srv_path, srv.get("site_root") or "")) if is_website else None
            _load_project_env_values(srv_path, env, extra_root=dotenv_root, log_file=log_file)
            if is_website and srv.get("website_runtime") == "php":
                env["MAZAGI_SITE_ROOT"] = os.path.abspath(os.path.join(srv_path, srv.get("site_root") or ""))

            if is_website:
                runtime = srv.get("website_runtime", "static")
                python_bin = sys.executable
                if runtime == "python":
                    site_root_for_python = os.path.abspath(os.path.join(srv_path, srv.get("site_root") or ""))
                    python_bin = ensure_python_environment(site_root_for_python, log_file, strict=True, env=env)
                cmd, working_dir = _website_start_command(srv, python_bin, port)
            elif server_type == "Node.js":
                auto_install_deps(srv_path, "Node.js", log_file, strict=True)
                node = shutil.which("node")
                if not node:
                    raise RuntimeError("Node.js غير مثبت على بيئة الاستضافة")
                cmd = [node, main_file]
                working_dir = srv_path
            elif server_type == "PHP":
                auto_install_deps(srv_path, "PHP", log_file, strict=True)
                php = shutil.which("php")
                if not php:
                    raise RuntimeError("PHP غير مثبت على بيئة الاستضافة")
                cmd = [php, "-S", f"0.0.0.0:{port}", "-t", srv_path]
                working_dir = srv_path
            else:
                python_bin = ensure_python_environment(srv_path, log_file, strict=True)
                cmd = [python_bin, "-u", main_file]
                working_dir = srv_path

            log_file.write("🧾 أمر التشغيل: " + " ".join(str(x) for x in cmd) + "\n")
            log_file.flush()

        with open(log_path, "a", encoding="utf-8") as stdout_log, open(error_path, "a", encoding="utf-8") as stderr_log:
            stderr_log.write(f"\n{run_marker}\n")
            stderr_log.flush()
            proc = subprocess.Popen(
                cmd, cwd=working_dir, stdout=stdout_log, stderr=stderr_log,
                env=env, preexec_fn=os.setsid if hasattr(os, "setsid") else None
            )

        # لا نعلن الحالة Running إلا بعد بقاء العملية واستجابة الخدمة فعلياً.
        deadline = time.monotonic() + (18 if is_website else 5)
        ready = False
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                break
            if is_website:
                if _tcp_port_is_open(port, timeout=0.35):
                    readiness_runtime = "python-fastapi" if srv.get("website_framework") == "fastapi" else srv.get("website_runtime", "static")
                    http_ok, http_detail = _website_http_is_ready(port, readiness_runtime, timeout=0.8)
                    if http_ok:
                        ready = True
                        break
            else:
                # للبوتات لا يلزم منفذ HTTP؛ ثبات العملية شرط أولي، والتوكن يُفحص عبر Telegram عند توفره.
                if time.monotonic() >= deadline - 1.5:
                    ready = proc.poll() is None
                    break
            time.sleep(0.25)

        if ready and is_bot_candidate and token:
            token_ok, token_message = _verify_telegram_token(token)
            with open(log_path, "a", encoding="utf-8") as lf:
                lf.write(("✅ " if token_ok else "❌ ") + token_message + "\n")
            if not token_ok:
                ready = False
                try:
                    if hasattr(os, "killpg"):
                        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                    else:
                        proc.terminate()
                    proc.wait(timeout=4)
                except Exception:
                    try: proc.kill()
                    except Exception: pass

        if not ready:
            try:
                if proc.poll() is None:
                    if hasattr(os, "killpg"):
                        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                    else:
                        proc.terminate()
                    proc.wait(timeout=4)
            except Exception:
                try: proc.kill()
                except Exception: pass
            srv["status"] = "Stopped"
            srv["pid"] = None
            srv.pop("pid_create_time", None)
            srv.pop("process_cwd", None)
            srv["provision_status"] = "failed" if srv.get("website_mode") else srv.get("provision_status")
            save_db(db)
            details = _tail_file(error_path) or _tail_file(log_path)
            reason = "توقفت العملية قبل التأكد من عملها" if proc.poll() is not None else "لم يستجب منفذ الموقع خلال المهلة"
            return False, f"❌ لم يتم تأكيد التشغيل: {reason}" + (f"\n{details}" if details else "")

        srv["status"] = "Running"
        srv["pid"] = proc.pid
        process_info = psutil.Process(proc.pid)
        srv["pid_create_time"] = process_info.create_time()
        srv["process_cwd"] = process_info.cwd()
        srv["start_time"] = time.time()
        if srv.get("website_mode"):
            srv["provision_status"] = "running"
            srv["provision_message"] = "تم تثبيت الاعتماديات والتحقق من استجابة الموقع"
        save_db(db)
        suffix = " وتم التحقق من Telegram API" if telegram_project and token else ""
        return True, "✅ تم التشغيل والتحقق من بقاء العملية" + suffix
    except Exception as e:
        if proc is not None:
            try:
                if proc.poll() is None:
                    if hasattr(os, "killpg"):
                        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                    else:
                        proc.terminate()
                    proc.wait(timeout=4)
            except Exception:
                try: proc.kill()
                except Exception: pass
        srv = db["servers"].get(folder)
        if srv:
            srv["status"] = "Stopped"
            srv["pid"] = None
            srv.pop("pid_create_time", None)
            srv.pop("process_cwd", None)
            if srv.get("website_mode"):
                srv["provision_status"] = "failed"
                srv["provision_message"] = str(e)
            save_db(db)
        return False, f"❌ فشل التشغيل: {e}"
    finally:
        lock.release()

# ============== إيقاف السيرفر ==============
def stop_server_process(folder):
    lock = _server_start_lock(folder)
    if not lock.acquire(timeout=22):
        return False
    try:
        srv = db["servers"].get(folder)
        if not srv:
            return False
        pid = srv.get("pid")
        if pid and _server_process_is_alive(srv):
            _terminate_pid_tree(pid, timeout=3)
        still_alive = _server_process_is_alive(srv)
        if still_alive:
            return False
        srv["status"] = "Stopped"
        srv["pid"] = None
        srv.pop("pid_create_time", None)
        srv.pop("process_cwd", None)
        srv.pop("restart_after", None)
        srv["restart_attempts"] = 0
        save_db(db)
        return True
    finally:
        lock.release()


def restart_server(folder):
    if not stop_server_process(folder):
        return False, "تعذر إيقاف العملية الحالية بأمان؛ لم تتم إعادة التشغيل"
    time.sleep(1)
    return start_server_process(folder)

# ============== مراقبة العمليات ==============
def process_monitor():
    """Monitor projects and prevent endless crash/restart loops."""
    while True:
        try:
            now = time.time()
            for folder, srv in list(db.get("servers", {}).items()):
                status = srv.get("status", "Stopped")
                pid = srv.get("pid")
                if status == "Running" and pid and not _server_process_is_alive(srv):
                    started = float(srv.get("start_time") or 0)
                    attempts = int(srv.get("restart_attempts") or 0)
                    if started and now - started > 120:
                        attempts = 0
                    attempts += 1
                    srv["status"] = "Stopped"
                    srv["pid"] = None
                    srv.pop("pid_create_time", None)
                    srv.pop("process_cwd", None)
                    srv["restart_attempts"] = attempts
                    if attempts >= 3:
                        srv.pop("restart_after", None)
                        srv["provision_status"] = "failed"
                        srv["provision_message"] = "توقف المشروع بعد 3 محاولات إعادة تشغيل؛ أوقفنا المحاولات المتكررة حتى لا يبقى في حلقة أعطال"
                        try:
                            with open(os.path.join(srv.get("path", ""), "errors.log"), "a", encoding="utf-8") as ef:
                                ef.write("\n❌ تم إيقاف الإعادة التلقائية بعد 3 محاولات فاشلة\n")
                        except Exception:
                            pass
                    else:
                        srv["restart_after"] = now + min(5 * attempts, 20)
                        srv["provision_message"] = f"العملية توقفت؛ إعادة محاولة {attempts}/3 مجدولة"
                    save_db(db)

                restart_after = srv.get("restart_after")
                if status == "Stopped" and restart_after and now >= float(restart_after):
                    srv.pop("restart_after", None)
                    save_db(db)
                    ok, message = start_server_process(folder)
                    if not ok:
                        attempts = int(srv.get("restart_attempts") or 0) + 1
                        srv["restart_attempts"] = attempts
                        if attempts >= 3:
                            srv["provision_status"] = "failed"
                            srv["provision_message"] = "فشلت 3 محاولات إعادة تشغيل: " + message
                        else:
                            srv["restart_after"] = time.time() + min(5 * attempts, 20)
                            srv["provision_message"] = message
                        save_db(db)
                    else:
                        srv["provision_message"] = "تمت إعادة التشغيل والتحقق من العملية"
                        save_db(db)
        except Exception as exc:
            print(f"⚠️ process monitor: {exc}")
        time.sleep(5)

threading.Thread(target=process_monitor, daemon=True).start()

# ============== دوال مساعدة ==============
def get_current_user():
    if "username" in session:
        return db["users"].get(session["username"])
    return None

def get_user_servers_dir(username):
    path = os.path.join(USERS_DIR, username, "SERVERS")
    os.makedirs(path, exist_ok=True)
    return path

def is_admin(username):
    if username == ADMIN_USERNAME:
        return True
    u = db["users"].get(username)
    return u.get("is_admin", False) if u else False

def get_public_ip():
    try:
        return requests.get('https://api.ipify.org', timeout=3).text
    except Exception:
        return "127.0.0.1"

def generate_api_key():
    return secrets.token_urlsafe(32)

def get_user_by_api_key(api_key):
    for username, udata in db["users"].items():
        if udata.get("api_key") == api_key:
            return username, udata
    return None, None

def uptime_str(start_time):
    if not start_time:
        return "0 ثانية"
    diff = time.time() - start_time
    days = int(diff // 86400)
    hours = int((diff % 86400) // 3600)
    mins = int((diff % 3600) // 60)
    parts = []
    if days > 0: parts.append(f"{days} يوم")
    if hours > 0: parts.append(f"{hours} ساعة")
    if mins > 0: parts.append(f"{mins} دقيقة")
    return " و ".join(parts) if parts else "أقل من دقيقة"

def _check_admin_access():
    if "username" in session and is_admin(session["username"]):
        return True
    api_key = None
    if request.is_json:
        try:
            api_key = request.get_json().get("api_key")
        except Exception:
            pass
    if not api_key:
        api_key = request.args.get("api_key")
    if api_key:
        username, user = get_user_by_api_key(api_key)
        if username and is_admin(username):
            return True
    return False

# ============== الصفحات ==============
@app.route('/')
def home():
    if 'username' not in session:
        return redirect('/login')
    return redirect('/dashboard')

@app.route('/login')
def login_page():
    if 'username' in session:
        return redirect('/')
    return send_from_directory(BASE_DIR, 'login.html')

@app.route('/dashboard')
def dashboard():
    if 'username' not in session:
        return redirect('/login')
    return send_from_directory(BASE_DIR, 'index.html')

@app.route('/admin')
def admin_panel():
    if 'username' not in session or not is_admin(session['username']):
        return redirect('/login')
    return send_from_directory(BASE_DIR, 'admin_panel.html')

# ============== API المصادقة ==============
@app.route('/api/register', methods=['POST'])
def api_register():
    data = request.get_json()
    username = data.get("username", "").strip()
    password = data.get("password", "").strip()
    telegram_id = data.get("telegram_id", "").strip()

    if not username or not password:
        return jsonify({"success": False, "message": "جميع الحقول مطلوبة"})
    if len(username) < 3:
        return jsonify({"success": False, "message": "اسم المستخدم 3 أحرف على الأقل"})
    if len(password) < 4:
        return jsonify({"success": False, "message": "كلمة المرور 4 أحرف على الأقل"})
    if username in db["users"]:
        return jsonify({"success": False, "message": "اسم المستخدم موجود بالفعل"})
    if username == ADMIN_USERNAME:
        return jsonify({"success": False, "message": "لا يمكن استخدام هذا الاسم"})

    db["users"][username] = {
        "password": hashlib.sha256(password.encode()).hexdigest(),
        "is_admin": False,
        "created_at": str(datetime.now()),
        "max_servers": db["plans"]["free"]["max_servers"],
        "expiry_days": 365,
        "last_login": None,
        "telegram_id": telegram_id if telegram_id else None,
        "api_key": None,
        "storage_limit": db["plans"]["free"]["storage"],
        "plan": "free",
        "status": "pending"
    }
    save_db(db)

    user_dir = os.path.join(USERS_DIR, username)
    os.makedirs(user_dir, exist_ok=True)
    os.makedirs(os.path.join(user_dir, "SERVERS"), exist_ok=True)

    admin_msg = (
        f"🔔 *طلب تسجيل جديد في مزاجي!*\n"
        f"👤 المستخدم: `{username}`\n"
        f"📅 {datetime.now().strftime('%Y-%m-%d %H:%M')}\n"
        f"📱 تليجرام: {telegram_id or 'غير مرتبط'}\n\n"
        f"للقبول: `/approve_{username}`\n"
        f"للرفض: `/reject_{username}`"
    )
    threading.Thread(
        target=notify_admin,
        args=(admin_msg,),
        daemon=True
    ).start()

    return jsonify({
        "success": True,
        "message": "✅ تم إرسال طلب التسجيل للمطور. سيتم إعلامك عند الموافقة."
    })

@app.route('/api/login', methods=['POST'])
def api_login():
    data = request.get_json()
    username = data.get("username", "").strip()
    password = data.get("password", "").strip()

    if username == ADMIN_USERNAME and password == ADMIN_PASSWORD_RAW:
        session.clear()
        session['username'] = username
        session.permanent = True
        db["users"][ADMIN_USERNAME]["last_login"] = str(datetime.now())
        save_db(db)
        return jsonify({"success": True, "redirect": "/dashboard", "is_admin": True})

    user = db["users"].get(username)
    if not user:
        return jsonify({"success": False, "message": "المستخدم غير موجود"})
    
    if user.get("status") == "pending":
        return jsonify({"success": False, "message": "⏳ حسابك في انتظار موافقة المطور"})
    if user.get("status") == "rejected":
        return jsonify({"success": False, "message": "❌ تم رفض حسابك من قبل المطور"})
    
    if user["password"] == hashlib.sha256(password.encode()).hexdigest():
        session.clear()
        session['username'] = username
        session.permanent = True
        user["last_login"] = str(datetime.now())
        save_db(db)
        return jsonify({"success": True, "redirect": "/dashboard", "is_admin": False})

    return jsonify({"success": False, "message": "بيانات غير صحيحة"})

@app.route('/api/logout', methods=['GET', 'POST'])
def api_logout():
    session.clear()
    response = make_response(jsonify({"success": True}))
    response.set_cookie(app.config['SESSION_COOKIE_NAME'], '', expires=0)
    return response

@app.route('/api/current_user')
def api_current_user():
    if "username" in session:
        u = db["users"].get(session["username"])
        if u:
            return jsonify({
                "success": True,
                "username": session["username"],
                "is_admin": u.get("is_admin", False) or session["username"] == ADMIN_USERNAME,
                "plan": u.get("plan", "free"),
                "status": u.get("status", "approved"),
                "api_key": u.get("api_key")
            })
    return jsonify({"success": False})

# ============== دوال قبول ورفض المستخدمين ==============
@app.route('/api/admin/approve-user', methods=['POST'])
def approve_user():
    if 'username' not in session or not is_admin(session['username']):
        return jsonify({"success": False, "message": "غير مصرح"}), 403
    
    data = request.get_json()
    username = data.get("username", "").strip()
    
    if not username:
        return jsonify({"success": False, "message": "اسم المستخدم مطلوب"})
    
    if username not in db["users"]:
        return jsonify({"success": False, "message": "المستخدم غير موجود"})
    
    user = db["users"][username]
    user["status"] = "approved"
    save_db(db)
    
    tg_id = user.get("telegram_id")
    if tg_id:
        msg = (
            f"🎉 *تم قبول حسابك في مزاجي!*\n"
            f"👤 المستخدم: `{username}`\n"
            f"✅ يمكنك الآن تسجيل الدخول واستخدام خدماتنا.\n\n"
            f"🔗 {ADMIN_TELEGRAM_USERNAME}"
        )
        threading.Thread(target=notify_user, args=(tg_id, msg), daemon=True).start()
    
    notify_admin(f"✅ تم قبول المستخدم `{username}`")
    
    return jsonify({"success": True, "message": f"✅ تم قبول المستخدم {username}"})

@app.route('/api/admin/reject-user', methods=['POST'])
def reject_user():
    if 'username' not in session or not is_admin(session['username']):
        return jsonify({"success": False, "message": "غير مصرح"}), 403
    
    data = request.get_json()
    username = data.get("username", "").strip()
    
    if not username:
        return jsonify({"success": False, "message": "اسم المستخدم مطلوب"})
    
    if username not in db["users"]:
        return jsonify({"success": False, "message": "المستخدم غير موجود"})
    
    user = db["users"][username]
    user["status"] = "rejected"
    save_db(db)
    
    tg_id = user.get("telegram_id")
    if tg_id:
        msg = (
            f"❌ *تم رفض حسابك في مزاجي*\n"
            f"👤 المستخدم: `{username}`\n"
            f"للتواصل مع الدعم: {ADMIN_TELEGRAM_USERNAME}"
        )
        threading.Thread(target=notify_user, args=(tg_id, msg), daemon=True).start()
    
    notify_admin(f"❌ تم رفض المستخدم `{username}`")
    
    return jsonify({"success": True, "message": f"❌ تم رفض المستخدم {username}"})

@app.route('/api/admin/pending-users', methods=['GET'])
def get_pending_users():
    if 'username' not in session or not is_admin(session['username']):
        return jsonify({"success": False, "message": "غير مصرح"}), 403
    
    pending = []
    for username, data in db["users"].items():
        if data.get("status") == "pending" and username != ADMIN_USERNAME:
            pending.append({
                "username": username,
                "created_at": data.get("created_at"),
                "telegram_id": data.get("telegram_id"),
                "plan": data.get("plan", "free")
            })
    
    return jsonify({"success": True, "users": pending})

# ============== أوامر البوت للقبول والرفض ==============
@app.route('/webhook', methods=['POST'])
def telegram_webhook():
    data = request.get_json()
    
    if 'message' not in data:
        return jsonify({"status": "ok"})
    
    msg = data['message']
    chat_id = msg.get('chat', {}).get('id')
    text = msg.get('text', '').strip()
    
    if str(chat_id) != str(ADMIN_TELEGRAM_ID):
        return jsonify({"status": "ok"})
    
    if text.startswith('/approve_'):
        username = text.replace('/approve_', '').strip()
        if username in db["users"] and db["users"][username].get("status") == "pending":
            db["users"][username]["status"] = "approved"
            save_db(db)
            
            tg_id = db["users"][username].get("telegram_id")
            if tg_id:
                msg = (
                    f"🎉 *تم قبول حسابك في مزاجي!*\n"
                    f"👤 المستخدم: `{username}`\n"
                    f"✅ يمكنك الآن تسجيل الدخول."
                )
                threading.Thread(target=notify_user, args=(tg_id, msg), daemon=True).start()
            
            requests.post(
                f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                json={"chat_id": chat_id, "text": f"✅ تم قبول المستخدم `{username}`"},
                timeout=10
            )
        else:
            requests.post(
                f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                json={"chat_id": chat_id, "text": f"❌ المستخدم `{username}` غير موجود أو غير معلق"},
                timeout=10
            )
    
    elif text.startswith('/reject_'):
        username = text.replace('/reject_', '').strip()
        if username in db["users"] and db["users"][username].get("status") == "pending":
            db["users"][username]["status"] = "rejected"
            save_db(db)
            
            tg_id = db["users"][username].get("telegram_id")
            if tg_id:
                msg = (
                    f"❌ *تم رفض حسابك في مزاجي*\n"
                    f"👤 المستخدم: `{username}`\n"
                    f"للتواصل مع الدعم: {ADMIN_TELEGRAM_USERNAME}"
                )
                threading.Thread(target=notify_user, args=(tg_id, msg), daemon=True).start()
            
            requests.post(
                f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                json={"chat_id": chat_id, "text": f"❌ تم رفض المستخدم `{username}`"},
                timeout=10
            )
        else:
            requests.post(
                f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                json={"chat_id": chat_id, "text": f"❌ المستخدم `{username}` غير موجود أو غير معلق"},
                timeout=10
            )
    
    return jsonify({"status": "ok"})

@app.route('/api/bot/set_webhook', methods=['GET', 'POST'])
def set_webhook():
    base_url = request.host_url.rstrip('/')
    webhook_url = f"{base_url}/webhook"
    
    try:
        response = requests.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/setWebhook",
            json={"url": webhook_url}
        )
        return jsonify(response.json())
    except Exception as e:
        return jsonify({"success": False, "message": str(e)})

# ============== API Key ==============
@app.route('/api/create_api_key', methods=['POST'])
def create_api_key():
    if 'username' not in session:
        return jsonify({"success": False, "message": "غير مصرح"}), 401
    username = session['username']
    user = db.get("users", {}).get(username)
    if not user:
        return jsonify({"success": False, "message": "المستخدم غير موجود"}), 404
    old_key = user.get("api_key")
    new_key = generate_api_key()
    user["api_key"] = new_key
    if not save_db(db):
        user["api_key"] = old_key
        return jsonify({"success": False, "message": "تعذر حفظ مفتاح API"}), 500
    return jsonify({"success": True, "api_key": new_key, "message": "تم إنشاء مفتاح API"})

@app.route('/api/revoke_api_key', methods=['POST'])
def revoke_api_key():
    if 'username' not in session:
        return jsonify({"success": False, "message": "غير مصرح"}), 401
    user = db.get("users", {}).get(session['username'])
    if not user:
        return jsonify({"success": False, "message": "المستخدم غير موجود"}), 404
    old_key = user.get("api_key")
    user["api_key"] = None
    if not save_db(db):
        user["api_key"] = old_key
        return jsonify({"success": False, "message": "تعذر حفظ إبطال المفتاح"}), 500
    return jsonify({"success": True, "message": "تم إبطال مفتاح API؛ لم يعد صالحاً"})

@app.route('/api/link_telegram', methods=['POST'])
def link_telegram():
    if 'username' not in session:
        return jsonify({"success": False, "message": "غير مصرح"}), 401
    data = request.get_json()
    tg_id = str(data.get('telegram_id', ''))
    if not tg_id:
        return jsonify({"success": False, "message": "معرف تليجرام مطلوب"})
    db["users"][session['username']]["telegram_id"] = tg_id
    save_db(db)
    return jsonify({"success": True, "message": "تم ربط حساب التليجرام"})

# ============== API الخطط ==============
@app.route('/api/plans')
def get_plans():
    return jsonify({"success": True, "plans": db.get("plans", {})})

@app.route('/api/user/upgrade', methods=['POST'])
def upgrade_plan():
    if 'username' not in session:
        return jsonify({"success": False, "message": "غير مصرح"}), 401
    data = request.get_json()
    plan_id = data.get("plan_id")
    if not plan_id or plan_id not in db.get("plans", {}):
        return jsonify({"success": False, "message": "خطة غير موجودة"})
    
    plan = db["plans"][plan_id]
    username = session['username']
    user = db["users"][username]
    
    user["plan"] = plan_id
    user["max_servers"] = plan["max_servers"]
    user["storage_limit"] = plan["storage"]
    
    save_db(db)
    
    threading.Thread(
        target=notify_admin,
        args=(
            f"💎 *ترقية خطة جديدة!*\n"
            f"👤 المستخدم: `{username}`\n"
            f"📦 الخطة: {plan['name']}\n"
            f"💰 السعر: {plan['price']}$",
        ),
        daemon=True
    ).start()
    
    return jsonify({"success": True, "message": f"✅ تم ترقية حسابك إلى {plan['name']}"})

# ============== API الإدارة - المستخدمون ==============
@app.route('/api/admin/users')
def admin_users():
    if not _check_admin_access():
        return jsonify({"success": False}), 403
    users_list = []
    for uname, udata in db["users"].items():
        users_list.append({
            "username": uname,
            "is_admin": udata.get("is_admin", False),
            "created_at": udata.get("created_at"),
            "last_login": udata.get("last_login"),
            "max_servers": udata.get("max_servers", 1),
            "expiry_days": udata.get("expiry_days", 365),
            "telegram_id": udata.get("telegram_id"),
            "api_key": udata.get("api_key"),
            "plan": udata.get("plan", "free"),
            "status": udata.get("status", "approved")
        })
    return jsonify({"success": True, "users": users_list})

@app.route('/api/admin/create-user', methods=['POST'])
def admin_create_user():
    if not _check_admin_access():
        return jsonify({"success": False}), 403
    data = request.get_json()
    username = data.get("username", "").strip()
    password = data.get("password", "").strip()
    max_servers = int(data.get("max_servers", 2))
    expiry_days = int(data.get("expiry_days", 365))
    if not username or not password:
        return jsonify({"success": False, "message": "جميع الحقول مطلوبة"})
    if username in db["users"]:
        return jsonify({"success": False, "message": "المستخدم موجود"})
    db["users"][username] = {
        "password": hashlib.sha256(password.encode()).hexdigest(),
        "is_admin": False,
        "created_at": str(datetime.now()),
        "max_servers": max_servers,
        "expiry_days": expiry_days,
        "last_login": None,
        "telegram_id": None,
        "api_key": None,
        "storage_limit": 512000,
        "plan": "free",
        "status": "approved"
    }
    save_db(db)
    user_dir = os.path.join(USERS_DIR, username)
    os.makedirs(user_dir, exist_ok=True)
    os.makedirs(os.path.join(user_dir, "SERVERS"), exist_ok=True)
    return jsonify({"success": True, "message": "✅ تم إنشاء الحساب"})

@app.route('/api/admin/delete-user', methods=['POST'])
def admin_delete_user():
    if not _check_admin_access():
        return jsonify({"success": False}), 403
    data = request.get_json()
    username = data.get("username", "").strip()
    if not username or username == ADMIN_USERNAME:
        return jsonify({"success": False, "message": "لا يمكن حذف هذا المستخدم"})
    if username in db["users"]:
        for fid in [fid for fid, srv in db["servers"].items() if srv["owner"] == username]:
            stop_server_process(fid)
            if os.path.exists(db["servers"][fid]["path"]):
                shutil.rmtree(db["servers"][fid]["path"], ignore_errors=True)
            del db["servers"][fid]
        user_dir = os.path.join(USERS_DIR, username)
        if os.path.exists(user_dir):
            shutil.rmtree(user_dir, ignore_errors=True)
        del db["users"][username]
        save_db(db)
        return jsonify({"success": True, "message": f"🗑 تم حذف المستخدم {username}"})
    return jsonify({"success": False, "message": "المستخدم غير موجود"})

@app.route('/api/admin/update-user', methods=['POST'])
def admin_update_user():
    if not _check_admin_access():
        return jsonify({"success": False}), 403
    data = request.get_json()
    username = data.get("username", "").strip()
    if username not in db["users"]:
        return jsonify({"success": False, "message": "المستخدم غير موجود"})
    u = db["users"][username]
    if "max_servers" in data:
        u["max_servers"] = int(data["max_servers"])
    if "expiry_days" in data:
        u["expiry_days"] = int(data["expiry_days"])
    if "is_admin" in data:
        u["is_admin"] = bool(data["is_admin"])
    if "storage_limit" in data:
        u["storage_limit"] = int(data["storage_limit"])
    save_db(db)
    return jsonify({"success": True, "message": f"✅ تم تحديث {username}"})

# ============== API النظام ==============
@app.route('/api/system/metrics')
def get_metrics():
    return jsonify({
        "cpu": psutil.cpu_percent(),
        "memory": psutil.virtual_memory().percent,
        "disk": psutil.disk_usage('/').percent
    })

@app.route('/api/ping', methods=['GET', 'POST'])
def ping():
    return jsonify({"status": "pong", "timestamp": str(datetime.now())})

# ============== السيرفرات ==============

# ============== زر فتح السيرفر: بوت تليجرام أو موقع ==============
def find_telegram_bot_token(srv_path: str):
    """يبحث عن توكن بوت تليجرام داخل ملفات السيرفر بدون تغيير الملفات."""
    token_re = re.compile(r'(?<![A-Za-z0-9:_-])\d{6,12}:[A-Za-z0-9_-]{30,50}(?![A-Za-z0-9_-])')
    skip_ext = {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.zip', '.pyc', '.db', '.sqlite', '.sqlite3'}
    try:
        for root, dirs, files in os.walk(srv_path):
            dirs[:] = [d for d in dirs if d not in {'.venv', 'venv', 'node_modules', '__pycache__'}]
            for filename in files:
                if os.path.splitext(filename)[1].lower() in skip_ext:
                    continue
                path = os.path.join(root, filename)
                try:
                    if os.path.getsize(path) > 2 * 1024 * 1024:
                        continue
                    with open(path, 'r', encoding='utf-8', errors='ignore') as fh:
                        text = fh.read()
                    match = token_re.search(text)
                    if match:
                        return match.group(0)
                except Exception:
                    continue
    except Exception:
        pass
    return None

def get_server_open_url(folder: str, srv: dict):
    """إرجاع رابط فتح مناسب للسيرفر."""
    if srv.get("website_mode"):
        base = request.host_url.rstrip("/")
        return {"kind": "website", "url": f"{base}/site/{quote(folder, safe='')}/", "label": "فتح الموقع"}
    token = find_telegram_bot_token(srv.get("path", ""))
    if token:
        try:
            tg = requests.get(
                f"https://api.telegram.org/bot{token}/getMe",
                timeout=8
            ).json()
            username = (tg.get("result") or {}).get("username")
            if username:
                return {
                    "kind": "telegram",
                    "url": f"https://t.me/{username}",
                    "label": "فتح"
                }
        except Exception:
            pass

    # أي سيرفر لا يحتوي توكن بوت يُعامل كموقع ويب.
    # يتم تمرير الموقع من خلال نفس تطبيق مزاجي حتى لا نحتاج منفذاً عاماً إضافياً.
    if srv.get("port"):
        base = request.host_url.rstrip("/")
        return {
            "kind": "website",
            "url": f"{base}/site/{quote(folder, safe='')}/",
            "label": "فتح"
        }
    return None

@app.route('/api/server/open/<folder>')
def server_open(folder):
    if "username" not in session:
        return jsonify({"success": False, "message": "غير مصرح"}), 401
    srv = db["servers"].get(folder)
    if not srv or srv.get("owner") != session["username"]:
        return jsonify({"success": False, "message": "غير مصرح"}), 403

    result = get_server_open_url(folder, srv)
    if not result:
        return jsonify({"success": False, "message": "تعذر تحديد رابط الفتح"}), 404

    return jsonify({"success": True, **result})

@app.route('/site/<folder>/', defaults={'subpath': ''}, methods=['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'])
@app.route('/site/<folder>/<path:subpath>', methods=['GET', 'HEAD', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'])
def proxy_user_site(folder, subpath):
    """وكيل بسيط لعرض مواقع السيرفرات من خلال رابط فتح واحد."""
    srv = db["servers"].get(unquote(folder))
    if not srv or not srv.get("port"):
        return "الموقع غير متاح", 404

    # Published Website projects are public; ordinary bot/server consoles remain private.
    if not srv.get("website_mode") and srv.get("owner") != session.get("username"):
        return "غير مصرح", 403

    if srv.get("status") != "Running":
        return "الموقع متوقف حالياً. شغّل السيرفر ثم اضغط فتح مرة أخرى.", 503

    target_path = "/" + subpath
    if request.query_string:
        target_path += "?" + request.query_string.decode("utf-8", errors="ignore")

    try:
        upstream = requests.request(
            method=request.method,
            url=f"http://127.0.0.1:{int(srv['port'])}{target_path}",
            headers={
                **{k: v for k, v in request.headers.items()
                   if k.lower() not in {"host", "content-length", "cookie"}},
                "X-Forwarded-Prefix": f"/site/{quote(unquote(folder), safe='')}",
                "X-Forwarded-Proto": request.scheme,
                "X-Forwarded-Host": request.host,
            },
            data=request.get_data(),
            cookies={k: v for k, v in request.cookies.items() if k != app.config["SESSION_COOKIE_NAME"]},
            allow_redirects=False,
            timeout=30,
            stream=True
        )

        excluded = {"content-encoding", "content-length", "transfer-encoding", "connection"}
        headers = [(k, v) for k, v in upstream.headers.items()
                   if k.lower() not in excluded and k.lower() != "set-cookie"]
        prefix = f"/site/{quote(unquote(folder), safe='')}/"
        content_type = upstream.headers.get("Content-Type", "").lower()

        from flask import Response
        if any(kind in content_type for kind in ("text/html", "text/css", "javascript", "application/json", "text/plain")):
            body = upstream.content.decode("utf-8", errors="replace")
            # Rewrite root-absolute paths in HTML and CSS for this site's URL prefix.
            if "text/html" in content_type:
                body = re.sub(r"((?:href|src|action)\s*=\s*[\"'])/(?!/)", lambda m: m.group(1) + prefix, body, flags=re.IGNORECASE)
                body = re.sub(r"url\(\s*([\"']?)/(?!/)", lambda m: "url(" + m.group(1) + prefix, body, flags=re.IGNORECASE)
            elif "text/css" in content_type:
                body = re.sub(r"url\(\s*([\"']?)/(?!/)", lambda m: "url(" + m.group(1) + prefix, body, flags=re.IGNORECASE)
            elif "javascript" in content_type or "application/json" in content_type:
                # Common SPA/API paths such as fetch('/api/login') need to be proxied too.
                body = re.sub(r"([\"'`])/(?![/])", lambda m: m.group(1) + prefix, body)
            response = Response(body, status=upstream.status_code, headers=headers)
        else:
            response = Response(upstream.iter_content(chunk_size=8192),
                                status=upstream.status_code,
                                headers=headers)

        # Isolate each hosted site's own session cookie to its URL prefix.
        cookie_headers = []
        try:
            cookie_headers = upstream.raw.headers.getlist("Set-Cookie")
        except Exception:
            single_cookie = upstream.headers.get("Set-Cookie")
            if single_cookie:
                cookie_headers = [single_cookie]
        for cookie_header in cookie_headers:
            cookie = re.sub(r";\s*Path=/", "; Path=" + prefix.rstrip("/"), cookie_header, flags=re.IGNORECASE)
            if not re.search(r";\s*Path=", cookie, re.IGNORECASE):
                cookie += "; Path=" + prefix.rstrip("/")
            response.headers.add("Set-Cookie", cookie)

        location = response.headers.get("Location")
        if location and location.startswith("/") and not location.startswith("//"):
            response.headers["Location"] = prefix + location.lstrip("/")
        response.headers["Cache-Control"] = response.headers.get("Cache-Control", "no-store")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.call_on_close(upstream.close)
        return response
    except Exception as e:
        return f"تعذر فتح الموقع: {e}", 502

@app.route('/api/servers')
def list_servers():
    if "username" not in session:
        return jsonify({"success": False}), 401
    user_servers = []
    total_disk_used_mb = 0.0
    for folder, srv in db["servers"].items():
        if srv["owner"] == session["username"]:
            disk_used = 0
            if os.path.exists(srv["path"]):
                try:
                    for root, dirs, files in os.walk(srv["path"]):
                        for f in files:
                            fp = os.path.join(root, f)
                            try:
                                disk_used += os.path.getsize(fp)
                            except Exception:
                                pass
                except Exception:
                    pass
            disk_used_mb = round(disk_used / (1024 * 1024), 2)
            total_disk_used_mb += disk_used_mb
            user_servers.append({
                "folder": folder,
                "title": srv["name"],
                "subtitle": f"سيرفر {srv.get('type', 'Python')}",
                "type": srv.get("type", "Python"),
                "startup_file": srv.get("startup_file", ""),
                "status": srv.get("status", "Stopped"),
                "uptime": uptime_str(srv.get("start_time")) if srv.get("status") == "Running" else "0 ثانية",
                "port": srv.get("port", "N/A"),
                "plan": srv.get("plan", "free"),
                "storage_limit": srv.get("storage_limit", 100),
                "ram_limit": srv.get("ram_limit", 256),
                "cpu_limit": srv.get("cpu_limit", 0.5),
                "disk_used": disk_used_mb,
                "can_open": bool(srv.get("port")),
                "open_kind": "website" if srv.get("website_mode") else ("telegram" if find_telegram_bot_token(srv.get("path", "")) else "website"),
                "provision_status": srv.get("provision_status", "idle"),
                "provision_message": srv.get("provision_message", ""),
                "website_runtime": srv.get("website_runtime")
            })
    user = db["users"].get(session["username"], {})
    return jsonify({
        "success": True,
        "servers": user_servers,
        "stats": {
            "used": len(user_servers),
            "total": user.get("max_servers", 2),
            "expiry": user.get("expiry_days", 365),
            "disk_used": round(total_disk_used_mb, 2),
            "disk_total": user.get("storage_limit", 512000),
        }
    })

@app.route('/api/server/add', methods=['POST'])
def add_server():
    if "username" not in session:
        return jsonify({"success": False, "message": "غير مصرح"}), 401
    user = db["users"].get(session["username"])
    if not user:
        return jsonify({"success": False, "message": "مستخدم غير موجود"})
    
    user_srv_count = len([s for s in db["servers"].values() if s["owner"] == session["username"]])
    if user_srv_count >= user.get("max_servers", 2):
        return jsonify({"success": False, "message": f"وصلت للحد الأقصى ({user.get('max_servers', 2)}) سيرفر."})
    
    data = request.get_json()
    name = data.get("name", "").strip()
    if not name:
        return jsonify({"success": False, "message": "الرجاء إدخال اسم للسيرفر"})
    
    server_type = data.get("server_type", "Python")
    if server_type not in ("Python", "Node.js", "PHP"):
        server_type = "Python"
    
    plan_id = user.get("plan", "free")
    plan = db["plans"].get(plan_id, db["plans"]["free"])
    
    folder = f"{session['username']}_{re.sub(r'[^a-zA-Z0-9]', '', name)}_{int(time.time())}"
    path = os.path.join(get_user_servers_dir(session["username"]), folder)
    os.makedirs(path, exist_ok=True)
    assigned_port = get_assigned_port()
    
    db["servers"][folder] = {
        "name": name,
        "owner": session["username"],
        "path": path,
        "type": server_type,
        "status": "Stopped",
        "created_at": str(datetime.now()),
        "startup_file": "",
        "pid": None,
        "port": assigned_port,
        "plan": plan_id,
        "storage_limit": plan["storage"],
        "ram_limit": plan["ram"],
        "cpu_limit": plan["cpu"]
    }
    save_db(db)
    return jsonify({"success": True, "message": f"✅ تم إنشاء الخادم {name}"})

@app.route('/api/server/action/<folder>/<action>', methods=['POST'])
def server_action(folder, action):
    if "username" not in session:
        return jsonify({"success": False}), 401
    srv = db["servers"].get(folder)
    if not srv or srv["owner"] != session["username"]:
        return jsonify({"success": False, "message": "غير مصرح"})
    if action == "start":
        ok, msg = start_server_process(folder)
        if ok and srv.get("website_mode"):
            report = _diagnose_website(folder)
            if not report.get("ok"):
                stop_server_process(folder)
                ok = False
                msg = "الموقع بدأ لكن فشل الفحص التفصيلي: " + "؛ ".join(report.get("errors", [])[:4])
        return jsonify({"success": ok, "message": msg, "diagnostics": srv.get("website_diagnostics", {})})
    elif action == "stop":
        ok = stop_server_process(folder)
        return jsonify({"success": ok, "message": "🛑 تم الإيقاف" if ok else "تعذر إيقاف العملية"})
    elif action == "restart":
        ok, msg = restart_server(folder)
        if ok and srv.get("website_mode"):
            report = _diagnose_website(folder)
            if not report.get("ok"):
                stop_server_process(folder)
                ok = False
                msg = "إعادة التشغيل تمت لكن فشل الفحص التفصيلي: " + "؛ ".join(report.get("errors", [])[:4])
        return jsonify({"success": ok, "message": msg, "diagnostics": srv.get("website_diagnostics", {})})
    elif action == "delete":
        if not stop_server_process(folder):
            return jsonify({"success": False, "message": "تعذر إيقاف العملية؛ لم يتم حذف المشروع"}), 409
        if os.path.exists(srv["path"]):
            shutil.rmtree(srv["path"], ignore_errors=True)
        del db["servers"][folder]
        save_db(db)
        return jsonify({"success": True, "message": "🗑 تم الحذف"})
    return jsonify({"success": False})

@app.route('/api/server/stats/<folder>')
def get_server_stats(folder):
    if "username" not in session:
        return jsonify({"success": False}), 401
    srv = db["servers"].get(folder)
    if not srv or srv["owner"] != session["username"]:
        return jsonify({"success": False})
    status = srv.get("status", "Stopped")
    logs = "لا توجد مخرجات بعد"
    log_path = os.path.join(srv["path"], "out.log")
    if os.path.exists(log_path):
        try:
            with open(log_path, 'r', encoding='utf-8', errors='ignore') as f:
                lines = f.read().split('\n')
                logs = '\n'.join(lines[-500:])
        except Exception:
            pass
    errors = ""
    error_path = os.path.join(srv["path"], "errors.log")
    if os.path.exists(error_path):
        try:
            with open(error_path, 'r', encoding='utf-8', errors='ignore') as f:
                content = f.read().strip()
                if content:
                    errors = '\n'.join(content.split('\n')[-50:])
        except Exception:
            pass
    mem_info = "0 MB"
    if srv.get("pid") and status == "Running":
        try:
            p = psutil.Process(srv["pid"])
            mem_info = f"{p.memory_info().rss / (1024*1024):.1f} MB"
        except Exception:
            pass
    return jsonify({
        "success": True,
        "status": status,
        "logs": logs,
        "errors": errors,
        "mem": mem_info,
        "uptime": uptime_str(srv.get("start_time")) if status == "Running" else "0 ثانية",
        "port": srv.get("port", "--"),
        "ip": get_public_ip(),
        "type": srv.get("type", "Python")
    })

# ============== الملفات ==============
@app.route('/api/files/list/<folder>')
def list_server_files(folder):
    if "username" not in session:
        return jsonify([]), 401
    srv = db["servers"].get(folder)
    if not srv or srv["owner"] != session["username"]:
        return jsonify([]), 403
    base = os.path.abspath(srv["path"])
    files = []
    try:
        for root, dirs, names in os.walk(base):
            dirs[:] = [d for d in dirs if d not in ['__pycache__', '.git', '.venv', 'venv']]
            rel_root = os.path.relpath(root, base)
            rel_root = '' if rel_root == '.' else rel_root.replace(os.sep, '/')
            for name in dirs + names:
                if name in ['out.log', 'server.log', 'meta.json', 'errors.log']:
                    continue
                full = os.path.join(root, name)
                rel = os.path.join(rel_root, name).replace(os.sep, '/') if rel_root else name
                try:
                    stat = os.stat(full)
                    size_bytes = stat.st_size if os.path.isfile(full) else 0
                    if size_bytes < 1024:
                        size_str = f"{size_bytes} B"
                    elif size_bytes < 1024 * 1024:
                        size_str = f"{size_bytes/1024:.1f} KB"
                    else:
                        size_str = f"{size_bytes/(1024*1024):.1f} MB"
                    files.append({
                        "name": rel,
                        "size": size_str,
                        "is_dir": os.path.isdir(full),
                        "modified": datetime.fromtimestamp(stat.st_mtime).strftime('%Y-%m-%d %H:%M'),
                        "is_zip": rel.lower().endswith('.zip')
                    })
                except OSError:
                    continue
    except Exception as exc:
        return jsonify({"success": False, "message": str(exc)}), 500
    return jsonify(sorted(files, key=lambda x: (x['name'].count('/'), not x['is_dir'], x['name'].lower())))

@app.route('/api/files/download/<folder>/<path:filename>')
def download_user_file(folder, filename):
    if "username" not in session:
        return jsonify({"success": False, "message": "غير مصرح"}), 401
    srv = db["servers"].get(folder)
    if not srv or srv.get("owner") != session["username"]:
        return jsonify({"success": False, "message": "غير مصرح"}), 403
    fpath = safe_relative_path(srv["path"], filename)
    if not fpath or not os.path.isfile(fpath):
        return jsonify({"success": False, "message": "الملف غير موجود"}), 404
    return send_file(fpath, as_attachment=True, download_name=os.path.basename(fpath))

@app.route('/api/server/download/<folder>', methods=['GET'])
def download_server_project(folder):
    """Download a portable ZIP of the selected project without secrets/caches."""
    if "username" not in session:
        return jsonify({"success": False, "message": "غير مصرح"}), 401
    srv = db["servers"].get(folder)
    if not srv or srv.get("owner") != session["username"]:
        return jsonify({"success": False, "message": "غير مصرح"}), 403
    if srv.get("deploy_status") in {"queued", "installing", "starting"} or _file_replace_lock(folder).locked():
        return jsonify({"success": False, "message": "لا يمكن تنزيل المشروع أثناء الاستبدال أو إعادة النشر؛ انتظر اكتمال العملية"}), 409

    root = os.path.abspath(srv.get("path", ""))
    expected = os.path.abspath(_safe_server_dir(srv.get("owner"), folder) or "")
    if not expected or os.path.normcase(root) != os.path.normcase(expected) or not os.path.isdir(root):
        return jsonify({"success": False, "message": "مجلد المشروع غير صالح أو غير موجود"}), 400

    excluded_dirs = {
        ".git", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache",
        ".mypy_cache", ".ruff_cache", ".tox", ".idea", ".vscode", ".mazaji_internal"
    }
    excluded_files = {
        ".env", "out.log", "errors.log", "server.log", "meta.json",
        "credentials.json", "secrets.json", "service-account.json",
        "service_account.json", "id_rsa", "id_ed25519"
    }
    excluded_suffixes = {".pyc", ".pyo", ".pem", ".key", ".p12", ".pfx", ".keystore"}
    excluded_names = {".mazaji_npm_fingerprint"}

    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        fd, archive_path = tempfile.mkstemp(prefix="mazaji-project-", suffix=".zip", dir=DATA_DIR)
        os.close(fd)
        included = 0
        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for current_root, dirs, files in os.walk(root, topdown=True, followlinks=False):
                dirs[:] = [name for name in dirs
                           if name not in excluded_dirs and not os.path.islink(os.path.join(current_root, name))]
                rel_dir = os.path.relpath(current_root, root)
                rel_dir = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")
                for name in files:
                    source = os.path.join(current_root, name)
                    if os.path.islink(source) or name in excluded_files or name in excluded_names:
                        continue
                    lower = name.lower()
                    if lower.startswith(".env") and lower not in {".env.example", ".env.sample", ".env.template"}:
                        continue
                    if os.path.splitext(lower)[1] in excluded_suffixes or lower.endswith(".replace_tmp"):
                        continue
                    rel = f"{rel_dir}/{name}" if rel_dir else name
                    archive.write(source, rel)
                    included += 1
                if rel_dir and not files and not dirs:
                    archive.writestr(rel_dir.rstrip("/") + "/", "")
            archive.writestr(
                "PROJECT_EXPORT_INFO.txt",
                "تم استثناء ملفات الأسرار (.env ومفاتيح الخصوصية) وبيئات المكتبات والسجلات المؤقتة.\n"
                "أعد تثبيت الاعتماديات من requirements.txt أو package.json أو composer.json،\n"
                "وأعد ضبط متغيرات البيئة السرية يدوياً قبل التشغيل.\n"
            )
        if included == 0:
            os.remove(archive_path)
            return jsonify({"success": False, "message": "المشروع فارغ؛ لا توجد ملفات قابلة للتنزيل"}), 400

        response = send_file(
            archive_path, as_attachment=True,
            download_name=(safe_user_filename(srv.get("name", "project")) or "project") + ".zip",
            mimetype="application/zip", max_age=0
        )
        response.call_on_close(lambda path=archive_path: os.path.exists(path) and os.remove(path))
        return response
    except Exception as exc:
        try:
            if "archive_path" in locals() and os.path.exists(archive_path):
                os.remove(archive_path)
        except OSError:
            pass
        return jsonify({"success": False, "message": f"فشل تجهيز ZIP: {exc}"}), 500


@app.route('/api/files/content/<folder>/<path:filename>')
def get_file_content(folder, filename):
    if "username" not in session:
        return jsonify({"content": ""}), 401
    srv = db["servers"].get(folder)
    if not srv or srv["owner"] != session["username"]:
        return jsonify({"content": ""}), 403
    fpath = safe_relative_path(srv["path"], filename)
    if not fpath or not os.path.isfile(fpath) or os.path.islink(fpath):
        return jsonify({"content": "", "message": "الملف غير موجود أو غير صالح"}), 404
    try:
        project_root = os.path.realpath(srv["path"])
        real_file = os.path.realpath(fpath)
        if os.path.commonpath([project_root, real_file]) != project_root:
            return jsonify({"content": "", "message": "المسار خارج مجلد المشروع"}), 403
        if os.path.getsize(fpath) > 5 * 1024 * 1024:
            return jsonify({"content": "", "message": "الملف أكبر من حد المحرر (5MB)؛ نزّله وعدّله خارجياً ثم استخدم تبديل الملف"}), 413
        with open(fpath, 'rb') as stream:
            raw = stream.read(5 * 1024 * 1024 + 1)
        if b"\x00" in raw:
            return jsonify({"content": "", "message": "هذا ملف ثنائي ولا يمكن تحريره كنص"}), 415
        try:
            content = raw.decode('utf-8-sig')
        except UnicodeDecodeError:
            return jsonify({"content": "", "message": "ترميز الملف ليس UTF-8؛ نزّله وعدّله خارجياً ثم استخدم تبديل الملف"}), 415
        return jsonify({"content": content, "filename": filename, "size": len(raw)})
    except OSError as exc:
        return jsonify({"content": "", "message": f"تعذرت قراءة الملف: {exc}"}), 500

@app.route('/api/files/save/<folder>/<path:filename>', methods=['POST'])
def save_file_content(folder, filename):
    if "username" not in session:
        return jsonify({"success": False, "message": "غير مصرح"}), 401
    srv = db["servers"].get(folder)
    if not srv or srv["owner"] != session["username"]:
        return jsonify({"success": False, "message": "غير مصرح"}), 403
    fpath = safe_relative_path(srv["path"], filename)
    if not fpath or not os.path.isfile(fpath):
        return jsonify({"success": False, "message": "الملف غير موجود"}), 404
    data = request.get_json(silent=True) or {}
    try:
        with open(fpath, 'w', encoding='utf-8') as f:
            f.write(data.get("content", ""))
        return jsonify({"success": True, "message": "✅ تم الحفظ"})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

def _restore_edited_file_backup(target, backup_path):
    """Restore a saved file through a same-directory temp file (safe across volumes)."""
    parent = os.path.dirname(target)
    fd, temp_path = tempfile.mkstemp(prefix=".mazaji-restore-", dir=parent)
    os.close(fd)
    try:
        shutil.copy2(backup_path, temp_path)
        os.replace(temp_path, target)
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)


def _finish_text_file_edit_deploy(folder, target, backup_path, was_running, old_type, old_startup, lock):
    """Install dependencies, redeploy an edited text file and roll back on failure."""
    srv = db.get("servers", {}).get(folder)
    try:
        if not srv:
            raise RuntimeError("المشروع لم يعد موجوداً")
        srv["deploy_status"] = "installing"
        srv["deploy_message"] = "تم حفظ التعديل؛ جاري فحص الاعتماديات وتجهيز إعادة النشر"
        srv["deploy_updated_at"] = datetime.now().isoformat(timespec="seconds")
        save_db(db)

        log_path = os.path.join(srv["path"], "out.log")
        with open(log_path, "a", encoding="utf-8") as log:
            log.write(f"\n{'='*55}\n✏️ تعديل وحفظ الملف ثم إعادة النشر: {os.path.relpath(target, srv['path'])}\n")
            log.flush()
            if srv.get("website_mode"):
                _install_website_dependencies(folder, srv)
            else:
                auto_install_deps(srv["path"], srv.get("type", "Python"), log, strict=True)

        srv["deploy_status"] = "starting"
        srv["deploy_message"] = "اكتمل فحص الاعتماديات؛ جاري تشغيل الإصدار المعدّل والتحقق منه"
        save_db(db)
        ok, message = start_server_process(folder)
        if not ok:
            raise RuntimeError(message)

        if srv.get("website_mode"):
            report = _diagnose_website(folder)
            if not report.get("ok"):
                stop_server_process(folder)
                raise RuntimeError("فشل فحص الموقع بعد التعديل: " + "؛ ".join(report.get("errors", [])[:4]))

        srv["deploy_status"] = "succeeded"
        srv["deploy_message"] = "تم حفظ الملف وإعادة نشر المشروع والتحقق من التشغيل بنجاح"
        srv["deploy_updated_at"] = datetime.now().isoformat(timespec="seconds")
        save_db(db)
        try:
            if os.path.exists(backup_path):
                os.remove(backup_path)
        except OSError:
            pass
    except Exception as exc:
        rollback_message = ""
        try:
            if os.path.exists(backup_path) and os.path.isfile(target):
                _restore_edited_file_backup(target, backup_path)
                srv["type"] = old_type
                srv["startup_file"] = old_startup
                save_db(db)
                rollback_message = "تمت استعادة محتوى الملف السابق"
                log_path = os.path.join(srv["path"], "out.log")
                with open(log_path, "a", encoding="utf-8") as log:
                    if srv.get("website_mode"):
                        _install_website_dependencies(folder, srv)
                    else:
                        auto_install_deps(srv["path"], old_type, log, strict=False)
                if was_running:
                    ok, previous_message = start_server_process(folder)
                    rollback_message += " وإعادة تشغيل النسخة السابقة" if ok else "، لكن تعذرت إعادة تشغيل النسخة السابقة: " + previous_message
            else:
                rollback_message = "تعذر العثور على نسخة احتياطية صالحة لاسترجاع الملف"
        except Exception as rollback_exc:
            rollback_message = f"فشل استرجاع النسخة السابقة: {rollback_exc}"

        if srv:
            srv["deploy_status"] = "failed"
            srv["deploy_message"] = f"فشلت إعادة النشر: {exc}. {rollback_message}"
            srv["deploy_updated_at"] = datetime.now().isoformat(timespec="seconds")
            save_db(db)
            try:
                with open(os.path.join(srv["path"], "errors.log"), "a", encoding="utf-8") as error_log:
                    error_log.write("\n❌ " + srv["deploy_message"] + "\n")
            except Exception:
                pass
        try:
            if os.path.exists(backup_path):
                os.remove(backup_path)
        except OSError:
            pass
    finally:
        try:
            lock.release()
        except RuntimeError:
            pass


@app.route('/api/files/save-and-deploy/<folder>/<path:filename>', methods=['POST'])
def save_file_and_deploy(folder, filename):
    """Save edited text atomically, then reinstall dependencies and redeploy the project."""
    if "username" not in session:
        return jsonify({"success": False, "message": "غير مصرح"}), 401
    srv = db.get("servers", {}).get(folder)
    if not srv or srv.get("owner") != session["username"]:
        return jsonify({"success": False, "message": "غير مصرح"}), 403

    target = safe_relative_path(srv.get("path", ""), filename)
    if not target or not os.path.isfile(target) or os.path.islink(target):
        return jsonify({"success": False, "message": "الملف الأصلي غير موجود أو غير صالح للتحرير"}), 404
    try:
        project_root = os.path.realpath(srv["path"])
        real_file = os.path.realpath(target)
        if os.path.commonpath([project_root, real_file]) != project_root:
            return jsonify({"success": False, "message": "المسار خارج مجلد المشروع"}), 403
    except (OSError, ValueError):
        return jsonify({"success": False, "message": "تعذر التحقق من مسار الملف"}), 400

    data = request.get_json(silent=True) or {}
    content = data.get("content")
    if not isinstance(content, str):
        return jsonify({"success": False, "message": "محتوى الملف غير صالح"}), 400
    encoded = content.encode("utf-8")
    if len(encoded) > 5 * 1024 * 1024:
        return jsonify({"success": False, "message": "حجم التعديل يتجاوز حد المحرر (5MB)"}), 413
    try:
        with open(target, "rb") as stream:
            old_bytes = stream.read(5 * 1024 * 1024 + 1)
        if len(old_bytes) > 5 * 1024 * 1024 or b"\x00" in old_bytes:
            return jsonify({"success": False, "message": "هذا الملف ليس ملفاً نصياً صالحاً للتحرير"}), 415
        old_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        return jsonify({"success": False, "message": "ترميز الملف غير مدعوم في المحرر"}), 415
    except OSError as exc:
        return jsonify({"success": False, "message": f"تعذرت قراءة الملف: {exc}"}), 500

    lock = _file_replace_lock(folder)
    if not lock.acquire(blocking=False):
        return jsonify({"success": False, "message": "هناك عملية تعديل أو استبدال أو إعادة نشر جارية لهذا المشروع"}), 409

    backup_path = None
    lock_transferred = False
    was_running = srv.get("status") == "Running"
    old_type = srv.get("type", "Python")
    old_startup = srv.get("startup_file", "")
    try:
        if srv.get("deploy_status") in {"queued", "installing", "starting"}:
            return jsonify({"success": False, "message": "انتظر انتهاء عملية النشر الحالية"}), 409
        if was_running and not stop_server_process(folder):
            return jsonify({"success": False, "message": "تعذر إيقاف المشروع بأمان؛ لم يتم حفظ التعديل"}), 409

        os.makedirs(DATA_DIR, exist_ok=True)
        fd, backup_path = tempfile.mkstemp(prefix="mazaji-edit-backup-", dir=DATA_DIR)
        os.close(fd)
        shutil.copy2(target, backup_path)

        fd, temp_path = tempfile.mkstemp(prefix=".mazaji-edit-", dir=os.path.dirname(target))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                os.chmod(temp_path, stat.S_IMODE(os.stat(target).st_mode))
            except OSError:
                pass
            os.replace(temp_path, target)
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

        if not srv.get("website_mode"):
            auto_detect_server_type(srv["path"], srv)
        srv["deploy_status"] = "queued"
        srv["deploy_message"] = "تم حفظ محتوى الملف ذرياً؛ جاري تجهيز إعادة النشر"
        srv["deploy_updated_at"] = datetime.now().isoformat(timespec="seconds")
        srv.pop("website_diagnostics", None)
        save_db(db)

        worker = threading.Thread(
            target=_finish_text_file_edit_deploy,
            args=(folder, target, backup_path, was_running, old_type, old_startup, lock),
            daemon=True,
            name=f"mazaji-edit-deploy-{folder}"
        )
        worker.start()
        lock_transferred = True
        backup_path = None
        return jsonify({
            "success": True,
            "queued": True,
            "message": "تم حفظ التعديل؛ جاري فحص المكتبات وإعادة نشر المشروع والتحقق من عمله",
            "filename": filename
        }), 202
    except Exception as exc:
        if backup_path and os.path.exists(backup_path):
            try:
                _restore_edited_file_backup(target, backup_path)
                os.remove(backup_path)
            except Exception:
                pass
        srv["type"] = old_type
        srv["startup_file"] = old_startup
        if was_running and srv.get("status") != "Running":
            try:
                start_server_process(folder)
            except Exception:
                pass
        return jsonify({"success": False, "message": f"فشل حفظ الملف وتجهيز إعادة النشر: {exc}"}), 500
    finally:
        if not lock_transferred:
            try:
                lock.release()
            except RuntimeError:
                pass


@app.route('/api/files/upload/<folder>', methods=['POST'])
def upload_files(folder):
    if "username" not in session:
        return jsonify({"success": False}), 401
    srv = db["servers"].get(folder)
    if not srv or srv["owner"] != session["username"]:
        return jsonify({"success": False, "message": "غير مصرح"}), 403
    os.makedirs(srv["path"], exist_ok=True)
    files = request.files.getlist('files[]')
    if not files:
        return jsonify({"success": False, "message": "لا توجد ملفات"})

    uploaded = 0
    errors_list = []
    detected_type = None

    for f in files:
        try:
            if not f or not f.filename:
                continue
            filename = safe_user_filename(f.filename)
            if not filename:
                continue
            ext = os.path.splitext(filename)[1].lower()
            if ext == '.php':
                detected_type = detected_type or "PHP"
            elif ext == '.js':
                detected_type = detected_type or "Node.js"
            elif ext == '.py':
                detected_type = detected_type or "Python"
            save_path = os.path.join(srv["path"], filename)
            f.save(save_path)
            uploaded += 1
        except Exception as e:
            errors_list.append(str(e))

    if not uploaded:
        return jsonify({"success": False, "message": "فشل الرفع", "errors": errors_list})

    if detected_type:
        srv["type"] = detected_type
    auto_detect_server_type(srv["path"], srv)
    save_db(db)

    log_path = os.path.join(srv["path"], "out.log")
    threading.Thread(
        target=_auto_install_after_upload,
        args=(srv["path"], srv.get("type", "Python"), log_path),
        daemon=True
    ).start()

    msg = f"✅ تم رفع {uploaded} ملف"
    if srv.get("type") == "Python":
        msg += " — يتم إنشاء بيئة Python وتثبيت المكتبات تلقائياً"
    if errors_list:
        msg += f" (⚠️ {len(errors_list)} تحذير)"
    return jsonify({"success": True, "message": msg, "warnings": errors_list})


def _auto_install_after_upload(srv_path: str, server_type: str, log_path: str):
    try:
        with open(log_path, "a", encoding='utf-8') as lf:
            auto_install_deps(srv_path, server_type, lf)
    except Exception as e:
        try:
            with open(log_path, "a", encoding='utf-8') as lf:
                lf.write(f"\n⚠️ {e}\n")
        except Exception:
            pass


def _website_project_root(project_path):
    """Resolve the actual website root within an uploaded ZIP/folder."""
    from website_runtime_engine import find_project_root
    return str(find_project_root(project_path))


def _analyse_website_project(project_path):
    """Detect static and server-rendered sites across supported web runtimes."""
    return analyze_website_project(project_path)


def _append_requirement(requirements_path, package_name):
    try:
        existing = ""
        if os.path.isfile(requirements_path):
            with open(requirements_path, "r", encoding="utf-8", errors="ignore") as f:
                existing = f.read()
        base = package_name.split("[")[0].lower().replace("_", "-")
        present = any(line.strip() and not line.lstrip().startswith("#") and
                      re.split(r"[<>=!~;\[]", line.strip(), maxsplit=1)[0].lower().replace("_", "-") == base
                      for line in existing.splitlines())
        if not present:
            with open(requirements_path, "a", encoding="utf-8") as f:
                if existing and not existing.endswith("\n"):
                    f.write("\n")
                f.write(package_name + "\n")
    except Exception as exc:
        raise RuntimeError(f"تعذر تحديث requirements.txt: {exc}")


def _install_website_dependencies(folder, srv):
    path = srv["path"]
    site_root = os.path.abspath(os.path.join(path, srv.get("site_root") or ""))
    project_root = os.path.abspath(os.path.join(path, srv.get("website_project_root") or srv.get("site_root") or ""))
    runtime = srv.get("website_runtime", "static")
    build_env = _website_runtime_environment(path, srv.get("port"))
    # Allow per-site environment files during build (values are never logged).
    _load_project_env_values(path, build_env, extra_root=site_root, log_file=None)
    log_path = os.path.join(path, "out.log")
    with open(log_path, "a", encoding="utf-8") as log:
        log.write(f"\n{'='*55}\n🧩 فحص موقع الويب وتثبيت الاعتماديات ({runtime})\n{'='*55}\n")
        log.flush()
        if runtime == "static":
            log.write("✅ موقع HTML/CSS/JS ثابت — لا يحتاج تثبيت مكتبات خارجية\n")
            return True
        if runtime == "node":
            package_path = os.path.join(site_root, "package.json")
            with open(package_path, "r", encoding="utf-8") as f:
                package = json.load(f)
            _install_node_dependencies(site_root, log, env=build_env)
            scripts = package.get("scripts", {}) or {}
            if scripts.get("build"):
                npm = shutil.which("npm")
                if not npm:
                    raise RuntimeError("npm غير متوفر على الاستضافة لتنفيذ build")
                log.write("🏗️ تنفيذ build للموقع قبل التشغيل...\n"); log.flush()
                build = subprocess.run([npm, "run", "build"], cwd=site_root, stdout=log,
                                        stderr=subprocess.STDOUT, timeout=1200, check=False, env=build_env)
                if build.returncode != 0:
                    raise RuntimeError("فشل بناء الموقع عبر npm run build؛ راجع سجل البناء")
                if not scripts.get("start"):
                    for candidate in ("dist", "build", "out"):
                        candidate_path = os.path.join(site_root, candidate)
                        if os.path.isfile(os.path.join(candidate_path, "index.html")):
                            srv["website_runtime"] = "static"
                            srv["site_root"] = os.path.relpath(candidate_path, path)
                            log.write(f"✅ تم بناء الموقع وسيتم تقديم الملفات من {candidate}\n")
                            break
            log.write("✅ انتهى إعداد Node.js\n")
            return True
        if runtime == "php":
            composer_json = os.path.join(project_root, "composer.json")
            if os.path.isfile(composer_json):
                composer = shutil.which("composer")
                if not composer:
                    raise RuntimeError("Composer غير مثبت على الاستضافة؛ لا يمكن تثبيت composer.json")
                proc = subprocess.run([composer, "install", "--no-dev", "--prefer-dist", "--no-interaction"],
                                      cwd=project_root, stdout=log, stderr=subprocess.STDOUT,
                                      timeout=900, check=False, env=build_env)
                if proc.returncode != 0:
                    raise RuntimeError("فشل تثبيت مكتبات PHP عبر Composer")
            if not shutil.which("php"):
                raise RuntimeError("PHP غير مثبت على الاستضافة")
            log.write("✅ انتهى إعداد PHP\n")
            return True
        if runtime == "python":
            framework = srv.get("website_framework", "python")
            req_file = os.path.join(site_root, "requirements.txt")
            python_bin = ensure_python_environment(site_root, log, strict=True, env=build_env)
            if framework in {"flask", "fastapi"}:
                runner = "gunicorn" if framework == "flask" else "uvicorn"
                proc = subprocess.run([python_bin, "-m", "pip", "install", "--disable-pip-version-check", runner],
                                      cwd=site_root, stdout=log, stderr=subprocess.STDOUT,
                                      timeout=600, check=False, env=build_env)
                if proc.returncode != 0:
                    raise RuntimeError(f"تعذر تثبيت مشغل موقع Python ({runner})")
            log.write("✅ انتهى إعداد Python\n")
            return True
        if install_extra_runtime(srv, log, env=build_env):
            log.write(f"✅ انتهى إعداد {runtime}\n")
            return True
        raise RuntimeError(f"نوع تشغيل غير معروف أو غير مدعوم: {runtime}")


def _safe_extract_zip(zip_path, destination, max_unpacked_bytes=1024 * 1024 * 1024):
    total = 0
    base = os.path.abspath(destination)
    with zipfile.ZipFile(zip_path, "r") as archive:
        bad = archive.testzip()
        if bad:
            raise ValueError(f"ملف ZIP تالف عند: {bad}")
        for info in archive.infolist():
            name = info.filename.replace("\\", "/")
            target = safe_relative_path(base, name)
            if not target:
                raise ValueError("ملف ZIP يحتوي مساراً غير آمن")
            mode = (info.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(mode):
                raise ValueError("ملفات الاختصار الرمزي داخل ZIP غير مسموحة")
            total += int(info.file_size or 0)
            if total > max_unpacked_bytes:
                raise ValueError("حجم الملفات بعد فك الضغط يتجاوز الحد المسموح (1GB)")
            if info.is_dir():
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with archive.open(info, "r") as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
    return total


def _set_provision_state(srv, state, message):
    srv["provision_status"] = state
    srv["provision_message"] = message
    srv["provision_updated_at"] = datetime.now().isoformat(timespec="seconds")
    save_db(db)


def _diagnose_website(folder):
    """Run server-side smoke tests for the homepage, assets, navigation and proxy.

    This is not a replacement for a real browser test: JavaScript hydration,
    credentials and third-party services still require an actual browser/user flow.
    """
    srv = db["servers"].get(folder)
    if not srv or not srv.get("website_mode"):
        return {"ok": False, "errors": ["بيانات الموقع غير موجودة"], "warnings": [], "checks": []}

    port = int(srv.get("port") or 0)
    base = f"http://127.0.0.1:{port}/"
    checks, errors, warnings = [], [], []
    try:
        response = requests.get(base, timeout=8, allow_redirects=True)
        status = int(response.status_code)
        content_type = response.headers.get("Content-Type", "").lower()
        body = response.text[:2_000_000] if ("text" in content_type or "json" in content_type or not content_type) else ""
        checks.append({"name": "homepage", "status": status, "ok": 200 <= status < 400,
                       "detail": f"HTTP {status} {content_type}".strip()})
        if not (200 <= status < 400):
            errors.append(f"الصفحة الرئيسية ترجع HTTP {status}")
        if not body and "text/html" in content_type:
            errors.append("الصفحة الرئيسية فارغة")

        if "html" in content_type or "<html" in body[:1000].lower() or "<!doctype html" in body[:1000].lower():
            inspector = _WebsiteHTMLInspector()
            try:
                inspector.feed(body)
                inspector.close()
            except Exception as exc:
                warnings.append(f"تعذر تحليل HTML بالكامل: {exc}")

            visible_text = " ".join(inspector.text_parts).strip()
            if not visible_text and inspector.script_count == 0:
                errors.append("محتوى HTML لا يحتوي نصاً أو JavaScript؛ احتمال صفحة بيضاء")
            elif not visible_text and inspector.script_count:
                warnings.append("الصفحة تعتمد على JavaScript لعرض المحتوى؛ فحص الخادم لا يستطيع تأكيد اكتمال العرض داخل المتصفح")

            unique_assets = []
            seen = set()
            for raw, kind in inspector.assets:
                absolute = urljoin(response.url, raw)
                parsed = urlparse(absolute)
                root_host = urlparse(response.url).netloc
                if parsed.scheme not in ("http", "https") or parsed.netloc != root_host:
                    continue
                clean_url = absolute.split("#", 1)[0]
                if clean_url not in seen:
                    unique_assets.append((clean_url, kind))
                    seen.add(clean_url)
            for asset_url, kind in unique_assets[:30]:
                try:
                    asset_response = requests.get(asset_url, timeout=5, allow_redirects=True, stream=True)
                    asset_status = int(asset_response.status_code)
                    asset_response.close()
                    good = 200 <= asset_status < 400
                    checks.append({"name": "asset", "url": asset_url, "status": asset_status, "ok": good})
                    if not good:
                        message = f"ملف موقع لا يعمل (HTTP {asset_status}): {urlparse(asset_url).path}"
                        if kind == "critical":
                            errors.append(message)
                        else:
                            warnings.append(message)
                except Exception as exc:
                    message = f"تعذر فحص ملف الموقع {urlparse(asset_url).path}: {exc}"
                    if kind == "critical": errors.append(message)
                    else: warnings.append(message)

            # Basic navigation smoke test: GET only; never submit forms or credentials.
            nav_targets = []
            for raw in inspector.links + inspector.forms:
                if not raw or raw.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
                    continue
                absolute = urljoin(response.url, raw)
                parsed = urlparse(absolute)
                if parsed.scheme in ("http", "https") and parsed.netloc == urlparse(response.url).netloc:
                    path = parsed.path or "/"
                    if path not in nav_targets and path != urlparse(response.url).path:
                        nav_targets.append(path)
            for target_path in nav_targets[:12]:
                try:
                    nav_response = requests.get(urljoin(response.url, target_path), timeout=5,
                                                allow_redirects=True, stream=True)
                    nav_status = int(nav_response.status_code)
                    nav_response.close()
                    checks.append({"name": "navigation", "path": target_path,
                                   "status": nav_status, "ok": 200 <= nav_status < 500})
                    if nav_status >= 500:
                        errors.append(f"صفحة داخلية تتعطل {target_path} (HTTP {nav_status})")
                    elif nav_status == 404:
                        warnings.append(f"رابط داخلي غير موجود: {target_path}")
                except Exception as exc:
                    warnings.append(f"تعذر فحص الصفحة {target_path}: {exc}")

            login_targets = [p for p in nav_targets if re.search(r"login|signin|sign-in|account|auth", p, re.I)]
            for login_path in login_targets[:3]:
                checks.append({"name": "login_route", "path": login_path,
                               "detail": "تم فحص GET فقط؛ لم يتم إرسال بيانات دخول"})

        # Exercise the same public proxy URL used by the browser, not just the app's port.
        try:
            with app.test_client() as client:
                proxy_response = client.get(f"/site/{quote(folder, safe='')}/", follow_redirects=True)
                proxy_ok = 200 <= proxy_response.status_code < 400 and len(proxy_response.data) > 0
                checks.append({"name": "public_proxy", "status": proxy_response.status_code, "ok": proxy_ok})
                if not proxy_ok:
                    errors.append(f"رابط الموقع العام عبر لوحة مزاجي لا يعمل (HTTP {proxy_response.status_code})")
        except Exception as exc:
            errors.append(f"فشل اختبار رابط الموقع العام: {exc}")

        log_text = _current_run_log(os.path.join(srv["path"], "errors.log"), 120) + "\n" + _current_run_log(os.path.join(srv["path"], "out.log"), 120)
        for pattern, message in (
            (r"ModuleNotFoundError|No module named", "يوجد خطأ مكتبة Python مفقودة في سجل التشغيل"),
            (r"Cannot find module|ERR_MODULE_NOT_FOUND", "يوجد اعتماد Node.js مفقود في سجل التشغيل"),
            (r"PHP Fatal error|Parse error:", "يوجد خطأ PHP قاتل في سجل التشغيل"),
            (r"Traceback \(most recent call last\)\:", "ظهر Traceback في سجل التشغيل"),
        ):
            if re.search(pattern, log_text, re.I):
                errors.append(message)

    except Exception as exc:
        errors.append(f"فشل فحص الموقع: {exc}")

    report = {
        "ok": not errors,
        "checks": checks,
        "errors": list(dict.fromkeys(errors)),
        "warnings": list(dict.fromkeys(warnings)),
        "checked_at": datetime.now().isoformat(timespec="seconds"),
        "browser_runtime_verified": False,
        "note": "تم فحص HTTP والصفحة والملفات والروابط ورابط البروكسي. لم يتم تسجيل دخول فعلي أو تنفيذ JavaScript داخل متصفح حقيقي."
    }
    srv["website_diagnostics"] = report
    save_db(db)
    return report


def _provision_website(folder):
    srv = db["servers"].get(folder)
    if not srv:
        return
    try:
        _set_provision_state(srv, "installing", "جاري تحليل نوع الموقع وتثبيت المكتبات")
        _install_website_dependencies(folder, srv)
        save_db(db)
        _set_provision_state(srv, "starting", "اكتمل التثبيت؛ جاري تشغيل الموقع وفحص المنفذ")
        ok, message = start_server_process(folder)
        if not ok:
            _set_provision_state(srv, "failed", message)
            return
        report = _diagnose_website(folder)
        if not report.get("ok"):
            stop_server_process(folder)
            details = "؛ ".join(report.get("errors", [])[:4])
            _set_provision_state(srv, "failed", "فشل فحص الموقع بعد التشغيل: " + details)
            return
        warning_count = len(report.get("warnings", []))
        summary = "الموقع يعمل واجتاز فحوصات HTTP والملفات والروابط"
        if warning_count:
            summary += f" مع {warning_count} تحذير؛ راجع تقرير الفحص"
        _set_provision_state(srv, "running", summary)
    except Exception as exc:
        srv["status"] = "Stopped"
        srv["pid"] = None
        srv.pop("pid_create_time", None)
        srv.pop("process_cwd", None)
        _set_provision_state(srv, "failed", str(exc))
        try:
            with open(os.path.join(srv["path"], "out.log"), "a", encoding="utf-8") as log:
                log.write(f"\n❌ فشل تجهيز الموقع: {exc}\n")
        except Exception:
            pass


@app.route('/api/server/website-upload', methods=['POST'])
def create_website_from_upload():
    """Create a website project from a ZIP or a selected folder, install packages and start it."""
    if "username" not in session:
        return jsonify({"success": False, "message": "غير مصرح"}), 401
    username = session["username"]
    user = db["users"].get(username)
    if not user:
        return jsonify({"success": False, "message": "المستخدم غير موجود"}), 404
    count = sum(1 for item in db["servers"].values() if item.get("owner") == username)
    if count >= user.get("max_servers", 2):
        return jsonify({"success": False, "message": f"وصلت للحد الأقصى ({user.get('max_servers', 2)}) مشروع"}), 403

    name = (request.form.get("name") or "").strip()
    if not name or len(name) > 60:
        return jsonify({"success": False, "message": "اكتب اسماً للموقع (بحد أقصى 60 حرفاً)"}), 400
    zip_file = request.files.get("project_zip")
    uploads = request.files.getlist("files[]")
    rel_paths = request.form.getlist("paths[]")
    if not (zip_file and zip_file.filename) and not any(f and f.filename for f in uploads):
        return jsonify({"success": False, "message": "اختر ملف ZIP أو مجلد الموقع أولاً"}), 400
    if zip_file and zip_file.filename and uploads:
        return jsonify({"success": False, "message": "اختر ZIP أو ملفات المجلد، وليس الاثنين معاً"}), 400

    plan_id = user.get("plan", "free")
    plan = db["plans"].get(plan_id, db["plans"].get("free", {}))
    safe_name = re.sub(r"[^a-zA-Z0-9_-]+", "_", name).strip("_") or "website"
    folder = "site_" + secrets.token_hex(20)
    path = os.path.abspath(os.path.join(get_user_servers_dir(username), folder))
    expected = os.path.abspath(_safe_server_dir(username, folder))
    if os.path.commonpath([expected, path]) != expected:
        return jsonify({"success": False, "message": "مسار المشروع غير آمن"}), 400
    os.makedirs(path, exist_ok=False)
    try:
        if zip_file and zip_file.filename:
            filename = safe_user_filename(zip_file.filename)
            if not filename or not filename.lower().endswith(".zip"):
                raise ValueError("يجب اختيار ملف ZIP صالح")
            zip_path = os.path.join(path, filename)
            zip_file.save(zip_path)
            _safe_extract_zip(zip_path, path)
            os.remove(zip_path)
        else:
            uploaded_count = 0
            for index, uploaded in enumerate(uploads):
                if not uploaded or not uploaded.filename:
                    continue
                relative = rel_paths[index] if index < len(rel_paths) and rel_paths[index] else uploaded.filename
                target = safe_relative_path(path, relative)
                if not target:
                    raise ValueError(f"مسار ملف غير صالح: {relative}")
                os.makedirs(os.path.dirname(target), exist_ok=True)
                uploaded.save(target)
                uploaded_count += 1
            if not uploaded_count:
                raise ValueError("لم يتم اختيار أي ملف صالح")

        analysis = _analyse_website_project(path)
        site_root = analysis.get("root") or ""
        site_root_abs = os.path.abspath(os.path.join(path, site_root))
        if os.path.commonpath([path, site_root_abs]) != path:
            raise ValueError("مجلد الموقع غير آمن")
        port = get_assigned_port()
        db["servers"][folder] = {
            "name": name,
            "owner": username,
            "path": path,
            "type": "Website",
            "status": "Stopped",
            "created_at": str(datetime.now()),
            "startup_file": analysis.get("entrypoint", ""),
            "pid": None,
            "port": port,
            "plan": plan_id,
            "storage_limit": plan.get("storage", 512000),
            "ram_limit": plan.get("ram", 256),
            "cpu_limit": plan.get("cpu", 0.5),
            "website_mode": True,
            "website_runtime": analysis["runtime"],
            "website_framework": analysis.get("framework", analysis["runtime"]),
            "site_root": site_root,
            "website_project_root": analysis.get("project_root", analysis.get("root", "")),
            "site_entrypoint": analysis.get("entrypoint", ""),
            "website_build_system": analysis.get("build_system", ""),
            "website_project_file": analysis.get("project_file", ""),
            "custom_start_command": analysis.get("custom_start_command", ""),
            "custom_build_commands": analysis.get("custom_build_commands", []),
            "custom_working_dir": analysis.get("custom_working_dir", ""),
            "procfile_start_command": analysis.get("procfile_start_command", ""),
            "runtime_label": analysis.get("runtime_label", analysis.get("runtime", "")),
            "provision_status": "queued",
            "provision_message": "تم رفع المشروع؛ بانتظار بدء التحليل والتثبيت"
        }
        save_db(db)
        threading.Thread(target=_provision_website, args=(folder,), daemon=True).start()
        return jsonify({
            "success": True,
            "queued": True,
            "folder": folder,
            "server_type": "Website",
            "runtime": analysis["runtime"],
            "runtime_label": analysis.get("runtime_label", analysis["runtime"]),
            "message": f"تم استلام الموقع. تم اكتشاف {analysis.get('runtime_label', analysis['runtime'])}؛ يجري تحليل الملفات وتثبيت الاعتماديات ثم اختبار رابط الفتح. لن يظهر النجاح قبل اكتمال الفحص."
        }), 202
    except Exception as exc:
        shutil.rmtree(path, ignore_errors=True)
        return jsonify({"success": False, "message": f"فشل تجهيز المشروع: {exc}"}), 400


@app.route('/api/server/provision-status/<folder>')
def website_provision_status(folder):
    if "username" not in session:
        return jsonify({"success": False, "message": "غير مصرح"}), 401
    srv = db["servers"].get(folder)
    if not srv or srv.get("owner") != session["username"]:
        return jsonify({"success": False, "message": "غير مصرح"}), 403
    status = srv.get("provision_status", "idle")
    result = {
        "success": True,
        "status": status,
        "message": srv.get("provision_message", ""),
        "server_status": srv.get("status", "Stopped"),
        "runtime": srv.get("website_runtime"),
        "runtime_label": srv.get("runtime_label", srv.get("website_runtime", "")),
        "diagnostics": srv.get("website_diagnostics", {})
    }
    if status == "running" and srv.get("status") == "Running" and srv.get("website_mode"):
        result["url"] = f"{request.host_url.rstrip('/')}/site/{quote(folder, safe='')}/"
    return jsonify(result)


@app.route('/api/files/clear/<folder>', methods=['POST'])
def clear_all_project_files(folder):
    """Remove every entry in the selected workspace without touching hosting/system storage."""
    if "username" not in session:
        return jsonify({"success": False, "message": "غير مصرح"}), 401
    srv = db["servers"].get(folder)
    if not srv or srv.get("owner") != session["username"]:
        return jsonify({"success": False, "message": "غير مصرح"}), 403
    data = request.get_json(silent=True) or {}
    if data.get("confirm") != "DELETE_ALL_FILES":
        return jsonify({"success": False, "message": "يلزم تأكيد عملية حذف الكل"}), 400

    operation_lock = _file_replace_lock(folder)
    if not operation_lock.acquire(blocking=False):
        return jsonify({"success": False, "message": "هناك عملية استبدال أو إعادة نشر جارية؛ لم يتم حذف أي ملف"}), 409
    try:
        if srv.get("deploy_status") in {"queued", "installing", "starting"}:
            return jsonify({"success": False, "message": "انتظر انتهاء إعادة النشر قبل حذف المشروع"}), 409

        root = os.path.abspath(srv.get("path", ""))
        expected_path = _safe_server_dir(srv.get("owner"), folder)
        expected = os.path.abspath(expected_path) if expected_path else ""
        users_root = os.path.abspath(USERS_DIR)
        if not expected or os.path.normcase(root) != os.path.normcase(expected):
            return jsonify({"success": False, "message": "تم رفض المسار لحماية ملفات الاستضافة الأساسية"}), 400
        if os.path.commonpath([users_root, root]) != users_root or root == users_root:
            return jsonify({"success": False, "message": "المسار خارج مساحة المشروع المسموحة"}), 400
        if not os.path.isdir(root):
            os.makedirs(root, exist_ok=True)
        if not stop_server_process(folder):
            return jsonify({"success": False, "message": "تعذر إيقاف العملية الحالية بأمان؛ لم يتم حذف أي ملف"}), 409

        deleted_files = 0
        deleted_dirs = 0
        failures = []
        for entry in os.scandir(root):
            target = entry.path
            try:
                if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                    os.unlink(target)
                    deleted_files += 1
                else:
                    for walk_root, dirs, files in os.walk(target, topdown=True, followlinks=False):
                        deleted_dirs += len(dirs)
                        deleted_files += len(files)
                    shutil.rmtree(target)
                    deleted_dirs += 1
            except Exception as exc:
                failures.append(f"{entry.name}: {exc}")
        remaining = os.listdir(root)
        if remaining:
            return jsonify({
                "success": False,
                "message": "تعذر تفريغ بعض العناصر؛ لا أعتبر العملية ناجحة",
                "remaining": remaining,
                "errors": failures
            }), 500

        srv["status"] = "Stopped"
        srv["pid"] = None
        srv.pop("pid_create_time", None)
        srv.pop("process_cwd", None)
        srv["startup_file"] = ""
        srv["type"] = "Python"
        for key in ("website_mode", "website_runtime", "website_framework", "site_root", "website_project_root", "site_entrypoint", "provision_status", "provision_message", "provision_updated_at", "website_diagnostics", "deploy_status", "deploy_message", "deploy_updated_at"):
            srv.pop(key, None)
        save_db(db)
        return jsonify({
            "success": True,
            "message": f"تم تفريغ المشروع بالكامل والتحقق من خلو المجلد ({deleted_files} ملف و{deleted_dirs} مجلد)",
            "deleted_files": deleted_files,
            "deleted_dirs": deleted_dirs,
            "remaining": []
        })
    except Exception as exc:
        return jsonify({"success": False, "message": f"فشل حذف الكل: {exc}"}), 500
    finally:
        operation_lock.release()


@app.route('/api/server/auto-upload', methods=['POST'])
def auto_create_server_from_upload():
    """رفع ملف مباشرة من لوحة المستخدم وإنشاء السيرفر تلقائياً."""
    if "username" not in session:
        return jsonify({"success": False, "message": "غير مصرح"}), 401

    user = db["users"].get(session["username"])
    if not user:
        return jsonify({"success": False, "message": "مستخدم غير موجود"}), 404

    user_srv_count = len([s for s in db["servers"].values() if s.get("owner") == session["username"]])
    if user_srv_count >= user.get("max_servers", 2):
        return jsonify({"success": False, "message": f"وصلت للحد الأقصى ({user.get('max_servers', 2)}) سيرفر."})

    f = request.files.get('file')
    if not f or not f.filename:
        return jsonify({"success": False, "message": "اختر ملفاً أولاً"})

    filename = safe_user_filename(f.filename)
    if not filename:
        return jsonify({"success": False, "message": "اسم الملف غير صالح"})

    ext = os.path.splitext(filename)[1].lower()
    if ext == '.py':
        server_type = "Python"
    elif ext == '.js':
        server_type = "Node.js"
    elif ext == '.php':
        server_type = "PHP"
    elif ext == '.zip':
        server_type = "Python"
    else:
        return jsonify({"success": False, "message": "ارفع ملف Python أو ZIP أو JavaScript أو PHP"})

    base_name = os.path.splitext(filename)[0]
    safe_name = re.sub(r'[^a-zA-Z0-9_-]+', '', base_name) or "my-server"
    server_name = base_name[:40] or "سيرفري الجديد"
    folder = f"{session['username']}_{safe_name}_{int(time.time())}"
    path = os.path.join(get_user_servers_dir(session["username"]), folder)
    os.makedirs(path, exist_ok=True)

    plan_id = user.get("plan", "free")
    plan = db["plans"].get(plan_id, db["plans"]["free"])
    assigned_port = get_assigned_port()
    startup_file = filename if ext in {'.py', '.js', '.php'} else ""

    try:
        f.save(os.path.join(path, filename))
        if ext == '.zip':
            zip_path = os.path.join(path, filename)
            _safe_extract_zip(zip_path, path)
            os.remove(zip_path)
            # تحديد نوع المشروع وملف التشغيل من المحتوى بعد فك الضغط.
            if os.path.exists(os.path.join(path, "package.json")) or any(name.endswith('.js') for name in os.listdir(path)):
                server_type = "Node.js"
            elif any(name.endswith('.php') for name in os.listdir(path)):
                server_type = "PHP"
            else:
                server_type = "Python"
            startup_file = detect_main_file(path, server_type)

        db["servers"][folder] = {
            "name": server_name,
            "owner": session["username"],
            "path": path,
            "type": server_type,
            "status": "Stopped",
            "created_at": str(datetime.now()),
            "startup_file": startup_file,
            "pid": None,
            "port": assigned_port,
            "plan": plan_id,
            "storage_limit": plan["storage"],
            "ram_limit": plan["ram"],
            "cpu_limit": plan["cpu"],
            "provision_status": "queued",
            "provision_message": "تم رفع المشروع؛ جاري فحص الاعتماديات والتشغيل"
        }
        save_db(db)

        log_path = os.path.join(path, "out.log")
        def install_and_start():
            srv_record = db["servers"].get(folder)
            if not srv_record:
                return
            try:
                _set_provision_state(srv_record, "starting", "جاري فحص المكتبات وتشغيل العملية")
                ok, start_msg = start_server_process(folder)
                if ok:
                    _set_provision_state(srv_record, "running", start_msg)
                else:
                    _set_provision_state(srv_record, "failed", start_msg)
                with open(log_path, "a", encoding="utf-8") as lf:
                    lf.write(f"\n🚀 نتيجة التشغيل التلقائي: {start_msg}\n")
            except Exception as exc:
                _set_provision_state(srv_record, "failed", str(exc))
                try:
                    with open(log_path, "a", encoding="utf-8") as lf:
                        lf.write(f"\n❌ التشغيل التلقائي: {exc}\n")
                except Exception:
                    pass
        threading.Thread(target=install_and_start, daemon=True).start()
        return jsonify({"success": True, "queued": True, "message": "تم رفع الملف. يجري الآن فحص المكتبات والتحقق من بقاء العملية؛ لن يظهر نجاح قبل التأكد.", "folder": folder, "server_type": server_type}), 202
    except Exception as e:
        shutil.rmtree(path, ignore_errors=True)
        return jsonify({"success": False, "message": f"فشل إنشاء السيرفر: {e}"}), 500

def _finish_file_replace(folder, target, backup_path, was_running, old_type, old_startup):
    srv = db["servers"].get(folder)
    if not srv:
        return
    try:
        srv["deploy_status"] = "installing"
        srv["deploy_message"] = "تم استبدال الملف؛ جاري تثبيت الاعتماديات وفحص المشروع"
        save_db(db)
        log_path = os.path.join(srv["path"], "out.log")
        with open(log_path, "a", encoding="utf-8") as log:
            log.write(f"\n{'='*55}\n🔁 إعادة نشر بعد استبدال ملف: {os.path.relpath(target, srv['path'])}\n")
            log.flush()
            if srv.get("website_mode"):
                _install_website_dependencies(folder, srv)
            else:
                auto_install_deps(srv["path"], srv.get("type", "Python"), log, strict=True)

        srv["deploy_status"] = "starting"
        srv["deploy_message"] = "اكتمل تثبيت الاعتماديات؛ جاري نشر الإصدار الجديد والتحقق من عمله"
        save_db(db)
        ok, message = start_server_process(folder)
        if not ok:
            raise RuntimeError(message)
        if srv.get("website_mode"):
            report = _diagnose_website(folder)
            if not report.get("ok"):
                stop_server_process(folder)
                raise RuntimeError("فشل اختبار الموقع بعد إعادة النشر: " + "؛ ".join(report.get("errors", [])[:4]))
        srv["deploy_status"] = "succeeded"
        srv["deploy_message"] = "تم استبدال الملف وتثبيت الاعتماديات ونشر الإصدار الجديد والتحقق من التشغيل"
        srv["deploy_updated_at"] = datetime.now().isoformat(timespec="seconds")
        save_db(db)
        try:
            if os.path.exists(backup_path):
                os.remove(backup_path)
        except OSError:
            pass
    except Exception as exc:
        rollback_message = ""
        try:
            if os.path.exists(backup_path):
                os.replace(backup_path, target)
                srv["type"] = old_type
                srv["startup_file"] = old_startup
                save_db(db)
                rollback_message = "تمت استعادة الملف القديم"
                log_path = os.path.join(srv["path"], "out.log")
                with open(log_path, "a", encoding="utf-8") as log:
                    if srv.get("website_mode"):
                        _install_website_dependencies(folder, srv)
                    else:
                        auto_install_deps(srv["path"], srv.get("type", old_type), log, strict=False)
                if was_running:
                    ok, start_message = start_server_process(folder)
                    rollback_message += " وإعادة تشغيل النسخة السابقة" if ok else " لكن تعذرت إعادة تشغيل النسخة السابقة: " + start_message
            else:
                rollback_message = "تعذر العثور على النسخة الاحتياطية"
        except Exception as rollback_exc:
            rollback_message = f"فشل الاسترجاع: {rollback_exc}"
        srv["deploy_status"] = "failed"
        srv["deploy_message"] = f"فشلت إعادة النشر: {exc}. {rollback_message}"
        srv["deploy_updated_at"] = datetime.now().isoformat(timespec="seconds")
        save_db(db)
        try:
            with open(os.path.join(srv["path"], "errors.log"), "a", encoding="utf-8") as error_log:
                error_log.write("\n❌ " + srv["deploy_message"] + "\n")
        except Exception:
            pass


@app.route('/api/files/replace/<folder>/<path:filename>', methods=['POST'])
def replace_file(folder, filename):
    """Atomically replace one existing file, install dependencies and redeploy if it was running."""
    if "username" not in session:
        return jsonify({"success": False, "message": "غير مصرح"}), 401
    srv = db["servers"].get(folder)
    if not srv or srv.get("owner") != session["username"]:
        return jsonify({"success": False, "message": "غير مصرح"}), 403
    target = safe_relative_path(srv["path"], filename)
    if not target or not os.path.isfile(target) or os.path.islink(target):
        return jsonify({"success": False, "message": "الملف الأصلي غير موجود أو غير صالح للاستبدال"}), 404
    new_file = request.files.get("file")
    if not new_file or not new_file.filename:
        return jsonify({"success": False, "message": "اختر الملف الجديد أولاً"}), 400

    lock = _file_replace_lock(folder)
    if not lock.acquire(blocking=False):
        return jsonify({"success": False, "message": "هناك عملية تعديل/إعادة نشر جارية لهذا المشروع"}), 409
    backup_path = None
    was_running = srv.get("status") == "Running"
    old_type = srv.get("type", "Python")
    old_startup = srv.get("startup_file", "")
    try:
        if srv.get("deploy_status") in {"queued", "installing", "starting"}:
            return jsonify({"success": False, "message": "انتظر انتهاء إعادة النشر الحالية"}), 409
        if was_running and not stop_server_process(folder):
            return jsonify({"success": False, "message": "تعذر إيقاف المشروع بأمان؛ لم يتم استبدال الملف"}), 409
        fd, backup_path = tempfile.mkstemp(prefix="mazaji-file-backup-", dir=DATA_DIR)
        os.close(fd)
        shutil.copy2(target, backup_path)
        fd, temp_path = tempfile.mkstemp(prefix=".mazaji-replace-", dir=os.path.dirname(target))
        os.close(fd)
        try:
            new_file.save(temp_path)
            os.replace(temp_path, target)
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

        auto_detect_server_type(srv["path"], srv)
        srv["deploy_status"] = "queued"
        srv["deploy_message"] = "تم حفظ الملف الجديد؛ بانتظار تثبيت الاعتماديات"
        srv["deploy_updated_at"] = datetime.now().isoformat(timespec="seconds")
        srv.pop("website_diagnostics", None)
        save_db(db)
        worker = threading.Thread(
            target=_finish_file_replace,
            args=(folder, target, backup_path, was_running, old_type, old_startup),
            daemon=True
        )
        worker.start()
        backup_path = None  # worker owns and removes/restores it
        return jsonify({
            "success": True, "queued": True,
            "message": "تم حفظ الملف الجديد؛ يجري الآن تثبيت الاعتماديات وإعادة النشر والتحقق",
            "filename": filename
        }), 202
    except Exception as exc:
        if backup_path and os.path.exists(backup_path):
            try:
                shutil.copy2(backup_path, target)
                os.remove(backup_path)
            except OSError:
                pass
        srv["type"] = old_type
        srv["startup_file"] = old_startup
        if was_running and srv.get("status") != "Running":
            try:
                start_server_process(folder)
            except Exception:
                pass
        return jsonify({"success": False, "message": f"فشل استبدال الملف: {exc}"}), 500
    finally:
        lock.release()


@app.route('/api/files/replace-status/<folder>', methods=['GET'])
def file_replace_status(folder):
    if "username" not in session:
        return jsonify({"success": False, "message": "غير مصرح"}), 401
    srv = db["servers"].get(folder)
    if not srv or srv.get("owner") != session["username"]:
        return jsonify({"success": False, "message": "غير مصرح"}), 403
    return jsonify({
        "success": True,
        "status": srv.get("deploy_status", "idle"),
        "message": srv.get("deploy_message", ""),
        "server_status": srv.get("status", "Stopped"),
        "diagnostics": srv.get("website_diagnostics", {})
    })


@app.route('/api/files/rename/<folder>', methods=['POST'])
def rename_file(folder):
    if "username" not in session:
        return jsonify({"success": False}), 401
    srv = db["servers"].get(folder)
    if not srv or srv["owner"] != session["username"]:
        return jsonify({"success": False})
    data = request.get_json() or {}
    old_name = data.get("old_name", "").strip()
    new_name = safe_user_filename(data.get("new_name", "").strip())
    if not old_name or not new_name:
        return jsonify({"success": False, "message": "اسم غير صالح"})
    old_path = safe_relative_path(srv["path"], old_name)
    new_path = safe_relative_path(os.path.dirname(old_path) if old_path else srv["path"], new_name) if old_path else None
    if not old_path or not new_path:
        return jsonify({"success": False, "message": "اسم غير صالح"})
    if not os.path.exists(old_path):
        return jsonify({"success": False, "message": "الملف غير موجود"})
    if os.path.exists(new_path):
        return jsonify({"success": False, "message": "يوجد ملف بهذا الاسم"})
    try:
        os.rename(old_path, new_path)
        if srv.get("startup_file") == old_name:
            srv["startup_file"] = new_name
        save_db(db)
        return jsonify({"success": True, "message": f"✅ تمت إعادة التسمية إلى {new_name}"})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)})

@app.route('/api/files/unzip/<folder>/<path:filename>', methods=['POST'])
def unzip_file(folder, filename):
    if "username" not in session:
        return jsonify({"success": False}), 401
    srv = db["servers"].get(folder)
    if not srv or srv["owner"] != session["username"]:
        return jsonify({"success": False})
    if not filename.lower().endswith('.zip'):
        return jsonify({"success": False, "message": "الملف ليس zip"})
    zip_path = safe_relative_path(srv["path"], filename)
    if not zip_path:
        return jsonify({"success": False, "message": "اسم ملف غير صالح"})
    if not os.path.exists(zip_path):
        return jsonify({"success": False, "message": "الملف غير موجود"})
    try:
        with zipfile.ZipFile(zip_path, 'r') as zf:
            bad = zf.testzip()
            if bad:
                return jsonify({"success": False, "message": f"ملف ZIP تالف: {bad}"})
            base = os.path.abspath(srv["path"])
            for member in zf.infolist():
                member_name = member.filename.replace('\\', '/')
                dest = os.path.abspath(os.path.join(base, member_name))
                if os.path.commonpath([base, dest]) != base:
                    return jsonify({"success": False, "message": "ZIP يحتوي مساراً غير آمن"}), 400
            zf.extractall(base)
        # كشف تلقائي بعد فك الضغط + حفظ
        auto_detect_server_type(srv["path"], srv)
        save_db(db)
        return jsonify({"success": True, "message": f"✅ تم فك ضغط {filename}"})
    except zipfile.BadZipFile:
        return jsonify({"success": False, "message": "ملف ZIP غير صالح"})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)})

@app.route('/api/files/delete/<folder>', methods=['POST'])
def delete_files(folder):
    if "username" not in session:
        return jsonify({"success": False}), 401
    srv = db["servers"].get(folder)
    if not srv or srv["owner"] != session["username"]:
        return jsonify({"success": False})
    data = request.get_json() or {}
    names = data.get("names", data.get("name", []))
    if isinstance(names, str):
        names = [names]
    deleted = 0
    for name in names:
        if not name or '..' in name:
            continue
        fpath = safe_relative_path(srv["path"], name)
        if not fpath:
            continue
        try:
            if os.path.isdir(fpath):
                shutil.rmtree(fpath)
            elif os.path.exists(fpath):
                os.remove(fpath)
            deleted += 1
        except Exception:
            pass
    if deleted > 0:
        # كشف تلقائي بعد الحذف + حفظ قاعدة البيانات
        auto_detect_server_type(srv["path"], srv)
        save_db(db)
        return jsonify({"success": True, "message": f"🗑 تم حذف {deleted} ملف"})
    return jsonify({"success": False, "message": "فشل الحذف"})

@app.route('/api/files/create-folder/<folder>', methods=['POST'])
def create_folder_api(folder):
    if "username" not in session:
        return jsonify({"success": False, "message": "غير مصرح"}), 401
    srv = db["servers"].get(folder)
    if not srv or srv.get("owner") != session["username"]:
        return jsonify({"success": False, "message": "غير مصرح"}), 403
    data = request.get_json(silent=True) or {}
    name = safe_user_filename((data.get("name") or "").strip())
    if not name:
        return jsonify({"success": False, "message": "اسم المجلد غير صالح"}), 400
    target = safe_child_path(srv["path"], name)
    if not target:
        return jsonify({"success": False, "message": "مسار المجلد غير صالح"}), 400
    if os.path.exists(target):
        return jsonify({"success": False, "message": "يوجد ملف أو مجلد بهذا الاسم"}), 409
    try:
        os.makedirs(target, exist_ok=False)
        return jsonify({"success": True, "message": f"تم إنشاء المجلد {name}", "name": name})
    except Exception as exc:
        return jsonify({"success": False, "message": f"فشل إنشاء المجلد: {exc}"}), 500


@app.route('/api/files/create/<folder>', methods=['POST'])
def create_file_api(folder):
    if "username" not in session:
        return jsonify({"success": False}), 401
    srv = db["servers"].get(folder)
    if not srv or srv["owner"] != session["username"]:
        return jsonify({"success": False})
    data = request.get_json()
    filename = safe_user_filename(data.get("filename", "").strip())
    if not filename:
        return jsonify({"success": False, "message": "اسم غير صالح"})
    fpath = os.path.join(srv["path"], filename)
    try:
        with open(fpath, 'w', encoding='utf-8') as f:
            f.write(data.get("content", ""))
        # كشف تلقائي بعد الإنشاء + حفظ
        auto_detect_server_type(srv["path"], srv)
        save_db(db)
        return jsonify({"success": True, "message": f"✅ تم إنشاء {filename}"})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)})

@app.route('/api/server/set-startup/<folder>', methods=['POST'])
def set_startup_file(folder):
    if "username" not in session:
        return jsonify({"success": False}), 401
    srv = db["servers"].get(folder)
    if not srv or srv["owner"] != session["username"]:
        return jsonify({"success": False})
    data = request.get_json()
    filename = safe_user_filename(data.get("filename", "").strip())
    if not filename:
        return jsonify({"success": False, "message": "اسم غير صالح"})
    if not os.path.exists(os.path.join(srv["path"], filename)):
        return jsonify({"success": False, "message": "الملف غير موجود"})
    srv["startup_file"] = filename
    save_db(db)
    return jsonify({"success": True, "message": f"✅ تم تعيين {filename} كملف التشغيل"})

@app.route('/api/admin/server-files/<folder>')
def admin_server_files(folder):
    if not _check_admin_access():
        return jsonify({"success": False, "message": "غير مصرح"}), 403
    srv = db["servers"].get(folder)
    if not srv:
        return jsonify({"success": False, "message": "السيرفر غير موجود"}), 404
    files = []
    base = srv.get("path", "")
    if not os.path.isdir(base):
        return jsonify({"success": True, "files": []})
    for root_dir, dirs, names in os.walk(base):
        dirs[:] = [d for d in dirs if d not in {'.venv', '__pycache__'}]
        for name in names:
            if name in {'out.log','errors.log','server.log','meta.json'}:
                continue
            full = os.path.join(root_dir, name)
            rel = os.path.relpath(full, base).replace(os.sep, '/')
            try:
                size = os.path.getsize(full)
            except Exception:
                size = 0
            files.append({"name": rel, "size": size})
    return jsonify({"success": True, "owner": srv.get("owner"), "server": srv.get("name"), "files": sorted(files, key=lambda x: x["name"].lower())})

@app.route('/api/admin/file/download/<folder>/<path:filename>')
def admin_download_file(folder, filename):
    if not _check_admin_access():
        return jsonify({"success": False, "message": "غير مصرح"}), 403
    srv = db["servers"].get(folder)
    if not srv:
        return jsonify({"success": False, "message": "السيرفر غير موجود"}), 404
    rel = os.path.normpath(filename).replace('\\', '/')
    if rel.startswith('../') or rel == '..' or rel.startswith('/'):
        return jsonify({"success": False, "message": "مسار غير صالح"}), 400
    fpath = os.path.abspath(os.path.join(srv["path"], rel))
    base = os.path.abspath(srv["path"])
    if not (fpath == base or fpath.startswith(base + os.sep)) or not os.path.isfile(fpath):
        return jsonify({"success": False, "message": "الملف غير موجود"}), 404
    return send_file(fpath, as_attachment=True, download_name=os.path.basename(fpath))

@app.route('/api/admin/file/delete/<folder>', methods=['POST'])
def admin_delete_file(folder):
    if not _check_admin_access():
        return jsonify({"success": False, "message": "غير مصرح"}), 403
    srv = db["servers"].get(folder)
    if not srv:
        return jsonify({"success": False, "message": "السيرفر غير موجود"}), 404
    data = request.get_json() or {}
    name = data.get("name", "")
    if not name:
        return jsonify({"success": False, "message": "اسم الملف مطلوب"}), 400
    rel = os.path.normpath(name).replace('\\', '/')
    if rel.startswith('../') or rel == '..' or rel.startswith('/'):
        return jsonify({"success": False, "message": "مسار غير صالح"}), 400
    fpath = os.path.abspath(os.path.join(srv["path"], rel))
    base = os.path.abspath(srv["path"])
    if not fpath.startswith(base + os.sep) or not os.path.exists(fpath):
        return jsonify({"success": False, "message": "الملف غير موجود"}), 404
    try:
        if os.path.isdir(fpath):
            shutil.rmtree(fpath)
        else:
            os.remove(fpath)
        save_db(db)
        return jsonify({"success": True, "message": "🗑 تم حذف الملف من السيرفر"})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

@app.route('/api/admin/server/download-all/<folder>')
def admin_download_server(folder):
    if not _check_admin_access():
        return jsonify({"success": False, "message": "غير مصرح"}), 403
    srv = db["servers"].get(folder)
    if not srv or not os.path.isdir(srv.get("path", "")):
        return jsonify({"success": False, "message": "السيرفر غير موجود"}), 404
    temp_base = os.path.join(tempfile.gettempdir(), f"mazagi_admin_{secrets.token_hex(8)}")
    os.makedirs(temp_base, exist_ok=True)
    archive_base = os.path.join(temp_base, f"{safe_user_filename(srv.get('name','server')) or 'server'}")
    try:
        shutil.make_archive(archive_base, 'zip', srv["path"])
        return send_file(archive_base + '.zip', as_attachment=True, download_name=(safe_user_filename(srv.get('name','server')) or 'server') + '.zip')
    except Exception as e:
        shutil.rmtree(temp_base, ignore_errors=True)
        return jsonify({"success": False, "message": str(e)}), 500

@app.route('/api/server/install/<folder>', methods=['POST'])
def install_requirements(folder):
    if "username" not in session:
        return jsonify({"success": False}), 401
    srv = db["servers"].get(folder)
    if not srv or srv["owner"] != session["username"]:
        return jsonify({"success": False})
    if srv.get("website_mode"):
        _set_provision_state(srv, "installing", "جاري تثبيت مكتبات الموقع")
        def install_site_deps():
            try:
                _install_website_dependencies(folder, srv)
                save_db(db)
                _set_provision_state(srv, "ready", "اكتمل تثبيت مكتبات الموقع")
            except Exception as exc:
                _set_provision_state(srv, "failed", str(exc))
        threading.Thread(target=install_site_deps, daemon=True).start()
        return jsonify({"success": True, "queued": True, "message": "بدأ فحص وتثبيت مكتبات الموقع"}), 202
    server_type = srv.get("type", "Python")
    log_path = os.path.join(srv["path"], "out.log")
    if server_type == "Node.js" and not os.path.isfile(os.path.join(srv["path"], "package.json")):
        return jsonify({"success": False, "message": "package.json غير موجود"}), 404
    if server_type == "PHP" and not os.path.isfile(os.path.join(srv["path"], "composer.json")):
        return jsonify({"success": False, "message": "composer.json غير موجود"}), 404

    _set_provision_state(srv, "installing", f"جاري تثبيت اعتماديات {server_type}")
    def install_standard_deps():
        try:
            with open(log_path, "a", encoding="utf-8") as log:
                auto_install_deps(srv["path"], server_type, log, strict=True)
            _set_provision_state(srv, "ready", "اكتمل تثبيت المكتبات بنجاح")
        except Exception as exc:
            _set_provision_state(srv, "failed", str(exc))
    threading.Thread(target=install_standard_deps, daemon=True).start()
    return jsonify({"success": True, "queued": True, "message": "بدأ التثبيت؛ ستظهر النتيجة بعد اكتمال فحص المكتبات"}), 202

# ============== API البوت ==============
@app.route('/api/bot/verify', methods=['POST'])
def bot_verify():
    data = request.get_json()
    api_key = data.get('api_key', '').strip()
    if not api_key:
        return jsonify({"success": False, "message": "API Key مطلوب"})
    username, user = get_user_by_api_key(api_key)
    if not username:
        return jsonify({"success": False, "message": "API Key غير صالح"})
    return jsonify({
        "success": True,
        "username": username,
        "is_admin": is_admin(username),
        "max_servers": user.get("max_servers", 2),
        "expiry_days": user.get("expiry_days", 365)
    })

@app.route('/api/bot/servers', methods=['GET'])
def bot_list_servers():
    api_key = request.args.get('api_key')
    if not api_key:
        return jsonify({"success": False, "message": "API Key مطلوب"}), 401
    username, _ = get_user_by_api_key(api_key)
    if not username:
        return jsonify({"success": False, "message": "API Key غير صالح"}), 401
    user_servers = []
    for folder, srv in db["servers"].items():
        if srv["owner"] == username:
            user_servers.append({
                "folder": folder,
                "title": srv["name"],
                "status": srv.get("status", "Stopped"),
                "uptime": uptime_str(srv.get("start_time")) if srv.get("status") == "Running" else "0 ثانية",
                "port": srv.get("port", "N/A"),
                "plan": srv.get("plan", "free"),
                "type": srv.get("type", "Python"),
                "storage_limit": srv.get("storage_limit", 100),
                "ram_limit": srv.get("ram_limit", 256),
                "cpu_limit": srv.get("cpu_limit", 0.5)
            })
    return jsonify({"success": True, "servers": user_servers})

@app.route('/api/bot/server/action', methods=['POST'])
def bot_server_action():
    data = request.get_json()
    api_key = data.get('api_key')
    folder = data.get('folder')
    action = data.get('action')
    if not all([api_key, folder, action]):
        return jsonify({"success": False, "message": "بيانات ناقصة"}), 400
    username, _ = get_user_by_api_key(api_key)
    if not username:
        return jsonify({"success": False, "message": "API Key غير صالح"}), 401
    srv = db["servers"].get(folder)
    if not srv or srv["owner"] != username:
        return jsonify({"success": False, "message": "غير مصرح"}), 403
    if action == "start":
        ok, msg = start_server_process(folder)
        return jsonify({"success": ok, "message": msg})
    elif action == "stop":
        ok = stop_server_process(folder)
        return jsonify({"success": ok, "message": "🛑 تم الإيقاف" if ok else "تعذر إيقاف العملية"})
    elif action == "restart":
        ok, msg = restart_server(folder)
        return jsonify({"success": ok, "message": msg})
    elif action == "delete":
        if not stop_server_process(folder):
            return jsonify({"success": False, "message": "تعذر إيقاف العملية؛ لم يتم حذف المشروع"}), 409
        if os.path.exists(srv["path"]):
            shutil.rmtree(srv["path"], ignore_errors=True)
        del db["servers"][folder]
        save_db(db)
        return jsonify({"success": True, "message": "🗑 تم الحذف"})
    return jsonify({"success": False, "message": "إجراء غير معروف"})

@app.route('/api/bot/console', methods=['GET'])
def bot_console():
    api_key = request.args.get('api_key')
    folder = request.args.get('folder')
    if not api_key or not folder:
        return jsonify({"success": False, "message": "بيانات ناقصة"}), 400
    username, _ = get_user_by_api_key(api_key)
    if not username:
        return jsonify({"success": False, "message": "API Key غير صالح"}), 401
    srv = db["servers"].get(folder)
    if not srv or srv["owner"] != username:
        return jsonify({"success": False, "message": "غير مصرح"}), 403
    log_path = os.path.join(srv["path"], "out.log")
    logs = "لا توجد مخرجات بعد"
    if os.path.exists(log_path):
        try:
            with open(log_path, 'r', encoding='utf-8', errors='ignore') as f:
                lines = f.read().split('\n')
                logs = '\n'.join(lines[-500:])
        except Exception:
            pass
    return jsonify({"success": True, "logs": logs})

@app.route('/api/bot/errors', methods=['GET'])
def bot_errors():
    api_key = request.args.get('api_key')
    folder = request.args.get('folder')
    if not api_key or not folder:
        return jsonify({"success": False, "message": "بيانات ناقصة"}), 400
    username, _ = get_user_by_api_key(api_key)
    if not username:
        return jsonify({"success": False, "message": "API Key غير صالح"}), 401
    srv = db["servers"].get(folder)
    if not srv or srv["owner"] != username:
        return jsonify({"success": False, "message": "غير مصرح"}), 403
    errors = "✅ لا توجد أخطاء مسجلة"
    error_path = os.path.join(srv["path"], "errors.log")
    if os.path.exists(error_path):
        try:
            with open(error_path, 'r', encoding='utf-8', errors='ignore') as f:
                content = f.read().strip()
                if content:
                    errors = '\n'.join(content.split('\n')[-300:])
        except Exception:
            pass
    return jsonify({"success": True, "errors": errors})

@app.route('/api/bot/install', methods=['POST'])
def bot_install():
    data = request.get_json()
    api_key = data.get('api_key')
    folder = data.get('folder')
    if not api_key or not folder:
        return jsonify({"success": False, "message": "بيانات ناقصة"}), 400
    username, _ = get_user_by_api_key(api_key)
    if not username:
        return jsonify({"success": False, "message": "API Key غير صالح"}), 401
    srv = db["servers"].get(folder)
    if not srv or srv["owner"] != username:
        return jsonify({"success": False, "message": "غير مصرح"}), 403
    server_type = srv.get("type", "Python")
    log_path = os.path.join(srv["path"], "out.log")
    
    if server_type == "Node.js":
        if not os.path.exists(os.path.join(srv["path"], "package.json")):
            return jsonify({"success": False, "message": "package.json غير موجود"}), 404
    elif server_type == "PHP":
        if not os.path.exists(os.path.join(srv["path"], "composer.json")):
            return jsonify({"success": False, "message": "composer.json غير موجود"}), 404
    else:
        if not os.path.exists(os.path.join(srv["path"], "requirements.txt")):
            return jsonify({"success": False, "message": "requirements.txt غير موجود"}), 404
    
    try:
        with open(log_path, "a", encoding='utf-8') as lf:
            lf.write(f"\n{'='*50}\n📦 بدء تثبيت ({server_type})...\n{'='*50}\n")
        
        if server_type == "Node.js":
            cmd = ["npm", "install"]
        elif server_type == "PHP":
            cmd = ["composer", "install", "--no-dev", "--prefer-dist"]
        else:
            cmd = [sys.executable, "-m", "pip", "install", "-r", "requirements.txt"]
        
        proc = subprocess.Popen(cmd, cwd=srv["path"], stdout=open(log_path, "a", encoding='utf-8'), stderr=subprocess.STDOUT)
        def wait_install():
            proc.wait()
            with open(log_path, "a", encoding='utf-8') as lf:
                lf.write("\n✅ تم التثبيت!\n" if proc.returncode == 0 else "\n❌ فشل التثبيت\n")
        threading.Thread(target=wait_install, daemon=True).start()
        return jsonify({"success": True, "message": f"📦 بدأ تثبيت {server_type} dependencies"})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)}), 500

@app.route('/api/bot/create_server', methods=['POST'])
def bot_create_server():
    data = request.get_json()
    api_key = data.get('api_key')
    name = data.get('name', '').strip()
    server_type = data.get('server_type', 'Python')
    if not api_key:
        return jsonify({"success": False, "message": "API Key مطلوب"}), 400
    if not name:
        return jsonify({"success": False, "message": "الرجاء إدخال اسم للسيرفر"}), 400
    username, user = get_user_by_api_key(api_key)
    if not username:
        return jsonify({"success": False, "message": "API Key غير صالح"}), 401
    user_srv_count = len([s for s in db["servers"].values() if s["owner"] == username])
    max_allowed = user.get("max_servers", 2)
    if user_srv_count >= max_allowed:
        return jsonify({"success": False, "message": f"وصلت للحد الأقصى ({max_allowed}) سيرفر"})
    if server_type not in ("Python", "Node.js", "PHP"):
        server_type = "Python"
    
    plan_id = user.get("plan", "free")
    plan = db["plans"].get(plan_id, db["plans"]["free"])
    
    folder = f"{username}_{re.sub(r'[^a-zA-Z0-9]', '', name)}_{int(time.time())}"
    path = os.path.join(get_user_servers_dir(username), folder)
    os.makedirs(path, exist_ok=True)
    assigned_port = get_assigned_port()
    db["servers"][folder] = {
        "name": name,
        "owner": username,
        "path": path,
        "type": server_type,
        "status": "Stopped",
        "created_at": str(datetime.now()),
        "startup_file": "",
        "pid": None,
        "port": assigned_port,
        "plan": plan_id,
        "storage_limit": plan["storage"],
        "ram_limit": plan["ram"],
        "cpu_limit": plan["cpu"]
    }
    save_db(db)
    return jsonify({"success": True, "message": f"✅ تم إنشاء السيرفر {name}", "folder": folder, "port": assigned_port})

@app.route('/api/bot/set_startup', methods=['POST'])
def bot_set_startup():
    data = request.get_json()
    api_key = data.get('api_key')
    folder = data.get('folder')
    filename = data.get('filename')
    if not all([api_key, folder, filename]):
        return jsonify({"success": False, "message": "بيانات ناقصة"}), 400
    username, _ = get_user_by_api_key(api_key)
    if not username:
        return jsonify({"success": False, "message": "API Key غير صالح"}), 401
    srv = db["servers"].get(folder)
    if not srv or srv["owner"] != username:
        return jsonify({"success": False, "message": "غير مصرح"}), 403
    file_path = os.path.join(srv["path"], filename)
    if not os.path.exists(file_path):
        return jsonify({"success": False, "message": "الملف غير موجود"}), 404
    srv["startup_file"] = filename
    save_db(db)
    return jsonify({"success": True, "message": f"✅ تم تعيين {filename} كملف التشغيل"})

# ============== دعم PHP ==============
@app.route('/api/php/run', methods=['POST'])
def run_php_code():
    if 'username' not in session:
        return jsonify({"success": False, "message": "غير مصرح"}), 401
    
    data = request.get_json()
    code = data.get('code', '').strip()
    
    if not code:
        return jsonify({"success": False, "message": "الكود مطلوب"})
    
    try:
        with tempfile.NamedTemporaryFile(mode='w', suffix='.php', delete=False, encoding='utf-8') as f:
            f.write('<?php\n')
            f.write(code)
            f.write('\n?>')
            temp_path = f.name
        
        result = subprocess.run(
            ['php', temp_path],
            capture_output=True,
            text=True,
            timeout=10
        )
        
        try:
            os.unlink(temp_path)
        except Exception:
            pass
        
        return jsonify({
            "success": True,
            "output": result.stdout,
            "error": result.stderr,
            "code": result.returncode
        })
    except subprocess.TimeoutExpired:
        return jsonify({"success": False, "message": "انتهت المهلة (10 ثواني)"})
    except FileNotFoundError:
        return jsonify({"success": False, "message": "PHP غير مثبت على السيرفر. قم بتثبيته باستخدام: sudo apt install php-cli"})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)})

@app.route('/api/php/upload', methods=['POST'])
def upload_php_file():
    if 'username' not in session:
        return jsonify({"success": False, "message": "غير مصرح"}), 401
    
    data = request.get_json()
    filename = data.get('filename', '').strip()
    content = data.get('content', '').strip()
    
    if not filename:
        return jsonify({"success": False, "message": "اسم الملف مطلوب"})
    
    if not filename.endswith('.php'):
        return jsonify({"success": False, "message": "يجب أن يكون الملف بصيغة .php"})
    
    if '..' in filename or '/' in filename or '\\' in filename:
        return jsonify({"success": False, "message": "اسم غير صالح"})
    
    file_path = os.path.join(PHP_DIR, filename)
    
    try:
        with open(file_path, 'w', encoding='utf-8') as f:
            if not content.strip().startswith('<?php'):
                f.write('<?php\n')
            f.write(content)
            if not content.strip().endswith('?>'):
                f.write('\n?>')
        return jsonify({"success": True, "message": f"✅ تم حفظ {filename}"})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)})

@app.route('/api/php/list', methods=['GET'])
def list_php_files():
    if 'username' not in session:
        return jsonify({"success": False, "message": "غير مصرح"}), 401
    
    files = []
    try:
        for f in os.listdir(PHP_DIR):
            if f.endswith('.php'):
                file_path = os.path.join(PHP_DIR, f)
                stat = os.stat(file_path)
                files.append({
                    "name": f,
                    "size": stat.st_size,
                    "modified": datetime.fromtimestamp(stat.st_mtime).strftime('%Y-%m-%d %H:%M')
                })
    except Exception as e:
        return jsonify({"success": False, "message": str(e)})
    
    return jsonify({"success": True, "files": files})

@app.route('/api/php/run-file', methods=['POST'])
def run_php_file():
    if 'username' not in session:
        return jsonify({"success": False, "message": "غير مصرح"}), 401
    
    data = request.get_json()
    filename = data.get('filename', '').strip()
    
    if not filename:
        return jsonify({"success": False, "message": "اسم الملف مطلوب"})
    
    if not filename.endswith('.php'):
        return jsonify({"success": False, "message": "اسم ملف غير صالح"})
    
    if '..' in filename or '/' in filename or '\\' in filename:
        return jsonify({"success": False, "message": "اسم غير صالح"})
    
    file_path = os.path.join(PHP_DIR, filename)
    
    if not os.path.exists(file_path):
        return jsonify({"success": False, "message": "الملف غير موجود"})
    
    try:
        result = subprocess.run(
            ['php', file_path],
            capture_output=True,
            text=True,
            timeout=10
        )
        
        return jsonify({
            "success": True,
            "output": result.stdout,
            "error": result.stderr,
            "code": result.returncode
        })
    except subprocess.TimeoutExpired:
        return jsonify({"success": False, "message": "انتهت المهلة (10 ثواني)"})
    except FileNotFoundError:
        return jsonify({"success": False, "message": "PHP غير مثبت على السيرفر"})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)})

@app.route('/api/php/delete', methods=['POST'])
def delete_php_file():
    if 'username' not in session:
        return jsonify({"success": False, "message": "غير مصرح"}), 401
    
    data = request.get_json()
    filename = data.get('filename', '').strip()
    
    if not filename:
        return jsonify({"success": False, "message": "اسم الملف مطلوب"})
    
    if not filename.endswith('.php'):
        return jsonify({"success": False, "message": "اسم ملف غير صالح"})
    
    if '..' in filename or '/' in filename or '\\' in filename:
        return jsonify({"success": False, "message": "اسم غير صالح"})
    
    file_path = os.path.join(PHP_DIR, filename)
    
    if not os.path.exists(file_path):
        return jsonify({"success": False, "message": "الملف غير موجود"})
    
    try:
        os.remove(file_path)
        return jsonify({"success": True, "message": f"✅ تم حذف {filename}"})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)})

@app.route('/api/php/get-content', methods=['POST'])
def get_php_content():
    if 'username' not in session:
        return jsonify({"success": False, "message": "غير مصرح"}), 401
    
    data = request.get_json()
    filename = data.get('filename', '').strip()
    
    if not filename or not filename.endswith('.php'):
        return jsonify({"success": False, "message": "اسم ملف غير صالح"})
    
    if '..' in filename or '/' in filename or '\\' in filename:
        return jsonify({"success": False, "message": "اسم غير صالح"})
    
    file_path = os.path.join(PHP_DIR, filename)
    
    if not os.path.exists(file_path):
        return jsonify({"success": False, "message": "الملف غير موجود"})
    
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
        return jsonify({"success": True, "content": content})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)})

@app.route('/api/php/update', methods=['POST'])
def update_php_file():
    if 'username' not in session:
        return jsonify({"success": False, "message": "غير مصرح"}), 401
    
    data = request.get_json()
    filename = data.get('filename', '').strip()
    content = data.get('content', '').strip()
    
    if not filename or not filename.endswith('.php'):
        return jsonify({"success": False, "message": "اسم ملف غير صالح"})
    
    if '..' in filename or '/' in filename or '\\' in filename:
        return jsonify({"success": False, "message": "اسم غير صالح"})
    
    file_path = os.path.join(PHP_DIR, filename)
    
    if not os.path.exists(file_path):
        return jsonify({"success": False, "message": "الملف غير موجود"})
    
    try:
        with open(file_path, 'w', encoding='utf-8') as f:
            f.write(content)
        return jsonify({"success": True, "message": f"✅ تم تحديث {filename}"})
    except Exception as e:
        return jsonify({"success": False, "message": str(e)})

# ============== التشغيل ==============
if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5001))
    app.run(host="0.0.0.0", port=port, debug=False, threaded=True)
