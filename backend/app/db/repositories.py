"""Repositories: investigations, provider cache, audit log."""

from __future__ import annotations

import json
import time
from typing import Any, Dict, List, Optional

from ..core.logging_config import get_logger
from ..utils.formatting import utc_now_iso
from .database import get_connection, init_db

log = get_logger("db.repositories")


class InvestigationRepository:
    """Stores completed investigation payloads (full SAHYOG response JSON)."""

    def __init__(self) -> None:
        init_db()

    def save(self, response: Dict[str, Any]) -> int:
        attribution = response.get("attribution") or {}
        nearest = attribution.get("nearest_vasp") or {}
        connection = get_connection()
        try:
            cursor = connection.execute(
                """
                INSERT OR REPLACE INTO investigations (
                    case_id, wallet, chain, analysis_id, provider, data_origin,
                    nearest_vasp, attribution_score, attribution_strength,
                    risk_score, risk_level, path_distance,
                    requested_at, completed_at, duration_ms, payload_json
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    response.get("case_id"),
                    response.get("wallet"),
                    response.get("chain"),
                    response.get("analysis_id"),
                    (response.get("provider") or {}).get("name", "unknown"),
                    (response.get("provider") or {}).get("data_origin", "unknown"),
                    response.get("nearest_vasp"),
                    response.get("attribution_score"),
                    response.get("attribution_strength"),
                    response.get("risk_score"),
                    response.get("risk_level"),
                    response.get("path_distance"),
                    response.get("requested_at"),
                    response.get("completed_at"),
                    response.get("duration_ms", 0),
                    json.dumps(response),
                ),
            )
            connection.commit()
            return int(cursor.lastrowid or 0)
        finally:
            connection.close()

    def latest_for_case(self, case_id: str) -> Optional[Dict[str, Any]]:
        connection = get_connection()
        try:
            row = connection.execute(
                """
                SELECT payload_json FROM investigations
                WHERE case_id = ? ORDER BY id DESC LIMIT 1
                """,
                (case_id,),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            return None
        return json.loads(row["payload_json"])

    def history_for_case(self, case_id: str, limit: int = 20) -> List[Dict[str, Any]]:
        connection = get_connection()
        try:
            rows = connection.execute(
                """
                SELECT analysis_id, wallet, chain, nearest_vasp, attribution_score,
                       attribution_strength, risk_score, risk_level, completed_at
                FROM investigations WHERE case_id = ?
                ORDER BY id DESC LIMIT ?
                """,
                (case_id, limit),
            ).fetchall()
        finally:
            connection.close()
        return [dict(row) for row in rows]

    def latest_for_wallet(self, wallet: str) -> Optional[Dict[str, Any]]:
        connection = get_connection()
        try:
            row = connection.execute(
                """
                SELECT payload_json FROM investigations
                WHERE wallet = ? ORDER BY id DESC LIMIT 1
                """,
                (wallet.lower(),),
            ).fetchone()
        finally:
            connection.close()
        return json.loads(row["payload_json"]) if row else None

    def recent(self, limit: int = 25) -> List[Dict[str, Any]]:
        connection = get_connection()
        try:
            rows = connection.execute(
                """
                SELECT case_id, wallet, chain, nearest_vasp, attribution_score,
                       attribution_strength, risk_score, risk_level, provider,
                       data_origin, completed_at
                FROM investigations ORDER BY id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        finally:
            connection.close()
        return [dict(row) for row in rows]

    def count(self) -> int:
        connection = get_connection()
        try:
            row = connection.execute("SELECT COUNT(*) AS c FROM investigations").fetchone()
        finally:
            connection.close()
        return int(row["c"]) if row else 0


class CacheRepository:
    """SQLite-backed provider response cache (protects external API quota)."""

    def __init__(self) -> None:
        init_db()

    def get(self, key: str, ttl_seconds: int) -> Optional[Dict[str, Any]]:
        connection = get_connection()
        try:
            row = connection.execute(
                "SELECT payload, epoch FROM provider_cache WHERE cache_key = ?", (key,)
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            return None
        if ttl_seconds > 0 and (time.time() - float(row["epoch"])) > ttl_seconds:
            self.delete(key)
            return None
        try:
            return json.loads(row["payload"])
        except json.JSONDecodeError:
            self.delete(key)
            return None

    def set(self, key: str, payload: Dict[str, Any]) -> None:
        connection = get_connection()
        try:
            connection.execute(
                """
                INSERT OR REPLACE INTO provider_cache (cache_key, payload, created_at, epoch)
                VALUES (?,?,?,?)
                """,
                (key, json.dumps(payload), utc_now_iso(), time.time()),
            )
            connection.commit()
        finally:
            connection.close()

    def delete(self, key: str) -> None:
        connection = get_connection()
        try:
            connection.execute("DELETE FROM provider_cache WHERE cache_key = ?", (key,))
            connection.commit()
        finally:
            connection.close()

    def clear(self) -> int:
        connection = get_connection()
        try:
            cursor = connection.execute("DELETE FROM provider_cache")
            connection.commit()
            return cursor.rowcount or 0
        finally:
            connection.close()


class AuditRepository:
    """Minimal audit trail (timestamps + action + case reference)."""

    def __init__(self) -> None:
        init_db()

    def log(
        self,
        action: str,
        case_id: Optional[str] = None,
        wallet: Optional[str] = None,
        detail: str = "",
    ) -> None:
        connection = get_connection()
        try:
            connection.execute(
                "INSERT INTO audit_log (at, action, case_id, wallet, detail) VALUES (?,?,?,?,?)",
                (utc_now_iso(), action, case_id, (wallet or "").lower() or None, detail),
            )
            connection.commit()
        finally:
            connection.close()

    def recent(self, limit: int = 50) -> List[Dict[str, Any]]:
        connection = get_connection()
        try:
            rows = connection.execute(
                "SELECT at, action, case_id, wallet, detail FROM audit_log ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        finally:
            connection.close()
        return [dict(row) for row in rows]
