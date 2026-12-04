class CreateSingleEventRequest:
    def __init__(self, chart_key, event_key=None, name=None, date=None, table_booking_config=None,
                 object_categories=None, categories=None, channels=None, for_sale_config=None,
                 price_modifiers=None, object_price_modifiers=None):
        if chart_key:
            self.chartKey = chart_key
        if event_key:
            self.eventKey = event_key
        if name:
            self.name = name
        if date:
            self.date = date
        if table_booking_config is not None:
            self.tableBookingConfig = table_booking_config.to_json()
        if object_categories is not None:
            self.objectCategories = object_categories
        if categories is not None:
            self.categories = categories
        if channels is not None:
            self.channels = [c.to_json() for c in channels]
        if for_sale_config is not None:
            self.forSaleConfig = for_sale_config.to_json()
        if price_modifiers is not None:
            self.priceModifiers = [p.to_json() for p in price_modifiers]
        if object_price_modifiers is not None:
            self.objectPriceModifiers = object_price_modifiers

