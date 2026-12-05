#!/usr/bin/env python3
"""Start an isolated full stack, run pytest, and always remove owned resources."""
import argparse
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import time
from urllib.request import urlopen
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_http(url, process, timeout=180):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if process.poll() is not None:
            raise RuntimeError(f"Server exited before becoming ready: {url}")
        try:
            with urlopen(url, timeout=2) as response:
                if response.status == 200:
                    return
        except (OSError, TimeoutError):
            pass
        time.sleep(0.5)
    raise RuntimeError(f"Timed out waiting for {url}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=["parallel", "serial", "individual"], default="parallel")
    parser.add_argument("--test", default="")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--skip-install", action="store_true")
    parser.add_argument("--ui-dir", type=Path, default=ROOT.parent / "connection-e2e-angular")
    parser.add_argument("--api-dir", type=Path, default=ROOT.parent / "connection-e2e-python")
    args = parser.parse_args()
    if args.mode == "individual" and not args.test:
        parser.error("--mode individual requires --test tests/test_e2e.py::test_name")
    if args.test and (not re.fullmatch(r"tests/[A-Za-z0-9_/-]+\.py::[A-Za-z0-9_]+", args.test)):
        parser.error("--test must be a node ID under tests/")
    if args.workers < 1:
        parser.error("--workers must be positive")
    ui, api = args.ui_dir.resolve(), args.api_dir.resolve()
    artifacts = ROOT / "artifacts"
    artifacts.mkdir(exist_ok=True)
    processes, logs = [], []
    container = f"connection-e2e-{uuid4().hex[:12]}"
    image = json.loads((ROOT / "runtime.json").read_text())["postgres_image"]
    api_port, ui_port = free_port(), free_port()
    while ui_port == api_port:
        ui_port = free_port()
    env = os.environ.copy()
    env.update(API_URL=f"http://127.0.0.1:{api_port}", BASE_URL=f"http://127.0.0.1:{ui_port}")
    env["API_TARGET"] = env["API_URL"]
    code = 1
    def interrupt(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, interrupt)
    try:
        if not args.skip_install:
            subprocess.run([sys.executable, "-m", "pip", "install", "-r", str(ROOT / "requirements.txt"), "-r", str(api / "requirements.txt")], check=True)
            subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], check=True)
            subprocess.run(["npm", "ci"], cwd=ui, check=True)
        subprocess.run(["npm", "run", "build"], cwd=ui, check=True)
        subprocess.run(["docker", "run", "--rm", "-d", "--name", container,
                        "-e", "POSTGRES_USER=e2e", "-e", "POSTGRES_PASSWORD=e2e",
                        "-e", "POSTGRES_DB=connection_e2e", "-p", "127.0.0.1::5432", image], check=True)
        mapping = subprocess.check_output(["docker", "port", container, "5432/tcp"], text=True).strip()
        db_port = mapping.rsplit(":", 1)[1]
        env["DATABASE_URL"] = f"postgresql://e2e:e2e@127.0.0.1:{db_port}/connection_e2e"
        for _ in range(90):
            if subprocess.run(["docker", "exec", container, "pg_isready", "-h", "127.0.0.1", "-U", "e2e", "-d", "connection_e2e"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
                break
            time.sleep(1)
        else:
            raise RuntimeError("PostgreSQL did not become ready")
        versions = {}
        for name, directory in [("ui", ui), ("api", api), ("e2e", ROOT)]:
            versions[name] = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=directory, text=True).strip()
        versions["postgres_image"] = image
        (artifacts / "versions.json").write_text(json.dumps(versions, indent=2) + "\n")
        for name, command, directory, url in [
            ("api", [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(api_port)], api, env["API_URL"] + "/api/health"),
            ("ui", ["npm", "run", "start:e2e", "--", "--port", str(ui_port)], ui, env["BASE_URL"]),
        ]:
            log = (artifacts / f"{name}.log").open("w")
            logs.append(log)
            process = subprocess.Popen(command, cwd=directory, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            processes.append(process)
            wait_http(url, process)
        command = [sys.executable, "-m", "pytest", "--base-url", env["BASE_URL"], "--junitxml", str(artifacts / "junit.xml")]
        if args.mode == "parallel":
            command += ["-n", str(args.workers)]
        if args.test:
            command.append(args.test)
        test_process = subprocess.Popen(command, cwd=ROOT, env=env, start_new_session=True)
        processes.append(test_process)
        code = test_process.wait()
        import psycopg
        with psycopg.connect(env["DATABASE_URL"]) as db:
            projects = db.execute("SELECT count(*) FROM projects").fetchone()[0]
            tasks = db.execute("SELECT count(*) FROM tasks").fetchone()[0]
            version = db.execute("SHOW server_version").fetchone()[0]
        (artifacts / "isolation.json").write_text(json.dumps({
            "remaining_projects": projects, "remaining_tasks": tasks, "postgres_version": version,
        }, indent=2) + "\n")
        if projects or tasks:
            raise RuntimeError("Test fixtures left data behind; see artifacts/isolation.json")
    except (subprocess.CalledProcessError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        code = 1
    except KeyboardInterrupt:
        code = 130
    finally:
        for process in reversed(processes):
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
        for log in logs:
            log.close()
        with (artifacts / "postgres.log").open("w") as log:
            subprocess.run(["docker", "logs", container], stdout=log, stderr=subprocess.STDOUT)
        subprocess.run(["docker", "rm", "-f", container], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
