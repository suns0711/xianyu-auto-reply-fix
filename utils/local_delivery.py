"""按用户、SKU 和北京时间有效期提供固定发货内容，不消费或生成卡密。"""

from datetime import datetime
import hmac
import secrets
import time

from utils.time_utils import LOCAL_TIMEZONE


def initialize_local_delivery_schema(cursor):
    cursor.execute('''CREATE TABLE IF NOT EXISTS local_delivery_settings (
        user_id INTEGER PRIMARY KEY, api_key TEXT NOT NULL,
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )''')
    cursor.execute('''CREATE TABLE IF NOT EXISTS local_delivery_entries (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
        sku TEXT NOT NULL, content TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
        valid_from REAL, valid_until REAL,
        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        CHECK(valid_from IS NULL OR valid_until IS NULL OR valid_from < valid_until),
        FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
    )''')
    cursor.execute('''CREATE INDEX IF NOT EXISTS idx_local_delivery_user_sku
        ON local_delivery_entries(user_id, sku, enabled)''')


def parse_delivery_time(value):
    if value in (None, ''):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=LOCAL_TIMEZONE)
        return parsed.timestamp()
    except (ValueError, OverflowError, TypeError, OSError) as exc:
        raise ValueError('有效时间格式无效，请填写北京时间') from exc


class LocalDeliveryStore:
    def __init__(self, database):
        self.db = database

    def _rows(self, sql, params):
        cursor = self.db.conn.execute(sql, params)
        names = [column[0] for column in cursor.description]
        return [dict(zip(names, row)) for row in cursor.fetchall()]

    def settings(self, user_id, *, rotate=False):
        with self.db.lock, self.db.conn:
            row = self.db.conn.execute(
                'SELECT api_key FROM local_delivery_settings WHERE user_id=?', (user_id,),
            ).fetchone()
            if rotate or not row:
                key = secrets.token_urlsafe(32)
                self.db.conn.execute('''INSERT INTO local_delivery_settings(user_id, api_key)
                    VALUES (?, ?) ON CONFLICT(user_id) DO UPDATE SET api_key=excluded.api_key''',
                    (user_id, self.db._encrypt_secret(key)))
            else:
                key = self.db._decrypt_secret(row[0])
            return {
                'api_key': key,
                'endpoint_path': f'/api/local-delivery/resolve/{user_id}',
                'timezone': 'Asia/Shanghai',
            }

    def authorize(self, user_id, key):
        with self.db.lock:
            row = self.db.conn.execute(
                '''SELECT s.api_key FROM local_delivery_settings s JOIN users u ON u.id=s.user_id
                    WHERE s.user_id=? AND u.is_active=1''', (user_id,),
            ).fetchone()
            expected = self.db._decrypt_secret(row[0]) if row else ''
            return bool(expected and key and hmac.compare_digest(expected.encode(), key.encode()))

    @staticmethod
    def _serialize(row, now):
        entry = dict(row)
        entry['enabled'] = bool(entry['enabled'])
        entry['state'] = (
            'disabled' if not entry['enabled']
            else 'scheduled' if entry['valid_from'] is not None and now < entry['valid_from']
            else 'expired' if entry['valid_until'] is not None and now >= entry['valid_until']
            else 'active'
        )
        for field in ('valid_from', 'valid_until'):
            value = entry[field]
            entry[field] = (
                datetime.fromtimestamp(value, LOCAL_TIMEZONE).isoformat(timespec='seconds')
                if value is not None else None
            )
        return entry

    def entries(self, user_id):
        with self.db.lock:
            rows = self._rows('''SELECT * FROM local_delivery_entries WHERE user_id=?
                ORDER BY sku, COALESCE(valid_from, -1), id''', (user_id,))
            now = time.time()
            return [self._serialize(row, now) for row in rows]

    def save(self, user_id, payload, entry_id=None):
        sku = payload['sku'].strip()
        content = payload['content']
        if not sku or not content.strip():
            raise ValueError('SKU 和返回内容不能为空')
        start = parse_delivery_time(payload.get('valid_from'))
        end = parse_delivery_time(payload.get('valid_until'))
        if start is not None and end is not None and start >= end:
            raise ValueError('结束时间必须晚于开始时间')
        enabled = bool(payload.get('enabled', True))
        with self.db.lock, self.db.conn:
            if entry_id is not None and not self.db.conn.execute(
                'SELECT 1 FROM local_delivery_entries WHERE id=? AND user_id=?', (entry_id, user_id),
            ).fetchone():
                raise LookupError('发货数据不存在')
            if enabled:
                rows = self._rows('''SELECT id, valid_from, valid_until FROM local_delivery_entries
                    WHERE user_id=? AND sku=? AND enabled=1 AND id!=?''',
                    (user_id, sku, entry_id or -1))
                for row in rows:
                    # 半开区间 [开始, 结束)，相邻时间段可以无缝切换。
                    if ((end is None or row['valid_from'] is None or row['valid_from'] < end)
                            and (start is None or row['valid_until'] is None or start < row['valid_until'])):
                        raise ValueError('同一 SKU 的启用数据有效期不能重叠，请编辑原数据或调整时间')
            params = (sku, content, int(enabled), start, end)
            if entry_id is None:
                cursor = self.db.conn.execute('''INSERT INTO local_delivery_entries
                    (sku, content, enabled, valid_from, valid_until, user_id) VALUES (?, ?, ?, ?, ?, ?)''',
                    (*params, user_id))
                entry_id = cursor.lastrowid
            else:
                self.db.conn.execute('''UPDATE local_delivery_entries SET sku=?, content=?, enabled=?,
                    valid_from=?, valid_until=?, updated_at=CURRENT_TIMESTAMP WHERE id=? AND user_id=?''',
                    (*params, entry_id, user_id))
            row = self._rows('SELECT * FROM local_delivery_entries WHERE id=? AND user_id=?',
                             (entry_id, user_id))[0]
            return self._serialize(row, time.time())

    def delete(self, user_id, entry_id):
        with self.db.lock, self.db.conn:
            return self.db.conn.execute(
                'DELETE FROM local_delivery_entries WHERE id=? AND user_id=?', (entry_id, user_id),
            ).rowcount > 0

    def resolve(self, user_id, sku):
        now = time.time()
        with self.db.lock:
            rows = self._rows('''SELECT content FROM local_delivery_entries
                WHERE user_id=? AND sku=? AND enabled=1
                AND (valid_from IS NULL OR valid_from<=?)
                AND (valid_until IS NULL OR valid_until>?) LIMIT 2''',
                (user_id, sku.strip(), now, now))
        if not rows:
            raise LookupError('该 SKU 当前没有有效的发货数据')
        if len(rows) != 1:
            raise ValueError('该 SKU 当前有多条有效数据，请调整配置后再发货')
        return {'data': rows[0]['content']}
