"""Tests for portfolio holdings API endpoints."""

from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.portfolio.models import PortfolioHolding

User = get_user_model()


@pytest.fixture
def api_client():
    return APIClient()


@pytest.fixture
def user():
    return User.objects.create_user(username="prakashthapa617", password="testpass123")


@pytest.fixture
def other_user():
    return User.objects.create_user(username="otheruser", password="otherpass123")


@pytest.mark.django_db
class TestPortfolioAPI:
    def test_requires_auth(self, api_client):
        response = api_client.get("/api/v1/portfolio/")
        assert response.status_code in (401, 403)

    def test_list_and_create_holding(self, api_client, user):
        api_client.force_authenticate(user=user)
        resp = api_client.get("/api/v1/portfolio/")
        assert resp.status_code == 200
        assert resp.data == []

        create_resp = api_client.post(
            "/api/v1/portfolio/",
            {
                "symbol": " nabil ",
                "quantity": 100,
                "buy_price": 520.5,
                "bought_date": "2025-01-15",
                "is_long_term": False,
                "notes": "Core banking",
            },
            format="json",
        )
        assert create_resp.status_code == 201
        assert create_resp.data["symbol"] == "NABIL"
        assert create_resp.data["quantity"] == 100
        assert float(create_resp.data["buy_price"]) == 520.5
        assert create_resp.data["merged"] is False

        list_resp = api_client.get("/api/v1/portfolio/")
        assert list_resp.status_code == 200
        assert len(list_resp.data) == 1

    def test_create_with_merge_calculates_wacc(self, api_client, user):
        api_client.force_authenticate(user=user)
        PortfolioHolding.objects.create(
            user=user, symbol="NFS", quantity=50, buy_price=Decimal("400.00")
        )

        resp = api_client.post(
            "/api/v1/portfolio/",
            {
                "symbol": "nfs",
                "quantity": 50,
                "buy_price": 600,
                "bought_date": "",
                "merge": True,
            },
            format="json",
        )
        assert resp.status_code == 200
        assert resp.data["merged"] is True
        assert resp.data["quantity"] == 100
        assert float(resp.data["buy_price"]) == 500.0
        assert PortfolioHolding.objects.filter(user=user, symbol="NFS").count() == 1

    def test_update_and_delete_user_isolation(self, api_client, user, other_user):
        holding = PortfolioHolding.objects.create(
            user=user, symbol="HDL", quantity=20, buy_price=Decimal("1200.00")
        )

        # Other user cannot read, update, or delete
        api_client.force_authenticate(user=other_user)
        assert api_client.get(f"/api/v1/portfolio/{holding.id}/").status_code == 404
        assert api_client.patch(
            f"/api/v1/portfolio/{holding.id}/", {"quantity": 999}, format="json"
        ).status_code == 404
        assert api_client.delete(f"/api/v1/portfolio/{holding.id}/").status_code == 404

        # Owner can update and delete
        api_client.force_authenticate(user=user)
        patch_resp = api_client.patch(
            f"/api/v1/portfolio/{holding.id}/",
            {"quantity": 35, "buy_price": 1150.25},
            format="json",
        )
        assert patch_resp.status_code == 200
        assert patch_resp.data["quantity"] == 35
        assert float(patch_resp.data["buy_price"]) == 1150.25

        del_resp = api_client.delete(f"/api/v1/portfolio/{holding.id}/")
        assert del_resp.status_code == 204
        assert PortfolioHolding.objects.filter(user=user).count() == 0

    def test_bulk_import(self, api_client, user):
        api_client.force_authenticate(user=user)
        resp = api_client.post(
            "/api/v1/portfolio/bulk/",
            {
                "merge": True,
                "holdings": [
                    {"symbol": "NABIL", "quantity": 10, "buy_price": 500},
                    {"symbol": "NABIL", "quantity": 10, "buy_price": 600},
                    {"symbol": "RURU", "quantity": 25, "buy_price": 710.5},
                ],
            },
            format="json",
        )
        assert resp.status_code == 201
        assert resp.data["imported_count"] == 3
        assert len(resp.data["holdings"]) == 2
        nabil = PortfolioHolding.objects.get(user=user, symbol="NABIL")
        assert nabil.quantity == 20
        assert nabil.buy_price == Decimal("550.00")
