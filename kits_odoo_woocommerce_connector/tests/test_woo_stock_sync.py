# -*- coding: utf-8 -*-
"""Comprehensive tests for WooCommerce stock synchronization (Phase 3 & Bidirectional)."""
import base64
import hashlib
import hmac
import json
from unittest.mock import MagicMock, patch

from odoo import fields
from odoo.tests import HttpCase, tagged

from odoo.addons.kits_odoo_base_connector.services.exceptions import ConnectorAPIError

from .common import WooConnectorCommon


@tagged('post_install', '-at_install', 'kits_woo')
class TestWooStockSync(WooConnectorCommon):

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _create_storable_product(self, name, sku, *, qty=None, location=None):
        product = self.env['product.product'].create({
            'name': name,
            'default_code': sku,
            'type': 'consu',
            'is_storable': True,
            'list_price': 25.0,
        })
        if qty is not None:
            loc = location or self.instance._woo_get_stock_location()
            self._set_qty(product, qty, location=loc)
        return product

    def _set_qty(self, product, qty, *, location=None):
        loc = location or self.instance._woo_get_stock_location()
        quant = self.env['stock.quant'].sudo().with_context(
            inventory_mode=True, kits_woo_skip_stock_export=True,
        ).search([
            ('product_id', '=', product.id),
            ('location_id', '=', loc.id),
            ('lot_id', '=', False),
            ('package_id', '=', False),
            ('owner_id', '=', False),
        ], limit=1)
        if quant:
            quant.with_context(
                inventory_mode=True, kits_woo_skip_stock_export=True,
            ).write({'inventory_quantity': qty, 'inventory_quantity_set': True})
        else:
            quant = self.env['stock.quant'].sudo().with_context(
                inventory_mode=True, kits_woo_skip_stock_export=True,
            ).create({
                'product_id': product.id,
                'location_id': loc.id,
                'inventory_quantity': qty,
            })
        quant.with_context(kits_woo_skip_stock_export=True).action_apply_inventory()

    def _bind_simple(self, instance, product, woo_id, **variant_vals):
        instance._woo_bind('product.template', product.product_tmpl_id.id, str(woo_id))
        vbind = instance._woo_bind(
            'product.product', product.id, str(woo_id),
            external_data={'sku': product.default_code},
        )
        if variant_vals:
            vbind.write(variant_vals)
        return vbind

    def _create_variable_product(self, instance, parent_woo_id=800):
        attr = self.env['product.attribute'].create({'name': 'StockSize'})
        val_s = self.env['product.attribute.value'].create({
            'name': 'S', 'attribute_id': attr.id,
        })
        val_m = self.env['product.attribute.value'].create({
            'name': 'M', 'attribute_id': attr.id,
        })
        tmpl = self.env['product.template'].create({
            'name': 'Variable Shirt',
            'type': 'consu',
            'is_storable': True,
            'list_price': 30.0,
            'attribute_line_ids': [(0, 0, {
                'attribute_id': attr.id,
                'value_ids': [(6, 0, [val_s.id, val_m.id])],
            })],
        })
        v1, v2 = tmpl.product_variant_ids.sorted('id')
        v1.default_code = 'SHIRT-S'
        v2.default_code = 'SHIRT-M'
        instance._woo_bind('product.template', tmpl.id, str(parent_woo_id))
        b1 = instance._woo_bind(
            'product.product', v1.id, str(parent_woo_id + 1),
            external_data={'parent_id': parent_woo_id, 'sku': 'SHIRT-S'},
        )
        b2 = instance._woo_bind(
            'product.product', v2.id, str(parent_woo_id + 2),
            external_data={'parent_id': parent_woo_id, 'sku': 'SHIRT-M'},
        )
        return tmpl, v1, v2, b1, b2

    def _create_second_warehouse(self, name='Second WH', code='WH2'):
        return self.env['stock.warehouse'].create({
            'name': name,
            'code': code,
            'company_id': self.company.id,
        })

    def _create_second_store(self, warehouse, name='Store Two'):
        return self.env['kits.woo.instance'].create({
            'name': name,
            'platform_type': 'woocommerce',
            'company_id': self.company.id,
            'warehouse_id': warehouse.id,
            'base_url': 'https://store2.example.test',
            'woo_consumer_key': 'ck_2',
            'woo_consumer_secret': 'cs_2',
            'state': 'connected',
        })

    def _job(self, instance, job_type, payload=None):
        return instance.action_create_sync_job(
            job_type, name=f'Test {job_type}', payload=payload or {},
        )

    # ------------------------------------------------------------------
    # 1. Defaults & Safe Configuration
    # ------------------------------------------------------------------

    def test_01_store_stock_defaults(self):
        self.assertEqual(self.instance.woo_stock_field, 'free_qty')
        self.assertFalse(self.instance.woo_allow_negative_stock)
        self.assertFalse(self.instance.woo_auto_export_stock)
        self.assertFalse(self.instance.woo_auto_import_stock)
        self.assertTrue(self.instance.woo_validate_stock_adjustment)
        self.assertFalse(self.instance.woo_webhook_import_stock)
        self.assertEqual(
            self.instance._woo_get_stock_location(),
            self.instance._woo_get_warehouse().lot_stock_id,
        )

    # ------------------------------------------------------------------
    # 2. Export: free_qty vs qty_available, reserved stock, rules, opt-out
    # ------------------------------------------------------------------

    def test_02_export_free_qty_vs_qty_available_with_reserved_stock(self):
        product = self._create_storable_product('Reserved Item', 'RES-1', qty=10.0)
        self._bind_simple(self.instance, product, 501)
        # Reserve 3 units directly on the quant
        loc = self.instance._woo_get_stock_location()
        quant = self.env['stock.quant'].sudo().search([
            ('product_id', '=', product.id),
            ('location_id', '=', loc.id),
        ], limit=1)
        quant.sudo().write({'reserved_quantity': 3.0})

        api = MagicMock()
        api.update_product.return_value = {'id': 501}

        # Default free_qty -> 10 - 3 = 7
        self.instance.woo_stock_field = 'free_qty'
        with self._patch_api(api):
            self.instance._woo_export_inventory(job=self._job(
                self.instance, 'woo_export_inventory', {'full': True},
            ))
        body = api.update_product.call_args[0][1]
        self.assertEqual(body['stock_quantity'], 7)
        self.assertEqual(body['stock_status'], 'instock')

        # Switch to qty_available -> 10
        api.update_product.reset_mock()
        self.instance.woo_stock_field = 'qty_available'
        with self._patch_api(api):
            self.instance._woo_export_inventory(job=self._job(
                self.instance, 'woo_export_inventory', {'full': True},
            ))
        body = api.update_product.call_args[0][1]
        self.assertEqual(body['stock_quantity'], 10)

    def test_03_export_preserves_legacy_manage_stock_false_and_honors_skip_and_non_storable(self):
        storable = self._create_storable_product('Legacy Bound', 'LEG-1', qty=8.0)
        # Legacy binding has manage_stock=False by default — MUST still export!
        v_legacy = self._bind_simple(self.instance, storable, 502, manage_stock=False)
        self.assertFalse(v_legacy.manage_stock)
        self.assertFalse(v_legacy.skip_stock_sync)

        skipped_prod = self._create_storable_product('Opted Out', 'OPT-1', qty=9.0)
        self._bind_simple(self.instance, skipped_prod, 503, skip_stock_sync=True)

        service = self.env['product.product'].create({
            'name': 'Install Service',
            'default_code': 'SRV-1',
            'type': 'service',
            'list_price': 50.0,
        })
        self._bind_simple(self.instance, service, 504)

        api = MagicMock()
        api.update_product.return_value = {'id': 502}
        with self._patch_api(api):
            summary = self.instance._woo_export_inventory(job=self._job(
                self.instance, 'woo_export_inventory', {'full': True},
            ))

        self.assertIn('updated=1', summary)
        self.assertIn('skipped=2', summary)
        api.update_product.assert_called_once()
        self.assertEqual(api.update_product.call_args[0][0], 502)
        self.assertEqual(api.update_product.call_args[0][1]['stock_quantity'], 8)

    def test_04_export_zero_and_negative_clamping_and_qty_rules(self):
        p_neg = self._create_storable_product('Negative Prod', 'NEG-1', qty=-5.0)
        b_neg = self._bind_simple(self.instance, p_neg, 505)
        p_pct = self._create_storable_product('Percent Prod', 'PCT-1', qty=20.0)
        self._bind_simple(
            self.instance, p_pct, 506,
            qty_sync_rule='percentage', qty_sync_value=50.0,
        )
        p_fix = self._create_storable_product('Fixed Prod', 'FIX-1', qty=20.0)
        self._bind_simple(
            self.instance, p_fix, 507,
            qty_sync_rule='fixed', qty_sync_value=0.0,
        )

        api = MagicMock()
        api.update_product.return_value = {}
        self.instance.woo_allow_negative_stock = False
        with self._patch_api(api):
            self.instance._woo_export_inventory(job=self._job(
                self.instance, 'woo_export_inventory', {'full': True},
            ))

        calls = {call[0][0]: call[0][1] for call in api.update_product.call_args_list}
        self.assertEqual(calls[505]['stock_quantity'], 0)
        self.assertEqual(calls[505]['stock_status'], 'outofstock')
        self.assertEqual(calls[506]['stock_quantity'], 10)
        self.assertEqual(calls[506]['stock_status'], 'instock')
        self.assertEqual(calls[507]['stock_quantity'], 0)
        self.assertEqual(calls[507]['stock_status'], 'outofstock')

        # With allow_negative_stock enabled, negative quantity passes through
        api.update_product.reset_mock()
        self.instance.woo_allow_negative_stock = True
        with self._patch_api(api):
            self.instance._woo_export_inventory(job=self._job(
                self.instance, 'woo_export_inventory', {'product_ids': [p_neg.id]},
            ))
        self.assertEqual(api.update_product.call_args[0][1]['stock_quantity'], -5)
        self.assertEqual(b_neg.external_data.get('last_stock_qty'), -5)

    # ------------------------------------------------------------------
    # 3. Import: Reconcile (NOT add), Idempotency, Auto-Apply vs Draft
    # ------------------------------------------------------------------

    def test_05_import_reconciles_exact_quantity_and_skips_unchanged(self):
        loc = self.instance._woo_get_stock_location()
        product = self._create_storable_product('Reconcile Item', 'REC-1', qty=10.0, location=loc)
        self._bind_simple(self.instance, product, 601)

        api = MagicMock()
        api.get_products.return_value = iter([
            {'id': 601, 'type': 'simple', 'manage_stock': True, 'stock_quantity': 15},
        ])
        moves_before = self.env['stock.move'].search_count([('product_id', '=', product.id)])

        with self._patch_api(api):
            summary1 = self.instance._woo_import_inventory(job=self._job(
                self.instance, 'woo_import_inventory',
            ))
        self.assertIn('updated=1', summary1)
        self.assertIn('skipped=0', summary1)
        # Reconciled to 15 (NOT 10 + 15 = 25!)
        self.assertEqual(product.with_context(location=loc.id).qty_available, 15.0)
        moves_after_first = self.env['stock.move'].search_count([('product_id', '=', product.id)])
        self.assertEqual(moves_after_first, moves_before + 1)

        # Repeated import with unchanged quantity 15 -> zero duplicate adjustments!
        api.get_products.return_value = iter([
            {'id': 601, 'type': 'simple', 'manage_stock': True, 'stock_quantity': 15},
        ])
        with self._patch_api(api):
            summary2 = self.instance._woo_import_inventory(job=self._job(
                self.instance, 'woo_import_inventory',
            ))
        self.assertIn('updated=0', summary2)
        self.assertIn('skipped=1', summary2)
        self.assertEqual(product.with_context(location=loc.id).qty_available, 15.0)
        moves_after_second = self.env['stock.move'].search_count([('product_id', '=', product.id)])
        self.assertEqual(moves_after_second, moves_after_first)

        # Decreasing quantity to 0 also reconciles cleanly
        api.get_products.return_value = iter([
            {'id': 601, 'type': 'simple', 'manage_stock': True, 'stock_quantity': 0},
        ])
        with self._patch_api(api):
            summary3 = self.instance._woo_import_inventory(job=self._job(
                self.instance, 'woo_import_inventory',
            ))
        self.assertIn('updated=1', summary3)
        self.assertEqual(product.with_context(location=loc.id).qty_available, 0.0)

    def test_06_import_draft_mode_leaves_pending_quant_and_avoids_duplicates(self):
        loc = self.instance._woo_get_stock_location()
        product = self._create_storable_product('Draft Item', 'DRF-1', qty=4.0, location=loc)
        self._bind_simple(self.instance, product, 602)
        self.instance.woo_validate_stock_adjustment = False

        api = MagicMock()
        api.get_products.return_value = iter([
            {'id': 602, 'type': 'simple', 'manage_stock': True, 'stock_quantity': 12},
        ])
        with self._patch_api(api):
            summary1 = self.instance._woo_import_inventory(job=self._job(
                self.instance, 'woo_import_inventory',
            ))
        self.assertIn('updated=1', summary1)
        # Actual on-hand stays 4 until manually applied
        self.assertEqual(product.with_context(location=loc.id).qty_available, 4.0)
        quant = self.env['stock.quant'].sudo().search([
            ('product_id', '=', product.id),
            ('location_id', '=', loc.id),
        ], limit=1)
        self.assertTrue(quant.inventory_quantity_set)
        self.assertEqual(quant.inventory_quantity, 12.0)

        # Repeat import in draft mode with same target -> skipped, no redundant write
        api.get_products.return_value = iter([
            {'id': 602, 'type': 'simple', 'manage_stock': True, 'stock_quantity': 12},
        ])
        with self._patch_api(api):
            summary2 = self.instance._woo_import_inventory(job=self._job(
                self.instance, 'woo_import_inventory',
            ))
        self.assertIn('updated=0', summary2)
        self.assertIn('skipped=1', summary2)

    def test_07_import_skips_unmanaged_null_and_negative_clamped(self):
        loc = self.instance._woo_get_stock_location()
        p_unmanaged = self._create_storable_product('Unmanaged', 'UNM-1', qty=5.0, location=loc)
        self._bind_simple(self.instance, p_unmanaged, 603)
        p_null = self._create_storable_product('Null Qty', 'NUL-1', qty=6.0, location=loc)
        self._bind_simple(self.instance, p_null, 604)
        p_neg = self._create_storable_product('Neg Remote', 'NR-1', qty=3.0, location=loc)
        self._bind_simple(self.instance, p_neg, 605)

        api = MagicMock()
        api.get_products.return_value = iter([
            {'id': 603, 'type': 'simple', 'manage_stock': False, 'stock_quantity': 99},
            {'id': 604, 'type': 'simple', 'manage_stock': True, 'stock_quantity': None},
            {'id': 605, 'type': 'simple', 'manage_stock': True, 'stock_quantity': -4},
        ])
        with self._patch_api(api):
            summary = self.instance._woo_import_inventory(job=self._job(
                self.instance, 'woo_import_inventory',
            ))
        self.assertIn('updated=1', summary)
        self.assertIn('skipped=2', summary)
        self.assertEqual(p_unmanaged.with_context(location=loc.id).qty_available, 5.0)
        self.assertEqual(p_null.with_context(location=loc.id).qty_available, 6.0)
        # Clamped to 0 when woo_allow_negative_stock=False
        self.assertEqual(p_neg.with_context(location=loc.id).qty_available, 0.0)

    # ------------------------------------------------------------------
    # 4. Loop Prevention & Auto-Export on Stock Moves
    # ------------------------------------------------------------------

    def test_08_import_does_not_trigger_stock_export_loop(self):
        self.instance.woo_auto_export_stock = True
        loc = self.instance._woo_get_stock_location()
        product = self._create_storable_product('Loop Safe', 'LOOP-1', qty=2.0, location=loc)
        self._bind_simple(self.instance, product, 610)

        # Clear any existing export jobs
        self.env['kits.connector.sync.job'].search([
            ('instance_id', '=', self.instance._kits_instance_ref()),
            ('job_type', '=', 'woo_export_inventory'),
        ]).unlink()

        api = MagicMock()
        api.get_products.return_value = iter([
            {'id': 610, 'type': 'simple', 'manage_stock': True, 'stock_quantity': 9},
        ])
        with self._patch_api(api):
            self.instance._woo_import_inventory(job=self._job(
                self.instance, 'woo_import_inventory',
            ))

        self.assertEqual(product.with_context(location=loc.id).qty_available, 9.0)
        export_jobs = self.env['kits.connector.sync.job'].search([
            ('instance_id', '=', self.instance._kits_instance_ref()),
            ('job_type', '=', 'woo_export_inventory'),
        ])
        self.assertFalse(export_jobs, 'Stock import must NOT enqueue an export job loop')

    # ------------------------------------------------------------------
    # 5. Warehouse / Location Mapping & Multi-Store Isolation
    # ------------------------------------------------------------------

    def test_09_warehouse_and_multi_store_isolation(self):
        wh1 = self.instance._woo_get_warehouse()
        wh2 = self._create_second_warehouse('Store2 WH', 'S2WH')
        store2 = self._create_second_store(wh2, name='Woo Store 2')

        # Custom sub-location on Store 1
        sub_loc = self.env['stock.location'].create({
            'name': 'Store1 Dedicated Shelf',
            'usage': 'internal',
            'location_id': wh1.lot_stock_id.id,
            'company_id': self.company.id,
        })
        self.instance.woo_stock_location_id = sub_loc.id
        self.instance.woo_auto_export_stock = True
        store2.woo_auto_export_stock = True

        product = self._create_storable_product('Multi Store Item', 'MS-1')
        self._set_qty(product, 11.0, location=sub_loc)
        self._set_qty(product, 27.0, location=wh2.lot_stock_id)
        self._bind_simple(self.instance, product, 701)
        self._bind_simple(store2, product, 702)

        # Export Store 1 -> sends 11 (from sub_loc), NOT 11 + 27 = 38
        api1 = MagicMock()
        api1.update_product.return_value = {'id': 701}
        with self._patch_api(api1):
            self.instance._woo_export_inventory(job=self._job(
                self.instance, 'woo_export_inventory', {'full': True},
            ))
        self.assertEqual(api1.update_product.call_args[0][1]['stock_quantity'], 11)

        # Export Store 2 -> sends 27 (from wh2.lot_stock_id)
        api2 = MagicMock()
        api2.update_product.return_value = {'id': 702}
        with self._patch_api(api2):
            store2._woo_export_inventory(job=self._job(
                store2, 'woo_export_inventory', {'full': True},
            ))
        self.assertEqual(api2.update_product.call_args[0][1]['stock_quantity'], 27)

        # Clear export jobs, then apply a real stock move ONLY in Warehouse 2
        self.env['kits.connector.sync.job'].search([
            ('job_type', '=', 'woo_export_inventory'),
        ]).unlink()

        supplier_loc = self.env.ref('stock.stock_location_suppliers')
        move_wh2 = self.env['stock.move'].create({
            'product_id': product.id,
            'product_uom_qty': 3.0,
            'location_id': supplier_loc.id,
            'location_dest_id': wh2.lot_stock_id.id,
            'company_id': self.company.id,
        })
        move_wh2._action_confirm()
        move_wh2.quantity = 3.0
        move_wh2.picked = True
        move_wh2._action_done()

        store1_jobs = self.env['kits.connector.sync.job'].search([
            ('instance_id', '=', self.instance._kits_instance_ref()),
            ('job_type', '=', 'woo_export_inventory'),
        ])
        store2_jobs = self.env['kits.connector.sync.job'].search([
            ('instance_id', '=', store2._kits_instance_ref()),
            ('job_type', '=', 'woo_export_inventory'),
        ])
        self.assertFalse(store1_jobs, 'Move in WH2 must not enqueue export for Store 1')
        self.assertEqual(len(store2_jobs), 1, 'Move in WH2 must enqueue export for Store 2')

        # Import stock into Store 2 must NOT alter Store 1's location quantity
        api2_import = MagicMock()
        api2_import.get_products.return_value = iter([
            {'id': 702, 'type': 'simple', 'manage_stock': True, 'stock_quantity': 40},
        ])
        with self._patch_api(api2_import):
            store2._woo_import_inventory(job=self._job(store2, 'woo_import_inventory'))
        self.assertEqual(product.with_context(location=wh2.lot_stock_id.id).qty_available, 40.0)
        self.assertEqual(product.with_context(location=sub_loc.id).qty_available, 11.0)

    # ------------------------------------------------------------------
    # 6. Variable Products & Variations (Export + Import)
    # ------------------------------------------------------------------

    def test_10_variable_product_variations_export_and_import(self):
        loc = self.instance._woo_get_stock_location()
        _tmpl, v1, v2, _b1, _b2 = self._create_variable_product(self.instance, parent_woo_id=800)
        self._set_qty(v1, 6.0, location=loc)
        self._set_qty(v2, 0.0, location=loc)

        # Export variations
        api = MagicMock()
        api.update_variation.return_value = {}
        with self._patch_api(api):
            summary = self.instance._woo_export_inventory(job=self._job(
                self.instance, 'woo_export_inventory', {'full': True},
            ))
        self.assertIn('updated=2', summary)
        self.assertEqual(api.update_variation.call_count, 2)
        sent = {
            (call[0][0], call[0][1]): call[0][2]
            for call in api.update_variation.call_args_list
        }
        self.assertEqual(sent[(800, 801)]['stock_quantity'], 6)
        self.assertEqual(sent[(800, 801)]['stock_status'], 'instock')
        self.assertEqual(sent[(800, 802)]['stock_quantity'], 0)
        self.assertEqual(sent[(800, 802)]['stock_status'], 'outofstock')

        # Import variations
        api.get_products.return_value = iter([
            {'id': 800, 'type': 'variable', 'manage_stock': False, 'stock_quantity': None},
        ])
        api.get_variations.return_value = iter([
            {'id': 801, 'manage_stock': True, 'stock_quantity': 14},
            {'id': 802, 'manage_stock': True, 'stock_quantity': 3},
        ])
        with self._patch_api(api):
            imp_summary = self.instance._woo_import_inventory(job=self._job(
                self.instance, 'woo_import_inventory',
            ))
        self.assertIn('updated=2', imp_summary)
        self.assertEqual(v1.with_context(location=loc.id).qty_available, 14.0)
        self.assertEqual(v2.with_context(location=loc.id).qty_available, 3.0)

    # ------------------------------------------------------------------
    # 7. Partial API Failures, 404 Soft-Delete, & Retries
    # ------------------------------------------------------------------

    def test_11_partial_api_failures_and_retry_safety(self):
        loc = self.instance._woo_get_stock_location()
        p_ok = self._create_storable_product('Good Prod', 'GOOD-1', qty=5.0, location=loc)
        p_err = self._create_storable_product('Fail Prod', 'FAIL-1', qty=7.0, location=loc)
        b_ok = self._bind_simple(self.instance, p_ok, 901)
        b_err = self._bind_simple(self.instance, p_err, 902)

        def _fake_update(woo_id, payload):
            if woo_id == 902:
                raise ConnectorAPIError('temporary 503', status_code=503)
            return {'id': woo_id}

        api = MagicMock()
        api.update_product.side_effect = _fake_update
        with self._patch_api(api):
            summary = self.instance._woo_export_inventory(job=self._job(
                self.instance, 'woo_export_inventory', {'full': True},
            ))
        self.assertIn('updated=1', summary)
        self.assertIn('failed=1', summary)
        self.assertEqual(b_ok.sync_state, 'synced')
        self.assertEqual(b_err.sync_state, 'error')

        # Partial failure on import: one product fails fetch, sibling still succeeds
        def _fake_get(woo_id):
            if woo_id == 902:
                raise ConnectorAPIError('boom', status_code=500)
            return {'id': 901, 'type': 'simple', 'manage_stock': True, 'stock_quantity': 22}

        api.get_product.side_effect = _fake_get
        with self._patch_api(api):
            imp = self.instance._woo_import_inventory(job=self._job(
                self.instance, 'woo_import_inventory', {'woo_ids': [901, 902]},
            ))
        self.assertIn('updated=1', imp)
        self.assertIn('failed=1', imp)
        self.assertEqual(p_ok.with_context(location=loc.id).qty_available, 22.0)
        self.assertEqual(p_err.with_context(location=loc.id).qty_available, 7.0)

    # ------------------------------------------------------------------
    # 8. Webhooks (Default Disabled vs Opt-In Enabled) & Cron Scheduling
    # ------------------------------------------------------------------

    def test_12_webhook_stock_disabled_by_default_and_opt_in_idempotent(self):
        loc = self.instance._woo_get_stock_location()
        product = self._create_storable_product('Webhook Item', 'WHK-1', qty=10.0, location=loc)
        self._bind_simple(self.instance, product, 950)
        self.instance.woo_auto_export_stock = True

        api = MagicMock()
        api.get_variations.return_value = iter([])
        api.get_product.return_value = {
            'id': 950, 'name': 'Webhook Item', 'type': 'simple', 'status': 'publish',
            'manage_stock': True, 'stock_quantity': 33,
        }

        # Default woo_webhook_import_stock=False -> stock untouched
        self.assertFalse(self.instance.woo_webhook_import_stock)
        job1 = self._job(self.instance, 'woo_webhook_product', {
            'topic': 'product.updated',
            'woo_id': 950,
            'delivery_id': 'del-1',
            'product': {
                'id': 950, 'name': 'Webhook Item', 'type': 'simple', 'status': 'publish',
                'manage_stock': True, 'stock_quantity': 33,
            },
        })
        with self._patch_api(api):
            self.instance._woo_process_product_webhook(job=job1)
        self.assertEqual(product.with_context(location=loc.id).qty_available, 10.0)
        api.get_product.assert_not_called()

        # Opt-in woo_webhook_import_stock=True -> fetches latest & reconciles to 33
        self.instance.woo_webhook_import_stock = True
        self.env['kits.connector.sync.job'].search([
            ('instance_id', '=', self.instance._kits_instance_ref()),
            ('job_type', '=', 'woo_export_inventory'),
        ]).unlink()
        moves_before = self.env['stock.move'].search_count([('product_id', '=', product.id)])

        job2 = self._job(self.instance, 'woo_webhook_product', {
            'topic': 'product.updated',
            'woo_id': 950,
            'delivery_id': 'del-2',
            'product': {
                'id': 950, 'name': 'Webhook Item', 'type': 'simple', 'status': 'publish',
                'manage_stock': True, 'stock_quantity': 33,
            },
        })
        with self._patch_api(api):
            self.instance._woo_process_product_webhook(job=job2)
        api.get_product.assert_called_once_with(950)
        self.assertEqual(product.with_context(location=loc.id).qty_available, 33.0)
        moves_after = self.env['stock.move'].search_count([('product_id', '=', product.id)])
        self.assertEqual(moves_after, moves_before + 1)

        # Duplicate webhook with same stock_quantity=33 -> zero duplicate adjustment
        job3 = self._job(self.instance, 'woo_webhook_product', {
            'topic': 'product.updated',
            'woo_id': 950,
            'delivery_id': 'del-3',
            'product': {
                'id': 950, 'name': 'Webhook Item', 'type': 'simple', 'status': 'publish',
                'manage_stock': True, 'stock_quantity': 33,
            },
        })
        with self._patch_api(api):
            self.instance._woo_process_product_webhook(job=job3)
        self.assertEqual(
            self.env['stock.move'].search_count([('product_id', '=', product.id)]),
            moves_after,
        )
        # No stock export loop triggered
        self.assertFalse(self.env['kits.connector.sync.job'].search([
            ('instance_id', '=', self.instance._kits_instance_ref()),
            ('job_type', '=', 'woo_export_inventory'),
        ]))

    def test_13_cron_auto_import_stock_respects_flag_and_deduplicates(self):
        Job = self.env['kits.connector.sync.job']
        Job.search([
            ('instance_id', '=', self.instance._kits_instance_ref()),
            ('job_type', '=', 'woo_import_inventory'),
        ]).unlink()

        # Disabled by default -> cron creates nothing
        self.assertFalse(self.instance.woo_auto_import_stock)
        self.env['kits.woo.instance']._cron_woo_schedule_jobs()
        self.assertEqual(Job.search_count([
            ('instance_id', '=', self.instance._kits_instance_ref()),
            ('job_type', '=', 'woo_import_inventory'),
        ]), 0)

        # Enabled -> cron creates exactly one job and deduplicates on second run
        self.instance.woo_auto_import_stock = True
        self.env['kits.woo.instance']._cron_woo_schedule_jobs()
        self.env['kits.woo.instance']._cron_woo_schedule_jobs()
        self.assertEqual(Job.search_count([
            ('instance_id', '=', self.instance._kits_instance_ref()),
            ('job_type', '=', 'woo_import_inventory'),
            ('state', 'in', ('pending', 'running')),
        ]), 1)

    def test_14_ordinary_product_import_and_export_do_not_overwrite_stock(self):
        loc = self.instance._woo_get_stock_location()
        product = self._create_storable_product('Product Sync Only', 'PSO-1', qty=18.0, location=loc)
        self._bind_simple(self.instance, product, 960)

        # Ordinary product export payload must NOT contain stock_quantity
        payload = self.instance._woo_build_product_export_payload(
            product.product_tmpl_id, update_groups={'basic_details', 'price', 'inventory'},
        )
        self.assertNotIn('stock_quantity', payload)

        # Ordinary product import waiting row must NOT change Odoo stock
        row = self.env['kits.woo.product.waiting']._enqueue(
            self.instance,
            external_id=960,
            payload={
                'id': 960,
                'name': 'Product Sync Only Updated',
                'type': 'simple',
                'sku': 'PSO-1',
                'regular_price': '29.00',
                'manage_stock': True,
                'stock_quantity': 999,
            },
            source='bulk_import',
            trigger_batch=False,
        )
        self.env['kits.woo.product.waiting']._process_pending_for_instance(self.instance)
        self.assertEqual(row.state, 'done')
        self.assertEqual(product.with_context(location=loc.id).qty_available, 18.0)

    def test_15_stock_from_filter_is_location_isolated(self):
        wh2 = self._create_second_warehouse('Filter WH2', 'FWH2')
        loc1 = self.instance._woo_get_stock_location()
        product = self._create_storable_product('Loc Filter Prod', 'LFP-1')
        self._bind_simple(self.instance, product, 970)
        cutoff = fields.Datetime.now()

        # Move ONLY in WH2 (not Store 1's location!)
        supplier_loc = self.env.ref('stock.stock_location_suppliers')
        move_wh2 = self.env['stock.move'].create({
            'product_id': product.id,
            'product_uom_qty': 4.0,
            'location_id': supplier_loc.id,
            'location_dest_id': wh2.lot_stock_id.id,
            'company_id': self.company.id,
        })
        move_wh2._action_confirm()
        move_wh2.quantity = 4.0
        move_wh2.picked = True
        move_wh2._action_done()

        api = MagicMock()
        api.update_product.return_value = {'id': 970}
        with self._patch_api(api):
            summary = self.instance._woo_export_inventory(job=self._job(
                self.instance, 'woo_export_inventory',
                {'stock_from': fields.Datetime.to_string(cutoff)},
            ))
        self.assertIn('updated=0', summary)
        api.update_product.assert_not_called()

        # Now apply a move in Store 1's location -> stock_from finds it
        move_wh1 = self.env['stock.move'].create({
            'product_id': product.id,
            'product_uom_qty': 6.0,
            'location_id': supplier_loc.id,
            'location_dest_id': loc1.id,
            'company_id': self.company.id,
        })
        move_wh1._action_confirm()
        move_wh1.quantity = 6.0
        move_wh1.picked = True
        move_wh1._action_done()

        with self._patch_api(api):
            summary2 = self.instance._woo_export_inventory(job=self._job(
                self.instance, 'woo_export_inventory',
                {'stock_from': fields.Datetime.to_string(cutoff)},
            ))
        self.assertIn('updated=1', summary2)
        self.assertEqual(api.update_product.call_args[0][1]['stock_quantity'], 6)

    # ------------------------------------------------------------------
    # 9. Bidirectional Real-Time Webhook Stock Sync & Loop Prevention
    # ------------------------------------------------------------------

    def test_16_webhook_variable_product_integer_ids_and_standalone_variation(self):
        loc = self.instance._woo_get_stock_location()
        _tmpl, v1, v2, _b1, _b2 = self._create_variable_product(self.instance, parent_woo_id=850)
        self._set_qty(v1, 5.0, location=loc)
        self._set_qty(v2, 2.0, location=loc)
        self.instance.woo_auto_export_stock = True
        self.instance.woo_webhook_import_stock = True
        self.env['kits.connector.sync.job'].search([
            ('instance_id', '=', self.instance._kits_instance_ref()),
            ('job_type', '=', 'woo_export_inventory'),
        ]).unlink()

        # Real WooCommerce variable product webhook sends integer variation IDs [851, 852]
        api = MagicMock()
        api.get_variations.return_value = iter([
            {'id': 851, 'manage_stock': True, 'stock_quantity': 19},
            {'id': 852, 'manage_stock': True, 'stock_quantity': 7},
        ])
        parent_job = self._job(self.instance, 'woo_webhook_product', {
            'topic': 'product.updated',
            'woo_id': 850,
            'delivery_id': 'var-parent-1',
            'product': {
                'id': 850,
                'name': 'Variable Shirt',
                'type': 'variable',
                'status': 'publish',
                'attributes': [{'name': 'StockSize', 'variation': True, 'options': ['S', 'M']}],
                'variations': [851, 852],
            },
        })
        with self._patch_api(api):
            summary = self.instance._woo_process_product_webhook(job=parent_job)

        # Single API variation fetch reused for both stock reconciliation and waiting queue
        api.get_variations.assert_called_once_with(850)
        self.assertIn('updated=2', summary)
        self.assertEqual(v1.with_context(location=loc.id).qty_available, 19.0)
        self.assertEqual(v2.with_context(location=loc.id).qty_available, 7.0)
        self.assertFalse(self.env['kits.connector.sync.job'].search([
            ('instance_id', '=', self.instance._kits_instance_ref()),
            ('job_type', '=', 'woo_export_inventory'),
        ]))

        # Standalone variation product.updated webhook updates only that variation
        # and does not enqueue a standalone variation onto kits.woo.product.waiting
        api.get_variation.return_value = {
            'id': 851, 'parent_id': 850, 'manage_stock': True, 'stock_quantity': 11,
        }
        waiting_before = self.env['kits.woo.product.waiting'].search_count([
            ('instance_id', '=', self.instance.id),
            ('external_id', '=', '851'),
        ])
        var_job = self._job(self.instance, 'woo_webhook_product', {
            'topic': 'product.updated',
            'woo_id': 851,
            'delivery_id': 'var-single-1',
            'product': {
                'id': 851,
                'type': 'variation',
                'parent_id': 850,
                'manage_stock': True,
                'stock_quantity': 11,
            },
        })
        with self._patch_api(api):
            var_summary = self.instance._woo_process_product_webhook(job=var_job)

        api.get_variation.assert_called_once_with(850, 851)
        self.assertIn('updated=1', var_summary)
        self.assertEqual(v1.with_context(location=loc.id).qty_available, 11.0)
        self.assertEqual(v2.with_context(location=loc.id).qty_available, 7.0)
        self.assertEqual(
            self.env['kits.woo.product.waiting'].search_count([
                ('instance_id', '=', self.instance.id),
                ('external_id', '=', '851'),
            ]),
            waiting_before,
        )

    def test_17_webhook_fetches_latest_stock_ignoring_stale_payload_qty(self):
        loc = self.instance._woo_get_stock_location()
        product = self._create_storable_product('Delayed Hook Item', 'DLY-1', qty=10.0, location=loc)
        self._bind_simple(self.instance, product, 951)
        self.instance.woo_webhook_import_stock = True

        # Webhook body carries older quantity 50, but live Woo API has current quantity 14
        api = MagicMock()
        api.get_product.return_value = {
            'id': 951, 'type': 'simple', 'manage_stock': True, 'stock_quantity': 14,
            'date_modified_gmt': '2026-12-25T12:05:00',
        }
        job = self._job(self.instance, 'woo_webhook_product', {
            'topic': 'product.updated',
            'woo_id': 951,
            'delivery_id': 'del-delayed-1',
            'product': {
                'id': 951, 'name': 'Delayed Hook Item', 'type': 'simple', 'status': 'publish',
                'manage_stock': True, 'stock_quantity': 50,
            },
        })
        with self._patch_api(api):
            self.instance._woo_process_product_webhook(job=job)
        api.get_product.assert_called_once_with(951)
        self.assertEqual(product.with_context(location=loc.id).qty_available, 14.0)

    def test_18_odoo_export_echo_loop_prevention_and_genuine_woo_change(self):
        loc = self.instance._woo_get_stock_location()
        product = self._create_storable_product('Echo Safe Item', 'ECHO-1', qty=10.0, location=loc)
        vbind = self._bind_simple(self.instance, product, 952)
        # Reserve 3 units -> free_qty = 7 while qty_available = 10
        quant = self.env['stock.quant'].sudo().search([
            ('product_id', '=', product.id),
            ('location_id', '=', loc.id),
        ], limit=1)
        quant.sudo().write({'reserved_quantity': 3.0})

        self.instance.woo_stock_field = 'free_qty'
        self.instance.woo_auto_export_stock = True
        self.instance.woo_webhook_import_stock = True

        # 1) Odoo stock move triggers existing woo_export_inventory sync operation
        self.env['kits.connector.sync.job'].search([
            ('instance_id', '=', self.instance._kits_instance_ref()),
            ('job_type', '=', 'woo_export_inventory'),
        ]).unlink()
        supplier_loc = self.env.ref('stock.stock_location_suppliers')
        move = self.env['stock.move'].create({
            'product_id': product.id,
            'product_uom_qty': 2.0,
            'location_id': supplier_loc.id,
            'location_dest_id': loc.id,
            'company_id': self.company.id,
        })
        move._action_confirm()
        move.quantity = 2.0
        move.picked = True
        move._action_done()
        # Now qty_available = 12, reserved = 3, free_qty = 9
        export_job = self.env['kits.connector.sync.job'].search([
            ('instance_id', '=', self.instance._kits_instance_ref()),
            ('job_type', '=', 'woo_export_inventory'),
            ('state', '=', 'pending'),
        ], limit=1)
        self.assertTrue(export_job, 'Odoo stock move must enqueue woo_export_inventory')

        # 2) Execute export -> sends 9, Woo returns date_modified_gmt='2026-12-25T11:00:05'
        api = MagicMock()
        api.update_product.return_value = {
            'id': 952, 'stock_quantity': 9, 'date_modified_gmt': '2026-12-25T11:00:05',
        }
        with self._patch_api(api):
            export_job._process_job()
        self.assertEqual(export_job.state, 'done')
        self.assertEqual(api.update_product.call_args[0][1]['stock_quantity'], 9)
        self.assertEqual(vbind.external_data.get('last_exported_stock_qty'), 9)
        self.assertEqual(
            vbind.external_data.get('last_exported_remote_modified'),
            '2026-12-25T11:00:05',
        )

        # 3) WooCommerce echoes product.updated for the exact export revision (qty=9)
        #    Must be suppressed so Odoo qty_available stays 12 (NOT corrupted to 9!)
        moves_before_echo = self.env['stock.move'].search_count([('product_id', '=', product.id)])
        api.get_product.return_value = {
            'id': 952, 'type': 'simple', 'manage_stock': True, 'stock_quantity': 9,
            'date_modified_gmt': '2026-12-25T11:00:05',
        }
        echo_job = self._job(self.instance, 'woo_webhook_product', {
            'topic': 'product.updated',
            'woo_id': 952,
            'delivery_id': 'echo-1',
            'product': {
                'id': 952, 'name': 'Echo Safe Item', 'type': 'simple', 'status': 'publish',
                'manage_stock': True, 'stock_quantity': 9,
                'date_modified_gmt': '2026-12-25T11:00:05',
            },
        })
        with self._patch_api(api):
            echo_summary = self.instance._woo_process_product_webhook(job=echo_job)
        self.assertIn('echo_skipped=1', echo_summary)
        self.assertEqual(product.with_context(location=loc.id).qty_available, 12.0)
        self.assertEqual(
            self.env['stock.move'].search_count([('product_id', '=', product.id)]),
            moves_before_echo,
        )

        # 4) Echo fallback window when Woo omits date_modified_gmt
        ext_no_mod = dict(vbind.external_data or {})
        ext_no_mod.pop('last_exported_remote_modified', None)
        vbind.write({'external_data': ext_no_mod})
        api.get_product.return_value = {
            'id': 952, 'type': 'simple', 'manage_stock': True, 'stock_quantity': 9,
        }
        echo_job2 = self._job(self.instance, 'woo_webhook_product', {
            'topic': 'product.updated',
            'woo_id': 952,
            'delivery_id': 'echo-2',
            'product': {
                'id': 952, 'name': 'Echo Safe Item', 'type': 'simple', 'status': 'publish',
                'manage_stock': True, 'stock_quantity': 9,
            },
        })
        with self._patch_api(api):
            echo_summary2 = self.instance._woo_process_product_webhook(job=echo_job2)
        self.assertIn('echo_skipped=1', echo_summary2)
        self.assertEqual(product.with_context(location=loc.id).qty_available, 12.0)

        # 5) Genuine WooCommerce stock change (qty=16, newer timestamp) DOES update Odoo
        #    and does NOT trigger a reverse export loop
        self.env['kits.connector.sync.job'].search([
            ('instance_id', '=', self.instance._kits_instance_ref()),
            ('job_type', '=', 'woo_export_inventory'),
        ]).unlink()
        api.get_product.return_value = {
            'id': 952, 'type': 'simple', 'manage_stock': True, 'stock_quantity': 16,
            'date_modified_gmt': '2026-12-25T11:00:25',
        }
        genuine_job = self._job(self.instance, 'woo_webhook_product', {
            'topic': 'product.updated',
            'woo_id': 952,
            'delivery_id': 'genuine-1',
            'product': {
                'id': 952, 'name': 'Echo Safe Item', 'type': 'simple', 'status': 'publish',
                'manage_stock': True, 'stock_quantity': 16,
                'date_modified_gmt': '2026-12-25T11:00:25',
            },
        })
        with self._patch_api(api):
            genuine_summary = self.instance._woo_process_product_webhook(job=genuine_job)
        self.assertIn('updated=1', genuine_summary)
        self.assertEqual(product.with_context(location=loc.id).qty_available, 16.0)
        self.assertNotIn('last_exported_stock_qty', vbind.external_data or {})
        self.assertFalse(self.env['kits.connector.sync.job'].search([
            ('instance_id', '=', self.instance._kits_instance_ref()),
            ('job_type', '=', 'woo_export_inventory'),
        ]))

        # 6) Subsequent Woo change back to 9 also applies cleanly (echo state was cleared)
        api.get_product.return_value = {
            'id': 952, 'type': 'simple', 'manage_stock': True, 'stock_quantity': 9,
            'date_modified_gmt': '2026-12-25T11:00:40',
        }
        back_job = self._job(self.instance, 'woo_webhook_product', {
            'topic': 'product.updated',
            'woo_id': 952,
            'delivery_id': 'genuine-2',
            'product': {
                'id': 952, 'name': 'Echo Safe Item', 'type': 'simple', 'status': 'publish',
                'manage_stock': True, 'stock_quantity': 9,
                'date_modified_gmt': '2026-12-25T11:00:40',
            },
        })
        with self._patch_api(api):
            self.instance._woo_process_product_webhook(job=back_job)
        self.assertEqual(product.with_context(location=loc.id).qty_available, 9.0)

    def test_19_webhook_missing_binding_and_multi_store_location_isolation(self):
        wh1 = self.instance._woo_get_warehouse()
        wh2 = self._create_second_warehouse('Hook WH2', 'HWH2')
        store2 = self._create_second_store(wh2, name='Hook Store 2')
        sub_loc = self.env['stock.location'].create({
            'name': 'Hook Store1 Shelf',
            'usage': 'internal',
            'location_id': wh1.lot_stock_id.id,
            'company_id': self.company.id,
        })
        self.instance.woo_stock_location_id = sub_loc.id
        self.instance.woo_webhook_import_stock = True
        store2.woo_webhook_import_stock = True

        product = self._create_storable_product('Hook Multi Store', 'HMS-1')
        self._set_qty(product, 11.0, location=sub_loc)
        self._set_qty(product, 27.0, location=wh2.lot_stock_id)
        self._bind_simple(self.instance, product, 953)
        self._bind_simple(store2, product, 954)

        # Missing binding (9999) makes zero stock API calls and does not touch stock
        api_unmapped = MagicMock()
        unmapped_job = self._job(self.instance, 'woo_webhook_product', {
            'topic': 'product.updated',
            'woo_id': 9999,
            'delivery_id': 'unmapped-1',
            'product': {
                'id': 9999, 'name': 'Unmapped Prod', 'type': 'simple', 'status': 'publish',
                'manage_stock': True, 'stock_quantity': 88,
            },
        })
        with self._patch_api(api_unmapped):
            self.instance._woo_process_product_webhook(job=unmapped_job)
        api_unmapped.get_product.assert_not_called()

        # Store 1 webhook updates ONLY Store 1's sub_loc (Store 2's WH2 stays 27)
        api1 = MagicMock()
        api1.get_product.return_value = {
            'id': 953, 'type': 'simple', 'manage_stock': True, 'stock_quantity': 19,
        }
        store1_job = self._job(self.instance, 'woo_webhook_product', {
            'topic': 'product.updated',
            'woo_id': 953,
            'delivery_id': 'store1-stock-1',
            'product': {
                'id': 953, 'name': 'Hook Multi Store', 'type': 'simple', 'status': 'publish',
                'manage_stock': True, 'stock_quantity': 19,
            },
        })
        with self._patch_api(api1):
            self.instance._woo_process_product_webhook(job=store1_job)
        self.assertEqual(product.with_context(location=sub_loc.id).qty_available, 19.0)
        self.assertEqual(product.with_context(location=wh2.lot_stock_id.id).qty_available, 27.0)

    def test_20_webhook_stock_api_failure_retries_and_404_skips(self):
        loc = self.instance._woo_get_stock_location()
        product = self._create_storable_product('Retry Hook Item', 'RTY-1', qty=6.0, location=loc)
        self._bind_simple(self.instance, product, 955)
        self.instance.woo_webhook_import_stock = True

        # Transient 503 error -> job fails attempt 1 and stays pending for retry
        api_fail = MagicMock()
        api_fail.get_product.side_effect = ConnectorAPIError('Service Unavailable', status_code=503)
        retry_job = self._job(self.instance, 'woo_webhook_product', {
            'topic': 'product.updated',
            'woo_id': 955,
            'delivery_id': 'retry-1',
            'product': {
                'id': 955, 'name': 'Retry Hook Item', 'type': 'simple', 'status': 'publish',
                'manage_stock': True, 'stock_quantity': 21,
            },
        })
        with self._patch_api(api_fail):
            ok = retry_job._process_job()
        self.assertFalse(ok)
        self.assertEqual(retry_job.state, 'pending')
        self.assertEqual(retry_job.attempt_count, 1)
        self.assertEqual(product.with_context(location=loc.id).qty_available, 6.0)

        # Retry succeeds when API recovers -> job done and stock reconciled to 21
        api_ok = MagicMock()
        api_ok.get_product.return_value = {
            'id': 955, 'type': 'simple', 'manage_stock': True, 'stock_quantity': 21,
        }
        with self._patch_api(api_ok):
            ok2 = retry_job._process_job()
        self.assertTrue(ok2)
        self.assertEqual(retry_job.state, 'done')
        self.assertEqual(product.with_context(location=loc.id).qty_available, 21.0)

        # 404 from remote Woo product -> skips cleanly without failing job
        api_404 = MagicMock()
        api_404.get_product.side_effect = ConnectorAPIError('Not Found', status_code=404)
        missing_job = self._job(self.instance, 'woo_webhook_product', {
            'topic': 'product.updated',
            'woo_id': 955,
            'delivery_id': 'missing-404',
            'product': {
                'id': 955, 'name': 'Retry Hook Item', 'type': 'simple', 'status': 'publish',
                'manage_stock': True, 'stock_quantity': 99,
            },
        })
        with self._patch_api(api_404):
            ok_404 = missing_job._process_job()
        self.assertTrue(ok_404)
        self.assertEqual(missing_job.state, 'done')
        self.assertEqual(product.with_context(location=loc.id).qty_available, 21.0)


@tagged('post_install', '-at_install', 'kits_woo')
class TestWooStockWebhookHttp(HttpCase):

    def setUp(self):
        super().setUp()
        self.company = self.env.company
        warehouse = self.env['stock.warehouse'].search(
            [('company_id', '=', self.company.id)], limit=1,
        )
        self.instance = self.env['kits.woo.instance'].create({
            'name': 'HTTP Stock Webhook Store',
            'platform_type': 'woocommerce',
            'company_id': self.company.id,
            'warehouse_id': warehouse.id,
            'base_url': 'https://woo-stock-http.test',
            'woo_consumer_key': 'ck_stock',
            'woo_consumer_secret': 'cs_stock',
            'woo_webhook_import_stock': True,
            'woo_auto_export_stock': True,
            'state': 'connected',
        })
        self.webhook = self.env['kits.woo.webhook'].create({
            'name': 'Stock Product Updated',
            'instance_id': self.instance.id,
            'topic': 'product.updated',
            'webhook_id': '8801',
            'delivery_url': f'https://odoo.test/kits_woo/webhook/{self.instance.id}/products',
            'secret': 'stock-http-secret',
            'status': 'active',
        })
        self.loc = self.instance._woo_get_stock_location()
        self.product = self.env['product.product'].create({
            'name': 'HTTP Stock Item',
            'default_code': 'HTTP-STK-1',
            'type': 'consu',
            'is_storable': True,
            'list_price': 15.0,
        })
        self.instance._woo_bind('product.template', self.product.product_tmpl_id.id, '9801')
        self.instance._woo_bind(
            'product.product', self.product.id, '9801',
            external_data={'sku': 'HTTP-STK-1'},
        )

    def _sign(self, body: bytes) -> str:
        digest = hmac.new(b'stock-http-secret', body, hashlib.sha256).digest()
        return base64.b64encode(digest).decode('ascii')

    def test_http_webhook_signature_duplicate_and_end_to_end_stock_update(self):
        url = f'/kits_woo/webhook/{self.instance.id}/products'
        payload = {
            'id': 9801,
            'name': 'HTTP Stock Item',
            'type': 'simple',
            'status': 'publish',
            'manage_stock': True,
            'stock_quantity': 24,
        }
        body = json.dumps(payload).encode()

        # 1) Invalid signature rejected with 401 and no job created
        bad_resp = self.url_open(
            url,
            data=body,
            headers={
                'Content-Type': 'application/json',
                'X-WC-Webhook-Signature': 'bad-signature',
                'X-WC-Webhook-Topic': 'product.updated',
                'X-WC-Webhook-ID': '8801',
                'X-WC-Webhook-Source': 'https://woo-stock-http.test',
                'X-WC-Webhook-Delivery-ID': 'stock-http-bad',
            },
        )
        self.assertEqual(bad_resp.status_code, 401)
        self.assertEqual(
            self.env['kits.connector.sync.job'].search_count([
                ('instance_id', '=', self.instance._kits_instance_ref()),
                ('job_type', '=', 'woo_webhook_product'),
            ]),
            0,
        )

        # 2) Valid signed webhook accepted and creates exactly one job
        ok_resp = self.url_open(
            url,
            data=body,
            headers={
                'Content-Type': 'application/json',
                'X-WC-Webhook-Signature': self._sign(body),
                'X-WC-Webhook-Topic': 'product.updated',
                'X-WC-Webhook-ID': '8801',
                'X-WC-Webhook-Source': 'https://woo-stock-http.test',
                'X-WC-Webhook-Delivery-ID': 'stock-http-1',
            },
        )
        self.assertEqual(ok_resp.status_code, 200)

        # 3) Duplicate delivery with same delivery ID returns duplicate=True and no second job
        dup_resp = self.url_open(
            url,
            data=body,
            headers={
                'Content-Type': 'application/json',
                'X-WC-Webhook-Signature': self._sign(body),
                'X-WC-Webhook-Topic': 'product.updated',
                'X-WC-Webhook-ID': '8801',
                'X-WC-Webhook-Source': 'https://woo-stock-http.test',
                'X-WC-Webhook-Delivery-ID': 'stock-http-1',
            },
        )
        self.assertEqual(dup_resp.status_code, 200)
        self.assertTrue(dup_resp.json().get('duplicate'))

        jobs = self.env['kits.connector.sync.job'].search([
            ('instance_id', '=', self.instance._kits_instance_ref()),
            ('job_type', '=', 'woo_webhook_product'),
        ])
        self.assertEqual(len(jobs), 1)

        # 4) Execute the queued webhook job -> fetches latest stock and updates Odoo location
        api = MagicMock()
        api.get_product.return_value = {
            'id': 9801, 'type': 'simple', 'manage_stock': True, 'stock_quantity': 24,
        }
        with patch.object(type(self.instance), '_woo_api', return_value=api):
            self.assertTrue(jobs._process_job())
        self.assertEqual(jobs.state, 'done')
        self.assertEqual(self.product.with_context(location=self.loc.id).qty_available, 24.0)
        # No reverse export job loop created
        self.assertFalse(self.env['kits.connector.sync.job'].search([
            ('instance_id', '=', self.instance._kits_instance_ref()),
            ('job_type', '=', 'woo_export_inventory'),
        ]))
