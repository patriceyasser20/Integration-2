"""Profound Connector dashboard - phase 1: a read-only view for Profound staff.

    from dashboard import register
    register(app)        # adds /dashboard to the Flask app; needs DASHBOARD_SECRET_KEY

Accounts are made from the Render Shell:  python -m dashboard.manage add name@profoundmarketing.com profound_admin
"""
from .app import create_app, register  # noqa: F401
