import os
import time
import unittest
import uuid

import requests

import seatsio
from seatsio.region import Region


class SeatsioClientTest(unittest.TestCase):

    def setUp(self):
        super(SeatsioClientTest, self).setUp()
        self.use_test_company(self.create_test_company())

    def use_test_company(self, company):
        self.user = company["admin"]
        self.workspace = seatsio.Workspace.create(company["workspace"])
        self.client = self.create_client(self.user["secretKey"], None)

    def tearDown(self):
        super(SeatsioClientTest, self).tearDown()

    def newClient(self, secret_key):
        return seatsio.Client(Region(self.base_url()), secret_key)

    def use_test_company_with_idempotency_enabled(self):
        self.use_test_company(self.create_test_company(idempotency_enabled=True))

    def create_test_company(self, price_modifiers_enabled=False, idempotency_enabled=False):
        settings = {}
        if price_modifiers_enabled:
            settings["priceModifiersEnabled"] = True
        if idempotency_enabled:
            settings["idempotencyEnabled"] = True
        response = requests.post(
            url=self.base_url() + "/system/private/create-test-company",
            json=settings or None,
            auth=(self.system_api_secret(), '')
        )
        if response.ok:
            return response.json()
        else:
            raise Exception("Failed to create a test user")

    def create_client(self, secret_key, workspace_key):
        return seatsio.Client(Region(self.base_url()), secret_key, workspace_key)

    @staticmethod
    def random_email():
        return str(uuid.uuid4()) + "@mailinator.com"

    def create_test_chart(self):
        return self.create_test_chart_from_file('sampleChart.json')

    def create_test_chart_with_sections(self):
        return self.create_test_chart_from_file('sampleChartWithSections.json')

    def create_test_chart_with_floors(self):
        return self.create_test_chart_from_file('sampleChartWithFloors.json')

    def create_test_chart_with_zones(self):
        return self.create_test_chart_from_file('sampleChartWithZones.json')

    def create_test_chart_with_tables(self):
        return self.create_test_chart_from_file('sampleChartWithTables.json')

    def create_test_chart_with_errors(self):
        return self.create_test_chart_from_file('sampleChartWithErrors.json')

    def create_test_chart_from_file(self, file):
        with open(os.path.join(os.path.dirname(__file__), file), 'r') as test_chart_json:
            data = test_chart_json.read().replace('\n', '')
            chart_key = str(uuid.uuid4())
            url = self.base_url() + "/system/public/charts/" + chart_key
            response = requests.post(
                url=url,
                headers={"Accept": "application/json"},
                data=data,
                auth=(self.user["secretKey"], ''),
            )
            if response.status_code == 201:
                return chart_key
            else:
                raise Exception("Failed to create a test user")

    def use_test_company_with_price_modifiers_enabled(self):
        self.use_test_company(self.create_test_company(price_modifiers_enabled=True))

    def wait_for_status_changes(self, event, num_status_changes):
        start = time.time()
        while True:
            status_changes = self.client.events.status_changes(event.key).list()
            if len(list(status_changes)) != num_status_changes:
                if time.time() - start > 10:
                    raise Exception("No status changes for event " + event.key)
                else:
                    time.sleep(1)
            else:
                return status_changes

    @staticmethod
    def base_url():
        return os.getenv("API_URL") or "http://localhost:9001"

    @staticmethod
    def httpbin_url():
        return os.getenv("HTTPBIN_URL") or "https://httpbingo.org"

    @staticmethod
    def system_api_secret():
        return os.getenv("CORE_V2_API_SECRET") or "superSecretSystemApi"
