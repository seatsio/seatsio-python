from seatsio.domain import EventObjectInfo, PriceModifier
from tests.seatsioClientTest import SeatsioClientTest
from tests.util.asserts import assert_that


class RetrieveEventObjectInfoTest(SeatsioClientTest):

    def test(self):
        chart_key = self.create_test_chart()
        event = self.client.events.create(chart_key)

        object_info = self.client.events.retrieve_object_info(event.key, "A-1")

        assert_that(object_info.status).is_equal_to(EventObjectInfo.FREE)
        assert_that(object_info.for_sale).is_true()

    def test_price_modifier(self):
        chart_key = self.create_test_chart()
        event = self.client.events.create(chart_key,
                                          price_modifiers=[PriceModifier('aisle', 'Aisle', '#00AAFF')],
                                          object_price_modifiers={'A-1': 'aisle'})

        with_modifier = self.client.events.retrieve_object_info(event.key, "A-1")
        without_modifier = self.client.events.retrieve_object_info(event.key, "A-2")

        assert_that(with_modifier.price_modifier_key).is_equal_to('aisle')
        assert_that(with_modifier.price_modifier_name).is_equal_to('Aisle')
        assert_that(without_modifier.price_modifier_key).is_none()
        assert_that(without_modifier.price_modifier_name).is_none()
