import uuid

import requests

from seatsio.exceptions import SeatsioException
from tests.seatsioClientTest import SeatsioClientTest
from tests.util.asserts import assert_that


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
