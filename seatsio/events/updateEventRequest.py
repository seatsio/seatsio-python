from seatsio.events.createSingleEventRequest import CreateSingleEventRequest


class UpdateEventRequest(CreateSingleEventRequest):
    def __init__(self, event_key=None, name=None, date=None, table_booking_config=None,
                 object_categories=None, categories=None, is_in_the_past=None,
                 price_modifiers=None, object_price_modifiers=None):
        CreateSingleEventRequest.__init__(self, None, event_key, name, date, table_booking_config, object_categories,
                                          categories, price_modifiers=price_modifiers,
                                          object_price_modifiers=object_price_modifiers)
        if is_in_the_past is not None:
            self.isInThePast = is_in_the_past
