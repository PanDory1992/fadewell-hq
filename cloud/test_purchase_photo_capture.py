import base64
import io
import os
import json
import tempfile
import time
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

from purchase_photo_capture import Vinted, access_token_expires_soon, first_product_photos, load_session_cookie, main, matching_order, preloaded_orders, save_session_cookie, unique_bundle_mapping


class CaptureTest(unittest.TestCase):
    def test_refresh_rotates_both_tokens_from_current_web_endpoint(self):
        session = requests.Session()
        home = MagicMock()
        home.text = '<meta name="csrf-token" content="csrf-probe">falka.falka35'
        renewed = MagicMock()
        renewed.cookies = requests.cookies.RequestsCookieJar()
        renewed.cookies.set('access_token_web', 'new-access', domain='www.vinted.pl')
        renewed.cookies.set('refresh_token_web', 'new-refresh', domain='www.vinted.pl')
        session.get = MagicMock(return_value=home)
        session.post = MagicMock(return_value=renewed)
        with patch('purchase_photo_capture.cloudscraper.create_scraper', return_value=session):
            buyer = Vinted('access_token_web=old-access; refresh_token_web=old-refresh', force_refresh=True)
        self.assertEqual(session.post.call_args.args[0], 'https://www.vinted.pl/web/api/auth/refresh')
        self.assertNotIn('json', session.post.call_args.kwargs)
        self.assertEqual(session.post.call_args.kwargs['headers']['X-CSRF-Token'], 'csrf-probe')
        self.assertIn('access_token_web=new-access', buyer.cookie_header())
        self.assertIn('refresh_token_web=new-refresh', buyer.cookie_header())
        self.assertNotIn('old-refresh', buyer.cookie_header())

    def test_rejected_refresh_does_not_discard_still_signed_in_session(self):
        session = requests.Session()
        home = MagicMock()
        home.text = 'falka.falka35'
        response = MagicMock()
        response.status_code = 401
        response.raise_for_status.side_effect = requests.HTTPError('401', response=response)
        session.get = MagicMock(return_value=home)
        session.post = MagicMock(return_value=response)
        with patch('purchase_photo_capture.cloudscraper.create_scraper', return_value=session):
            buyer = Vinted('access_token_web=current; refresh_token_web=old', force_refresh=True)
        self.assertIn('access_token_web=current', buyer.cookie_header())

    def test_encrypted_session_roundtrip_and_tamper_rejection(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / 'session.enc'
            with patch('purchase_photo_capture.COOKIE', 'bootstrap-secret-with-high-entropy-123456789'), \
                 patch('purchase_photo_capture.SESSION_FILE', str(target)):
                save_session_cookie('access_token_web=private; refresh_token_web=renewed')
                self.assertNotIn(b'private', target.read_bytes())
                self.assertEqual(load_session_cookie(), 'access_token_web=private; refresh_token_web=renewed')
                damaged = bytearray(target.read_bytes())
                damaged[-4] ^= 1
                target.write_bytes(damaged)
                self.assertEqual(load_session_cookie(), 'bootstrap-secret-with-high-entropy-123456789')
                with patch('purchase_photo_capture.COOKIE', 'new-authorized-bootstrap-secret'):
                    save_session_cookie('access_token_web=new; refresh_token_web=rotated')
                    self.assertEqual(load_session_cookie(), 'access_token_web=new; refresh_token_web=rotated')

    def test_access_expiry_triggers_refresh_before_cookie_expiry(self):
        payload = base64.urlsafe_b64encode(json.dumps({'exp': int(time.time()) + 3600}).encode()).decode().rstrip('=')
        self.assertTrue(access_token_expires_soon(f'x.{payload}.x'))

    def test_buyer_anon_cookie_uses_scoped_domain_when_home_sets_another(self):
        session = requests.Session()
        session.cookies.set('anon_id', 'home', domain='www.vinted.pl')
        response = MagicMock()
        response.text = 'falka.falka35'
        session.get = MagicMock(return_value=response)
        with patch('purchase_photo_capture.COOKIE', 'access_token_web=test; anon_id=buyer'), \
             patch('purchase_photo_capture.cloudscraper.create_scraper', return_value=session):
            buyer = Vinted()
        self.assertEqual(buyer.api_headers['X-Anon-Id'], 'buyer')

    def test_empty_queue_does_not_need_vinted_session(self):
        class EmptyHq:
            def table(self, *_args, **_kwargs):
                return []
        with patch('purchase_photo_capture.HQ_URL', 'https://example.supabase.co'), \
             patch('purchase_photo_capture.HQ_KEY', 'test'), \
             patch('purchase_photo_capture.COOKIE', ''), \
             patch('purchase_photo_capture.Hq', return_value=EmptyHq()), \
             patch('purchase_photo_capture.Vinted') as vinted:
            main()
            vinted.assert_not_called()

    def test_vinted_denial_reports_dependency_and_preserves_pending_jobs(self):
        for status_code, phase in [(403, "buyer session check"), (401, "order listing")]:
            with self.subTest(status=status_code, phase=phase):
                response = requests.Response()
                response.status_code = status_code
                err = requests.HTTPError("raw provider detail must not be logged", response=response)
                hq = MagicMock()
                hq.table.return_value = [{"created_at": "2026-01-01T00:00:00Z"}]
                captured = io.StringIO()
                with patch.dict(os.environ, {}, clear=True), \
                     patch('purchase_photo_capture.HQ_URL', 'https://example.supabase.co'), \
                     patch('purchase_photo_capture.HQ_KEY', 'test'), \
                     patch('purchase_photo_capture.COOKIE', 'test'), \
                     patch('purchase_photo_capture.Hq', return_value=hq), \
                     patch('purchase_photo_capture.Vinted') as vinted, \
                     patch('purchase_photo_capture.save_session_cookie'), \
                     patch('purchase_photo_capture.update_job') as update, \
                     redirect_stderr(captured):
                    if phase == "buyer session check":
                        vinted.side_effect = err
                    else:
                        vinted.return_value.orders.side_effect = err
                    with self.assertRaises(SystemExit) as failure:
                        main()
                    self.assertEqual(failure.exception.code, 1)
                    self.assertEqual(hq.table.call_count, 1)
                    update.assert_not_called()
                output = captured.getvalue()
                self.assertIn(f"HTTP {status_code} during {phase}", output)
                self.assertIn("pending_batch_size=1", output)
                self.assertRegex(output, r"oldest_pending_age_minutes=\d+")
                self.assertNotIn("raw provider detail", output)

    def test_server_order_payload(self):
        page = '<script>self.__next_f.push([1,"2d:[\\\"x\\\",{\\\"preloadedOrders\\\":{\\\"orders\\\":[{\\\"transactionId\\\":123,\\\"conversationId\\\":\\\"456\\\"}]}}]"])</script>'
        self.assertEqual(preloaded_orders(page)[0]["conversationId"], "456")

    def test_product_preloads_stop_before_avatar(self):
        page = ''.join(f'<link rel="preload" as="image" href="{url}">' for url in (
            'https://images1.vinted.net/t/one.webp', 'https://images1.vinted.net/t/two.webp',
            'https://static.vinted.com/avatar.jpg', 'https://images1.vinted.net/t/unrelated.webp'))
        self.assertEqual(len(first_product_photos(page)), 2)

    def test_transaction_identity_uses_paid_amount_and_date(self):
        job = {"vinted_transaction_id": "123", "paid_amount": 36.20, "occurred_on": "2026-10-06",
               "receipt_title": "Levi's 505", "bundle_titles": []}
        orders = [{"transaction_id": 123, "price": {"amount": "36.20"},
                   "date": "2026-10-06T20:00:00Z", "title": "Levi's 505"}]
        self.assertEqual(matching_order(job, orders), orders[0])

    def test_bundle_mapping_never_uses_vinted_array_position(self):
        self.assertEqual(unique_bundle_mapping(["Wrangler", "Lee"], ["DEN-1", "DEN-2"],
                                               {"99": "Lee", "88": "Wrangler"}),
                         {"99": "DEN-2", "88": "DEN-1"})
        self.assertEqual(unique_bundle_mapping(["Jeans", "Jeans"], ["DEN-1", "DEN-2"],
                                               {"99": "Jeans", "88": "Jeans"}), {})


if __name__ == "__main__":
    unittest.main()
