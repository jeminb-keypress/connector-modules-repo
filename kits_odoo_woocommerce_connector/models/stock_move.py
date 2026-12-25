# -*- coding: utf-8 -*-
import logging

from odoo import models

_logger = logging.getLogger(__name__)


class StockMove(models.Model):
    _inherit = 'stock.move'

    def _action_done(self, cancel_backorder=False):
        """After Odoo applies stock moves, enqueue targeted Woo inventory exports.

        Odoo remains the quantity source of truth. Imported Woo orders only confirm
        sale orders; they do not invent stock moves here. Deliveries, returns, and
        adjustments that change stock in a store's stock location trigger a targeted
        per-product export job. Imported Woo stock adjustments set
        ``kits_woo_skip_stock_export`` in context so they never trigger export loops.
        """
        moves = super()._action_done(cancel_backorder=cancel_backorder)
        if not self.env.context.get('kits_woo_skip_stock_export'):
            self._woo_schedule_inventory_export_for_moves(moves)
        return moves

    @staticmethod
    def _woo_move_touches_location(move, location):
        if not location:
            return False
        loc_path = location.parent_path or ''
        for candidate in (move.location_id, move.location_dest_id):
            if not candidate:
                continue
            if candidate == location:
                return True
            if loc_path and (candidate.parent_path or '').startswith(loc_path):
                return True
        return False

    def _woo_schedule_inventory_export_for_moves(self, moves):
        storable_moves = moves.filtered(lambda m: m.product_id and m.product_id.is_storable)
        if not storable_moves:
            return
        companies = storable_moves.mapped('product_id.company_id') | storable_moves.mapped('company_id')
        Instance = self.env['kits.woo.instance']
        domain = [
            ('platform_type', '=', 'woocommerce'),
            ('active', '=', True),
            ('woo_auto_export_stock', '=', True),
        ]
        if companies:
            domain.append(('company_id', 'in', companies.ids or [self.env.company.id]))
        for instance in Instance.search(domain):
            location = instance._woo_get_stock_location()
            if not location:
                continue
            store_moves = storable_moves.filtered(
                lambda m, loc=location, comp=instance.company_id: (
                    (not m.company_id or m.company_id == comp)
                    and (not m.product_id.company_id or m.product_id.company_id == comp)
                    and self._woo_move_touches_location(m, loc)
                )
            )
            company_products = store_moves.mapped('product_id')
            if not company_products:
                continue
            try:
                instance._woo_enqueue_inventory_export(
                    company_products,
                    reason='stock_move_done',
                )
            except Exception:  # noqa: BLE001
                _logger.exception(
                    'WooCommerce inventory enqueue failed for instance %s; other stores continue',
                    instance.id,
                )
