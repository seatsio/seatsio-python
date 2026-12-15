import uuid

import requests
from parameterized import parameterized

import seatsio
from seatsio.exceptions import SeatsioException
from seatsio.region import Region
from tests.seatsioClientTest import SeatsioClientTest
from tests.util.asserts import assert_that
from tests.util.fakeServer import FakeServer, forward_to


class IdempotencyTest(SeatsioClientTest):

    def create_event(self, body, key):
        return requests.post(
            self.base_url() + "/events",
            json=body,
            auth=(self.user["secretKey"], ''),
            headers={"Idempotency-Key": key}
        )

    def test_the_same_key_replays_the_response(self):
        self.use_test_company_with_idempotency_enabled()
        chart_key = self.create_test_chart()
        key = str(uuid.uuid4())

        first = self.create_event({"chartKey": chart_key}, key)
        second = self.create_event({"chartKey": chart_key}, key)

        assert_that(second.json()["id"]).is_equal_to(first.json()["id"])
        assert_that(first.headers["Idempotency-Key-Status"]).is_equal_to("executed")
        assert_that(second.headers["Idempotency-Key-Status"]).is_equal_to("replayed")

    def test_the_same_key_with_a_different_request_is_rejected(self):
        self.use_test_company_with_idempotency_enabled()
        chart_key = self.create_test_chart()
        key = str(uuid.uuid4())
        self.create_event({"chartKey": chart_key}, key)

        response = self.create_event({"chartKey": chart_key, "eventKey": "anotherEvent"}, key)

        assert_that(response.json()["errors"][0]["code"]).is_equal_to("IDEMPOTENCY_KEY_REUSED")

    def test_the_key_is_ignored_when_idempotency_is_not_enabled_for_the_company(self):
        chart_key = self.create_test_chart()
        key = str(uuid.uuid4())

        first = self.create_event({"chartKey": chart_key}, key)
        second = self.create_event({"chartKey": chart_key}, key)

        assert_that(second.json()["id"]).is_not_equal_to(first.json()["id"])
        assert_that(first.headers["Idempotency-Key-Status"]).is_equal_to("ignored")

    def test_the_key_is_available_on_a_failed_request(self):
        self.use_test_company_with_idempotency_enabled()

        with self.assertRaises(SeatsioException) as raised:
            self.client.events.create("unknownChart")

        assert_that(raised.exception.errors[0]["code"]).is_equal_to("CHART_NOT_FOUND")
        assert_that(raised.exception.idempotency_key.version).is_equal_to(4)
        assert_that(raised.exception.outcome_is_unknown).is_false()

    @parameterized.expand([("idempotency enabled", True), ("idempotency not enabled", False)])
    def test_a_lost_response_is_not_retried_and_has_an_unknown_outcome(self, _, idempotency_enabled):
        if idempotency_enabled:
            self.use_test_company_with_idempotency_enabled()
        chart_key = self.create_test_chart()
        proxy = FakeServer()
        try:
            proxy.enqueue(forward_to(self.base_url(), drop_response=True))
            client_via_proxy = seatsio.Client(Region(proxy.url), self.user["secretKey"])

            with self.assertRaises(SeatsioException) as raised:
                client_via_proxy.events.create(chart_key)

            assert_that(raised.exception.outcome_is_unknown).is_true()
            assert_that(len(proxy.requests)).is_equal_to(1)
            assert_that(len(list(self.client.events.list()))).is_equal_to(1)
        finally:
            proxy.close()
