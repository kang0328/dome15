#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""歌词背诵练习工具 - 本地服务器 (仅使用 Python 标准库 + SQLite)"""

import os
import json
import re
import sqlite3
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "lyrics.db")
INDEX_PATH = os.path.join(BASE_DIR, "index.html")


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    conn = get_db()
    c = conn.cursor()
    c.execute("""
        CREATE TABLE IF NOT EXISTS songs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            lyrics TEXT NOT NULL,
            practice_count INTEGER NOT NULL DEFAULT 0,
            last_accuracy REAL,
            last_practiced_at TEXT,
            created_at TEXT NOT NULL
        )
    """)
    conn.commit()
    conn.close()


MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def _send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {}

    # ---------- 静态文件 ----------
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/" or path == "/index.html":
            if os.path.exists(INDEX_PATH):
                with open(INDEX_PATH, "rb") as f:
                    data = f.read()
                self.send_response(200)
                self.send_header("Content-Type", MIME[".html"])
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            else:
                self._send_json({"error": "index.html not found"}, 404)
            return

        # API 路由
        if path == "/api/songs":
            return self._list_songs()
        if path.startswith("/api/songs/"):
            sid = path.rsplit("/", 1)[-1]
            return self._get_song(sid)
        if path.startswith("/api/practice/"):
            sid = path.rsplit("/", 1)[-1]
            return self._get_practice(sid)

        self._send_json({"error": "not found"}, 404)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        data = self._read_json()

        if path == "/api/songs":
            return self._add_song(data)
        if path.startswith("/api/submit/"):
            sid = path.rsplit("/", 1)[-1]
            return self._submit_practice(sid, data)

        self._send_json({"error": "not found"}, 404)

    def do_DELETE(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        if path.startswith("/api/songs/"):
            sid = path.rsplit("/", 1)[-1]
            return self._delete_song(sid)
        self._send_json({"error": "not found"}, 404)

    # ---------- 业务逻辑 ----------
    def _list_songs(self):
        conn = get_db()
        rows = conn.execute(
            "SELECT id, title, practice_count, last_accuracy, last_practiced_at, created_at "
            "FROM songs ORDER BY id DESC"
        ).fetchall()
        conn.close()
        songs = [dict(r) for r in rows]
        self._send_json({"songs": songs})

    def _get_song(self, sid):
        conn = get_db()
        row = conn.execute(
            "SELECT id, title, lyrics, practice_count, last_accuracy, last_practiced_at "
            "FROM songs WHERE id = ?", (sid,)
        ).fetchone()
        conn.close()
        if not row:
            return self._send_json({"error": "not found"}, 404)
        self._send_json({"song": dict(row)})

    def _add_song(self, data):
        title = (data.get("title") or "").strip()
        lyrics = (data.get("lyrics") or "").strip()
        if not title or not lyrics:
            return self._send_json({"error": "歌名和歌词不能为空"}, 400)
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        conn = get_db()
        cur = conn.execute(
            "INSERT INTO songs (title, lyrics, created_at) VALUES (?, ?, ?)",
            (title, lyrics, now),
        )
        conn.commit()
        new_id = cur.lastrowid
        row = conn.execute(
            "SELECT id, title, practice_count, last_accuracy, last_practiced_at FROM songs WHERE id = ?",
            (new_id,),
        ).fetchone()
        conn.close()
        self._send_json({"song": dict(row)})

    def _delete_song(self, sid):
        conn = get_db()
        conn.execute("DELETE FROM songs WHERE id = ?", (sid,))
        conn.commit()
        conn.close()
        self._send_json({"ok": True})

    # ---------- 练习 ----------
    @staticmethod
    def _split_lines(lyrics):
        # 按换行拆分行，保留非空行
        lines = [ln.rstrip() for ln in lyrics.splitlines()]
        lines = [ln for ln in lines if ln.strip() != ""]
        return lines

    @staticmethod
    def _normalize(text):
        # 规范化文本用于宽松比较：去除首尾空白，去除常见标点，压缩中间空白
        if not text:
            return ""
        # 去除首尾空白
        t = text.strip()
        # 去除常见中英文标点符号
        punctuation = r'[\s,.!?;:，。！？、；：""''（）()《》【】\[\]\-—_~`@#$%^&*+=\\|/<>]'
        t = re.sub(punctuation, "", t)
        return t

    @staticmethod
    def _hint_for_line(line):
        # 去除空白字符后的纯文本用于显示提示
        text = line.strip()
        if not text:
            return ("", "", "")
        # 非空白字符计数
        non_ws_chars = [c for c in text if not c.isspace()]
        total = len(non_ws_chars)
        if total == 0:
            return (text, "", "")
        # 确定要显示的前缀字符数
        if total == 1:
            show = 1
        elif total <= 4:
            show = 1
        elif total <= 8:
            show = 2
        elif total <= 15:
            show = 3
        else:
            show = max(3, min(8, total // 5))
        # 在原字符串中找到第 show 个非空白字符的位置
        count = 0
        idx = 0
        for i, ch in enumerate(text):
            if not ch.isspace():
                count += 1
                if count == show:
                    idx = i + 1
                    break
        prefix = text[:idx]
        hidden = text[idx:]
        return (prefix, hidden, text)

    def _get_practice(self, sid):
        conn = get_db()
        row = conn.execute(
            "SELECT id, title, lyrics FROM songs WHERE id = ?", (sid,)
        ).fetchone()
        conn.close()
        if not row:
            return self._send_json({"error": "not found"}, 404)
        lines = self._split_lines(row["lyrics"])
        prompts = []
        for i, line in enumerate(lines):
            prefix, hidden, full = self._hint_for_line(line)
            prompts.append({
                "index": i,
                "prefix": prefix,
                "hidden_length": len(hidden),
            })
        self._send_json({
            "id": row["id"],
            "title": row["title"],
            "prompts": prompts,
        })

    def _submit_practice(self, sid, data):
        answers = data.get("answers") or {}  # { "0": "...", "1": "..." }
        conn = get_db()
        row = conn.execute(
            "SELECT id, lyrics FROM songs WHERE id = ?", (sid,)
        ).fetchone()
        if not row:
            conn.close()
            return self._send_json({"error": "not found"}, 404)
        lines = self._split_lines(row["lyrics"])
        total = len(lines)
        correct = 0
        details = []
        for i, line in enumerate(lines):
            prefix, hidden, full = self._hint_for_line(line)
            user_ans = str(answers.get(str(i), "")).strip()
            # 宽松比较：规范化后对比（忽略首尾空白、标点、中间空白）
            ok = self._normalize(user_ans) == self._normalize(full)
            if ok:
                correct += 1
            details.append({
                "index": i,
                "prefix": prefix,
                "expected": full,
                "answer": user_ans,
                "correct": ok,
            })
        accuracy = (correct / total) if total else 0.0
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        conn.execute(
            "UPDATE songs SET practice_count = practice_count + 1, "
            "last_accuracy = ?, last_practiced_at = ? WHERE id = ?",
            (accuracy, now, sid),
        )
        conn.commit()
        conn.close()
        self._send_json({
            "correct": correct,
            "total": total,
            "accuracy": accuracy,
            "details": details,
        })


def main():
    init_db()
    host = "127.0.0.1"
    port = 8080
    print(f"歌词背诵工具已启动: http://{host}:{port}/")
    print("按 Ctrl+C 停止服务器")
    server = ThreadingHTTPServer((host, port), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
        server.server_close()


if __name__ == "__main__":
    main()
