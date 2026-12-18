# -*- coding: utf-8 -*-
"""命名规则与下载设置 mixin。"""

from __future__ import annotations

from typing import Any, Dict, Tuple

from .constants import (
    DEFAULT_DOWNLOAD_SETTINGS,
    DEFAULT_NAME_RULE,
    SETTING_SPECS,
    _check_name_rule,
    _now,
    _normalize_name_rule,
    _RANGE_FIELDS,
    _to_int,
    setting_error,
)


class SettingsMixin:
    """ConfigDB 的命名规则与下载设置读写能力。"""

    def get_name_rule(self) -> Dict[str, Any]:
        row = self.conn.execute("SELECT * FROM name_rule WHERE id = 1").fetchone()
        if not row:
            return dict(DEFAULT_NAME_RULE)
        # 逐键取值而不是 dict(row)：老库补列之前缺的键要退回默认值，
        # 否则 UI 上会显示 None 模板。
        keys = set(row.keys())
        return {
            k: (row[k] if k in keys and row[k] is not None else DEFAULT_NAME_RULE[k])
            for k in DEFAULT_NAME_RULE
        }

    @staticmethod
    def check_name_rule(key: str, value: Any) -> Tuple[str | None, str]:
        """校验单条命名规则，返回 (错误, 警告)。UI 可在写入前先跑一遍。"""
        return _check_name_rule(key, value)

    def save_name_rule(self, **kwargs) -> Dict[str, Any]:
        """写入命名规则，返回实际写入的 {键: 值}。

        模板会先校验，非法值直接抛 ValueError（总比落库后下载出一堆乱名字强）。
        未知键静默忽略，保持与调用方的宽松约定。
        """
        fields: Dict[str, Any] = {}
        for key, value in kwargs.items():
            if key not in DEFAULT_NAME_RULE:
                continue
            clean, error = _normalize_name_rule(key, value)
            if error:
                raise ValueError(error)
            fields[key] = clean
        if not fields:
            return {}
        fields["updated_at"] = _now()
        assignments = ", ".join(f"{k} = :{k}" for k in fields)
        with self.tx() as conn:
            conn.execute(f"UPDATE name_rule SET {assignments} WHERE id = 1", fields)
        return {k: v for k, v in fields.items() if k != "updated_at"}

    def get_download_settings(self) -> Dict[str, Any]:
        row = self.conn.execute("SELECT * FROM download_settings WHERE id = 1").fetchone()
        if not row:
            return dict(DEFAULT_DOWNLOAD_SETTINGS)
        keys = set(row.keys())
        return {
            k: (row[k] if k in keys else DEFAULT_DOWNLOAD_SETTINGS[k]) for k in SETTING_SPECS
        }

    def get_setting(self, key: str, default: Any = None) -> Any:
        if key not in SETTING_SPECS:
            raise KeyError(f"未知设置项：{key}")
        row = self.conn.execute(
            f"SELECT {key} FROM download_settings WHERE id = 1"
        ).fetchone()
        if row is None or row[0] is None:
            return DEFAULT_DOWNLOAD_SETTINGS[key] if default is None else default
        return row[0]

    def set_setting(self, key: str, value: Any) -> Any:
        """单条设置写入，返回落库后的值（已按类型与范围校验）。"""
        return self.save_download_settings(**{key: value}).get(key)

    def save_download_settings(self, **kwargs) -> Dict[str, Any]:
        """批量写入设置。返回实际写入的 {键: 值}，便于调用方回显。

        校验在这里统一做：API、CLI、tools 只要落库就必经 setting_error，
        不允许某个入口绕过 save_dir/log_dir/日志级别等约束。
        """
        fields: Dict[str, Any] = {}
        for key, value in kwargs.items():
            if key not in SETTING_SPECS:
                continue
            error = setting_error(key, value)
            if error:
                raise ValueError(error)
            typ = SETTING_SPECS[key][0]
            if typ == "TEXT":
                text = str(value if value is not None else "").strip()
                fields[key] = text.upper() if key == "log_level" else text
            else:
                fields[key] = self._clamp_int(key, value)
        if not fields:
            return {}
        fields["updated_at"] = _now()
        assignments = ", ".join(f"{k} = :{k}" for k in fields)
        with self.tx() as conn:
            conn.execute(f"UPDATE download_settings SET {assignments} WHERE id = 1", fields)
        fields.pop("updated_at", None)
        return fields

    @staticmethod
    def _clamp_int(key: str, value: Any) -> int:
        """转成 int 并限制在 SETTING_SPECS 声明的范围内。"""
        num = _to_int(value, DEFAULT_DOWNLOAD_SETTINGS.get(key, 0))
        low, high = _RANGE_FIELDS.get(key, (None, None))
        if low is not None:
            num = max(low, num)
        if high is not None:
            num = min(high, num)
        return num
