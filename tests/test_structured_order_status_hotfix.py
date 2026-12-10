"""Dependency-free regression tests against the actual parser methods."""
import ast
import asyncio
import copy
from pathlib import Path
import re
from types import SimpleNamespace
from typing import Any, Dict, Optional
import unittest
from unittest import mock

source = Path(__file__).parents[1] / 'utils' / 'order_detail_fetcher.py'
tree = ast.parse(source.read_text(encoding='utf-8'))
cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'OrderDetailFetcher')
names = {'_extract_order_status_from_response', '_extract_status_from_text',
         '_extract_status_matches_from_text', '_get_status_priority', '_reset_amount_capture',
         '_get_order_status', '_wait_for_response_capture_tasks'}
cls.body = [n for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names]
namespace = {'re': re, 'Dict': Dict, 'asyncio': asyncio,
             'logger': SimpleNamespace(info=lambda *a: None, warning=lambda *a: None, error=lambda *a: None)}
exec(compile(ast.fix_missing_locations(ast.Module(body=[cls], type_ignores=[])), str(source), 'exec'), namespace)
Parser = namespace['OrderDetailFetcher']

def load_methods(filename, class_name, names):
    path = Path(__file__).parents[1] / filename
    module = ast.parse(path.read_text(encoding='utf-8'))
    target = next(n for n in module.body if isinstance(n, ast.ClassDef) and n.name == class_name)
    target.body = [n for n in target.body if isinstance(n, ast.FunctionDef) and n.name in names]
    scope = {
        'Dict': Dict, 'Any': Any, 'Optional': Optional,
        'db_manager': SimpleNamespace(_normalize_order_status=lambda s: str(s or '').strip().lower()),
        'logger': SimpleNamespace(info=lambda *a: None, warning=lambda *a: None, error=lambda *a: None),
    }
    exec(compile(ast.fix_missing_locations(ast.Module(body=[target], type_ignores=[])), str(path), 'exec'), scope)
    return scope[class_name]


Live = load_methods('XianyuAutoAsync.py', 'XianyuLive', {
    '_should_accept_order_detail_status_correction', '_should_force_refresh_after_status_signal',
    '_classify_message_route', '_load_json_dict', '_extract_message_card_payload',
    '_extract_message_button_text', '_extract_message_card_title',
})
Handler = load_methods('order_status_handler.py', 'OrderStatusHandler', {
    'handle_system_message', 'handle_red_reminder_message', '_should_bind_pending_terminal_message',
    '_match_system_status_from_text',
})


class StructuredOrderStatusTests(unittest.TestCase):
    def setUp(self):
        self.parser = Parser()
        self.payload = {'api': 'mtop.idle.web.trade.order.detail', 'ret': ['SUCCESS::调用成功'],
                        'data': {'orderId': '123', 'components': [
                            {'render': 'orderStatusVO', 'data': {
                                'orderStatusInfo': {'title': '买家已付款，请尽快发货'},
                                'orderStatusNodeList': [{'title': '待收货'}, {'title': '交易成功'}]}}]}}

    def parse(self):
        return self.parser._extract_order_status_from_response(self.payload, '123')

    def test_paid_order_ignores_future_timeline(self):
        self.assertEqual(self.parse(), 'pending_ship')

    def test_wrong_order_rejected(self):
        self.payload['data']['orderId'] = '456'
        self.assertEqual(self.parse(), 'unknown')

    def test_failed_response_rejected(self):
        self.payload['ret'] = ['FAIL_SYS_SESSION_EXPIRED']
        self.assertEqual(self.parse(), 'unknown')

    def test_unpaid_shipped_refund_cancelled(self):
        for title, status in [('等待买家付款', 'pending_payment'), ('等待买家收货', 'shipped'),
                              ('交易成功', 'completed'), ('退款中', 'refunding'), ('交易关闭', 'cancelled')]:
            with self.subTest(title=title):
                self.payload['data']['components'][0]['data']['orderStatusInfo']['title'] = title
                self.assertEqual(self.parse(), status)

    def test_waiting_for_confirmation_is_shipped(self):
        for title in ('已发货，待买家确认收货', '已发货，等待买家确认收货', '买家已确认收货'):
            with self.subTest(title=title):
                self.payload['data']['components'][0]['data']['orderStatusInfo']['title'] = title
                self.assertEqual(self.parse(), 'completed' if title == '买家已确认收货' else 'shipped')

    def test_conflicting_components_rejected(self):
        other = copy.deepcopy(self.payload['data']['components'][0])
        other['data']['orderStatusInfo']['title'] = '交易关闭'
        self.payload['data']['components'].append(other)
        self.assertEqual(self.parse(), 'unknown')

    def test_missing_and_malformed_rejected(self):
        for value in (None, [], {}, {'data': {}}, {'api': 'other'}):
            self.assertEqual(self.parser._extract_order_status_from_response(value, '123'), 'unknown')

    def test_numeric_status_alone_not_trusted(self):
        self.payload['data']['components'] = []
        self.payload['data']['status'] = '2'
        self.assertEqual(self.parse(), 'unknown')

    def test_reset_prevents_cross_order_reuse(self):
        self.parser._captured_order_status = 'pending_ship'
        self.parser._reset_amount_capture('456')
        self.assertEqual(self.parser._captured_order_status, 'unknown')

    def test_interface_status_used_without_dom(self):
        self.parser._reset_amount_capture('123')
        self.parser._captured_order_status = self.parse()
        self.assertEqual(asyncio.run(self.parser._get_order_status()), 'pending_ship')
        self.assertEqual(self.parser._last_order_status_source, 'structured_response')


class OrderStatusCorrectionTests(unittest.TestCase):
    def setUp(self):
        self.live = Live()
        self.live.cookie_id = 'test'
        self.live._has_delivery_progress_evidence = mock.Mock(return_value=False)
        self.live._get_order_status_priority = lambda s: {'shipped': 40, 'completed': 50, 'cancelled': 70}.get(s, 0)

    def test_closed_requires_fresh_order_matched_interface(self):
        for status in ('pending_ship', 'shipped', 'completed'):
            for source in ('structured_response', 'selector', 'button', 'body', 'cache', 'unknown'):
                for refresh in (True, False):
                    with self.subTest(status=status, source=source, refresh=refresh):
                        self.assertEqual(
                            self.live._should_accept_order_detail_status_correction(
                                'cancelled', status, source, force_refresh=refresh),
                            refresh and source == 'structured_response',
                        )
        for status in ('unknown', 'processing', 'pending_payment', 'refunding', 'cancelled'):
            self.assertFalse(self.live._should_accept_order_detail_status_correction(
                'cancelled', status, 'structured_response', force_refresh=True))

    def test_existing_shipped_correction_keeps_delivery_guard(self):
        self.assertTrue(self.live._should_accept_order_detail_status_correction(
            'shipped', 'pending_ship', 'selector', force_refresh=True))
        self.live._has_delivery_progress_evidence.return_value = True
        self.assertFalse(self.live._should_accept_order_detail_status_correction(
            'shipped', 'pending_ship', 'selector', force_refresh=True))

    def test_shipped_completed_signals_refresh_closed_order(self):
        for signal in ('shipped', 'completed'):
            self.assertTrue(self.live._should_force_refresh_after_status_signal(signal, 'cancelled'))
        self.assertTrue(self.live._should_force_refresh_after_status_signal('shipped', 'completed'))
        self.assertFalse(self.live._should_force_refresh_after_status_signal('unknown', 'cancelled'))

    def test_completed_to_shipped_requires_fresh_interface(self):
        for source in ('structured_response', 'selector', 'body', 'button', 'cache', 'unknown'):
            for refresh in (True, False):
                self.assertEqual(self.live._should_accept_order_detail_status_correction(
                    'completed', 'shipped', source, force_refresh=refresh),
                    refresh and source == 'structured_response')
        for incoming in ('pending_ship', 'pending_payment', 'unknown'):
            self.assertFalse(self.live._should_accept_order_detail_status_correction(
                'completed', incoming, 'structured_response', force_refresh=True))

    def test_waiting_system_messages_are_shipped(self):
        handler = Handler()
        for text in ('已发货，待买家确认收货', '[你已发货，请等待买家确认收货]', '已发货，等待买家确认收货'):
            self.assertEqual(handler._match_system_status_from_text(text), 'shipped')
        for text in ('[买家确认收货，交易成功]', '买家已确认收货'):
            self.assertEqual(handler._match_system_status_from_text(text), 'completed')

    def test_waiting_message_routes_to_shipped_signal(self):
        self.live._load_json_dict = lambda value: {}
        for text, status in (
            ('已发货，待买家确认收货', 'shipped'),
            ('[你已发货，请等待买家确认收货]', 'shipped'),
            ('[买家确认收货，交易成功]', 'completed'),
        ):
            result = self.live._classify_message_route(
                message={}, message_1={'7': 1}, message_10={}, send_message=text)
            self.assertEqual(result['order_status_signal'], status)
            self.assertFalse(result['allow_auto_reply'])


class AnonymousClosureTests(unittest.TestCase):
    def setUp(self):
        self.handler = Handler()
        self.handler.config = {'use_pending_queue': True}
        self.handler.extract_order_id = lambda message: message.get('orderId')
        self.handler.update_order_status = mock.Mock(return_value=True)
        self.handler._normalize_pending_match_context = mock.Mock(side_effect=AssertionError('must not queue closure'))
        self.handler._resolve_system_message_status = lambda *args: (
            'cancelled', {'is_system_message': True}, [])

    def test_anonymous_system_closure_never_updates_or_queues(self):
        self.assertFalse(self.handler.handle_system_message(
            {'sid': 'same-buyer'}, '交易关闭', 'test', 'now'))
        self.handler.update_order_status.assert_not_called()
        self.handler._normalize_pending_match_context.assert_not_called()

    def test_anonymous_red_closure_never_updates_or_queues(self):
        self.assertFalse(self.handler.handle_red_reminder_message(
            {'sid': 'same-buyer'}, '交易关闭', 'buyer', 'test', 'now'))
        self.handler.update_order_status.assert_not_called()

    def test_exact_order_red_closure_still_updates(self):
        self.assertTrue(self.handler.handle_red_reminder_message(
            {'orderId': '123'}, '交易关闭', 'buyer', 'test', 'now'))
        self.assertEqual(self.handler.update_order_status.call_args.kwargs['order_id'], '123')
        self.assertEqual(self.handler.update_order_status.call_args.kwargs['new_status'], 'cancelled')

    def test_old_pending_closure_cannot_bind_new_order(self):
        for original in ({}, {'orderId': 'old'}):
            self.assertFalse(self.handler._should_bind_pending_terminal_message(
                {'new_status': 'cancelled', 'message': original}, {'orderId': 'new'}))


if __name__ == '__main__':
    unittest.main()
