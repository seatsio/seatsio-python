import unittest
import uuid

import seatsio
from seatsio.region import Region
from tests.util.asserts import assert_that
from tests.util.fakeServer import FakeServer, respond


class WithIdempotencyKeyTest(unittest.TestCase):

    def setUp(self):
        self.server = FakeServer()
        self.client = seatsio.Client(Region(self.server.url), "aSecretKey")

    def tearDown(self):
        self.server.close()
        assert_that(self.server.unexpected_requests).is_equal_to(0)

    def test_every_write_sends_the_given_key(self):
        key = uuid.uuid4()
        self.server.enqueue(respond(204))
        self.server.enqueue(respond(204))

        client = self.client.with_idempotency_key(key)
        client.events.delete("event1")
        client.events.delete("event2")

        keys = [r.header("Idempotency-Key") for r in self.server.requests]
        assert_that(keys).is_equal_to([str(key), str(key)])

    def test_rejects_anything_but_a_v4_uuid(self):
        not_rfc_variant = uuid.UUID(int=uuid.uuid4().int & ~(0b11 << 62))
        for key in [None, str(uuid.uuid4()), uuid.uuid1(), uuid.uuid3(uuid.NAMESPACE_DNS, "x"), not_rfc_variant]:
            with self.subTest(key=key):
                with self.assertRaises(ValueError):
                    self.client.with_idempotency_key(key)

    def test_keeps_max_retries(self):
        self.server.enqueue(respond(429))

        client = seatsio.Client(Region(self.server.url), "aSecretKey", max_retries=0).with_idempotency_key(uuid.uuid4())

        with self.assertRaises(seatsio.exceptions.RateLimitExceededException):
            client.events.delete("event1")
        assert_that(len(self.server.requests)).is_equal_to(1)
