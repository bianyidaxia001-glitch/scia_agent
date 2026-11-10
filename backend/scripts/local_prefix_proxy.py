"""本地模拟「服务器反代子路径」部署，验证 /scia/ 下前端与接口是否都通。

服务器上的形态是：
    浏览器 → https://IP/scia/... → nginx location /scia/ { proxy_pass http://127.0.0.1:8010/; }

本脚本用标准库复刻这一步：监听 8010，剥掉 /scia 前缀后转发到后端的 8001，
用来提前暴露「资源 404 / 接口打到根路径 / 路由前缀不对」这类只在反代下才出现的问题。
"""

from __future__ import annotations

import http.client
import socketserver
import sys
import threading
from http.server import BaseHTTPRequestHandler

BACKEND_HOST = "127.0.0.1"
BACKEND_PORT = 8001
LISTEN_PORT = 8010
PREFIX = "/scia"

HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade", "host",
}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # 静音
        pass

    def _proxy(self) -> None:
        path = self.path
        if not path.startswith(PREFIX):
            self.send_error(404, "outside prefix")
            return
        stripped = path[len(PREFIX):] or "/"

        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None

        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
        headers["X-Forwarded-Prefix"] = PREFIX
        headers["X-Forwarded-Proto"] = "http"

        conn = http.client.HTTPConnection(BACKEND_HOST, BACKEND_PORT, timeout=120)
        try:
            conn.request(self.command, stripped, body=body, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
            self.send_response(resp.status)
            for k, v in resp.getheaders():
                if k.lower() in HOP or k.lower() == "content-length":
                    continue
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        finally:
            conn.close()

    do_GET = _proxy
    do_POST = _proxy
    do_PUT = _proxy
    do_PATCH = _proxy
    do_DELETE = _proxy
    do_HEAD = _proxy


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main() -> int:
    srv = Server(("127.0.0.1", LISTEN_PORT), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    print(f"前缀代理已启动：http://127.0.0.1:{LISTEN_PORT}{PREFIX}/ → http://{BACKEND_HOST}:{BACKEND_PORT}/", flush=True)
    try:
        t.join()
    except KeyboardInterrupt:
        pass
    finally:
        srv.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
