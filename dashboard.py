"""Локальный BI с живым SQL-подключением и переносимым HTML-снимком."""
import argparse
import json
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from mart import ROOT, DB, connect, setting


def render(db_path):
    # Три чтения видят одно и то же состояние, даже если запустили обновление.
    with closing(connect(db_path, readonly=True)) as db:
        db.execute("BEGIN")
        data = {
            "dates": [dict(r) for r in db.execute(
                "SELECT batch_id, snapshot_at FROM ops_applied_batch ORDER BY snapshot_at")],
            "quality": [dict(r) for r in db.execute(
                "SELECT * FROM dm_quality ORDER BY snapshot_at,country,needs_review")],
            "links": [dict(r) for r in db.execute(
                "SELECT * FROM dm_links ORDER BY snapshot_at,age_days DESC,russian_lei")],
        }
    template = (ROOT / "bi" / "dashboard.html").read_text(encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    return template.replace("/*DATASET*/", payload)


def serve(db_path, port):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.split("?")[0] != "/":
                self.send_error(404)
                return
            body = render(db_path).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        print(f"Дашборд открыт на http://127.0.0.1:{port}/  ·  Ctrl+C для остановки", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["export", "serve"])
    parser.add_argument("--db", type=Path, default=DB)
    parser.add_argument("--port", type=int, default=int(setting("DASHBOARD_PORT", "8765")))
    parser.add_argument("--out", type=Path, default=ROOT / "build" / "dashboard.html")
    args = parser.parse_args()
    if args.action == "export":
        html = render(args.db)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(html, encoding="utf-8")
        print(f"Готово — {args.out}")
    else:
        serve(args.db, args.port)
