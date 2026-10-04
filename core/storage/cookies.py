# -*- coding: utf-8 -*-
"""cookie 读写与解析 mixin。"""

from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List

from .constants import LOGIN_COOKIE_NAMES, _now, _to_int


class CookiesMixin:
    """ConfigDB 的登录态判定与 cookie 存取能力。"""

    def has_login(self) -> bool:
        """库里有没有能证明「已登录」的凭据。

        不能直接拿 cookie 条数当登录态：抖音在匿名状态下也会发一堆
        （ttwid / odin_tt / __ac_nonce…），几十条里可能一条登录凭据都没有。
        反过来，只要出现下面这几个名字里的任意一个，就说明扫码/登录流程
        真的走完了。界面与内核的「是否已登录」统一以这里为准。
        """
        marks = ",".join("?" for _ in LOGIN_COOKIE_NAMES)
        row = self.conn.execute(
            f"SELECT COUNT(*) FROM cookies WHERE name IN ({marks}) "
            "AND TRIM(COALESCE(value, '')) <> ''",
            tuple(LOGIN_COOKIE_NAMES),
        ).fetchone()
        return bool(row and row[0])

    def get_cookies(self) -> List[Dict[str, Any]]:
        """以 Playwright 需要的结构返回 cookie 列表。"""
        rows = self.conn.execute(
            "SELECT name, value, domain, path, expires, http_only, secure, same_site "
            "FROM cookies ORDER BY id"
        ).fetchall()
        result = []
        for r in rows:
            item = {
                "name": r["name"],
                "value": r["value"],
                "domain": r["domain"] or ".douyin.com",
                "path": r["path"] or "/",
            }
            if r["expires"] is not None:
                item["expires"] = r["expires"]
            item["httpOnly"] = bool(r["http_only"])
            item["secure"] = bool(r["secure"])
            if r["same_site"]:
                item["sameSite"] = r["same_site"]
            result.append(item)
        return result

    def get_cookies_json(self) -> str:
        """供 ini.header['cookie'] 使用，保持 InitBrowser 的 json.loads 行为不变。"""
        return json.dumps(self.get_cookies(), ensure_ascii=False)

    def get_cookie_header(self) -> str:
        """供 requests 使用的 name=value; 形式。"""
        return "".join(f"{c['name']}={c['value']};" for c in self.get_cookies())

    def save_cookies(self, cookies: Iterable[Dict[str, Any]]) -> int:
        """全量替换 cookie 表，返回写入条数。"""
        rows = []
        for c in cookies:
            if not c.get("name"):
                continue
            # Playwright 用 expires，Selenium 导出的旧数据用 expiry
            expires = c.get("expires")
            if expires is None:
                expires = c.get("expiry")
            try:
                expires = float(expires) if expires is not None else None
            except (TypeError, ValueError):
                expires = None
            rows.append(
                (
                    c["name"],
                    c.get("value", ""),
                    c.get("domain"),
                    c.get("path") or "/",
                    expires,
                    _to_int(c.get("httpOnly", c.get("http_only", 0))),
                    _to_int(c.get("secure", 0)),
                    c.get("sameSite") or c.get("same_site"),
                    _now(),
                )
            )
        with self.tx() as conn:
            conn.execute("DELETE FROM cookies")
            conn.executemany(
                "INSERT INTO cookies (name, value, domain, path, expires, http_only, "
                "secure, same_site, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
        return len(rows)

    def clear_cookies(self) -> None:
        with self.tx() as conn:
            conn.execute("DELETE FROM cookies")

    def cookie_count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM cookies").fetchone()[0]

    @staticmethod
    def parse_cookie_text(raw: str) -> List[Dict[str, Any]]:
        """容错解析：既接受 Playwright 的 JSON 列表，也接受 name=value; 字符串。"""
        if not raw:
            return []
        raw = raw.strip()
        if raw.startswith("["):
            try:
                data = json.loads(raw)
                return [c for c in data if isinstance(c, dict) and c.get("name")]
            except json.JSONDecodeError:
                return []
        cookies = []
        for part in raw.split(";"):
            if "=" not in part:
                continue
            name, _, value = part.partition("=")
            cookies.append(
                {
                    "name": name.strip(),
                    "value": value.strip(),
                    "domain": ".douyin.com",
                    "path": "/",
                }
            )
        return cookies
