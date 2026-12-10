import uuid

import seatsio
from seatsio.exceptions import SeatsioException
from seatsio.region import Region
from tests.seatsioClientTest import SeatsioClientTest
from tests.util.asserts import assert_that
from tests.util.fakeServer import FakeServer, forward_to


class IdempotencyTest(SeatsioClientTest):

    def setUp(self):
        super(IdempotencyTest, self).setUp()
        self.use_test_company_with_idempotency_enabled()

    def test_the_same_key_replays_the_response(self):
        chart_key = self.create_test_chart()
        client_with_key = self.client.with_idempotency_key(uuid.uuid4())

        first = client_with_key.events.create(chart_key)
        second = client_with_key.events.create(chart_key)

        assert_that(second.id).is_equal_to(first.id)
        assert_that(second.key).is_equal_to(first.key)

    def test_the_same_key_with_a_different_request_is_rejected(self):
        chart_key = self.create_test_chart()
        client_with_key = self.client.with_idempotency_key(uuid.uuid4())
        client_with_key.events.create(chart_key)

        with self.assertRaises(SeatsioException) as raised:
            client_with_key.events.create(chart_key, event_key="anotherEvent")

        assert_that(raised.exception.errors[0]["code"]).is_equal_to("IDEMPOTENCY_KEY_REUSED")
        assert_that(raised.exception.outcome_is_unknown).is_false()

    def test_the_key_is_available_on_a_failed_request(self):
        key = uuid.uuid4()

        with self.assertRaises(SeatsioException) as raised:
            self.client.with_idempotency_key(key).events.create("unknownChart")

        assert_that(raised.exception.idempotency_key).is_equal_to(key)

    def test_a_lost_response_is_retried_automatically_and_creates_one_event(self):
        chart_key = self.create_test_chart()
        proxy = FakeServer()
        try:
            proxy.enqueue(forward_to(self.base_url()))
            proxy.enqueue(forward_to(self.base_url(), drop_response=True))
            proxy.enqueue(forward_to(self.base_url()))
            client_via_proxy = seatsio.Client(Region(proxy.url), self.user["secretKey"])

            first = client_via_proxy.events.create(chart_key)
            second = client_via_proxy.events.create(chart_key)

            assert_that(len(proxy.requests)).is_equal_to(3)
            assert_that([e.id for e in self.client.events.list()]).contains_exactly_in_any_order(first.id, second.id)
        finally:
            proxy.close()

    def test_retrying_a_lost_response_by_hand_with_the_same_key_creates_one_event(self):
        chart_key = self.create_test_chart()
        proxy = FakeServer()
        try:
            proxy.enqueue(forward_to(self.base_url(), drop_response=True))
            client_via_proxy = seatsio.Client(Region(proxy.url), self.user["secretKey"], max_retries=0)

            with self.assertRaises(SeatsioException) as raised:
                client_via_proxy.events.create(chart_key)
            assert_that(raised.exception.outcome_is_unknown).is_true()
            retried = self.client.with_idempotency_key(raised.exception.idempotency_key).events.create(chart_key)

            assert_that([e.id for e in self.client.events.list()]).contains_exactly(retried.id)
        finally:
            proxy.close()
