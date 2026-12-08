from datetime import datetime

from seatsio import TableBookingConfig, Channel, ForSaleConfig, ChannelCreationParams, PriceModifier, EventObjectInfo
from tests.seatsioClientTest import SeatsioClientTest
from tests.util.asserts import assert_that


class CreateSeasonTest(SeatsioClientTest):

    def test_chart_key_is_required(self):
        chart_key = self.create_test_chart()

        season = self.client.seasons.create(chart_key)

        assert_that(season.id).is_not_zero()
        assert_that(season.key).is_not_none()
        assert_that(season.is_top_level_season).is_true()
        assert_that(season.top_level_season_key).is_none()
        assert_that(season.partial_season_keys).is_empty()
        assert_that(season.events).is_empty()
        assert_that(season.chart_key).is_equal_to(chart_key)
        assert_that(season.table_booking_config).is_equal_to(TableBookingConfig.inherit())
        assert_that(season.supports_best_available).is_true()
        assert_that(season.for_sale_config).is_none()
        assert_that(season.created_on).is_between_now_minus_and_plus_minutes(datetime.utcnow(), 1)
        assert_that(season.updated_on).is_none()

    def test_key_is_optional(self):
        chart = self.client.charts.create()

        season = self.client.seasons.create(chart.key, key="aSeason")

        assert_that(season.key).is_equal_to("aSeason")

    def test_name_is_optional(self):
        chart = self.client.charts.create()

        season = self.client.seasons.create(chart.key, name="aSeason")

        assert_that(season.name).is_equal_to("aSeason")

    def test_number_of_events_is_optional(self):
        chart = self.client.charts.create()

        season = self.client.seasons.create(chart.key, number_of_events=2)

        assert_that(season.events).has_size(2)

    def test_event_keys_is_optional(self):
        chart = self.client.charts.create()

        season = self.client.seasons.create(chart.key, event_keys=["event1", "event2"])

        assert_that(season.events)\
            .extracting("key")\
            .contains_exactly("event1", "event2")

    def test_table_booking_mode_is_optional(self):
        chart_key = self.create_test_chart_with_tables()
        table_booking_config = TableBookingConfig.custom({"T1": "BY_TABLE", "T2": "BY_SEAT"})

        season = self.client.seasons.create(chart_key, table_booking_config=table_booking_config)

        assert_that(season.table_booking_config).is_equal_to(table_booking_config)

    def test_channels_are_optional(self):
        chart_key = self.create_test_chart()
        channels = [
            ChannelCreationParams(key='channelKey1', name='channel 1', color='#00FF00', index=1, objects=["A-1", "A-2"]),
            ChannelCreationParams(key='channelKey2', name='channel 2', color='#FF0000', index=2, objects=[]),
        ]

        season = self.client.seasons.create(chart_key, channels=channels)

        assert_that(season.channels).is_equal_to([
            Channel(name='channel 1', color='#00FF00', index=1, key='channelKey1', objects=["A-1", "A-2"], area_places={}, id=season.channels[0].id),
            Channel(name='channel 2', color='#FF0000', index=2, key='channelKey2', objects=[], area_places={}, id=season.channels[1].id),
        ])

    def test_for_sale_config_optional(self):
        chart_key = self.create_test_chart()
        for_sale_config = ForSaleConfig.create_new(False, ["A-1", "A-2"], {"GA1": 5}, ["Cat1"])

        season = self.client.seasons.create(chart_key, for_sale_config=for_sale_config)

        assert_that(season.for_sale_config).is_equal_to(for_sale_config)

    def test_for_sale_propagated_optional(self):
        chart_key = self.create_test_chart()

        season = self.client.seasons.create(chart_key, for_sale_propagated=False)

        assert_that(season.for_sale_propagated).is_false()

    def test_price_modifiers_can_be_passed_in(self):
        chart_key = self.create_test_chart()

        season = self.client.seasons.create(chart_key,
                                            price_modifiers=[PriceModifier('aisle', 'Aisle', '#00AAFF')],
                                            object_price_modifiers={'A-1': 'aisle'})

        assert_that(season.price_modifiers).contains_exactly(PriceModifier('aisle', 'Aisle', '#00AAFF'))
        assert_that(season.object_price_modifiers).is_equal_to({'A-1': 'aisle'})

    def test_event_in_season_has_own_object_price_modifiers(self):
        chart_key = self.create_test_chart()
        season = self.client.seasons.create(chart_key, event_keys=['event1'],
                                            price_modifiers=[PriceModifier('aisle', 'Aisle', '#00AAFF')],
                                            object_price_modifiers={'A-1': 'aisle'})
        self.client.events.update('event1', object_price_modifiers={'A-2': 'aisle'})

        event = self.client.events.retrieve('event1')

        assert_that(event.object_price_modifiers).is_equal_to({'A-1': 'aisle', 'A-2': 'aisle'})
        assert_that(event.own_object_price_modifiers).is_equal_to({'A-2': 'aisle'})

    def test_event_in_season_can_take_away_the_seasons_price_modifier(self):
        chart_key = self.create_test_chart()
        season = self.client.seasons.create(chart_key,
                                            price_modifiers=[PriceModifier('aisle', 'Aisle', '#00AAFF')],
                                            object_price_modifiers={'A-1': 'aisle', 'A-2': 'aisle'})
        event = self.client.seasons.create_events(season.key, number_of_events=1)[0]

        self.client.events.update(event.key, object_price_modifiers={'A-2': EventObjectInfo.NO_PRICE_MODIFIER})

        retrieved_event = self.client.events.retrieve(event.key)
        assert_that(retrieved_event.object_price_modifiers).is_equal_to({'A-1': 'aisle', 'A-2': EventObjectInfo.NO_PRICE_MODIFIER})
        assert_that(retrieved_event.own_object_price_modifiers).is_equal_to({'A-2': EventObjectInfo.NO_PRICE_MODIFIER})
        assert_that(retrieved_event.season.object_price_modifiers).is_equal_to({'A-1': 'aisle', 'A-2': 'aisle'})

    def test_event_in_season_has_the_seasons_for_sale_config(self):
        chart_key = self.create_test_chart()
        for_sale_config = ForSaleConfig.create_new(False, ["A-1", "A-2"], {"GA1": 5}, ["Cat1"])
        self.client.seasons.create(chart_key, for_sale_config=for_sale_config, event_keys=["event1"])

        assert_that(self.client.events.retrieve("event1").season.for_sale_config).is_equal_to(for_sale_config)
