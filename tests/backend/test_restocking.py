"""
Tests for restocking API endpoints (budget recommendations and restocking orders).
"""
import pytest

import main


@pytest.fixture(autouse=True)
def clear_restocking_orders():
    """Submitted orders are module-level in-memory state; reset it so tests stay independent."""
    main.restocking_orders.clear()
    yield
    main.restocking_orders.clear()


class TestRestockRecommendationEndpoints:
    """Test suite for GET /api/restocking/recommendations."""

    def test_get_recommendations_structure(self, client):
        """Test the response shape of a recommendation."""
        response = client.get("/api/restocking/recommendations?budget=20000")
        assert response.status_code == 200

        data = response.json()
        assert isinstance(data, dict)
        for field in ["budget", "max_budget", "total_cost", "remaining_budget", "items"]:
            assert field in data
        assert len(data["items"]) > 0

        item = data["items"][0]
        for field in ["item_sku", "item_name", "trend", "current_demand",
                      "forecasted_demand", "unit_cost", "quantity", "line_total"]:
            assert field in item
        assert isinstance(item["quantity"], int)
        assert isinstance(item["unit_cost"], (int, float))

    def test_recommendations_stay_within_budget(self, client):
        """Test that the recommended total never exceeds the budget."""
        for budget in [0, 500, 12345.67, 20000, 50000]:
            data = client.get(f"/api/restocking/recommendations?budget={budget}").json()
            assert data["total_cost"] <= budget + 0.01
            assert abs(data["total_cost"] + data["remaining_budget"] - budget) < 0.01

    def test_recommendation_line_total_calculation(self, client):
        """Test that line totals and the order total add up."""
        data = client.get("/api/restocking/recommendations?budget=30000").json()

        for item in data["items"]:
            assert item["quantity"] > 0
            assert item["quantity"] <= item["forecasted_demand"]
            assert abs(item["line_total"] - item["quantity"] * item["unit_cost"]) < 0.01

        assert abs(data["total_cost"] - sum(i["line_total"] for i in data["items"])) < 0.01

    def test_zero_budget_returns_no_items(self, client):
        """Test that a zero budget recommends nothing but still reports max_budget."""
        data = client.get("/api/restocking/recommendations?budget=0").json()
        assert data["items"] == []
        assert data["total_cost"] == 0
        assert data["max_budget"] > 0

    def test_max_budget_restocks_everything(self, client):
        """Test that the max budget covers the full forecasted demand of every item."""
        max_budget = client.get("/api/restocking/recommendations?budget=0").json()["max_budget"]
        forecasts = client.get("/api/demand").json()

        data = client.get(f"/api/restocking/recommendations?budget={max_budget}").json()
        assert len(data["items"]) == len(forecasts)
        for item in data["items"]:
            assert item["quantity"] == item["forecasted_demand"]

    def test_increasing_demand_prioritized(self, client):
        """Test that increasing-trend items come before stable and decreasing ones."""
        max_budget = client.get("/api/restocking/recommendations?budget=0").json()["max_budget"]
        items = client.get(f"/api/restocking/recommendations?budget={max_budget}").json()["items"]

        rank = {"increasing": 0, "stable": 1, "decreasing": 2}
        ranks = [rank[i["trend"].lower()] for i in items]
        assert ranks == sorted(ranks)

    def test_negative_budget_rejected(self, client):
        """Test that a negative budget returns 400."""
        response = client.get("/api/restocking/recommendations?budget=-1")
        assert response.status_code == 400
        assert "detail" in response.json()

    @pytest.mark.parametrize("budget", ["1e9", "1e307", "1.7e308"])
    def test_huge_budget_clamped_to_max(self, client, budget):
        """Test that budgets above max_budget are clamped instead of overflowing."""
        response = client.get(f"/api/restocking/recommendations?budget={budget}")
        assert response.status_code == 200

        data = response.json()
        assert data["budget"] == data["max_budget"]
        assert abs(data["total_cost"] - data["max_budget"]) < 0.01
        assert abs(data["remaining_budget"]) < 0.01

    @pytest.mark.parametrize("budget", ["nan", "inf", "-inf"])
    def test_non_finite_budget_rejected(self, client, budget):
        """Test that NaN and infinite budgets return 400 instead of crashing."""
        response = client.get(f"/api/restocking/recommendations?budget={budget}")
        assert response.status_code == 400

    def test_greedy_fill_uses_leftover_on_cheaper_items(self, client):
        """Test partial fill of a high-priority item, then leftover spent further down.

        Priority order: WDG-001 ($12.50 x 450 = $5,625), FLT-405 ($15.20), GSK-203 ($8.75).
        With $6,000: WDG-001 is fully bought, $375 left buys 24 FLT-405 ($364.80),
        and the remaining $10.20 buys 1 GSK-203 ($8.75).
        """
        data = client.get("/api/restocking/recommendations?budget=6000").json()
        plan = [(i["item_sku"], i["quantity"]) for i in data["items"]]
        assert plan == [("WDG-001", 450), ("FLT-405", 24), ("GSK-203", 1)]
        assert abs(data["remaining_budget"] - 1.45) < 0.01

    def test_ties_on_trend_ordered_by_demand_gap(self, client):
        """Test that within a trend, the larger forecast-minus-current gap comes first."""
        max_budget = client.get("/api/restocking/recommendations?budget=0").json()["max_budget"]
        items = client.get(f"/api/restocking/recommendations?budget={max_budget}").json()["items"]

        for trend in ["increasing", "stable", "decreasing"]:
            gaps = [i["forecasted_demand"] - i["current_demand"] for i in items if i["trend"] == trend]
            assert gaps == sorted(gaps, reverse=True)


class TestRestockingOrderEndpoints:
    """Test suite for /api/restocking/orders."""

    def test_get_restocking_orders_initially_empty(self, client):
        """Test that no restocking orders exist before any are submitted."""
        response = client.get("/api/restocking/orders")
        assert response.status_code == 200
        assert response.json() == []

    def test_create_restocking_order(self, client):
        """Test submitting a restocking order."""
        response = client.post("/api/restocking/orders", json={
            "items": [{"item_sku": "FLT-405", "quantity": 10},
                      {"item_sku": "WDG-001", "quantity": 4}]
        })
        assert response.status_code == 201

        order = response.json()
        assert order["status"] == "Submitted"
        assert order["order_number"].startswith("RST-")
        assert order["lead_time_days"] == 14
        assert "T" in order["submitted_date"]
        assert "T" in order["expected_delivery"]
        assert len(order["items"]) == 2

    def test_order_prices_come_from_server(self, client):
        """Test that unit costs and totals are computed from forecast data."""
        forecasts = {f["item_sku"]: f for f in client.get("/api/demand").json()}

        order = client.post("/api/restocking/orders", json={
            "items": [{"item_sku": "MTR-304", "quantity": 3}]
        }).json()

        item = order["items"][0]
        assert item["unit_cost"] == forecasts["MTR-304"]["unit_cost"]
        assert abs(order["total_value"] - 3 * forecasts["MTR-304"]["unit_cost"]) < 0.01

    def test_expected_delivery_is_fourteen_days_out(self, client):
        """Test the fixed 14-day delivery lead time."""
        from datetime import datetime

        order = client.post("/api/restocking/orders", json={
            "items": [{"item_sku": "GSK-203", "quantity": 1}]
        }).json()

        submitted = datetime.fromisoformat(order["submitted_date"])
        expected = datetime.fromisoformat(order["expected_delivery"])
        assert (expected - submitted).days == 14

    def test_submitted_orders_listed_newest_first(self, client):
        """Test that submitted orders appear in the list, newest first."""
        first = client.post("/api/restocking/orders", json={
            "items": [{"item_sku": "GSK-203", "quantity": 1}]}).json()
        second = client.post("/api/restocking/orders", json={
            "items": [{"item_sku": "BRG-102", "quantity": 2}]}).json()

        orders = client.get("/api/restocking/orders").json()
        assert [o["id"] for o in orders] == [second["id"], first["id"]]

    def test_create_order_unknown_sku(self, client):
        """Test that an unknown SKU is rejected with 400."""
        response = client.post("/api/restocking/orders", json={
            "items": [{"item_sku": "NOPE-000", "quantity": 1}]})
        assert response.status_code == 400
        assert "unknown sku" in response.json()["detail"].lower()

    def test_create_order_empty_items(self, client):
        """Test that an order without items is rejected."""
        response = client.post("/api/restocking/orders", json={"items": []})
        assert response.status_code == 400

    @pytest.mark.parametrize("quantity", [0, -5])
    def test_create_order_non_positive_quantity(self, client, quantity):
        """Test that zero or negative quantities fail validation."""
        response = client.post("/api/restocking/orders", json={
            "items": [{"item_sku": "GSK-203", "quantity": quantity}]})
        assert response.status_code == 422

    def test_create_order_quantity_above_forecast(self, client):
        """Test that ordering more than the forecasted demand is rejected."""
        response = client.post("/api/restocking/orders", json={
            "items": [{"item_sku": "GSK-203", "quantity": 10**9}]})
        assert response.status_code == 400
        assert "forecasted demand" in response.json()["detail"].lower()

    def test_create_order_duplicate_sku(self, client):
        """Test that the same SKU twice in one order is rejected."""
        response = client.post("/api/restocking/orders", json={
            "items": [{"item_sku": "GSK-203", "quantity": 1},
                      {"item_sku": "GSK-203", "quantity": 2}]})
        assert response.status_code == 400

    def test_create_order_missing_body_fields(self, client):
        """Test that a malformed body fails Pydantic validation."""
        response = client.post("/api/restocking/orders", json={"items": [{"quantity": 1}]})
        assert response.status_code == 422
