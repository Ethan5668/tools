# -*- coding: utf-8 -*-
"""学习日历本地服务：只在本机 127.0.0.1 上跑，数据保存在 data.csv。"""
import csv
import json
import os
import socket
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data.csv")
HEADER = ["日期", "内容", "时段", "时长", "月份"]
PORT = 8765


def read_rows():
    rows = []
    if os.path.exists(DATA):
        with open(DATA, "r", encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                rows.append(r)
    return rows


def calc(rows):
    """补算时长和月份；返回带 index 的记录。"""
    out = []
    for i, r in enumerate(rows):
        date = (r.get("日期") or "").strip()
        content = (r.get("内容") or "").strip()
        span = (r.get("时段") or "").strip()
        dur = ""
        if "-" in span:
            try:
                a, b = span.split("-", 1)[0], span.split("-", 1)[1]
                def m(t):
                    h, mi = t.strip().split(":")
                    return int(h) * 60 + int(mi)
                d = m(b) - m(a)
                if d < 0:
                    d += 24 * 60
                dur = f"{d / 60:.1f}"
            except Exception:
                dur = ""
        month = date[:7] if date else ""
        out.append({"id": i, "date": date, "content": content,
                    "span": span, "dur": dur, "month": month})
    return out


def write_rows(rows):
    tmp = DATA + ".tmp"
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=HEADER)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in HEADER})
    os.replace(tmp, DATA)


def sort_key(r):
    return ((r.get("日期") or ""), (r.get("时段") or ""))


def normalize_date(s):
    s = (s or "").strip()
    parts = s.split("-")
    if len(parts) == 3:
        return f"{int(parts[0]):04d}-{int(parts[1]):02d}-{int(parts[2]):02d}"
    return s


def make_span(start, end):
    s = (start or "").strip()
    e = (end or "").strip()

    def hm(x):
        if not x:
            return ""
        h, mi = x.split(":")
        return f"{int(h)}:{int(mi):02d}"

    s, e = hm(s), hm(e)
    if s and e:
        return f"{s}-{e}"
    return s


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/api/records":
            return self._send(200, calc(read_rows()))
        if path in ("/", "/index.html"):
            return self._file("index.html", "text/html; charset=utf-8")
        if path.startswith("/lib/"):
            name = os.path.basename(path)
            return self._file(os.path.join("lib", name), "application/javascript; charset=utf-8")
        return self._send(404, {"error": "not found"})

    def _file(self, rel, ctype):
        p = os.path.join(BASE, rel)
        if not os.path.exists(p):
            return self._send(404, {"error": "not found"})
        with open(p, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        path = self.path.split("?")[0]
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8")) if n else {}
        except Exception:
            return self._send(400, {"error": "bad json"})
        rows = read_rows()
        if path == "/api/records":
            date = normalize_date(body.get("date"))
            content = (body.get("content") or "").strip()
            if not date or not content:
                return self._send(400, {"error": "日期和内容必填"})
            span = make_span(body.get("start"), body.get("end"))
            rows.append({"日期": date, "内容": content, "时段": span})
            rows.sort(key=sort_key)
            write_rows(rows)
            return self._send(200, calc(read_rows()))
        if path == "/api/delete":
            try:
                i = int(body.get("id"))
                rows.pop(i)
            except Exception:
                return self._send(400, {"error": "bad id"})
            write_rows(rows)
            return self._send(200, calc(read_rows()))
        if path == "/api/update":
            try:
                i = int(body.get("id"))
                r = rows[i]
            except Exception:
                return self._send(400, {"error": "bad id"})
            if body.get("date"):
                r["日期"] = normalize_date(body["date"])
            if body.get("content"):
                r["内容"] = body["content"].strip()
            if "start" in body or "end" in body:
                old = (r.get("时段") or "").split("-")
                old_s = old[0] if old else ""
                old_e = old[1] if len(old) > 1 else ""
                s = body["start"] if "start" in body else old_s
                e = body["end"] if "end" in body else old_e
                r["时段"] = make_span(s, e)
            rows.sort(key=sort_key)
            write_rows(rows)
            return self._send(200, calc(read_rows()))
        return self._send(404, {"error": "not found"})


def pick_port():
    for p in range(PORT, PORT + 20):
        s = socket.socket()
        try:
            s.bind(("127.0.0.1", p))
            s.close()
            return p
        except OSError:
            continue
    return 0


def main():
    port = pick_port()
    if not port:
        print("没有可用端口")
        return
    url = f"http://127.0.0.1:{port}/"
    print(f"学习日历：{url}")
    print("关闭这个窗口即退出。")
    if not os.environ.get("NO_BROWSER"):
        try:
            webbrowser.open(url)
        except Exception:
            pass
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
