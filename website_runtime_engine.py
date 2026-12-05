"""Mazaji website runtime detection and build helpers.

This module provides best-effort support for common web stacks. It never edits
application source files to guess at business logic. Uploaded application code
is executed as the account owner, so only deploy trusted project archives.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
try:
    import tomllib
except ImportError:  # Python 3.10 compatibility for simple Cargo manifests
    tomllib = None
from pathlib import Path
from typing import Any

IGNORED_DIRS = {
    ".git", "node_modules", ".venv", "venv", "__pycache__", ".next",
    ".nuxt", ".output", "target", "bin", "obj", "vendor", "dist",
    "build", ".mazaji-build", ".mazaji-publish", "coverage",
}

RUNTIME_LABELS = {
    "static": "HTML / CSS / JavaScript",
    "node": "Node.js / JavaScript / TypeScript",
    "bun": "Bun / JavaScript / TypeScript",
    "deno": "Deno / TypeScript",
    "python": "Python",
    "php": "PHP",
    "ruby": "Ruby",
    "go": "Go",
    "java": "Java / Kotlin / JVM",
    "dotnet": ".NET / C#",
    "rust": "Rust",
    "elixir": "Elixir",
    "custom": "Custom / Procfile",
}


def _safe_json(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            # Deno JSONC: strip full-line/block comments and trailing commas conservatively.
            raw = re.sub(r"(?m)^\s*//.*$", "", raw)
            raw = re.sub(r"/\*.*?\*/", "", raw, flags=re.S)
            raw = re.sub(r",\s*([}\]])", r"\1", raw)
            data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _walk_files(root: Path, max_depth: int = 4):
    for current, dirs, files in os.walk(root):
        rel = Path(current).relative_to(root)
        depth = len(rel.parts)
        dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS and not d.startswith("."))
        if depth >= max_depth:
            dirs[:] = []
        for filename in files:
            yield Path(current) / filename


def find_project_root(project_path: str | Path) -> Path:
    """Resolve ZIP wrapper folders without following symlinks outside the upload."""
    base = Path(project_path).resolve()
    current = base
    markers = {
        "package.json", "deno.json", "deno.jsonc", "manage.py", "requirements.txt",
        "index.html", "index.htm", "index.php", "composer.json", "Gemfile",
        "go.mod", "go.work", "Cargo.toml", "pom.xml", "build.gradle",
        "build.gradle.kts", "mix.exs", "Procfile", ".mazagi.json",
        "CMakeLists.txt", "Makefile",
    }
    for _ in range(4):
        try:
            items = [p for p in current.iterdir() if p.name not in IGNORED_DIRS and p.name != "__MACOSX"]
        except OSError:
            break
        if any(p.name in markers or p.suffix.lower() in {".csproj", ".sln"} for p in items if p.is_file()):
            return current
        dirs = [p for p in items if p.is_dir() and not p.is_symlink() and not p.name.startswith(".")]
        files = [p for p in items if p.is_file()]
        if len(dirs) == 1 and not files:
            current = dirs[0]
            continue
        marker_dirs = []
        for candidate in _walk_files(current, max_depth=3):
            if candidate.name in markers or candidate.suffix.lower() in {".csproj", ".sln"}:
                marker_dirs.append(candidate.parent)
                if len(set(marker_dirs)) > 1:
                    break
        if len(set(marker_dirs)) == 1:
            return marker_dirs[0]
        break
    return current


def _rel(path: Path, root: Path) -> str:
    value = path.resolve().relative_to(root.resolve()).as_posix()
    return "" if value == "." else value


def _first_file(root: Path, names=(), suffixes=()):
    candidates = list(_walk_files(root))
    for name in names:
        hit = next((p for p in candidates if p.name == name), None)
        if hit:
            return hit
    for suffix in suffixes:
        hit = next((p for p in candidates if p.suffix.lower() == suffix.lower()), None)
        if hit:
            return hit
    return None


def analyze_website_project(project_path: str | Path) -> dict[str, Any]:
    """Detect supported website runtimes and return stable metadata for Mazaji."""
    project_abs = Path(project_path).resolve()
    root = find_project_root(project_abs)
    rel_root = _rel(root, project_abs)

    def result(runtime: str, framework: str | None = None, entrypoint: str = "", **extra):
        procfile = root / "Procfile"
        if procfile.is_file():
            web_command = _procfile_web_command(procfile)
            if web_command:
                extra.setdefault("procfile_start_command", web_command)
        return {
            "runtime": runtime,
            "framework": framework or runtime,
            "root": rel_root,
            "project_root": rel_root,
            "entrypoint": entrypoint,
            "runtime_label": RUNTIME_LABELS.get(runtime, runtime),
            **extra,
        }

    custom_config = root / ".mazagi.json"
    if custom_config.is_file():
        config = _safe_json(custom_config)
        start = str(config.get("start") or config.get("startCommand") or "").strip()
        if start:
            runtime = str(config.get("runtime") or "custom").strip().lower()
            allowed = {"custom", "node", "bun", "deno", "python", "php", "ruby", "go", "java", "dotnet", "rust", "elixir"}
            if runtime not in allowed:
                raise ValueError("قيمة runtime داخل .mazagi.json غير مدعومة")
            if len(start) > 2000:
                raise ValueError("أمر start في .mazagi.json أطول من الحد المسموح (2000 حرف)")
            build = config.get("build", [])
            if isinstance(build, str):
                build = [build]
            if (not isinstance(build, list) or len(build) > 10 or
                    any(not isinstance(x, str) or not x.strip() or len(x) > 2000 for x in build)):
                raise ValueError("خاصية build يجب أن تكون نصاً أو قائمة من 10 أوامر كحد أقصى، وكل أمر حتى 2000 حرف")
            working_dir = str(config.get("workingDir") or "")
            if len(working_dir) > 300 or working_dir.startswith(("/", "\\")) or ".." in Path(working_dir).parts:
                raise ValueError("workingDir في .mazagi.json يجب أن يكون مساراً نسبياً داخل المشروع")
            return result(runtime, config.get("framework") or runtime, str(config.get("entrypoint") or ""),
                          custom_start_command=start, custom_build_commands=build,
                          custom_working_dir=working_dir)
        raise ValueError("ملف .mazagi.json موجود لكن لا يحتوي start أو startCommand")

    # Deno takes priority over package.json when deno.json/deno.jsonc exists.
    deno_manifest = next((root / name for name in ("deno.json", "deno.jsonc") if (root / name).is_file()), None)
    if deno_manifest or (root / "deno.lock").is_file():
        manifest = _safe_json(deno_manifest) if deno_manifest else {}
        tasks = manifest.get("tasks") if isinstance(manifest.get("tasks"), dict) else {}
        entry = str(manifest.get("main") or "main.ts")
        if not (root / entry).is_file():
            main = _first_file(root, names=("main.ts", "main.js", "mod.ts", "server.ts", "server.js"))
            entry = _rel(main, root) if main else ""
        return result("deno", "deno", entry, has_start_task=bool(tasks.get("start")), has_build_task=bool(tasks.get("build")))

    package_path = root / "package.json"
    if package_path.is_file():
        package = _safe_json(package_path)
        if not package:
            raise ValueError("ملف package.json غير صالح أو فارغ")
        bun_lock = any((root / n).is_file() for n in ("bun.lock", "bun.lockb"))
        runtime = "bun" if bun_lock else "node"
        return result(runtime, runtime, str(package.get("main") or ""))

    if (root / "manage.py").is_file():
        return result("python", "django", "manage.py")

    php_index = root / "index.php"
    public_php = root / "public" / "index.php"
    artisan = root / "artisan"
    if artisan.is_file() and public_php.is_file():
        return result("php", "laravel", "artisan")
    if php_index.is_file():
        return result("php", "php", "index.php")
    if public_php.is_file():
        return result("php", "php", "index.php", root=_rel(public_php.parent, project_abs))
    composer = root / "composer.json"
    if composer.is_file():
        php_file = _first_file(root, names=("index.php",))
        if php_file:
            return result("php", "php", _rel(php_file, root))
        raise ValueError("وجدت composer.json لكن لم أجد index.php؛ تحقق من مجلد public أو ملف بدء PHP")

    # .NET: project/solution file. Prefer a web SDK csproj when possible.
    dotnet_files = [p for p in _walk_files(root) if p.suffix.lower() == ".csproj"]
    if dotnet_files or any(p.suffix.lower() == ".sln" for p in root.iterdir() if p.is_file()):
        preferred = next((p for p in dotnet_files if "web" in p.read_text(encoding="utf-8", errors="ignore")[:12000].lower()), None)
        project = preferred or (dotnet_files[0] if dotnet_files else next(p for p in root.iterdir() if p.suffix.lower() == ".sln"))
        return result("dotnet", "aspnetcore", _rel(project, root), project_file=_rel(project, root))

    # Ruby/Rails/Rack.
    if (root / "Gemfile").is_file():
        if (root / "config" / "application.rb").is_file() and (root / "bin" / "rails").is_file():
            framework = "rails"
        elif (root / "config.ru").is_file():
            framework = "rack"
        else:
            framework = "ruby"
        entry = "config.ru" if framework == "rack" else "bin/rails" if framework == "rails" else str(_rel(_first_file(root, names=("app.rb", "main.rb", "server.rb")) or root / "", root))
        return result("ruby", framework, entry)

    # Go modules/workspaces.
    if (root / "go.mod").is_file() or (root / "go.work").is_file() or (root / "main.go").is_file():
        entry = "main.go" if (root / "main.go").is_file() else ""
        return result("go", "go", entry)

    # Java / Kotlin JVM web apps.
    if any((root / name).is_file() for name in ("pom.xml", "build.gradle", "build.gradle.kts", "gradlew")):
        if (root / "pom.xml").is_file():
            build_system = "maven"
        else:
            build_system = "gradle"
        return result("java", "spring" if (root / "src" / "main" / "java").exists() else "jvm", "", build_system=build_system)

    # Rust web apps.
    if (root / "Cargo.toml").is_file():
        return result("rust", "rust", "")

    # Elixir/Phoenix.
    if (root / "mix.exs").is_file():
        text = (root / "mix.exs").read_text(encoding="utf-8", errors="ignore")[:100000].lower()
        framework = "phoenix" if "phoenix" in text or any(root.glob("lib/*_web/endpoint.ex")) else "elixir"
        return result("elixir", framework, "mix.exs")

    # Python (Django handled above).
    py_files = [p for p in _walk_files(root) if p.suffix == ".py"]
    py_text = "\n".join(p.read_text(encoding="utf-8", errors="ignore")[:200000] for p in py_files[:8]).lower()
    if py_files:
        preferred = next((p for p in py_files if p.name in {"app.py", "main.py", "wsgi.py"}), py_files[0])
        framework = "fastapi" if "fastapi" in py_text else "flask" if "flask" in py_text else "python"
        return result("python", framework, _rel(preferred, root))

    # Procfile is a deliberate deployment contract for unusual language stacks.
    procfile = root / "Procfile"
    if procfile.is_file():
        web_command = ""
        for line in procfile.read_text(encoding="utf-8", errors="ignore").splitlines():
            match = re.match(r"^\s*web\s*:\s*(.+?)\s*$", line)
            if match:
                web_command = match.group(1)
                break
        if web_command:
            return result("custom", "procfile", "Procfile", custom_start_command=web_command, custom_build_commands=[])

    # Static HTML must be last, so it cannot hide a server-side project.
    html = _first_file(root, names=("index.html", "index.htm"), suffixes=(".html", ".htm"))
    if html:
        return result("static", "static", _rel(html, root), root=_rel(html.parent, project_abs))

    if (root / "Dockerfile").is_file():
        raise ValueError("تم العثور على Dockerfile. تشغيل Docker داخل خدمة مزاجي غير مفعّل حالياً؛ أضف .mazagi.json مع أوامر build/start أو انشر Dockerfile كخدمة مستقلة")
    raise ValueError("لم أتعرف على نوع المشروع. أضف .mazagi.json مع runtime وstart، أو Procfile يحتوي web: command")


def _run(command: list[str], cwd: Path, log, timeout: int = 900, env: dict[str, str] | None = None):
    log.write("\n▶ " + " ".join(shlex.quote(str(x)) for x in command) + "\n")
    log.flush()
    result = subprocess.run(command, cwd=str(cwd), stdout=log, stderr=subprocess.STDOUT,
                            timeout=timeout, check=False, env=env)
    if result.returncode != 0:
        raise RuntimeError(f"فشل الأمر ({result.returncode}): {command[0]}")


def install_extra_runtime(srv: dict, log, env: dict[str, str] | None = None) -> bool:
    """Install/build dependencies for non-legacy runtimes. Returns False if not handled."""
    runtime = srv.get("website_runtime")
    project = Path(srv["path"]).resolve()
    project_root = (project / (srv.get("website_project_root") or "")).resolve()
    site_root = (project / (srv.get("site_root") or "")).resolve()
    if runtime not in {"bun", "deno", "ruby", "go", "java", "dotnet", "rust", "elixir", "custom"}:
        return False

    def require(executable: str):
        found = shutil.which(executable)
        if not found:
            raise RuntimeError(f"{executable} غير مثبت في بيئة مزاجي. أعد نشر لوحة مزاجي بعد تحديث railpack.json")
        return found

    if runtime == "bun":
        bun = require("bun")
        lock = any((site_root / n).is_file() for n in ("bun.lock", "bun.lockb"))
        args = [bun, "install"] + (["--frozen-lockfile"] if lock else [])
        _run(args, site_root, log, 900, env=env)
        package = _safe_json(site_root / "package.json")
        scripts = package.get("scripts") or {}
        if scripts.get("build"):
            _run([bun, "run", "build"], site_root, log, 1200, env=env)
        if not (scripts.get("start") or scripts.get("dev")):
            for candidate in ("dist", "build", "out"):
                if (site_root / candidate / "index.html").is_file():
                    srv["website_runtime"] = "static"
                    srv["site_root"] = str((site_root / candidate).relative_to(project))
                    log.write(f"\n✅ تم بناء واجهة Bun الثابتة؛ سيتم تقديم الملفات من {candidate}\n")
                    break
        return True

    if runtime == "deno":
        deno = require("deno")
        entry = srv.get("site_entrypoint") or "main.ts"
        if entry and (site_root / entry).is_file():
            _run([deno, "cache", entry], site_root, log, 900, env=env)
        manifest = _safe_json(site_root / "deno.json")
        tasks = manifest.get("tasks") if isinstance(manifest.get("tasks"), dict) else {}
        if tasks.get("build"):
            _run([deno, "task", "build"], site_root, log, 1200, env=env)
        if not tasks.get("start"):
            for candidate in ("dist", "build", "out"):
                if (site_root / candidate / "index.html").is_file():
                    srv["website_runtime"] = "static"
                    srv["site_root"] = str((site_root / candidate).relative_to(project))
                    log.write(f"\n✅ تم بناء واجهة Deno الثابتة؛ سيتم تقديم الملفات من {candidate}\n")
                    break
        return True

    if runtime == "ruby":
        bundle = require("bundle")
        _run([bundle, "install", "--jobs", "4", "--retry", "2"], project_root, log, 1200, env=env)
        return True

    if runtime == "go":
        go = require("go")
        if (project_root / "go.mod").is_file():
            _run([go, "mod", "download"], project_root, log, 1200, env=env)
        # Find the first main package using go list; do not guess a package path.
        query = subprocess.run([go, "list", "-f", "{{if eq .Name \"main\"}}{{.Dir}}{{end}}", "./..."],
                               cwd=str(project_root), stdout=subprocess.PIPE, stderr=log,
                               text=True, timeout=300, check=False, env=env)
        if query.returncode != 0:
            raise RuntimeError("تعذر تحديد حزمة Go الرئيسية؛ راجع أخطاء go list")
        candidates = [line.strip() for line in query.stdout.splitlines() if line.strip()]
        if not candidates:
            raise RuntimeError("لم أجد حزمة Go من نوع main يمكن تشغيلها")
        build_dir = project_root / ".mazaji-build"
        build_dir.mkdir(exist_ok=True)
        binary = build_dir / "app"
        _run([go, "build", "-o", str(binary), candidates[0]], project_root, log, 1800, env=env)
        srv["website_artifact"] = str(binary.relative_to(project))
        return True

    if runtime == "java":
        java = require("java")
        build_system = srv.get("website_build_system") or "maven"
        if build_system == "maven":
            wrapper = project_root / "mvnw"
            mvn = shutil.which("mvn")
            command = ["/bin/sh", str(wrapper), "-DskipTests", "package"] if wrapper.is_file() else ([mvn, "-DskipTests", "package"] if mvn else None)
            if not command:
                raise RuntimeError("مشروع Maven يحتاج mvn أو ملف mvnw")
            _run(command, project_root, log, 1800, env=env)
            jars = sorted((project_root / "target").glob("*.jar"))
        else:
            wrapper = project_root / "gradlew"
            gradle = shutil.which("gradle")
            command = ["/bin/sh", str(wrapper), "bootJar", "--no-daemon", "-x", "test"] if wrapper.is_file() else ([gradle, "bootJar", "--no-daemon", "-x", "test"] if gradle else None)
            if not command:
                raise RuntimeError("مشروع Gradle يحتاج gradle أو ملف gradlew")
            _run(command, project_root, log, 1800, env=env)
            jars = sorted((project_root / "build" / "libs").glob("*.jar"))
        jars = [p for p in jars if not p.name.endswith(("-plain.jar", "-sources.jar", "-javadoc.jar"))]
        if not jars:
            raise RuntimeError("انتهى بناء Java لكن لم يتم العثور على ملف JAR قابل للتشغيل")
        srv["website_artifact"] = str(jars[0].relative_to(project))
        return True

    if runtime == "dotnet":
        dotnet = require("dotnet")
        project_file = project_root / (srv.get("website_project_file") or srv.get("site_entrypoint") or "")
        if not project_file.is_file() or project_file.suffix.lower() != ".csproj":
            projects = list(project_root.rglob("*.csproj"))
            if not projects:
                raise RuntimeError("لم أجد ملف .csproj داخل مشروع .NET")
            project_file = projects[0]
        output = project_file.parent / ".mazaji-publish"
        _run([dotnet, "restore", str(project_file)], project_root, log, 1200, env=env)
        _run([dotnet, "publish", str(project_file), "-c", "Release", "-o", str(output)], project_root, log, 1800, env=env)
        dlls = list(output.glob("*.dll"))
        app_dlls = [p for p in dlls if not p.name.lower().endswith((".views.dll", ".resources.dll"))]
        if not app_dlls:
            raise RuntimeError("انتهى نشر .NET لكن لم يتم العثور على DLL للتشغيل")
        preferred = next((p for p in app_dlls if p.stem == project_file.stem), app_dlls[0])
        srv["website_artifact"] = str(preferred.relative_to(project))
        return True

    if runtime == "rust":
        cargo = require("cargo")
        _run([cargo, "build", "--release"], project_root, log, 1800, env=env)
        manifest_path = project_root / "Cargo.toml"
        package_name = ""
        try:
            if tomllib is None:
                raise RuntimeError("tomllib unavailable")
            data = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
            package_name = (data.get("package") or {}).get("name", "")
        except Exception:
            match = re.search(r"(?m)^\s*name\s*=\s*['\"]([^'\"]+)", manifest_path.read_text(encoding="utf-8", errors="ignore"))
            package_name = match.group(1) if match else ""
        if not package_name:
            raise RuntimeError("تعذر قراءة اسم تطبيق Rust من Cargo.toml")
        binary = project_root / "target" / "release" / package_name.replace("-", "_")
        if not binary.is_file():
            binary = project_root / "target" / "release" / package_name
        if not binary.is_file():
            raise RuntimeError("انتهى بناء Rust لكن لم يتم العثور على الملف التنفيذي")
        srv["website_artifact"] = str(binary.relative_to(project))
        return True

    if runtime == "elixir":
        mix = require("mix")
        _run([mix, "local.hex", "--force"], project_root, log, 300, env=env)
        _run([mix, "local.rebar", "--force"], project_root, log, 300, env=env)
        _run([mix, "deps.get"], project_root, log, 1200, env=env)
        _run([mix, "compile"], project_root, log, 1200, env=env)
        return True

    if runtime == "custom":
        config_path = project_root / ".mazagi.json"
        if config_path.is_file():
            config = _safe_json(config_path)
            commands = config.get("build", [])
            if isinstance(commands, str):
                commands = [commands]
            for command in commands:
                _run(["/bin/sh", "-lc", command], project_root, log, 1200, env=env)
        return True

    return False


def extra_start_command(srv: dict, port: int, base_dir: str):
    """Return (argv, cwd) for extended runtimes; None means use legacy app logic."""
    runtime = srv.get("website_runtime")
    project = Path(srv["path"]).resolve()
    site_root = (project / (srv.get("site_root") or "")).resolve()
    project_root = (project / (srv.get("website_project_root") or srv.get("site_root") or "")).resolve()

    # A Procfile's web process is an explicit project-level start contract.
    explicit_start = srv.get("custom_start_command") or srv.get("procfile_start_command")
    if explicit_start:
        working = (project_root / (srv.get("custom_working_dir") or "")).resolve()
        if os.path.commonpath([str(project_root), str(working)]) != str(project_root):
            raise RuntimeError("مجلد تشغيل المشروع يقع خارج مجلد الملفات المرفوعة")
        if not working.is_dir():
            raise RuntimeError("مجلد workingDir المحدد غير موجود داخل المشروع")
        return ["/bin/sh", "-lc", str(explicit_start)], str(working)

    if runtime == "bun":
        bun = shutil.which("bun")
        if not bun:
            raise RuntimeError("Bun غير مثبت؛ أعد نشر مزاجي بعد تحديث بيئة اللغات")
        package = _safe_json(site_root / "package.json")
        if (package.get("scripts") or {}).get("start"):
            return [bun, "run", "start"], str(site_root)
        if (package.get("scripts") or {}).get("dev"):
            return [bun, "run", "dev", "--", "--host", "0.0.0.0", "--port", str(port)], str(site_root)
        raise RuntimeError("مشروع Bun يحتاج scripts.start أو scripts.dev في package.json")

    if runtime == "deno":
        deno = shutil.which("deno")
        if not deno:
            raise RuntimeError("Deno غير مثبت؛ أعد نشر مزاجي بعد تحديث بيئة اللغات")
        manifest = _safe_json(site_root / "deno.json")
        tasks = manifest.get("tasks") if isinstance(manifest.get("tasks"), dict) else {}
        if tasks.get("start"):
            return [deno, "task", "start"], str(site_root)
        entry = srv.get("site_entrypoint") or "main.ts"
        if not (site_root / entry).is_file():
            raise RuntimeError("ملف بدء Deno غير موجود")
        return [deno, "run", "--allow-net", "--allow-env", "--allow-read", entry], str(site_root)

    if runtime == "ruby":
        bundle = shutil.which("bundle")
        if not bundle:
            raise RuntimeError("Bundler غير مثبت؛ أعد نشر مزاجي بعد تحديث بيئة اللغات")
        if (project_root / "config" / "application.rb").is_file():
            return [bundle, "exec", "rails", "server", "-b", "0.0.0.0", "-p", str(port)], str(project_root)
        if (project_root / "config.ru").is_file():
            rackup = shutil.which("rackup")
            if rackup:
                return [bundle, "exec", rackup, "-o", "0.0.0.0", "-p", str(port)], str(project_root)
            return [bundle, "exec", "ruby", "-S", "rackup", "-o", "0.0.0.0", "-p", str(port)], str(project_root)
        procfile = project_root / "Procfile"
        if procfile.is_file():
            command = _procfile_web_command(procfile)
            if command:
                return ["/bin/sh", "-lc", command], str(project_root)
        entry = srv.get("site_entrypoint") or "app.rb"
        if not entry or not (project_root / entry).is_file():
            raise RuntimeError("لم أجد نقطة تشغيل Ruby؛ أضف config.ru أو Procfile أو app.rb")
        return [bundle, "exec", "ruby", entry], str(project_root)

    if runtime == "go":
        binary = srv.get("website_artifact")
        if not binary:
            raise RuntimeError("لم يتم بناء تطبيق Go")
        return [str(project / binary)], str(project_root)

    if runtime == "java":
        java = shutil.which("java")
        if not java:
            raise RuntimeError("Java غير مثبت؛ أعد نشر مزاجي بعد تحديث بيئة اللغات")
        jar = srv.get("website_artifact")
        if not jar:
            raise RuntimeError("لم يتم العثور على JAR بعد بناء مشروع Java")
        return [java, "-jar", str(project / jar)], str(project_root)

    if runtime == "dotnet":
        dotnet = shutil.which("dotnet")
        if not dotnet:
            raise RuntimeError(".NET SDK غير مثبت؛ أعد نشر مزاجي بعد تحديث بيئة اللغات")
        artifact = srv.get("website_artifact")
        if not artifact:
            raise RuntimeError("لم يتم العثور على DLL بعد بناء مشروع .NET")
        return [dotnet, str(project / artifact)], str(project_root)

    if runtime == "rust":
        binary = srv.get("website_artifact")
        if not binary:
            raise RuntimeError("لم يتم بناء تطبيق Rust")
        return [str(project / binary)], str(project_root)

    if runtime == "elixir":
        mix = shutil.which("mix")
        if not mix:
            raise RuntimeError("Elixir غير مثبت؛ أعد نشر مزاجي بعد تحديث بيئة اللغات")
        if srv.get("website_framework") == "phoenix":
            return [mix, "phx.server"], str(project_root)
        procfile = project_root / "Procfile"
        command = _procfile_web_command(procfile) if procfile.is_file() else ""
        if command:
            return ["/bin/sh", "-lc", command], str(project_root)
        raise RuntimeError("مشروع Elixir غير محدد كخادم ويب؛ أضف web: داخل Procfile")

    if runtime == "custom":
        command = srv.get("custom_start_command")
        if not command:
            raise RuntimeError("لم يتم تحديد أمر التشغيل")
        working = (project_root / (srv.get("custom_working_dir") or "")).resolve()
        if os.path.commonpath([str(project_root), str(working)]) != str(project_root):
            raise RuntimeError("workingDir في إعداد المشروع خارج مجلد المشروع")
        return ["/bin/sh", "-lc", str(command)], str(working)

    return None


def _procfile_web_command(path: Path) -> str:
    try:
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            match = re.match(r"^\s*web\s*:\s*(.+?)\s*$", line)
            if match:
                return match.group(1)
    except OSError:
        pass
    return ""
