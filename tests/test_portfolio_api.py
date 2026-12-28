"""Tests for portfolio holdings API endpoints."""

from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.portfolio.models import PortfolioHolding, PortfolioTransaction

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

    def test_partial_and_full_sell_records_realized_pnl(self, api_client, user):
        api_client.force_authenticate(user=user)
        holding = PortfolioHolding.objects.create(
            user=user,
            symbol="NABIL",
            quantity=100,
            buy_price=Decimal("500.00"),
            is_long_term=False,
        )

        # Cannot sell more than held
        bad_resp = api_client.post(
            f"/api/v1/portfolio/{holding.id}/sell/",
            {"quantity": 150, "sell_price": 600},
            format="json",
        )
        assert bad_resp.status_code == 400

        # Partial sell of 40 kitta @ 600
        partial_resp = api_client.post(
            f"/api/v1/portfolio/{holding.id}/sell/",
            {"quantity": 40, "sell_price": 600, "sold_date": "2026-12-24", "notes": "Booked partial"},
            format="json",
        )
        assert partial_resp.status_code == 201
        assert partial_resp.data["holding_deleted"] is False
        assert partial_resp.data["remaining_holding"]["quantity"] == 60
        tx1 = partial_resp.data["transaction"]
        assert tx1["symbol"] == "NABIL"
        assert tx1["quantity"] == 40
        assert float(tx1["gross_amount"]) == 24000.0
        assert float(tx1["cost_basis"]) == 20000.0
        assert float(tx1["dp_charge"]) == 25.0
        assert float(tx1["cgt"]) > 0
        assert float(tx1["realized_pnl"]) > 0

        # Full sell of remaining 60 kitta @ 450 (loss -> 0 CGT)
        full_resp = api_client.post(
            f"/api/v1/portfolio/{holding.id}/sell/",
            {"quantity": 60, "sell_price": 450, "sold_date": "2026-12-24"},
            format="json",
        )
        assert full_resp.status_code == 201
        assert full_resp.data["holding_deleted"] is True
        assert full_resp.data["remaining_holding"] is None
        assert float(full_resp.data["transaction"]["cgt"]) == 0.0
        assert float(full_resp.data["transaction"]["realized_pnl"]) < 0
        assert PortfolioHolding.objects.filter(pk=holding.id).count() == 0

        # Transactions list & summary
        tx_list = api_client.get("/api/v1/portfolio/transactions/")
        assert tx_list.status_code == 200
        assert len(tx_list.data["transactions"]) == 2
        assert tx_list.data["summary"]["trade_count"] == 2
        assert tx_list.data["summary"]["winning_trades"] == 1
        assert tx_list.data["summary"]["losing_trades"] == 1

        # Delete a transaction
        tx_id = tx_list.data["transactions"][0]["id"]
        del_resp = api_client.delete(f"/api/v1/portfolio/transactions/{tx_id}/")
        assert del_resp.status_code == 204
        assert PortfolioTransaction.objects.filter(user=user).count() == 1

    def test_pending_bonus_detection_and_credit_adjustment(self, api_client, user):
        from datetime import date, timedelta

        from apps.corporate_actions.models import Dividend
        from apps.securities.models import Security

        api_client.force_authenticate(user=user)
        sec = Security.objects.create(nepse_id=131, symbol="NABIL", company_name="Nabil Bank")
        book_close = date.today() - timedelta(days=10)
        agm = date.today() + timedelta(days=5)
        Dividend.objects.create(
            security=sec,
            fiscal_year="2082/83",
            bonus_shares=Decimal("20.00"),
            dividend_per_share=Decimal("5.00"),
            book_close_date=book_close,
            agm_date=agm,
            status=Dividend.Status.BOOK_CLOSED,
        )
        holding = PortfolioHolding.objects.create(
            user=user,
            symbol="NABIL",
            quantity=100,
            buy_price=Decimal("500.00"),
            bought_date=book_close - timedelta(days=30),
        )

        # Pending bonus should be detected with 20 kitta & estimated arrival
        pending_resp = api_client.get("/api/v1/portfolio/pending-bonuses/")
        assert pending_resp.status_code == 200
        items = pending_resp.data["pending_bonuses"]
        assert len(items) == 1
        assert items[0]["symbol"] == "NABIL"
        assert items[0]["pending_kitta"] == 20
        assert items[0]["stage"] == "book_closed"
        assert items[0]["estimated_arrival_date"] is not None
        assert float(items[0]["cdsc_new_wacc"]) == 433.33
        assert float(items[0]["true_cost_new_wacc"]) == 416.67

        # Apply bonus using CDSC Rs. 100 par value rule
        apply_resp = api_client.post(
            f"/api/v1/portfolio/{holding.id}/apply-corporate-action/",
            {
                "action_type": "BONUS",
                "bonus_percent": 20,
                "fiscal_year": "2082/83",
                "wacc_mode": "cdsc_100",
            },
            format="json",
        )
        assert apply_resp.status_code == 201
        assert apply_resp.data["updated_holding"]["quantity"] == 120
        assert float(apply_resp.data["updated_holding"]["buy_price"]) == 433.33

        # Once credited, it should no longer appear in pending bonuses
        pending_after = api_client.get("/api/v1/portfolio/pending-bonuses/")
        assert pending_after.status_code == 200
        assert pending_after.data["pending_bonuses"] == []

    def test_evaluate_alerts_task_skips_when_market_closed(self, monkeypatch):
        from apps.notifications import tasks

        monkeypatch.setattr(
            "apps.market.services.get_current_market_status",
            lambda: {"is_open": False, "status": "CLOSED", "detail": "Public Holiday"},
        )
        res = tasks.evaluate_alerts_task()
        assert res["market_closed"] is True
        assert res["evaluated"] == 0
        assert res["triggered"] == 0
