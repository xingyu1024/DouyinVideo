# -*- coding: utf-8 -*-
"""cookie 读写与解析 mixin。"""

from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List
from urllib.parse import urlparse

from .constants import LOGIN_COOKIE_NAMES, _now, _to_int
from .secrets import protect_secret, unprotect_secret

_ALLOWED_COOKIE_DOMAINS = ("douyin.com", "iesdouyin.com")


def _host_matches(host: str, domain: str) -> bool:
    host = (host or "").lower().rstrip(".")
    domain = (domain or "").lower().strip().rstrip(".").lstrip(".")
    return bool(host and domain) and (host == domain or host.endswith("." + domain))


def _is_allowed_cookie_domain(domain: str) -> bool:
    host = (domain or "").lower().strip().rstrip(".").lstrip(".")
    return any(host == d or host.endswith("." + d) for d in _ALLOWED_COOKIE_DOMAINS)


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
                "value": unprotect_secret(r["value"]),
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

    def get_cookies_for_shell(self) -> List[Dict[str, Any]]:
        """导出给外壳注入的最小 cookie 集合：只保留抖音域与必要字段。"""
        result = []
        for item in self.get_cookies():
            if not _is_allowed_cookie_domain(item.get("domain", "")):
                continue
            result.append({
                "name": item["name"],
                "value": item["value"],
                "domain": item["domain"],
                "path": item["path"],
                "httpOnly": bool(item.get("httpOnly")),
                "secure": bool(item.get("secure")),
                **({"expires": item["expires"]} if "expires" in item else {}),
                **({"sameSite": item["sameSite"]} if item.get("sameSite") else {}),
            })
        return result

    def get_cookie_header(self, url: str = "") -> str:
        """按目标 URL host 选择 cookie，拼成 requests 使用的 name=value; 形式。"""
        target = url or "https://www.douyin.com/"
        try:
            host = (urlparse(target).hostname or "").lower().rstrip(".")
        except ValueError:
            return ""
        if not host:
            return ""
        parts = [
            f"{c['name']}={c['value']};"
            for c in self.get_cookies()
            if _host_matches(host, c.get("domain", ""))
        ]
        return "".join(parts)

    def save_cookies(self, cookies: Iterable[Dict[str, Any]]) -> int:
        """全量替换 cookie 表，返回写入条数；按 (name,domain,path) 去重保留最后值。"""
        deduped: Dict[tuple, tuple] = {}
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
            name = str(c["name"])
            domain = c.get("domain")
            path = c.get("path") or "/"
            key = (name, str(domain or "").lower(), str(path))
            deduped[key] = (
                name,
                protect_secret(str(c.get("value", ""))),
                domain,
                path,
                expires,
                _to_int(c.get("httpOnly", c.get("http_only", 0))),
                _to_int(c.get("secure", 0)),
                c.get("sameSite") or c.get("same_site"),
                _now(),
            )
        rows = list(deduped.values())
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
