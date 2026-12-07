import unittest
from unittest import mock

from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient

from api_local_delivery import create_local_delivery_router
from support import IsolatedDatabaseMixin
from utils.local_delivery import LocalDeliveryStore, parse_delivery_time


class LocalDeliveryTests(IsolatedDatabaseMixin, unittest.TestCase):
    def setUp(self):
        with self.db.conn:
            self.db.conn.execute('DELETE FROM local_delivery_entries')
            self.db.conn.execute('DELETE FROM local_delivery_settings')
            self.db.conn.execute("""INSERT OR IGNORE INTO users(id, username, email, password_hash)
                VALUES (2, 'delivery-test-user', 'delivery-test@example.invalid', 'synthetic-hash')""")
        self.store = LocalDeliveryStore(self.db)

        def user(test_user: str = Header(default=None, alias='X-Test-User')):
            if test_user not in ('1', '2'):
                raise HTTPException(401, '请登录')
            return {'user_id': int(test_user)}

        app = FastAPI()
        app.include_router(create_local_delivery_router(self.db, user))
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.headers = {'X-Test-User': '1'}

    def create(self, sku='monthly', content='code', **extra):
        return self.store.save(1, {'sku': sku, 'content': content, **extra})

    def test_get_post_return_text_and_require_owner_key(self):
        self.create(content='授权码\n使用方法')
        key = self.store.settings(1)['api_key']
        headers = {'X-Delivery-Key': key}
        for response in (
            self.client.get('/api/local-delivery/resolve/1?sku=monthly', headers=headers),
            self.client.post('/api/local-delivery/resolve/1', headers=headers, json={'sku': 'monthly'}),
        ):
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {'data': '授权码\n使用方法'})
            self.assertEqual(response.headers['cache-control'], 'no-store')
        self.assertEqual(self.client.get('/api/local-delivery/resolve/1?sku=monthly').status_code, 401)
        self.store.settings(2)
        self.assertEqual(self.client.get(
            '/api/local-delivery/resolve/2?sku=monthly', headers=headers,
        ).status_code, 401)
        self.assertEqual(self.client.get(
            '/api/local-delivery/entries', headers=headers,
        ).status_code, 401)

    def test_management_and_preview_are_user_scoped(self):
        entry = self.create()
        self.store.save(2, {'sku': 'monthly', 'content': 'other-user-code'})
        other = {'X-Test-User': '2'}
        listed = self.client.get('/api/local-delivery/entries', headers=other).json()
        self.assertEqual([row['content'] for row in listed['entries']], ['other-user-code'])
        self.assertEqual(self.client.get(
            '/api/local-delivery/preview?sku=monthly', headers=other,
        ).json(), {'data': 'other-user-code'})
        self.assertEqual(self.client.put(
            f"/api/local-delivery/entries/{entry['id']}", headers=other,
            json={'sku': 'monthly', 'content': 'overwrite'},
        ).status_code, 404)
        self.assertEqual(self.client.delete(
            f"/api/local-delivery/entries/{entry['id']}", headers=other,
        ).status_code, 404)
        self.assertEqual(self.store.resolve(1, 'monthly'), {'data': 'code'})
        self.assertEqual(self.client.get('/api/local-delivery/settings').status_code, 401)

    def test_schedule_boundaries_use_server_time_and_beijing_timezone(self):
        self.assertEqual(parse_delivery_time('1970-01-01T08:00:00'), 0)
        self.assertEqual(parse_delivery_time('1970-01-01T00:00:00Z'), 0)
        self.create(content='old', valid_until='2030-01-01T08:00:00')
        self.create(content='new', valid_from='2030-01-01T08:00:00')
        boundary = parse_delivery_time('2030-01-01T08:00:00')
        with mock.patch('utils.local_delivery.time.time', return_value=boundary - 1):
            self.assertEqual(self.store.resolve(1, 'monthly'), {'data': 'old'})
        with mock.patch('utils.local_delivery.time.time', return_value=boundary):
            self.assertEqual(self.store.resolve(1, 'monthly'), {'data': 'new'})
            key = self.store.settings(1)['api_key']
            response = self.client.post('/api/local-delivery/resolve/1',
                headers={'X-Delivery-Key': key}, json={'sku': 'monthly', 'timestamp': '0'})
            self.assertEqual(response.json(), {'data': 'new'})

    def test_overlap_and_invalid_input_are_rejected_but_other_skus_allowed(self):
        self.create()
        for data in (
            {'sku': 'monthly', 'content': 'overlap'},
            {'sku': '   ', 'content': 'code'},
            {'sku': 'yearly', 'content': '   '},
            {'sku': 'yearly', 'content': 'code', 'valid_from': 'bad-time'},
            {'sku': 'yearly', 'content': 'code', 'valid_from': '2030-01-02', 'valid_until': '2030-01-01'},
        ):
            response = self.client.post('/api/local-delivery/entries', headers=self.headers, json=data)
            self.assertEqual(response.status_code, 400, data)
        response = self.client.post('/api/local-delivery/entries', headers=self.headers,
            json={'sku': 'yearly', 'content': 'year-code'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.store.resolve(1, 'yearly'), {'data': 'year-code'})
        self.assertEqual(self.client.post('/api/local-delivery/entries', headers=self.headers,
            json={'sku': 'long', 'content': 'x' * 10001}).status_code, 422)

    def test_disabled_expired_future_and_unknown_do_not_fallback(self):
        for sku, extra in (
            ('disabled', {'enabled': False}),
            ('future', {'valid_from': '2099-01-01T00:00:00Z'}),
            ('expired', {'valid_until': '2000-01-01T00:00:00Z'}),
        ):
            self.create(sku=sku, **extra)
        key = self.store.settings(1)['api_key']
        for sku in ('disabled', 'future', 'expired', 'unknown'):
            response = self.client.get(f'/api/local-delivery/resolve/1?sku={sku}',
                headers={'X-Delivery-Key': key})
            self.assertEqual(response.status_code, 404, sku)
            self.assertNotIn('data', response.json())

    def test_edit_enable_delete_and_conflicting_stored_records(self):
        active = self.create()
        inactive = self.create(content='inactive', enabled=False)
        self.assertEqual(self.client.put(f"/api/local-delivery/entries/{inactive['id']}",
            headers=self.headers, json={'sku': 'monthly', 'content': 'inactive', 'enabled': True}).status_code, 400)
        self.store.save(1, {'sku': 'monthly', 'content': 'changed'}, active['id'])
        self.assertEqual(self.store.resolve(1, 'monthly'), {'data': 'changed'})
        with self.db.conn:
            # 模拟导入或外部修改造成的歧义：读取必须阻断，不能任意挑选一条。
            self.db.conn.execute('UPDATE local_delivery_entries SET enabled=1 WHERE id=?', (inactive['id'],))
        with self.assertRaises(ValueError):
            self.store.resolve(1, 'monthly')
        self.assertTrue(self.store.delete(1, inactive['id']))
        self.assertTrue(self.store.delete(1, active['id']))
        self.assertFalse(self.store.delete(1, active['id']))
        with self.assertRaises(LookupError):
            self.store.resolve(1, 'monthly')

    def test_key_rotation_encryption_and_restart_preserve_data(self):
        self.create()
        original_key = self.store.settings(1)['api_key']
        encrypted = self.db.conn.execute('SELECT api_key FROM local_delivery_settings WHERE user_id=1').fetchone()[0]
        self.assertNotEqual(original_key, encrypted)
        self.assertTrue(encrypted.startswith('enc$'))
        reopened = self.database_type(self.db.db_path)
        try:
            store = LocalDeliveryStore(reopened)
            self.assertEqual(store.resolve(1, 'monthly'), {'data': 'code'})
            self.assertEqual(store.settings(1)['api_key'], original_key)
        finally:
            reopened.close()
        response = self.client.post('/api/local-delivery/settings/rotate-key', headers=self.headers)
        new_key = response.json()['api_key']
        self.assertNotEqual(new_key, original_key)
        self.assertFalse(self.store.authorize(1, original_key))
        self.assertTrue(self.store.authorize(1, new_key))

    def test_removed_or_disabled_user_cannot_use_delivery_key(self):
        key = self.store.settings(2)['api_key']
        with self.db.conn:
            self.db.conn.execute('UPDATE users SET is_active=0 WHERE id=2')
        self.assertFalse(self.store.authorize(2, key))
        with self.db.conn:
            self.db.conn.execute('DELETE FROM users WHERE id=2')
        self.assertFalse(self.store.authorize(2, key))


if __name__ == '__main__':
    unittest.main()
